"""Year's rows (bigbird/website/year_rows.py), Next (bigbird/website/next_page.py), the old addresses and trip cards.

On made-up rows, on the toy world and on the toy continent.
"""

import datetime
import os
import re
from types import SimpleNamespace

import numpy

from bigbird import wording
from bigbird.tests.test_trip_page import planned_site
from bigbird.tests.test_website import page_text, toy_site
from bigbird.tests.test_year_with_trips import continent  # noqa: F401 (the module's fixture)
from bigbird.website.my_setup import read_saved, trip_done, with_done, write_saved
from bigbird.website.next_page import after_that, next_up, outing_done, skip_trip
from bigbird.website.trip_page import google_flights_url
from bigbird.website.year_page import skipped_trips, trip_under_way, year_timeline
from bigbird.website.year_rows import spans_of, year_rows


# a day marked busy in My Setup's calendar, the one place days are set
def mark_busy(app, day):
    from bigbird.website.changes import calendar_change

    write_saved(app.config["SETUP"], calendar_change(read_saved(app.config["SETUP"]), {day: "busy"})[0])


# today's outing done, as Next writes it: its stops
def mark_done(client, app, day="2026-09-10"):
    client.get("/next?plan=1")
    stops = list((read_saved(app.config["SETUP"])["outings"].get("planned") or {}).get(day, []))
    assert stops
    write_saved(app.config["SETUP"], with_done(read_saved(app.config["SETUP"]), day, stops, True))
    return stops


def test_year_rows_count_a_bird_once_and_a_trip_splits_its_week():
    """Year's rows: a trip splits its week into the free days around it, and a bird counts once, in date order."""
    # planner week 15 of 2027 (counted from 0) is Apr 16-22; the trip is Apr 18-19
    assert spans_of(
        ["2027-04-16", "2027-04-17", "2027-04-18", "2027-04-19", "2027-04-20"], {"2027-04-18", "2027-04-19"}
    ) == [("2027-04-16", "2027-04-17"), ("2027-04-20", "2027-04-20")]
    chances = numpy.zeros((52, 1, 2))
    chances[15, 0] = [0.5, 0.2]  # the home outing of planner week 16 (index 15)
    problem = SimpleNamespace(
        number_of_table_species=2, species_names=["Bird A", "Bird B"], trip_probabilities_by_week=chances
    )
    state = SimpleNamespace(week=15)
    trip = {
        "kind": "trip",
        "number": 1,
        "first": "2027-04-18",
        "last": "2027-04-19",
        "stays": [{"hub": "Kauai", "dates": []}],
        "legs": [{"mode": "plane"}],
    }
    week_chances = {str(15): {"Bird A": 0.5, "Bird C": 0.9}}  # planner weeks counted from 0, as year_and_week
    away = {"2027-04-18", "2027-04-19"}
    rows = year_rows(
        datetime.date(2027, 4, 16),
        set(),
        problem,
        state,
        {15: [0]},
        [{"stops": ["Home Marsh"]}],
        [],
        [trip],
        week_chances,
        away,
    )
    assert [row["kind"] for row in rows] == ["home", "trip"]
    home, away_row = rows
    assert home["spans"] == [("2027-04-16", "2027-04-17"), ("2027-04-20", "2027-04-22")] and home["now"]
    assert abs(home["new"] - 0.7) < 1e-9
    assert abs(away_row["new"] - (0.5 * 0.5 + 0.9)) < 1e-9  # Bird A only where the home week missed it
    assert wording.year_row_dates(home["spans"]) == "Apr 16–17, Apr 20–22"
    assert wording.year_row_what(away_row) == "Kauai · fly · 2 days"
    assert wording.year_row_what(home) == "Home · 1 outing"


def test_next_up_and_after_that():
    rows = [
        {"id": "w16", "kind": "home", "first": "2027-04-16", "now": True, "count": 1},
        {"id": "t1", "kind": "trip", "first": "2027-04-24", "now": False},
        {"id": "w18", "kind": "home", "first": "2027-04-30", "now": False, "count": 0},
        {"id": "w19", "kind": "home", "first": "2027-05-07", "now": False, "count": 2},
    ]
    weekly = {"outings": [{"day": "2027-04-16"}, {"day": "2027-04-21"}]}
    today = datetime.date(2027, 4, 17)
    coming = next_up(weekly, rows, today)
    assert coming["kind"] == "outing" and coming["date"] == "2027-04-21"
    assert next_up({"outings": []}, rows, today)["kind"] == "trip"
    assert (
        next_up({"outings": []}, rows, datetime.date(2027, 4, 24))["date"] == "2027-04-24"
    )  # a trip that leaves today
    assert after_that(rows, "t1")["id"] == "w19"  # a home week with no outing is passed over
    assert after_that(rows, None, today)["id"] == "t1"
    assert after_that(rows, "w19") is None


def test_then_says_what_comes_next_in_words():
    """Next's last line is a plain sentence after "Then", with Year's dates."""
    today = datetime.date(2027, 4, 30)
    trip = {
        "id": "t1",
        "kind": "trip",
        "first": "2027-05-01",
        "spans": [("2027-05-01", "2027-05-07")],
        "modes": ["car", "plane"],
        "days": 7,
        "trip": {"stays": [{"hub": "A"}, {"hub": "B"}]},
    }
    line = wording.after_that_line(trip, today)
    assert line.startswith("your ") and line.endswith(" trip starts tomorrow, May 1\u20137"), line
    assert wording.after_that_line(
        dict(trip, first="2027-06-01", spans=[("2027-06-01", "2027-06-07")]), today
    ).endswith(" trip, Jun 1\u20137")
    week = {
        "id": "w19",
        "kind": "home",
        "first": "2027-05-07",
        "count": 2,
        "spans": [("2027-05-07", "2027-05-13")],
        "week": {"first": "2027-05-07", "last": "2027-05-13", "items": [{"kind": "outing"}, {"kind": "outing"}]},
    }
    assert wording.after_that_line(week, today) == "2 outings near home, Fri May 7 \u2013 Thu May 13"
    assert wording.after_that_label() == "Then"
    linked = wording.after_that_line(trip, today, "/year?open=t1#t1")  # only the trip's name is the link
    assert linked.startswith("your [") and "](/year?open=t1#t1) trip starts tomorrow" in linked, linked
    # a week with a trip in it: the trip under way is left out, the next trip and the outings are in words
    under_way = {"kind": "trip", "from_day": 7, "trip": {"stays": [{"hub": "A"}]}}
    starts = {"kind": "trip", "from_day": 1, "trip": {"stays": [{"hub": "B"}]}}
    both = dict(week, week=dict(week["week"], items=[under_way, starts, {"kind": "outing"}]))
    line = wording.after_that_line(both, today)
    assert line.startswith("your ") and line.endswith(" trip and 1 outing near home, Fri May 7 \u2013 Thu May 13"), line
    assert " day 7" not in line and "\u00b7" not in line and ":" not in line
    alone = dict(week, week=dict(week["week"], items=[under_way]))
    assert wording.after_that_line(alone, today).startswith("the rest of your ")


def test_a_done_tick_saves_and_clears_the_outings_stops():
    """One store of done ticks (my_setup.with_done, trip_done), near home and on a trip.

    A trip's Done so far is every day of it, with an older file's answer by the trip's first day; undone takes both
    away.
    """
    saved = with_done({}, "2027-04-25", ["A", "B"], True)
    assert saved["outings"]["done"] == {"2027-04-25": ["A", "B"]}
    assert (
        trip_done(saved, "2027-04-24", "2027-04-30") == ["A", "B"]
        and trip_done(saved, "2027-04-26", "2027-04-30") == []
    )
    assert outing_done({"stops": ["A", "B"]}, trip_done(saved, "2027-04-24")) and not outing_done(
        {"stops": ["A", "C"]}, ["A", "B"]
    )
    older = dict(saved, trips={"done": {"2027-04-24": ["A", "C"]}})
    assert trip_done(older, "2027-04-24") == ["A", "B", "C"]
    back = with_done(older, "2027-04-25", ["A", "B"], False, "2027-04-24")
    assert back["outings"]["done"] == {} and back["trips"] == {"done": {"2027-04-24": ["C"]}}


