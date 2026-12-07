"""How close the planners come to optimal, on tiny problems that can be solved exactly (tests/exact_solver.py).

Run with the table of results printed:
    python -m pytest tests/test_optimality_gap.py -s
"""

import numpy
import pytest

from bigbird.inputs import NUMBER_OF_WEEKS, load_profile
from bigbird.planner import BigYearProblem, State, best_greedy_plan
from experiments.baselines import GreedyPlanner, PacedGreedyPlanner, RecedingHorizonPlanner
from tests.exact_solver import ExactSolver, make_tiny_tables

# Tiny problems: 3 hotspots (one-stop trips cost about $23, $48, and $73), 6 species, and the last 7
# weeks of the year. With up to 3 stops per outing there are 7 trips: 3 one-stop, 3 two-stop, 1 three-stop.
NUMBER_OF_HOTSPOTS = 3
NUMBER_OF_SPECIES = 6
FIRST_WEEK = NUMBER_OF_WEEKS - 7
BUDGETS = [50.0, 100.0, 150.0]
SEEDS = [0, 1, 2, 3, 4, 5]
# Easy birds (most species get found) and hard birds (most are still missing in December)
LARGEST_PROBABILITIES = [0.8, 0.3]


def make_tiny_problem(seed, budget, largest_probability=0.8, max_stops=3, outings_per_week=1):
    profile = load_profile()
    profile.annual_budget_dollars = budget
    profile.max_stops_per_outing = max_stops
    profile.outings_per_week = outings_per_week
    tables = make_tiny_tables(NUMBER_OF_HOTSPOTS, NUMBER_OF_SPECIES, seed, largest_probability)
    return BigYearProblem(tables, profile)


def solve(seed, budget, largest_probability, max_stops, outings_per_week=1):
    """Returns (problem, the optimal value from the start, {planner name: its value from the start})."""
    problem = make_tiny_problem(seed, budget, largest_probability, max_stops, outings_per_week)
    solver = ExactSolver(problem)
    nothing_seen = tuple([False] * NUMBER_OF_SPECIES)
    optimal = solver.optimal_value(FIRST_WEEK, budget, nothing_seen)
    planner_values = {}
    for planner in [GreedyPlanner(), PacedGreedyPlanner(), RecedingHorizonPlanner()]:
        planner_values[planner.name] = solver.policy_value(planner, FIRST_WEEK, budget, nothing_seen)
    return problem, optimal, planner_values


def test_exact_solver_on_a_problem_solved_by_hand(car_profile):
    # One affordable trip in the last week: the best you can do is take the trip with the most
    # expected species, and its value is the sum of its detection probabilities.
    problem = make_tiny_problem(seed=0, budget=80.0)
    solver = ExactSolver(problem)
    nothing_seen = tuple([False] * NUMBER_OF_SPECIES)
    last_week = NUMBER_OF_WEEKS - 1
    expected_species_per_trip = problem.trip_probabilities_by_week[last_week].sum(axis=1)
    assert solver.optimal_value(last_week, 80.0, nothing_seen) == pytest.approx(expected_species_per_trip.max())
    # With no money, nothing can be found
    assert solver.optimal_value(FIRST_WEEK, 0.0, nothing_seen) == 0.0


def test_outcome_probabilities_add_up_to_one():
    problem = make_tiny_problem(seed=1, budget=100.0)
    solver = ExactSolver(problem)
    seen = (True, False, False, True, False, False)
    outcomes = solver.outcomes(FIRST_WEEK, 1, seen)
    assert sum(chance for chance, _, _ in outcomes) == pytest.approx(1.0)
    expected_new = sum(chance * number_new for chance, _, number_new in outcomes)
    state = State(FIRST_WEEK, 100.0, numpy.array(seen))
    assert expected_new == pytest.approx(problem.expected_new_species_this_week(state)[1])


