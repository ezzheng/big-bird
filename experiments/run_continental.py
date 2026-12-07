"""Simulated Big Years over the ABA Area: one command, one results folder (report Sec. 5.3).

    python -m experiments.run_continental --model data/continental/aba_2016_2024 \
        --world data/continental/aba_2025 --profile experiments/profiles/aba_car_plane_30000.json \
        --years 8 --workers 8 --out report/results/continental_runs/aba_car_plane_30000

Every planner plays the same simulated years (year k has seed --seed + k), so the differences are paired. The results
folder gets:

    run_settings.json   the command, seed, date and git commit
    years.json          one row per (year, planner): species, money, nights away, the trips, the week of the first stay,
                        the loop's skips by kind (SKIP_KINDS in experiments/continental_simulator.py) and the January 1
                        plan's forecast
    summary.json        each planner's means, and its paired difference from receding horizon with a 95% interval

Runs of one profile made in parts, such as receding horizon on its own workers, are merged into one folder with

    python -m experiments.run_continental --merge PART_FOLDER ... --out FOLDER

--world is a model folder built from a held-out year with the planning model's hotspots (`pipeline/build_hub_tables.py
--hotspots-from`). Without it the world is the planning model itself, a test of the planner but not of the tables.
"""

import argparse
import datetime
import json
import math
import multiprocessing
import os
import subprocess
import time

import numpy

from bigbird.continental.profile import load_big_year_profile
from experiments.continental_simulator import EXTRA_PLANNERS, PLANNERS, play_year_all

T_VALUES = {16: 2.131, 8: 2.365, 4: 3.182, 2: 12.706}  # Student's t, 97.5th percentile, by number of years


def one_year(arguments):
    """Play one simulated year with every planner (one job of the worker pool)."""
    model, world, profile_file, profile_values, year, seed, planners, options = arguments
    profile = load_big_year_profile(profile_file, profile_values)
    return play_year_all(
        model,
        profile,
        year,
        seed,
        planners,
        world,
        replay_folder=options.get("replay"),
        search=options.get("search"),
        replay_rule=options.get("replay_rule", "own"),
    )


def interval(differences):
    """Half-width of the 95% interval of the mean paired difference: t x standard error."""
    n = len(differences)
    if n < 2:
        return float("nan")
    t = T_VALUES.get(n, 1.96 if n >= 30 else 2.1)
    return float(t * numpy.std(differences, ddof=1) / math.sqrt(n))


def summarize(rows, planners):
    """Each planner's mean species, money and nights away, and its paired difference from receding horizon."""
    by = {}
    for row in rows:
        by.setdefault(row["planner"], {})[row["seed"]] = row
    summary = {}
    for planner in planners:
        species = [row["species"] for row in by[planner].values()]
        entry = {
            "years": len(species),
            "species": float(numpy.mean(species)),
            "money": float(numpy.mean([row["money"] for row in by[planner].values()])),
            "nights_away": float(numpy.mean([row["nights_away"] for row in by[planner].values()])),
        }
        rows_here = list(by[planner].values())
        firsts = [row["first_stay_week"] for row in rows_here if row.get("first_stay_week") is not None]
        if firsts:
            entry["first_stay_week"] = float(numpy.mean(firsts))
        if all("skips" in row for row in rows_here):  # the loop's passes that did not bird, a year's mean
            entry["skips"] = {
                kind: float(numpy.mean([row["skips"][kind] for row in rows_here])) for kind in rows_here[0]["skips"]
            }
        forecasts = [row["forecast_january_1"] for row in rows_here if row.get("forecast_january_1")]
        if forecasts:  # what the January 1 plan expected (a forecast, not an outcome)
            entry["forecast_january_1_species"] = float(numpy.mean([f["expected_species"] for f in forecasts]))
        if planner != "receding_horizon" and "receding_horizon" in by:
            seeds = sorted(set(by[planner]) & set(by["receding_horizon"]))
            differences = [by[planner][s]["species"] - by["receding_horizon"][s]["species"] for s in seeds]
            entry["minus_receding_horizon"] = float(numpy.mean(differences))
            entry["plus_minus_95"] = interval(differences)
        summary[planner] = entry
    return summary


def merge(parts, out):
    """Merge runs of the same profile and seeds made separately into one results folder.

    years.json gets every row, summary.json pairs them as one run, and run_settings.json keeps each part's settings and
    commit, so it says which run made which planner's years.
    """
    rows, settings = [], []
    for part in parts:
        with open(os.path.join(part, "years.json")) as f:
            mine = json.load(f)
        rows += mine
        with open(os.path.join(part, "run_settings.json")) as f:
            setting = json.load(f)
        setting["folder"] = part
        setting["planners_in_years"] = sorted({row["planner"] for row in mine})
        settings.append(setting)
    planners = [p for p in PLANNERS + EXTRA_PLANNERS if any(row["planner"] == p for row in rows)]
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "years.json"), "w") as f:
        json.dump(rows, f, indent=1)
    summary = summarize(rows, planners)
    with open(os.path.join(out, "summary.json"), "w") as f:
        json.dump(summary, f, indent=2)
    with open(os.path.join(out, "run_settings.json"), "w") as f:
        json.dump({"merged_from": settings, "date": datetime.date.today().isoformat()}, f, indent=2)
    return summary


