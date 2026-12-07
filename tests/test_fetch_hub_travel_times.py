"""Tests for pipeline/fetch_hub_travel_times.py with a fake openrouteservice, never the internet.

Covers the blocks of a request, nan for no route, the saved files the planners read, and resuming after a quota stop.
"""

import os

import numpy
import pytest

from bigbird.continental.hubs import HUB_TRAVEL_FOLDER, ContinentalLegs, load_hub_catalog
from bigbird.continental.model import hub_folder
from bigbird.continental.profile import load_big_year_profile
from bigbird.inputs import distance_km, home_location_id, load_travel_matrix
from bigbird.tests.toy_continent import save_toy_continent
from pipeline import fetch_hub_travel_times as fetcher

HOME = (37.4275, -122.1697)


class FakeORS:
    def __init__(self, fail_after=None):
        self.calls = []
        self.fail_after = fail_after

    def __call__(self, ors_profile, locations, sources, destinations, key):
        if self.fail_after is not None and len(self.calls) >= self.fail_after:
            raise fetcher.QuotaExceeded("quota")
        self.calls.append((ors_profile, len(sources), len(destinations)))
        assert len(sources) * len(destinations) <= 40
        km = [
            [
                2.0 * distance_km(locations[i][1], locations[i][0], locations[j][1], locations[j][0])
                for j in destinations
            ]
            for i in sources
        ]
        km[0][-1] = None  # one pair with no route
        return {"distances": km, "durations": [[None if d is None else d / 90 * 3600 for d in row] for row in km]}


def test_fetch_save_and_use(tmp_path):
    folder = save_toy_continent(str(tmp_path / "toy"))
    fake = FakeORS()
    fetched = fetcher.fetch_all(
        folder, ["car"], "key", [HOME], request=fake, pause=0, max_elements=40, log=lambda t: None
    )
    assert ("hubs", "car") in fetched and len(fetched) == 7  # 6 hubs + the matrix between hubs
    assert all(sources * 6 <= 40 or destinations > 6 for p, sources, destinations in fake.calls)
    local = load_travel_matrix(os.path.join(hub_folder(folder, "desert"), "travel"), "driving-car")
    assert local.location_ids[-1] == home_location_id(32.22, -110.97)  # the base, as the local planner's home
    assert numpy.isnan(local.seconds[0, -1])  # no route, kept as nan
    between = load_travel_matrix(os.path.join(folder, HUB_TRAVEL_FOLDER), "driving-car")
    assert "hub:island" not in between.location_ids  # fly only
    hubs = load_hub_catalog(os.path.join(folder, "hubs.json"))
    legs = ContinentalLegs(
        hubs, load_big_year_profile(values={"modes": ["car"]}), os.path.join(folder, HUB_TRAVEL_FOLDER)
    )
    gulf = [h.id for h in hubs].index("gulf")
    assert not legs.estimated[legs.home, gulf]
    assert legs.km[legs.home, gulf] == pytest.approx(
        2.0 * distance_km(round(HOME[0], 2), round(HOME[1], 2), 29.57, -94.39), rel=1e-6
    )
    # run again: nothing left to fetch
    assert (
        fetcher.fetch_all(
            folder, ["car"], "key", [HOME], request=FakeORS(), pause=0, max_elements=40, log=lambda t: None
        )
        == []
    )


def test_a_quota_stop_keeps_what_was_saved(tmp_path):
    folder = save_toy_continent(str(tmp_path / "toy"))
    with pytest.raises(fetcher.QuotaExceeded):
        fetcher.fetch_all(
            folder, ["car"], "key", [HOME], request=FakeORS(fail_after=3), pause=0, max_elements=40, log=lambda t: None
        )
    saved = [
        h
        for h in ["bay", "pass", "desert", "gulf", "north", "island"]
        if load_travel_matrix(os.path.join(hub_folder(folder, h), "travel"), "driving-car") is not None
    ]
    assert 0 < len(saved) < 6
    rest = fetcher.fetch_all(
        folder, ["car"], "key", [HOME], request=FakeORS(), pause=0, max_elements=40, log=lambda t: None
    )
    assert len(rest) == 7 - len(saved)
