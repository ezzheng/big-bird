"""Tests for pipeline/fetch_travel_times.py: the download (from a fake server, never the internet), reading the saved
matrix (bigbird/inputs.py), and pricing outings with it (build_trips in bigbird/outings.py).

The road times are the made-up ones of bigbird/tests/travel_fixture.py, so every cost and hour can be checked by hand.
"""

import json
import os
import sys

import numpy
import pytest

from bigbird.inputs import ROAD_DISTANCE_FACTOR, TRAVEL_MODES, distance_km, home_location_id, load_travel_matrix
from bigbird.tests import toy_world, travel_fixture
from bigbird.tests.conftest import PROJECT_FOLDER
from pipeline import fetch_travel_times as fetch
from pipeline.fetch_travel_times import rounded_home, travel_leg

CAR_PROFILE = os.path.join(PROJECT_FOLDER, "experiments", "profiles", "stanford_car_budget.json")
BIKE_PROFILE = os.path.join(PROJECT_FOLDER, "experiments", "profiles", "stanford_bike.json")


@pytest.fixture
def travel_folder(tmp_path):
    return travel_fixture.write_travel_fixture(str(tmp_path / "travel"))


# the download, from a fake server


def test_request_blocks_cover_every_pair_once():
    blocks = fetch.request_blocks(321)
    assert len(blocks) == 7 * 5  # 50 origins x 70 destinations per request
    seen = numpy.zeros((321, 321), dtype=int)
    for origins, destinations in blocks:
        assert len(origins) * len(destinations) <= fetch.MAX_PAIRS_PER_REQUEST
        for origin in origins:
            for destination in destinations:
                seen[origin, destination] += 1
    assert (seen == 1).all()
    with pytest.raises(ValueError):
        fetch.request_blocks(10, 60, 60)  # 3,600 pairs is over the limit


# A fake openrouteservice. The "latitude" of point i is i, so the answer can say which pair it is: 100 * origin +
# destination seconds and origin + destination / 1000 km. Pair (2, 5) has no route.
def fake_send(ors_profile, body):
    origins = [int(round(body["locations"][index][1])) for index in body["sources"]]
    destinations = [int(round(body["locations"][index][1])) for index in body["destinations"]]
    durations = [[None if (o, d) == (2, 5) else 100.0 * o + d for d in destinations] for o in origins]
    distances = [[None if (o, d) == (2, 5) else o + d / 1000 for d in destinations] for o in origins]
    return {"durations": durations, "distances": distances}


def test_fetch_matrix_puts_every_answer_in_its_place():
    points = [(float(index), -122.0) for index in range(130)]  # 130 locations: 3 x 2 = 6 requests
    waits = []
    seconds, kilometers, number_of_requests, unroutable = fetch.fetch_matrix(
        points, "driving-car", fake_send, pause_seconds=3.0, sleep=waits.append
    )
    assert number_of_requests == 6 and unroutable == 1
    assert waits == [3.0] * 5  # a pause between requests, not before the first
    assert seconds[7, 120] == 820 and kilometers[120, 7] == pytest.approx(120.007)
    assert numpy.isnan(seconds[2, 5]) and seconds[5, 2] == 502  # directions are kept apart


def test_add_home_adds_only_the_new_row_and_column():
    """The fake server answers 100 x origin + destination seconds, so the new numbers can be checked by hand. A home
    already saved sends nothing."""
    from bigbird.inputs import TravelMatrix

    seconds = numpy.array([[0.0, 10.0], [11.0, 0.0]])
    kilometers = numpy.array([[0.0, 1.0], [1.5, 0.0]])
    matrix = TravelMatrix(
        ["A", "B"],
        seconds,
        kilometers,
        {
            "ors_profile": "cycling-regular",
            "travel_mode": "bike",
            "number_of_requests": 4,
            "points": [[0.0, -122.0], [1.0, -122.0]],
            "homes": {},
        },
    )

    def send(ors_profile, body):
        assert ors_profile == "cycling-regular"
        origins = [int(round(body["locations"][index][1])) for index in body["sources"]]
        destinations = [int(round(body["locations"][index][1])) for index in body["destinations"]]
        return {
            "durations": [[100.0 * origin + destination for destination in destinations] for origin in origins],
            "distances": [[10.0 * origin + destination for destination in destinations] for origin in origins],
        }

    waits = []
    added, requests_sent = fetch.add_home(matrix, 4.004, -122.001, send, pause_seconds=3.0, sleep=waits.append)
    assert requests_sent == 2 and waits == [3.0]  # one pause between the two directions
    assert added.location_ids == ["A", "B", "home:4.00,-122.00"]
    assert numpy.array_equal(added.seconds[:2, :2], seconds)  # the old block is untouched
    assert numpy.array_equal(added.kilometers[:2, :2], kilometers)
    assert added.seconds[2, 0] == 400 and added.kilometers[2, 0] == 40  # home (latitude 4) to A
    assert added.seconds[1, 2] == 104 and added.kilometers[1, 2] == 14  # B to home
    assert added.seconds[2, 2] == 0 and added.metadata["homes"]["home:4.00,-122.00"] == [4.0, -122.0]
    again, requests_sent = fetch.add_home(added, 4.0, -122.0, send, sleep=waits.append)
    assert requests_sent == 0 and again is added


