"""Compare planners on the same simulated years, at one budget or over a list of budgets (report Sec. 5.1).

The budget sweep reuses the comparison's runs, tables and figures, so both live here. Run them through
`python -m experiments.run compare ...` and `python -m experiments.run budgets ...` (see `experiments/run.py`).
"""

import os

import matplotlib
import numpy

matplotlib.use("Agg")  # draw straight to files; no window needed
import matplotlib.pyplot as plt

from bigbird.inputs import NUMBER_OF_WEEKS, UserProfile, write_csv_rows
from experiments.baselines import make_planner
from experiments.simulator import load_problems, paired_differences, run_experiment, summarize

DEFAULT_BUDGETS = "100,200,300,400,600,800,1000,1500"

# The planners of the budget sweep by default
BUDGET_PLANNERS_WITHOUT_ALERTS = ["greedy", "paced", "horizon", "horizon-1stop"]
BUDGET_PLANNERS_WITH_ALERTS = ["horizon-no-alerts", "horizon", "horizon-1stop", "oracle"]


def print_problem(problem):
    """Print who the problem is for, its budget, its trips and what is out of reach."""
    costs = problem.trip_costs
    print(
        "Profile: {} | {} | {} species | {} trips (${:.2f} to ${:.2f}) | {} hotspots out of reach".format(
            problem.profile.name,
            "budget ${:.0f}".format(problem.total_budget) if problem.has_money_limit else "no money limit",
            problem.number_of_species,
            problem.number_of_trips,
            costs.min(),
            costs.max(),
            len(problem.unreachable_hotspots),
        )
    )
    stops = [len(trip.hotspot_indices) for trip in problem.trips]
    print(
        "Outings: {} to one hotspot, {} to two, {} to three (at most {} stops)".format(
            stops.count(1), stops.count(2), stops.count(3), problem.profile.max_stops_per_outing
        )
    )
    over_the_limit = [name for name, reason, kind in problem.unreachable_hotspots if kind == "hours"]
    print(
        "Travel: {} trips with an estimated travel time | {} hotspots over the {} hour limit".format(
            sum(1 for trip in problem.trips if trip.estimated), len(over_the_limit), problem.profile.outing_hours_limit
        )
    )
    if problem.alert_model is not None:
        print(
            "Alerts: {} rare species, about {:.0f} alerts per year".format(
                len(problem.alert_model.rare_species_names), problem.alert_model.arrivals_per_week.sum()
            )
        )


def write_comparison_files(problem, results, differences, reference_name, output_folder):
    """Write summary.csv, paired_differences.csv, years.csv and itineraries.csv."""
    summary_columns = [
        "mean_species",
        "std_species",
        "standard_error",
        "min_species",
        "max_species",
        "mean_rare_species",
        "mean_trips",
        "mean_hours",
        "mean_money_spent",
        "seconds_per_decision",
    ]
    rows = []
    for planner_name, planner_results in results.items():
        summary = summarize(planner_results)
        rows.append([planner_name] + ["{:.4f}".format(summary[column]) for column in summary_columns])
    write_csv_rows(os.path.join(output_folder, "summary.csv"), ["planner"] + summary_columns, rows)

    rows = []
    for planner_name, difference in differences.items():
        rows.append(
            [
                planner_name,
                reference_name,
                "{:.4f}".format(difference["mean_difference"]),
                "{:.4f}".format(difference["standard_error"]),
                "{:.4f}".format(difference["fraction_better"]),
                "{:.4f}".format(difference["fraction_worse"]),
            ]
        )
    write_csv_rows(
        os.path.join(output_folder, "paired_differences.csv"),
        [
            "planner",
            "reference",
            "mean_difference",
            "standard_error",
            "fraction_of_years_better",
            "fraction_of_years_worse",
        ],
        rows,
    )

    rows = []
    for planner_name, planner_results in results.items():
        for year in range(len(planner_results)):
            result = planner_results[year]
            rows.append(
                [
                    planner_name,
                    year,
                    result["final_species"],
                    result["rare_species"],
                    "{:.2f}".format(result["money_spent"]),
                    result["number_of_trips"],
                    "{:.2f}".format(result["hours"]),
                    "{:.4f}".format(result["seconds_per_decision"]),
                ]
            )
    write_csv_rows(
        os.path.join(output_folder, "years.csv"),
        [
            "planner",
            "year",
            "final_species",
            "rare_species",
            "money_spent",
            "number_of_trips",
            "hours",
            "seconds_per_decision",
        ],
        rows,
    )

    rows = []
    for planner_name, planner_results in results.items():
        for year in range(len(planner_results)):
            result = planner_results[year]
            for week in range(NUMBER_OF_WEEKS):
                rows.append(
                    [
                        planner_name,
                        year,
                        week,
                        problem.action_name(result["actions"][week]),
                        result["species_by_week"][week],
                        "{:.2f}".format(result["budget_by_week"][week]),
                    ]
                )
    write_csv_rows(
        os.path.join(output_folder, "itineraries.csv"),
        ["planner", "year", "week", "action", "species_so_far", "budget_remaining"],
        rows,
    )


