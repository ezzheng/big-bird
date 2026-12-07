"""My Setup's "Where you bird", and the Year page with trips planned in the background (bigbird/website/year_plan.py).

On the toy continent the toy home (Stanford) and the toy regional hotspots are in its "bay" hub, so the home area is the bay.
"""

import json
import os

import numpy
import pytest

from bigbird import wording
from bigbird.tests import toy_world
from bigbird.tests.test_website import CAR_PROFILE, NOW, SITUATION, page_text, setup_form
from bigbird.tests.toy_continent import save_toy_continent
from bigbird.website import year_plan
from bigbird.website.app import create_app
from bigbird.website.my_setup import from_files, read_saved, write_saved
from bigbird.website.setup_page import ABA_CHECKLIST

# The ABA Checklist is copyrighted and not in the repository (README.md, Data).
needs_aba_checklist = pytest.mark.skipif(
    not os.path.exists(ABA_CHECKLIST), reason="needs the ABA Checklist in data/raw/aba_checklist_8.19/"
)


@pytest.fixture(scope="module")
def continent(tmp_path_factory):
    return save_toy_continent(str(tmp_path_factory.mktemp("continent") / "toy"))


def site(tmp_path, continent, planner=None):
    folder = toy_world.save_toy_world(str(tmp_path / "toy"))
    situation_file = str(tmp_path / "situation.json")
    with open(situation_file, "w") as f:
        json.dump(SITUATION, f)
    setup_file = str(tmp_path / "data" / "my_setup.json")
    write_saved(setup_file, from_files(CAR_PROFILE, situation_file, NOW.date()))
    app = create_app(folder, setup_file, now=lambda: NOW, continental=continent, year_planner=planner)
    return app.test_client(), app


def test_the_home_area_is_the_hubs_with_the_regional_hotspots(tmp_path, continent):
    from bigbird.continental.hubs import load_hub_catalog

    hubs = load_hub_catalog(os.path.join(continent, "hubs.json"))
    folder = toy_world.save_toy_world(str(tmp_path / "toy"))
    assert year_plan.home_area(folder, hubs) == ["bay"]
    assert year_plan.home_in_area({"home_latitude": 37.43, "home_longitude": -122.17}, hubs, ["bay"])
    assert not year_plan.home_in_area({"home_latitude": 29.57, "home_longitude": -94.39}, hubs, ["bay"])


def test_trips_are_chosen_on_my_setup_and_planned_in_the_background(tmp_path, continent):
    client, app = site(tmp_path, continent)
    body = page_text(client.get("/setup"))
    assert "Where you bird" in body and "Home area only" in body and "Home area and trips" in body
    # the money's label and purpose follow the choice as it is ticked (forms.js reads both), not only as saved
    html = client.get("/setup").get_data(as_text=True)
    assert (
        'data-home="Money left for gas and tolls this year" data-trips="Money for the rest of the year, booked trips included"'
        in html
    )
    assert 'data-trips="{}"'.format(wording.section_purpose("money_trips")) in html
    response = client.post(
        "/setup", data=setup_form(where_you_bird="trips", trip_regions_mode="all", trip_modes=["car", "plane"])
    )
    assert response.status_code == 302
    saved = read_saved(app.config["SETUP"])
    assert saved["where_you_bird"] == "trips" and saved["trips"] == {"regions": None, "modes": ["car", "plane"]}
    assert "Money for the rest of the year, booked trips included" in page_text(client.get("/setup"))
    first = page_text(client.get("/year?plan=1"))
    assert wording.year_plan_status("running", False) in first or "Updated" in first
    loading = client.get("/year?plan=1").get_data(as_text=True)  # the loaded layout, held still
    assert "Updated" in page_text(client.get("/year?plan=1")) or (
        loading.count('class="year-row placeholder-row"') == 8 and "new birds expected by Dec 31" in loading
    )
    app.config["YEAR_PLANNER"].wait(120)
    saved = read_saved(app.config["SETUP"])
    assert saved["year_plan"] is not None and "stays" in saved["year_plan"]["season"]
    year = page_text(client.get("/year?plan=1"))
    season = saved["year_plan"]["season"]
    assert "new birds expected by Dec 31" in year  # the one number, the home plan and the trips together
    assert "How sure is this?" in client.get("/year?plan=1").get_data(as_text=True)
    assert "Updated" in year and "Nights away" in year and "This Week" not in year
    assert 'aria-current="date"' in client.get("/year?plan=1").get_data(as_text=True)  # this week's row, marked
    assert wording.year_plan_status("running", True) not in year  # the same inputs: no new plan
    # the home area's stays are home rows, never a trip with a hotel night
    for stay in season["stays"]:
        assert stay["at_home"] == (stay["hub"] == "bay")
    # pick states and provinces: none picked is an error; Home area only keeps the trip options for later
    body = page_text(
        client.post("/setup", data=setup_form(where_you_bird="trips", trip_regions_mode="pick", trip_modes=["car"]))
    )
    assert wording.form_error("trip_regions") in body
    client.post("/setup", data=setup_form(where_you_bird="home"))
    saved = read_saved(app.config["SETUP"])
    assert saved["where_you_bird"] == "home" and saved["trips"]["modes"] == ["car", "plane"]
    assert "Nights away" not in page_text(client.get("/year?plan=1"))  # the home plan: no trip facts


def test_a_home_outside_the_area_gets_one_line_and_no_trips(tmp_path, continent):
    client, app = site(tmp_path, continent)
    client.post(
        "/setup",
        data=setup_form(
            where_you_bird="trips",
            trip_regions_mode="all",
            trip_modes=["car"],
            home_latitude="29.57",
            home_longitude="-94.39",
        ),
    )
    saved = read_saved(app.config["SETUP"])
    assert saved["where_you_bird"] == "home"
    assert wording.trips_later("outside") in page_text(client.get("/setup"))


