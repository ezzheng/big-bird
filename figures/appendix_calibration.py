"""Fig. C2: the planner's January 1 forecast against the species found in the simulated year (App. C).

One point per simulated year: receding horizon's January 1 plan (its expected species by December 31, planned on the
2016-2024 tables) against the species its year reached in the held-out 2025 world, for both continental birders with the
Bay Area as home (the website's setup). Hollow: the ceiling, which plans with the 2025 probabilities. Dashed: y = x.

Inputs: report/results/continental_runs/*_final_v7_home_area/years.json.

    python -m figures.appendix_calibration [--out report/figures/appendix_figures]
"""

import argparse

import matplotlib.pyplot as plt
import numpy

from figures import results
from figures import style as fs

MARKERS = {"$30,000, car and plane": "o", "$8,000, weekends": "s"}
COLOURS = {"$30,000, car and plane": fs.BLUE[700], "$8,000, weekends": fs.BLUE[300]}


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=results.APPENDIX_FIGURES)
    args = parser.parse_args(arguments)
    fs.apply_style()

    fig, ax = plt.subplots(figsize=(fs.TEXT_WIDTH * 0.5, 2.4))
    data = {}
    low, high = numpy.inf, 0
    for profile, folder in results.HOME_AREA_RUNS.items():
        years = results.simulated_years(folder)
        for planner, suffix, style in (
            ("receding_horizon", "", dict(color=COLOURS[profile])),
            ("ceiling", ", ceiling", dict(color=fs.TEAL, markerfacecolor="none")),
        ):
            mine = [r for r in years if r["planner"] == planner]
            x = [r["forecast_january_1"]["expected_species"] for r in mine]
            y = [r["species"] for r in mine]
            ax.plot(x, y, MARKERS[profile], markersize=3.6, label=profile + suffix, **style)
            low, high = min(low, *x, *y), max(high, *x, *y)
            data[profile + suffix] = [{"seed": r["seed"], "forecast": f, "reached": s} for r, f, s in zip(mine, x, y)]
            print(
                "{}: the forecast is {:.1f} species above the year on average".format(
                    profile + suffix, numpy.mean(x) - numpy.mean(y)
                )
            )
    ax.plot([low - 10, high + 10], [low - 10, high + 10], "--", color=fs.BORDER, linewidth=fs.LINE_WEIGHT)
    ax.set_xlabel("January 1 forecast (expected species)")
    ax.set_ylabel("Species reached in the simulated year")
    ax.legend(frameon=False, loc="upper left", fontsize=fs.SMALL, handletextpad=0.2, borderaxespad=0.1)
    return fs.save(fig, args.out, "appendix_calibration", data, bbox_inches="tight")


if __name__ == "__main__":
    for path in main():
        print("wrote", path)
