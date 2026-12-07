"""Hotspots a birder can't use, and the refit 1-4 factor of the selection discount (bigbird/continental/model.py).

A profile's excluded_hotspots list gives each listed hotspot chance 0 in every week for planning and leaves every other
hotspot, and the tables on disk, as they were. A refit 1-4 factor changes only the 1-4 own-week bin. Each setting gives
its own package key, and unset, the key is unchanged. The list here is a toy one; the real list names hotspots, so it is
private.
"""

import json

import numpy
import pytest

from bigbird.continental.model import (
    SELECTION_DISCOUNT,
    discount_of,
    hub_folder,
    hub_planning_tables,
    package_key,
)
from bigbird.continental.profile import load_big_year_profile
from bigbird.inputs import load_tables
from bigbird.tests.test_well_birded import thin_toy


def toy_list(tmp_path, locality_ids):
    path = tmp_path / "excluded.json"
    path.write_text(
        json.dumps({"reviewed": "toy", "hotspots": [{"locality_id": i, "reason": "toy"} for i in locality_ids]})
    )
    return str(path)


def test_a_listed_hotspot_has_no_chances_for_planning_and_the_rest_are_unchanged(tmp_path):
    folder, tables, _ = thin_toy(tmp_path)
    listed = tables.hotspots[1]["locality_id"]
    raw = hub_planning_tables(folder, "bay", profile=load_big_year_profile())
    cut = hub_planning_tables(
        folder,
        "bay",
        profile=load_big_year_profile(values={"excluded_hotspots": toy_list(tmp_path, [listed, "L-not-here"])}),
    )
    assert raw.probabilities[1].max() > 0 and (cut.probabilities[1] == 0).all()
    others = [i for i in range(len(tables.hotspots)) if i != 1]
    assert numpy.allclose(cut.probabilities[others], raw.probabilities[others])
    assert numpy.array_equal(load_tables(hub_folder(folder, "bay")).probabilities, tables.probabilities)


def test_the_refit_factor_changes_only_the_one_to_four_bin(tmp_path):
    folder, tables, own = thin_toy(tmp_path)
    standard = hub_planning_tables(folder, "bay", profile=load_big_year_profile(values={"selection_discount": True}))
    refit = hub_planning_tables(
        folder,
        "bay",
        profile=load_big_year_profile(values={"selection_discount": True, "selection_discount_one_to_four": 0.5}),
    )
    one_to_four = (own >= 1) & (own < 5)
    assert one_to_four.any()
    assert numpy.allclose(refit.probabilities[~one_to_four], standard.probabilities[~one_to_four])
    assert not numpy.allclose(refit.probabilities[one_to_four], standard.probabilities[one_to_four])
    bins = discount_of(load_big_year_profile(values={"selection_discount_one_to_four": 0.5}))["bins"]
    assert [b[3] for b in bins] == [SELECTION_DISCOUNT["bins"][0][3], 0.5]
    assert discount_of(load_big_year_profile()) is SELECTION_DISCOUNT


def test_each_setting_has_its_own_package_key_and_unset_keeps_the_old_one(tmp_path):
    plain = package_key(load_big_year_profile(values={"selection_discount": True}))
    a = package_key(
        load_big_year_profile(values={"selection_discount": True, "excluded_hotspots": toy_list(tmp_path, ["L1"])})
    )
    refit = package_key(
        load_big_year_profile(values={"selection_discount": True, "selection_discount_one_to_four": 0.9})
    )
    assert len({plain, a, refit}) == 3
    assert package_key(load_big_year_profile()) == package_key(
        load_big_year_profile(values={"excluded_hotspots": None})
    )


@pytest.mark.parametrize(
    "values",
    [
        {"excluded_hotspots": "/no/such/list.json"},
        {"excluded_hotspots": 3},
        {"selection_discount_one_to_four": 0},
        {"selection_discount_one_to_four": True},
        {"selection_discount_one_to_four": "0.9"},
    ],
)
def test_a_bad_setting_is_refused(values):
    with pytest.raises(ValueError):
        load_big_year_profile(values=values)