def test_a_first_setup_offers_trips_from_any_supported_area(tmp_path, continent):
    """With no home yet, the trips choice is open and says where trips start from."""
    folder = toy_world.save_toy_world(str(tmp_path / "toy"))
    app = create_app(folder, str(tmp_path / "data" / "my_setup.json"), now=lambda: NOW, continental=continent)
    html = app.test_client().get("/setup").get_data(as_text=True)
    trips_radio = html[html.index('value="trips"') :].split(">", 1)[0]
    assert "disabled" not in trips_radio and "Bay Area for now" not in html
    assert wording.trips_from_any_area() in page_text(app.test_client().get("/setup"))


def test_the_time_guard_keeps_the_last_plan(continent):
    planner = year_plan.YearPlanner(continent, guard_seconds=-1.0)  # every plan is too long
    done = []
    values = {"home_latitude": 37.43, "home_longitude": -122.17, "modes": ["car"], "home_area_hubs": ["bay"]}
    planner.request("a", values, {"date": "2026-09-10", "species_seen": []}, lambda key, season: done.append(key))
    planner.wait(120)
    assert done == [] and planner.status("a") == "too_long"
    assert wording.year_plan_status("too_long", True) == "This plan is taking too long. Big Bird kept your last plan."
    # a plan in time is kept, and the next one starts warm from it
    planner.guard_seconds = 600
    planner.request("b", values, {"date": "2026-09-10", "species_seen": []}, lambda key, season: done.append(key))
    planner.wait(120)
    assert done == ["b"] and planner.last_plan is not None and planner.status("b") == "idle"
    assert len(planner.models) == 1  # the model stays loaded


def start_state(problem):
    from bigbird.planner import State

    return State(
        week=10, budget_remaining=float("inf"), species_seen=numpy.zeros(problem.number_of_species, dtype=bool)
    )


def test_no_weights_and_no_trips_is_the_regional_plan(toy_problem_two_outings):
    from bigbird.planner import best_greedy_plan

    problem = toy_problem_two_outings
    state = start_state(problem)
    before = best_greedy_plan(problem, state)
    problem.species_weights = numpy.ones(problem.number_of_table_species)  # weights of 1: the same plan, the same value
    assert best_greedy_plan(problem, state) == before
    problem.species_weights = None
    problem.week_outings_cap = {}
    assert best_greedy_plan(problem, state) == before


def test_a_trip_week_has_only_the_outings_its_home_days_allow(toy_problem_two_outings):
    from bigbird.planner import best_greedy_plan

    problem = toy_problem_two_outings
    state = start_state(problem)
    plan, value = best_greedy_plan(problem, state)
    busy = sorted(week for week in plan if len(plan[week]) == 2)[0]
    problem.week_outings_cap = {busy: 0, busy + 1: 1}
    capped, _ = best_greedy_plan(problem, state)
    assert busy not in capped and len(capped.get(busy + 1, [])) <= 1


def test_weights_rank_the_outings_and_leave_the_value_unweighted(toy_problem):
    from bigbird.planner import best_greedy_plan

    problem = toy_problem
    state = start_state(problem)
    plan, value = best_greedy_plan(problem, state)
    first = plan[min(plan)][0]
    found = problem.trip_probabilities_by_week[min(plan), first] > 0.2
    problem.species_weights = numpy.where(found, 0.0, 1.0)  # the trips will find what the first outing finds
    weighted, weighted_value = best_greedy_plan(problem, state)
    assert weighted != plan and weighted_value <= value + 1e-9


def test_the_combined_dec31_number():
    from bigbird.website.year_page import combined_by_dec31

    home = {"A": 0.5, "B": 0.0, "Seen": 0.0}
    trips = {"B": 0.25, "C": 0.5, "Seen": 0.0}
    # A: home only 0.5; B: trips only 0.75; C: trips only 0.5; on the list: nothing
    assert abs(combined_by_dec31(home, trips, {"Seen"}) - (0.5 + 0.75 + 0.5)) < 1e-12


def test_the_year_with_trips_has_home_weeks_around_the_trips(tmp_path, continent):
    client, app = site(tmp_path, continent)
    client.post(
        "/setup",
        data=setup_form(
            where_you_bird="trips", trip_regions_mode="all", trip_modes=["car", "plane"], outings_per_week="2"
        ),
    )
    client.get("/year?plan=1")
    app.config["YEAR_PLANNER"].wait(120)
    saved = read_saved(app.config["SETUP"])
    season = saved["year_plan"]["season"]
    assert "away_dates" in season and "trip_missing" in season
    from bigbird.website.year_plan import year_say

    say = year_say(app, saved)
    assert say is not None and all(0 <= weight < 1 for weight in say["weights"].values())
    assert all(0 <= cap <= 2 for cap in say["week_caps"].values())
    year = page_text(client.get("/year?plan=1"))
    assert "new birds expected by Dec 31" in year
    if season["away_dates"]:
        assert "Trip 1" in year
    # each week's trip chances (This Week's answer) agree with the year's: the trips miss a species only if every week's miss it
    assert "week_chances" in season
    for name, missing in season["trip_missing"].items():
        product = 1.0
        for chances in season["week_chances"].values():
            product *= 1.0 - chances.get(name, 0.0)
        assert abs(product - missing) < 0.01, (name, product, missing)


