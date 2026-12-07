"""Smoke tests for experiments/run.py and experiments/replay.py: each experiment runs on the toy world for a couple of
simulated years and writes the files it promises."""

import json
import os

import numpy
import pytest

from bigbird import inputs, planner
from bigbird.inputs import load_profile, read_csv_rows, write_csv_rows, write_json
from bigbird.tests import toy_world
from bigbird.tests.conftest import PROJECT_FOLDER
from experiments import replay, run, simulator
from pipeline.files import has_code_changes

CAR_PROFILE = os.path.join(PROJECT_FOLDER, "experiments", "profiles", "stanford_car_budget.json")


@pytest.fixture
def toy_folder(tmp_path):
    return toy_world.save_toy_world(str(tmp_path / "toy"))


def test_compare_without_alerts(toy_folder, tmp_path):
    output_folder = str(tmp_path / "results")
    run.compute(
        "compare",
        toy_folder,
        output_folder,
        profile_file=CAR_PROFILE,
        planner_short_names=["greedy", "horizon"],
        number_of_years=2,
    )
    for filename in [
        "summary.csv",
        "paired_differences.csv",
        "years.csv",
        "itineraries.csv",
        "run_settings.json",
        "final_species.png",
        "difference_vs_reference.png",
        "species_over_time.png",
        "money_left.png",
    ]:
        assert os.path.exists(os.path.join(output_folder, filename))
    summary = read_csv_rows(os.path.join(output_folder, "summary.csv"))
    assert [row["planner"] for row in summary] == ["Greedy", "Receding horizon"]
    assert all(float(row["mean_rare_species"]) == 0 for row in summary)
    # the folder says what made it: command, seed, code commit
    with open(os.path.join(output_folder, "run_settings.json")) as f:
        settings = json.load(f)
    assert settings["seed"] == 0 and settings["command"].startswith("python ") and len(settings["code_commit"]) > 0
    # and the environment: the versions of Python, numpy and matplotlib that ran it
    import platform

    import matplotlib

    assert settings["python"] == platform.python_version() and settings["numpy"] == numpy.__version__
    assert settings["matplotlib"] == matplotlib.__version__
    assert "road_times" in settings and set(settings["road_times"]) == {"car"}


def test_compare_with_two_outings_a_week(toy_folder, tmp_path):
    """Every planner takes at most two outings a week, and some weeks have two."""
    profile = load_profile(CAR_PROFILE)
    with open(CAR_PROFILE) as f:
        values = json.load(f)
    values["outings_per_week"] = 2
    two = str(tmp_path / "two_outings.json")
    with open(two, "w") as f:
        json.dump(values, f)
    output_folder = str(tmp_path / "results")
    results = run.compute(
        "compare",
        toy_folder,
        output_folder,
        profile_file=two,
        use_alerts=True,
        planner_short_names=["random", "greedy", "paced", "horizon-no-alerts", "horizon", "horizon-1stop", "oracle"],
        number_of_years=2,
    )
    for years in results.values():
        for year in years:
            assert max(len(planner.trips_of_action(action)) for action in year["actions"]) <= 2
            assert year["money_spent"] <= profile.annual_budget_dollars + 1e-6
    # greedy spends as it goes and takes two in some weeks; receding horizon, at $400, spreads its outings over the year
    # and in these two toy years never takes two in one week
    assert any(len(action) == 2 for action in results["Greedy"][0]["actions"])
    itineraries = read_csv_rows(os.path.join(output_folder, "itineraries.csv"))
    assert any(" + " in row["action"] for row in itineraries)  # a week's two outings, by name
    with open(os.path.join(output_folder, "run_settings.json")) as f:
        assert json.load(f)["profile"]["outings_per_week"] == 2


def test_compare_with_alerts(toy_folder, tmp_path):
    output_folder = str(tmp_path / "results")
    results = run.compute(
        "compare",
        toy_folder,
        output_folder,
        profile_file=CAR_PROFILE,
        planner_short_names=["horizon-no-alerts", "horizon", "oracle"],
        use_alerts=True,
        number_of_years=2,
    )
    assert set(results.keys()) == {"Receding horizon (ignores alerts)", "Receding horizon", "Oracle (knows presence)"}
    years = read_csv_rows(os.path.join(output_folder, "years.csv"))
    assert len(years) == 6
    assert "rare_species" in years[0]


