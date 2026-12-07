"""Tests for the replay on real checklists: the extract (pipeline/replay_extract.py) on the table builder's toy EBD files,
and the replay world (experiments/continental_simulator.py ContinentalReplayWorld) that draws from it."""

import json
import os

import numpy
import pytest

from pipeline import build_hub_tables as builder
from pipeline import replay_extract
from tests.test_build_hub_tables import CATALOG, write_ebd


@pytest.fixture(scope="module")
def extracted(tmp_path_factory):
    folder = tmp_path_factory.mktemp("replay")
    catalog = os.path.join(folder, "catalog.json")
    with open(catalog, "w") as f:
        json.dump(CATALOG, f)
    sampling, observations = write_ebd(str(folder))
    model = os.path.join(folder, "model")
    builder.build([sampling], [observations], model, 2024, 2024, catalog=catalog, log=lambda text: None)
    out = os.path.join(folder, "replay")
    summary = replay_extract.extract(model, out, year=2024, log=lambda text: None)
    return model, out, summary


def test_the_extract_keeps_each_usable_checklist_once_with_its_birds(extracted):
    model, out, summary = extracted
    east = replay_extract.load_hub(out, "east")
    spots = builder.hotspots_from(model, builder.load_hub_catalog(os.path.join(model, "hubs.json")))[0]
    rows = {spot["locality_id"]: row for row, spot in enumerate(spots)}
    names = east["names"]
    assert "Ghost" not in names  # incomplete, too long and incidental checklists left out
    grouped = [
        c
        for c in range(len(east["row"]))
        if "Grouped" in [names[s] for s in east["species"][east["indptr"][c] : east["indptr"][c + 1]]]
    ]
    assert len(grouped) == 1  # a shared checklist once
    marsh = numpy.flatnonzero(east["row"] == rows["L1"])
    assert len(marsh) == 28
    found = [sorted(names[s] for s in east["species"][east["indptr"][c] : east["indptr"][c + 1]]) for c in marsh]
    assert found.count(["Heron", "Robin"]) == 14 and found.count(["Robin"]) == 14
    assert set(east["week"].tolist()) <= set(range(5)) and (east["minutes"] == 60).all()
    assert summary["hubs"]["east"]["checklists"] == len(east["row"])


def replay_world(extracted, seed=0):
    from bigbird.continental.model import ContinentalModel
    from experiments.continental_simulator import ContinentalReplayWorld

    model_folder, out, _ = extracted
    model = ContinentalModel(model_folder, "car")
    return model, ContinentalReplayWorld(model, seed, replay_folder=out)


def checklist_birds(model, world, hub, number):
    data = world.replay[hub]
    local = data["species"][data["indptr"][number] : data["indptr"][number + 1]]
    return {
        model.species_names.index(data["names"][k])
        for k in local
        if data["names"][k] in model.species_names and data["model_species"][k] >= 0
    }


def test_an_outing_finds_exactly_one_real_checklists_birds(extracted):
    model, world = replay_world(extracted)
    hub = model.hub_number("east")
    for week in range(4):
        for hotspot in range(world.number_of_hotspots(hub)):
            visit = world.visits.get((hub, hotspot, week), 0)
            number = world.drawn_checklist(hub, week, hotspot, visit)
            found = world.outing(hub, week, [hotspot])
            if number is not None:
                assert found == checklist_birds(model, world, hub, number)
                assert int(world.replay[hub]["row"][number]) == hotspot
                assert abs(int(world.replay[hub]["week"][number]) - week) <= 1


def test_the_draw_is_the_same_for_every_planner(extracted):
    model, first = replay_world(extracted, seed=3)
    _, second = replay_world(extracted, seed=3)
    hub = model.hub_number("east")
    # a second planner visiting in another order gets the same checklist for the same (hotspot, week, visit number)
    a = [first.outing(hub, 2, [h]) for h in (0, 1, 0)]
    b = [second.outing(hub, 2, [h]) for h in (1, 0, 0)]
    assert a[1] == b[0] and a[0] == b[1] and a[2] == b[2]
    assert first.visits[(hub, 0, 2)] == 2