def test_a_trip_starts_on_its_way_out_from_home():
    """A trip right after another starts on its own way out, not on the last trip's way home."""
    from bigbird.website.year_page import year_timeline

    def stay(hub, dates, legs):
        return {
            "at_home": False,
            "hub_name": hub,
            "dates": dates,
            "legs_in": legs,
            "expected_new_species": 1.0,
            "targets": [],
        }

    season = {
        "trips": [{"nights": 2, "total": 900.0}, {"nights": 3, "total": 1200.0}],
        "stays": [
            stay(
                "Florida",
                ["2025-05-22", "2025-05-23"],
                [{"from": "home", "to": "Florida", "mode": "plane", "dates": ["2025-05-21"]}],
            ),
            stay(
                "Nome",
                ["2025-06-11", "2025-06-13"],
                [
                    {"from": "Florida", "to": "home", "mode": "plane", "dates": ["2025-05-24"]},
                    {"from": "home", "to": "Nome", "mode": "plane", "dates": ["2025-06-10"]},
                ],
            ),
        ],
    }
    rows = year_timeline(season)
    # home to home: trip 1 ends on its flight home (May 24), as on the trip's page; trip 2's way home is after the year's plan
    assert [(row["number"], row["first"], row["last"]) for row in rows] == [
        (1, "2025-05-21", "2025-05-24"),
        (2, "2025-06-10", "2025-06-13"),
    ]
    assert [leg["to"] for leg in rows[0]["legs"]] == ["Florida", "home"] and [leg["to"] for leg in rows[1]["legs"]] == [
        "Nome"
    ]
    # a trip followed by days at home: the home stay's legs in are its way home (Nome's flight home on Jun 14)
    season["stays"].append(
        {
            "at_home": True,
            "hub_name": "Home",
            "dates": ["2025-06-15"],
            "expected_new_species": 0.5,
            "targets": [],
            "legs_in": [{"from": "Nome", "to": "home", "mode": "plane", "dates": ["2025-06-14"]}],
        }
    )
    rows = year_timeline(season)
    assert [(row["kind"], row["first"], row["last"]) for row in rows][1:] == [
        ("trip", "2025-06-10", "2025-06-14"),
        ("home", "2025-06-15", "2025-06-15"),
    ]
    assert [leg["to"] for leg in rows[1]["legs"]] == ["Nome", "home"]


def test_this_weeks_outings_skip_the_days_of_a_trip(tmp_path, continent):
    """This week's home outings are never on a day of a trip in it, by default or chosen."""
    # the week is Thu Sep 10-Wed Sep 16 and the trip Mon Sep 14-Wed Sep 16: with 2 outings a week and no day chosen the
    # outings are today and Sun Sep 13
    from bigbird import screens
    from bigbird.inputs import UserProfile
    from bigbird.website.common import without_days_away
    from bigbird.website.my_setup import as_of, profile_and_situation
    from bigbird.website.year_plan import year_say

    client, app = site(tmp_path, continent)
    client.post(
        "/setup",
        data=setup_form(
            where_you_bird="trips", trip_regions_mode="all", trip_modes=["car", "plane"], outings_per_week="2"
        ),
    )
    client.get("/year?plan=1")
    app.config["YEAR_PLANNER"].wait(120)
    saved = read_saved(app.config["SETUP"])
    trip = ["2026-09-14", "2026-09-15", "2026-09-16"]
    saved["year_plan"]["season"]["away_dates"] = sorted(set(saved["year_plan"]["season"]["away_dates"]) | set(trip))
    saved["outings"]["hours"] = {"2026-09-15": 5.0}  # set before the trip was planned: the day is on the trip now
    write_saved(app.config["SETUP"], saved)

    def this_week(saved):
        say = year_say(app, saved)
        profile_values, situation = profile_and_situation(as_of(saved, NOW.date())[0], NOW.date())
        return say, screens.weekend(
            *screens.plan_with(
                app.config["TABLES"],
                UserProfile(profile_values),
                without_days_away(situation, say["days_away"]),
                year=say,
            )
        )

    say, data = this_week(saved)
    from bigbird.inputs import year_and_week

    assert (
        say["days_away"] == trip and say["week_caps"][year_and_week("2026-09-10")[1]] == 4
    )  # Sep 10-13 at home, none done
    assert [day["day"] for day in data["trip_days"]] == ["2026-09-10", "2026-09-13"]
    assert not set(outing["day"] for outing in data["outings"] if "day" in outing) & set(trip)
    held = without_days_away(profile_and_situation(as_of(saved, NOW.date())[0], NOW.date())[1], say["days_away"])
    assert "2026-09-15" not in held.get("trip_dates", [])  # the short day on the trip is not an outing day at home
    # without the year plan's say (home area only) the week is the regional one: the default days are today and Wed Sep 16
    saved["outings"]["hours"] = {}
    profile_values, situation = profile_and_situation(as_of(saved, NOW.date())[0], NOW.date())
    data = screens.weekend(*screens.plan_with(app.config["TABLES"], UserProfile(profile_values), situation))
    assert [day["day"] for day in data["trip_days"]] == ["2026-09-10", "2026-09-16"]


