"""The short package: days that leave room for a short drive (model.py PACKAGE_WEIGHTINGS, planner.py SHORT_PACKAGE).

A leg of at most SHORT_LEG_HOURS takes no day of its own only if its hours fit beside that day's outing. A usual
package's days fill outing_hours_limit, so a weekend birder could never stay a night anywhere. On a toy continent with
Pass an hour's drive from the Bay hub and 7.5-hour days: the short package leaves SHORT_LEG_HOURS free in every hub and
week; a weekend at Pass needs it, and the planner finds it; it is never chosen for its birds alone.
"""

import pytest

from bigbird.continental.hubs import SHORT_LEG_HOURS
from bigbird.continental.model import ContinentalModel
from bigbird.continental.planner import SHORT_PACKAGE, ContinentalProblem, Stay, state_on_january_1, week_stays
from bigbird.continental.profile import load_big_year_profile
from bigbird.tests import toy_continent

YEAR = 2026
WEEKEND = {
    "modes": ["car"],
    "available_weekdays": ["sat", "sun"],
    "annual_budget_dollars": 3000,
    "outing_hours_limit": 7.5,
}


@pytest.fixture(scope="module")
def near(tmp_path_factory):
    """The toy continent with Pass about an hour by car from the Bay hub, its hotspots built around its new base."""
    saved = toy_continent.TOY_HUBS
    toy_continent.TOY_HUBS = [hub if hub[0] != "pass" else ("pass", "Toy Pass", 37.95, -121.80, False) for hub in saved]
    try:
        return toy_continent.save_toy_continent(str(tmp_path_factory.mktemp("near")), build=False)
    finally:
        toy_continent.TOY_HUBS = saved


def problem_for(folder, **settings):
    profile = load_big_year_profile(values=settings)
    return ContinentalProblem(ContinentalModel(folder, profile), profile, YEAR)


def test_the_short_package_leaves_room_for_a_short_drive(near):
    problem = problem_for(near, **WEEKEND)
    limit = problem.profile.outing_hours_limit
    for hub in range(problem.number_of_hubs):
        packages = problem.model.packages[hub]
        if packages is None:
            continue
        short = problem.short_package(hub)
        assert short is not None and packages.weightings[short] == SHORT_PACKAGE
        assert (packages.hours[:, short, :] <= limit - SHORT_LEG_HOURS + 1e-9).all()


def test_a_weekend_trip_needs_the_short_package_and_the_planner_finds_it(near):
    problem = problem_for(near, **WEEKEND)
    pass_ = problem.model.hub_number("pass")
    assert problem.legs.days[problem.home, pass_] == 0 and problem.legs.hours[problem.home, pass_] <= SHORT_LEG_HOURS
    packages = problem.model.packages[pass_]
    short = problem.short_package(pass_)
    state = state_on_january_1(problem)
    long_day = problem.evaluate({20: Stay(pass_, 1, 0)}, state)
    assert packages.hours[20, 0, 0] + problem.legs.hours[problem.home, pass_] > problem.profile.outing_hours_limit
    assert not long_day.feasible and ("away_on_a_home_day", None) in long_day.reasons  # the drive spills onto a weekday
    short_day = problem.evaluate({20: Stay(pass_, 1, short)}, state)
    assert short_day.feasible and all(not leg["dates"] for leg in short_day.legs)  # both drives share the stay's day
    assert short_day.value <= long_day.value + 1e-9  # a shorter day finds no more
    plan, route = problem.plan_season(state)
    assert route.feasible
    assert any(stay.hub == pass_ and stay.package == short for value in plan.values() for stay in week_stays(value))


def test_the_short_package_is_never_chosen_for_its_birds(near):
    problem = problem_for(near, **WEEKEND)
    state = state_on_january_1(problem)
    gain, best, money, corridor = problem.stay_gains(state, (~state.species_seen).astype(float))
    for hub in range(problem.number_of_hubs):
        short = problem.short_package(hub)
        if short is not None:
            assert not (best[hub] == short).any()
    # with long days that leave room anyway (10 hours), the plan needs no short package to travel
    roomy = problem_for(near, **dict(WEEKEND, outing_hours_limit=10.0))
    pass_ = roomy.model.hub_number("pass")
    assert roomy.evaluate({20: Stay(pass_, 1, 0)}, state_on_january_1(roomy)).feasible
