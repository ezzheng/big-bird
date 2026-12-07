"""The calendar and feasibility (bigbird/continental/planner.py evaluate), tested adversarially on the toy continent.

A trip is never away on a home day and stays only on bird days; a short leg takes no day only if its hours fit beside
that day's outing; the trip home must fit before Dec 31 and stays never idle. On random profiles and plans the planner
never returns an infeasible plan, and every feasible route keeps every rule (money, nights, day kinds, one stay a week,
dates in order).
"""

import datetime
import math

import numpy
import pytest

from bigbird.continental.model import MOST_DAYS_A_WEEK, ContinentalModel
from bigbird.continental.planner import ContinentalProblem, ContinentalState, Stay, state_on_january_1
from bigbird.continental.profile import AWAY, BIRD, HOME, STAY, load_big_year_profile
from bigbird.inputs import NUMBER_OF_WEEKS
from bigbird.tests.toy_continent import save_toy_continent

YEAR = 2026


@pytest.fixture(scope="module")
def toy_model(tmp_path_factory):
    folder = save_toy_continent(str(tmp_path_factory.mktemp("toy")))
    from bigbird.continental.model import build_packages

    build_packages(folder, load_big_year_profile(values={"modes": ["bike"], "local_mode": "bike"}))
    return folder


def problem_with(folder, local_mode="car", **settings):
    settings.setdefault("local_mode", local_mode)
    return ContinentalProblem(ContinentalModel(folder, local_mode), load_big_year_profile(values=settings), YEAR)


def kind_of(problem, date):
    return problem.day_kinds[date - datetime.date(YEAR, 1, 1).toordinal()]


def check_route(problem, state, plan, route):
    """Assert every rule a feasible route must keep."""
    assert route.feasible, route.reasons
    if problem.has_money_limit:
        assert route.money <= state.budget_remaining + 1e-6
    if problem.has_days_limit:
        assert route.nights_away <= state.days_away_left + 1e-6
    weeks = [stay["week"] for stay in route.stays]
    assert weeks == sorted(weeks)  # several stays a week may follow each other, in order
    for week in set(weeks):
        hubs = [stay["stay"].hub for stay in route.stays if stay["week"] == week]
        assert len(hubs) == len(set(hubs))  # a hub once a week
        assert sum(len(stay["dates"]) for stay in route.stays if stay["week"] == week) <= MOST_DAYS_A_WEEK
    previous_date = -math.inf
    for stay in route.stays:
        packages = problem.model.packages[stay["stay"].hub]
        assert stay["stay"].days <= packages.outings[stay["week"], stay["stay"].package]  # never idle
        assert len(stay["dates"]) == stay["stay"].days
        for date in stay["dates"]:
            assert kind_of(problem, date) == BIRD and problem.week_of_date(date) == stay["week"]
            assert date > previous_date
            previous_date = date
    for leg in route.legs:
        for date in leg["dates"]:
            assert kind_of(problem, date) in (BIRD, AWAY)  # never on a HOME or a STAY day
    # away from home only on BIRD and AWAY days: walk the trips
    away_since = state.away_since if state.location != problem.home else None
    events = sorted(
        [(leg["dates"][0] if leg["dates"] else None, leg) for leg in route.legs if leg["dates"]],
        key=lambda event: event[0],
    )
    for _date, leg in events:
        if leg["from"] == problem.home:
            away_since = leg["dates"][0]
        if leg["to"] == problem.home and away_since is not None:
            for day in range(away_since, leg["dates"][-1] + 1):
                assert kind_of(problem, day) != HOME
            away_since = None


def test_a_weekend_birder_is_never_away_on_a_weekday(toy_model):
    problem = problem_with(toy_model, available_weekdays=["sat", "sun"], annual_budget_dollars=6000)
    state = state_on_january_1(problem)
    plan, route = problem.plan_season(state)
    check_route(problem, state, plan, route)
    for stay in route.stays:
        if stay["location"] != problem.home:
            assert len(stay["dates"]) <= 2


def test_a_bike_leg_over_several_weekends_is_infeasible_unless_the_weekdays_are_away_days(toy_model):
    desert = ContinentalModel(toy_model, "bike").hub_number("desert")
    weekends = problem_with(toy_model, "bike", modes=["bike"], available_weekdays=["sat", "sun"])
    route = weekends.evaluate({20: Stay(desert, 1, 0)}, state_on_january_1(weekends))
    assert not route.feasible and ("away_on_a_home_day", None) in route.reasons
    away = problem_with(
        toy_model,
        "bike",
        modes=["bike"],
        available_weekdays=["sat", "sun"],
        away_weekdays=["mon", "tue", "wed", "thu", "fri"],
    )
    state = state_on_january_1(away)
    route = away.evaluate({20: Stay(desert, 1, 0)}, state)
    check_route(away, state, {20: Stay(desert, 1, 0)}, route)
    assert any(kind_of(away, date) == AWAY for leg in route.legs for date in leg["dates"])  # rides on weekdays


