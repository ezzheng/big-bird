"""The well-birded limit (bigbird/continental/model.py well_birded_only).

With a profile's well_birded_min_checklists set to N, a hotspot-week with fewer than N own-week training checklists has
chance 0 for planning and every other cell is as it was. The tables, the simulated world and the packages built without the
limit are unchanged.
"""

import hashlib
import json

import numpy
import pytest

from bigbird.continental.model import (
    PACKAGES_VERSION,
    hub_folder,
    hub_planning_tables,
    package_key,
    package_settings,
    well_birded_only,
)
from bigbird.continental.profile import load_big_year_profile
from bigbird.inputs import Tables, load_tables, save_tables
from bigbird.tests.test_selection_discount import three_weeks
from bigbird.tests.toy_continent import save_toy_continent


def thin_toy(tmp_path):
    folder = save_toy_continent(str(tmp_path), build=False)
    tables = load_tables(hub_folder(folder, "bay"))
    own = numpy.full(tables.checklist_counts.shape, 60.0)
    own[0, :10] = 0.0  # no checklist of its own: chances entirely borrowed
    own[0, 10:20] = 3.0  # 1-4
    own[0, 20:30] = 5.0  # 5: the first count a limit of 5 allows
    save_tables(
        Tables(
            tables.probabilities,
            three_weeks(own).astype(numpy.float32),
            tables.hotspots,
            tables.species,
            tables.metadata,
        ),
        hub_folder(folder, "bay"),
    )
    return folder, tables, own


@pytest.mark.parametrize("minimum", [1, 5])
def test_each_arm_zeroes_only_the_hotspot_weeks_below_its_threshold(tmp_path, minimum):
    folder, tables, own = thin_toy(tmp_path)
    raw = hub_planning_tables(folder, "bay")
    limited = hub_planning_tables(
        folder, "bay", profile=load_big_year_profile(values={"well_birded_min_checklists": minimum})
    )
    below = own < minimum
    assert below.any() and (~below).any()
    assert (limited.probabilities[below] == 0).all()
    assert numpy.allclose(limited.probabilities[~below], raw.probabilities[~below])
    # a limit of 1 keeps the 1-4 bin, a limit of 5 removes it; both keep 5 and more
    assert (limited.probabilities[0, 10:20].max() > 0) == (minimum == 1)
    assert numpy.allclose(limited.probabilities[0, 20:30], raw.probabilities[0, 20:30])
    # the tables on disk and the world's reading are untouched
    assert numpy.array_equal(load_tables(hub_folder(folder, "bay")).probabilities, tables.probabilities)
    assert numpy.allclose(hub_planning_tables(folder, "bay").probabilities, raw.probabilities)
    assert numpy.allclose(well_birded_only(raw.probabilities, three_weeks(own), minimum), limited.probabilities)


def test_with_the_limit_unset_the_planning_tables_are_as_before(tmp_path):
    folder, _, _ = thin_toy(tmp_path)
    off = load_big_year_profile()
    assert off.well_birded_min_checklists is None
    plain = hub_planning_tables(folder, "bay", profile=off)
    discounted = hub_planning_tables(folder, "bay", profile=load_big_year_profile(values={"selection_discount": True}))
    both = hub_planning_tables(
        folder,
        "bay",
        profile=load_big_year_profile(values={"selection_discount": True, "well_birded_min_checklists": 5}),
    )
    own = load_tables(hub_folder(folder, "bay")).checklist_counts
    assert numpy.allclose(both.probabilities, well_birded_only(discounted.probabilities, own, 5))
    assert not numpy.allclose(plain.probabilities, both.probabilities)


def test_packages_without_the_limit_keep_their_key_and_each_arm_has_its_own():
    off = load_big_year_profile()
    old_formula = json.dumps([PACKAGES_VERSION, package_settings(off)], sort_keys=True)  # the key before the setting
    assert package_key(off) == "{}_{}".format(
        off.local_mode, hashlib.sha256(old_formula.encode("utf-8")).hexdigest()[:12]
    )
    keys = {
        package_key(load_big_year_profile(values={"selection_discount": True, "well_birded_min_checklists": m}))
        for m in (None, 1, 5)
    }
    assert len(keys) == 3


@pytest.mark.parametrize("bad", [0, -1, 2.5, "5", True])
def test_a_bad_limit_is_refused(bad):
    with pytest.raises(ValueError):
        load_big_year_profile(values={"well_birded_min_checklists": bad})
