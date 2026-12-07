"""The trip page (/trip/N) and its PDF for the field, on the toy continent, and the page's rules on made-up trips."""

import datetime
import re

from bigbird import wording
from bigbird.tests.test_website import page_text, setup_form
from bigbird.tests.test_year_with_trips import continent, site  # noqa: F401 (fixtures)
from bigbird.website.my_setup import read_saved, with_done, write_saved
from bigbird.website.trip_page import trip_view
from bigbird.website.year_page import year_timeline


def planned_site(tmp_path, continent):
    client, app = site(tmp_path, continent)
    client.post(
        "/setup",
        data=setup_form(where_you_bird="trips", trip_regions_mode="all", trip_modes=["car", "plane"], money="none"),
    )
    client.get("/year?plan=1")
    app.config["YEAR_PLANNER"].wait(180)
    return client, app


def test_each_trip_has_its_page_day_by_day_and_a_pdf(tmp_path, continent):
    client, app = planned_site(tmp_path, continent)
    season = read_saved(app.config["SETUP"])["year_plan"]["season"]
    trips = [row for row in year_timeline(season) if row["kind"] == "trip"]
    assert trips, "the toy plan has no trip to show"
    year = client.get("/year?plan=1").get_data(as_text=True)
    assert 'href="/trip/1"' in year  # each trip's row links to its page
    response = client.get("/trip/1")
    assert response.status_code == 200
    body = page_text(response)
    assert wording.back_to_year() in body and wording.pdf_link() in body
    assert (
        " · ".join(
            wording.kind_trip(
                trips[0]["first"],
                trips[0]["last"],
                datetime.date(2026, 9, 10),
                [stay["hub"] for stay in trips[0]["stays"]],
            )
        )
        in body
    )  # the kind tag
    assert "Dates" in body and "Outings" in body
    html = response.get_data(as_text=True)
    assert 'aria-current="page"' in html and html.count('aria-current="page"') == 1  # Year stays the chosen tab
    assert 'href="/year" aria-current="page"' in html
    # every outing the stays' packages have, on its own date, numbered in order; none on a day with a flight
    row = trips[0]
    view = trip_view(row, season, datetime.date(2026, 9, 10), read_saved(app.config["SETUP"])["profile"], {})
    for day in view["days"]:
        if day["outing"] is not None:
            assert day["date"] not in view["flying_days"]
            assert wording.outing_kicker(day["number"]) in body
    assert view["outings"] == sum(1 for day in view["days"] if day["outing"])
    assert view["last"] == row["last"]  # Year's row and the page give the same dates, home to home
    if view["outings"]:
        assert "google.com/maps/dir" in html  # each outing opens as a round trip in Google Maps
    # the PDF: the print view made into a file (here a stand-in for Chrome), and the page's fallback without one
    printed = []
    app.config["PDF_MAKER"] = lambda url: printed.append(url) or b"%PDF-1.4 toy"
    pdf = client.get("/trip/1.pdf")
    assert pdf.status_code == 200 and pdf.mimetype == "application/pdf" and pdf.data.startswith(b"%PDF")
    assert printed and printed[0].endswith("/trip/1?print=1")
    assert "attachment" in pdf.headers["Content-Disposition"]
    app.config["PDF_MAKER"] = lambda url: None
    fallback = page_text(client.get("/trip/1.pdf"))
    assert wording.pdf_fallback() in fallback
    print_view = client.get("/trip/1?print=1").get_data(as_text=True)
    assert 'id="map"' not in print_view and wording.pdf_link() not in print_view
    # a trip that is not in the plan
    missing = client.get("/trip/99")
    assert missing.status_code == 404 and wording.trip_gone() in page_text(missing)


def test_home_area_only_has_no_trip_pages(tmp_path, continent):
    client, app = site(tmp_path, continent)
    response = client.get("/trip/1")
    assert response.status_code == 302 and response.headers["Location"].endswith("/year")


