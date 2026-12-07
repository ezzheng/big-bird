"""The continental experiments that need only plans and tables, no simulated years (report Sec. 5.3, App. D).

    python -m experiments.continental_report budget         # expected species against the budget, car and plane
    python -m experiments.continental_report modes          # car only against car and plane, at three budgets
    python -m experiments.continental_report homes          # the $30,000 birder from seven homes
    python -m experiments.continental_report coverage       # usable checklists inside the hubs, checklists per hub
    python -m experiments.continental_report concentration  # how few hubs give a real chance at most species
    python -m experiments.continental_report aba_codes      # the share of each ABA code in the tables
    python -m experiments.continental_report all            # every one; a failure is printed and the rest go on

Options: --model (default data/continental/aba_2016_2025), --planning-model (data/continental/aba_2016_2024, for
concentration and aba_codes), --year (2026), --out (report/results/continental).

The plan experiments (budget, modes, homes) build one season plan from January 1 for each setting, so every number they
give is the plan's own forecast (expected species by Dec 31, money planned, nights away), not a simulated outcome; the
simulated years of `experiments/run_continental.py` show how far forecasts overshoot. The settings change only the
budget, modes and home, none of the package settings (`PACKAGE_SETTINGS` in `bigbird/continental/model.py`), so they
all reuse the packages already built for the profile. Each experiment writes <out>/<name>.json with aggregate numbers
only, no hotspot names or coordinates.
"""

import argparse
import csv
import json
import os
import resource
import sys
import time

import numpy

from bigbird.continental.hubs import load_hub_catalog
from bigbird.continental.model import ContinentalModel, alert_only_species, has_tables, hub_folder, hub_planning_tables
from bigbird.continental.planner import ContinentalProblem, state_on_january_1
from bigbird.continental.profile import load_big_year_profile
from bigbird.continental.screens import expected_by_stay
from pipeline import aba_codes as aba_codes_module

BASE_PROFILE = os.path.join("experiments", "profiles", "aba_car_plane_30000.json")
BUDGETS = [2000, 4000, 8000, 15000, 30000, 60000, None]
MODE_BUDGETS = [8000, 30000, None]
# Homes over the ABA Area, each with its nearest airport priced in bigbird/continental/prices/airports.json
HOMES = [
    ("Bay Area (Stanford)", 37.4275, -122.1697, "SFO"),
    ("Tucson", 32.2226, -110.9747, "TUS"),
    ("Houston", 29.7604, -95.3698, "IAH"),
    ("Miami", 25.7617, -80.1918, "MIA"),
    ("New York", 40.7128, -74.0060, "JFK"),
    ("Minneapolis", 44.9778, -93.2650, "MSP"),
    ("Toronto", 43.6532, -79.3832, "YYZ"),
]
# The code 1-2 species left out whose reason is known, checked against the download's own rows
LEFT_OUT_NOTES = {
    "Red Junglefowl": "every row (4,619) carries an eBird exotic code (X or P), which the builder leaves out "
    "(EXCLUDED_EXOTIC_CODES); the ABA counts Kauai's birds (code 2): a rule mismatch, not fixed",
    "Great Gray Owl": "one row in the whole download: an eBird sensitive species (its records are withheld)",
}
REAL_CHANCE = 0.05  # a species some stop gives a 5% chance in some week is one the planner can find
FORECAST_NOTE = (
    "FORECAST: the January 1 plan's own expected numbers (plan_season), not a simulated outcome; the simulated "
    "years show how far forecasts overshoot"
)
OLD_106_COVERAGE = {
    "within_120km_their_radius": 0.618,
    "within_150km": 0.720,
    "within_100km": 0.544,
    "within_80km": 0.463,
    "source": "pipeline/hubs/results/catalog_summary.json the_106_hand_placed_hubs (usable 2016-2024 checklists "
    "at well-named hotspots, each to its nearest of the 106 bases); pipeline/hubs/README.md gives "
    "63% within 120 km on the first, smaller download",
}


def write(out, name, data):
    """Write <out>/<name>.json."""
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, name + ".json"), "w") as f:
        json.dump(data, f, indent=1)
    print("wrote", os.path.join(out, name + ".json"), flush=True)


def peak_gb():
    """Peak resident memory of this process, in GB."""
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e9  # macOS: bytes


