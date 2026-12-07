"""Regional (Bay Area) experiments: simulated Big Years and the real-checklist replay (report Sec. 5.1-5.2, App. C-D).

Every planner faces the same simulated years (common random numbers), so a difference between two planners comes from
their decisions, not from luck.

    python -m experiments.run compare --tables data/tables/bay_area_2016_2024 --world-tables data/tables/bay_area_2025 \
        --alerts --years 64 --workers 8 --out report/results/64years_400budget
    python -m experiments.run budgets --tables ... --world-tables ... --alerts --budgets 100,200,400 --out ...
    python -m experiments.run replay --tables ... --checklists <checklists folder> --situation <file> --out ...

Each saved folder under report/results/ has the exact command in its run_settings.json.

Outputs, in --out:
    compare: summary.csv, paired_differences.csv, years.csv, itineraries.csv and plots
    budgets: budget_sweep.csv
    replay:  replay_planners.csv, replay_calibration.csv, replay_found_over_expected.csv, replay_totals.csv,
             replay_years.csv
and run_settings.json for each.
"""

import argparse
import os

from bigbird.inputs import TRAVEL_MODES, load_profile, load_travel_matrix, write_json
from experiments.baselines import ALL_PLANNER_NAMES, PLANNER_NAMES_WITH_ALERTS, PLANNER_NAMES_WITHOUT_ALERTS
from experiments.compare import (
    BUDGET_PLANNERS_WITH_ALERTS,
    BUDGET_PLANNERS_WITHOUT_ALERTS,
    DEFAULT_BUDGETS,
    budget_sweep,
    compare,
    profile_values,
)
from experiments.replay import REPLAY_MINUTES, REPLAY_PLANNERS, REPLAY_YEAR, replay
from pipeline.files import run_record

EXPERIMENTS = ["compare", "budgets", "replay"]
DEFAULT_PROFILE_FILE = "experiments/profiles/stanford_car_budget.json"  # the $400-a-year birder of Sec. 5.1
DEFAULT_REFERENCE_PLANNER = "horizon"


def write_run_settings(output_folder, settings, record, profile):
    """Write run_settings.json: the command, code commit, inputs and road-time download date of a run."""
    values = dict(record)
    matrix = load_travel_matrix(profile.travel_folder, TRAVEL_MODES[profile.travel_mode]["ors_profile"])
    values["road_times"] = {profile.travel_mode: None if matrix is None else matrix.metadata.get("downloaded_on")}
    values.update(settings)
    write_json(os.path.join(output_folder, "run_settings.json"), values)


def compute(
    experiment,
    tables_folder,
    output_folder,
    world_tables_folder=None,
    profile_file=DEFAULT_PROFILE_FILE,
    planner_short_names=None,
    use_alerts=False,
    number_of_years=100,
    seed=0,
    reference_short_name=DEFAULT_REFERENCE_PLANNER,
    budgets=None,
    workers=1,
    checklists_folder=None,
    situation_file=None,
    replay_year=REPLAY_YEAR,
):
    """Run one experiment, write its results and run_settings.json, and return its result.

    Args:
        experiment: "compare", "budgets" or "replay".
        planner_short_names: planners to run; None means the experiment's defaults.
        budgets: annual budgets in dollars ("budgets" only).
        workers: processes to spread the simulated years over; results are the same for any number.
    """
    if experiment not in EXPERIMENTS:
        raise ValueError("unknown experiment '{}'; choose from {}".format(experiment, EXPERIMENTS))
    started = run_record()  # taken before the run, since the code may change while it runs
    profile = load_profile(profile_file)
    os.makedirs(output_folder, exist_ok=True)

    if planner_short_names is None and experiment == "compare":
        planner_short_names = PLANNER_NAMES_WITH_ALERTS if use_alerts else PLANNER_NAMES_WITHOUT_ALERTS
    if planner_short_names is None and experiment == "budgets":
        planner_short_names = BUDGET_PLANNERS_WITH_ALERTS if use_alerts else BUDGET_PLANNERS_WITHOUT_ALERTS
    if budgets is None:
        budgets = [float(budget) for budget in DEFAULT_BUDGETS.split(",")]

    if experiment == "compare":
        result = compare(
            tables_folder,
            world_tables_folder,
            profile,
            planner_short_names,
            number_of_years,
            seed,
            reference_short_name,
            output_folder,
            use_alerts,
            workers,
        )
    elif experiment == "budgets":
        result = budget_sweep(
            tables_folder,
            world_tables_folder,
            profile,
            planner_short_names,
            budgets,
            number_of_years,
            seed,
            reference_short_name,
            output_folder,
            use_alerts,
            workers,
        )
    else:
        if checklists_folder is None:
            raise ValueError(
                "replay needs --checklists: a folder made by python -m pipeline.build_tables --checklists-only"
            )
        result = replay(
            tables_folder,
            checklists_folder,
            situation_file,
            profile,
            number_of_years,
            seed,
            output_folder,
            workers,
            planner_short_names,
            replay_year,
        )

    settings = {
        "experiment": experiment,
        "tables": tables_folder,
        "world_tables": world_tables_folder if world_tables_folder is not None else tables_folder,
        "profile_file": profile_file,
        "profile": profile_values(profile),
        "alerts": use_alerts or experiment == "replay",
        "number_of_years": number_of_years,
        "seed": seed,
    }
    if experiment == "replay":
        settings.update(
            {
                "checklists": checklists_folder,
                "situation": situation_file,
                "replay_year": replay_year,
                "replay_minutes": list(REPLAY_MINUTES),
                "planners": REPLAY_PLANNERS if planner_short_names is None else planner_short_names,
            }
        )
    else:
        settings["planners"] = planner_short_names
        settings["reference"] = reference_short_name
    if experiment == "budgets":
        settings["budgets"] = budgets
    write_run_settings(output_folder, settings, started, profile)
    print("\nWrote results to {}/".format(output_folder))
    return result


