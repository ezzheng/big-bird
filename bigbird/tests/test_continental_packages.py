"""The continental model works for any day settings (bigbird/continental/model.py).

Packages are built for a profile's own settings the first time, saved and reused, and rebuilt when a table changes; a
model loaded for other settings is refused; every day of a package fits that profile's day.
"""

import glob
import os
import time

import numpy
import pytest

from bigbird.continental.model import PACKAGE_SETS_KEPT, ContinentalModel, hub_folder
from bigbird.continental.planner import ContinentalProblem, state_on_january_1
from bigbird.continental.profile import load_big_year_profile
from bigbird.inputs import load_tables, save_tables
from bigbird.tests.toy_continent import save_toy_continent


def package_files(folder):
    return sorted(glob.glob(os.path.join(hub_folder(folder, "gulf"), "packages_*.npz")))


def test_packages_follow_the_profile(tmp_path):
    folder = save_toy_continent(str(tmp_path / "toy"), build=False)
    assert package_files(folder) == []
    long_days = load_big_year_profile()
    short_days = load_big_year_profile(values={"outing_hours_limit": 3.0})
    first = ContinentalModel(folder, long_days)  # built now, for these settings
    built = package_files(folder)
    assert len(built) == 1
    modified = os.path.getmtime(built[0])
    time.sleep(0.01)
    ContinentalModel(folder, long_days)  # reused, not rebuilt
    assert os.path.getmtime(built[0]) == modified
    short = ContinentalModel(folder, short_days)  # its own packages
    assert len(package_files(folder)) == 2
    gulf = first.hub_number("gulf")
    for model, profile in [(first, long_days), (short, short_days)]:
        packages = model.packages[gulf]
        for trip in packages.trips.values():
            assert trip["hours"] <= profile.outing_hours_limit + 1e-6  # every day fits that profile's day
    assert short.packages[gulf].cumulative[20, 0, 0].sum() < first.packages[gulf].cumulative[20, 0, 0].sum()
    with pytest.raises(ValueError):
        ContinentalProblem(first, short_days, 2026)  # never planned with the wrong packages
    plan, route = ContinentalProblem(short, short_days, 2026).plan_season(
        state_on_january_1(ContinentalProblem(short, short_days, 2026))
    )
    assert route.feasible


def test_a_changed_table_rebuilds_and_old_sets_are_deleted(tmp_path):
    folder = save_toy_continent(str(tmp_path / "toy"), build=False)
    profile = load_big_year_profile()
    ContinentalModel(folder, profile)
    before = numpy.load(package_files(folder)[0])["cumulative"].copy()
    tables = load_tables(hub_folder(folder, "gulf"))
    tables.probabilities[:] = tables.probabilities * 0.5  # a rebuilt table
    time.sleep(0.01)
    save_tables(tables, hub_folder(folder, "gulf"))
    rebuilt = ContinentalModel(folder, profile)
    after = rebuilt.packages[rebuilt.hub_number("gulf")].cumulative
    assert after.sum() < before.sum()
    for hours in [2.0 + number for number in range(PACKAGE_SETS_KEPT)]:  # one set more than are kept
        ContinentalModel(folder, load_big_year_profile(values={"outing_hours_limit": hours}))
    assert len(package_files(folder)) == PACKAGE_SETS_KEPT
    assert len(glob.glob(os.path.join(folder, "model_*.json"))) == PACKAGE_SETS_KEPT


def test_as_many_stops_as_fit(tmp_path):
    folder = save_toy_continent(str(tmp_path / "toy"), build=False)
    profile = load_big_year_profile()  # no cap: as many as fit, up to 6
    assert profile.max_stops_per_outing is None and profile.stops_limit == 6
    capped = load_big_year_profile(values={"max_stops_per_outing": 2})
    most = {}
    for name, p in [("free", profile), ("capped", capped)]:
        model = ContinentalModel(folder, p)
        packages = model.packages[model.hub_number("gulf")]
        most[name] = max(len(trip["stops"]) for trip in packages.trips.values())
    assert most["capped"] == 2 and most["free"] > 3  # the toy hubs' 4 hotspots fit in one day