def test_the_old_addresses_go_to_year_and_next(tmp_path):
    client, app = toy_site(tmp_path)
    assert client.get("/week").headers["Location"].endswith("/year?open=now")
    assert client.get("/today").headers["Location"].endswith("/next")
    posted = client.post("/today", data={"action": "clear"})
    assert posted.status_code == 307 and posted.headers["Location"].endswith("/next")
    html = client.get("/year?plan=1").get_data(as_text=True)
    assert [name for name in ["Year", "Next", "Alerts", "My Setup"] if ">{}</a>".format(name) in html] == [
        "Year",
        "Next",
        "Alerts",
        "My Setup",
    ]
    assert ">This Week</a>" not in html and ">Today</a>" not in html
    # an old page's Change this week (sent to /week) is still taken: it marks the calendar, and comes back to this
    # week's row
    saved = client.post("/week", data={"done_any": "no", "day": ["2026-09-12"], "action": "save"})
    assert "/year?open=now&saved=1" in saved.headers["Location"]
    html = client.get("/year?plan=1&open=now&saved=1").get_data(as_text=True)
    # this week's row is the planner's week, w36, Thu Sep 10 - Wed Sep 16
    assert (
        re.search(r'class="year-row-open week-row now[^"]*" id="w36"[^>]* open', html)
        and 'id="change-week"' not in html
    )
    assert "2026-09-12" not in read_saved(app.config["SETUP"])["calendar"]["busy"]


def test_next_on_a_day_without_an_outing_and_planning_today(tmp_path):
    """Next says what comes next and how far away; "Plan an outing today" marks today free and makes it Next."""
    client, app = toy_site(tmp_path)
    mark_busy(app, "2026-09-10")  # busy today: the outing moves
    body = page_text(client.get("/next?plan=1"))
    assert any(
        "{} · {}".format(*wording.kind_outing(days)) in body for days in range(1, 7)
    )  # "In 6 days · an outing near home"
    assert wording.plan_today_button() in body and wording.after_that_label() in body
    client.post("/next", data={"action": "plan_today"})
    saved = read_saved(app.config["SETUP"])
    assert saved["calendar"] == {"busy": [], "free": ["2026-09-10"]}  # today is a free day now
    body = page_text(client.get("/next?plan=1"))
    assert "{} · {}".format(*wording.kind_outing(0)) in body  # "Today · an outing near home": today's outing
    # a week whose outings are all planned (3 a week at most): refused with a line
    saved["calendar"] = {"busy": [], "free": []}
    saved["profile"]["outings_per_week"] = 3
    write_saved(app.config["SETUP"], saved)
    refused = client.post("/next", data={"action": "plan_today"})
    assert "plan_today_days_left" in refused.headers["Location"]


def test_planning_today_after_todays_outing_is_done_says_why(tmp_path):
    """With today's outing done, "Plan an outing today" is refused with a line and the calendar is left as it was.

    The planner holds one outing a day, and a day whose outing is done takes no other. The line after the tick says the
    week has no other outing.
    """
    client, app = toy_site(tmp_path)
    mark_done(client, app)
    body = page_text(client.get("/next?plan=1"))
    assert wording.done_today_line() in body and wording.plan_today_button() not in body
    refused = client.post("/next", data={"action": "plan_today"})
    assert "plan_today_done_today" in refused.headers["Location"]
    assert read_saved(app.config["SETUP"])["calendar"]["free"] == []


def test_a_done_outing_is_counted_in_its_week_row(tmp_path):
    """Year's week row counts a done outing, and Next's done line can undo it."""
    client, app = toy_site(tmp_path)
    mark_done(client, app)
    html = client.get("/year?plan=1&open=now").get_data(as_text=True)
    row = html.split('aria-current="date">')[1].split("</summary>")[0]
    assert "Home · 1 outing done" in row and "No outing" not in row and "no outing" not in row
    assert wording.week_what([{"kind": "outing"}], done=1) == "Home · 2 outings, 1 done"
    assert wording.week_what([], short=True, done=1) == "Home"


def test_planning_an_outing_today_says_so(tmp_path):
    """ "Plan an outing today" says what it did."""
    client, app = toy_site(tmp_path)
    mark_busy(app, "2026-09-10")
    client.get("/next?plan=1")
    planned = client.post("/next", data={"action": "plan_today"})
    assert "An outing is planned today, Thu Sep 10. Today has an extra outing in your calendar ." in page_text(
        client.get(planned.headers["Location"])
    )


def test_only_the_weeks_last_day_is_called_its_last_day(tmp_path):
    client, app = toy_site(tmp_path)
    saved = read_saved(app.config["SETUP"])
    saved["profile"]["outings_per_week"] = 2
    saved["money_left"] = None
    write_saved(app.config["SETUP"], saved)
    mark_busy(app, "2026-09-10")  # two default days: Tue and Wed (the last)
    year = page_text(client.get("/year?plan=1&open=now"))
    assert "Outing 1 Tue Sep 15" in year and "Outing 2 Wed Sep 16" in year
    assert "Last day of this week" not in year  # the date names the day


def test_on_a_trip_i_didnt_go(tmp_path, continent):
    """On a trip the Done tick folds the card; "I didn't go on this trip" logs it and plans the year again from home.

    The trip then leaves Year's rows for the past line.
    """
    client, app = planned_site(tmp_path, continent)
    saved = read_saved(app.config["SETUP"])
    season, made = saved["year_plan"]["season"], saved["year_plan"]["made"]
    rows = [row for row in year_timeline(season) if row["kind"] == "trip"]
    found = [
        (row, stay)
        for row in rows
        for stay in row["stay_data"]
        if stay.get("outings") and stay["dates"][0] > row["first"]
    ]
    assert found, "the toy plan has no stay after a trip's first day"
    row, stay = found[0]
    when = datetime.date.fromisoformat(stay["dates"][0])
    app.config["NOW"] = lambda: datetime.datetime.combine(when, datetime.time(7, 0))
    assert trip_under_way(season, when, made)["number"] == row["number"]
    html = client.get("/next").get_data(as_text=True)
    assert (
        wording.done_tick() not in html.split('class="trip-today"')[1].split("</section>")[0]
    )  # no Done button on a trip day
    # I didn't go
    client.post("/next", data={"action": "skip_trip"})
    saved = read_saved(app.config["SETUP"])
    assert skipped_trips(saved) == [row["first"]] and saved["trip_log"][-1]["skipped"]
    assert trip_under_way(season, when, made, skipped_trips(saved)) is None
    assert wording.skip_trip_button() not in page_text(client.get("/next"))
    client.get("/year")  # skipping plans the year again: Year shows the loading state until it is ready
    app.config["YEAR_PLANNER"].wait(180)
    assert read_saved(app.config["SETUP"])["year_plan"]["made"] != made  # planned again, from home
    year = client.get("/year").get_data(as_text=True)
    assert 'id="t{}"'.format(row["number"]) not in year and "not taken" in year
    from bigbird.website.year_plan import trips_taken

    assert trips_taken(read_saved(app.config["SETUP"]), when + datetime.timedelta(days=30)) == 0


def test_a_trip_days_year_line_is_years_number_or_none(tmp_path, continent, monkeypatch):
    """On a trip day the year line is Year's own number, or nothing while that is not ready.

    A Done tick, which Year's number does not count, leaves it as it is. The trip engine's own total is never shown.
    """
    from bigbird.website import year_page

    client, app = planned_site(tmp_path, continent)
    saved = read_saved(app.config["SETUP"])
    season = saved["year_plan"]["season"]
    found = trip_with_a_later_day(season)
    assert found, "the toy plan has no trip with two outing days after its first"
    row, today, _ = found
    when = datetime.date.fromisoformat(today)
    app.config["NOW"] = lambda: datetime.datetime.combine(when, datetime.time(7, 0))
    year = year_page.year_total(app, read_saved(app.config["SETUP"]))
    assert year is not None
    line = wording.trip_year_line(year)
    assert line in page_text(client.get("/next"))
    monkeypatch.setattr(year_page, "year_total", lambda app, saved: None)  # Year's number not ready
    body = page_text(client.get("/next"))
    assert "species on your year list by Dec 31" not in body
    client.post("/next", data={"action": "replan", "leaving": "07:00", "back_by": "11:00"})
    assert "species on your year list by Dec 31" not in page_text(client.get("/next"))