def test_a_day_inside_a_trip_with_no_outing_is_a_day_away(tmp_path, continent):
    """A day inside a trip with neither an outing nor a flight is still a day away from home."""
    # the trip flies out Sat Sep 12, birds Sun Sep 13 and flies home Wed Sep 16, so Sep 14 and 15 are neither a leg nor a
    # stay; with 2 outings a week the home outing days are today and Fri Sep 11
    from bigbird import screens
    from bigbird.inputs import UserProfile
    from bigbird.website.common import without_days_away
    from bigbird.website.my_setup import as_of, profile_and_situation
    from bigbird.website.year_plan import trip_days, year_say

    client, app = site(tmp_path, continent)
    client.post(
        "/setup",
        data=setup_form(
            where_you_bird="trips", trip_regions_mode="all", trip_modes=["car", "plane"], outings_per_week="2"
        ),
    )
    client.get("/year?plan=1")
    app.config["YEAR_PLANNER"].wait(120)
    saved = read_saved(app.config["SETUP"])
    season = saved["year_plan"]["season"]
    season["stays"] = [
        {
            "at_home": False,
            "hub_name": "Florida",
            "dates": ["2026-09-13"],
            "expected_new_species": 5.0,
            "targets": [],
            "legs_in": [{"from": "home", "to": "Florida", "mode": "plane", "dates": ["2026-09-12"]}],
        },
        {
            "at_home": True,
            "hub_name": "Home",
            "dates": ["2026-09-17"],
            "expected_new_species": 1.0,
            "targets": [],
            "legs_in": [{"from": "Florida", "to": "home", "mode": "plane", "dates": ["2026-09-16"]}],
        },
    ]
    season["away_dates"] = ["2026-09-12", "2026-09-13", "2026-09-16"]
    assert trip_days(season) == ["2026-09-12", "2026-09-13", "2026-09-14", "2026-09-15", "2026-09-16"]
    say = year_say(app, saved)
    assert say["days_away"] == trip_days(season)
    profile_values, situation = profile_and_situation(as_of(saved, NOW.date())[0], NOW.date())
    data = screens.weekend(
        *screens.plan_with(
            app.config["TABLES"], UserProfile(profile_values), without_days_away(situation, say["days_away"]), year=say
        )
    )
    assert [day["day"] for day in data["trip_days"]] == ["2026-09-10", "2026-09-11"]
    assert data["outings"] and {outing["day"] for outing in data["outings"]} <= {"2026-09-10", "2026-09-11"}
    # given only the legs' and stays' days, the second outing day would be Sep 15, inside the trip
    only = screens.weekend(
        *screens.plan_with(
            app.config["TABLES"],
            UserProfile(profile_values),
            without_days_away(situation, season["away_dates"]),
            year=say,
        )
    )
    assert {day["day"] for day in only["trip_days"]} & {"2026-09-14", "2026-09-15"}


def test_the_trip_limits_are_set_on_my_setup_and_kept_by_the_plan(tmp_path, continent):
    """The longest trip and the trips in the year are saved, read by the year planner and kept to; unset, nothing changes."""
    client, app = site(tmp_path, continent)
    client.post("/setup", data=setup_form(where_you_bird="trips", trip_regions_mode="all", trip_modes=["car", "plane"]))
    saved = read_saved(app.config["SETUP"])
    plain, _ = year_plan.continental_inputs(saved, NOW.date(), ["bay"])
    assert "max_trip_days" not in plain and "max_trips" not in plain
    body = page_text(client.get("/setup"))
    assert "Longest trip" in body and "Trips in the year, at most" in body
    assert wording.info("longest_trip")[1] in client.get("/setup").get_data(
        as_text=True
    )  # what a trip counts is in its i
    response = client.post(
        "/setup",
        data=setup_form(
            where_you_bird="trips",
            trip_regions_mode="all",
            trip_modes=["car", "plane"],
            max_trip_days="5",
            max_trips="1",
        ),
    )
    assert response.status_code == 302
    saved = read_saved(app.config["SETUP"])
    assert saved["trips"]["max_days"] == 5 and saved["trips"]["max_trips"] == 1
    values, _ = year_plan.continental_inputs(saved, NOW.date(), ["bay"])
    assert values["max_trip_days"] == 5 and values["max_trips"] == 1
    client.get("/year?plan=1")
    app.config["YEAR_PLANNER"].wait(120)
    season = read_saved(app.config["SETUP"])["year_plan"]["season"]
    assert len(season["trips"]) <= 1
    assert wording.trips_planned(len(season["trips"])) in page_text(client.get("/setup"))
    body = page_text(
        client.post(
            "/setup",
            data=setup_form(where_you_bird="trips", trip_regions_mode="all", trip_modes=["car"], max_trip_days="6"),
        )
    )
    assert wording.form_error("choose") in body  # not one of the choices
    client.post(
        "/setup",
        data=setup_form(
            where_you_bird="trips", trip_regions_mode="all", trip_modes=["car", "plane"], max_trip_days="", max_trips=""
        ),
    )
    assert "max_days" not in read_saved(app.config["SETUP"])["trips"]


def test_year_says_it_was_planned_again_with_the_birders_change(tmp_path, continent):
    """A plan made after a setup change says so, naming the busy days added; a plan made on a new day says nothing."""
    client, app = site(tmp_path, continent)
    trips = dict(where_you_bird="trips", trip_regions_mode="all", trip_modes=["car", "plane"])
    client.post("/setup", data=setup_form(**trips))
    client.get("/year?plan=1")
    app.config["YEAR_PLANNER"].wait(120)
    assert "Planned again" not in page_text(client.get("/year?plan=1"))  # the first plan: nothing changed
    client.post(
        "/setup",
        data=setup_form(calendar_busy="2026-10-05,2026-10-06,2026-10-07,2026-10-20", calendar_free="", **trips),
    )
    client.get("/year?plan=1")
    app.config["YEAR_PLANNER"].wait(120)
    year = page_text(client.get("/year?plan=1"))
    assert "Planned again with your busy days, Oct 5–7 and Tue Oct 20, at 9:00 am." in year
    client.post(
        "/setup",
        data=setup_form(
            money_left="300", calendar_busy="2026-10-05,2026-10-06,2026-10-07,2026-10-20", calendar_free="", **trips
        ),
    )
    client.get("/year?plan=1")
    app.config["YEAR_PLANNER"].wait(120)
    assert "Planned again with your changes at 9:00 am." in page_text(client.get("/year?plan=1"))
    from bigbird.website.year_page import replanned_after_change

    plan = read_saved(app.config["SETUP"])["year_plan"]
    assert replanned_after_change({"plan": plan, "fresh": False}, NOW.date()) is None  # still being planned again
    assert replanned_after_change({"plan": plan, "fresh": True}, NOW.date().replace(day=11)) is None  # made another day


