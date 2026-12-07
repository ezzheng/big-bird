"""The planners (bigbird/planner.py): the lazy greedy plan, the week's limits, and the pickers' search."""

import math

import numpy
import pytest

from bigbird.inputs import COST_TOLERANCE
from bigbird.outings import guard_allows
from bigbird.planner import BigYearProblem, State, best_greedy_plan, build_greedy_plan
from bigbird.tests.conftest import make_random_tables
from bigbird.tests.conftest import state_on_january_1 as initial_state


# The slow, obvious build_greedy_plan, recomputing every gain at every step, which the lazy (heap-based) one must match.
# With 2 outings a week, a week may get a second trip if it passes the guard with the first; that is checked here stop
# by stop with guard_allows, not with the planner's own table.
def naive_greedy_plan(problem, state, rank_by_species_per_dollar, allowed=None):
    probability_missing = (~state.species_seen).astype(float)
    budget_left = state.budget_remaining
    plan = {}
    while True:
        best = None
        best_score = 0.0
        for week in range(state.week, 52):
            if len(plan.get(week, [])) >= problem.outings_per_week:
                continue
            stops_this_week = [stop for trip in plan.get(week, []) for stop in problem.trips[trip].hotspot_indices]
            for trip in range(problem.number_of_trips):
                if problem.trip_costs[trip] > budget_left + COST_TOLERANCE:
                    continue
                if any(
                    not allowed[stop, other]
                    for stop in problem.trips[trip].hotspot_indices
                    for other in stops_this_week
                ):
                    continue
                gain = problem.trip_probabilities_by_week[week, trip] @ probability_missing
                score = gain / problem.trip_costs[trip] if rank_by_species_per_dollar else gain
                if score > best_score:
                    best, best_score = (week, trip), score
        if best is None:
            break
        week, trip = best
        plan[week] = plan.get(week, []) + [trip]
        budget_left -= problem.trip_costs[trip]
        probability_missing = probability_missing * (1 - problem.trip_probabilities_by_week[week, trip])
    return plan


@pytest.mark.parametrize("rank_by_species_per_dollar", [True, False])
def test_lazy_greedy_plan_matches_naive_greedy_plan(car_profile, rank_by_species_per_dollar):
    problem = BigYearProblem(make_random_tables(4, 30, seed=3), car_profile)
    rng = numpy.random.default_rng(0)
    for week in [0, 20, 45]:
        seen = rng.random(problem.number_of_species) < 0.3
        state = State(week, 150.0, seen)
        lazy_plan, _ = build_greedy_plan(problem, state, rank_by_species_per_dollar)
        assert lazy_plan == naive_greedy_plan(problem, state, rank_by_species_per_dollar)


# Eq. 2, stop by stop: E = sum over species of 1 - prod over every stop of every planned trip of (1 - p[stop, week, s])
@pytest.mark.parametrize("rank_by_species_per_dollar", [True, False])
def test_lazy_greedy_plan_matches_naive_greedy_plan_with_two_outings_a_week(car_profile, rank_by_species_per_dollar):
    car_profile.outings_per_week = 2
    tables = make_random_tables(6, 30, seed=3)
    problem = BigYearProblem(tables, car_profile)
    allowed = guard_allows(tables)
    assert not allowed.all() and allowed.any()  # some hotspots are under 1 km apart: the guard matters
    rng = numpy.random.default_rng(0)
    weeks_with_two = 0
    for week, budget in [(0, 150.0), (20, 400.0), (45, math.inf)]:
        seen = rng.random(problem.number_of_species) < 0.3
        state = State(week, budget, seen)
        lazy_plan, value = build_greedy_plan(problem, state, rank_by_species_per_dollar)
        assert lazy_plan == naive_greedy_plan(problem, state, rank_by_species_per_dollar, allowed)
        chance_missed = (~seen).astype(float)
        for plan_week, trips in lazy_plan.items():
            assert len(trips) <= 2
            weeks_with_two += len(trips) == 2
            stops = [stop for trip in trips for stop in problem.trips[trip].hotspot_indices]
            assert len(set(stops)) == len(stops)
            for first in stops:
                for second in stops:
                    assert first == second or allowed[first, second]
            for stop in stops:
                chance_missed = chance_missed * (1 - tables.probabilities[stop, plan_week])
        assert value == pytest.approx((~seen).sum() - chance_missed.sum(), rel=1e-5)
    assert weeks_with_two > 0