def test_the_website_uses_the_list_only_once_its_package_set_is_saved(tmp_path, monkeypatch):
    """Without the list, or before the package set built with it is saved, the plan's inputs leave it out."""
    import datetime

    from bigbird.website import year_plan

    path = toy_list(tmp_path, ["L1"])
    monkeypatch.setattr(year_plan, "EXCLUDED_HOTSPOTS", path)
    folder = tmp_path / "model"
    folder.mkdir()
    assert not year_plan.exclusions_ready(str(folder))
    key = package_key(
        load_big_year_profile(
            values={
                "selection_discount": True,
                "outing_hours_limit": year_plan.TRIP_OUTING_HOURS,
                "local_mode": "car",
                "excluded_hotspots": path,
                "drop_dead_stops": True,
            }
        )
    )
    (folder / "model_{}.json".format(key)).write_text("{}")
    assert year_plan.exclusions_ready(str(folder))
    monkeypatch.setattr(year_plan, "EXCLUDED_HOTSPOTS", str(tmp_path / "missing.json"))
    assert not year_plan.exclusions_ready(str(folder))
    monkeypatch.setattr(year_plan, "EXCLUDED_HOTSPOTS", path)
    saved = {
        "profile": {"home_latitude": 37.4, "home_longitude": -122.1, "outings_per_week": 1},
        "trips": {"modes": ["car"]},
        "money_left": 1000,
        "situation": {},
    }
    monkeypatch.setitem(year_plan.EXCLUSIONS, "on", False)
    off, _ = year_plan.continental_inputs(saved, datetime.date(2027, 1, 4), ["bay"])
    monkeypatch.setitem(year_plan.EXCLUSIONS, "on", True)
    on, _ = year_plan.continental_inputs(saved, datetime.date(2027, 1, 4), ["bay"])
    assert "excluded_hotspots" not in off and on["excluded_hotspots"] == path and on["drop_dead_stops"] is True
    assert dict(on, excluded_hotspots=None, drop_dead_stops=None) == dict(
        off, excluded_hotspots=None, drop_dead_stops=None
    )


def test_the_website_plans_well_birded_only_once_that_set_is_saved(tmp_path, monkeypatch):
    """The well-birded rule is in the plan's inputs only once the set with the list and the rule is saved."""
    import datetime

    from bigbird.website import year_plan

    path = toy_list(tmp_path, ["L1"])
    monkeypatch.setattr(year_plan, "EXCLUDED_HOTSPOTS", path)
    folder = tmp_path / "model"
    folder.mkdir()

    def save_set(extra):
        values = dict(
            {
                "selection_discount": True,
                "outing_hours_limit": year_plan.TRIP_OUTING_HOURS,
                "local_mode": "car",
                "excluded_hotspots": path,
                "drop_dead_stops": True,
            },
            **extra,
        )
        (folder / "model_{}.json".format(package_key(load_big_year_profile(values=values)))).write_text("{}")

    save_set({})
    assert year_plan.exclusions_ready(str(folder)) and not year_plan.well_birded_ready(str(folder))
    save_set({"well_birded_min_checklists": year_plan.WELL_BIRDED_MIN})
    assert year_plan.well_birded_ready(str(folder))
    saved = {
        "profile": {"home_latitude": 37.4, "home_longitude": -122.1, "outings_per_week": 1},
        "trips": {"modes": ["car"]},
        "money_left": 1000,
        "situation": {},
    }
    monkeypatch.setitem(year_plan.EXCLUSIONS, "on", True)
    monkeypatch.setitem(year_plan.EXCLUSIONS, "well_birded", None)
    before, _ = year_plan.continental_inputs(saved, datetime.date(2027, 1, 4), ["bay"])
    monkeypatch.setitem(year_plan.EXCLUSIONS, "well_birded", year_plan.WELL_BIRDED_MIN)
    after, _ = year_plan.continental_inputs(saved, datetime.date(2027, 1, 4), ["bay"])
    assert "well_birded_min_checklists" not in before and after["well_birded_min_checklists"] == 5
    # the inputs give the key of the set the check found
    assert package_key(load_big_year_profile(values=after)) in [
        p.name[len("model_") : -len(".json")] for p in folder.iterdir()
    ]