class Planner:
    """Builds January 1 plans for the base profile, loading the model once."""

    def __init__(self, model_folder, year):
        self.model_folder, self.year = model_folder, year
        self.model = None

    def plan(self, values):
        """The forecast numbers of the plan for the base profile with `values` changed."""
        profile = load_big_year_profile(BASE_PROFILE, values)
        if self.model is None:
            self.model = ContinentalModel(self.model_folder, profile)
        problem = ContinentalProblem(self.model, profile, self.year)
        state = state_on_january_1(problem)
        started = time.time()
        plan, route = problem.plan_season(state)[:2]
        seconds = time.time() - started
        by_stay = expected_by_stay(problem, state, plan)
        by_hub = {}
        for (week, number), gain in by_stay.items():
            stays = [s for s in route.stays if s["week"] == week]
            if number < len(stays):
                hub = problem.hubs[stays[number]["stay"].hub].id
                by_hub[hub] = by_hub.get(hub, 0.0) + gain
        trips = [trip for trip in route.trips if trip["weeks"] or sum(trip["money"].values()) > 0]
        modes = {}
        for leg in route.legs:
            modes[leg["mode"]] = modes.get(leg["mode"], 0) + 1
        return {
            "settings": values,
            "expected_species": round(route.value, 1),
            "money_planned": round(route.money, 0),
            "money_by_category": {k: round(v, 0) for k, v in route.money_by_category.items()},
            "money_at_home": round(sum(route.at_home.values()), 0),
            "nights_away": route.nights_away,
            "trips": len(trips),
            "days_used": route.days_used,
            "stays": len(route.stays),
            "first_stay_week": min(plan) if plan else None,
            "legs_by_mode": modes,
            "feasible": route.feasible,
            "home_hub": None if problem.home_hub is None else problem.hubs[problem.home_hub].id,
            "top_hubs": [
                {"hub": hub, "expected_new_species": round(gain, 1)}
                for hub, gain in sorted(by_hub.items(), key=lambda item: -item[1])[:3]
            ],
            "plan_seconds": round(seconds, 1),
        }


def plan_experiment(args, name, about, settings):
    """Plan once for each settings dict and write the rows to <out>/<name>.json."""
    planner = Planner(args.model, args.year)
    rows = []
    for values in settings:
        try:
            row = planner.plan(values)
        except Exception as error:  # recorded in the row; the other settings go on
            row = {"settings": values, "error": repr(error)}
        print(
            json.dumps(
                {
                    k: row.get(k)
                    for k in (
                        "settings",
                        "expected_species",
                        "money_planned",
                        "nights_away",
                        "trips",
                        "first_stay_week",
                        "plan_seconds",
                        "error",
                    )
                }
            ),
            flush=True,
        )
        rows.append(row)
    write(
        args.out,
        name,
        {
            "_about": about,
            "_note": FORECAST_NOTE,
            "model": args.model,
            "year": args.year,
            "base_profile": BASE_PROFILE,
            "rows": rows,
            "peak_memory_gb": round(peak_gb(), 2),
        },
    )


def budget(args):
    plan_experiment(
        args,
        "budget",
        "expected species by Dec 31 against the annual budget (None: no limit), car and plane, every "
        "day free, from Stanford",
        [{"annual_budget_dollars": b} for b in BUDGETS],
    )


def modes(args):
    settings = []
    for b in MODE_BUDGETS:
        settings.append({"annual_budget_dollars": b, "modes": ["car"]})
        settings.append({"annual_budget_dollars": b, "modes": ["car", "plane"]})
    plan_experiment(
        args,
        "modes",
        "car only against car and plane at three budgets (None: no limit), every day free, from " "Stanford",
        settings,
    )


def homes(args):
    plan_experiment(
        args,
        "homes",
        "the $30,000 car-and-plane birder from homes over the ABA Area (each with its nearest priced "
        "airport); top_hubs: the 3 hubs of the plan with the most expected new species",
        [
            {"home_latitude": lat, "home_longitude": lon, "home_airport": airport, "name": place}
            for place, lat, lon, airport in HOMES
        ],
    )