def main(arguments=None):
    if arguments is None:
        arguments = os.sys.argv[1:]
    if arguments and arguments[0] == "--merge":  # python -m experiments.run_continental --merge PART ... --out OUT
        parts = arguments[1 : arguments.index("--out")]
        print(json.dumps(merge(parts, arguments[arguments.index("--out") + 1]), indent=1))
        return
    parser = argparse.ArgumentParser(description="Simulated Big Years over the ABA Area")
    parser.add_argument("--model", required=True)
    parser.add_argument("--world")
    parser.add_argument("--profile")
    parser.add_argument(
        "--set", nargs="*", default=[], help="profile settings as key=JSON, e.g. annual_budget_dollars=30000"
    )
    parser.add_argument("--year", type=int, default=2025, help="the calendar year (dates available, weekdays)")
    parser.add_argument("--years", type=int, default=16)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--planners", default=",".join(PLANNERS))
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--out", required=True)
    parser.add_argument("--replay", default=None, help="the replay world on this extract (pipeline/replay_extract.py)")
    parser.add_argument(
        "--replay-rule",
        default="own",
        choices=["own", "nearest"],
        help="a hotspot-week with no replay checklist: own = the tables, nearest = the nearest hotspot "
        "in the hub with one, then the tables",
    )
    parser.add_argument(
        "--search-sweeps", type=int, default=None, help="the local-change pass's sweeps (default the planner's)"
    )
    parser.add_argument(
        "--best-of", type=int, default=None, help="the best of K seeded searches for a plan from scratch"
    )
    args = parser.parse_args(arguments)
    planners = args.planners.split(",")
    values = {}
    for setting in args.set:
        key, text = setting.split("=", 1)
        values[key] = json.loads(text)
    load_big_year_profile(args.profile, values)  # a mistake stops here, before any work
    os.makedirs(args.out, exist_ok=True)
    try:
        commit = (
            subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
            or None
        )
    except OSError:
        commit = None
    with open(os.path.join(args.out, "run_settings.json"), "w") as f:
        json.dump(
            {
                "command": "python -m experiments.run_continental " + " ".join(arguments or os.sys.argv[1:]),
                "seed": args.seed,
                "years": args.years,
                "planners": planners,
                "profile": args.profile,
                "settings": values,
                "model": args.model,
                "world": args.world,
                "commit": commit,
                "replay": args.replay,
                "replay_rule": args.replay_rule,
                "search": {"sweeps": args.search_sweeps, "best_of": args.best_of},
                "date": datetime.date.today().isoformat(),
            },
            f,
            indent=2,
        )
    options = {
        "replay": args.replay,
        "replay_rule": args.replay_rule,
        "search": {"sweeps": args.search_sweeps, "best_of": args.best_of},
    }
    jobs = [
        (args.model, args.world, args.profile, values, args.year, args.seed + k, planners, options)
        for k in range(args.years)
    ]
    started = time.time()
    rows = []

    # Each year is saved as it ends (years_so_far.json), so a run stopped early keeps the years it finished
    def save_so_far(rows):
        with open(os.path.join(args.out, "years_so_far.json"), "w") as f:
            json.dump(rows, f, indent=1)

    if args.workers > 1:
        with multiprocessing.Pool(args.workers) as pool:
            for result in pool.imap_unordered(one_year, jobs):
                rows.extend(result)
                save_so_far(rows)
                print(
                    "{} of {} years ({:.0f} s)".format(len(rows) // len(planners), args.years, time.time() - started),
                    flush=True,
                )
    else:
        for job in jobs:
            rows.extend(one_year(job))
            save_so_far(rows)
            print(
                "{} of {} years ({:.0f} s)".format(len(rows) // len(planners), args.years, time.time() - started),
                flush=True,
            )
    with open(os.path.join(args.out, "years.json"), "w") as f:
        json.dump(rows, f, indent=1)
    summary = summarize(rows, planners)
    with open(os.path.join(args.out, "summary.json"), "w") as f:
        json.dump(summary, f, indent=2)
    for planner, entry in summary.items():
        difference = (
            ""
            if "minus_receding_horizon" not in entry
            else "  ({:+.1f} ± {:.1f} vs receding horizon)".format(
                entry["minus_receding_horizon"], entry["plus_minus_95"]
            )
        )
        print(
            "{:18s} {:6.1f} species  ${:,.0f}  {:.0f} nights away{}".format(
                planner, entry["species"], entry["money"], entry["nights_away"], difference
            )
        )
        if "skips" in entry:
            print(
                "{:18s} first stay week {}; Jan 1 forecast {} species; skips a year: {}".format(
                    "",
                    entry.get("first_stay_week"),
                    None
                    if "forecast_january_1_species" not in entry
                    else round(entry["forecast_january_1_species"], 1),
                    ", ".join("{} {:.1f}".format(k, v) for k, v in entry["skips"].items()),
                )
            )


if __name__ == "__main__":
    main()
