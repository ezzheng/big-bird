"""A new home's road times (bigbird/road_times.py).

The rows are written only when every saved mode has answered and the home is still the one that was asked for. Changing
home before that leaves the files untouched.
"""

import numpy
import pytest

from bigbird.inputs import TravelMatrix, load_travel_matrix, save_travel_matrix
from bigbird.road_times import FetchCancelled, fetch_home, home_square_changed


def save_one(folder, profile):
    save_travel_matrix(
        folder,
        profile,
        TravelMatrix(
            ["A", "B"],
            numpy.zeros((2, 2)),
            numpy.zeros((2, 2)),
            {
                "ors_profile": profile,
                "number_of_requests": 0,
                "points": [[0.0, -122.0], [1.0, -122.0]],
                "homes": {},
                "homes_added_order": [],
            },
        ),
    )


def answer(body):
    row = [1.0 for _ in body["destinations"]]
    return {"durations": [row for _ in body["sources"]], "distances": [row for _ in body["sources"]]}


# the same 1 km square is not a new home; a missing earlier home is
def test_the_same_square_is_not_a_new_home():
    assert not home_square_changed(37.4275, -122.1697, 37.43, -122.17)
    assert home_square_changed(37.43, -122.17, 37.50, -122.20)
    assert home_square_changed(None, None, 37.43, -122.17)


# both modes are held until both have answered: when the bike half is abandoned, neither file gains the home
def test_a_home_changed_midway_is_not_written(tmp_path):
    folder = str(tmp_path)
    save_one(folder, "driving-car")
    save_one(folder, "cycling-regular")
    calls = []
    wanted = [True]

    def send(ors_profile, body):
        calls.append(ors_profile)
        if len(calls) == 2:  # the car's two requests are done; the home then changes
            wanted[0] = False
        return answer(body)

    with pytest.raises(FetchCancelled):
        fetch_home(
            folder, 4.0, -122.0, send, pause_seconds=0, sleep=lambda seconds: None, still_wanted=lambda: wanted[0]
        )
    assert calls == ["driving-car", "driving-car"]  # the bike request is not sent
    for profile in ("driving-car", "cycling-regular"):
        matrix = load_travel_matrix(folder, profile)
        assert matrix.location_ids == ["A", "B"]