def test_budget_sweep(toy_folder, tmp_path):
    output_folder = str(tmp_path / "sweep")
    rows = run.compute(
        "budgets",
        toy_folder,
        output_folder,
        profile_file=CAR_PROFILE,
        planner_short_names=["greedy", "horizon"],
        number_of_years=2,
        budgets=[100.0, 300.0],
    )
    assert len(rows) == 4
    assert os.path.exists(os.path.join(output_folder, "species_vs_budget.png"))
    table = read_csv_rows(os.path.join(output_folder, "budget_sweep.csv"))
    assert [row["budget"] for row in table] == ["100", "100", "300", "300"]
    # More money never hurts the receding horizon planner in the same simulated worlds
    horizon = [float(row["mean_species"]) for row in table if row["planner"] == "Receding horizon"]
    assert horizon[1] > horizon[0]
    # No planner spends more than its budget
    for row in table:
        assert float(row["mean_money_spent"]) <= float(row["budget"]) + 1e-6


def test_replay_draws_real_checklists(toy_folder, tmp_path):
    """A stop finds the species of a drawn checklist; a stop with no qualifying checklist finds nothing and is counted."""
    names = toy_world.make_toy_tables().species_names()
    folder = str(tmp_path / "checklists")
    os.makedirs(folder)
    rows = [  # observer, date, start, minutes, locality, checklist, species
        ["o1", "2025-03-05", 480, 60, "TOY0", 1, ";".join(names[:3])],
        ["o2", "2025-03-12", 480, 200, "TOY0", 2, ";".join(names[3:6])],  # too long (over 150 minutes): never drawn
        ["o3", "2025-03-05", 480, 90, "TOY1", 3, names[0]],
        ["o3", "2024-03-05", 480, 90, "TOY2", 4, names[1]],  # not 2025: never drawn
    ]
    write_csv_rows(
        os.path.join(folder, "checklists.csv.gz"),
        ["observer", "date", "start_minutes", "minutes", "locality", "checklist", "species"],
        rows,
    )
    profile = load_profile(CAR_PROFILE)
    planning, world_problem = simulator.load_problems(toy_folder, None, profile, use_alerts=True)
    species, pools = replay.replay_checklists(planning, folder)
    assert len(species) == 2 and species[0][:3].all() and species[0].sum() == 3
    week = inputs.year_and_week("2025-03-05")[1]
    assert list(pools[(0, week)]) == [0] and (0, week + 2) not in pools and (2, week) not in pools
    assert list(pools[(0, week + 1)]) == [0]  # the 3-week window
    world = replay.ReplayWorld(world_problem, 0, planning.alert_model, species, pools)
    to_park = planning.trips_visiting_hotspot[0][0]
    assert list(numpy.nonzero(world.detections(week, to_park))[0]) == [0, 1, 2]
    to_point = planning.trips_visiting_hotspot[4][0]
    assert not world.detections(week, to_point).any() and world.empty_stops == 0
    start = planner.State(week, 400.0, numpy.zeros(planning.number_of_species, dtype=bool))
    world.step(start, to_point)
    assert world.empty_stops == 1  # counted when an outing is taken
    # an outing valued without being taken: the model's expected number, and the drawn checklist's species
    expected, found = replay.expected_and_found(planning, world, start, to_park)
    assert expected == pytest.approx(float(planning.trip_probabilities_by_week[week, to_park].sum()), rel=1e-5)
    assert found == 3 and world.empty_stops == 1
    seen_one = start.species_seen.copy()
    seen_one[1] = True
    assert replay.expected_and_found(planning, world, planner.State(week, 400.0, seen_one), to_park)[1] == 2
    # the whole experiment runs (one year, receding horizon from Jan 1)
    monkeypatch_planners = replay.REPLAY_PLANNERS
    replay.REPLAY_PLANNERS = ["greedy", "horizon"]
    try:
        output = str(tmp_path / "replay")
        os.makedirs(output)
        planners, calibration, totals, ratios = replay.replay(toy_folder, folder, None, profile, 1, 0, output, 1)
    finally:
        replay.REPLAY_PLANNERS = monkeypatch_planners
    assert [row[0] for row in planners] == ["greedy", "horizon"] and totals[0][0] == "Jan 1"
    assert [row[0] for row in ratios] == ["receding horizon's", "random affordable"]
    assert os.path.exists(os.path.join(output, "replay_found_over_expected.csv"))
    years = read_csv_rows(os.path.join(output, "replay_years.csv"))
    assert (
        sorted(set(row["planner"] for row in years)) == ["greedy", "horizon"] and len(years) == 4
    )  # 2 planners x 2 worlds