@pytest.mark.parametrize("max_stops", [1, 3])
def test_planners_are_close_to_optimal_on_tiny_problems(max_stops):
    print("\n  Up to {} stop(s) per outing".format(max_stops))
    print("  birds  seed  budget   optimal    greedy     paced   horizon   horizon / optimal")
    fractions_of_optimal = []
    greedy_fractions_of_optimal = []
    for largest_probability in LARGEST_PROBABILITIES:
        for seed in SEEDS:
            for budget in BUDGETS:
                problem, optimal, planner_values = solve(seed, budget, largest_probability, max_stops)
                if max_stops == 3:
                    assert problem.number_of_trips == 7
                horizon = planner_values["Receding horizon"]
                fractions_of_optimal.append(horizon / optimal)
                greedy_fractions_of_optimal.append(planner_values["Greedy"] / optimal)
                print(
                    "  {:5.1f}  {:4d}  {:6.0f}  {:8.3f}  {:8.3f}  {:8.3f}  {:8.3f}   {:6.1%}".format(
                        largest_probability,
                        seed,
                        budget,
                        optimal,
                        planner_values["Greedy"],
                        planner_values["Paced greedy"],
                        horizon,
                        horizon / optimal,
                    )
                )

                # No planner can beat the optimal policy
                for value in planner_values.values():
                    assert value <= optimal + 1e-9
                # Replanning every week should do at least as well as the first plan promised.
                # (Not a theorem for a greedy plan, so we allow a small margin.)
                start = State(FIRST_WEEK, budget, numpy.zeros(NUMBER_OF_SPECIES, dtype=bool))
                _, first_plan_value = best_greedy_plan(problem, start)
                assert horizon >= first_plan_value - 0.05

    print(
        "  Receding horizon: mean {:.1%} of optimal, worst case {:.1%}".format(
            numpy.mean(fractions_of_optimal), numpy.min(fractions_of_optimal)
        )
    )
    print(
        "  Greedy:           mean {:.1%} of optimal, worst case {:.1%}".format(
            numpy.mean(greedy_fractions_of_optimal), numpy.min(greedy_fractions_of_optimal)
        )
    )
    assert numpy.mean(fractions_of_optimal) > 0.97
    assert numpy.min(fractions_of_optimal) > 0.93


# With two outings a week the optimal policy may take any affordable pair of trips that pass the guard: the tiny hotspots
# are about 13 km apart, so any two trips with no stop in common. The guard makes the plan no longer a matroid, so
# greedy's "at least half" guarantee does not apply and this measures the gap instead. Three of the six seeds keep the test
# quick; on all six the planners reach 99.3% of optimal on average, 95.3% at worst.
SEEDS_TWO_OUTINGS = [0, 1, 2]


def test_planners_are_close_to_optimal_with_two_outings_a_week():
    print("\n  Up to 3 stops per outing, up to 2 outings a week")
    print("  birds  seed  budget   optimal    greedy   horizon   horizon / optimal")
    fractions_of_optimal = []
    for largest_probability in LARGEST_PROBABILITIES:
        for seed in SEEDS_TWO_OUTINGS:
            for budget in BUDGETS:
                problem, optimal, planner_values = solve(seed, budget, largest_probability, 3, outings_per_week=2)
                horizon = planner_values["Receding horizon"]
                fractions_of_optimal.append(horizon / optimal)
                print(
                    "  {:5.1f}  {:4d}  {:6.0f}  {:8.3f}  {:8.3f}  {:8.3f}   {:6.1%}".format(
                        largest_probability, seed, budget, optimal, planner_values["Greedy"], horizon, horizon / optimal
                    )
                )
                for value in planner_values.values():
                    assert value <= optimal + 1e-9
                # two outings a week can never be worth less than one (the optimum with one is allowed)
                one_a_week = solve(seed, budget, largest_probability, 3)[1]
                assert optimal >= one_a_week - 1e-9
    print(
        "  Receding horizon: mean {:.1%} of optimal, worst case {:.1%}".format(
            numpy.mean(fractions_of_optimal), numpy.min(fractions_of_optimal)
        )
    )
    assert numpy.mean(fractions_of_optimal) > 0.95
    assert numpy.min(fractions_of_optimal) > 0.90