def test_a_rest_day_under_way_moves_the_years_number(tmp_path, continent):
    """Resting a day of a trip under way moves Year's Dec 31 number, and the year line says what it was.

    The rest has its line, and so does "Plan the rest of this trip again".
    """
    from bigbird.website import year_page

    client, app = planned_site(tmp_path, continent)
    found = trip_with_a_later_day(read_saved(app.config["SETUP"])["year_plan"]["season"])
    assert found, "the toy plan has no trip with two outing days after its first"
    row, today, later = found
    when = datetime.date.fromisoformat(today)
    app.config["NOW"] = lambda: datetime.datetime.combine(when, datetime.time(7, 0))
    before = year_page.year_total(app, read_saved(app.config["SETUP"]))
    assert before is not None and wording.trip_year_line(before) in page_text(client.get("/next"))
    for day in later:  # every later day rested (the toy trip's places repeat, so one day alone moves it little)
        response = client.post("/outing/{}".format(day), data={"action": "skip", "back": "/next"})
        assert "note=rest" in response.headers["Location"]
    # the trips now miss the rested stays' birds more often (the toy home area finds most of them too, so the number
    # moves little)
    from bigbird.website.trip_day import trip_missing_now

    saved = read_saved(app.config["SETUP"])
    season = saved["year_plan"]["season"]
    now = trip_missing_now(app, saved, season)
    assert all(now.get(name, 1.0) >= chance for name, chance in season["trip_missing"].items())
    assert any(now.get(name, 1.0) > 10 * chance for name, chance in season["trip_missing"].items())
    after = year_page.year_total(app, saved)
    assert after < before
    line = wording.trip_year_line(after, before if round(after) != round(before) else None)
    assert line in page_text(client.get(response.headers["Location"]))
    found = year_page.year_with_trips(app, saved, ask=False)
    assert found["status"] == "trip_under_way" and found["season"]
    year = page_text(client.get("/year?plan=1"))
    assert (
        "{} species".format(
            int(saved["situation"].get("species_seen") and len(saved["situation"]["species_seen"]) or 0)
        )
        in year
    )
    assert (
        "{} new birds expected by Dec 31".format(int(round(after - len(saved["situation"].get("species_seen", [])))))
        in year
    )
    response = client.post("/next", data={"action": "replan", "leaving": "07:00", "back_by": "15:00"})
    assert wording.change_line({"note": "trip_replanned", "day": today}) in page_text(
        client.get(response.headers["Location"])
    )


def test_a_trip_days_was_number_is_the_one_shown_before_the_change(tmp_path, continent, monkeypatch):
    """ "(was N)" is the number the line showed before the change, not the year plan's number.

    The year plan counts the trip by its packages and the line counts its days at the hotspot level, so here the year
    plan's number is made to differ.
    """
    from bigbird.website import year_page

    client, app = planned_site(tmp_path, continent)
    found = trip_with_a_later_day(read_saved(app.config["SETUP"])["year_plan"]["season"])
    assert found, "the toy plan has no trip with two outing days after its first"
    row, today, later = found
    when = datetime.date.fromisoformat(today)
    app.config["NOW"] = lambda: datetime.datetime.combine(when, datetime.time(7, 0))
    real = year_page.year_total

    def year_total(app, saved, as_planned=False):
        total = real(app, saved, as_planned)
        return total + 7 if as_planned and total is not None else total

    monkeypatch.setattr(year_page, "year_total", year_total)
    shown = real(app, read_saved(app.config["SETUP"]))
    assert wording.trip_year_line(shown) in page_text(client.get("/next"))  # the trip unchanged: no "(was"
    for day in later:
        client.post("/outing/{}".format(day), data={"action": "skip", "back": "/next"})
    after = real(
        app, read_saved(app.config["SETUP"])
    )  # (the toy home area finds most of the trip's birds: it moves little)
    body = page_text(client.get("/next"))
    assert wording.trip_year_line(after, shown if round(after) != round(shown) else None) in body
    assert "(was {})".format(int(round(shown + 7))) not in body


def test_a_rest_day_under_way_moves_years_trip_week_row(tmp_path, continent):
    """A rest day moves Year's trip week row, the trip's own number and the Dec 31 number, and the rows still add up."""
    from bigbird.website.today_page import rows_if_ready

    client, app = planned_site(tmp_path, continent)
    found = trip_with_a_later_day(read_saved(app.config["SETUP"])["year_plan"]["season"])
    assert found, "the toy plan has no trip with two outing days after its first"
    row, today, later = found
    when = datetime.date.fromisoformat(today)
    app.config["NOW"] = lambda: datetime.datetime.combine(when, datetime.time(7, 0))
    client.get("/next")

    def numbers():
        shown = rows_if_ready(app, read_saved(app.config["SETUP"]))
        items = [
            item
            for week in shown["weeks"]
            for item in week["items"]
            if item["kind"] == "trip" and item["trip"]["number"] == row["number"]
        ]
        return (
            shown["trips"]["combined"],
            sum(week["new"] for week in shown["weeks"]),
            sum(item["new"] for item in items),
            items[0]["trip"]["new"],
        )

    year, weeks, trip_rows, whole = numbers()
    assert abs(year - weeks) < 0.5
    for day in later:
        client.post("/outing/{}".format(day), data={"action": "skip", "back": "/next"})
    year_now, weeks_now, trip_rows_now, whole_now = numbers()
    assert year_now < year  # (the toy home area finds most of the trip's birds too, so the number moves little)
    assert abs(year_now - weeks_now) < 0.5  # the rows still add up to the Dec 31 number
    assert trip_rows_now < trip_rows - 1 and whole_now < whole - 1  # the trip's week row and its own number moved


def test_a_past_trip_day_can_be_marked_not_done(tmp_path, continent):
    """ "I didn't do this outing" on a past trip day counts it as not birded; "I did this outing after all" undoes it.

    The rest of the trip is planned again with that day's hotspots free, and the year's number follows.
    """
    from bigbird.website import trip_day, year_page

    client, app = planned_site(tmp_path, continent)
    found = trip_with_a_later_day(read_saved(app.config["SETUP"])["year_plan"]["season"])
    assert found, "the toy plan has no trip with two outing days after its first"
    row, earlier, later = found
    when = datetime.date.fromisoformat(later[0])
    app.config["NOW"] = lambda: datetime.datetime.combine(when, datetime.time(7, 0))
    stops = next(
        outing["stops"] for stay in row["stay_data"] for outing in stay.get("outings", []) if outing["date"] == earlier
    )
    html = client.get("/next").get_data(as_text=True)
    assert html.count('name="action" value="not_done"') == 1 and wording.didnt_do_outing() in html.replace(
        "&rsquo;", "’"
    )
    assert wording.didnt_do_outing() in client.get("/trip/{}".format(row["number"])).get_data(as_text=True)
    before = year_page.year_total(app, read_saved(app.config["SETUP"]))
    response = client.post("/next", data={"action": "not_done", "day": earlier})
    saved = read_saved(app.config["SETUP"])
    assert saved["outings"]["not_done"] == [earlier]
    assert earlier not in [
        date for date, _, _ in trip_day.outings_before(saved, row, when)
    ]  # its hotspots are free again
    after = year_page.year_total(app, saved)
    # the year counts the trip as Next shows it: that day not birded, and the rest of the trip, planned again, may go
    # back to its hotspots (on the toy trip today's outing does), so the year finds at most what it did
    assert after <= before + 1e-6
    shown = trip_day.shown_days(app, saved)
    assert not any(day["outing"] for day in shown if day["date"] == earlier)
    # the PDF says so too
    printed = page_text(client.get("/trip/{}?print=1".format(row["number"])))
    assert wording.outing_gone_line("not_done", earlier) in printed
    body = page_text(client.get(response.headers["Location"]))
    assert wording.change_line({"note": "not_done", "day": earlier}) in body
    assert wording.outing_gone_line("not_done", earlier) in body and wording.did_after_all() in body
    assert wording.trip_year_line(after, before if round(after) != round(before) else None) in body
    client.post("/next", data={"action": "not_done", "day": later[0]})  # today's (or a later) outing: not a past day
    assert read_saved(app.config["SETUP"])["outings"]["not_done"] == [earlier]
    client.post("/next", data={"action": "did", "day": earlier, "stop": stops})  # back, ticked Done
    saved = read_saved(app.config["SETUP"])
    on_trip = dict(
        (day, names) for day, names in saved["outings"]["done"].items() if day >= row["first"]
    )  # (the home week's
    assert saved["outings"]["not_done"] == [] and on_trip == {earlier: sorted(stops)}  # passed outing counts done too)
    assert abs(year_page.year_total(app, saved) - before) < 1e-6
    # marked not done again, its Done goes with it
    client.post("/next", data={"action": "not_done", "day": earlier})
    assert earlier not in read_saved(app.config["SETUP"])["outings"]["done"]


