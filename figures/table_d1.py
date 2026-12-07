"""Table D1: the change in the regional Big Year count when one setting of the planner is changed (App. D).

Each row is receding horizon with one setting changed, minus the default planner (one outing a week, at most three stops
an outing, Bayesian rare-bird alerts) on the same 64 simulated years: the paired mean difference and its 95% half-width
(1.96 standard errors), with a $400 budget and with no budget limit. The oracle knows which alerted birds are still there.

Inputs: report/results/64years_<budget> (the default) and 64years_<budget>_<setting>, years.csv.

    python -m figures.table_d1
"""

import argparse

import numpy

from figures import results

BUDGETS = {"$400 budget": "400budget", "Unlimited": "unlimitedbudget"}
ROWS = [
    ("Two outings per week", "_2outings", "Receding horizon"),
    ("At most 2 stops per outing", "_2stops", "Receding horizon"),
    ("At most 1 stop per outing", "_1stop", "Receding horizon"),
    ("Ignores rare-bird alerts", "_alerts", "Receding horizon (ignores alerts)"),
    ("Oracle (knows which alerted birds remain)", "_alerts", "Oracle (knows presence)"),
]


def table():
    """[(row label, {budget: (mean difference, 95% half-width, years)})]"""
    out = []
    for label, suffix, planner in ROWS:
        values = {}
        for name, key in BUDGETS.items():
            default = results.final_species(results.regional("64years_" + key))["Receding horizon"]
            changed = results.final_species(results.regional("64years_" + key + suffix))[planner]
            years = sorted(set(changed) & set(default))
            d = numpy.array([changed[y] - default[y] for y in years])
            values[name] = (float(d.mean()), 1.96 * float(d.std(ddof=1)) / numpy.sqrt(len(d)), len(d))
        out.append((label, values))
    return out


def number(mean, half):
    sign = "+" if mean > 0.05 else ("-" if mean < -0.05 else "")
    return "{}{:.1f} ± {:.1f}".format(sign, abs(mean), half)


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.parse_args(arguments)
    rows = table()
    width = max(len(label) for label, _ in rows)
    print("{:<{w}}  {:>14}  {:>14}".format("Change", *BUDGETS, w=width))
    for label, values in rows:
        print("{:<{w}}  {:>14}  {:>14}".format(label, *(number(m, h) for m, h, _ in values.values()), w=width))
    years = {n for _, values in rows for _, _, n in values.values()}
    print("paired over {} matched simulated years".format(", ".join(str(n) for n in sorted(years))))
    return []


if __name__ == "__main__":
    main()