def test_a_day_with_a_flight_never_has_an_outing():
    stay_out = {
        "week": 50,
        "days": 3,
        "hub": "Toy Gulf",
        "hub_name": "Toy Gulf",
        "dates": ["2026-12-07", "2026-12-08", "2026-12-09"],
        "outings": [
            {
                "date": day,
                "stops": ["Gulf spot {}".format(n)],
                "hours": 6.0,
                "money": 5.0,
                "new": 10.0,
                "targets": [],
                "targets_more": 0,
            }
            for n, day in enumerate(["2026-12-07", "2026-12-08", "2026-12-09"])
        ],
    }
    legs = [
        {"from": "home", "to": "Toy Gulf", "mode": "plane", "dates": ["2026-12-07"], "money": 300.0, "hours": 9.0},
        {"from": "Toy Gulf", "to": "home", "mode": "plane", "dates": ["2026-12-10"], "money": 300.0, "hours": 9.0},
    ]
    row = {
        "kind": "trip",
        "number": 1,
        "first": "2026-12-07",
        "last": "2026-12-09",
        "stays": [{"hub": "Toy Gulf", "dates": stay_out["dates"]}],
        "legs": legs,
        "new": 30.0,
        "nights": 3,
        "cost": 900.0,
        "targets": [],
        "stay_data": [stay_out],
    }
    view = trip_view(row, {}, datetime.date(2026, 11, 20), {"home_latitude": 37.43, "home_longitude": -122.17}, {})
    by_date = {day["date"]: day for day in view["days"]}
    assert view["flying_days"] == ["2026-12-07", "2026-12-10"]
    assert by_date["2026-12-07"]["outing"] is None and by_date["2026-12-07"]["travel"]  # flying out: travel only
    assert by_date["2026-12-08"]["number"] == 1 and by_date["2026-12-09"]["number"] == 2
    assert by_date["2026-12-10"]["outing"] is None and view["last"] == "2026-12-10"  # the way home ends the trip
    assert view["outings"] == 2 and view["starts"] == "In 17 days"
    assert (
        wording.flying_note(view["flying_days"]) == "You fly on Mon Dec 7 and Thu Dec 10, so those days have no outing."
    )
    assert [wording.outing_new(9.0, n) for n in (1, 2, 3, 4)] == [
        "About 9 new birds",
        "About 9 new birds beyond outing 1",
        "About 9 new birds beyond outings 1 and 2",
        "About 9 new birds beyond outings 1 to 3",
    ]


def test_a_booked_trip_stays_put_when_the_year_is_planned_again(tmp_path, continent):
    """A booked trip keeps the same stays in the same weeks when the year is planned again; unbooked, the pin goes."""
    from bigbird.website import year_plan

    client, app = planned_site(tmp_path, continent)
    season = read_saved(app.config["SETUP"])["year_plan"]["season"]
    row = [row for row in year_timeline(season) if row["kind"] == "trip"][0]
    stays = [(stay["week"], stay["hub"], stay["days"]) for stay in row["stay_data"]]
    html = client.get("/trip/1").get_data(as_text=True)
    assert wording.booked_button() in html and 'aria-pressed="false"' in html
    response = client.post("/trip/1/booked", data={"booked": "yes"})
    assert response.status_code == 302
    saved = read_saved(app.config["SETUP"])
    assert [(s["week"], s["hub"], s["days"]) for s in saved["trips"]["kept"][0]["stays"]] == stays
    assert saved["trips"]["kept"][0]["booked"] is True
    kept = year_plan.kept_stays(saved, datetime.date(2026, 9, 10))
    assert kept and year_plan.inputs_key({"a": 1}, {"b": 2}, kept) != year_plan.inputs_key({"a": 1}, {"b": 2})
    assert "Big Bird keeps its dates and places each time it plans your year again" in page_text(
        client.get(response.headers["Location"])
    )
    client.get("/year?plan=1")  # the setup changed: planned again, the trip fixed
    app.config["YEAR_PLANNER"].wait(180)
    again = read_saved(app.config["SETUP"])["year_plan"]["season"]
    planned = {(stay["week"], stay["hub"], stay["days"]) for stay in again["stays"]}
    assert set(stays) <= planned
    assert wording.booked_tip()[1] in page_text(client.get("/trip/1"))
    client.post("/trip/1/booked", data={"booked": "no"})
    assert "kept" not in read_saved(app.config["SETUP"])["trips"]


def test_year_shows_each_trip_as_one_row_and_the_trips_over_folded(tmp_path, continent):
    """On its first day the trip's week is today's row, with the trip as a block; a trip that ended is folded above the rows."""
    from bigbird.website.my_setup import write_saved

    client, app = planned_site(tmp_path, continent)
    saved = read_saved(app.config["SETUP"])
    row = [row for row in year_timeline(saved["year_plan"]["season"]) if row["kind"] == "trip"][0]
    first = datetime.date.fromisoformat(row["first"])
    app.config["NOW"] = lambda: datetime.datetime.combine(first, datetime.time(7, 0))
    html = client.get("/year?open=now").get_data(as_text=True)
    assert re.search(r'class="year-row-open week-row now has-trip" id="w\d+"', html)
    assert 'href="/trip/1"' in html and wording.open_the_trip() in page_text(client.get("/year?open=now"))
    assert "This Week" not in page_text(client.get("/year?open=now"))
    # a trip that ended yesterday: folded into "Earlier this year"
    today = first + datetime.timedelta(days=3)
    app.config["NOW"] = lambda: datetime.datetime.combine(today, datetime.time(7, 0))
    saved = read_saved(app.config["SETUP"])
    saved["trip_log"] = [
        {
            "number": 9,
            "started": iso(today - datetime.timedelta(days=3)),
            "ended": iso(today - datetime.timedelta(days=1)),
            "how": "drove",
            "stays": [{"hub": "Toy Gulf", "dates": [iso(today - datetime.timedelta(days=2))]}],
            "planned": {"places": ["Toy Gulf"], "nights": 1, "cost": 120.0, "new": 4.0},
            "logged": False,
        }
    ]
    write_saved(app.config["SETUP"], saved)
    client.get("/year")  # a new day plans the year again: Year shows the loading state until it is ready
    app.config["YEAR_PLANNER"].wait(120)
    body = page_text(client.get("/year"))
    assert wording.year_past_heading([1]) in body and "Toy Gulf" in body


