"""What changes where (bigbird/website/changes.py, my_setup.py's calendar and outings).

My Setup's calendar (busy, free, usual), an outing's own controls (hours, Done, Rest this day), a trip's ("I've booked
this", "Skip this trip"), the line after each change, and an older setup moved into the new shape. On the toy world (the
home plan) and the toy continent (the year plan with trips).
"""

import datetime
import html as html_text
import re

from bigbird import screens, wording
from bigbird.inputs import MOST_OUTINGS_A_WEEK, UserProfile
from bigbird.names import to_model
from bigbird.situation import year_and_week
from bigbird.tests.test_trip_page import planned_site
from bigbird.tests.test_website import NOW, setup_form, toy_site
from bigbird.tests.test_website import page_text as page_words
from bigbird.tests.test_year_with_trips import continent  # noqa: F401 (the module's fixture)
from bigbird.website import year_plan
from bigbird.website.changes import booked_conflict, calendar_change, year_key
from bigbird.website.my_setup import as_of, normalized, profile_and_situation, read_saved, with_done, write_saved
from bigbird.website.year_page import year_timeline

TODAY = NOW.date()  # Thu Sep 10 2026, the first day of the planner week Sep 10-16


def page_text(response):
    # links end before their full stop, so the words close up the same way a reader sees them
    return re.sub(r" ([.,:])", r"\1", page_words(response))


def iso(day):
    return day.isoformat()


def later(days):
    return iso(TODAY + datetime.timedelta(days=days))


def week_outings(app):
    """This week's home outings as the site plans them now: [(day, the outing's hour limit)]."""
    saved = as_of(read_saved(app.config["SETUP"]), TODAY)[0]
    profile_values, situation = profile_and_situation(saved, TODAY)
    situation_info, week_plan = screens.plan_with(app.config["TABLES"], UserProfile(profile_values), situation)
    data = to_model(screens.weekend(situation_info, week_plan))
    return [(str(outing["day"]), outing.get("hours_limit")) for outing in data["outings"]], situation_info, week_plan


def test_the_old_outing_days_and_trip_days_migrate():
    """An older setup file loads into the new shape with nothing lost.

    The outing days chosen on Change this week keep their outings (the week's other days busy, a day beyond the default
    free), their hours become the outings' own, a trip's unticked outing days become rest days, and a kept trip is booked.
    """
    old = {
        "profile": {"outings_per_week": 1, "outing_hours_limit": 8.0},
        "money_left": None,
        "week_start": "2026-09-10",
        "situation": {
            "species_seen": [],
            "trip_dates": ["2026-09-12", "2026-09-15"],
            "trip_hours": [5.0, 8.0],
            "outings_this_week": 2,
        },
        "trips": {
            "regions": None,
            "modes": ["car"],
            "free_days": ["2026-12-08"],
            "kept": [
                {
                    "first": "2026-12-06",
                    "stays": [{"week": 50, "hub": "gulf", "days": 2, "package": 0}],
                    "home_before": [],
                }
            ],
        },
    }
    saved = normalized(old)
    assert saved["outings"]["rest"] == ["2026-12-08"] and "free_days" not in saved["trips"]
    assert saved["trips"]["kept"][0]["booked"] is True
    assert saved["outings"]["hours"] == {"2026-09-12": 5.0, "2026-09-15": 8.0}
    assert saved["calendar"]["free"] == ["2026-09-15"]  # 2 days chosen, 1 by default: the later one is the extra
    assert saved["calendar"]["busy"] == ["2026-09-10", "2026-09-11", "2026-09-13", "2026-09-14", "2026-09-16"]
    for key in ["trip_dates", "trip_hours", "outings_this_week"]:
        assert key not in saved["situation"]
    # planned: the two outings stay on the days chosen, with their hours
    _, situation = profile_and_situation(saved, TODAY)
    assert situation["trip_dates"] == ["2026-09-12", "2026-09-15"] and situation["trip_hours"] == [5.0, 8.0]
    assert situation["outings_this_week"] == 2
    assert set(situation["days_away"]) == set(saved["calendar"]["busy"])
    # the year plan gets the rest day as a stay day
    saved.update(where_you_bird="trips", profile=dict(saved["profile"], home_latitude=37.43, home_longitude=-122.17))
    values, _ = year_plan.continental_inputs(saved, datetime.date(2026, 11, 1), ["bay"])
    assert values["calendar"]["2026-12-08"] == "stay"
    assert normalized(saved) == saved  # loading again changes nothing