def main():
    parser = argparse.ArgumentParser(description="Simulate Big Years in the Bay Area and compare planners.")
    parser.add_argument("experiment", choices=EXPERIMENTS)
    parser.add_argument("--tables", required=True, help="the tables folder the planners plan with")
    parser.add_argument(
        "--world-tables",
        default=None,
        help="the tables folder that decides what is seen (default: --tables), e.g. a held-out year",
    )
    parser.add_argument("--profile", default=DEFAULT_PROFILE_FILE, help="birder profile JSON (default: %(default)s)")
    parser.add_argument("--alerts", action="store_true", help="simulate rare-bird alerts from the tables' alerts.json")
    parser.add_argument(
        "--planners",
        default=None,
        help="comma-separated planners from {} (default depends on the experiment)".format(ALL_PLANNER_NAMES),
    )
    parser.add_argument("--years", type=int, default=100, help="simulated years per planner (default: %(default)s)")
    parser.add_argument("--seed", type=int, default=0, help="seed of the simulated years (default: %(default)s)")
    parser.add_argument(
        "--reference",
        default=DEFAULT_REFERENCE_PLANNER,
        help="planner the others are paired against (default: %(default)s)",
    )
    parser.add_argument(
        "--budgets",
        default=DEFAULT_BUDGETS,
        help="comma-separated annual budgets in dollars, for 'budgets' (default: %(default)s)",
    )
    parser.add_argument("--workers", type=int, default=1, help="CPU processes (default: 1; results don't depend on it)")
    parser.add_argument(
        "--checklists",
        default=None,
        help="for 'replay': a folder made by python -m pipeline.build_tables --checklists-only",
    )
    parser.add_argument("--situation", default=None, help="for 'replay': a situation file to start the year from")
    parser.add_argument(
        "--replay-year",
        type=int,
        default=REPLAY_YEAR,
        help="for 'replay': the year whose real checklists decide what a stop finds (default: %(default)s)",
    )
    parser.add_argument("--out", required=True, help="the folder to write results to")
    arguments = parser.parse_args()

    planner_short_names = None
    if arguments.planners is not None:
        planner_short_names = [name.strip() for name in arguments.planners.split(",") if name.strip()]
    budgets = [float(budget) for budget in arguments.budgets.split(",") if budget.strip()]
    compute(
        arguments.experiment,
        arguments.tables,
        arguments.out,
        arguments.world_tables,
        arguments.profile,
        planner_short_names,
        arguments.alerts,
        arguments.years,
        arguments.seed,
        arguments.reference,
        budgets,
        arguments.workers,
        arguments.checklists,
        arguments.situation,
        arguments.replay_year,
    )


if __name__ == "__main__":
    main()