def test_a_done_trip_day_marks_only_its_own_day(tmp_path, continent):
    """A trip day's card is done by the ticks of its own day, not by every tick of the trip."""
    client, app = planned_site(tmp_path, continent)
    saved = read_saved(app.config["SETUP"])
    found = trip_with_a_later_day(saved["year_plan"]["season"])
    assert found, "the toy plan has no trip with two outing days after its first"
    row, earlier, later = found
    when = datetime.date.fromisoformat(later[0])
    app.config["NOW"] = lambda: datetime.datetime.combine(when, datetime.time(7, 0))
    stops = next(
        outing["stops"] for stay in row["stay_data"] for outing in stay.get("outings", []) if outing["date"] == earlier
    )
    # today's outing ticked Done with the earlier day's hotspots (as when today was planned to the same ones)
    write_saved(
        app.config["SETUP"], with_done(read_saved(app.config["SETUP"]), when.isoformat(), stops, True, row["first"])
    )
    html = client.get("/next").get_data(as_text=True)
    rows = re.findall(
        r'<details class="day-fold( done)?"><summary class="day-row"><span class="row-dates">(.*?)<span class="row-what">',
        html,
    )
    label = wording.day(earlier)
    earlier_row = [done for done, dates in rows if label in dates]
    assert earlier_row == [""], rows  # the earlier day is not ticked
    write_saved(app.config["SETUP"], with_done(read_saved(app.config["SETUP"]), earlier, stops, True, row["first"]))
    html = client.get("/next").get_data(as_text=True)
    rows = re.findall(
        r'<details class="day-fold( done)?"><summary class="day-row"><span class="row-dates">(.*?)<span class="row-what">',
        html,
    )
    assert [done for done, dates in rows if label in dates] == [" done"]  # ticked on its own day, it is


def test_the_rest_of_a_trip_does_not_go_back_to_an_earlier_days_hotspots(tmp_path, continent):
    """The rest of a trip, planned again, counts each earlier day as birded, so no later day goes back there."""
    from bigbird.website import trip_day

    client, app = planned_site(tmp_path, continent)
    saved = read_saved(app.config["SETUP"])
    found = trip_with_a_later_day(saved["year_plan"]["season"])
    assert found, "the toy plan has no trip with two outing days after its first"
    row, earlier, later = found
    when = datetime.date.fromisoformat(later[0])
    app.config["NOW"] = lambda: datetime.datetime.combine(when, datetime.time(7, 0))
    stops = next(
        outing["stops"] for stay in row["stay_data"] for outing in stay.get("outings", []) if outing["date"] == earlier
    )
    assert [taken for date, _, taken in trip_day.outings_before(saved, row, when) if date == earlier] == [stops]
    client.get("/next")
    cards = read_saved(app.config["SETUP"])["trip_replan"]["days"]
    planned = [card for card in cards if card["date"] >= when.isoformat() and card["outing"]]
    assert planned, "nothing planned from today on"
    assert not set(stops) & set(stop for card in planned for stop in card["outing"]["stops"])
    # the earlier day's card is kept when the trip is planned again on a later day
    later_day = when + datetime.timedelta(days=1)
    saved = read_saved(app.config["SETUP"])
    assert set(
        trip_day.earlier_cards(
            trip_day.with_rest(saved, row["first"], later_day, []), row["first"], later_day + datetime.timedelta(days=1)
        )
    ) == set(card["date"] for card in cards if card["date"] < later_day.isoformat())


def test_a_trip_days_map_is_where_you_sleep_and_todays_stops(tmp_path, continent):
    """A trip day's map shows where the birder sleeps and today's stops, numbered as today's card."""
    import json

    from bigbird.website.today_page import trip_day_context, trip_today

    client, app = planned_site(tmp_path, continent)
    saved = read_saved(app.config["SETUP"])
    found = trip_with_a_later_day(saved["year_plan"]["season"])
    assert found, "the toy plan has no trip with two outing days after its first"
    row, today, _ = found
    when = datetime.date.fromisoformat(today)
    app.config["NOW"] = lambda: datetime.datetime.combine(when, datetime.time(7, 0))
    html = client.get("/next").get_data(as_text=True)
    shown = trip_day_context(app, read_saved(app.config["SETUP"]), trip_today(app, read_saved(app.config["SETUP"])))
    card = shown["card"]
    assert card is not None and card["outing"]["places"]
    data = json.loads(re.search(r'drawMap\("map", (.*?)\); \}\);', html).group(1))
    base = card["outing"]["base"]
    assert data["home"] == [base["latitude"], base["longitude"]] and data["home_pin"]["label"] == "S"
    assert "legs" not in data and len(data["outings"]) == 1
    assert [pin["label"] for pin in data["outings"][0]] == [
        "{}.{}".format(card["number"], n + 1) for n in range(len(card["outing"]["places"]))
    ]
    assert [pin["at"] for pin in data["outings"][0]] == [
        [p["latitude"], p["longitude"]] for p in card["outing"]["places"]
    ]
    assert wording.trip_day_map_note() in page_text(client.get("/next"))


def test_a_later_day_of_a_trip_under_way_can_be_rested(tmp_path, continent):
    """A later day of a trip under way can be rested, and "Bring back this outing" undoes it.

    Resting takes only that day's outing, the rest of the trip is planned again around it, and the trip's plan is kept:
    no new year plan while under way. Today cannot be rested.
    """
    client, app = planned_site(tmp_path, continent)
    saved = read_saved(app.config["SETUP"])
    found = trip_with_a_later_day(saved["year_plan"]["season"])
    assert found, "the toy plan has no trip with two outing days after its first"
    row, today, later = found
    day = later[0]
    when = datetime.date.fromisoformat(today)
    app.config["NOW"] = lambda: datetime.datetime.combine(when, datetime.time(7, 0))
    html = client.get("/next").get_data(as_text=True)
    folds = html.split('class="day-rows"')[1]
    assert folds.count('value="skip">{}<'.format(wording.rest_this_day())) == len([d for d in later if d > today])
    assert (
        wording.done_tick() not in folds.split(wording.day(day))[1].split("</details>")[0]
    )  # no Done tick on a later day
    kept, plan = (saved.get("trips") or {}).get("kept"), saved["year_plan"]
    response = client.post("/outing/{}".format(day), data={"action": "skip", "back": "/next"})
    saved = read_saved(app.config["SETUP"])
    assert day in saved["outings"]["rest"]
    assert (saved.get("trips") or {}).get("kept") == kept and saved["year_plan"] == plan  # the trip's plan as it is
    assert not [card for card in saved["trip_replan"]["days"] if card["date"] == day and card["outing"]]
    body = page_text(client.get(response.headers["Location"]))
    assert (
        wording.rest_day_row() in body
        and "rest day on this trip" in body
        and "planned again" not in body.split("rest day on this trip")[1][:80]
    )
    client.post("/outing/{}".format(day), data={"action": "unskip", "back": "/next"})
    saved = read_saved(app.config["SETUP"])
    assert day not in saved["outings"].get("rest", [])
    assert [card for card in saved["trip_replan"]["days"] if card["date"] == day and card["outing"]]
    client.post("/outing/{}".format(today), data={"action": "skip", "back": "/next"})  # today: not rested
    assert today not in read_saved(app.config["SETUP"])["outings"].get("rest", [])