def test_one_plan_time_from_the_last_plan_is_said_everywhere(tmp_path, continent):
    """The last plan's measured time is the one figure My Setup's hint, the line after a save and Year say.

    Before any plan it is the measured default.
    """
    assert wording.plan_time(None) == wording.plan_time(year_plan.PLAN_SECONDS)
    assert [wording.plan_time(s) for s in [4, 12, 31, 62, 130]] == [
        "5 seconds",
        "10 seconds",
        "30 seconds",
        "a minute",
        "2 minutes",
    ]
    assert year_plan.plan_seconds(None) == year_plan.plan_seconds({"year_plan": None}) == year_plan.FIRST_PLAN_SECONDS
    assert year_plan.plan_seconds({"year_plan": {"made": "x"}}) == year_plan.PLAN_SECONDS
    assert year_plan.plan_seconds({"year_plan": {"seconds": 12.0}}) == 12.0
    assert "second" not in wording.planning_line() and "minute" not in wording.planning_line()  # no second figure
    clock = iter(float(n) for n in range(0, 100000, 12))  # time moves 12 "seconds" at each look
    planner = year_plan.YearPlanner(continent, clock=lambda: next(clock))
    client, app = site(tmp_path, continent, planner)
    trips = dict(where_you_bird="trips", trip_regions_mode="all", trip_modes=["car", "plane"])
    client.post("/setup", data=setup_form(**trips))
    first = page_text(client.get("/year?plan=1"))
    assert (
        "It takes about {} to work out".format(wording.plan_time(year_plan.FIRST_PLAN_SECONDS)) in first
        or "Updated" in first
    )
    planner.wait(120)
    assert read_saved(app.config["SETUP"])["year_plan"]["seconds"] is None  # a first plan is not a re-plan's time
    client.post("/setup", data=setup_form(money_left="350", **trips))
    client.get("/year?plan=1")
    planner.wait(120)
    seconds = read_saved(app.config["SETUP"])["year_plan"]["seconds"]
    assert seconds == planner.seconds and seconds > 0
    figure = wording.plan_time(seconds)
    assert "about {}".format(figure) in page_text(client.get("/setup"))  # Where you bird's hint
    response = client.post("/setup", data=setup_form(money_left="300", **trips))
    after = client.get(response.headers["Location"]).get_data(as_text=True)
    line = 'Open <a href="/year">Year</a> for the updated plan. It takes about {} to work out.'.format(figure)
    assert '<p class="changed">{}</p>'.format(line) in after and "two minutes" not in after  # the whole line, literally
    # with calendar days changed too, the line is still the whole line (no "Your setup is saved.", no days)
    response = client.post(
        "/setup", data=setup_form(money_left="300", calendar_busy="2026-10-05", calendar_free="", **trips)
    )
    after = client.get(response.headers["Location"]).get_data(as_text=True)
    assert '<p class="changed">{}</p>'.format(line) in after and "Your setup is saved" not in after
    year = page_text(client.get("/year?plan=1"))
    assert "It takes about {} to work out".format(figure) in year and "two minutes" not in year
    planner.wait(120)


def test_the_year_numbers_tip_names_the_trip_days_rule_and_the_birders_own_outings(tmp_path, continent):
    """The number's i names the trip days' rule (10 h, 6 stops) apart from the birder's own outings near home."""
    from bigbird.website import year_plan

    client, app = site(tmp_path, continent)
    client.post("/setup", data=setup_form(where_you_bird="trips", trip_regions_mode="all", trip_modes=["car", "plane"]))
    client.get("/year?plan=1")
    app.config["YEAR_PLANNER"].wait(120)
    html = client.get("/year?plan=1").get_data(as_text=True)
    tip = wording.info("year_total_trips")[1]
    assert tip.replace("’", "&rsquo;") in html or tip in html
    assert "made with 10 h outings" not in html
    assert "trip days of up to {:g} h and {} stops".format(year_plan.TRIP_OUTING_HOURS, year_plan.TRIP_STOPS) in tip
    assert "outings near home with the hours and stops in your setup" in tip


def test_a_setup_save_keeps_the_trip_state_it_does_not_edit(tmp_path, continent):
    """A My Setup save keeps the booked trips, rest days and outings taken, which are set on the trip page."""
    from bigbird.website.my_setup import read_saved, write_saved

    client, app = site(tmp_path, continent)
    client.post(
        "/setup",
        data=setup_form(
            where_you_bird="trips", trip_regions_mode="all", trip_modes=["car", "plane"], max_trip_days="5"
        ),
    )
    saved = read_saved(app.config["SETUP"])
    kept = [{"stays": [{"week": 40, "hub": "x", "days": 2, "package": 0}]}]
    saved["trips"].update({"kept": kept, "free_days": ["2026-10-02"], "done": {"2026-10-01": ["Hotspot A"]}})
    write_saved(app.config["SETUP"], saved)
    client.post("/setup", data=setup_form(where_you_bird="trips", trip_regions_mode="all", trip_modes=["car"]))
    after = read_saved(app.config["SETUP"])
    trips = after["trips"]
    assert trips["modes"] == ["car"] and trips["regions"] is None
    assert trips["kept"] == [dict(kept[0], booked=True)] and trips["done"] == {
        "2026-10-01": ["Hotspot A"]
    }  # a kept trip is booked
    assert "free_days" not in trips and after["outings"]["rest"] == ["2026-10-02"]  # a trip's free day is a rest day
    assert "max_days" not in trips  # "No limit" chosen now: the old limit is not kept