def make_comparison_figures(results, differences, reference_name, subtitle, output_folder):
    """Draw the comparison's four quick-look figures into `output_folder`.

    final_species.png is the mean species by Dec 31 with 95% intervals; difference_vs_reference.png is each planner
    minus the reference in the same simulated years, whose intervals are narrower because shared luck cancels;
    species_over_time.png is the mean year list by week; money_left.png is the mean money left by week. The first two
    use dots with error bars, since planners differ by a few species out of hundreds.

    Args:
        results: {planner name: list of yearly results}.
        differences: {planner name: paired difference from the reference}, from `paired_differences`.
        reference_name: the planner the differences are measured against; None skips the difference figure.
        subtitle: one line saying what was run, shown on every figure.
    """
    planner_names = list(results.keys())
    weeks = numpy.arange(1, NUMBER_OF_WEEKS + 1)
    positions = numpy.arange(len(planner_names))

    # Figure 1: average final species count, 95% confidence interval = mean +/- 1.96 standard errors
    means = []
    half_widths = []
    for name in planner_names:
        summary = summarize(results[name])
        means.append(summary["mean_species"])
        half_widths.append(1.96 * summary["standard_error"])
    plt.figure(figsize=(8, 0.6 * len(planner_names) + 1.8))
    plt.errorbar(means, positions, xerr=half_widths, fmt="o", color="tab:blue", capsize=4)
    for index in range(len(planner_names)):
        plt.annotate(
            "{:.1f}".format(means[index]),
            (means[index], positions[index]),
            textcoords="offset points",
            xytext=(0, 8),
            ha="center",
            fontsize=9,
        )
    plt.yticks(positions, planner_names)
    plt.gca().invert_yaxis()  # first planner on top
    plt.xlabel("Species seen by Dec 31 (average, with 95% confidence interval)")
    plt.title("Big Year species count by planner\n" + subtitle, fontsize=10)
    plt.grid(axis="x", alpha=0.3)
    plt.tight_layout()
    plt.savefig(os.path.join(output_folder, "final_species.png"), dpi=150)
    plt.close()

    # Figure 2: paired difference against the reference planner
    if reference_name is not None and len(differences) > 0:
        names = list(differences.keys())
        mean_differences = [differences[name]["mean_difference"] for name in names]
        difference_half_widths = [1.96 * differences[name]["standard_error"] for name in names]
        difference_positions = numpy.arange(len(names))
        plt.figure(figsize=(8, 0.6 * len(names) + 1.8))
        plt.axvline(0, color="black", linewidth=1)
        plt.errorbar(
            mean_differences, difference_positions, xerr=difference_half_widths, fmt="o", color="tab:orange", capsize=4
        )
        for index in range(len(names)):
            plt.annotate(
                "{:+.1f}".format(mean_differences[index]),
                (mean_differences[index], index),
                textcoords="offset points",
                xytext=(0, 8),
                ha="center",
                fontsize=9,
            )
        plt.yticks(difference_positions, names)
        plt.gca().invert_yaxis()
        plt.xlabel("Species minus {} (same simulated years)".format(reference_name))
        plt.title("How much better or worse than {}?\n".format(reference_name) + subtitle, fontsize=10)
        plt.grid(axis="x", alpha=0.3)
        plt.tight_layout()
        plt.savefig(os.path.join(output_folder, "difference_vs_reference.png"), dpi=150)
        plt.close()

    # Figure 3: average year list through the year
    plt.figure(figsize=(8, 4.5))
    for name in planner_names:
        species_by_week = numpy.array([year["species_by_week"] for year in results[name]], dtype=float)
        plt.plot(weeks, species_by_week.mean(axis=0), label=name)
    plt.xlabel("Week of the year")
    plt.ylabel("Species on year list (average)")
    plt.title("Year list through the year\n" + subtitle, fontsize=10)
    plt.legend()
    plt.grid(alpha=0.3)
    plt.tight_layout()
    plt.savefig(os.path.join(output_folder, "species_over_time.png"), dpi=150)
    plt.close()

    # Figure 4: how each planner spreads its money over the year
    plt.figure(figsize=(8, 4.5))
    for name in planner_names:
        money_left = numpy.array([year["budget_by_week"] for year in results[name]], dtype=float)
        plt.plot(weeks, money_left.mean(axis=0), label=name)
    plt.xlabel("Week of the year")
    plt.ylabel("Money left at the end of the week ($, average)")
    plt.title("How each planner spends its budget\n" + subtitle, fontsize=10)
    plt.legend()
    plt.grid(alpha=0.3)
    plt.tight_layout()
    plt.savefig(os.path.join(output_folder, "money_left.png"), dpi=150)
    plt.close()


