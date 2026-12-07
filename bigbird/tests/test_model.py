"""The planning problem (bigbird/planner.py), profile settings, and table utilities."""

import json
import os

import numpy
import pytest

from bigbird.inputs import ROAD_DISTANCE_FACTOR, TRAVEL_MODES, distance_km, load_profile, load_tables, save_tables
from bigbird.planner import BigYearProblem
from bigbird.tests.conftest import PROJECT_FOLDER, make_random_tables


def test_bike_profile_drops_far_hotspots(toy_tables, bike_profile):
    problem = BigYearProblem(toy_tables, bike_profile)
    trip_names = [trip.name for trip in problem.trips]
    assert "Distant Point" not in trip_names  # out of bike range
    assert len(problem.unreachable_hotspots) == toy_tables.number_of_hotspots() - sum(
        len(trip.hotspot_indices) == 1 for trip in problem.trips
    )
    for trip in problem.trips:
        assert trip.hours <= bike_profile.outing_hours_limit


def test_profile_rejects_unknown_settings(tmp_path):
    filename = os.path.join(tmp_path, "profile.json")
    with open(filename, "w") as f:
        json.dump({"anual_budget_dollars": 100}, f)  # misspelled on purpose
    with pytest.raises(ValueError):
        load_profile(filename)


@pytest.mark.parametrize("settings", [{"travel_mode": "rocket"}, {"travel_mode": ["car"]}, {"travel_modes": ["car"]}])
def test_profile_rejects_bad_travel_modes(tmp_path, settings):
    filename = os.path.join(tmp_path, "profile.json")
    with open(filename, "w") as f:
        json.dump(settings, f)
    with pytest.raises(ValueError):
        load_profile(filename)


def test_one_travel_mode_prices_trips_by_hand(tmp_path):
    """A bike outing is priced and timed from the straight line, and a hotspot past the bike's 25 km is out of reach."""
    tables = make_random_tables(2, 5, seed=0)
    tables.hotspots[0]["latitude"], tables.hotspots[0]["longitude"] = 37.4275, -122.1697 + 0.05  # ~4.4 km east
    tables.hotspots[1]["latitude"], tables.hotspots[1]["longitude"] = 37.4275 + 0.5, -122.1697  # ~56 km north
    profile = load_profile(os.path.join(PROJECT_FOLDER, "bigbird", "tests", "profile_bike.json"))
    profile.travel_folder = str(tmp_path / "no_road_times")
    problem = BigYearProblem(tables, profile)
    assert [trip.travel_mode for trip in problem.trips] == ["bike"]
    near = problem.trips[0]
    near_road_km = ROAD_DISTANCE_FACTOR * distance_km(37.4275, -122.1697, 37.4275, -122.1697 + 0.05)
    bike = TRAVEL_MODES["bike"]
    assert near.money_cost == pytest.approx(bike["fixed_cost_per_trip"] + bike["cost_per_km"] * 2 * near_road_km)
    assert near.hours == pytest.approx(2 * near_road_km / bike["speed_kmh"] + profile.hours_birding_per_visit)
    assert len(problem.unreachable_hotspots) == 1 and problem.unreachable_hotspots[0][2] == "range"


def test_tables_save_and_load_round_trip(tmp_path):
    tables = make_random_tables(3, 10, seed=0)
    save_tables(tables, os.path.join(tmp_path, "tables"))
    loaded = load_tables(os.path.join(tmp_path, "tables"))
    assert numpy.allclose(loaded.probabilities, tables.probabilities)
    assert loaded.species_names() == tables.species_names()
    assert loaded.locality_ids() == tables.locality_ids()