def test_a_skipped_trip_is_logged_once():
    row = {
        "number": 2,
        "first": "2027-04-24",
        "last": "2027-04-29",
        "legs": [{"mode": "plane"}],
        "stays": [{"hub": "Kauai", "dates": ["2027-04-25"]}],
        "nights": 5,
        "cost": 2000.0,
        "new": 40.0,
    }
    saved = skip_trip(skip_trip({"trip_log": []}, row, datetime.date(2027, 4, 26)), row, datetime.date(2027, 4, 26))
    assert len(saved["trip_log"]) == 1 and saved["trip_log"][0]["how"] == "flew" and saved["trip_log"][0]["skipped"]


def test_a_flight_card_names_its_airports_and_finds_flights():
    leg = {"mode": "plane", "from": "home", "to": "Kauai", "from_airport": "SFO", "to_airport": "LIH"}
    assert wording.flight_route(leg) == "SFO → LIH"
    assert wording.flight_route({"mode": "plane", "from": "home", "to": "Kauai"}) == "Home → Kauai"
    url = google_flights_url(leg, "2027-04-24")
    assert url.startswith("https://www.google.com/travel/flights?q=") and "SFO%20to%20LIH%20on%202027-04-24" in url
    assert wording.find_flights() == "Find flights"


def test_an_arrival_day_is_planned_for_the_hours_given_and_the_pdf_carries_today(tmp_path, continent):
    """An arrival day is planned for the hours given, and the trip's PDF printed during the trip carries today's outing.

    The trip does not know the flight's times, so the birder gives the hours.
    """
    from bigbird.website.trip_day import stay_arriving

    client, app = planned_site(tmp_path, continent)
    saved = read_saved(app.config["SETUP"])
    season = saved["year_plan"]["season"]
    rows = [row for row in year_timeline(season) if row["kind"] == "trip"]
    arrivals = []
    for row in rows:
        stayed = {day for stay in row["stay_data"] for day in stay["dates"]}
        for stay in row["stay_data"]:
            day = datetime.date.fromisoformat(stay["dates"][0]) - datetime.timedelta(days=1)
            if stay["dates"] and day.isoformat() >= row["first"] and day.isoformat() not in stayed:
                arrivals.append((row, stay, day))
    assert arrivals, "the toy plan has no day of travel before a stay"
    row, stay, day = arrivals[0]
    assert stay_arriving(row, day)[0]["hub_name"] == stay["hub_name"]
    if day.isoformat() == row["first"]:  # the trip's first day: under way when the plan was made before it
        saved["year_plan"]["made"] = (day - datetime.timedelta(days=1)).isoformat() + "T08:00:00"
        write_saved(app.config["SETUP"], saved)
    app.config["NOW"] = lambda: datetime.datetime.combine(day, datetime.time(9, 0))
    before = client.get("/next").get_data(as_text=True)
    assert wording.arrival_day_hint(stay["hub_name"]).split("?")[0] in page_text(client.get("/next"))
    client.post("/next", data={"action": "replan", "leaving": "13:00", "back_by": "18:00"})
    after = client.get("/next").get_data(as_text=True)
    assert (
        after.count('<article class="outing">') == before.count('<article class="outing">') + 1
    )  # today's, after arriving
    # the arrival day's outing is numbered as what it is: its own outing, the next one after it the stay's first
    html = after
    numbers = [int(n) for n in re.findall(r'<p class="kicker">Outing (\d+)', html)]
    assert len(numbers) == len(set(numbers)), numbers
    arrival = re.search(r'<p class="kicker">Outing (\d+) · ' + wording.arrival_kicker(), html)
    assert arrival, "the arrival day's card says what it is"
    assert int(arrival.group(1)) + 1 in numbers or int(arrival.group(1)) == max(
        numbers
    )  # the stay's first outing comes after it
    # a day of a stay: the PDF's print view has today's outing as Next plans it, with no Done tick
    when = datetime.date.fromisoformat(stay["dates"][0])
    app.config["NOW"] = lambda: datetime.datetime.combine(when, datetime.time(7, 0))
    from bigbird.website.today_page import trip_day_context, trip_today

    shown = trip_day_context(
        app, read_saved(app.config["SETUP"]), trip_today(app, read_saved(app.config["SETUP"])), True
    )
    card = shown["card"]
    assert card is not None and card["date"] == stay["dates"][0]
    printed = client.get("/trip/{}?print=1".format(row["number"]))
    assert all(stop in page_text(printed) for stop in card["outing"]["stops"])
    assert 'value="done">' not in printed.get_data(as_text=True) and 'class="outing-buttons"' not in printed.get_data(
        as_text=True
    )


def test_the_way_home_day_leaves_from_the_place_slept_last():
    """The day of the flight home leaves from the place slept last, and only that day is the way home.

    A day of a stay, an arrival day and a short drive home on a stay's last outing day are not. With the hours given it
    is an outing day of that place, after its own days, and its card is marked as the last day.
    """
    from bigbird.website.trip_day import days_left_by_stay, days_with_rest, stay_arriving, stay_leaving, stay_travelled

    first, second = (
        {"hub": "a", "hub_name": "Place A", "dates": ["2027-05-02", "2027-05-03"]},
        {"hub": "b", "hub_name": "Place B", "dates": ["2027-05-05"]},
    )
    row = {
        "first": "2027-05-01",
        "stay_data": [first, second],
        "legs": [
            {"mode": "plane", "from": "home", "to": "Place A", "dates": ["2027-05-01"]},
            {"mode": "plane", "from": "Place A", "to": "Place B", "dates": ["2027-05-04"]},
            {"mode": "plane", "from": "Place B", "to": "home", "dates": ["2027-05-06"]},
        ],
    }
    day = datetime.date.fromisoformat
    assert stay_leaving(row, day("2027-05-06")) == (second, ["2027-05-06"])
    assert stay_travelled(row, day("2027-05-06")) == (second, ["2027-05-06"])
    for text in ["2027-05-01", "2027-05-03", "2027-05-04", "2027-05-05"]:  # arrival days and days of a stay
        assert stay_leaving(row, day(text)) is None, text
    assert stay_travelled(row, day("2027-05-04"))[0] is second and stay_arriving(row, day("2027-05-04"))[0] is second
    assert stay_travelled(row, day("2027-05-03")) is None
    # the way home leaves from its own place: a trip whose Place A stay is listed last but slept before Place B's
    shuffled = dict(row, stay_data=[second, first])
    assert stay_leaving(shuffled, day("2027-05-06"))[0] is second
    # a short drive home on the stay's last outing day (no date of its own): no day of travel
    drive = dict(
        row, legs=row["legs"][:2] + [{"mode": "car", "from": "Place B", "to": "home", "dates": [], "day": "2027-05-05"}]
    )
    assert stay_leaving(drive, day("2027-05-05")) is None
    # the outing days left: none on the way home day, unless the birder gave the hours, then that day, at Place B
    assert days_left_by_stay(row, day("2027-05-06")) == []
    assert days_left_by_stay(row, day("2027-05-06"), travel_hours=True) == [(second, ["2027-05-06"])]
    assert days_left_by_stay(row, day("2027-05-06"), travel_hours=True, keep={"2027-05-06": {}}) == []
    # its card is the last day's outing, after the trip's other outings, not an arrival
    outing = {"new": 3.0, "stops": ["x"], "targets": [], "place": "Place B", "replanned": True}
    days = [
        {"date": "2027-05-05", "travel": [], "outing": dict(outing, replanned=False), "number": 1},
        {"date": "2027-05-06", "travel": row["legs"][2:], "outing": None, "number": None},
    ]
    shown = days_with_rest(
        days,
        {"2027-05-06": {"date": "2027-05-06", "outing": outing, "leaving": True, "arrival": False}},
        day("2027-05-06"),
    )
    assert (
        shown[1]["leaving"]
        and not shown[1]["arrival"]
        and shown[1]["number"] == 2
        and shown[1]["travel"] == row["legs"][2:]
    )


