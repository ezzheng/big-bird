"""The simulated continental years (experiments/continental_simulator.py, run_continental.py) on the toy continent.

Covers common random numbers, every limit kept in the played year, the planners' order and the runner.
"""

import json
import os

import numpy
import pytest

from bigbird.continental.model import ContinentalModel, build_packages
from bigbird.continental.profile import load_big_year_profile
from bigbird.tests.toy_continent import save_toy_continent
from experiments import continental_simulator as simulator
from experiments import run_continental


@pytest.fixture(scope="module")
def toy(tmp_path_factory):
    folder = save_toy_continent(str(tmp_path_factory.mktemp("toy")))
    build_packages(folder, load_big_year_profile(values={"modes": ["bike"], "local_mode": "bike"}))
    return folder


def test_common_random_numbers(toy):
    model = ContinentalModel(toy, "car")
    first, second = simulator.ContinentalWorld(model, 5), simulator.ContinentalWorld(model, 5)
    gulf = model.hub_number("gulf")
    assert first.outing(gulf, 16, [0, 1]) == second.outing(gulf, 16, [0, 1])
    assert [(b.species, b.hub, b.first_week, b.last_week) for b in first.rare_birds] == [
        (b.species, b.hub, b.first_week, b.last_week) for b in second.rare_birds
    ]
    other = simulator.ContinentalWorld(model, 6)
    assert [b.first_week for b in other.rare_birds] != [b.first_week for b in first.rare_birds] or not first.rare_birds


@pytest.mark.parametrize(
    "settings",
    [
        {"annual_budget_dollars": 4000},
        {"annual_budget_dollars": 2500, "max_days_away": 6},
        {"modes": ["bike"], "local_mode": "bike", "annual_budget_dollars": None},
    ],
)
def test_a_played_year_keeps_the_limits(toy, settings):
    profile = load_big_year_profile(values=settings)
    for row in simulator.play_year_all(toy, profile, 2026, 1, ["receding_horizon", "greedy", "random", "paced_greedy"]):
        if settings.get("annual_budget_dollars"):
            assert row["money"] <= settings["annual_budget_dollars"] + 1e-6, row
        if settings.get("max_days_away") is not None:
            assert row["nights_away"] <= settings["max_days_away"], row
        assert 0 < row["species"] <= ContinentalModel(toy, profile.local_mode).number_of_species()


def test_receding_horizon_beats_the_baselines(toy):
    profile = load_big_year_profile(values={"annual_budget_dollars": 4000})
    totals = {}
    for seed in [0, 1]:
        for row in simulator.play_year_all(toy, profile, 2026, seed, simulator.PLANNERS):
            totals.setdefault(row["planner"], []).append(row["species"])
    rh = numpy.mean(totals["receding_horizon"])
    assert (
        rh > numpy.mean(totals["greedy"]) and rh > numpy.mean(totals["random"]) and rh > numpy.mean(totals["home_only"])
    )


def test_the_runner_writes_its_folder(toy, tmp_path):
    out = str(tmp_path / "run")
    run_continental.main(
        [
            "--model",
            toy,
            "--set",
            "annual_budget_dollars=3000",
            "--years",
            "2",
            "--planners",
            "receding_horizon,home_only",
            "--out",
            out,
        ]
    )
    summary = json.load(open(os.path.join(out, "summary.json")))
    assert summary["receding_horizon"]["years"] == 2 and "minus_receding_horizon" in summary["home_only"]
    assert len(json.load(open(os.path.join(out, "years.json")))) == 4
    assert json.load(open(os.path.join(out, "run_settings.json")))["settings"] == {"annual_budget_dollars": 3000}


def test_runs_made_in_parts_merge_into_one_paired_run(toy, tmp_path):
    parts = [str(tmp_path / "rh"), str(tmp_path / "base")]
    for part, planners in zip(parts, ["receding_horizon", "home_only"]):
        run_continental.main(
            [
                "--model",
                toy,
                "--set",
                "annual_budget_dollars=3000",
                "--years",
                "2",
                "--planners",
                planners,
                "--out",
                part,
            ]
        )
    out = str(tmp_path / "merged")
    run_continental.main(["--merge"] + parts + ["--out", out])
    summary = json.load(open(os.path.join(out, "summary.json")))
    assert summary["receding_horizon"]["years"] == 2 and "minus_receding_horizon" in summary["home_only"]
    rows = json.load(open(os.path.join(out, "years.json")))
    assert len(rows) == 4 and all("skips" in row and "first_stay_week" in row and "seconds" in row for row in rows)
    settings = json.load(open(os.path.join(out, "run_settings.json")))
    assert [s["planners_in_years"] for s in settings["merged_from"]] == [["receding_horizon"], ["home_only"]]


# The world's cache of hubs is bounded by WORLD_CACHE_HUBS. A hub dropped and birded again gets the same numbers, so a
# year with a cache of one hub is the same year as with every hub kept.
def test_a_bounded_world_cache_plays_the_same_year(toy, monkeypatch):
    profile = load_big_year_profile(values={"annual_budget_dollars": 4000})
    planners = ["receding_horizon", "greedy", "random"]
    monkeypatch.setattr(simulator, "WORLD_CACHE_HUBS", 1000)
    kept = simulator.play_year_all(toy, profile, 2026, 3, planners)
    monkeypatch.setattr(simulator, "WORLD_CACHE_HUBS", 1)
    bounded = simulator.play_year_all(toy, profile, 2026, 3, planners)
    strip = lambda rows: [{k: v for k, v in row.items() if k != "seconds"} for row in rows]
    assert strip(bounded) == strip(kept)
    assert len({trip["hub"] for row in kept for trip in row["trips"]}) > 1  # the year really changes hubs