def test_the_site_sets_its_planning_switches_when_it_is_made(tmp_path, monkeypatch):
    """The demo and the first page work out a plan's inputs before any planner exists, so the switches must be set."""
    from bigbird.website import year_plan
    from bigbird.website.app import create_app

    path = toy_list(tmp_path, ["L1"])
    monkeypatch.setattr(year_plan, "EXCLUDED_HOTSPOTS", path)
    folder = tmp_path / "model"
    folder.mkdir()
    for extra in ({}, {"well_birded_min_checklists": year_plan.WELL_BIRDED_MIN}):
        values = dict(
            {
                "selection_discount": True,
                "outing_hours_limit": year_plan.TRIP_OUTING_HOURS,
                "local_mode": "car",
                "excluded_hotspots": path,
                "drop_dead_stops": True,
            },
            **extra,
        )
        (folder / "model_{}.json".format(package_key(load_big_year_profile(values=values)))).write_text("{}")
    monkeypatch.setitem(year_plan.EXCLUSIONS, "on", False)
    monkeypatch.setitem(year_plan.EXCLUSIONS, "well_birded", None)
    monkeypatch.setattr(year_plan, "DEFAULT_CONTINENTAL", str(folder))
    create_app(setup_file=str(tmp_path / "setup.json"), continental=str(folder))
    assert year_plan.EXCLUSIONS == {"on": True, "well_birded": year_plan.WELL_BIRDED_MIN}
    create_app(setup_file=str(tmp_path / "setup.json"), continental=str(tmp_path / "another"))
    assert year_plan.EXCLUSIONS == {"on": False, "well_birded": None}


def test_the_well_birded_set_alone_turns_both_switches_on(tmp_path, monkeypatch):
    """When the list grows only the set with both is built again, and the site still plans with both."""
    from bigbird.website import year_plan

    path = toy_list(tmp_path, ["L1"])
    monkeypatch.setattr(year_plan, "EXCLUDED_HOTSPOTS", path)
    folder = tmp_path / "model"
    folder.mkdir()
    monkeypatch.setattr(year_plan, "DEFAULT_CONTINENTAL", str(folder))
    monkeypatch.setitem(year_plan.EXCLUSIONS, "on", False)
    monkeypatch.setitem(year_plan.EXCLUSIONS, "well_birded", None)
    values = {
        "selection_discount": True,
        "outing_hours_limit": year_plan.TRIP_OUTING_HOURS,
        "local_mode": "car",
        "excluded_hotspots": path,
        "well_birded_min_checklists": year_plan.WELL_BIRDED_MIN,
        "drop_dead_stops": True,
    }
    (folder / "model_{}.json".format(package_key(load_big_year_profile(values=values)))).write_text("{}")
    assert not year_plan.exclusions_ready(str(folder))
    year_plan.set_switches(str(folder))
    assert year_plan.EXCLUSIONS == {"on": True, "well_birded": year_plan.WELL_BIRDED_MIN}


def test_the_plan_key_changes_with_the_list_content(tmp_path):
    """The plan's inputs key holds the list's content, not only its path, so a longer list plans the year again."""
    from bigbird.website import year_plan

    path = toy_list(tmp_path, ["L1"])
    values = {"excluded_hotspots": path, "local_mode": "car"}
    before = year_plan.inputs_key(values, {})
    toy_list(tmp_path, ["L1", "L2"])
    assert year_plan.inputs_key(values, {}) != before
    assert year_plan.inputs_key({"local_mode": "car"}, {}) == year_plan.inputs_key({"local_mode": "car"}, {})


def test_with_drop_dead_stops_no_package_outing_visits_a_listed_hotspot(tmp_path):
    """A listed hotspot adds nothing to an outing but costs nothing either, so without drop_dead_stops it rides along.

    With it no package outing visits the hotspot. The setting has its own key, and off, the key is unchanged.
    """
    from bigbird.continental.model import ContinentalModel
    from bigbird.tests.toy_continent import save_toy_continent

    folder = save_toy_continent(str(tmp_path / "toy"), build=False)
    plain = ContinentalModel(folder, load_big_year_profile())
    gulf = plain.hub_number("gulf")
    visits = {}
    for trip in plain.packages[gulf].trips.values():
        for stop in trip["stops"]:
            visits[stop] = visits.get(stop, 0) + 1
    busiest = max(visits, key=visits.get)  # the hotspot the plain packages use most
    hotspots = load_tables(hub_folder(folder, "gulf")).hotspots
    listed = next(h["locality_id"] for h in hotspots if h["name"] == busiest)
    values = {"excluded_hotspots": toy_list(tmp_path, [listed])}
    dropped = ContinentalModel(folder, load_big_year_profile(values=dict(values, drop_dead_stops=True)))
    used = [number for number in numpy.unique(dropped.packages[gulf].trip_of_day) if number >= 0]
    assert used and all(busiest not in dropped.packages[gulf].trips[str(number)]["stops"] for number in used)
    assert package_key(load_big_year_profile(values=values)) != package_key(
        load_big_year_profile(values=dict(values, drop_dead_stops=True))
    )
    assert package_key(load_big_year_profile()) == package_key(load_big_year_profile(values={"drop_dead_stops": False}))