def test_a_busy_day_moves_the_outing_off_it(tmp_path):
    """A busy day set in My Setup moves this week's outing off it; back to usual, the outing may come back."""
    client, app = toy_site(tmp_path)
    outings, _, _ = week_outings(app)
    day = outings[0][0]
    client.post("/setup", data=setup_form(calendar_busy=day, calendar_free=""))
    assert read_saved(app.config["SETUP"])["calendar"] == {"busy": [day], "free": []}
    after, _, _ = week_outings(app)
    assert day not in [found for found, _ in after]
    client.post("/setup", data=setup_form(calendar_busy="", calendar_free=""))
    assert read_saved(app.config["SETUP"])["calendar"] == {"busy": [], "free": []}
    # the card's one line points to the calendar
    assert "Mark the day busy in your calendar" in page_text(client.get("/year?plan=1&open=now"))


def test_the_last_day_at_home_made_busy_leaves_no_outing(tmp_path):
    """The week's last day at home made busy leaves no outing that week, and the line says so."""
    client, app = toy_site(tmp_path)
    saved = read_saved(app.config["SETUP"])
    saved["calendar"] = {"busy": [later(days) for days in range(1, 7)], "free": []}
    write_saved(app.config["SETUP"], saved)
    assert [day for day, _ in week_outings(app)[0]] == [TODAY.isoformat()]
    client.post(
        "/setup",
        data=setup_form(
            calendar_busy=",".join([TODAY.isoformat()] + [later(days) for days in range(1, 7)]), calendar_free=""
        ),
    )
    assert client.get("/year?plan=1&open=now").status_code == 200
    assert read_saved(app.config["SETUP"])["outings"].get("planned", {}) == {}  # no outing left this week


def test_a_week_with_no_day_at_home_never_says_its_outings_are_done(tmp_path):
    """A week with no day at home left and none done says what is true, not that its outings are done."""
    client, app = toy_site(tmp_path)
    saved = read_saved(app.config["SETUP"])
    saved["calendar"] = {"busy": [later(days) for days in range(0, 7)], "free": []}
    write_saved(app.config["SETUP"], saved)
    text = page_text(client.get("/year?plan=1&open=now"))
    assert not re.search(
        r"(is|are) done", text.split("Thu Sep 17 – Wed Sep 23")[0]
    )  # no line says the week's outings are done
    # a home-area-only birder's week never mentions trips
    assert (
        "No outing near home this week. Every day left this week is busy or skipped. Your next outing near home "
        "is in the week of Sep 17–23."
        in text
        and "trip" not in text.split("Thu Sep 17 – Wed Sep 23")[0].lower()
    )
    # a year planned all away (no later outing near home)
    assert wording.no_outing({"kind": "no day", "no_day": {"next_outing": None}}) == (
        "No outing near home this week",
        "Every day left this week is on a trip, busy or skipped. No outing near home is planned " "this year.",
    )