def test_the_way_home_day_is_planned_for_the_hours_given(tmp_path, continent):
    """Before the birder answers, the way home day is travel only and the form asks about time to bird first.

    With the times given, the day gets an outing at the place slept last, marked as the last day, before the flight on
    the page and on the PDF.
    """
    from bigbird.website.trip_day import stay_leaving

    client, app = planned_site(tmp_path, continent)
    saved = read_saved(app.config["SETUP"])
    rows = [row for row in year_timeline(saved["year_plan"]["season"]) if row["kind"] == "trip"]
    found = [
        (row, datetime.date.fromisoformat(row["last"]))
        for row in rows
        if row["first"] < row["last"] and stay_leaving(row, datetime.date.fromisoformat(row["last"])) is not None
    ]
    assert found, "the toy plan has no trip with a day of its own for the way home"
    row, day = found[0]
    stay = stay_leaving(row, day)[0]
    # its days there rested (the toy place's every hotspot is on its one outing, and an outing taken is not birded
    # again)
    saved["outings"] = dict(saved.get("outings") or {}, rest=list(stay["dates"]))
    write_saved(app.config["SETUP"], saved)
    app.config["NOW"] = lambda: datetime.datetime.combine(day, datetime.time(8, 0))
    before = client.get("/next")
    text = page_text(before)
    assert wording.leaving_day_hint(stay["hub_name"]) in text
    assert wording.back_by_hint(stay["hub_name"], True) in text and wording.update_trip_hint() not in text
    assert (
        '<article class="outing">'
        not in before.get_data(as_text=True).split('class="trip-today"')[1].split("</section>")[0]
    )
    client.post("/next", data={"action": "replan", "leaving": "08:00", "back_by": "13:00"})
    planned = read_saved(app.config["SETUP"])["trip_replan"]
    assert planned["first"] == row["first"] and planned["made"] == day.isoformat()
    card = next(card for card in planned["days"] if card["date"] == day.isoformat())
    assert card["leaving"] and not card["arrival"] and card["outing"]["place"] == stay["hub_name"]
    assert card["outing"]["hours"] <= 5.0 + 1e-9  # 8 am to 1 pm
    after = client.get("/next").get_data(as_text=True)
    today = after.split('class="trip-today"')[1].split("</section>")[0]
    assert today.count('<article class="outing">') == 1
    assert re.search(
        r'<p class="kicker">Outing \d+ · ' + wording.leaving_kicker(), today
    ), "the card says it is the last day"
    if any(leg["mode"] == "plane" for leg in row["legs"] if leg["to"] == "home"):
        assert today.index('<article class="outing">') < today.index(
            'class="flight-card"'
        )  # birding first, then the flight
    # the year line, when said, is Year's number, which counts the trip as Next shows it, this outing included
    from bigbird.website.year_page import year_total

    year = year_total(app, read_saved(app.config["SETUP"]))
    assert 'class="small year-line"' not in after or "about {} species".format(int(round(year))) in page_text(
        client.get("/next")
    )
    numbers = [int(n) for n in re.findall(r'<p class="kicker">Outing (\d+)', after)]
    assert len(numbers) == len(set(numbers))
    assert int(re.search(r"Outing (\d+) · " + wording.leaving_kicker(), after).group(1)) == max(numbers)
    printed = client.get("/trip/{}?print=1".format(row["number"]))
    assert wording.leaving_kicker() in page_text(printed) and all(
        stop in page_text(printed) for stop in card["outing"]["stops"]
    )


# for the rest-of-trip tests: a trip of the toy plan with an outing day of a stay after its first day and at least one
# later outing day. Returns (row, the day, the later day)
def trip_with_a_later_day(season):
    for row in [row for row in year_timeline(season) if row["kind"] == "trip"]:
        days = sorted(
            outing["date"]
            for stay in row["stay_data"]
            for outing in stay.get("outings", [])
            if outing["date"] and outing["stops"] and outing["date"] > row["first"]
        )
        if len(days) >= 2:
            return row, days[0], days[1:]
    return None


def test_update_the_rest_of_this_trip_plans_every_day_left(tmp_path, continent):
    """ "Update the rest of this trip" plans every outing day left again, not only today.

    Today's sightings change a later day's plan; the flights, the dates and the places slept stay. The days planned
    again are saved, so a reload and the PDF show them. On a trip day Next opens with its kind tag, today's card first
    and open, and every other day as one line.
    """
    from bigbird.website.today_page import trip_day_context, trip_today

    client, app = planned_site(tmp_path, continent)
    saved = read_saved(app.config["SETUP"])
    found = trip_with_a_later_day(saved["year_plan"]["season"])
    assert found, "the toy plan has no trip with two outing days after its first"
    row, today, later = found
    when = datetime.date.fromisoformat(today)
    app.config["NOW"] = lambda: datetime.datetime.combine(when, datetime.time(7, 0))
    html = client.get("/next").get_data(as_text=True)
    on_trip = trip_today(app, read_saved(app.config["SETUP"]))
    # the kind tag, today first and open, every other day one line, each flight one line
    tag = wording.kind_trip_day(on_trip["day_number"], on_trip["days"], on_trip["trip"]["places"])
    assert "<b>{}</b> · {}".format(*tag) in html
    assert html.index('class="trip-today"') < html.index('class="day-rows"')
    flights = sum(
        1 for day in on_trip["trip"]["days"] if day["date"] != today for leg in day["travel"] if leg["mode"] == "plane"
    )
    assert html.count('class="day-fold flight-fold"') == flights
    outings = sum(1 for day in on_trip["trip"]["days"] if day["date"] != today and day["outing"])
    assert len(re.findall(r'<details class="day-fold( done)?">', html)) == outings
    assert 'class="day-line now" aria-current="date"' in html
    before = trip_day_context(app, read_saved(app.config["SETUP"]), on_trip)["trip"]["days"]
    planned = {day["date"]: day for day in before}
    # today's luck: the later days' targets seen today
    lucky = sorted(
        set(
            target["species"]
            for day in before
            if day["date"] in later and day["outing"]
            for target in day["outing"]["targets"][:6]
        )
    )
    assert lucky, "the later days have no targets"
    client.post("/next", data={"action": "replan", "seen": lucky})
    saved = read_saved(app.config["SETUP"])
    assert saved["trip_replan"]["first"] == row["first"] and saved["trip_replan"]["made"] == today
    cards = {card["date"]: card for card in saved["trip_replan"]["days"]}
    assert today in cards and set(later) <= set(cards)
    changed = [
        date
        for date in later
        if cards[date]["outing"] is None
        or cards[date]["outing"]["stops"] != planned[date]["outing"]["stops"]
        or [t["species"] for t in cards[date]["outing"]["targets"]]
        != [t["species"] for t in planned[date]["outing"]["targets"]]
    ]
    assert changed, "today's luck changed no later day"
    for date in later:
        if cards[date]["outing"] is not None:
            assert cards[date]["outing"]["place"] == planned[date]["outing"]["place"]  # the same place slept
            assert not set(lucky) & set(
                t["species"] for t in cards[date]["outing"]["targets"]
            )  # seen, so no longer a target
    after = trip_day_context(app, read_saved(app.config["SETUP"]), trip_today(app, read_saved(app.config["SETUP"])))[
        "trip"
    ]["days"]
    assert [day["date"] for day in after] == [day["date"] for day in before]  # the same dates
    assert [day["travel"] for day in after] == [day["travel"] for day in before]  # the same flights and drives
    # a reload and the PDF show the days planned again
    date = changed[0]
    if cards[date]["outing"] is not None:
        stops = cards[date]["outing"]["stops"]
        assert all(stop in page_text(client.get("/next")) for stop in stops)
        assert all(stop in page_text(client.get("/trip/{}?print=1".format(row["number"]))) for stop in stops)
    # the trip's own page is the same page while it is under way
    assert "<b>{}</b> · {}".format(*tag) in client.get("/trip/{}".format(row["number"])).get_data(as_text=True)
    # Clear today goes back to the trip's plan
    client.post("/next", data={"action": "clear"})
    assert read_saved(app.config["SETUP"])["trip_replan"] is None


