"""Exact solutions of tiny Big Year problems by dynamic programming, to measure how far a planner is from optimal.

With a handful of species, trips and weeks, the state space is small enough to compute the value of the optimal policy
and the exact value of any deterministic planner, with no simulation noise. Both come from the same backward recursion

    value(week, budget, seen) = sum over outcomes of P(outcome) * [new species + value(next state)],

where the optimal policy takes the action that makes this largest (the Bellman equation) and a planner takes whatever
its choose_action returns. Only the tests use this; it covers the problem without alerts, with 1 or 2 outings a week
(an action is a week's list of trips, as in experiments/simulator.py).
"""

import numpy

from bigbird.inputs import NUMBER_OF_WEEKS, Tables
from bigbird.planner import State, trips_of_action
from experiments.simulator import feasible_week_actions, week_detection_probabilities


def make_tiny_tables(number_of_hotspots, number_of_species, seed, largest_probability):
    """A few hotspots at different distances and a few species, with random detection probabilities.

    The probabilities change from week to week, so when to go matters as well as where. With a largest_probability of
    0.8 most species get found; with 0.3 most are still missing at the end of the year.
    """
    rng = numpy.random.default_rng(seed)
    probabilities = rng.random((number_of_hotspots, NUMBER_OF_WEEKS, number_of_species)) ** 2 * largest_probability
    hotspots = []
    for index in range(number_of_hotspots):
        hotspots.append(
            {
                "locality_id": "TINY{}".format(index),
                "name": "Tiny hotspot {}".format(index),
                "county": "TEST",
                # each hotspot is about 0.12 degrees (roughly 13 km) farther from home than the last
                "latitude": 37.4275 + 0.02 + 0.12 * index,
                "longitude": -122.1697,
                "number_of_checklists": 100,
            }
        )
    species = [{"common_name": "Species {}".format(s), "scientific_name": ""} for s in range(number_of_species)]
    checklist_counts = numpy.full((number_of_hotspots, NUMBER_OF_WEEKS), 100.0)
    return Tables(probabilities, checklist_counts, hotspots, species, {"source": "tiny test world"})


class ExactSolver:
    def __init__(self, problem):
        if problem.alert_model is not None:
            raise ValueError("the exact solver covers the version without alerts")
        self.problem = problem
        self.optimal_values = {}  # (week, budget, seen) -> value of the optimal policy from that state
        self.policy_values = {}  # (planner name, week, budget, seen) -> value of that planner from that state

    # Every result of taking action, as (probability, species seen afterwards, number of new species). seen is a tuple
    # of booleans; each unseen species the trip can find splits the outcomes in two. A week's two trips find a species
    # with 1 - (1 - q1)(1 - q2).
    def outcomes(self, week, action, seen):
        trips = trips_of_action(action)
        if len(trips) == 0:
            return [(1.0, seen, 0)]
        detection = week_detection_probabilities(self.problem, week, trips)
        results = [(1.0, seen, 0)]
        for species in range(len(seen)):
            probability = detection[species]
            if seen[species] or probability == 0:
                continue
            split_results = []
            for chance, seen_so_far, number_new in results:
                detected = list(seen_so_far)
                detected[species] = True
                split_results.append((chance * probability, tuple(detected), number_new + 1))
                split_results.append((chance * (1 - probability), seen_so_far, number_new))
            results = split_results
        return results

    # the actions allowed with budget dollars left, as lists of trips ([] stays home)
    def feasible_actions(self, budget):
        return feasible_week_actions(self.problem, State(0, budget, None))

    # expected new species from taking action now and then following value_function
    def value_of_action(self, week, budget, seen, action, value_function):
        budget_after = budget
        for trip in trips_of_action(action):
            budget_after = round(budget_after - self.problem.trip_costs[trip], 6)
        total = 0.0
        for chance, seen_after, number_new in self.outcomes(week, action, seen):
            total += chance * (number_new + value_function(week + 1, budget_after, seen_after))
        return total

    # the optimal policy's value (Bellman equation: the best action in every state)
    def optimal_value(self, week, budget, seen):
        if week >= NUMBER_OF_WEEKS:
            return 0.0
        key = (week, budget, seen)
        if key not in self.optimal_values:
            best_value = 0.0
            for action in self.feasible_actions(budget):
                value = self.value_of_action(week, budget, seen, action, self.optimal_value)
                if value > best_value:
                    best_value = value
            self.optimal_values[key] = best_value
        return self.optimal_values[key]

    # a deterministic planner's exact value (policy evaluation: the planner's action in every state)
    def policy_value(self, planner, week, budget, seen):
        if week >= NUMBER_OF_WEEKS:
            return 0.0
        key = (planner.name, week, budget, seen)
        if key not in self.policy_values:
            state = State(week, budget, numpy.array(seen, dtype=bool))
            action = planner.choose_action(self.problem, state, None)

            def value_function(next_week, next_budget, next_seen):
                return self.policy_value(planner, next_week, next_budget, next_seen)

            self.policy_values[key] = self.value_of_action(week, budget, seen, action, value_function)
        return self.policy_values[key]