def test_a_hotspot_week_with_no_checklist_falls_back_and_is_counted(extracted):
    model, world = replay_world(extracted)
    hub = model.hub_number("east")
    world.outing(hub, 30, [0])  # the toy checklists are all in January
    world.outing(hub, 1, [0])
    assert world.fallbacks[hub] == [1, 1]


def test_rare_birds_stay_the_simulations(extracted):
    model, world = replay_world(extracted)
    data = world.hub_replay(model.hub_number("east"))
    from bigbird.continental.model import hub_rare_species

    rare = set(hub_rare_species(model.folder, "east")) | set(model.alert_only)
    assert rare, "the toy hub has a rare bird (the Vagrant Owl stakeout)"
    for name, number in zip(data["names"], data["model_species"]):
        if name in rare:
            assert number == -1  # never found from a checklist: only by the world's rare-bird draws


def thin_world(extracted, rule, seed=0, thin=0):
    """A replay world whose hotspot number thin has its checklists moved out of January, the toy's only month.

    Under the "nearest" rule a hotspot-week with no checklist in the band draws from the nearest hotspot of the hub that has
    one, and from the tables when none in the hub has one.
    """
    from bigbird.continental.model import ContinentalModel
    from experiments.continental_simulator import ContinentalReplayWorld

    model_folder, out, _ = extracted
    model = ContinentalModel(model_folder, "car")
    world = ContinentalReplayWorld(model, seed, replay_folder=out, rule=rule)
    hub = model.hub_number("east")
    data = world.hub_replay(hub)
    data["week"] = numpy.where(data["row"] == thin, 40, data["week"]).astype(data["week"].dtype)
    return model, world, hub, data


def test_nearest_draws_from_the_nearest_hotspot_with_a_checklist(extracted):
    from bigbird.continental.hubs import distance_km_points_to

    model, world, hub, data = thin_world(extracted, "nearest")
    others = [h for h in numpy.unique(data["row"]) if h != 0]
    km = distance_km_points_to(
        [data["latitude"][0]], [data["longitude"][0]], data["latitude"][others], data["longitude"][others]
    )[0]
    nearest = others[int(numpy.argmin(km))]
    number = world.drawn_checklist(hub, 2, 0, 0)
    assert number is not None and int(data["row"][number]) == nearest
    assert world.moved == 1 and world.moved_km == [round(float(km.min()), 2)]
    world.outing(hub, 2, [0])
    assert world.fallbacks[hub] == [1, 0]  # replayed (at the neighbour), not fallen back


def test_nearest_draws_the_same_checklist_for_every_planner(extracted):
    _, first, hub, _ = thin_world(extracted, "nearest", seed=5)
    _, second, _, _ = thin_world(extracted, "nearest", seed=5)
    a = [first.outing(hub, 2, [h]) for h in (0, 1, 0)]
    b = [second.outing(hub, 2, [h]) for h in (1, 0, 0)]
    assert a[0] == b[1] and a[2] == b[2]
    assert first.moved_km == second.moved_km


def test_nearest_falls_back_with_no_checklist_in_the_hub_and_own_falls_back_at_once(extracted):
    _, world, hub, _ = thin_world(extracted, "nearest")
    world.outing(hub, 30, [0])  # no hotspot of the hub has a checklist near week 30
    assert world.fallbacks[hub] == [0, 1] and world.moved == 0
    _, own, hub, _ = thin_world(extracted, "own")
    own.outing(hub, 2, [0])  # the "own" rule: straight to the tables
    assert own.fallbacks[hub] == [0, 1] and own.moved == 0
    assert sum(own.outing_density.values()) == 1


def test_an_unknown_replay_rule_is_refused(extracted):
    with pytest.raises(ValueError):
        thin_world(extracted, "anywhere")
