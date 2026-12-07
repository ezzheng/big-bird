"""Properties that hold for any input: adding a stop never lowers a chance, and every screen values a plan one way."""

import json
import os

import numpy
import pytest

from bigbird import recommend, screens
from bigbird.inputs import STAY_HOME
from bigbird.planner import best_greedy_plan
from bigbird.tests import toy_world
from bigbird.tests.conftest import PROJECT_FOLDER


def test_adding_a_stop_never_lowers_a_chance(toy_problem):
    single_trip_of = {}
    for action in range(toy_problem.number_of_trips):
        if len(toy_problem.trips[action].hotspot_indices) == 1:
            single_trip_of[toy_problem.trips[action].hotspot_indices[0]] = action
    q = toy_problem.trip_probabilities_by_week
    for action in range(toy_problem.number_of_trips):
        for stop in toy_problem.trips[action].hotspot_indices:
            assert numpy.all(q[:, action, :] >= q[:, single_trip_of[stop], :] - 1e-6)


@pytest.mark.parametrize("date", ["2026-02-10", "2026-05-12", "2026-09-15", "2026-12-01"])
def test_the_screens_use_one_valuation(tmp_path, date):
    """The recommendation is the first outing of the receding-horizon plan and "By Dec 31" is that plan's value.

    No alternative shows a value over the year, and a chase card says "go now" exactly when the recommended outing
    visits the bird.
    """
    folder = toy_world.save_toy_world(str(tmp_path / "toy"))
    situation = str(tmp_path / "situation.json")
    with open(situation, "w") as f:
        json.dump(
            {
                "date": date,
                "budget_remaining_dollars": 150,
                "alerts": [
                    {"species": "Mega rarity 1", "location": "Coastal Bluffs", "first_reported": date},
                    {"species": "Mega rarity 2", "location": "Neighborhood Park", "first_reported": date},
                ],
            },
            f,
        )
    profile = os.path.join(PROJECT_FOLDER, "bigbird", "tests", "profile_400.json")
    result = recommend.compute(folder, profile, situation, show=False)
    problem, state = result["situation"]["problem"], result["situation"]["state"]
    plan, value = best_greedy_plan(problem, state)
    assert [result["action"]] == plan.get(state.week, [STAY_HOME])
    assert result["expected_new_species"] == pytest.approx(value)
    data = screens.weekend(result["situation"], result)
    for option in data["also_good"]:
        assert option["value_by_dec31"] is None
    visited = [] if result["action"] == STAY_HOME else problem.trips[result["action"]].hotspot_indices
    for description in result["situation"]["alert_descriptions"]:
        if "chase_trip" in description:
            assert (description["verdict"]["code"] == "on_plan") == (description["hotspot"] in visited)