def test_a_free_day_adds_an_outing(tmp_path):
    """A free day adds an outing: this week on the free day, a later week in the home plan."""
    client, app = toy_site(tmp_path, {"annual_budget_dollars": None})  # money never holds an outing back
    before, situation_info, week_plan = week_outings(app)
    assert len(before) == 1  # the default, 1 a week
    free = later(2)  # Sat Sep 12
    client.post("/setup", data=setup_form(money="none", money_left="", calendar_busy="", calendar_free=free))
    after, _, _ = week_outings(app)
    assert len(after) == 2 and free in [day for day, _ in after]
    # a later week: one outing more there (the planner's week_outings_more), the home plan's other weeks unchanged
    _, week = year_and_week(later(14))
    plain = len(week_plan["plan"].get(week, []))
    client.post(
        "/setup",
        data=setup_form(money="none", money_left="", calendar_busy="", calendar_free=",".join([free, later(14)])),
    )
    saved = as_of(read_saved(app.config["SETUP"]), TODAY)[0]
    say = year_plan.year_say(app, saved)
    assert say["week_more"] == {week: 1}
    profile_values, situation = profile_and_situation(saved, TODAY)
    _, plan = screens.plan_with(app.config["TABLES"], UserProfile(profile_values), situation, year=say)
    assert len(plan["plan"].get(week, [])) == plain + 1


def test_this_weeks_outings_every_combination():
    """This week's number of outings for a default of 1 to 3, 0 to 3 done and 0 to 3 free days later.

    The week has the default plus one per free day, never fewer than are done and never more than MOST_OUTINGS_A_WEEK. The
    free days hold the outings still to plan (the latest dropped first when there are too many); a busy day is never planned.
    """
    done_days, free_days = [later(0), later(1), later(2)], [later(3), later(4), later(5)]
    for default in [1, 2, 3]:
        for done in range(4):
            for free in range(4):
                saved = normalized(
                    {
                        "profile": {"outings_per_week": default, "outing_hours_limit": 8.0},
                        "money_left": None,
                        "week_start": TODAY.isoformat(),
                        "situation": {"species_seen": []},
                        "calendar": {"busy": [later(6)], "free": free_days[:free]},
                        "outings": {"done": {day: ["Bayshore Marsh"] for day in done_days[:done]}},
                    }
                )
                _, situation = profile_and_situation(saved, TODAY)
                case = (default, done, free)
                allowed = min(max(default + free, done), MOST_OUTINGS_A_WEEK)
                assert situation.get("outings_this_week", default) == allowed, case
                assert len(situation.get("done_this_week", [])) == done, case
                assert situation.get("trip_dates", []) == free_days[:free][: max(allowed - done, 0)], case
                assert later(6) in situation["days_away"], case


def test_two_outings_in_one_week_keep_different_hours(tmp_path):
    """Two outings in one week keep different hours, each set on its own card."""
    client, app = toy_site(tmp_path, profile_changes={"outings_per_week": 2, "annual_budget_dollars": None})
    outings, _, _ = week_outings(app)
    assert len(outings) == 2
    first, second = outings[0][0], outings[1][0]
    saved = read_saved(app.config["SETUP"])
    saved["outings"]["hours"] = {first: 6.0}  # an outing's own hours (Next's two times save them)
    write_saved(app.config["SETUP"], saved)
    _, situation = profile_and_situation(as_of(read_saved(app.config["SETUP"]), TODAY)[0], TODAY)
    assert dict(zip(situation["trip_dates"], situation["trip_hours"]))[first] == 6.0
    after, situation_info, _ = week_outings(app)
    hours = dict(zip([day for day, _ in after], situation_info["state"].hours_limits or [8.0, 8.0]))
    assert hours[first] == 6.0 and hours.get(second, 8.0) == 8.0
    assert "Most hours" not in client.get("/year?plan=1&open=now").get_data(as_text=True)


