"""The simulated year charges what the planner plans with (experiments/continental_simulator.py, prices.py).

With dear lodging and access costs no planner goes over its budget; prices nobody can afford leave everyone at home with
nothing spent; and dearer prices find no more species.
"""

import os

import numpy
import pytest

from bigbird.continental.model import build_packages
from bigbird.continental.profile import load_big_year_profile
from bigbird.tests.toy_continent import save_toy_continent
from experiments import continental_simulator as simulator

BUDGET = 3500
PLANNERS = ["receding_horizon", "greedy", "random", "home_only"]


@pytest.fixture(scope="module")
def toy(tmp_path_factory):
    folder = save_toy_continent(str(tmp_path_factory.mktemp("toy_sim_prices")))
    build_packages(folder, load_big_year_profile(values={"modes": ["bike"], "local_mode": "bike"}))
    return folder


def prices(tmp_path, lodging, access):
    folder = str(tmp_path)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "lodging.csv"), "w") as f:
        f.write(
            "hub_id,month,lodging_dollars,meals_dollars,source\n"
            + "".join(
                "{},,{},{},test\n".format(hub, lodging, 100) for hub in ["pass", "desert", "gulf", "north", "island"]
            )
        )
    with open(os.path.join(folder, "access_costs.csv"), "w") as f:
        f.write("hub_id,dollars,note\nisland,{},test\n".format(access))
    return folder


def years(toy, folder, **settings):
    profile = load_big_year_profile(values=dict({"annual_budget_dollars": BUDGET, "prices": folder}, **settings))
    return [row for seed in (0, 1) for row in simulator.play_year_all(toy, profile, 2026, seed, PLANNERS)]


def test_no_planner_overspends_with_dear_lodging_and_access(toy, tmp_path):
    folder = prices(tmp_path / "dear", lodging=400, access=900)
    for row in years(toy, folder):
        assert row["money"] <= BUDGET + 1e-6, row


def test_prices_nobody_can_afford_leave_everyone_at_home(toy, tmp_path):
    folder = prices(tmp_path / "absurd", lodging=50000, access=50000)
    away = [row for row in years(toy, folder) if row["trips"] and any(trip["hub"] != "bay" for trip in row["trips"])]
    assert away == []
    assert all(row["money"] <= BUDGET + 1e-6 for row in years(toy, folder))


def test_dearer_prices_find_no_more_species(toy, tmp_path):
    cheap = years(toy, prices(tmp_path / "cheap", lodging=0, access=0))
    dear = years(toy, prices(tmp_path / "dear", lodging=400, access=900))
    mean = lambda rows: numpy.mean([row["species"] for row in rows if row["planner"] == "receding_horizon"])
    assert mean(dear) <= mean(cheap) + 1e-9