def coverage(args):
    """How many usable checklists fall inside the 366 hubs, and the checklists per hub at the hotspots kept."""
    rows = {}
    for folder in ("aba_2016_2024", "aba_2016_2025"):
        path = os.path.join("data", "continental", folder, "coverage.json")
        with open(path) as f:
            c = json.load(f)
        at_chosen = numpy.array([h.get("usable_checklists_at_chosen", 0) for h in c["hubs"].values()])
        rows[folder] = {
            "usable_checklists": c["usable_checklists"],
            "in_hubs": c["usable_checklists_in_hubs"],
            "share_in_hubs": round(c["usable_checklists_in_hubs"] / c["usable_checklists"], 4),
            "share_at_chosen_hotspots": round(at_chosen.sum() / c["usable_checklists"], 4),
            "hotspots_outside_hubs": c["hotspots_outside_hubs"],
            "hubs": len(c["hubs"]),
            "checklists_per_hub_at_chosen": {
                "percentiles_0_10_25_50_75_90_100": [
                    int(v) for v in numpy.percentile(at_chosen, [0, 10, 25, 50, 75, 90, 100])
                ],
                "histogram_log10_edges": [round(float(e), 2) for e in numpy.linspace(2.5, 6.0, 15)],
                "histogram_counts": [
                    int(n)
                    for n in numpy.histogram(
                        numpy.log10(numpy.maximum(at_chosen, 1)), bins=numpy.linspace(2.5, 6.0, 15)
                    )[0]
                ],
                "values_sorted": sorted(int(v) for v in at_chosen),
            },
        }
    write(
        args.out,
        "coverage",
        {
            "_about": "usable checklists in a hub: the 106 hand-placed hubs against the 366 of the catalog "
            "(the builder's own hotspot rules, coverage.json), and checklists per hub at the hotspots "
            "kept (no hotspot names or coordinates)",
            "the_106_hand_placed_hubs": OLD_106_COVERAGE,
            "the_366_hubs": rows,
        },
    )


def concentration(args):
    """How few hubs give a real chance at the planning tables' species: greedy, each next hub adding the most."""
    folder = args.planning_model
    alert_only = alert_only_species(folder)
    best = {}  # hub -> {species: best weekly chance at its best hotspot}
    for hub in load_hub_catalog(os.path.join(folder, "hubs.json")):
        if not has_tables(folder, hub.id):
            continue
        tables = hub_planning_tables(folder, hub.id, alert_only)
        top = tables.probabilities.max(axis=(0, 1))
        best[hub.id] = {name: float(top[k]) for k, name in enumerate(tables.species_names()) if top[k] >= REAL_CHANCE}
    reachable = set().union(*[set(v) for v in best.values()])
    covered, order = set(), []
    while covered != reachable:
        hub = max(sorted(best), key=lambda h: len(set(best[h]) - covered))
        gained = set(best[hub]) - covered
        if not gained:
            break
        covered |= gained
        order.append({"hub": hub, "new_species": len(gained), "share": round(len(covered) / len(reachable), 4)})
    marks = {}
    for mark in (0.5, 0.8, 0.9, 0.95, 1.0):
        marks[str(mark)] = next(k + 1 for k, row in enumerate(order) if row["share"] >= mark - 1e-9)
    only_one = {}
    for name in reachable:
        hubs = [h for h in best if name in best[h]]
        if len(hubs) == 1:
            only_one[hubs[0]] = only_one.get(hubs[0], 0) + 1
    write(
        args.out,
        "concentration",
        {
            "_about": "how few hubs give a real chance (best hotspot-week >= {:.0%}) at the species of the planning tables "
            "(2016-2024, the planner's view: each hub's rare and alert-only species left out): greedy, each next hub "
            "the one adding the most species".format(REAL_CHANCE),
            "model": folder,
            "real_chance": REAL_CHANCE,
            "species_reachable": len(reachable),
            "hubs": len(best),
            "hubs_needed": marks,
            "greedy_order": order,
            "hubs_with_species_found_nowhere_else": sorted(
                ({"hub": h, "species": n} for h, n in only_one.items()), key=lambda r: -r["species"]
            )[:20],
            "peak_memory_gb": round(peak_gb(), 2),
        },
    )


def by_aba_species(codes, in_tables):
    """Fold eBird's split names into their ABA species.

    A name split off an ABA species (`SPLITS` in `pipeline/aba_codes.py`) counts as its parent, which is in the tables
    when it or any of its splits is; for example, Elegant Trogon is eBird's Coppery-tailed Trogon.

    Returns:
        ({ABA species: code}, the ABA species in the tables).
    """
    names_of = {}
    for name in codes:
        names_of.setdefault(aba_codes_module.aba_species_of(name), []).append(name)
    present = set(in_tables) | {parent for parent, names in names_of.items() if any(n in in_tables for n in names)}
    return {
        parent: codes[parent] if parent in codes else codes[names[0]] for parent, names in names_of.items()
    }, present


