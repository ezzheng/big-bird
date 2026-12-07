"""Fig. 5: the continental planners over 8 simulated years (Sec. 5.3).

(a) Species seen week by week by the full-time birder ($30,000, every day free) and (b) the weekend birder ($8,000,
weekends and two vacation weeks), means over the 8 matched years with 95% confidence intervals (Student's t); random and
home only are left out for clarity. (c) The planner's January 1 forecast of the full-time birder's species by budget, by car
and plane and by car only; it is a forecast, not a simulated outcome (Fig. C2 shows how far it overshoots).

Inputs: the two runs in report/results/continental_runs/ (years.json) and report/results/continental/budget.json and
modes.json.

    python -m figures.figure5 [--out report/figures]
"""

import argparse

import matplotlib.pyplot as plt
import numpy

from figures import results
from figures import style as fs

PLANNERS = {
    "greedy": "Greedy",
    "paced_greedy": "Paced greedy",
    "receding_horizon": "Receding horizon",
    "ceiling": "Ceiling",
}
TITLES = [r"\$30k, everyday birder", r"\$8k, weekend birder"]
YEARS = 8
# Panel (c)'s x axis: the budgets to scale (thousands of dollars), then a break and the unlimited budget.
X_LIMITS, X_UNLIMITED, X_BREAK = (-1.5, 74.5), 71, 65.5


def forecasts():
    """(car and plane, car only): lists of (budget in dollars or None for no limit, expected species)."""
    plane = [
        (r["settings"]["annual_budget_dollars"], r["expected_species"])
        for r in results.continental("budget")["rows"]
        if "error" not in r
    ]
    car = [
        (r["settings"]["annual_budget_dollars"], r["expected_species"])
        for r in results.continental("modes")["rows"]
        if "error" not in r and r["settings"]["modes"] == ["car"]
    ]
    return plane, car


def position(budget):
    return X_UNLIMITED if budget is None else budget / 1000


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=results.FIGURES)
    args = parser.parse_args(arguments)
    fs.apply_style()

    fig, axes = plt.subplots(1, 3, figsize=(fs.TEXT_WIDTH, 2.1))
    fig.subplots_adjust(left=0.085, right=0.955, top=0.78, bottom=0.2, wspace=0.42)
    data = {"years": YEARS, "profiles": {}}
    x = numpy.arange(53)  # the list after week w is drawn at w + 1
    for k, ((profile, folder), ax) in enumerate(zip(results.CONTINENTAL_RUNS.items(), axes[:2])):
        years = results.simulated_years(folder)
        seeds = sorted(r["seed"] for r in years if r["planner"] == "receding_horizon")
        data["profiles"][profile] = {}
        for planner, name in PLANNERS.items():
            mine = sorted((r for r in years if r["planner"] == planner), key=lambda r: r["seed"])
            if [r["seed"] for r in mine] != seeds or len(seeds) != YEARS:
                raise ValueError(f"{profile}, {planner}: not the same {YEARS} years as receding horizon")
            samples = numpy.array([results.species_by_week(r) for r in mine])
            mean = numpy.concatenate([[0.0], samples.mean(axis=0)])
            half = numpy.concatenate([[0.0], results.half_width(samples)])
            colour = fs.PLANNER[name]
            ax.fill_between(x, mean - half, mean + half, color=colour, alpha=fs.BAND_ALPHA, linewidth=0, zorder=1)
            ax.plot(
                x,
                mean,
                linestyle=(0, (3.5, 2)) if planner == "ceiling" else "-",
                color=colour,
                linewidth=fs.DATA_LINE,
                label=name,
                zorder=2,
            )
            data["profiles"][profile][planner] = {
                "mean_by_week": mean.round(2).tolist(),
                "ci95_half_width": half.round(2).tolist(),
            }
            print(f"{profile}, {name}: {mean[-1]:.1f} species by Dec 31 (95% CI +/- {half[-1]:.1f})")
        fs.panel_title(ax, "ab"[k], TITLES[k], pad=4)
        ax.set_xlim(0, 52)
        ax.set_xticks([0, 13, 26, 39, 52])
        ax.set_xlabel("Week of the year", labelpad=1.5)
        ax.set_ylim(0, 700)
        ax.set_yticks([0, 200, 400, 600])
        ax.set_ylabel("Species seen", labelpad=2)

    ax = axes[2]
    plane, car = forecasts()
    finite = [(b, s) for b, s in plane if b is not None]
    ax.plot(
        [position(b) for b, _ in finite],
        [s for _, s in finite],
        "-o",
        color=fs.BLUE[700],
        linewidth=fs.DATA_LINE,
        markersize=2.8,
        label="Car + plane",
    )
    ax.plot([X_UNLIMITED], [s for b, s in plane if b is None], "o", color=fs.BLUE[700], markersize=2.8)
    ax.plot([position(b) for b, _ in car], [s for _, s in car], "s", color=fs.BLUE[300], markersize=3, label="Car only")
    ax.set_xlim(*X_LIMITS)
    ax.set_xticks([8, 30, 60, X_UNLIMITED], ["8k", "30k", "60k", r"$\infty$"])
    ax.set_ylim(0, 720)
    ax.set_yticks([0, 200, 400, 600])
    ax.set_xlabel(r"Annual budget (\$)", labelpad=1.5)
    ax.set_ylabel("Expected species", labelpad=2)
    ax.legend(frameon=False, loc="lower right", fontsize=fs.SMALL, handlelength=1.6, borderaxespad=0.6)
    fs.panel_title(ax, "c", "Forecast species by budget", pad=4)
    fs.axis_break(ax, (X_BREAK - X_LIMITS[0]) / (X_LIMITS[1] - X_LIMITS[0]))
    data["forecast"] = {"car_and_plane": plane, "car_only": car}
    for ax in axes:
        ax.tick_params(pad=1.5)

    fig.legend(
        *axes[0].get_legend_handles_labels(),
        loc="upper center",
        bbox_to_anchor=(0.5, 1.0),
        ncol=4,
        frameon=False,
        handlelength=1.8,
        columnspacing=1.6,
        borderaxespad=0.3,
    )
    return fs.save(fig, args.out, "figure5", data)


if __name__ == "__main__":
    for path in main():
        print("wrote", path)