def print_comparison(results, differences, reference_name):
    """Print the comparison's results table."""
    print(
        "\n  {:34s} {:>8s} {:>7s} {:>17s} {:>6s} {:>7s} {:>7s} {:>8s} {:>10s}".format(
            "Planner", "species", "(std)", "95% CI", "rare", "trips", "hours", "spent", "s/decision"
        )
    )
    for planner_name, planner_results in results.items():
        summary = summarize(planner_results)
        half_width = 1.96 * summary["standard_error"]
        print(
            "  {:34s} {:8.1f} {:7.1f}   [{:6.1f}, {:6.1f}] {:6.1f} {:7.1f} {:7.1f} {:7.0f}$ {:10.4f}".format(
                planner_name,
                summary["mean_species"],
                summary["std_species"],
                summary["mean_species"] - half_width,
                summary["mean_species"] + half_width,
                summary["mean_rare_species"],
                summary["mean_trips"],
                summary["mean_hours"],
                summary["mean_money_spent"],
                summary["seconds_per_decision"],
            )
        )

    if len(differences) > 0:
        print("\n  Paired difference vs. {} (same simulated worlds):".format(reference_name))
        for planner_name, difference in differences.items():
            print(
                "  {:34s} {:+7.2f} +/- {:.2f} species (95% CI)   better in {:.0%} of years, worse in {:.0%}".format(
                    planner_name,
                    difference["mean_difference"],
                    1.96 * difference["standard_error"],
                    difference["fraction_better"],
                    difference["fraction_worse"],
                )
            )


def compare(
    tables_folder,
    world_tables_folder,
    profile,
    planner_short_names,
    number_of_years,
    seed,
    reference_short_name,
    output_folder,
    use_alerts,
    workers=1,
):
    """Run every planner on the same simulated years, write the tables and figures, and return the results."""
    planning_problem, world_problem = load_problems(tables_folder, world_tables_folder, profile, use_alerts)
    print_problem(planning_problem)
    planners = [make_planner(short_name) for short_name in planner_short_names]
    print("\nSimulating {} years for: {}".format(number_of_years, ", ".join(planner.name for planner in planners)))
    results = run_experiment(planning_problem, world_problem, planners, number_of_years, seed, workers=workers)

    reference_name = None
    differences = {}
    if reference_short_name in planner_short_names:
        reference_name = planners[planner_short_names.index(reference_short_name)].name
        differences = paired_differences(results, reference_name)

    write_comparison_files(planning_problem, results, differences, reference_name, output_folder)
    world_name = os.path.basename(os.path.normpath(world_tables_folder or tables_folder))
    subtitle = "plan: {}, world: {}, {} simulated years, alerts {}".format(
        os.path.basename(os.path.normpath(tables_folder)), world_name, number_of_years, "on" if use_alerts else "off"
    )
    make_comparison_figures(results, differences, reference_name, subtitle, output_folder)
    print_comparison(results, differences, reference_name)
    return results


def profile_values(profile):
    """A profile as a plain dict, to record the settings an experiment ran with."""
    return {
        "name": profile.name,
        "home_latitude": profile.home_latitude,
        "home_longitude": profile.home_longitude,
        "travel_mode": profile.travel_mode,
        "annual_budget_dollars": profile.annual_budget_dollars,
        "outing_hours_limit": profile.outing_hours_limit,
        "hours_birding_per_visit": profile.hours_birding_per_visit,
        "max_stops_per_outing": profile.max_stops_per_outing,
        "max_distance_from_home_km": profile.max_distance_from_home_km,
        "travel_folder": profile.travel_folder,
        "outings_per_week": profile.outings_per_week,
    }