def iso(day):
    return day.isoformat()


def test_a_trip_not_under_way_is_boxed_and_its_weeks_count_its_own_number(tmp_path, continent):
    """In an opened week each trip is boxed and this week's other outings come after it.

    A trip not under way says one number on its page and in its weeks, and the Dec 31 number is still the sum of the weeks.
    """
    from bigbird.website.today_page import rows_if_ready

    client, app = planned_site(tmp_path, continent)
    saved = read_saved(app.config["SETUP"])
    found = rows_if_ready(app, saved)
    trips = [row for row in found["trips"]["timeline"] if row["kind"] == "trip"]
    assert trips, "the toy plan has no trip"
    for trip in trips:
        shares = [
            item["new"]
            for row in found["weeks"]
            for item in row["items"]
            if item["kind"] == "trip" and item["trip"]["first"] == trip["first"]
        ]
        assert shares and abs(sum(shares) - trip["new"]) < 0.05, (trip["first"], trip["new"], shares)
    # the rows add up to the Dec 31 number (within 1%: this week's row says its outing cards' own numbers)
    assert (
        abs(sum(row["new"] for row in found["weeks"]) - found["trips"]["combined"]) < 0.01 * found["trips"]["combined"]
    )
    # the trip's page says the same number
    page = page_text(client.get("/trip/1"))
    assert wording.row_birds(trips[0]["new"]) in page or wording.about_birds(trips[0]["new"]) in page
    # its first week, opened: the trip in a box, its number and "All of them count" when it is all in that week
    week = next(row for row in found["weeks"] if any(item["kind"] == "trip" for item in row["items"]))
    html = client.get("/year?open=" + week["id"]).get_data(as_text=True)
    opened = html.split('id="{}"'.format(week["id"]))[1].split('class="year-row-open week-row')[0]
    assert '<section class="trip-block">' in opened
    # this week's other outings, last in the week: after its trip on the trip's first day
    first = datetime.date.fromisoformat(trips[0]["first"])
    app.config["NOW"] = lambda: datetime.datetime.combine(first, datetime.time(7, 0))
    html = client.get("/year?open=now").get_data(as_text=True)
    now = html.split('aria-current="date"')[1]
    if 'id="other-outings"' in now:
        assert now.index('class="trip-block"') < now.index('id="other-outings"')


def test_year_without_trips_has_no_trip_row(tmp_path, continent):
    client, app = site(tmp_path, continent)
    html = client.get("/year?open=now").get_data(as_text=True)
    assert "trip-row" not in html and "Open this trip" not in html


def test_a_rest_day_holds_the_trip_with_one_day_fewer():
    """A rest day on a trip holds the trip with its stay one day shorter, so it keeps its dates; booked stays booked."""
    from bigbird.website.changes import booked_change, rest_on_trip

    legs = [
        {"from": "home", "to": "Toy Gulf", "mode": "car", "dates": ["2026-12-06"], "money": 30.0, "hours": 9.0},
        {"from": "Toy Gulf", "to": "home", "mode": "car", "dates": ["2026-12-10"], "money": 30.0, "hours": 9.0},
    ]
    view = trip_view(
        made_up_trip(["2026-12-07", "2026-12-08", "2026-12-09"], legs), {}, datetime.date(2026, 11, 20), HOME, {}
    )
    assert view["stay_spans"] == [["2026-12-07", "2026-12-08", "2026-12-09"]]
    saved = rest_on_trip({"trips": {"regions": None}, "outings": {"rest": []}}, view, "2026-12-08", True)
    assert saved["outings"]["rest"] == ["2026-12-08"]
    held = saved["trips"]["kept"][0]
    assert held["stays"] == [{"week": 50, "hub": "Toy Gulf", "days": 2, "package": 0}] and held["booked"] is False
    assert held["first"] == "2026-12-06" and held["last"] == "2026-12-10" and held["places"] == ["Toy Gulf"]
    # booked while the rest day stands: the held days are kept (the plan shown still has the day)
    booked = booked_change(saved, view, True)
    assert booked["trips"]["kept"][0]["stays"][0]["days"] == 2 and booked["trips"]["kept"][0]["booked"] is True
    # the outing back: the stay has its 3 days, still booked; unbooked with no rest day, nothing is held
    back = rest_on_trip(booked, view, "2026-12-08", False)
    assert back["outings"]["rest"] == [] and back["trips"]["kept"][0]["stays"][0]["days"] == 3
    assert "kept" not in booked_change(back, view, False)["trips"]
    assert "kept" not in rest_on_trip(saved, view, "2026-12-08", False)["trips"]  # held only for the rest day
    # a day with no outing to skip (the drive home) changes nothing
    assert rest_on_trip(saved, view, "2026-12-10", True) == saved