def test_adding_past_the_limit_drops_the_oldest_added_home():
    """A home from the original download, never listed in homes_added_order, stays. With a limit of 1 the first added
    home goes when the second arrives."""
    from bigbird.inputs import TravelMatrix

    seconds = numpy.array([[0.0, 4.0, 9.0], [4.0, 0.0, 5.0], [9.0, 5.0, 0.0]])
    kilometers = numpy.zeros((3, 3))
    matrix = TravelMatrix(
        ["A", "home:1.00,-122.00", "home:0.00,-122.00"],
        seconds,
        kilometers,
        {
            "ors_profile": "driving-car",
            "travel_mode": "car",
            "number_of_requests": 1,
            "points": [[0.0, -122.0], [1.0, -122.0], [0.0, -122.0]],
            "homes": {"home:1.00,-122.00": [1.0, -122.0], "home:0.00,-122.00": [0.0, -122.0]},
            "homes_added_order": ["home:1.00,-122.00"],
        },
    )

    def send(ors_profile, body):
        return {
            "durations": [[1.0 for _ in body["destinations"]] for _ in body["sources"]],
            "distances": [[1.0 for _ in body["destinations"]] for _ in body["sources"]],
        }

    added, requests_sent = fetch.add_home(
        matrix, 2.0, -122.0, send, pause_seconds=0, sleep=lambda seconds: None, home_limit=1
    )
    assert requests_sent == 2  # out to the 3 places, and back
    assert added.location_ids == ["A", "home:0.00,-122.00", "home:2.00,-122.00"]
    assert added.seconds[0, 1] == 9.0  # A to the original home, unchanged
    assert added.metadata["homes_added_order"] == ["home:2.00,-122.00"]


def test_add_home_does_not_need_the_tables_folder(monkeypatch):
    """--add-home stops only for the missing key; a full download stops for the missing tables folder."""
    monkeypatch.delenv("ORS_API_KEY", raising=False)
    monkeypatch.setattr(sys, "argv", ["fetch_travel_times", "--add-home", "37.42", "-122.17"])
    with pytest.raises(SystemExit) as missing_key:
        fetch.main()
    assert "ORS_API_KEY" in str(missing_key.value)
    monkeypatch.setattr(sys, "argv", ["fetch_travel_times"])
    with pytest.raises(SystemExit) as missing_tables:
        fetch.main()
    assert "tables" in str(missing_tables.value)


def test_compute_saves_what_the_server_said(tmp_path):
    tables_folder = toy_world.save_toy_world(str(tmp_path / "toy"))

    # Fake server for the toy world: seconds = 1000 + 10 x (index of origin) + (index of destination)
    def send(ors_profile, body):
        index_of = {}
        for index in range(len(points)):
            index_of[(round(points[index][1], 6), round(points[index][0], 6))] = index
        origins = [
            index_of[(round(body["locations"][i][0], 6), round(body["locations"][i][1], 6))] for i in body["sources"]
        ]
        destinations = [
            index_of[(round(body["locations"][i][0], 6), round(body["locations"][i][1], 6))]
            for i in body["destinations"]
        ]
        return {
            "durations": [[1000.0 + 10 * o + d for d in destinations] for o in origins],
            "distances": [[1.0 + o + d for d in destinations] for o in origins],
        }

    location_ids, points = fetch.read_locations(tables_folder, [CAR_PROFILE, BIKE_PROFILE])
    # The two profiles share one home, rounded to about 1 km
    assert location_ids == ["TOY0", "TOY1", "TOY2", "TOY3", "TOY4", "home:37.43,-122.17"]
    assert points[-1] == (37.43, -122.17)
    output_folder = str(tmp_path / "travel")
    fetch.compute(tables_folder, [CAR_PROFILE], output_folder, ["car", "bike"], send, sleep=lambda seconds: None)
    for ors_profile in ["driving-car", "cycling-regular"]:
        matrix = load_travel_matrix(output_folder, ors_profile)
        assert fetch.matrix_hours_and_km(matrix, "home:37.43,-122.17", "TOY1") == pytest.approx(
            ((1000 + 50 + 1) / 3600, 7.0)
        )
        assert matrix.metadata["ors_profile"] == ors_profile and matrix.metadata["pairs_without_route"] == 0
    with open(os.path.join(output_folder, "driving-car.json")) as f:
        assert "openrouteservice" in json.load(f)["attribution"]