def test_a_passed_outing_counts_as_done_unless_its_day_is_busy(tmp_path):
    """A planned outing whose day has passed counts as done, unless the day is marked busy afterwards.

    Year and Next remember this week's planned outings, the next day's first load counts the passed one done, and the week
    plans no more. A day marked busy afterwards was not birded, so its outing comes back to another day.
    """
    client, app = toy_site(tmp_path)
    page = client.get("/year?plan=1&open=now").get_data(as_text=True)
    assert "I did this outing" not in page and "Skip this outing" not in page and "Can’t go this day" not in page
    planned = read_saved(app.config["SETUP"])["outings"]["planned"]
    day = sorted(planned)[0]
    tomorrow = datetime.date.fromisoformat(day) + datetime.timedelta(days=1)
    saved, changed = as_of(read_saved(app.config["SETUP"]), tomorrow)
    assert changed and saved["outings"]["done"] == {day: planned[day]} and day not in saved["outings"]["planned"]
    _, situation = profile_and_situation(saved, tomorrow)
    assert situation["done_this_week"] == [planned[day]]
    # marked busy afterwards: not birded, the done outing goes
    unmarked, refused = calendar_change(saved, {day: "busy"})
    assert refused is None and unmarked["outings"]["done"] == {}
    # a day already busy is never counted done
    busy = dict(read_saved(app.config["SETUP"]), calendar={"busy": [day], "free": []})
    assert as_of(busy, tomorrow)[0]["outings"]["done"] == {}


def test_the_done_line_names_the_stops_in_the_order_birded(tmp_path):
    """Year's done line names the stops in the order birded, not sorted by name."""
    client, app = toy_site(tmp_path)
    stops = ["Neighborhood Park", "Distant Point"]
    write_saved(app.config["SETUP"], with_done(read_saved(app.config["SETUP"]), TODAY.isoformat(), stops, True))
    assert read_saved(app.config["SETUP"])["outings"]["done"] == {TODAY.isoformat(): stops}
    assert wording.outing_gone_line("done", TODAY.isoformat(), stops) in page_text(client.get("/year?plan=1&open=now"))
    assert "Neighborhood Park → Distant Point" in wording.outing_gone_line("done", TODAY.isoformat(), stops)


def test_my_setup_shows_the_calendar(tmp_path):
    """My Setup's calendar shows the months from this one and the marks as saved; Plan an outing today is a free day."""
    client, app = toy_site(tmp_path)
    client.post("/setup", data=setup_form(calendar_busy=later(3), calendar_free=""))
    html = client.get("/setup").get_data(as_text=True)
    assert 'id="calendar"' in html and 'name="calendar_busy" value="{}"'.format(later(3)) in html
    assert 'data-day="{}" data-state="busy"'.format(later(3)) in html
    assert "September" in html and "December" in html and "August" not in html
    assert (
        ">More</summary>" not in html.split('id="calendar"')[0].split("Outings from home")[1]
    )  # no More fold (point 13)
    assert wording.near_home_travel_label() in html


def test_a_booked_trips_day_cannot_be_busy(tmp_path):
    """ "Can't go this day" on a booked trip's day is refused with one line naming the trip.

    My Setup's calendar unbooks it instead (test_a_booked_day_marked_busy_unbooks_its_trip_on_save).
    """
    saved = {
        "calendar": {"busy": [], "free": []},
        "trips": {
            "kept": [
                {
                    "first": "2027-04-24",
                    "last": "2027-04-27",
                    "places": ["Kauai"],
                    "booked": True,
                    "stays": [],
                    "home_before": [],
                }
            ]
        },
    }
    unchanged, refused = calendar_change(saved, {"2027-04-25": "busy"})
    assert (
        unchanged is saved
        and wording.calendar_refused(refused)
        == "You’ve booked your Kauai trip, Apr 24–27. Skip the trip first, or skip that day’s outing."
    )
    assert calendar_change(saved, {"2027-04-28": "busy"})[1] is None
    held = {"trips": {"kept": [dict(saved["trips"]["kept"][0], booked=False)]}}
    assert booked_conflict(held, ["2027-04-25"]) is None  # a trip held for a rest day is not booked


