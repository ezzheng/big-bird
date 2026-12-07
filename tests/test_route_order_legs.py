"""Tests that the continental simulator picks the legs of a route by their place, not their dates.

A short drive that shares a stay's day (bigbird/continental/hubs.py SHORT_LEG_HOURS) has no dates of its own, so a filter
by dates would let a later week's short leg be travelled before this week's stay. The toy continent's Pass hub is moved
next to the Bay, a short drive from home, and plans are given to the simulator directly.
"""

import json
import os

import pytest

from bigbird.continental import screens
from bigbird.continental.model import ContinentalModel, build_packages, hub_folder
from bigbird.continental.planner import Stay, state_on_january_1, week_stays, week_value
from bigbird.continental.profile import load_big_year_profile
from bigbird.continental.situation import read_continental_situation
from bigbird.inputs import load_tables, save_tables
from bigbird.tests.toy_continent import save_toy_continent
from experiments import continental_simulator as simulator

NEAR = (37.75, -121.90)  # Pass, moved: about 45 km from the Bay hub's base, well within a short drive of home
PROFILE = {"annual_budget_dollars": 20000}


@pytest.fixture(scope="module")
def near_toy(tmp_path_factory):
    folder = save_toy_continent(str(tmp_path_factory.mktemp("near_toy")), build=False)
    catalog_file = os.path.join(folder, "hubs.json")
    with open(catalog_file) as f:
        catalog = json.load(f)
    for hub in catalog["hubs"]:
        if hub["id"] == "pass":
            shift = (NEAR[0] - hub["latitude"], NEAR[1] - hub["longitude"])
            hub["latitude"], hub["longitude"] = NEAR
    with open(catalog_file, "w") as f:
        json.dump(catalog, f)
    tables = load_tables(hub_folder(folder, "pass"))  # its hotspots move with it
    for hotspot in tables.hotspots:
        hotspot["latitude"] += shift[0]
        hotspot["longitude"] += shift[1]
    save_tables(tables, hub_folder(folder, "pass"))
    build_packages(folder, load_big_year_profile(values=PROFILE))
    return folder


def problem_of(folder):
    profile = load_big_year_profile(values=PROFILE)
    model = ContinentalModel(folder, profile)
    return model, profile, simulator.make_planner("receding_horizon", model, profile, 2026)


def play_with(folder, plan, monkeypatch):
    """Play a year with a fixed plan, recording in order every outing (hub) and every leg the car travels (from, to)."""
    model, profile, problem = problem_of(folder)
    events = []

    # each week, the plan's stays still to come: those not yet birded (an outing at that hub in that week)
    def fixed_plan(name, problem, state, rng, previous=None):
        done = {(event[2], event[1]) for event in events if event[0] == "outing"}
        rest = {}
        for week, stays in plan.items():
            stays = tuple(stay for stay in week_stays(stays) if (week, stay.hub) not in done)
            if week >= state.week and stays:
                rest[week] = week_value(stays)
        route = problem.evaluate(rest, state)
        return (rest, route) if route.feasible else ({}, None)

    class RecordingCar(simulator.CarState):
        def leg(self, a, b, mode, departure, arrival):
            events.append(("leg", a, b, departure))
            return super().leg(a, b, mode, departure, arrival)

    world = simulator.ContinentalWorld(model, 0)
    original_outing = world.outing

    def outing(hub, week, hotspots):
        events.append(("outing", hub, week))
        return original_outing(hub, week, hotspots)

    world.outing = outing
    monkeypatch.setattr(simulator, "plan_of", fixed_plan)
    monkeypatch.setattr(simulator, "CarState", RecordingCar)
    row = simulator.play_year("receding_horizon", problem, world, simulator.HubLocals(model, profile), 0)
    return row, events, problem


def dateless_legs(route):
    return [leg for leg in route.legs if not leg["dates"]]


def test_a_later_short_round_trip_is_not_travelled_before_this_weeks_home_stay(near_toy, monkeypatch):
    model, profile, problem = problem_of(near_toy)
    bay, near = model.hub_number("bay"), model.hub_number("pass")
    plan = {0: Stay(bay, 1, 0), 10: Stay(near, 1, 0)}
    route = problem.evaluate(plan, state_on_january_1(problem))
    assert route.feasible and any(
        leg["to"] == problem.home for leg in dateless_legs(route)
    ), "the toy must give a short round trip of no travel day (the case of the bug)"
    row, events, problem = play_with(near_toy, plan, monkeypatch)
    assert row["first_stay_week"] == 0 and row["trips"][0]["hub"] == "bay"
    assert row["skips"]["went_home"] == 0
    assert events[0] == ("outing", bay, 0)  # the home stay of week 0, birded first
    # the round trip is travelled in week 10, not before
    legs = [event for event in events if event[0] == "leg"]
    assert legs and all(problem.week_of_date(event[3]) == 10 for event in legs)