def test_a_places_only_outing_can_be_rested():
    """Resting a trip's only outing at a place keeps the stay's 1 day and keeps the day out of the year plan's calendar."""
    from bigbird.website.changes import rest_on_trip

    legs = [
        {"from": "home", "to": "Toy Gulf", "mode": "car", "dates": ["2026-12-06"], "money": 30.0, "hours": 9.0},
        {"from": "Toy Gulf", "to": "home", "mode": "car", "dates": ["2026-12-08"], "money": 30.0, "hours": 9.0},
    ]
    view = trip_view(made_up_trip(["2026-12-07"], legs), {}, datetime.date(2026, 11, 20), HOME, {})
    saved = rest_on_trip({"trips": {"regions": None}, "outings": {"rest": []}}, view, "2026-12-07", True)
    assert saved["outings"]["rest"] == ["2026-12-07"] and saved["outings"]["rest_kept"] == ["2026-12-07"]
    assert saved["trips"]["kept"][0]["stays"][0]["days"] == 1
    back = rest_on_trip(saved, view, "2026-12-07", False)
    assert back["outings"]["rest"] == [] and back["outings"]["rest_kept"] == []


def made_up_trip(dates, legs, idle=()):
    """One stay at Toy Gulf in week 50, with the dates, legs and days with no outing chosen by the caller."""
    outings = [
        {"date": day, "stops": ["Gulf spot"], "hours": 6.0, "money": 5.0, "new": 10.0, "targets": [], "targets_more": 0}
        for day in dates
        if day not in idle
    ]
    stays = [
        {
            "week": 50,
            "days": len(dates),
            "hub": "Toy Gulf",
            "hub_name": "Toy Gulf",
            "package": 0,
            "dates": list(dates),
            "outings": outings,
        }
    ]
    days = sorted(set(dates) | set(day for leg in legs for day in leg["dates"]))
    return {
        "kind": "trip",
        "number": 1,
        "first": days[0],
        "last": days[-1],
        "stays": [{"hub": "Toy Gulf", "dates": list(dates)}],
        "legs": legs,
        "new": 10.0 * len(outings),
        "nights": len(days) - 1,
        "cost": 400.0,
        "targets": [],
        "stay_data": stays,
    }


HOME = {"home_latitude": 37.43, "home_longitude": -122.17}


def test_rest_days_keep_each_stay_s_days_right():
    """A short flight on a stay's first day, and a rest day before the first stay given back."""
    from bigbird.website.changes import rest_on_trip

    before = datetime.date(2026, 11, 20)
    plane = [
        {"from": "home", "to": "Toy Gulf", "mode": "plane", "dates": ["2026-12-07"], "money": 300.0, "hours": 4.0},
        {"from": "Toy Gulf", "to": "home", "mode": "plane", "dates": ["2026-12-10"], "money": 300.0, "hours": 4.0},
    ]
    view = trip_view(made_up_trip(["2026-12-07", "2026-12-08", "2026-12-09"], plane), {}, before, HOME, {})
    assert rest_on_trip({}, view, "2026-12-07", True) == {}  # a flight day has no outing to skip
    saved = rest_on_trip({}, view, "2026-12-08", True)
    assert saved["trips"]["kept"][0]["stays"][0]["days"] == 2
    car = [
        {"from": "home", "to": "Toy Gulf", "mode": "car", "dates": ["2026-12-06"], "money": 30.0, "hours": 9.0},
        {"from": "Toy Gulf", "to": "home", "mode": "car", "dates": ["2026-12-10"], "money": 30.0, "hours": 9.0},
    ]
    view = trip_view(made_up_trip(["2026-12-08", "2026-12-09"], car), {}, before, HOME, {}, ["2026-12-07"])
    assert "2026-12-07" in view["stay_spans"][0]
    held = {
        "outings": {"rest": ["2026-12-07"]},
        "trips": {
            "kept": [
                {
                    "first": "2026-12-06",
                    "stays": [{"week": 50, "hub": "Toy Gulf", "days": 2, "package": 0}],
                    "home_before": [],
                    "booked": False,
                }
            ]
        },
    }
    back = rest_on_trip(held, view, "2026-12-07", False)
    assert back["outings"]["rest"] == [] and "kept" not in back["trips"]  # held only for that rest day: released