def test_a_short_leg_takes_a_day_when_it_does_not_fit_beside_the_outing(toy_model):
    problem = problem_with(toy_model, annual_budget_dollars=None)
    desert = problem.model.hub_number("desert")
    problem.legs.days = problem.legs.days.copy()
    problem.legs.hours = problem.legs.hours.copy()
    problem.legs.days[problem.home, desert] = 0  # a made-up 1.9-hour leg
    problem.legs.hours[problem.home, desert] = 1.9
    limit = problem.profile.outing_hours_limit
    assert problem.leg_length(problem.home, desert, None, limit - 2.0) == 0
    assert problem.leg_length(problem.home, desert, None, limit - 1.0) == 1
    assert problem.leg_length(problem.home, desert, limit - 1.0, limit - 1.0) == 1
    assert problem.leg_length(problem.home, desert, limit - 1.0, limit - 3.0) == 0


def test_the_trip_home_must_fit_before_december_31(toy_model):
    for must_return, feasible in [(True, False), (False, True)]:
        problem = problem_with(toy_model, "bike", modes=["bike"], must_return_home=must_return)
        north = problem.model.hub_number("north")  # over a month by bike
        assert problem.legs.days[north, problem.home] > 14
        state = state_on_january_1(problem)
        route = problem.evaluate({50: Stay(north, 1, 0)}, state)
        assert route.feasible == feasible, route.reasons
        if not feasible:
            assert ("no_time_to_return", None) in route.reasons


def test_a_stay_longer_than_its_outings_is_rejected(toy_model):
    problem = problem_with(toy_model)
    gulf = problem.model.hub_number("gulf")
    outings = int(problem.model.packages[gulf].outings[20, 0])
    assert outings < 7  # 4 hotspots: the guard allows few outings
    state = state_on_january_1(problem)
    assert problem.evaluate({20: Stay(gulf, outings, 0)}, state).feasible
    route = problem.evaluate({20: Stay(gulf, outings + 1, 0)}, state)
    assert ("idle_days", 20) in route.reasons


def test_max_species_finds_at_least_what_efficient_finds(toy_model):
    values = {}
    for objective in ["max_species", "efficient"]:
        problem = problem_with(toy_model, annual_budget_dollars=5000, objective=objective)
        plan, route = problem.plan_season(state_on_january_1(problem))
        values[objective] = (route.value, route.days_used)
    assert values["max_species"][0] >= values["efficient"][0] - 0.5
    assert values["efficient"][1] <= values["max_species"][1]


def test_an_impossible_situation_returns_no_plan_not_a_broken_one(toy_model):
    problem = problem_with(toy_model, annual_budget_dollars=100)
    gulf = problem.model.hub_number("gulf")
    state = ContinentalState(30, 100, math.inf, problem.home, numpy.zeros(problem.number_of_species, dtype=bool))
    plan, route = problem.plan_season(state, fixed={30: Stay(gulf, 2, 0)})  # a chase it cannot afford
    assert plan == {} and route.feasible


@pytest.mark.parametrize("seed", range(6))
def test_random_profiles_and_plans(toy_model, seed):
    """Random profiles, states and plans: the planner's plan is always feasible, and any feasible route keeps every rule."""
    rng = numpy.random.default_rng(seed)
    local_mode = "bike" if seed % 3 == 2 else "car"
    settings = {
        "modes": ["bike"] if local_mode == "bike" else [["car"], ["car", "plane"], ["plane", "car"]][seed % 3],
        "annual_budget_dollars": [None, 1500.0, 5000.0][seed % 3] if local_mode == "car" else None,
        "available_weekdays": [
            ["sat", "sun"],
            ["fri", "sat", "sun"],
            ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
        ][rng.integers(3)],
        "away_weekdays": [[], ["mon", "tue"]][rng.integers(2)],
        "stay_weekdays": [[], ["wed", "thu"]][rng.integers(2)],
        "calendar": {
            (datetime.date(YEAR, 1, 1) + datetime.timedelta(days=int(day))).isoformat(): kind
            for day, kind in zip(rng.integers(0, 365, size=6), ["home", "stay", "travel", "bird", "stay", "home"])
        },
        "max_days_away": [None, 15][rng.integers(2)],
        "must_return_home": bool(rng.integers(2)),
        "objective": ["max_species", "efficient"][rng.integers(2)],
    }
    problem = problem_with(toy_model, local_mode, **settings)
    week = int(rng.integers(0, 48))
    state = ContinentalState(
        week,
        settings["annual_budget_dollars"] or math.inf,
        settings["max_days_away"] or math.inf,
        problem.home,
        rng.random(problem.number_of_species) < 0.3,
    )
    plan, route = problem.plan_season(state)
    check_route(problem, state, plan, route)
    hubs = [hub for hub in range(problem.number_of_hubs) if problem.plannable[hub]]
    for _trial in range(40):
        plan = {}
        for stay_week in rng.choice(range(week, NUMBER_OF_WEEKS), size=int(rng.integers(1, 4)), replace=False):
            plan[int(stay_week)] = Stay(int(rng.choice(hubs)), int(rng.integers(1, 4)), int(rng.integers(2)))
        route = problem.evaluate(plan, state)
        if route.feasible:
            check_route(problem, state, plan, route)