def profile_with_budget(profile, budget):
    values = profile_values(profile)
    values["annual_budget_dollars"] = budget
    return UserProfile(values)


def make_budget_figure(rows, planner_names, reference_name, number_of_years, output_folder):
    """Draw species_vs_budget.png from the sweep's rows, one dict per (budget, planner)."""
    figure, (left, right) = plt.subplots(1, 2, figsize=(12, 4.5))
    for name in planner_names:
        planner_rows = [row for row in rows if row["planner"] == name]
        budgets = [row["budget"] for row in planner_rows]
        means = numpy.array([row["mean_species"] for row in planner_rows])
        half_widths = 1.96 * numpy.array([row["standard_error"] for row in planner_rows])
        left.errorbar(budgets, means, yerr=half_widths, marker="o", capsize=3, label=name)

        if name != reference_name:
            differences = numpy.array([row["difference"] for row in planner_rows])
            half_widths = 1.96 * numpy.array([row["difference_standard_error"] for row in planner_rows])
            right.errorbar(budgets, differences, yerr=half_widths, marker="o", capsize=3, label=name)
        else:
            right.plot([], [])  # skip a color so each planner has the same color in both panels

    left.set_xlabel("Annual budget (dollars)")
    left.set_ylabel("Species seen by Dec 31")
    left.set_title("Mean final species count ({} simulated years each)".format(number_of_years))
    left.legend()
    left.grid(alpha=0.3)
    right.axhline(0, color="black", linewidth=1)
    right.set_xlabel("Annual budget (dollars)")
    right.set_ylabel("Species compared to {}".format(reference_name))
    right.set_title("Difference from {} (95% CI)".format(reference_name))
    right.legend()
    right.grid(alpha=0.3)
    figure.tight_layout()
    figure.savefig(os.path.join(output_folder, "species_vs_budget.png"), dpi=150)
    plt.close(figure)


def budget_sweep(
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
    workers=1,
):
    """Run every planner at every budget on the same simulated years; write budget_sweep.csv and its figure."""
    if reference_short_name not in planner_short_names:
        raise ValueError("the reference planner '{}' must be one of the planners".format(reference_short_name))
    planners = [make_planner(short_name) for short_name in planner_short_names]
    planner_names = [planner.name for planner in planners]
    reference_name = planners[planner_short_names.index(reference_short_name)].name

    rows = []
    for budget in budgets:
        print("\nBudget ${:.0f}".format(budget))
        planning_problem, world_problem = load_problems(
            tables_folder, world_tables_folder, profile_with_budget(profile, budget), use_alerts
        )
        results = run_experiment(planning_problem, world_problem, planners, number_of_years, seed, workers=workers)
        differences = paired_differences(results, reference_name)
        for name in planner_names:
            summary = summarize(results[name])
            row = {
                "budget": budget,
                "planner": name,
                "mean_species": summary["mean_species"],
                "standard_error": summary["standard_error"],
                "mean_rare_species": summary["mean_rare_species"],
                "mean_money_spent": summary["mean_money_spent"],
                "difference": 0.0,
                "difference_standard_error": 0.0,
            }
            if name != reference_name:
                row["difference"] = differences[name]["mean_difference"]
                row["difference_standard_error"] = differences[name]["standard_error"]
            rows.append(row)
            print(
                "  {:34s} {:7.1f} species   {:+6.2f} +/- {:.2f} vs. {}".format(
                    name,
                    row["mean_species"],
                    row["difference"],
                    1.96 * row["difference_standard_error"],
                    reference_name,
                )
            )

    columns = [
        "mean_species",
        "standard_error",
        "mean_rare_species",
        "mean_money_spent",
        "difference",
        "difference_standard_error",
    ]
    csv_rows = []
    for row in rows:
        csv_rows.append(["{:.0f}".format(row["budget"]), row["planner"]] + ["{:.4f}".format(row[c]) for c in columns])
    write_csv_rows(
        os.path.join(output_folder, "budget_sweep.csv"),
        ["budget", "planner"] + columns[:4] + ["difference_from_reference", "difference_standard_error"],
        csv_rows,
    )
    make_budget_figure(rows, planner_names, reference_name, number_of_years, output_folder)
    return rows