def test_check_routes_prints_saved_and_other_routes(tmp_path, monkeypatch, capsys):
    tables_folder = toy_world.save_toy_world(str(tmp_path / "toy"))
    folder = travel_fixture.write_travel_fixture(str(tmp_path / "travel"))
    monkeypatch.setattr(fetch, "CHECK_ROUTES", [("car", "TOY1", "a test route"), ("bike", "TOY4", "no route")])
    rows = fetch.check_routes(tables_folder, folder, CAR_PROFILE, route_source=lambda mode, a, b: (1.0, 12.0))
    assert rows[0]["ors"] == pytest.approx((900 / 3600, 9.0))
    assert rows[1]["ors"] is None  # missing in the fixture
    assert "NOT an independent check" in capsys.readouterr().out


# reading the matrix


def test_home_ids_are_rounded_to_about_one_km():
    assert home_location_id(37.4275, -122.1697) == "home:37.43,-122.17"
    assert rounded_home(37.4275, -122.1697) == (37.43, -122.17)


def test_matrix_lookups_and_the_straight_line_fallback(travel_folder):
    matrix = load_travel_matrix(travel_folder, "driving-car")
    assert fetch.matrix_hours_and_km(matrix, travel_fixture.HOME, "TOY1") == pytest.approx((0.25, 9.0))
    assert fetch.matrix_hours_and_km(matrix, "TOY1", travel_fixture.HOME) == pytest.approx((0.3, 10.0))
    assert fetch.matrix_hours_and_km(matrix, travel_fixture.HOME, "TOY4") is None  # no route
    assert fetch.matrix_hours_and_km(matrix, travel_fixture.HOME, "NOT_THERE") is None
    assert load_travel_matrix(travel_folder, "no-such-profile") is None
    # Without a road time: 1.3 x straight-line km at the mode's speed
    home, distant = (37.4275, -122.1697), (38.000, -122.970)
    hours, km, from_matrix = travel_leg(matrix, "car", travel_fixture.HOME, home, "TOY4", distant)
    road_km = ROAD_DISTANCE_FACTOR * distance_km(home[0], home[1], distant[0], distant[1])
    assert (hours, km, from_matrix) == (
        pytest.approx(road_km / TRAVEL_MODES["car"]["speed_kmh"]),
        pytest.approx(road_km),
        False,
    )


def test_a_stopped_download_resumes_without_repeating_requests(tmp_path):
    points = [(float(index), -122.0) for index in range(130)]  # 6 requests
    progress_file = str(tmp_path / "driving-car.partial.npz")
    sent = []

    def send_until_quota(ors_profile, body):
        if len(sent) == 4:
            raise SystemExit("Quota exceeded")
        sent.append(body)
        return fake_send(ors_profile, body)

    with pytest.raises(SystemExit):
        fetch.fetch_matrix(
            points, "driving-car", send_until_quota, sleep=lambda seconds: None, progress_file=progress_file
        )
    assert len(sent) == 4 and os.path.exists(progress_file)

    resumed = []

    def send(ors_profile, body):
        resumed.append(body)
        return fake_send(ors_profile, body)

    seconds, kilometers, number_of_requests, unroutable = fetch.fetch_matrix(
        points, "driving-car", send, sleep=lambda seconds: None, progress_file=progress_file
    )
    assert len(resumed) == 2  # only the 2 missing requests
    full_seconds = fetch.fetch_matrix(points, "driving-car", fake_send, sleep=lambda seconds: None)[0]
    assert numpy.array_equal(numpy.nan_to_num(seconds, nan=-1), numpy.nan_to_num(full_seconds, nan=-1))
    assert unroutable == 1


def test_compute_skips_a_profile_that_is_already_saved(tmp_path):
    tables_folder = toy_world.save_toy_world(str(tmp_path / "toy"))
    folder = travel_fixture.write_travel_fixture(str(tmp_path / "travel"))

    def must_not_send(ors_profile, body):
        raise AssertionError("no request should be sent")

    matrices = fetch.compute(tables_folder, [CAR_PROFILE], folder, ["car", "bike"], must_not_send)
    assert matrices["car"].metadata["source"] == "test fixture"
