"""Invariants of the simulator and the baselines on the toy world: every probability and belief is between 0 and 1, and
no planner spends more than the budget or plans an outing over the hour limit."""

import numpy
import pytest

from bigbird import screens
from bigbird.alerts import AlertModel
from bigbird.inputs import COST_TOLERANCE
from bigbird.planner import BigYearProblem
from bigbird.tests import toy_world
from bigbird.tests.conftest import make_random_tables
from experiments.baselines import make_planner
from experiments.simulator import initial_state, next_alerts, run_experiment


def test_every_probability_is_between_zero_and_one(toy_tables, car_profile):
    for tables in [toy_tables, make_random_tables(6, 30, seed=3)]:
        problem = BigYearProblem(tables, car_profile)
        for table in [problem.trip_probabilities_by_week, problem.hotspot_probabilities_by_week]:
            assert table.min() >= 0 and table.max() <= 1
        state = initial_state(problem)
        for trip in problem.trips[:40]:
            value, at_least_one = screens.stops_value(problem, state, trip.hotspot_indices)
            assert 0 <= at_least_one <= 1 and value >= 0
    # beliefs stay probabilities after any sequence of reports and misses
    model = AlertModel(toy_world.make_toy_alert_settings(), toy_tables)
    nothing_seen = numpy.zeros(BigYearProblem(toy_tables, car_profile, model).number_of_species, dtype=bool)
    rng = numpy.random.default_rng(0)
    alerts = next_alerts(model, (), nothing_seen, [], [], [(0, model.rare_species_indices[0], 1)])
    while len(alerts) > 0:
        assert 0 <= alerts[0].probability_present <= 1 and alerts[0].belief.min() >= 0
        alerts = next_alerts(model, alerts, nothing_seen, [bool(rng.random() < 0.3)], [bool(rng.random() < 0.3)], [])


@pytest.mark.parametrize("budget", [60.0, 400.0])
def test_no_planner_overspends_and_no_outing_is_over_the_hour_limit(toy_tables, car_profile, budget):
    car_profile.annual_budget_dollars = budget
    problem = BigYearProblem(toy_tables, car_profile)
    assert numpy.all(problem.trip_hours <= car_profile.outing_hours_limit + 1e-9)
    planners = [make_planner(name) for name in ["random", "greedy", "paced", "horizon", "horizon-1stop"]]
    results = run_experiment(problem, problem, planners, number_of_years=3, show_progress=False)
    for planner_results in results.values():
        for year in planner_results:
            assert min(year["budget_by_week"]) >= -COST_TOLERANCE
            assert year["money_spent"] <= budget + COST_TOLERANCE