def test_two_stays_in_a_week_joined_by_a_short_drive(near_toy, monkeypatch):
    model, profile, problem = problem_of(near_toy)
    bay, near = model.hub_number("bay"), model.hub_number("pass")
    plan = {5: (Stay(bay, 1, 0), Stay(near, 1, 0))}
    route = problem.evaluate(plan, state_on_january_1(problem))
    assert route.feasible and dateless_legs(route), "the toy must join the two stays by a short drive"
    row, events, problem = play_with(near_toy, plan, monkeypatch)
    assert [trip["hub"] for trip in row["trips"]] == ["bay", "pass"]
    first_outing_at_bay = events.index(("outing", bay, 5))
    first_leg = next(index for index, event in enumerate(events) if event[0] == "leg")
    assert first_outing_at_bay < first_leg  # the home stay is birded before the drive to Pass
    assert events[first_leg][1:3] == (problem.home, near)
    assert row["skips"]["went_home"] == 0


def test_each_stays_legs_before_end_at_its_place(near_toy):
    model, profile, problem = problem_of(near_toy)
    bay, near, desert = model.hub_number("bay"), model.hub_number("pass"), model.hub_number("desert")
    state = state_on_january_1(problem)
    for plan in [
        {5: (Stay(bay, 1, 0), Stay(near, 1, 0))},
        {3: Stay(desert, 2, 0), 10: Stay(near, 1, 0), 20: Stay(bay, 1, 0)},
        problem.plan_season(state)[0],
    ]:
        route = problem.evaluate(plan, state)
        previous = 0
        for stay in route.stays:
            arriving = route.legs[previous : stay["legs_before"]]
            if stay["arrived"]:
                assert arriving and arriving[-1]["to"] == stay["location"]
            else:
                assert not arriving
            previous = stay["legs_before"]


def test_the_season_screen_shows_a_short_drive(near_toy):
    profile = load_big_year_profile(values=PROFILE)
    info = read_continental_situation(near_toy, profile, {"date": "2026-02-02", "species_seen": []})
    problem, state = info["problem"], info["state"]
    near = problem.model.hub_number("pass")
    plan = {state.week: Stay(near, 1, 0)}
    route = problem.evaluate(plan, state)
    assert route.feasible and dateless_legs(route)
    data = screens.season(info, (plan, route))
    legs_in = data["stays"][0]["legs_in"]
    assert [(leg["from"], leg["to"], leg["dates"]) for leg in legs_in] == [("home", "Toy Pass", [])]
    assert any(leg["to"] == "Toy Pass" for leg in data["travel_this_week"])


def test_a_short_drive_home_is_made_at_the_stays_end(near_toy, monkeypatch):
    # a drive home with no day of its own is made that day, not left for a later plan with nights paid at the hub
    model, profile, problem = problem_of(near_toy)
    near = model.hub_number("pass")
    plan = {10: Stay(near, 1, 0)}
    route = problem.evaluate(plan, state_on_january_1(problem))
    assert (
        route.feasible and route.legs[-1]["to"] == problem.home and not route.legs[-1]["dates"]
    ), "the toy must give a short drive home of no travel day"
    row, events, problem = play_with(near_toy, plan, monkeypatch)
    legs = [event for event in events if event[0] == "leg"]
    assert [leg[1:3] for leg in legs] == [(problem.home, near), (near, problem.home)]
    stay_day = legs[0][3]
    assert legs[1][3] == stay_day  # home the same day
    assert row["nights_away"] == 0


@pytest.mark.parametrize(
    "weeks",
    [
        {5: ("bay", "pass")},  # a home stay, then a short drive to a stay near home, the same week
        {10: ("pass",)},  # a stay a short drive from home, and the drive home that day
        {10: ("pass", "bay")},  # a stay near home, then the home stay
        {10: ("pass",), 11: ("pass",)},  # the same hub near home two weeks running
    ],
)
def test_a_fixed_plan_is_travelled_as_planned(near_toy, monkeypatch, weeks):
    # in a world that does not change the plan, the simulator neither drops nor adds a leg or a night
    model, profile, problem = problem_of(near_toy)
    plan = {week: tuple(Stay(model.hub_number(hub), 1, 0) for hub in hubs) for week, hubs in weeks.items()}
    route = problem.evaluate(plan, state_on_january_1(problem))
    assert route.feasible
    row, events, problem = play_with(near_toy, plan, monkeypatch)
    assert len([event for event in events if event[0] == "leg"]) == len(route.legs)
    assert row["nights_away"] == route.nights_away
    assert row["money"] == pytest.approx(route.money, abs=0.01)
    assert row["skips"]["went_home"] == 0