def test_stay_days_let_a_trip_go_on_but_take_no_leg(toy_model):
    """A weekend birder who may stay away on weekdays, but not travel then: a trip spans the weeks, its legs on weekends.

    With home weekdays the same plan is not possible, nor with one home day in the calendar.
    """
    settings = {
        "available_weekdays": ["sat", "sun"],
        "annual_budget_dollars": 6000,
        "lodging_per_night": 0,
        "food_per_day": 0,
    }
    home_weekdays = problem_with(toy_model, **settings)
    stay_weekdays = problem_with(toy_model, stay_weekdays=["mon", "tue", "wed", "thu", "fri"], **settings)
    gulf, desert = home_weekdays.model.hub_number("gulf"), home_weekdays.model.hub_number("desert")
    plan = {20: Stay(gulf, 1, 0), 21: Stay(desert, 1, 0)}
    at_home = home_weekdays.evaluate(plan, state_on_january_1(home_weekdays))
    assert not at_home.feasible and ("away_on_a_home_day", None) in at_home.reasons
    away = stay_weekdays.evaluate(plan, state_on_january_1(stay_weekdays))
    home = stay_weekdays.home
    assert away.feasible and [(leg["from"], leg["to"]) for leg in away.legs] == [
        (home, gulf),
        (gulf, desert),
        (desert, home),
    ]
    for leg in away.legs:
        assert all(kind_of(stay_weekdays, date) in (BIRD, AWAY) for date in leg["dates"])
    stay_days = [
        date
        for date in range(away.legs[0]["dates"][0], away.legs[-1]["dates"][-1])
        if kind_of(stay_weekdays, date) == STAY
    ]
    assert len(stay_days) >= 5 and away.nights_away >= len(stay_days)  # spent away, as nights away
    # the day-by-day calendar wins over the weekdays: a HOME Wednesday between the stays breaks the trip
    wednesday = next(
        datetime.date.fromordinal(date) for date in stay_days if datetime.date.fromordinal(date).weekday() == 2
    )
    blocked = problem_with(
        toy_model,
        stay_weekdays=["mon", "tue", "wed", "thu", "fri"],
        calendar={wednesday.isoformat(): "home"},
        **settings,
    )
    assert kind_of(blocked, wednesday.toordinal()) == HOME
    route = blocked.evaluate(plan, state_on_january_1(blocked))
    assert not route.feasible and ("away_on_a_home_day", None) in route.reasons
    with pytest.raises(ValueError):
        load_big_year_profile(values={"calendar": {"2026-07-04": "vacation"}})


def test_the_way_home_goes_right_after_the_last_stay(toy_model):
    """The way home goes right after the last stay, not the day before the next stay at home.

    Waiting at the hub would pay for nights with no outing; going home at once costs no home day, as the next home stay
    keeps its dates.
    """
    problem = problem_with(toy_model, annual_budget_dollars=None)
    gulf = problem.model.hub_number("gulf")
    home_hub = next(hub for hub in range(len(problem.model.hubs)) if int(problem.location_of_hub[hub]) == problem.home)
    plan = {20: Stay(gulf, 1, 0), 21: Stay(home_hub, 1, 0)}
    route = problem.evaluate(plan, state_on_january_1(problem))
    assert route.feasible, route.reasons
    gulf_stay = next(stay for stay in route.stays if stay["stay"].hub == gulf)
    home_stay = next(stay for stay in route.stays if stay["stay"].hub == home_hub)
    way_home = next(leg for leg in route.legs if leg["to"] == problem.home)
    last_outing = gulf_stay["dates"][-1]
    arrival = way_home["dates"][-1] if way_home["dates"] else way_home["day"]
    assert arrival <= last_outing + max(len(way_home["dates"]), 1)  # home the day the stay ends, or the next
    assert home_stay["dates"][0] > arrival  # the home stay keeps a day of its own after it
    went_out = next(leg for leg in route.legs if leg["from"] == problem.home)
    out_day = went_out["dates"][0] if went_out["dates"] else went_out["day"]
    assert route.nights_away == arrival - out_day  # no night waiting at the hub