def test_trips_follow_the_calendar_and_the_trip_controls(tmp_path, continent):
    """On the toy continent, trips follow the calendar and the trip controls.

    A place's only outing on a trip can be rested, the place kept; I've booked this keeps the trip through a plan that would
    drop it, and a busy day on it is refused; a busy day keeps every unbooked trip off it.
    """
    client, app = planned_site(tmp_path, continent)
    saved = read_saved(app.config["SETUP"])
    season = saved["year_plan"]["season"]
    trip = [row for row in year_timeline(season) if row["kind"] == "trip"][0]
    stay = next(stay for stay in trip["stay_data"] if any(outing["date"] for outing in stay["outings"]))
    outing_day = next(outing["date"] for outing in stay["outings"] if outing["date"])
    assert stay["days"] == 1  # the toy plan's places have one birding day each
    # Skip this outing on a trip, when it is a place's only outing, makes a rest day: the place keeps its day in the trip
    # (the night there, the flights), only the outing goes, and the line says where the birder sleeps
    response = client.post("/outing/" + outing_day, data={"action": "skip", "back": "/trip/1"})
    saved = read_saved(app.config["SETUP"])
    assert saved["outings"]["rest"] == [outing_day] and saved["outings"]["rest_kept"] == [outing_day]
    assert all(s["days"] >= 1 for s in saved["trips"]["kept"][0]["stays"])
    line = page_text(client.get(response.headers["Location"]))
    # on a trip the card's skip is "Rest this day"; near home the card offers "Mark the day busy" (the macro is rendered
    # on its own, so no extra page load asks for a plan while the test goes on)
    with app.test_request_context("/trip/1"):
        from flask import render_template_string

        controls = '{% import "changes.html" as c with context %}{{ c.outing_controls(o) }}'
        on_trip = render_template_string(controls, o={"day": outing_day, "where": "trip"})
        near_home = render_template_string(controls, o={"day": outing_day, "where": "home"})
    assert wording.rest_this_day() in on_trip and "Mark the day busy" not in on_trip
    assert "Mark the day busy" in near_home and wording.rest_this_day() not in near_home
    assert "You’ll still sleep in {}. No outing is planned there that day.".format(stay["hub_name"]) in line
    client.post("/outing/" + outing_day, data={"action": "unskip", "back": "/trip/1"})
    saved = read_saved(app.config["SETUP"])
    assert saved["outings"]["rest"] == [] and not (saved.get("trips") or {}).get("kept")
    again = trip
    # I've booked this, then a busy day on it is refused, by the card and by My Setup
    client.post("/trip/1/booked", data={"booked": "yes"})
    saved = read_saved(app.config["SETUP"])
    assert saved["trips"]["kept"][0]["booked"] is True and saved["trips"]["kept"][0]["last"] == again["last"]
    # My Setup's Save without the calendar's line seen (no scripts: calendar_unbook empty) saves nothing and shows the line
    form = client.post(
        "/setup",
        data=setup_form(
            where_you_bird="trips",
            trip_regions_mode="all",
            trip_modes=["car", "plane"],
            money="none",
            calendar_busy=again["first"],
            calendar_free="",
        ),
    )
    assert form.status_code == 200 and "Saving unbooks your" in page_text(form)
    assert 'name="calendar_unbook" value="{}"'.format(again["first"]) in form.get_data(as_text=True)
    assert (
        read_saved(app.config["SETUP"])["calendar"]["busy"] == []
        and read_saved(app.config["SETUP"])["trips"]["kept"][0]["booked"]
    )
    # a plan that would drop it: every species already seen leaves no trip worth taking, but the booked one stays
    kept = year_plan.kept_stays(read_saved(app.config["SETUP"]), TODAY)
    values, situation = year_plan.continental_inputs(read_saved(app.config["SETUP"]), TODAY, ["bay"])
    names = list(season["trip_missing"]) + list(read_saved(app.config["SETUP"])["situation"].get("species_seen", []))
    situation = dict(situation, species_seen=sorted(set(names)))
    fresh = year_plan.YearPlanner(continent)
    unbooked = fresh.plan(values, situation)
    booked = year_plan.YearPlanner(continent).plan(values, situation, kept)

    def trips_of(found):
        return [[stay["hub"] for stay in row["stays"]] for row in year_timeline(found) if row["kind"] == "trip"]

    assert [stay["hub"] for stay in again["stays"]] in trips_of(booked)
    assert [stay["hub"] for stay in again["stays"]] not in trips_of(unbooked) or trips_of(unbooked) != trips_of(booked)
    # a busy day keeps every unbooked trip off it: the year plan's calendar has it as a home day
    client.post("/trip/1/booked", data={"booked": "no"})
    client.post("/outing/" + outing_day, data={"action": "unskip", "back": "/trip/1"})
    busy = again["first"]
    write_saved(app.config["SETUP"], calendar_change(read_saved(app.config["SETUP"]), {busy: "busy"})[0])
    saved = read_saved(app.config["SETUP"])
    assert saved["calendar"]["busy"] == [busy] and "kept" not in saved["trips"]
    values, _ = year_plan.continental_inputs(saved, TODAY, ["bay"])
    assert values["calendar"] == {busy: "home"}
    client.get("/year?plan=1")
    app.config["YEAR_PLANNER"].wait(180)
    season = read_saved(app.config["SETUP"])["year_plan"]["season"]
    for row in year_timeline(season):
        if row["kind"] == "trip":
            assert not row["first"] <= busy <= row["last"]


