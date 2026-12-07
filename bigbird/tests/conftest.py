"""Shared fixtures for the tests: the toy world, the two small profiles, a random world with no ties.

Run from the project folder:
    .venv/bin/python -m pytest                     # every test
    .venv/bin/python -m pytest bigbird/tests       # the planner and the website (fast, no eBird data)
    .venv/bin/python -m pytest -m "not slow"       # every test that needs no eBird-derived tables or browser
"""

import os
import sys

import numpy
import pytest

PROJECT_FOLDER = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, PROJECT_FOLDER)  # so that "import bigbird" works from any folder

from bigbird.inputs import NUMBER_OF_WEEKS, Tables, load_profile  # noqa: E402
from bigbird.planner import BigYearProblem, State  # noqa: E402
from bigbird.tests import toy_world  # noqa: E402


def state_on_january_1(problem):
    """Week 0, the full budget, nothing seen yet: the start of a whole year's plan."""
    return State(0, problem.total_budget, numpy.zeros(problem.number_of_species, dtype=bool))


@pytest.fixture
def car_profile():
    return load_profile(os.path.join(PROJECT_FOLDER, "bigbird", "tests", "profile_400.json"))


@pytest.fixture
def bike_profile():
    return load_profile(os.path.join(PROJECT_FOLDER, "bigbird", "tests", "profile_bike.json"))


@pytest.fixture
def toy_tables():
    return toy_world.make_toy_tables()


@pytest.fixture
def toy_problem(toy_tables, car_profile):
    return BigYearProblem(toy_tables, car_profile)


# the same toy birder ($400 a year), with up to 2 outings a week
@pytest.fixture
def toy_problem_two_outings(toy_tables, car_profile):
    car_profile.outings_per_week = 2
    return BigYearProblem(toy_tables, car_profile)


def make_random_tables(number_of_hotspots, number_of_species, seed):
    """Hotspots near home with random detection probabilities, so that every (week, trip) has a different value."""
    rng = numpy.random.default_rng(seed)
    probabilities = rng.random((number_of_hotspots, NUMBER_OF_WEEKS, number_of_species)) ** 4 * 0.6
    hotspots = []
    for index in range(number_of_hotspots):
        hotspots.append(
            {
                "locality_id": "R{}".format(index),
                "name": "Random hotspot {}".format(index),
                "county": "TEST",
                "latitude": 37.4275 + 0.05 * rng.random(),
                "longitude": -122.1697 - 0.05 * rng.random(),
                "number_of_checklists": 100,
            }
        )
    species = [{"common_name": "Species {}".format(s), "scientific_name": ""} for s in range(number_of_species)]
    checklist_counts = numpy.full((number_of_hotspots, NUMBER_OF_WEEKS), 100.0)
    return Tables(probabilities, checklist_counts, hotspots, species, {"source": "random test world"})