def test_a_trip_not_begun_has_its_kind_tag_and_its_own_controls(tmp_path, continent):
    """A trip not begun has its kind tag and its own controls.

    "I've booked this" keeps it (trips.kept). "Skip this trip" shows only before the trip starts and asks once on a
    booked trip; once under way, "I didn't go on this trip" is offered instead.
    """
    client, app = planned_site(tmp_path, continent)
    saved = read_saved(app.config["SETUP"])
    row = [row for row in year_timeline(saved["year_plan"]["season"]) if row["kind"] == "trip"][0]
    html = client.get("/trip/{}".format(row["number"])).get_data(as_text=True)
    tag = wording.kind_trip(
        row["first"], row["last"], app.config["NOW"]().date(), [stay["hub"] for stay in row["stays"]]
    )
    assert "<b>{}</b> · {}".format(*tag) in html
    assert (
        wording.booked_button() in html and wording.skip_this_trip() in html and wording.skip_trip_button() not in html
    )
    assert "outing days, not kept" not in html and "Change this trip" not in html
    client.post("/trip/{}/booked".format(row["number"]), data={"booked": "yes"})
    assert read_saved(app.config["SETUP"])["trips"]["kept"]
    html = client.get("/trip/{}".format(row["number"])).get_data(as_text=True)
    # booked, Skip this trip still shows and asks once on the page; Keep it changes nothing, Skip it skips the trip and
    # unbooks it
    number = row["number"]
    assert 'aria-pressed="true"' in html and 'class="skip-trip"' in html and wording.skip_this_trip() in html
    asked = client.post("/trip/{}/skip".format(number), data={})
    assert "confirm_skip=1" in asked.headers["Location"] and not (
        read_saved(app.config["SETUP"])["trips"].get("skipped")
    )
    html = client.get(asked.headers["Location"]).get_data(as_text=True)
    assert wording.skip_booked_question() in html and wording.skip_it() in html and wording.keep_it() in html
    assert wording.skip_booked_hint() in html
    assert 'href="/trip/{}">{}'.format(number, wording.keep_it()) in html
    assert read_saved(app.config["SETUP"])["trips"]["kept"][0]["booked"] is True
    client.post("/trip/{}/skip".format(number), data={"confirm": "yes"})
    trips = read_saved(app.config["SETUP"])["trips"]
    assert [entry["first"] for entry in trips["skipped"]] == [row["first"]] and "kept" not in trips


# a few real hubs, as the website tells the words once it loads them (bigbird/wording/trip_names.py)
def know_some_hubs():
    hubs = [
        ("tx-brownsville", "Brownsville and South Padre Island", "US-TX", 26.1, -97.3),
        ("tx-hidalgo", "Hidalgo County, TX", "US-TX", 26.1, -98.0),
        ("in-vanderburgh", "Evansville, IN", "US-IN", 38.0, -87.6),
        ("az-chiricahuas", "Portal and the Chiricahuas, AZ", "US-AZ", 31.9, -109.3),
        ("hi-kauai", "Kauai", "US-HI", 22.1, -159.5),
        ("ca-eastern-sierra", "Eastern Sierra and Mono Lake", "US-CA", 37.9, -119.1),
        ("ca-stanislaus", "Stanislaus County, CA", "US-CA", 37.6, -121.0),
    ]
    wording.know_hubs([SimpleNamespace(id=i, name=n, region=r, latitude=la, longitude=lo) for i, n, r, la, lo in hubs])
    # A California home, whatever home an earlier test's request left (the website sets it on every request).
    from bigbird.wording import trip_names

    trip_names.HOME_REGIONS.clear()
    trip_names.HOME_REGIONS.add("US-CA")


def test_the_kind_tags_words():
    know_some_hubs()
    assert wording.kind_outing(0) == ("Today", "an outing near home")
    assert wording.kind_trip_day(3, 7, ["Brownsville and South Padre Island", "Hidalgo County, TX"]) == (
        "Day 3 of 7",
        "your South Texas trip",
    )
    today = datetime.date(2027, 4, 29)
    assert wording.kind_trip("2027-05-01", "2027-05-07", today, ["Brownsville and South Padre Island"]) == (
        "In 2 days",
        "your South Texas trip",
    )
    assert wording.kind_trip("2027-04-30", "2027-05-07", today, ["Kauai"])[0] == "Tomorrow"
    assert wording.kind_trip("2027-06-01", "2027-06-07", today, ["Kauai"])[0] == "Tue Jun 1, in 4 weeks"


def test_a_trip_is_named_by_at_most_two_regions():
    """A trip is named by at most two regions in trip order: a well-known region where one fits, else the state.

    At home in California a trip keeps its own place's name, and a place the words do not know keeps its own.
    """
    know_some_hubs()
    assert (
        wording.trip_name(["Brownsville and South Padre Island", "Hidalgo County, TX", "Evansville, IN"])
        == "South Texas, with a stop in Indiana"
    )
    assert wording.trip_name(["Portal and the Chiricahuas, AZ", "Kauai"]) == "Southeast Arizona, with a stop in Kauai"
    assert (
        wording.trip_name(["Kauai", "Evansville, IN", "Portal and the Chiricahuas, AZ"])
        == "Kauai, with a stop in Indiana"
    )
    # never the home's own state: a Seattle home's Washington trip is named by its place
    from bigbird.wording import trip_names

    try:
        trip_names.know_home((38.1, -87.5))  # an Evansville home: an Indiana trip is named by its place
        assert wording.trip_name(["Evansville, IN"]) == "Evansville"
    finally:
        trip_names.HOME_REGIONS.clear()
        trip_names.HOME_REGIONS.add("US-CA")
    assert wording.trip_name(["Eastern Sierra and Mono Lake"]) == "Eastern Sierra"
    assert wording.trip_name(["Stanislaus County, CA"]) == "Stanislaus County"
    assert wording.trip_name(["Toy Gulf"]) == "Toy Gulf"
    full = ["Brownsville and South Padre Island", "Hidalgo County, TX", "Evansville, IN"]
    assert (
        wording.trip_line(1, full, ["car", "plane"])
        == "Brownsville and South Padre Island, Hidalgo County, TX and Evansville, IN, by car and plane."
    )


def test_alternative_outings_this_week_are_read_only(tmp_path):
    """Year's alternative outings this week are read only: places, drive time and new birds, no reasons or costs."""
    client, app = toy_site(tmp_path)
    html = client.get("/next?plan=1").get_data(as_text=True)
    assert "Most hours" not in html and 'value="hours"' not in html  # Next's two times set the hours
    year = client.get("/year?plan=1&open=now").get_data(as_text=True)
    assert 'id="other-outings"' in year
    assert "<summary>Alternative outings this week</summary>" in year and "Other outings this week" not in year
    others = year.split('id="other-outings"')[1].split("</details>")[0]
    assert (
        " driving" in others
        and "door to door" not in others
        and "$" not in others
        and "already in your plan" not in others
    )