def test_the_kept_stays_are_the_trips_not_yet_begun():
    """Booked trips are fixed in a new plan only if not yet begun; two in one week come in date order."""
    from bigbird.website.year_plan import kept_stays

    home = {"week": 49, "hub": "Toy Bay", "days": 2, "package": 0, "dates": ["2026-12-03", "2026-12-04"]}
    first = {
        "first": "2026-12-05",
        "stays": [{"week": 49, "hub": "Toy Gulf", "days": 3, "package": 0}],
        "home_before": [home],
    }
    later = {
        "first": "2026-12-08",
        "stays": [{"week": 49, "hub": "Toy Hills", "days": 1, "package": 0}],
        "home_before": [home],
    }
    saved = {"trips": {"kept": [later, first]}}
    assert kept_stays(saved, datetime.date(2026, 12, 3)) == [
        {"week": 49, "hub": "Toy Bay", "days": 2, "package": 0},
        first["stays"][0],
        later["stays"][0],
    ]
    assert kept_stays(saved, datetime.date(2026, 12, 4))[0] == {"week": 49, "hub": "Toy Bay", "days": 1, "package": 0}
    assert kept_stays(saved, datetime.date(2026, 12, 6)) == [later["stays"][0]]  # the first trip has begun
    assert kept_stays(saved, datetime.date(2026, 12, 9)) == []  # both have begun (or are over)


def test_a_trip_under_way_keeps_its_plan_and_today_shows_its_day(tmp_path, continent):
    """On a trip day the year plan is kept, since the planner plans from home; the day after, it is planned again."""
    from bigbird.website.year_page import trip_under_way

    client, app = planned_site(tmp_path, continent)
    saved = read_saved(app.config["SETUP"])
    season, made = saved["year_plan"]["season"], saved["year_plan"]["made"]
    row = [row for row in year_timeline(season) if row["kind"] == "trip"][0]
    view = trip_view(row, season, datetime.date.fromisoformat(row["first"]), saved["profile"], {})
    day = next(day for day in view["days"] if day["outing"] is not None)
    when = datetime.date.fromisoformat(day["date"])
    on_day_one = trip_under_way(season, datetime.date.fromisoformat(row["first"]), made)
    assert (on_day_one is None) == (made[:10] >= row["first"])  # day 1 of a plan made that day: still a suggestion
    app.config["NOW"] = lambda: datetime.datetime.combine(when, datetime.time(7, 0))
    assert when.isoformat() > row["first"]  # an outing day after the flight out: the trip is under way
    away = trip_under_way(season, when, made)
    assert away is not None and away["number"] == 1 and away["last"] == view["last"]
    body = page_text(client.get("/year"))
    assert wording.year_plan_status("trip_under_way", True, away) in body
    assert "This week’s outings are done." not in body
    # the held plan says when it was made and that it was before this trip
    assert wording.planned_before_trip(made) in body and "Updated" not in body
    # this week's row during the trip: no line says the week has no outing, the trip block says what it holds
    from bigbird.situation import iso_day, last_day_of_week, year_and_week
    from bigbird.website.my_setup import write_saved

    year, number = year_and_week(when.isoformat())
    week_days = [iso_day(day) for day in range(when.toordinal(), last_day_of_week(year, number) + 1)]
    marked = read_saved(app.config["SETUP"])
    marked["calendar"] = {"busy": [day for day in week_days if day > view["last"]], "free": []}  # no day at home left
    write_saved(app.config["SETUP"], marked)
    week = page_text(client.get("/year?open=now"))
    assert re.search(r"outings? (is|are) done", week) is None and "No outing near home this week" not in week
    marked = read_saved(app.config["SETUP"])
    marked["calendar"] = saved["calendar"]
    write_saved(app.config["SETUP"], marked)
    app.config["YEAR_PLANNER"].wait(180)
    assert read_saved(app.config["SETUP"])["year_plan"]["made"] == made  # no new plan on a trip day
    first, last = datetime.date.fromisoformat(view["first"]), datetime.date.fromisoformat(view["last"])
    body = page_text(client.get("/next"))
    # Next on a trip is the trip's own page: the day of the trip, Done ticks, the PDF, no "Open this trip"
    assert " · ".join(wording.kind_trip_day((when - first).days + 1, (last - first).days + 1, view["places"])) in body
    assert wording.outing_kicker(day["number"]) in body and "Open this trip" not in body and wording.pdf_link() in body
    assert wording.done_tick() in body and wording.skip_trip_button() in body
    assert " · ".join(wording.kind_outing(0)) not in body  # not the home Today
    trip_page = page_text(client.get("/trip/1"))  # under way: the same page as Next's, nothing to book or skip
    assert wording.skip_trip_button() in trip_page and wording.booked_button() not in trip_page
    after = last + datetime.timedelta(days=1)
    app.config["NOW"] = lambda: datetime.datetime.combine(after, datetime.time(7, 0))
    assert trip_under_way(season, after, made) is None or trip_under_way(season, after, made)["number"] != 1
    client.get("/year")
    app.config["YEAR_PLANNER"].wait(180)
    assert read_saved(app.config["SETUP"])["year_plan"]["made"] != made  # home again: planned again
    plan = read_saved(app.config["SETUP"])["year_plan"]
    if trip_under_way(plan["season"], after, plan["made"]) is None:
        assert wording.skip_trip_button() not in page_text(client.get("/next"))  # the home Next again