def test_outings_done_this_week(car_profile):
    """Outings done this week count toward its limit, and the week's other trips pass the guard with their hotspots."""
    car_profile.outings_per_week = 2
    tables = make_random_tables(6, 30, seed=3)
    problem = BigYearProblem(tables, car_profile)
    allowed = guard_allows(tables)
    seen = numpy.zeros(problem.number_of_species, dtype=bool)
    free_plan, _ = build_greedy_plan(problem, State(10, math.inf, seen), False)
    assert len(free_plan[10]) == 2
    done_stop = problem.trips[free_plan[10][0]].hotspot_indices[0]
    plan, _ = build_greedy_plan(problem, State(10, math.inf, seen, (), 1, (done_stop,)), False)
    assert len(plan.get(10, [])) == 1
    for stop in problem.trips[plan[10][0]].hotspot_indices:
        assert allowed[stop, done_stop]
    # both outings done: nothing more this week, the rest of the year as before
    plan, _ = build_greedy_plan(problem, State(10, math.inf, seen, (), 2, (done_stop,)), False)
    assert 10 not in plan and len(plan) > 0
    # with one outing a week, one outing done fills the week
    car_profile.outings_per_week = 1
    one_a_week = BigYearProblem(tables, car_profile)
    plan, _ = build_greedy_plan(one_a_week, State(10, math.inf, seen, (), 1, (done_stop,)), False)
    assert 10 not in plan and 11 in plan


def test_plan_respects_budget_and_one_trip_per_week(toy_problem):
    state = initial_state(toy_problem)
    plan, value = best_greedy_plan(toy_problem, state)
    total_cost = sum(toy_problem.trip_costs[trip] for trips in plan.values() for trip in trips)
    assert total_cost <= state.budget_remaining + COST_TOLERANCE
    assert all(0 <= week < 52 and len(plan[week]) == 1 for week in plan)  # one trip per week
    assert 0 < value <= toy_problem.number_of_species


def test_plan_from_the_last_state_is_empty(toy_problem):
    end_of_year = State(52, 400.0, numpy.zeros(toy_problem.number_of_species, dtype=bool))
    assert build_greedy_plan(toy_problem, end_of_year, True) == ({}, 0.0)


def test_this_weeks_hour_limits(car_profile):
    """With state.hours_limits this week's trips fit their days; later weeks keep the usual limit."""
    import itertools

    car_profile.outings_per_week = 2
    tables = make_random_tables(6, 30, seed=3)
    problem = BigYearProblem(tables, car_profile)
    seen = numpy.zeros(problem.number_of_species, dtype=bool)
    hours = sorted(set(float(h) for h in problem.trip_hours))
    short = hours[len(hours) // 3]  # a day that only the shorter trips fit
    free_plan, free_value = build_greedy_plan(problem, State(10, math.inf, seen), False)
    same_plan, same_value = build_greedy_plan(problem, State(10, math.inf, seen, hours_limits=None), False)
    assert same_plan == free_plan and same_value == free_value
    for limits in [[math.inf, short], [short, math.inf], [short, short], [short]]:
        plan, _ = build_greedy_plan(problem, State(10, math.inf, seen, hours_limits=limits), False)
        trips = plan.get(10, [])
        assert len(trips) <= len(limits)
        assert any(
            all(problem.trip_hours[trip] <= limit + 1e-9 for trip, limit in zip(order, limits))
            for order in itertools.permutations(trips)
        ), (limits, [problem.trip_hours[trip] for trip in trips])
        for week in plan:
            if week != 10:
                assert len(plan[week]) <= 2  # later weeks: the usual rules
    plan, _ = build_greedy_plan(problem, State(10, math.inf, seen, hours_limits=[short, short]), False)
    assert all(problem.trip_hours[trip] <= short + 1e-9 for trip in plan.get(10, []))


def test_find_names_forgives():
    """find_names forgives case, punctuation, word order and one typo, and takes 4-letter banding codes."""
    from bigbird.situation import find_names, within_one_mistake

    names = [
        "Hermit Thrush",
        "Northern Pintail",
        "Anna's Hummingbird",
        "Black Phoebe",
        "Black-necked Stilt",
        "Don Edwards NWR--Ravenswood Salt Pond SF2",
        "Ocean Beach-- across from Oceanside Water Polution Plant (FOR STATIONARY SEAWATCH ONLY)",
    ]
    assert find_names("thursh", names) == ["Hermit Thrush"]  # two letters swapped
    assert find_names("hummingbrid annas", names) == ["Anna's Hummingbird"]  # word order and a swap
    assert find_names("ANNA'S", names) == ["Anna's Hummingbird"]
    assert find_names("stilt necked", names) == ["Black-necked Stilt"]
    assert find_names("ravenswood don", names) == ["Don Edwards NWR--Ravenswood Salt Pond SF2"]
    assert find_names("seawatch", names) == [names[-1]]
    assert find_names("NOPI", names, use_codes=True) == ["Northern Pintail"]  # a banding code
    assert find_names("BLPH", names, use_codes=True) == ["Black Phoebe"]
    assert find_names("nopi", names) == []  # codes only for species
    assert find_names("blak", names) == ["Black Phoebe", "Black-necked Stilt"]  # in the names' own order
    assert find_names("", names) == names and find_names("  ", names) == names
    assert find_names("zz", names) == [] and find_names("phoebx", names) == ["Black Phoebe"]
    assert within_one_mistake("thrush", "thursh") and within_one_mistake("pintail", "pintal")
    assert within_one_mistake("pintail", "pinntail") and not within_one_mistake("pintail", "pnitial")