def test_next_s_two_times_allow_up_to_ten_hours(tmp_path):
    """Next's two times set today's hours, up to 10 h; every later week keeps My Setup's default."""
    from bigbird.website.today_page import today_clock

    client, app = toy_site(tmp_path, profile_changes={"outing_hours_limit": 3.0})
    assert "Most hours" not in page_text(client.get("/next?plan=1"))
    client.post("/next", data={"leaving": "08:00", "home_by": "19:00"})
    clock = today_clock(
        datetime.datetime(2026, 9, 10, 7, 0),
        {"leaving": "08:00", "home_by": "19:00"},
        {"problem": SimpleNamespace(profile=SimpleNamespace(outing_hours_limit=3.0))},
        {"outings": []},
    )
    assert clock["hours_left"] == 10.0
    text = page_text(client.get("/next?plan=1"))
    assert "Home at" in text and not (read_saved(app.config["SETUP"]).get("outings") or {}).get("hours")


def test_a_home_outing_card_has_no_buttons_only_its_calendar_line(tmp_path):
    """A home outing's card has no buttons, only a line to My Setup's calendar, on Next and on Year's this-week card."""
    client, app = toy_site(tmp_path)
    for address in ["/next?plan=1", "/year?plan=1&open=now"]:
        html = client.get(address).get_data(as_text=True)
        assert 'class="outing-buttons"' not in html and 'action="/outing/' not in html, address
        assert 'class="hint outing-calendar no-print"' in html and 'href="/setup#calendar"' in html, address


def test_the_trip_under_way_has_one_set_of_numbers(tmp_path, continent):
    """A trip under way has one set of numbers.

    Year's trip number is the sum of the trip's days as Next shows them and no week's share is more than it; the PDF's
    header says it and its outings; Next's year line is Year's Dec 31 number.
    """
    from bigbird.website.today_page import rows_if_ready, trip_day_context, trip_today
    from bigbird.website.year_page import year_total

    client, app = planned_site(tmp_path, continent)
    found = trip_with_a_later_day(read_saved(app.config["SETUP"])["year_plan"]["season"])
    assert found, "the toy plan has no trip with two outing days after its first"
    row, earlier, later = found
    when = datetime.date.fromisoformat(later[0])
    app.config["NOW"] = lambda: datetime.datetime.combine(when, datetime.time(7, 0))
    client.get("/next")
    client.post("/next", data={"action": "not_done", "day": earlier})
    if len(later) > 1:
        client.post("/outing/{}".format(later[-1]), data={"action": "skip", "back": "/next"})
    saved = read_saved(app.config["SETUP"])
    card = next(card for card in saved["trip_replan"]["days"] if card["outing"] and card["date"] >= later[0])
    seen = [target["species"] for target in card["outing"]["targets"][:2]]
    client.post("/next", data={"action": "replan", "leaving": "07:00", "back_by": "15:00", "seen": seen})
    saved = read_saved(app.config["SETUP"])
    page = trip_day_context(app, saved, trip_today(app, saved))
    days_sum = sum(day["outing"]["new"] for day in page["trip"]["days"] if day["outing"])
    shown = rows_if_ready(app, saved)
    items = [
        item
        for week in shown["weeks"]
        for item in week["items"]
        if item["kind"] == "trip" and item["trip"]["number"] == row["number"]
    ]
    whole = items[0]["trip"]["new"]
    assert abs(whole - days_sum) < 0.01  # Year's trip number is Next's days' sum
    assert all(item["new"] <= whole + 0.01 for item in items)  # a week's share never more than the whole trip
    printed = page_text(client.get("/trip/{}?print=1".format(row["number"])))
    assert wording.about(days_sum) in printed
    assert (
        wording.trip_outings(
            sum(1 for day in page["trip"]["days"] if day["outing"]),
            page["trip"]["outing_hours"],
            page["trip"]["outing_stops"],
        )
        in printed
    )
    year = year_total(app, saved)
    assert page["year_now"] == year
    assert "about {} species".format(int(round(year))) in page_text(client.get("/next"))
    seen_list = len(saved["situation"].get("species_seen", []))
    assert "{} new birds expected by Dec 31".format(int(round(year - seen_list))) in page_text(
        client.get("/year?plan=1")
    )


def test_after_todays_outing_is_done_the_trip_day_says_only_what_still_applies(tmp_path, continent):
    """After today's trip outing is ticked done, the trip day says only what still applies.

    The card no longer says "planned again today"; the form to plan the rest of the trip asks no times and plans the
    days after today; a trip under way or booked offers no "Find flights"; the save bar's buttons wrap together, never
    over its "Unsaved changes".
    """
    import os

    from bigbird.website.today_page import trip_day_context, trip_today

    client, app = planned_site(tmp_path, continent)
    season = read_saved(app.config["SETUP"])["year_plan"]["season"]
    found = trip_with_a_later_day(season)
    assert found, "the toy plan has no trip with two outing days after its first"
    row, _, later = found
    later_trip = next(
        (
            other
            for other in year_timeline(season)
            if other["kind"] == "trip"
            and other["first"] > row["last"]
            and any(leg["mode"] == "plane" for leg in other["legs"])
        ),
        None,
    )
    card = None
    for day in later:  # the first of them whose outing, planned again that morning, there is
        app.config["NOW"] = lambda day=day: datetime.datetime.combine(
            datetime.date.fromisoformat(day), datetime.time(7, 0)
        )
        client.get("/next")
        saved = read_saved(app.config["SETUP"])
        card = trip_day_context(app, saved, trip_today(app, saved))["card"]
        if card is not None:
            break
    assert card is not None and card["outing"].get("replanned")
    html = client.get("/next").get_data(as_text=True)
    assert 'name="back_by"' in html
    write_saved(
        app.config["SETUP"],
        with_done(read_saved(app.config["SETUP"]), day, card["outing"]["stops"], True, row["first"]),
    )
    html = client.get("/next").get_data(as_text=True)
    today = html.split('class="trip-today"')[1].split("</section>")[0]
    assert "planned again today" not in today
    assert 'name="back_by"' not in html and 'name="leaving"' not in html
    assert wording.today_done_update_hint() in html.replace("&rsquo;", "’").replace("&#39;", "'")
    if any(leg["mode"] == "plane" for leg in row["legs"]):
        assert wording.flight_kicker() in html and wording.find_flights() not in html
    if later_trip is not None:
        assert wording.find_flights() in client.get("/trip/{}".format(later_trip["number"])).get_data(as_text=True)
    with open(
        os.path.join(os.path.dirname(__file__), "..", "website", "templates", "base.html"), encoding="utf-8"
    ) as f:
        assert '<div class="save-bar-buttons">' in f.read()


def test_the_trip_pdf_marks_todays_outing_done_and_keeps_target_tables_whole(tmp_path, continent):
    """The trip's PDF marks an outing ticked done and keeps each target table on one page."""
    client, app = planned_site(tmp_path, continent)
    found = trip_with_a_later_day(read_saved(app.config["SETUP"])["year_plan"]["season"])
    assert found, "the toy plan has no trip with two outing days after its first"
    row, today, _ = found
    when = datetime.date.fromisoformat(today)
    app.config["NOW"] = lambda: datetime.datetime.combine(when, datetime.time(7, 0))
    printed = "/trip/{}?print=1".format(row["number"])
    assert wording.printed_done_line() not in page_text(client.get(printed))
    from bigbird.website.today_page import trip_day_context, trip_today

    client.get("/next")
    saved = read_saved(app.config["SETUP"])
    stops = trip_day_context(app, saved, trip_today(app, saved))["card"]["outing"]["stops"]
    write_saved(app.config["SETUP"], with_done(saved, today, stops, True, row["first"]))
    body = client.get(printed).get_data(as_text=True)
    assert page_text(client.get(printed)).count(wording.printed_done_line()) == 1
    card = body.split(wording.printed_done_line())[0].rsplit('<article class="outing">', 1)[1]
    assert wording.day(today) in card  # on today's card
    style = open(os.path.join(os.path.dirname(__file__), "..", "website", "static", "style.css")).read()
    printing = style.split("@media print", 1)[1]
    assert ".outing table.targets { break-inside: avoid; }" in printing
    assert ".outing table.targets.continued { break-before: avoid; }" in printing