def test_a_booked_day_marked_busy_unbooks_its_trip_on_save(tmp_path, continent):
    """A booked trip's day marked busy in My Setup names the trip before anything is saved.

    A day put back takes the line away with nothing changed; Save unbooks the trip, saves the busy day and plans the year
    again, with no trip across it.
    """
    client, app = planned_site(tmp_path, continent)
    season = read_saved(app.config["SETUP"])["year_plan"]["season"]
    trip = [row for row in year_timeline(season) if row["kind"] == "trip"][0]
    client.post("/trip/1/booked", data={"booked": "yes"})
    booked = read_saved(app.config["SETUP"])
    assert booked["trips"]["kept"][0]["booked"] is True
    form = dict(
        where_you_bird="trips", trip_regions_mode="all", trip_modes=["car", "plane"], money="none", calendar_free=""
    )
    # the page: every booked trip has its line, hidden while no busy day falls in it
    html = client.get("/setup").get_data(as_text=True)
    line = wording.calendar_unbooks(
        {"places": [stay["hub_name"] for stay in trip["stay_data"]], "first": trip["first"], "last": trip["last"]}
    )
    shown = re.search(r'<p class="warn cal-unbook" data-trip="{}"( hidden)?>([^<]*)</p>'.format(trip["first"]), html)
    assert shown and shown.group(1) == " hidden" and 'data-booked="{}"'.format(trip["first"]) in html
    assert html_text.unescape(shown.group(2)) == line
    # the day put back before saving: nothing to unbook, nothing changes
    client.post("/setup", data=setup_form(calendar_busy="", calendar_unbook="", **form))
    assert read_saved(app.config["SETUP"])["trips"] == booked["trips"]
    # Save with the line seen: unbooked, the day busy, the year planned again
    key = year_key(app, read_saved(app.config["SETUP"]))
    response = client.post(
        "/setup", data=setup_form(calendar_busy=trip["first"], calendar_unbook=trip["first"], **form)
    )
    assert response.status_code == 302 and "year=1" in response.headers["Location"]
    saved = read_saved(app.config["SETUP"])
    assert saved["calendar"]["busy"] == [trip["first"]] and not saved["trips"].get("kept")
    assert year_key(app, saved) != key
    after = page_text(client.get(response.headers["Location"]))
    assert "trip, {}, is unbooked.".format(wording.date_range(trip["first"], trip["last"])) in after
    client.get("/year?plan=1")
    app.config["YEAR_PLANNER"].wait(180)
    season = read_saved(app.config["SETUP"])["year_plan"]["season"]
    for row in year_timeline(season):
        if row["kind"] == "trip":
            assert not row["first"] <= trip["first"] <= row["last"]


