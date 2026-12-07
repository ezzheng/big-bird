"""Reading the saved results in report/results/ for the figure scripts.

The regional runs (experiments/run.py, experiments/mcts.py) are folders of CSV files; the continental runs
(experiments/run_continental.py) keep every simulated year in a years.json, and experiments/continental_report.py writes
report/results/continental/*.json.
"""

import csv
import json
import os

import numpy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS = os.path.join(ROOT, "report", "results")
FIGURES = os.path.join(ROOT, "report", "figures")
APPENDIX_FIGURES = os.path.join(FIGURES, "appendix_figures")

# The two continental birders of Sec. 5.1, from Stanford.
CONTINENTAL_RUNS = {
    "$30,000, car and plane": os.path.join(RESULTS, "continental_runs", "aba_car_plane_30000_final_v7"),
    "$8,000, weekends": os.path.join(RESULTS, "continental_runs", "aba_weekends_8000_final_v7"),
}
# The same two birders with the Bay Area hub as home, the website's setup (Fig. C2).
HOME_AREA_RUNS = {
    "$30,000, car and plane": os.path.join(RESULTS, "continental_runs", "aba_car_plane_30000_final_v7_home_area"),
    "$8,000, weekends": os.path.join(RESULTS, "continental_runs", "aba_weekends_8000_final_v7_home_area"),
}

# Student's t, 97.5th percentile, by degrees of freedom: 8 and 64 matched years.
T_975 = {7: 2.364624, 63: 1.998341}


def half_width(values, axis=0):
    """The 95% confidence half-width of the mean of values along axis (Student's t)."""
    values = numpy.asarray(values, dtype=float)
    n = values.shape[axis]
    return T_975[n - 1] * values.std(axis=axis, ddof=1) / numpy.sqrt(n)


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def regional(name):
    """The folder of a regional run, e.g. "64years_400budget" or "mcts/mcts8_64years_400budget"."""
    return os.path.join(RESULTS, *name.split("/"))


def final_species(folder):
    """{planner: {year: species on December 31}} from a regional run's years.csv."""
    out = {}
    for row in read_csv(os.path.join(folder, "years.csv")):
        out.setdefault(row["planner"], {})[int(row["year"])] = float(row["final_species"])
    return out


def continental(name):
    """One of experiments/continental_report.py's files, e.g. "budget" for report/results/continental/budget.json."""
    with open(os.path.join(RESULTS, "continental", name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def simulated_years(folder):
    """Every simulated year of a continental run (all planners)."""
    with open(os.path.join(folder, "years.json"), encoding="utf-8") as f:
        return json.load(f)


def species_by_week(year):
    """A continental year's list after each week (index w: after week w), held between stays."""
    weekly = numpy.zeros(52)
    for trip in sorted(year["trips"], key=lambda t: t["week"]):
        weekly[trip["week"] :] = trip["species_so_far"]
    weekly[-1] = max(weekly[-1], year["species"])
    return weekly
