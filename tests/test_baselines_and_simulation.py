"""The simulator and the baselines (experiments/), on the toy world: feasible actions, common random numbers, ties."""

import numpy
import pytest

from bigbird.inputs import STAY_HOME
from bigbird.planner import State, best_greedy_plan, trips_of_action
from bigbird.tests import toy_world
from experiments import baselines
from experiments.baselines import ALL_PLANNER_NAMES, GreedyPlanner, RecedingHorizonPlanner, make_planner
from experiments.simulator import (
    World,
    feasible_week_actions,
    initial_state,
    paired_differences,
    run_experiment,
    simulate_big_year,
)


@pytest.mark.parametrize("short_name", ALL_PLANNER_NAMES)
def test_every_planner_returns_a_feasible_action(toy_problem, short_name):
    planner = make_planner(short_name)
    rng = numpy.random.default_rng(0)
    states = [
        initial_state(toy_problem),
        State(30, 25.0, numpy.zeros(toy_problem.number_of_species, dtype=bool)),
        State(51, 0.0, numpy.ones(toy_problem.number_of_species, dtype=bool)),
    ]
    for state in states:
        assert trips_of_action(planner.choose_action(toy_problem, state, rng)) in feasible_week_actions(
            toy_problem, state
        )


# Every planner but the candidate rules (one outing a week only) chooses up to 2 affordable trips that pass the guard
# with each other. feasible_week_actions lists each pair lower trip first, so the pair is sorted before the check.
@pytest.mark.parametrize(
    "short_name", ["random", "greedy", "paced", "horizon", "horizon-no-alerts", "horizon-1stop", "oracle"]
)
def test_every_planner_returns_feasible_outings_with_two_a_week(toy_problem_two_outings, short_name):
    problem = toy_problem_two_outings
    planner = make_planner(short_name)
    rng = numpy.random.default_rng(0)
    states = [
        initial_state(problem),
        State(30, 25.0, numpy.zeros(problem.number_of_species, dtype=bool)),
        State(40, 400.0, numpy.zeros(problem.number_of_species, dtype=bool)),
        State(51, 0.0, numpy.ones(problem.number_of_species, dtype=bool)),
    ]
    numbers_of_outings = []
    for state in states:
        trips = trips_of_action(planner.choose_action(problem, state, rng))
        assert sorted(trips) in feasible_week_actions(problem, state)
        numbers_of_outings.append(len(trips))
    if short_name != "random":
        assert max(numbers_of_outings) == 2  # with $400 in week 40, a second outing is worth taking


def test_receding_horizon_saves_money_for_fall_migrants(toy_problem):
    # The toy world's built-in test: a good planner visits Distant Point during fall migration.
    distant_point = [trip.name for trip in toy_problem.trips].index("Distant Point")
    fall_visits = 0
    for year in range(10):
        result = simulate_big_year(
            toy_problem, World(toy_problem, year), RecedingHorizonPlanner(), numpy.random.default_rng(year)
        )
        for week in toy_world.FALL_MIGRANT_WEEKS:
            if distant_point in trips_of_action(result["actions"][week]):
                fall_visits += 1
    assert fall_visits >= 10  # at least one fall trip per year on average


def test_receding_horizon_beats_greedy_on_toy_world(toy_problem):
    results = run_experiment(
        toy_problem, toy_problem, [GreedyPlanner(), RecedingHorizonPlanner()], number_of_years=10, show_progress=False
    )
    difference = paired_differences(results, "Greedy")["Receding horizon"]
    assert difference["mean_difference"] > 10


def test_common_random_numbers_give_identical_outcomes(toy_problem):
    # Two copies of the same deterministic planner in the same world must see exactly the same year
    first = simulate_big_year(toy_problem, World(toy_problem, 7), GreedyPlanner(), numpy.random.default_rng(0))
    second = simulate_big_year(toy_problem, World(toy_problem, 7), GreedyPlanner(), numpy.random.default_rng(99))
    assert first["actions"] == second["actions"]
    assert first["species_by_week"] == second["species_by_week"]


