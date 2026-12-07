"""The selection discount (bigbird/continental/model.py SELECTION_DISCOUNT, Sec. 3.1).

With a profile's selection_discount on, planning chances are scaled at hotspot-weeks with 0 own-week training checklists
(x 0.8493) and with 1 to 4 (x 0.9769), and nowhere else. The tables, the simulated world and the packages built without it
are unchanged.
"""

import hashlib
import json

import numpy
import pytest

from bigbird.continental.model import (
    PACKAGES_VERSION,
    SELECTION_DISCOUNT,
    hub_folder,
    hub_planning_tables,
    own_week_checklists,
    package_key,
    package_settings,
    selection_discounted,
)
from bigbird.continental.profile import load_big_year_profile
from bigbird.inputs import Tables, load_tables, save_tables
from bigbird.tests.toy_continent import save_toy_continent


def three_weeks(own):
    """Each week's checklists summed with the week before and after, cyclic, as checklist_counts.npy holds them."""
    return own + numpy.roll(own, 1, axis=1) + numpy.roll(own, -1, axis=1)


def test_the_own_week_checklists_come_back_exactly_from_the_three_week_sums():
    rng = numpy.random.default_rng(7)
    own = rng.integers(0, 40, size=(30, 52)).astype(float)
    own[rng.random(own.shape) < 0.4] = 0.0
    assert numpy.array_equal(own_week_checklists(three_weeks(own).astype(numpy.float32)), own)
    with pytest.raises(ValueError):
        own_week_checklists(numpy.full((1, 52), 1.5))  # not a 3-week sum of whole checklists


def test_the_discount_touches_only_the_two_thin_bins_and_only_in_planning(tmp_path):
    folder = save_toy_continent(str(tmp_path), build=False)
    tables = load_tables(hub_folder(folder, "bay"))  # bay: no effort adjustment, so planning = the table
    own = numpy.full(tables.checklist_counts.shape, 60.0)
    own[0, :10] = 0.0  # the "0" bin
    own[0, 10:20] = 3.0  # the "1-4" bin
    own[0, 20:30] = 5.0  # 5 or more: untouched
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
    off = load_big_year_profile()
    on = load_big_year_profile(values={"selection_discount": True})
    raw = hub_planning_tables(folder, "bay")  # no profile: the world's and the simulator's reading
    planned_off = hub_planning_tables(folder, "bay", profile=off)
    planned_on = hub_planning_tables(folder, "bay", profile=on)
    assert numpy.allclose(planned_off.probabilities, raw.probabilities)
    factors = numpy.ones(own.shape)
    factors[0, :10], factors[0, 10:20] = 0.8493, 0.9769
    assert numpy.allclose(planned_on.probabilities, raw.probabilities * factors[:, :, None], atol=1e-7)
    assert numpy.allclose(planned_on.probabilities[1:], raw.probabilities[1:])  # other hotspots as they are
    assert numpy.allclose(
        planned_on.probabilities[0, 20:], raw.probabilities[0, 20:]
    )  # 5 or more own checklists: as they are
    # the tables on disk are untouched, and so is a second reading without a profile
    assert numpy.array_equal(load_tables(hub_folder(folder, "bay")).probabilities, tables.probabilities)
    assert numpy.allclose(hub_planning_tables(folder, "bay").probabilities, raw.probabilities)
    assert [row[3] for row in SELECTION_DISCOUNT["bins"]] == [0.8493, 0.9769]
    assert numpy.allclose(selection_discounted(raw.probabilities, three_weeks(own)), planned_on.probabilities)


def test_packages_built_without_the_discount_keep_their_key():
    off = load_big_year_profile()
    on = load_big_year_profile(values={"selection_discount": True})
    assert package_key(off) == package_key(load_big_year_profile(values={"selection_discount": False}))
    assert package_key(on) != package_key(off)
    old_formula = json.dumps([PACKAGES_VERSION, package_settings(off)], sort_keys=True)  # the key before the setting
    assert package_key(off) == "{}_{}".format(
        off.local_mode, hashlib.sha256(old_formula.encode("utf-8")).hexdigest()[:12]
    )
    with pytest.raises(ValueError):
        load_big_year_profile(values={"selection_discount": "yes"})


def test_the_year_planner_keeps_one_model_per_discount(tmp_path):
    # the website's planner keeps its models loaded: a profile with the discount must not get the packages built without it
    from bigbird.website.year_plan import YearPlanner

    folder = save_toy_continent(str(tmp_path))
    planner = YearPlanner(folder)
    off = planner.model_for(load_big_year_profile())
    on = planner.model_for(load_big_year_profile(values={"selection_discount": True}))
    assert off is not on and off.key != on.key
    assert planner.model_for(load_big_year_profile()) is off