def test_the_trip_today_plans_the_day_again_from_the_stay(tmp_path, continent):
    """On a stay day, Today plans the day again from the stay (bigbird/website/trip_day.py); the year plan is kept.

    "Back to base by" makes today's outing that short, a hotspot birded is never on it, and the next day the birds seen join
    the year list.
    """
    from bigbird.website import trip_day
    from bigbird.website.year_page import trip_under_way, year_total

    client, app = planned_site(tmp_path, continent)
    saved = read_saved(app.config["SETUP"])
    season, made = saved["year_plan"]["season"], saved["year_plan"]["made"]
    rows = [row for row in year_timeline(season) if row["kind"] == "trip"]
    # a day of a stay after the trip's first day (the trip is then under way whenever the plan was made)
    found = [(row, text) for row in rows for stay in row["stay_data"] for text in stay["dates"] if text > row["first"]]
    assert found, "the toy plan has no stay day after a trip's first day"
    row, text = found[0]
    when = datetime.date.fromisoformat(text)
    app.config["NOW"] = lambda: datetime.datetime.combine(when, datetime.time(7, 0))
    assert trip_under_way(season, when, made)["number"] == row["number"]
    body = page_text(client.get("/next"))
    assert wording.update_trip_heading() in body  # a stay day: Update the rest
    plain = trip_day.plan_trip_day(app, read_saved(app.config["SETUP"]), row, {})
    assert plain is not None and plain["days"], "the stay has no outing to plan"
    year = year_total(app, read_saved(app.config["SETUP"]))
    assert year is not None and wording.trip_year_line(year) in body
    stops = plain["days"][0]["stops"]
    # Back to base by: two hours after leaving at most; one stop done earlier today; a target seen
    target = plain["days"][0]["targets"][0]["species"] if plain["days"][0]["targets"] else None
    client.post(
        "/next",
        data={
            "action": "replan",
            "leaving": "07:00",
            "back_by": "09:00",
            "done": [stops[0]],
            "seen": [target] if target else [],
        },
    )
    kept = read_saved(app.config["SETUP"])["trip_today"]
    assert kept["date"] == text and kept["first"] == row["first"] and kept["done"] == [stops[0]]
    body = page_text(client.get("/next"))
    data = trip_day.plan_trip_day(
        app, read_saved(app.config["SETUP"]), row, {"done": [stops[0]], "seen": kept["seen"], "hours": 2.0}
    )
    if data["days"]:
        assert data["days"][0]["hours"] <= 2.0 + 1e-9 and stops[0] not in data["days"][0]["stops"]
        assert "Free from" not in body and wording.update_trip_heading() in body  # no "Free from … to …"
    # the year line is Year's number, which counts the trip as Next shows it, with "(was N)" once the birder changed it
    now = year_total(app, read_saved(app.config["SETUP"]))
    assert wording.trip_year_line(now, year if round(year) != round(now) else None) in body
    # an outing done (Next's Today rolled over writes it): the rest of the trip is planned without its stops
    taken = [stop for stop in stops[1:2]]
    write_saved(app.config["SETUP"], with_done(read_saved(app.config["SETUP"]), text, taken, True, row["first"]))
    done = read_saved(app.config["SETUP"])["outings"]["done"]
    assert dict((day, names) for day, names in done.items() if day >= text) == {
        text: sorted(taken)
    }  # (home days passed count too)
    later = trip_day.plan_trip_day(app, read_saved(app.config["SETUP"]), row, {})
    assert not set(taken) & set(stop for day in later["days"] for stop in day["stops"])
    assert read_saved(app.config["SETUP"])["year_plan"]["made"] == made  # the plan is kept on the trip
    # the next day: the birds seen join the list, the hotspots birded join the trip's outings taken
    after = when + datetime.timedelta(days=1)
    app.config["NOW"] = lambda: datetime.datetime.combine(after, datetime.time(7, 0))
    client.get("/next")
    rolled = read_saved(app.config["SETUP"])
    assert rolled["trip_today"] is None and stops[0] in rolled["outings"]["done"][text]
    if target:
        assert target in rolled["situation"]["species_seen"]
    # "I didn't do this outing" clears that day's stops (a trip's days can't be marked busy without unbooking it)
    client.post("/next", data={"action": "not_done", "day": text})
    assert text not in read_saved(app.config["SETUP"])["outings"]["done"]