def aba_codes(args):
    """The share of the ABA Checklist's species in some hub's planning tables, by ABA code.

    It reads the ABA's codes (data/raw/aba_codes.csv), the species in each hub's tables and rare-bird list, and, if
    present, every name in the download (data/hubs_private/names/ebird_names.csv), and lists the code 1-2 species left
    out with the reason.
    """
    codes = {}
    with open(os.path.join("data", "raw", "aba_codes.csv"), encoding="utf-8") as f:
        for row in csv.DictReader(f):
            codes[row["common_name"]] = int(row["code"])
    folder = args.planning_model
    in_tables, rare = set(), set()
    for hub in load_hub_catalog(os.path.join(folder, "hubs.json")):
        species_file = os.path.join(hub_folder(folder, hub.id), "species.csv")
        if os.path.exists(species_file):
            with open(species_file, encoding="utf-8") as f:
                in_tables.update(row["common_name"] for row in csv.DictReader(f))
        rare_file = os.path.join(hub_folder(folder, hub.id), "rare_species.json")
        if os.path.exists(rare_file):
            with open(rare_file) as f:
                rare.update(json.load(f))
    alerts_file = os.path.join(folder, "alerts.json")
    alert_names = set()
    if os.path.exists(alerts_file):
        with open(alerts_file) as f:
            alert_names = {r["common_name"] for r in json.load(f).get("rare_species", [])}
    download = None
    names_file = os.path.join("data", "hubs_private", "names", "ebird_names.csv")
    if os.path.exists(names_file):
        with open(names_file, encoding="utf-8") as f:
            download = {row["common_name"] for row in csv.DictReader(f)}
    codes, in_tables = by_aba_species(codes, in_tables)
    by_code = {}
    for name, code in codes.items():
        entry = by_code.setdefault(str(code), {"species": 0, "in_tables": 0, "rare_or_alert_only": 0})
        entry["species"] += 1
        entry["in_tables"] += name in in_tables
        entry["rare_or_alert_only"] += (name not in in_tables) and (name in rare or name in alert_names)
    for entry in by_code.values():
        entry["share_in_tables"] = round(entry["in_tables"] / entry["species"], 3)
    left_out = []
    for name, code in sorted(codes.items(), key=lambda item: (item[1], item[0])):
        if code > 2 or name in in_tables:
            continue
        if name in LEFT_OUT_NOTES:
            why = LEFT_OUT_NOTES[name]
        elif name in rare or name in alert_names:
            why = "too few records: a rare bird (alerts), not in the planning tables"
        elif download is not None and name not in download:
            why = "not in the download's rows: eBird withholds its sensitive species from the EBD"
        else:
            why = (
                "in the download but in no hub's tables (pelagic: checklists over 10 km or 6 hours are left out; or only "
                "outside every hub, e.g. Midway)"
            )
        left_out.append({"common_name": name, "code": code, "why": why})
    write(
        args.out,
        "aba_codes",
        {
            "_about": "share of the ABA Checklist's species (data/raw/aba_codes.csv, the names eBird uses) in "
            "some hub's planning tables (2016-2024), by ABA code; the code 1-2 species left out and why "
            "(by rule: rare-bird list, absent from the download, else filtered or outside the hubs)",
            "model": folder,
            "by_code": by_code,
            "code_1_2_left_out": left_out,
        },
    )


EXPERIMENTS = {
    "budget": budget,
    "modes": modes,
    "homes": homes,
    "coverage": coverage,
    "concentration": concentration,
    "aba_codes": aba_codes,
}


def main(arguments=None):
    """Run one experiment, or all of them; return 1 if any failed."""
    parser = argparse.ArgumentParser(description="The continental report's plan-only and table experiments")
    parser.add_argument("experiment", choices=list(EXPERIMENTS) + ["all"])
    parser.add_argument("--model", default=os.path.join("data", "continental", "aba_2016_2025"))
    parser.add_argument("--planning-model", default=os.path.join("data", "continental", "aba_2016_2024"))
    parser.add_argument("--year", type=int, default=2026)
    parser.add_argument("--out", default=os.path.join("report", "results", "continental"))
    args = parser.parse_args(arguments)
    names = list(EXPERIMENTS) if args.experiment == "all" else [args.experiment]
    failed = []
    for name in names:
        started = time.time()
        try:
            EXPERIMENTS[name](args)
            print("{}: {:.0f} s".format(name, time.time() - started), flush=True)
        except Exception as error:
            failed.append(name)
            print("{} FAILED: {!r}".format(name, error), flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