def test_skip_this_trip_before_it_starts(tmp_path, continent):
    """Skip this trip before it starts: its weeks are planned at home, and Year says so."""
    client, app = planned_site(tmp_path, continent)
    season = read_saved(app.config["SETUP"])["year_plan"]["season"]
    _trip = [row for row in year_timeline(season) if row["kind"] == "trip"][0]  # the plan has a trip
    assert wording.skip_this_trip() in page_text(client.get("/trip/1"))
    assert wording.skip_trip_button() not in page_text(client.get("/trip/1"))  # only one of the two shows
    response = client.post("/trip/1/skip")
    assert response.headers["Location"].startswith("/year")
    assert "Big Bird plans those weeks at home" in page_text(client.get(response.headers["Location"] + "&plan=1"))
    saved = read_saved(app.config["SETUP"])
    weeks = saved["trips"]["skipped"][0]["weeks"]
    kept = year_plan.kept_stays(saved, TODAY)
    assert [stay["week"] for stay in kept if stay.get("home")] == weeks
    client.get("/year?plan=1")
    app.config["YEAR_PLANNER"].wait(180)
    season = read_saved(app.config["SETUP"])["year_plan"]["season"]
    for row in year_timeline(season):
        if row["kind"] == "trip":
            assert not any(stay["week"] in weeks for stay in row["stay_data"])


def test_the_line_after_a_change_says_what_moved():
    """The line after a change names what else moved."""
    line = wording.change_line({"note": "busy", "day": "2027-05-08", "was": "2027-05-08", "now": "2027-05-09"})
    assert (
        line
        == "Sat May 8 is now busy in your [calendar](calendar). That week was planned again: its outing moved to Sun May 9."
    )
    assert (
        wording.week_moved(["2027-05-09"], ["2027-05-09"])
        == "Nothing else moved: this week’s outing is still on Sun May 9."
    )
    assert "now plans 2 outings" in wording.change_line(
        {"note": "free", "day": "2027-06-14", "count": "2", "last": "2027-06-17"}
    )
    assert (
        wording.change_line({"note": "calendar", "busy": "7", "free": "0", "usual": "1"})
        == "In your [calendar](calendar): 7 days busy and 1 day usual again."
    )


def test_the_calendar_and_outing_controls_words_follow_the_guide():
    """Labels without a full stop, sentences with one, no semicolon, "!", em dash or straight apostrophe, and no internal word."""
    labels = [
        wording.outing_hours_label(),
        wording.save_outing_hours(),
        wording.rest_this_day(),
        wording.didnt_do_outing(),
        wording.outing_back("rest"),
        wording.booked_button(),
        wording.skip_this_trip(),
        wording.calendar_label(),
        wording.calendar_mark_label(),
        wording.near_home_travel_label(),
        wording.calendar_earlier(),
        wording.calendar_later(),
    ]
    sentences = [wording.outing_controls_hint(keys) for keys in [["not_done"], ["rest"], ["not_done", "rest"]]]
    sentences += [wording.outing_calendar_line("2027-05-08")]
    sentences += [
        wording.outing_gone_line(kind, "2027-05-08", ["Shoreline Lake"]) for kind in ["done", "rest", "skipped"]
    ]
    sentences += [
        wording.booked_tip()[1],
        wording.skip_trip_tip()[1],
        wording.calendar_purpose(),
        wording.calendar_noscript(),
        wording.outings_hint(),
        wording.info("availability")[1],
        wording.calendar_unbooks({"places": ["Kauai"], "first": "2027-04-24", "last": "2027-04-27"}),
        wording.calendar_unbooked("Kauai|2027-04-24|2027-04-27"),
        wording.hours_hint(),
        wording.trips_planned(3),
        wording.calendar_refused("Kauai|2027-04-24|2027-04-27"),
    ]
    notes = [
        {"note": code, "day": "2027-05-08", "last": "2027-05-11", "trip": "Kauai", "hours": "6.0", "year": "1"}
        for code in [
            "busy",
            "free",
            "usual",
            "skip",
            "unskip",
            "rest",
            "unrest",
            "done",
            "undone",
            "planned_today",
            "hours",
            "booked",
            "unbooked",
            "skip_trip",
            "unskip_trip",
        ]
    ]
    sentences += [wording.change_line(note) for note in notes]
    sentences += [wording.change_line({"note": "rest_only", "day": "2027-05-04", "place": "Hidalgo County, TX"})]
    sentences += [wording.info(key)[1] for key in ["longest_trip", "max_trips", "default_outings", "default_hours"]]
    for text in labels + sentences:
        assert ";" not in text and "!" not in text and wording.EM_DASH not in text and "'" not in text, text
        assert text[0] == text[0].upper(), text
        assert not wording.internal_words(text), text  # the site's vocabulary (wording/vocabulary.py) holds too
        for word in ["stay", "hub", "package", "base"]:
            assert re.search(r"\b{}s?\b".format(word), text.lower()) is None, (word, text)  # "stays" too
    for text in labels:
        assert not text.endswith("."), text
    for text in sentences:
        assert text.endswith("."), text
    assert len(set(labels)) == len(labels)  # two actions never share a label
    for label in [
        wording.rest_this_day(),
        wording.didnt_do_outing(),
        wording.skip_this_trip(),
        wording.outing_hours_label(),
    ]:
        assert "this" in label.lower()  # a control names what it acts on


