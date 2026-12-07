"""Fig. 4: the regional (Bay Area) planners over 64 simulated years (Sec. 5.2).

(a) Species seen and (b) money left week by week with a $400 budget, (c) final species by annual budget, with the
unlimited budget as the point after the axis break. Lines are means over the 64 matched years, shading and error bars
95% confidence intervals (Student's t).

Inputs, all in report/results/: 64years_400budget and mcts/mcts8_64years_400budget (itineraries.csv),
64years_budget_sweep/budget_sweep.csv and mcts/mcts8_64years_<budget>budget/summary.csv, and the two unlimitedbudget
runs' summary.csv.

    python -m figures.figure4 [--out report/figures]
"""

import argparse
import os

import matplotlib.pyplot as plt
import numpy

from figures import results
from figures import style as fs

PLANNERS = ["Greedy", "Paced greedy", "MCTS", "Receding horizon"]
BUDGET = 400.0
SWEEP = [100, 200, 300, 400, 600, 800, 1000, 1500]
YEARS = 64
# Panel (c)'s x axis: the budgets to scale, then a break and the unlimited budget.
X_LIMITS, X_UNLIMITED, X_BREAK = (-40, 1935), 1835, 1665


def weekly(folder):
    """{planner: (species, money)}, each an array of years x weeks, from a run's itineraries.csv."""
    table = {}
    for row in results.read_csv(os.path.join(folder, "itineraries.csv")):
        year, week = int(row["year"]), int(row["week"])
        if year < YEARS:
            species, money = table.setdefault(row["planner"], ({}, {}))
            species[(year, week)] = float(row["species_so_far"])
            money[(year, week)] = float(row["budget_remaining"])
    out = {}
    for planner, (species, money) in table.items():
        shape = (YEARS, 52)
        out[planner] = tuple(
            numpy.array([[values[(y, w)] for w in range(shape[1])] for y in range(shape[0])])
            for values in (species, money)
        )
    return out


def summary_row(folder, planner):
    row = next(r for r in results.read_csv(os.path.join(folder, "summary.csv")) if r["planner"] == planner)
    return float(row["mean_species"]), results.T_975[YEARS - 1] * float(row["standard_error"])


def budget_sweep():
    """{planner: [(budget, mean species, 95% half-width)]} with None as the unlimited budget."""
    sweep = {planner: [] for planner in PLANNERS}
    for row in results.read_csv(os.path.join(results.regional("64years_budget_sweep"), "budget_sweep.csv")):
        sweep[row["planner"]].append(
            (int(row["budget"]), float(row["mean_species"]), results.T_975[YEARS - 1] * float(row["standard_error"]))
        )
    for budget in SWEEP:
        sweep["MCTS"].append((budget, *summary_row(results.regional(f"mcts/mcts8_64years_{budget}budget"), "MCTS")))
    for planner in PLANNERS:
        folder = "mcts/mcts8_64years_unlimitedbudget" if planner == "MCTS" else "64years_unlimitedbudget"
        sweep[planner].sort()
        sweep[planner].append((None, *summary_row(results.regional(folder), planner)))
    return sweep


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=results.FIGURES)
    args = parser.parse_args(arguments)
    fs.apply_style()

    runs = weekly(results.regional("64years_400budget"))
    runs.update(weekly(results.regional("mcts/mcts8_64years_400budget")))
    sweep = budget_sweep()

    fig, (a, b, c) = plt.subplots(1, 3, figsize=(fs.TEXT_WIDTH, 2.1))
    fig.subplots_adjust(left=0.085, right=0.985, top=0.78, bottom=0.2, wspace=0.42)
    data = {"years": YEARS, "budget": BUDGET, "weekly": {}, "by_budget": {}}
    x = numpy.arange(53)  # species after week w's outing are drawn at w + 1
    for planner in PLANNERS:
        colour = fs.PLANNER[planner]
        species, money = runs[planner]
        data["weekly"][planner] = {}
        for ax, values, start, key in ((a, species, 0.0, "species"), (b, money, BUDGET, "money_left")):
            mean = numpy.concatenate([[start], values.mean(axis=0)])
            half = numpy.concatenate([[0.0], results.half_width(values)])
            ax.fill_between(x, mean - half, mean + half, color=colour, alpha=fs.BAND_ALPHA, linewidth=0, zorder=1)
            ax.plot(x, mean, color=colour, linewidth=fs.DATA_LINE, label=planner, zorder=2)
            data["weekly"][planner][key] = {"mean": mean.round(2).tolist(), "ci95_half_width": half.round(2).tolist()}
        finite = [(budget, m, h) for budget, m, h in sweep[planner] if budget is not None]
        unlimited = sweep[planner][-1]
        c.errorbar(
            [p[0] for p in finite],
            [p[1] for p in finite],
            yerr=[p[2] for p in finite],
            color=colour,
            linewidth=fs.DATA_LINE,
            marker="o",
            markersize=2.6,
            capsize=1.2,
            elinewidth=0.6,
        )
        c.errorbar(
            [X_UNLIMITED],
            [unlimited[1]],
            yerr=[unlimited[2]],
            color=colour,
            marker="o",
            markersize=2.6,
            capsize=1.2,
            elinewidth=0.6,
        )
        data["by_budget"][planner] = [
            {"budget": budget, "mean_species": round(m, 2), "ci95_half_width": round(h, 2)}
            for budget, m, h in sweep[planner]
        ]
        print(
            "{}: {:.1f} species by Dec 31 at ${:.0f}, ${:.0f} left after 26 weeks, {:.1f} with no budget limit".format(
                planner, species[:, -1].mean(), BUDGET, money[:, 25].mean(), unlimited[1]
            )
        )

    for ax in (a, b):
        ax.set_xlim(0, 52)
        ax.set_xticks([0, 13, 26, 39, 52])
        ax.set_xlabel("Week of the year", labelpad=1.5)
    a.set_ylim(0, 260)
    a.set_yticks(range(0, 251, 50))
    a.set_ylabel("Species seen", labelpad=2)
    fs.panel_title(a, "a", r"Species over the year, \$400", pad=4)
    b.set_ylim(0, 410)
    b.set_yticks([0, 200, 400])
    b.set_ylabel(r"Money left (\$)", labelpad=2)
    fs.panel_title(b, "b", r"Money left, \$400", pad=4)

    c.set_xlim(*X_LIMITS)
    c.set_xticks([100, 400, 800, 1500, X_UNLIMITED], ["100", "400", "800", "1500", r"$\infty$"])
    c.set_ylim(0, 260)
    c.set_yticks(range(0, 251, 50))
    c.set_xlabel(r"Annual budget (\$)", labelpad=1.5)
    c.set_ylabel("Species seen", labelpad=2)
    fs.panel_title(c, "c", "Final species by budget", pad=4)
    fs.axis_break(c, (X_BREAK - X_LIMITS[0]) / (X_LIMITS[1] - X_LIMITS[0]))
    for ax in (a, b, c):
        ax.tick_params(pad=1.5)

    fig.legend(
        *a.get_legend_handles_labels(),
        loc="upper center",
        bbox_to_anchor=(0.5, 1.0),
        ncol=4,
        frameon=False,
        handlelength=1.8,
        columnspacing=1.6,
        borderaxespad=0.3,
    )
    return fs.save(fig, args.out, "figure4", data)


if __name__ == "__main__":
    for path in main():
        print("wrote", path)
