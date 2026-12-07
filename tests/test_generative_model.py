"""Tests for the simulator's side of the model (experiments/simulator.py): actions, costs, the expected-value formula
against simulation, aligning two years' tables, and a birder with no money limit."""

import json
import os

import numpy
import pytest

from bigbird.inputs import NUMBER_OF_WEEKS, STAY_HOME, Tables, load_profile
from bigbird.planner import BigYearProblem, State, build_greedy_plan
from bigbird.tests.conftest import make_random_tables
from experiments.simulator import (
    align_tables,
    feasible_actions,
    initial_state,
    is_terminal,
    number_of_species_seen,
    step,
)


def test_stay_home_changes_only_the_week(toy_problem):
    state = initial_state(toy_problem)
    next_state, reward = step(toy_problem, state, STAY_HOME, numpy.random.default_rng(0))
    assert next_state.week == 1
    assert next_state.budget_remaining == state.budget_remaining
    assert reward == 0 and number_of_species_seen(next_state) == 0


def test_trip_costs_money_and_counts_only_new_species(toy_problem):
    rng = numpy.random.default_rng(0)
    state = initial_state(toy_problem)
    after_first, first_reward = step(toy_problem, state, 0, rng)
    assert after_first.budget_remaining == pytest.approx(state.budget_remaining - toy_problem.trip_costs[0])
    assert first_reward == number_of_species_seen(after_first)

    after_second, second_reward = step(toy_problem, after_first, 0, rng)
    assert second_reward == number_of_species_seen(after_second) - number_of_species_seen(after_first)


def test_unaffordable_trips_are_not_feasible(toy_problem):
    poor_state = State(0, 12.0, numpy.zeros(toy_problem.number_of_species, dtype=bool))
    actions = feasible_actions(toy_problem, poor_state)
    assert STAY_HOME in actions
    for action in actions:
        if action != STAY_HOME:
            assert toy_problem.trip_costs[action] <= 12.0
    with pytest.raises(ValueError):
        step(toy_problem, poor_state, toy_problem.number_of_trips - 1, numpy.random.default_rng(0))


def test_expected_value_formula_matches_simulation(toy_problem):
    # The planners rely on the exact formula for a fixed plan's expected new species;
    # check it against the average of many simulated runs of the same plan.
    state = initial_state(toy_problem)
    plan, formula_value = build_greedy_plan(toy_problem, state, rank_by_species_per_dollar=True)

    rng = numpy.random.default_rng(1)
    totals = []
    for _ in range(3000):
        current = state
        while not is_terminal(toy_problem, current):
            current, reward = step(toy_problem, current, plan.get(current.week, STAY_HOME), rng)
        totals.append(number_of_species_seen(current))
    standard_error = numpy.std(totals) / numpy.sqrt(len(totals))
    assert abs(numpy.mean(totals) - formula_value) < 4 * standard_error


def test_align_tables_reorders_hotspots_and_unions_species():
    planning = make_random_tables(3, 4, seed=0)
    # The world lists the hotspots in reverse order, lacks species 3, and has one extra species
    world_species = planning.species[:3] + [{"common_name": "Vagrant", "scientific_name": ""}]
    world_probabilities = numpy.zeros((3, NUMBER_OF_WEEKS, 4))
    world_probabilities[:, :, :3] = planning.probabilities[::-1, :, :3]
    world_probabilities[:, :, 3] = 0.1
    world = Tables(world_probabilities, planning.checklist_counts, planning.hotspots[::-1], world_species, {})

    aligned_planning, aligned_world = align_tables(planning, world)
    assert aligned_planning.species_names() == planning.species_names() + ["Vagrant"]
    assert aligned_world.locality_ids() == planning.locality_ids()
    assert numpy.allclose(aligned_world.probabilities[:, :, :3], planning.probabilities[:, :, :3])
    assert numpy.all(aligned_world.probabilities[:, :, 3] == 0)  # species 3: absent in the world
    assert numpy.all(aligned_planning.probabilities[:, :, 4] == 0)  # Vagrant: unknown to the planner
    assert numpy.all(aligned_world.probabilities[:, :, 4] == 0.1)


def test_no_money_limit(toy_tables, car_profile, tmp_path):
    """A null budget makes every trip affordable; the year still has one outing a week and the money spent is counted."""
    from experiments.baselines import make_planner
    from experiments.simulator import World, simulate_big_year

    filename = os.path.join(tmp_path, "no_money.json")
    with open(filename, "w") as f:
        json.dump({"annual_budget_dollars": None}, f)
    profile = load_profile(filename)
    assert profile.annual_budget_dollars is None
    problem = BigYearProblem(toy_tables, profile)
    state = initial_state(problem)
    assert not problem.has_money_limit and state.budget_remaining == float("inf")
    assert len(feasible_actions(problem, state)) == problem.number_of_trips + 1
    world = World(problem, seed=0)
    for short_name in ["random", "greedy", "paced", "horizon"]:
        result = simulate_big_year(problem, world, make_planner(short_name), numpy.random.default_rng(0))
        spent = sum(problem.trip_costs[action] for action in result["actions"] if action != STAY_HOME)
        assert result["money_spent"] == pytest.approx(spent) and numpy.isfinite(result["money_spent"])
        assert len(result["actions"]) == NUMBER_OF_WEEKS
    # With no money to save, greedy and paced greedy are the same planner, and receding horizon
    # goes out every week in which some outing still finds something
    greedy = simulate_big_year(problem, world, make_planner("greedy"), numpy.random.default_rng(0))
    paced = simulate_big_year(problem, world, make_planner("paced"), numpy.random.default_rng(0))
    assert greedy["actions"] == paced["actions"]
    plan, value = build_greedy_plan(problem, state, rank_by_species_per_dollar=False)
    assert len(plan) == NUMBER_OF_WEEKS
