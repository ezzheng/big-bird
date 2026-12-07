"""Fig. C1: how much the model's probabilities can be trusted (App. C).

(a) Tables built from 2016-2023 checklists, tested on later (2024-2025) checklists from Alaska, Arizona, California and
Hawaii: per bin of calculated detection probability, the share of checklists that reported the species, before and after
the visit-length adjustment (Sec. 3.1), the four regions pooled. On the dashed line the probabilities are accurate.
(b) In the Bay Area, the new species that outings found on real 2025 checklists divided by the number the planner
expected, for the planner's outings and for random affordable ones (95% intervals).

Inputs: report/results/detection_reliability/figures.json for (a); (b)'s numbers are REPLAY below.

    python -m figures.appendix_trust [--out report/figures/appendix_figures]
"""

import argparse
import json
import os

import matplotlib.pyplot as plt
import numpy

from figures import results
from figures import style as fs

RELIABILITY = os.path.join(results.RESULTS, "detection_reliability", "figures.json")
# Found / expected new species (mean, 95% half-width) over outings of 2-16 expected new species, from the real-data
# replay (experiments/replay.py, its replay_found_over_expected.csv) of the 64-year regional runs at $400 and with no
# budget limit. The replay needs the road times, which are not in the repository, so its output is not saved here.
REPLAY = [
    (r"\$400 a year", (0.87, 0.03), (0.80, 0.04)),
    ("No budget limit", (0.68, 0.02), (0.79, 0.03)),
]
OURS, OTHER = fs.BLUE[700], fs.GREY[400]


def reliability(ax):
    """Panel (a); returns the number of test checklists."""
    with open(RELIABILITY, encoding="utf-8") as f:
        regions = json.load(f)["regions"]
    for key, colour, label in (
        ("unadjusted", OTHER, "before adjustment"),
        ("visit_length_adjusted", OURS, "visit-length adjusted"),
    ):
        count, predicted, found = (numpy.zeros(12) for _ in range(3))
        for region in regions.values():
            r = region["tables"][key]["reliability"]
            count += numpy.array(r["count"])
            predicted += numpy.array(r["predicted"])
            found += numpy.array(r["found"])
        keep = (count > 0) & (found > 0)
        x, y = predicted[keep] / count[keep], found[keep] / count[keep]
        ax.plot(x, y, color=colour, linewidth=fs.DATA_LINE, marker="o", markersize=2.6, label=label, zorder=3)
        print(f"(a) {label}: found / predicted {y[0] / x[0]:.2f} in the rarest bin")
    ax.plot([1e-4, 1], [1e-4, 1], color=fs.BORDER, linewidth=0.7, linestyle=(0, (3, 2)), zorder=1)
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlim(1e-4, 1)
    ax.set_ylim(1e-4, 1)
    ticks = [1e-4, 1e-3, 1e-2, 1e-1, 1]
    ax.set_xticks(ticks, ["0.0001", "", "0.01", "", "1"])
    ax.set_yticks(ticks, ["0.0001", "0.001", "0.01", "0.1", "1"])
    ax.minorticks_off()
    ax.set_xlabel("Calculated detection probability", labelpad=1.5)
    ax.set_ylabel("Share of checklists reporting", labelpad=2)
    fs.panel_title(ax, "a", "Detection model", pad=4)
    ax.legend(
        frameon=False, fontsize=fs.SMALL, loc="lower right", handlelength=1.4, borderaxespad=0.1, labelspacing=0.25
    )
    return sum(region["checklists"] for region in regions.values())


def replay(ax):
    width = 0.11
    for k, (_, picked, random) in enumerate(REPLAY):
        for dx, (mean, half), colour, label in (
            (-width, picked, OURS, "planner's picks"),
            (width, random, OTHER, "random"),
        ):
            ax.errorbar(
                k + dx,
                mean,
                yerr=half,
                fmt="o",
                color=colour,
                markersize=4,
                elinewidth=1.0,
                capsize=2.5,
                label=label if k == 0 else None,
                zorder=3,
            )
    ax.axvline(0.5, color=fs.NO_DATA, linewidth=0.6, zorder=0)
    ax.axhline(1.0, color=fs.BORDER, linewidth=0.8, linestyle=(0, (3, 2)), zorder=1)
    ax.text(1.47, 0.99, "as forecast", ha="right", va="top", fontsize=fs.SMALL, style="italic")
    ax.set_xticks(range(len(REPLAY)), [s for s, _, _ in REPLAY])
    ax.set_xlim(-0.5, 1.5)
    ax.set_ylim(0.6, 1.1)
    ax.set_yticks([0.6, 0.7, 0.8, 0.9, 1.0])
    ax.set_ylabel("Species found / expected", labelpad=2)
    ax.tick_params(axis="x", length=0)
    fs.panel_title(ax, "b", "The planner's forecasts", pad=4)
    ax.legend(
        frameon=False,
        fontsize=fs.SMALL,
        loc="upper left",
        ncol=2,
        columnspacing=1.0,
        handletextpad=0.3,
        borderaxespad=0.2,
        labelspacing=0.25,
    )


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=results.APPENDIX_FIGURES)
    args = parser.parse_args(arguments)
    fs.apply_style()
    fig, axes = plt.subplots(1, 2, figsize=(fs.TEXT_WIDTH * 0.8, 2.0))
    fig.subplots_adjust(left=0.12, right=0.98, top=0.88, bottom=0.17, wspace=0.42)
    for ax in axes:
        ax.tick_params(pad=1.5)
    checklists = reliability(axes[0])
    replay(axes[1])
    print(f"(a) {checklists:,} test checklists")
    return fs.save(fig, args.out, "appendix_trust")


if __name__ == "__main__":
    for path in main():
        print("wrote", path)