def test_the_trip_map_has_a_line_for_every_leg_flights_marked():
    """The trip map draws every leg, a flight between two stays included; flights are dashed, drives solid (map.js)."""
    from types import SimpleNamespace

    hubs = {
        name: SimpleNamespace(name=name, latitude=lat, longitude=lon)
        for name, lat, lon in [("Toy Isle", 22.0, -159.5), ("Toy Volcano", 19.6, -155.2)]
    }

    def stay(hub, dates):
        return {
            "week": 17,
            "days": len(dates),
            "hub": hub,
            "hub_name": hub,
            "dates": dates,
            "outings": [
                {
                    "date": day,
                    "stops": ["{} spot".format(hub)],
                    "hours": 6.0,
                    "money": 5.0,
                    "new": 10.0,
                    "targets": [],
                    "targets_more": 0,
                }
                for day in dates
            ],
        }

    stays = [stay("Toy Isle", ["2027-04-25", "2027-04-26"]), stay("Toy Volcano", ["2027-04-28"])]
    legs = [
        {"from": "home", "to": "Toy Isle", "mode": "plane", "dates": ["2027-04-24"], "money": 500.0, "hours": 8.0},
        {
            "from": "Toy Isle",
            "to": "Toy Volcano",
            "mode": "plane",
            "dates": ["2027-04-27"],
            "money": 120.0,
            "hours": 2.0,
        },
        {"from": "Toy Volcano", "to": "home", "mode": "plane", "dates": ["2027-04-29"], "money": 500.0, "hours": 8.0},
    ]
    row = {
        "kind": "trip",
        "number": 1,
        "first": "2027-04-24",
        "last": "2027-04-29",
        "stays": [{"hub": s["hub"], "dates": s["dates"]} for s in stays],
        "legs": legs,
        "new": 30.0,
        "nights": 5,
        "cost": 2000.0,
        "targets": [],
        "stay_data": stays,
    }
    view = trip_view(row, {}, datetime.date(2027, 1, 5), {"home_latitude": 37.43, "home_longitude": -122.17}, hubs)
    lines = view["map"]["legs"]
    assert [(line["from"], line["to"], line["mode"]) for line in lines] == [
        ([37.43, -122.17], [22.0, -159.5], "plane"),
        ([22.0, -159.5], [19.6, -155.2], "plane"),
        ([19.6, -155.2], [37.43, -122.17], "plane"),
    ]
    assert "Dashed lines: flights." in wording.trip_map_note(view["modes"])
    assert "Solid lines: drives." in wording.trip_map_note(["car", "plane"]) and "flights" not in wording.trip_map_note(
        ["car"]
    )