def test_the_same_inputs_plan_the_same_after_a_restart_and_a_new_day_keeps_the_plan(continent):
    """The warm start is the saved plan, never one in memory; the next day's plan keeps the birder's unless clearly better."""
    values = {"home_latitude": 37.43, "home_longitude": -122.17, "modes": ["car"], "home_area_hubs": ["bay"]}
    situation = {"date": "2026-09-10", "species_seen": []}
    first = year_plan.YearPlanner(continent).plan(values, situation)
    again = year_plan.YearPlanner(continent).plan(values, situation, warm=first)  # a restarted site, the saved plan
    other = year_plan.YearPlanner(continent)
    other.plan(dict(values, modes=["car", "plane"]), situation)  # this process planned another setup
    assert again["stays"] == first["stays"] and other.plan(values, situation, warm=first)["stays"] == first["stays"]
    # the next day, nothing entered changed: the plan is kept (any new plan within 3% of it is only another draw of the search)
    later = year_plan.YearPlanner(continent).plan(
        values, dict(situation, date="2026-09-11"), warm=first, on_its_own=True
    )
    later_trips = [(stay["week"], stay["hub"]) for stay in later["stays"] if stay.get("hub") != "bay"]
    first_trips = [(stay["week"], stay["hub"]) for stay in first["stays"] if stay.get("hub") != "bay"]
    assert later_trips == first_trips
    assert year_plan.keep_margin(400.0) == 12.0 and year_plan.keep_margin(-50.0) == 1.5


def test_booked_trips_over_the_money_left_stay_and_the_plan_says_why(continent):
    """Booked trips that cost more than the money left stay, nothing more that costs money is planned, and Year says why."""
    values = {
        "home_latitude": 37.43,
        "home_longitude": -122.17,
        "modes": ["car"],
        "home_area_hubs": ["bay"],
        "annual_budget_dollars": 5000,
    }  # a money limit (None is no limit)
    situation = {"date": "2026-09-10", "species_seen": [], "budget_remaining_dollars": 5000.0}
    first = year_plan.YearPlanner(continent).plan(values, situation)
    trips = [stay for stay in first["stays"] if not stay.get("at_home")]
    assert trips, "the toy plan has a trip to book"
    kept = [
        {"week": stay["week"], "hub": stay["hub"], "days": stay["days"], "package": stay["package"]} for stay in trips
    ]
    poor = year_plan.YearPlanner(continent).plan(values, dict(situation, budget_remaining_dollars=1.0), kept=kept)
    planned = set((s["week"], s["hub"]) for s in poor["stays"] if not s.get("at_home"))
    assert set((s["week"], s["hub"]) for s in trips) <= planned  # every booked stay kept (others only within its cost)
    over = poor["booked_over_money"]
    assert over["left"] == 1.0 and over["cost"] > 1.0 and poor["money_planned"] <= over["cost"] + 1e-6
    # the line says the booked cost and how to fix it; Year shows it only when the cost it shows is more than the money
    assert wording.money_under_booked(7146.0, True) == (
        "Your booked trips already cost $7,146. [Enter at least that]"
        "(setup#money_left), or [skip a trip](year) to free its money."
    )
    # booked trips that fit the money left: no line, and the plan is the one planned with them
    rich = dict(situation, budget_remaining_dollars=50000.0)
    assert "booked_over_money" not in year_plan.YearPlanner(continent).plan(
        dict(values, annual_budget_dollars=50000), rich, kept=kept
    )


def test_the_shortest_trip_is_set_on_my_setup_and_kept_by_the_plan(tmp_path, continent):
    """trips.min_days is read by the year planner as min_trip_days; one longer than the longest trip is refused."""
    client, app = site(tmp_path, continent)
    trips = dict(where_you_bird="trips", trip_regions_mode="all", trip_modes=["car", "plane"])
    client.post("/setup", data=setup_form(**trips))
    plain, _ = year_plan.continental_inputs(read_saved(app.config["SETUP"]), NOW.date(), ["bay"])
    assert "min_trip_days" not in plain
    html = client.get("/setup").get_data(as_text=True)
    assert "Shortest trip" in page_text(client.get("/setup")) and wording.info("shortest_trip")[1].replace(
        "’", "&#39;"
    ) in html.replace("’", "&#39;")
    body = page_text(client.post("/setup", data=setup_form(**trips, min_trip_days="7", max_trip_days="5")))
    assert wording.form_error("trip_lengths") in body.replace("&#39;", "’")
    assert "min_days" not in read_saved(app.config["SETUP"])["trips"]
    assert client.post("/setup", data=setup_form(**trips, min_trip_days="3")).status_code == 302
    saved = read_saved(app.config["SETUP"])
    assert saved["trips"]["min_days"] == 3
    values, _ = year_plan.continental_inputs(saved, NOW.date(), ["bay"])
    assert values["min_trip_days"] == 3
    client.get("/year?plan=1")
    app.config["YEAR_PLANNER"].wait(120)
    season = read_saved(app.config["SETUP"])["year_plan"]["season"]
    assert all(trip["nights"] == 0 or trip["nights"] + 1 >= 3 for trip in season["trips"])
    client.post("/setup", data=setup_form(**trips, min_trip_days=""))
    assert "min_days" not in read_saved(app.config["SETUP"])["trips"]