def test_candidates_planner_is_never_worse_than_its_base_by_its_own_measure(toy_problem):
    # One step of policy improvement: the chosen first trip's plan value is the largest among the candidates, which
    # include receding horizon's own first trip
    from experiments.baselines import (
        best_first_action,
        candidate_first_actions,
        hotspots_to_chase,
        values_of_first_actions,
    )

    planner = make_planner("horizon+candidates")  # experiments/baselines.py: the tool's rule as a planner
    base = make_planner("horizon")
    state = initial_state(toy_problem)
    rng = numpy.random.default_rng(0)
    for week in range(0, 52, 6):
        state = State(week, 150.0, state.species_seen)
        base_action = baselines.one_outing(base.choose_action(toy_problem, state, rng))
        candidates, chase = candidate_first_actions(
            toy_problem, state, base_action, hotspots_to_chase(toy_problem, state)
        )
        assert candidates[0] == base_action and STAY_HOME in candidates
        values = values_of_first_actions(toy_problem, state, candidates)
        chosen = planner.choose_action(toy_problem, state, rng)
        assert chosen == best_first_action(toy_problem, state, values, candidates)
        assert values[chosen] >= values[base_action] - baselines.NEAR_TIE_SPECIES
        assert values[chosen] >= max(values.values()) - baselines.NEAR_TIE_SPECIES
        for action in candidates:  # each value is the plan that starts with that action
            assert values[action] == pytest.approx(best_greedy_plan(toy_problem, state, first_action=action)[1])


def test_near_ties_break_by_thin_stops_then_driving_and_staying_home_needs_to_be_best(toy_problem):
    # outings within NEAR_TIE_SPECIES of the best are "about the same"
    state = initial_state(toy_problem)
    near_park = toy_problem.trips_visiting_hotspot[0][0]  # Neighborhood Park: little driving
    marsh = toy_problem.trips_visiting_hotspot[1][0]  # Bayshore Marsh: more driving
    assert toy_problem.trips[near_park].hotspot_indices == [0] and toy_problem.trips[marsh].hotspot_indices == [1]
    candidates = [marsh, near_park, STAY_HOME]
    # within 0.5: less driving wins although it is worth 0.3 less
    values = {marsh: 10.0, near_park: 9.7, STAY_HOME: 5.0}
    assert baselines.best_first_action(toy_problem, state, values, candidates) == near_park
    # more than 0.5 apart: the value decides
    values = {marsh: 10.0, near_park: 9.4, STAY_HOME: 5.0}
    assert baselines.best_first_action(toy_problem, state, values, candidates) == marsh
    # a thin stop loses a near-tie even with less driving
    saved = toy_problem.checklist_counts[0, state.week]
    toy_problem.checklist_counts[0, state.week] = 5
    values = {marsh: 10.0, near_park: 9.9, STAY_HOME: 5.0}
    assert baselines.best_first_action(toy_problem, state, values, candidates) == marsh
    toy_problem.checklist_counts[0, state.week] = saved
    # staying home is chosen only when it is worth the most, never for being "about the same"
    assert (
        baselines.best_first_action(toy_problem, state, {marsh: 10.0, near_park: 9.0, STAY_HOME: 10.2}, candidates)
        == STAY_HOME
    )
    assert (
        baselines.best_first_action(toy_problem, state, {marsh: 10.0, near_park: 9.0, STAY_HOME: 9.9}, candidates)
        == marsh
    )


def test_the_two_simpler_candidate_rules_follow_their_definitions(toy_problem):
    # candidates-best takes the highest value; horizon-unless-beaten keeps receding horizon's own trip unless another candidate is
    # worth more than NEAR_TIE_SPECIES more. Checked against values computed here, at many states.
    from experiments.baselines import candidate_first_actions, hotspots_to_chase, values_of_first_actions

    best_value = make_planner("candidates-best")
    unless_beaten = make_planner("horizon-unless-beaten")
    base = make_planner("horizon")
    rng = numpy.random.default_rng(0)
    seen = numpy.zeros(toy_problem.number_of_species, dtype=bool)
    for week in range(0, 52, 3):
        for budget in [20.0, 150.0]:
            state = State(week, budget, seen)
            base_action = baselines.one_outing(base.choose_action(toy_problem, state, rng))
            candidates, chase = candidate_first_actions(
                toy_problem, state, base_action, hotspots_to_chase(toy_problem, state)
            )
            values = values_of_first_actions(toy_problem, state, candidates)
            highest = max(values.values())
            chosen_b = best_value.choose_action(toy_problem, state, rng)
            assert values[chosen_b] == highest
            chosen_c = unless_beaten.choose_action(toy_problem, state, rng)
            if highest > values[base_action] + baselines.NEAR_TIE_SPECIES:
                assert values[chosen_c] == highest
            else:
                assert chosen_c == base_action
        seen = seen.copy()
        seen[week % toy_problem.number_of_species] = True
    # the remembered values belong to one state: a different state is valued again
    baselines.remembered_values.clear()
    unless_beaten.choose_action(toy_problem, State(10, 150.0, seen), rng)
    unless_beaten.choose_action(toy_problem, State(11, 150.0, seen), rng)
    assert len(baselines.remembered_values) == 2