def test_the_money_line_agrees_on_year_my_setup_and_the_trip(tmp_path, continent):
    """With a trip booked, Year shows the plan's cost and, apart, the booked trips at the trip page's own cost.

    My Setup has no money line, and what an outing costs is in the i beside its label. Unbooked, the booked line goes.
    """
    from bigbird.wording.values import money

    client, app = planned_site(tmp_path, continent)
    trip = [
        row for row in year_timeline(read_saved(app.config["SETUP"])["year_plan"]["season"]) if row["kind"] == "trip"
    ][0]
    client.post("/trip/{}/booked".format(trip["number"]), data={"booked": "yes"})
    app.config["YEAR_PLANNER"].wait(180)
    year = page_text(client.get("/year"))
    app.config["YEAR_PLANNER"].wait(180)  # Year's load planned the year again; its save lands before the next read
    planned = read_saved(app.config["SETUP"])["year_plan"]["season"]["money_planned"]
    # with a limit, Year also says what is left for new trips
    year = page_text(client.get("/year"))
    assert "Plan costs " + wording.plan_money_fact(planned) in year
    assert "Booked " + wording.booked_split(trip["cost"], None) in year
    assert wording.booked_split(1500.0, 8000.0) == "$1,500"  # each fact the number alone
    assert wording.left_for_new_trips(1500.0, 8000.0) == "$6,500" and wording.left_for_new_trips(1500.0, None) is None
    setup = page_text(client.get("/setup"))
    assert "This plan spends" not in setup and "of it so far" not in setup
    html = client.get("/setup").get_data(as_text=True)
    money_part = html[html.index("<h2>Money</h2>") : html.index("<h2>Year list</h2>")]
    assert '<p class="hint">By car' not in html and "By car, " in money_part.split('money-row"')[0].split("info-tip")[1]
    assert money(trip["cost"]) in page_text(client.get("/trip/{}".format(trip["number"])))
    assert wording.money_under_booked(trip["cost"]) == (
        "Your booked trips already cost {}. Enter at least that, or [skip a trip]" "(year) to free its money.".format(
            money(trip["cost"])
        )
    )
    app.config["YEAR_PLANNER"].wait(180)
    client.post("/trip/{}/booked".format(trip["number"]), data={"booked": "no"})
    app.config["YEAR_PLANNER"].wait(180)
    assert "Booked trips:" not in page_text(client.get("/year"))


def test_the_days_planned_again_count_from_today_and_say_so():
    """Days planned again on a trip count from today and say so; a day before today keeps the plan's own words."""
    from bigbird.website.trip_day import days_with_rest

    days = [
        {"date": "2027-05-02", "outing": {"new": 50.0}, "travel": []},
        {"date": "2027-05-03", "outing": {"new": 33.0}, "travel": []},
        {"date": "2027-05-04", "outing": {"new": 20.0}, "travel": []},
    ]
    again = {
        "2027-05-03": {"outing": {"new": 55.0, "replanned": True}},
        "2027-05-04": {"outing": {"new": 40.0, "replanned": True}},
    }
    out = days_with_rest(days, again, datetime.date(2027, 5, 3))
    words = [
        wording.outing_new(
            d["outing"]["new"],
            d["number"],
            d["outing"].get("since") if d["outing"].get("replanned") else 1,
            d["outing"].get("replanned", False),
        )
        for d in out
    ]
    assert words == [
        "About 50 new birds",
        "About 55 new birds, planned again today",
        "About 40 new birds beyond outing 2, planned again today",
    ]
    # planned again with the days before today counted as taken (trip_day.plan_rest_of_trip): from the trip's first
    for card in again.values():
        card["outing"]["beyond_earlier"] = True
    out = days_with_rest(days, again, datetime.date(2027, 5, 3))
    words = [
        wording.outing_new(
            d["outing"]["new"],
            d["number"],
            d["outing"].get("since") if d["outing"].get("replanned") else 1,
            d["outing"].get("replanned", False),
        )
        for d in out
    ]
    assert words == [
        "About 50 new birds",
        "About 55 new birds beyond outing 1, planned again today",
        "About 40 new birds beyond outings 1 and 2, planned again today",
    ]


def test_the_print_view_keeps_cards_whole_and_hides_the_maps_links():
    """The print rules keep a flight's card on one page and an outing card's rows whole, and hide the Google Maps links."""
    import os

    with open(os.path.join(os.path.dirname(__file__), "..", "website", "static", "style.css"), encoding="utf-8") as f:
        css = re.sub(r"/\*.*?\*/", "", f.read(), flags=re.S)
    start = css.index("@media print")
    block, depth = "", 0
    for character in css[css.index("{", start) :]:
        block += character
        depth += {"{": 1, "}": -1}.get(character, 0)
        if depth == 0:
            break
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", block[1:])

    def selectors_with(declaration):
        return set(
            selector.strip()
            for selectors, body in rules
            if declaration in body.replace(" ", "")
            for selector in selectors.split(",")
        )

    # an outing card breaks only between its rows: kept whole, it would leave pages nearly blank
    assert {".flight-card", ".outing tr", ".stops li"} <= selectors_with("break-inside:avoid")
    assert ".outing" not in selectors_with("break-inside:avoid")
    assert ".maps-link" in selectors_with("display:none")


def test_a_trip_day_has_no_cant_go(tmp_path, continent):
    """A trip day offers "I did this outing" and "Rest this day", never "Can't go this day"."""
    client, app = planned_site(tmp_path, continent)
    html = client.get("/trip/1").get_data(as_text=True)
    assert 'name="action" value="skip"' in html and wording.rest_this_day() in html
    assert 'name="action" value="busy"' not in html and "Can’t go this day" not in html
