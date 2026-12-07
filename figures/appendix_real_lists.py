"""Fig. E1: Big Bird compared with real birders' eBird ABA year lists, 2016-2025 (App. E).

Per year, the highest real list, the 10th highest, and the 99th, 95th and 90th percentiles (of observers with 100+
species), counting only the 724 species the tables can predict, from (a) all checklists, (b) checklists that meet the
planner's rules (complete, at most 6 hours and 10 km; Sec. 3.1) and (c) checklists at public hotspots. Lines across: the
no-limit January 1 forecast and receding horizon's mean year for the two continental birders.

Inputs: report/results/continental/real_year_lists.json (experiments/real_year_lists.py), budget.json, and the two runs
in report/results/continental_runs/.

    python -m figures.appendix_real_lists [--out report/figures/appendix_figures]
"""

import argparse

import matplotlib.pyplot as plt
import numpy

from figures import results
from figures import style as fs

COUNTS = [
    ("b_real_chance_species", "All checklists"),
    ("c_real_chance_planner_rules", "Our checklist rules"),
    ("d_real_chance_public_hotspots", "Public hotspots only"),
]
SERIES = [
    ("highest", "highest list", fs.GREY[800], "-"),
    ("tenth_highest", "10th highest", fs.GREY[600], "-"),
    ("p99", "99th percentile", fs.GREY[400], "--"),
    ("p95", "95th", fs.GREY[300], "--"),
    ("p90", "90th", fs.GREY[300], ":"),
]


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=results.APPENDIX_FIGURES)
    args = parser.parse_args(arguments)
    fs.apply_style()

    real = results.continental("real_year_lists")
    no_limit = next(
        r["expected_species"]
        for r in results.continental("budget")["rows"]
        if r["settings"]["annual_budget_dollars"] is None
    )
    marks = [("no limit, January 1 forecast", no_limit, fs.TEAL, "--")]
    for profile, folder in results.CONTINENTAL_RUNS.items():
        species = [r["species"] for r in results.simulated_years(folder) if r["planner"] == "receding_horizon"]
        marks.append(
            (
                f"receding horizon, {profile} (mean, {len(species)} years)",
                float(numpy.mean(species)),
                fs.PLANNER["Receding horizon"],
                "-" if "30,000" in profile else ":",
            )
        )

    fig, axes = plt.subplots(1, len(COUNTS), figsize=(fs.TEXT_WIDTH, 2.3), sharey=True)
    data = {"marks": {name: value for name, value, _, _ in marks}, "counts": {}}
    for k, (key, title) in enumerate(COUNTS):
        ax = axes[k]
        by_year = real["counts"][key]
        years = sorted(int(y) for y in by_year)
        for field, label, colour, line in SERIES:
            values = [by_year[str(y)].get(field) for y in years]
            ax.plot(
                years,
                [numpy.nan if v is None else v for v in values],
                line,
                color=colour,
                linewidth=fs.DATA_LINE,
                label=label,
            )
        for name, value, colour, line in marks:
            ax.axhline(value, color=colour, linestyle=line, linewidth=fs.LINE_WEIGHT * 1.5, label=name)
        fs.panel_title(ax, "abc"[k], title)
        ax.set_xticks([years[0], years[len(years) // 2], years[-1]])
        data["counts"][key] = by_year
    axes[0].set_ylabel("Species on the year list")
    fig.legend(
        *axes[0].get_legend_handles_labels(),
        loc="lower center",
        ncol=4,
        frameon=False,
        fontsize=fs.SMALL,
        bbox_to_anchor=(0.5, -0.12),
    )
    for name, value, _, _ in marks:
        print(f"{name}: {value:.1f}")
    return fs.save(fig, args.out, "appendix_real_lists", data, bbox_inches="tight")


if __name__ == "__main__":
    for path in main():
        print("wrote", path)
