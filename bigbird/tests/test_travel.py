"""Road travel times: reading the saved matrix (bigbird/inputs.py) and pricing trips with it (bigbird/outings.py).

The road times are the made-up ones of bigbird/tests/travel_fixture.py, so every cost and hour below can be checked by hand.
"""

import json
import os

import pytest

from bigbird.inputs import ROAD_DISTANCE_FACTOR, TRAVEL_MODES, distance_km, load_profile
from bigbird.planner import BigYearProblem
from bigbird.tests import travel_fixture
from bigbird.tests.conftest import PROJECT_FOLDER

CAR_PROFILE = os.path.join(PROJECT_FOLDER, "bigbird", "tests", "profile_400.json")


BIKE_PROFILE = os.path.join(PROJECT_FOLDER, "bigbird", "tests", "profile_bike.json")


@pytest.fixture
def travel_folder(tmp_path):
    return travel_fixture.write_travel_fixture(str(tmp_path / "travel"))


def profile_with_travel(filename, travel_folder):
    profile = load_profile(filename)
    profile.travel_folder = travel_folder
    return profile


def test_car_trips_use_both_road_directions(toy_tables, travel_folder):
    problem = BigYearProblem(toy_tables, profile_with_travel(CAR_PROFILE, travel_folder))
    trips = {trip.name: trip for trip in problem.trips}
    # Bayshore Marsh: there 900 s / 9 km, back 1080 s / 10 km; $10 + $0.40 x 19 km; 0.55 h + 1.5 h birding
    marsh = trips["Bayshore Marsh"]
    assert marsh.money_cost == pytest.approx(10 + 0.4 * 19)
    assert marsh.hours == pytest.approx((900 + 1080) / 3600 + 1.5)
    assert not marsh.estimated
    # Distant Point has no road time: the straight-line estimate, marked estimated
    distant = trips["Distant Point"]
    road_km = ROAD_DISTANCE_FACTOR * distance_km(37.4275, -122.1697, 38.000, -122.970)
    assert distant.estimated
    assert distant.money_cost == pytest.approx(10 + 0.4 * 2 * road_km)
    assert distant.hours == pytest.approx(2 * road_km / 50 + 1.5)


def test_bike_range_uses_road_km_and_the_hour_limit_is_door_to_door(toy_tables, travel_folder):
    profile = profile_with_travel(BIKE_PROFILE, travel_folder)
    problem = BigYearProblem(toy_tables, profile)
    trips = {trip.name: trip for trip in problem.trips}
    # Mountain Preserve: 20 road km (within 25); 2 h there, 1.5 h back (downhill), 1.5 h birding
    assert trips["Mountain Preserve"].hours == pytest.approx(2 + 1.5 + 1.5)
    assert trips["Mountain Preserve"].money_cost == pytest.approx(5 + 0.05 * 40)
    # Coastal Bluffs is 30 road km away: beyond the bike's 25 km range
    kinds = {name: kind for name, reason, kind in problem.unreachable_hotspots}
    assert kinds["Coastal Bluffs"] == "range"
    # With a 4.5-hour limit, Mountain Preserve (5 h) is in range but too long
    profile.outing_hours_limit = 4.5
    problem = BigYearProblem(toy_tables, profile)
    kinds = {name: kind for name, reason, kind in problem.unreachable_hotspots}
    assert kinds["Mountain Preserve"] == "hours"
    assert "Mountain Preserve" not in [trip.name for trip in problem.trips]


def test_profile_defaults_and_old_setting_names(toy_tables, travel_folder):
    default = load_profile()
    assert (default.outing_hours_limit, default.hours_birding_per_visit, default.annual_budget_dollars) == (
        8.0,
        1.5,
        None,
    )
    assert TRAVEL_MODES["bike"]["max_one_way_km"] == 25.0
    # The old setting name is refused, not silently ignored
    old_file = os.path.join(os.path.dirname(travel_folder), "old.json")
    with open(old_file, "w") as f:
        json.dump({"weekly_hours_limit": 8}, f)
    with pytest.raises(ValueError):
        load_profile(old_file)