def test_the_replays_november_state_has_no_money_limit_with_a_no_money_profile(toy_folder, tmp_path):
    situation = str(tmp_path / "situation.json")
    write_json(situation, {"date": "2025-11-10", "budget_remaining_dollars": 73.71, "species_seen": []})
    for profile_name, budget in [
        ("experiments/profiles/stanford_car_budget.json", 73.71),
        ("bigbird/demo/profile.json", float("inf")),
    ]:
        profile = load_profile(os.path.join(PROJECT_FOLDER, profile_name))
        planning, world_problem = simulator.load_problems(toy_folder, None, profile, use_alerts=True)
        assert replay.november_state(planning, situation).budget_remaining == budget


def test_replay_takes_a_list_of_planners_and_needs_receding_horizon(toy_folder, tmp_path):
    folder = str(tmp_path / "checklists")
    os.makedirs(folder)
    names = toy_world.make_toy_tables().species_names()
    write_csv_rows(
        os.path.join(folder, "checklists.csv.gz"),
        ["observer", "date", "start_minutes", "minutes", "locality", "checklist", "species"],
        [["o1", "2025-03-05", 480, 60, "TOY0", 1, ";".join(names[:3])]],
    )
    output = str(tmp_path / "replay")
    planners, calibration, totals, ratios = run.compute(
        "replay",
        toy_folder,
        output,
        profile_file=CAR_PROFILE,
        planner_short_names=["greedy", "horizon"],
        number_of_years=1,
        checklists_folder=folder,
    )
    assert [row[0] for row in planners] == ["greedy", "horizon"]
    with open(os.path.join(output, "run_settings.json")) as f:
        assert json.load(f)["planners"] == ["greedy", "horizon"]
    with pytest.raises(ValueError):
        run.compute(
            "replay",
            toy_folder,
            output,
            profile_file=CAR_PROFILE,
            planner_short_names=["greedy"],
            number_of_years=1,
            checklists_folder=folder,
        )


def test_replay_can_use_another_years_checklists(toy_folder, tmp_path):
    folder = str(tmp_path / "checklists")
    os.makedirs(folder)
    names = toy_world.make_toy_tables().species_names()
    write_csv_rows(
        os.path.join(folder, "checklists.csv.gz"),
        ["observer", "date", "start_minutes", "minutes", "locality", "checklist", "species"],
        [
            ["o1", "2025-03-05", 480, 60, "TOY0", 1, ";".join(names[:3])],
            ["o2", "2024-03-05", 480, 60, "TOY1", 2, names[0]],
        ],
    )
    planning, world_problem = simulator.load_problems(toy_folder, None, load_profile(CAR_PROFILE), use_alerts=True)
    species, pools = replay.replay_checklists(planning, folder, 2024)
    week = inputs.year_and_week("2024-03-05")[1]
    assert len(species) == 1 and species[0].sum() == 1 and list(pools[(1, week)]) == [0] and (0, week) not in pools
    output = str(tmp_path / "replay_2024")
    run.compute(
        "replay",
        toy_folder,
        output,
        profile_file=CAR_PROFILE,
        planner_short_names=["horizon"],
        number_of_years=1,
        checklists_folder=folder,
        replay_year=2024,
    )
    with open(os.path.join(output, "run_settings.json")) as f:
        assert json.load(f)["replay_year"] == 2024


def test_linked_data_folders_are_not_code_changes():
    # a clean copy with data/ and .venv linked in: git lists them as untracked, but no code changed
    assert not has_code_changes("?? data\n?? .venv")
    assert not has_code_changes("")
    assert not has_code_changes(" M data/results/x.csv")
    assert has_code_changes(" M bigbird/screens.py")
    assert has_code_changes("?? data\n M bigbird/recommend.py")
    assert has_code_changes("R  research/a.py -> research/b.py")
    assert has_code_changes('?? "data folder/x.py"')  # a different folder that only starts with "data"