def test_my_setup_says_the_trip_day_it_plans_with(tmp_path, continent):
    """My Setup's trip day line comes from the planner's own constants."""
    client, app = site(tmp_path, continent)
    client.post("/setup", data=setup_form(where_you_bird="trips", trip_regions_mode="all", trip_modes=["car", "plane"]))
    body = page_text(client.get("/setup"))
    assert (
        wording.trip_day_line(year_plan.TRIP_OUTING_HOURS, year_plan.TRIP_STOPS)
        == "Trip days: up to 10 h, up to 6 stops"
    )
    assert "Trip days: up to 10 h, up to 6 stops" in body and wording.trip_day_hint() in body


def test_every_page_names_the_areas_from_the_one_list(tmp_path, continent):
    """The supported areas live only in bigbird/website/home_areas.py, and My Setup, Year and About name every one.

    A home outside names the nearest supported area and how far. On the toy continent the hub tables of the areas chosen by
    data are missing, so a home there is outside.
    """
    from bigbird.website import home_areas

    names = home_areas.area_names() + home_areas.coming_names()
    assert len(set(names)) == len(names) and len(home_areas.area_names()) == 8 and home_areas.coming_names() == []
    assert [area["how"] for area in home_areas.AREAS].count("hubs") == 7
    client, app = site(tmp_path, continent)
    client.post("/setup", data=setup_form(where_you_bird="trips", trip_regions_mode="all", trip_modes=["car", "plane"]))
    setup_html = client.get("/setup").get_data(as_text=True).replace("&#39;", "’")
    about = page_text(client.get("/about"))
    info = wording.info("home_areas")[1]
    for name in names:
        assert name in page_text(client.get("/setup")) and name in info and name in about, name
    assert info.replace("’", "&#39;") in client.get("/setup").get_data(as_text=True) or info in setup_html
    inside = page_text(client.get("/setup"))
    assert wording.home_area_line(True, "the Bay Area") in inside
    client.post(
        "/setup", data=setup_form(home_latitude="39.74", home_longitude="-104.99", where_you_bird="home")
    )  # downtown Denver
    outside = page_text(client.get("/setup")).replace("&#39;", "’")
    area, km, hours = home_areas.nearest_area((39.74, -104.99))
    assert area["name"] == "the Twin Cities" and 1000 < km < 1300
    line = wording.home_area_line(False, "the Twin Cities", km, hours)
    assert line in outside, outside[:400]
    # plainly that Big Bird doesn't plan near this home, the one list, and trips off
    assert line == (
        "Big Bird doesn’t plan near this home yet. Supported areas: {}. Trips stay off until your home is in one of "
        "them."
    ).format(wording.and_list(home_areas.area_names()))
    assert info == (
        "Big Bird supports these home areas: {}. Outside the Bay Area, drive times are estimates and rougher. More "
        "home areas are in development."
    ).format(wording.and_list(home_areas.area_names()))
    html = client.get("/setup").get_data(as_text=True)
    assert "areas-line" not in html and "Big Bird plans outings near home in" not in html
    home_about = html[html.index("<h2>Home</h2>") :]
    home_about = home_about[: home_about.index("</div>")]
    assert wording.section_purpose("home") in home_about and 'class="info"' in home_about
    year = page_text(client.get("/year?plan=1"))
    for name in names:
        assert name in year, name
    assert home_areas.coming_area_of((47.61, -122.33)) is None  # Seattle is supported now
    home_areas.FOLDERS.update(continental=None)
    assert home_areas.hubs_area_of((47.61, -122.33)) is None  # but not without its tables


def test_a_preview_made_for_an_earlier_setup_is_not_shown(tmp_path, continent):
    """A trips preview counts only for the inputs it was made from."""
    client, app = site(tmp_path, continent)
    client.post("/setup", data=setup_form(where_you_bird="home"))
    saved = read_saved(app.config["SETUP"])
    saved["trips_preview"] = {
        "inputs": "another home",
        "made": "2026-09-10T08:00",
        "expected_by_dec31": 999.0,
        "money_planned": 1992.0,
        "trips": 3,
    }
    write_saved(app.config["SETUP"], saved)
    first = page_text(client.get("/year?plan=1"))
    assert "With trips, about" not in first
    app.config["YEAR_PLANNER"].wait(120)  # the preview for this setup, made in the background
    preview = read_saved(app.config["SETUP"])["trips_preview"]
    assert preview["inputs"] != "another home" and preview["expected_by_dec31"] != 999.0


def test_the_preview_line_has_its_place_from_the_first_load(tmp_path, continent):
    """A status line of the same class holds the preview line's place from the first load, so nothing moves when it comes."""
    client, app = site(tmp_path, continent)
    client.post("/setup", data=setup_form(where_you_bird="home"))
    body = client.get("/year?plan=1").get_data(as_text=True)
    assert '<p class="since-line trips-preview" role="status">{}</p>'.format(wording.trips_preview_working()) in body
    # the line is swapped in place by year.html's script, never by reloading the page (a reload closed the week being read)
    assert 'http-equiv="refresh"' not in body and "trips-preview[role=" in body
    app.config["YEAR_PLANNER"].wait(120)
    later = client.get("/year?plan=1").get_data(as_text=True)
    assert wording.trips_preview_working() not in later
    line = later.split('<p class="since-line trips-preview">')[1].split("</p>")[0]
    assert "With trips, about" in line or "Trips would add" in line


