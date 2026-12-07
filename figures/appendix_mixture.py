"""Fig. C3: the rare-bird stay model, Bay Area fit (Sec. 3.3, App. C).

(a) Expectation-maximization splits rare birds into short-stayers, almost all gone after one night, and long-stayers, who
leave slowly; the mixture is their weighted sum. (b) The share of rare birds still reported n nights after their first
report, in the 2016-2024 training data and in held-out 2025, against the fitted mixture.

Inputs: report/results/rare_bird_persistence/fitted_persistence.csv (each stay type's chance of still being present
after n nights, and the mixture) and empirical_persistence.csv (the observed shares). With --tables, the two files are
first rebuilt from the Bay Area tables' alerts.json and stay_measurements.json (pipeline/build_tables.py; the tables are
not in the repository: eBird's terms).

    python -m figures.appendix_mixture [--out report/figures/appendix_figures] [--tables data/tables]
"""

import argparse
import csv
import json
import os

import matplotlib.pyplot as plt
import numpy

from figures import results
from figures import style as fs

FOLDER = os.path.join(results.RESULTS, "rare_bird_persistence")


def rebuild(tables):
    """Write the two CSV files from the 2016-2024 fit and the 2016-2024 and 2025 stay measurements."""

    def load(years, name):
        with open(os.path.join(tables, f"bay_area_{years}", name), encoding="utf-8") as f:
            return json.load(f)

    short, long = sorted(load("2016_2024", "alerts.json")["stay_types"], key=lambda t: t["nightly_stay_probability"])
    with open(os.path.join(FOLDER, "fitted_persistence.csv"), "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["nights", "short_stay_probability", "long_stay_probability", "mixture_probability"])
        for n in range(61):
            s, g = short["nightly_stay_probability"] ** n, long["nightly_stay_probability"] ** n
            writer.writerow([n, s, g, short["fraction"] * s + long["fraction"] * g])
    shares = []
    for years in ("2016_2024", "2025"):
        measured = load(years, "stay_measurements.json")
        by_night = measured["by_gap_definition"][str(measured["main_definition_days"])]
        shares.append(by_night["share_still_reported_after_nights"])
    with open(os.path.join(FOLDER, "empirical_persistence.csv"), "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["nights", "historical_share", "held_out_share"])
        for n in sorted(int(n) for n in shares[0]):
            writer.writerow([n, shares[0][str(n)]["share"], shares[1][str(n)]["share"]])


def columns(name):
    rows = results.read_csv(os.path.join(FOLDER, name))
    return {key: numpy.array([float(r[key]) for r in rows]) for key in rows[0]}


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=results.APPENDIX_FIGURES)
    parser.add_argument("--tables", help="rebuild the two CSV files from the Bay Area tables in this folder first")
    args = parser.parse_args(arguments)
    fs.apply_style()
    if args.tables:
        rebuild(args.tables)

    fitted = columns("fitted_persistence.csv")
    observed = columns("empirical_persistence.csv")
    nights = fitted["nights"]
    short, long, mixture = (
        fitted["short_stay_probability"],
        fitted["long_stay_probability"],
        fitted["mixture_probability"],
    )
    # the mixture's weights, from its value after one night
    long_share = (mixture[1] - short[1]) / (long[1] - short[1])
    print(f"short-stayers {1 - long_share:.1%}, long-stayers {long_share:.1%}")

    fig, (a, b) = plt.subplots(1, 2, figsize=(fs.TEXT_WIDTH * 0.85, 1.9))
    fig.subplots_adjust(left=0.09, right=0.98, top=0.88, bottom=0.2, wspace=0.35)
    a.plot(nights, short, color=fs.GREY[400], linewidth=fs.DATA_LINE, label=f"Short-stayers ({1 - long_share:.0%})")
    a.plot(nights, long, color=fs.BLUE[300], linewidth=fs.DATA_LINE, label=f"Long-stayers ({long_share:.0%})")
    a.plot(nights, mixture, color=fs.BLUE[700], linewidth=fs.DATA_LINE, linestyle=(0, (3.5, 2)), label="Mixture")
    a.set_ylabel("Chance still present", labelpad=2)
    fs.panel_title(a, "a", "The two stay types", pad=4)

    b.plot(nights, mixture, color=fs.BLUE[700], linewidth=fs.DATA_LINE, label="Fitted mixture", zorder=2)
    b.plot(
        observed["nights"],
        observed["historical_share"],
        "o",
        color=fs.GREY[400],
        markersize=3,
        label="2016–2024 (training)",
        zorder=3,
    )
    b.plot(
        observed["nights"],
        observed["held_out_share"],
        "s",
        color=fs.BLUE[300],
        markersize=3,
        label="2025 (held out)",
        zorder=3,
    )
    b.set_ylabel("Share still reported", labelpad=2)
    fs.panel_title(b, "b", "Fit and held-out year", pad=4)

    for ax in (a, b):
        ax.set_xlim(0, 61)
        ax.set_xticks([0, 15, 30, 45, 60])
        ax.set_ylim(0, 1.02)
        ax.set_yticks([0, 0.5, 1], ["0", "0.5", "1"])
        ax.set_xlabel("Nights since first report", labelpad=1.5)
        ax.tick_params(pad=1.5)
        ax.legend(frameon=False, fontsize=fs.SMALL, loc="upper right", handlelength=1.8, labelspacing=0.2)
    return fs.save(fig, args.out, "appendix_mixture")


if __name__ == "__main__":
    for path in main():
        print("wrote", path)