def test_a_save_from_an_out_of_date_tab_is_refused(tmp_path):
    """A save from a tab with an older version stamp is refused with the reload line; the year planner's own saves keep it."""
    client, app = toy_site(tmp_path)
    first_tab = client.get("/setup").get_data(as_text=True)
    stamp = re.search(r'name="setup_version" value="(\d+)"', first_tab).group(1)
    # the other tab saves: the stamp goes up by one
    client.post("/setup", data=setup_form(outings_per_week="2", setup_version=stamp))
    saved = read_saved(app.config["SETUP"])
    assert saved["version"] == int(stamp) + 1 and saved["profile"]["outings_per_week"] == 2
    # the first tab's save, with the old stamp: refused, the page says to reload, nothing saved
    response = client.post("/setup", data=setup_form(outings_per_week="3", setup_version=stamp, back="/setup"))
    assert response.status_code == 302
    assert "This page is out of date: reload it to see your latest setup." in page_text(
        client.get(response.headers["Location"])
    )
    assert read_saved(app.config["SETUP"])["profile"]["outings_per_week"] == 2
    # reloaded, the same save goes through
    fresh = re.search(r'name="setup_version" value="(\d+)"', client.get("/setup").get_data(as_text=True)).group(1)
    client.post("/setup", data=setup_form(outings_per_week="3", setup_version=fresh))
    assert read_saved(app.config["SETUP"])["profile"]["outings_per_week"] == 3
    # a save outside a page (the year planner's thread, or a page remembering the week's planned outings) keeps the stamp
    before = read_saved(app.config["SETUP"])
    write_saved(app.config["SETUP"], before)
    assert read_saved(app.config["SETUP"])["version"] == before["version"]
    client.get("/year?plan=1&open=now")
    assert read_saved(app.config["SETUP"])["version"] == before["version"]


def test_a_week_with_no_outing_says_why(tmp_path):
    """A week with no outing says why: the calendar, the money left, or nothing worth it."""
    client, app = toy_site(tmp_path, {"annual_budget_dollars": None})
    saved = read_saved(app.config["SETUP"])
    saved["calendar"] = {"busy": [later(days) for days in range(7, 14)], "free": []}  # the next week, Thu to Wed
    saved["money_left"] = None
    write_saved(app.config["SETUP"], saved)
    week = "w{}".format(year_and_week(later(7))[1])
    body = page_text(client.get("/year?plan=1&open=" + week))
    assert "No outing planned this week: every day of it is busy in your calendar." in body
    # with a money limit the plan spends: a later week it can't pay for says the money is spent
    saved["calendar"] = {"busy": [], "free": []}
    saved["money_left"] = 60.0
    write_saved(app.config["SETUP"], saved)
    body = page_text(client.get("/year?plan=1"))
    assert (
        "No outing planned this week: the money left is spent on earlier outings by then." in body
        or "Big Bird keeps the money for weeks where outings find more new birds" in body
    )
    assert "No outing planned this week." not in body