@pytest.mark.parametrize(
    "settings", [{"annual_budget_dollars": 4000}, {"annual_budget_dollars": 2500, "max_days_away": 6}]
)
def test_paced_greedy_never_spends_more_than_its_weekly_share(toy, monkeypatch, settings):
    # As in the regional paced greedy: planning in week w, it has spent at most budget x (w + 1) / 52 (and as many of
    # its nights), and every plan it makes fits this week's allowance
    profile = load_big_year_profile(values=settings)
    seen = []
    original = simulator.plan_of

    def watched(name, problem, state, rng, previous=None):
        plan, route = original(name, problem, state, rng, previous)
        paced = simulator.paced_state(problem, state)
        seen.append((state.week, state.budget_remaining, state.days_away_left, paced.budget_remaining, route))
        return plan, route

    monkeypatch.setattr(simulator, "plan_of", watched)
    row = simulator.play_year_all(toy, profile, 2026, 1, ["paced_greedy"])[0]
    budget, days = settings["annual_budget_dollars"], settings.get("max_days_away")
    assert seen and row["money"] <= budget + 1e-6
    for week, money_left, days_left, allowance, route in seen:
        assert budget - money_left <= budget * (week + 1) / 52 + 1e-6  # spent so far: within the pace
        if days is not None:
            assert days - days_left <= days * (week + 1) / 52 + 1e-6
        if route is not None and route.feasible:
            assert route.money <= allowance + 1e-6  # the week's plan fits its allowance
    assert sum(1 for _, _, _, _, route in seen if route is not None and route.stays) > 0  # it does bird


def test_the_ceiling_is_receding_horizon_when_the_world_is_the_tables(toy):
    # the ceiling plans on the world's own tables, so on a world that is the planning tables it is receding horizon, year
    # for year (the same world, random numbers and rare birds)
    profile = load_big_year_profile(values={"annual_budget_dollars": 4000})
    rh, ceiling = simulator.play_year_all(toy, profile, 2026, 2, ["receding_horizon", "ceiling"], world_folder=toy)
    assert ceiling["planner"] == "ceiling"
    for key in ["species", "money", "nights_away", "trips", "skips"]:
        assert rh[key] == ceiling[key], key


def test_the_ceiling_plays_the_same_birds_as_receding_horizon(toy, tmp_path):
    # with a world unlike the planning tables, the ceiling's world and receding horizon's draw the same rare birds at the
    # same hotspots and weeks, and an outing finds the same species, so the comparison is paired
    import shutil

    from bigbird.continental.hubs import load_hub_catalog
    from bigbird.continental.model import hub_folder
    from bigbird.inputs import load_tables, save_tables

    world_folder = str(tmp_path / "world")
    shutil.copytree(toy, world_folder)
    for hub in load_hub_catalog(os.path.join(world_folder, "hubs.json")):
        folder = hub_folder(world_folder, hub.id)
        if os.path.exists(os.path.join(folder, "detection_probabilities.npy")):
            tables = load_tables(folder)
            save_tables(
                tables._replace(probabilities=numpy.asarray(tables.probabilities) * 0.7)
                if hasattr(tables, "_replace")
                else type(tables)(
                    numpy.asarray(tables.probabilities) * 0.7,
                    tables.checklist_counts,
                    tables.hotspots,
                    tables.species,
                    tables.metadata,
                ),
                folder,
            )
    profile = load_big_year_profile(values={"modes": ["bike"], "local_mode": "bike"})
    build_packages(world_folder, profile)
    model = ContinentalModel(toy, profile)
    world_model = ContinentalModel(world_folder, profile, packages=False)
    ceiling_model = ContinentalModel(world_folder, profile)
    rh = simulator.ContinentalWorld(model, 3, world_model)
    ceiling = simulator.ContinentalWorld(ceiling_model, 3, world_model, rare_model=model)
    assert rh.rare_birds
    as_names = lambda world, m: [
        (m.species_names[b.species], b.hub, b.hotspot, b.first_week, b.last_week, sorted(b.reported_weeks))
        for b in world.rare_birds
    ]
    assert as_names(rh, model) == as_names(ceiling, ceiling_model)
    gulf = model.hub_number("gulf")
    for week in [10, 30]:
        assert {model.species_names[s] for s in rh.outing(gulf, week, [0, 1])} == {
            ceiling_model.species_names[s] for s in ceiling.outing(gulf, week, [0, 1])
        }


# Over a whole played year a week at home has at most the outings a week, although the year is planned again after
# each stay
@pytest.mark.parametrize("outings", [None, 2])
def test_a_played_week_at_home_keeps_the_outings_cap(toy, outings):
    from bigbird.continental.profile import MOST_HOME_OUTINGS_A_WEEK

    profile = load_big_year_profile(values={"annual_budget_dollars": 4000, "home_outings_per_week": outings})
    limit = MOST_HOME_OUTINGS_A_WEEK if outings is None else outings
    for row in simulator.play_year_all(
        toy, profile, 2026, 0, ["receding_horizon", "home_only", "random", "paced_greedy"]
    ):
        by_week = {}
        for stay in row["trips"]:
            if stay["hub"] == "bay":  # the toy home hub: every stay there is at home
                by_week[stay["week"]] = by_week.get(stay["week"], 0) + stay["days"]
        assert by_week and max(by_week.values()) <= limit, (row["planner"], by_week)