def test_a_preview_with_no_trip_offers_no_birds_from_trips():
    assert "With trips" not in wording.trips_would_add(
        {"expected_by_dec31": 245.0, "money_planned": 1999.0, "trips": 0}, 220.0
    )
    assert "about 25 more" in wording.trips_would_add(
        {"expected_by_dec31": 245.0, "money_planned": 1999.0, "trips": 1}, 220.0
    )


def test_a_plan_with_trips_that_holds_none_says_why(tmp_path, continent):
    client, app = site(tmp_path, continent)
    client.post(
        "/setup", data=setup_form(where_you_bird="trips", trip_regions_mode="all", trip_modes=["car"], money_left="1")
    )
    client.get("/year?plan=1")
    app.config["YEAR_PLANNER"].wait(120)
    season = read_saved(app.config["SETUP"])["year_plan"]["season"]
    assert season["trips"] == [] and season["nights_away"] == 0
    assert wording.no_trips_planned() in page_text(client.get("/year?plan=1"))


def test_a_year_list_bird_the_home_area_lacks_is_never_called_unmatched(tmp_path, continent):
    """A species the year model knows but the home's tables lack is offered, counted and never "did you mean"."""
    client, app = site(tmp_path, continent)
    html = client.get("/setup").get_data(as_text=True)
    assert 'value="Desert resident 1">' in html  # offered, not ticked, though the home's tables lack it
    client.post(
        "/setup", data=setup_form(where_you_bird="home", species_seen=["Common resident 1", "Desert resident 1"])
    )
    year = page_text(client.get("/year?plan=1"))
    assert "not matched" not in year and "did you mean" not in year
    assert "Year list 2 species" in year
    html = client.get("/setup").get_data(as_text=True)
    assert "Not species Big Bird plans with" not in html
    assert 'value="Desert resident 1" checked' in html
    client.post("/setup", data=setup_form(where_you_bird="home", species_seen=["Common resident 1", "Not a real bird"]))
    assert "not matched" in page_text(client.get("/year?plan=1"))


@needs_aba_checklist
def test_the_year_list_checklist_follows_the_aba_checklists_order():
    """The checklist is in the ABA Checklist's order, by eBird names; a split it lacks goes by its genus."""
    from bigbird.website.setup_page import aba_order

    by_name, by_scientific, families = aba_order()
    assert (
        by_name["Black-bellied Whistling-Duck"]
        < by_name["Snow Goose"]
        < by_name["Anna's Hummingbird"]
        < by_name["Northern Cardinal"]
    )
    assert families[by_name["Snow Goose"]] == "Ducks, Geese, and Swans"
    assert by_scientific["Calypte"] <= by_scientific["Calypte anna"] < by_scientific["Calypte costae"] + 1
    assert "Common Wood-Pigeon" in by_name and not any("(" in name for name in by_name)


def test_the_year_list_filter_searches_the_checklist_the_page_shows(tmp_path, continent):
    """A species the home's tables lack is found by the filter, and once ticked it is still found to untick."""
    client, app = site(tmp_path, continent)
    html = client.get("/setup").get_data(as_text=True)
    assert 'data-source="year_list"' in html and 'value="Desert resident 1">' in html
    assert "Desert resident 1" in client.get("/find?list=year_list&q=desert+resident").get_json()["names"]
    assert (
        "Desert resident 1" not in client.get("/find?list=species&q=desert+resident").get_json()["names"]
    )  # the home's own list
    client.post(
        "/setup", data=setup_form(where_you_bird="home", species_seen=["Common resident 1", "Desert resident 1"])
    )
    assert 'value="Desert resident 1" checked' in client.get("/setup").get_data(as_text=True)
    assert "Desert resident 1" in client.get("/find?list=year_list&q=desert+resident").get_json()["names"]


@needs_aba_checklist
def test_the_year_list_checklist_offers_only_species_a_birder_can_count(tmp_path, continent):
    """No ABA code 6 species and no spuh, slash or hybrid; a name with the AOS name in brackets sits in its family."""
    import shutil

    from bigbird.website.setup_page import year_list_choices

    own = str(tmp_path / "continent")
    shutil.copytree(continent, own)
    with open(os.path.join(own, "alerts.json")) as f:
        alerts = json.load(f)
    alerts["rare_species"] += [
        {"common_name": name, "alert_only": True, "arrivals_per_year": {}, "aba_code": code}
        for name, code in [
            ("Toy extinct crake", 6),
            ("Labrador Duck", 5),
            ("Toy sp.", 5),
            ("Toy teal/Toy duck", 5),
            ("Toy duck x Toy teal", 5),
            ("Toy duck (hybrid)", 5),
            ("Common Hoopoe", 5),
            ("Toy wanderer", 5),
        ]
    ]
    with open(os.path.join(own, "alerts.json"), "w") as f:
        json.dump(alerts, f)
    folder = toy_world.save_toy_world(str(tmp_path / "toy"))
    app = create_app(folder, str(tmp_path / "data" / "my_setup.json"), now=lambda: NOW, continental=own)
    with app.test_request_context("/setup"):
        families = dict(year_list_choices(app))
    offered = [name for names in families.values() for name in names]
    assert "Toy wanderer" in offered and "Mega vagrant" in offered and "Desert resident 1" in offered
    for name in [
        "Toy extinct crake",
        "Labrador Duck",
        "Toy sp.",
        "Toy teal/Toy duck",
        "Toy duck x Toy teal",
        "Toy duck (hybrid)",
    ]:
        assert name not in offered, name
    assert "Common Hoopoe" in families["Hoopoes"]
