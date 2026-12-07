"""The airfare between every two hub airports: DB1B where it has enough tickets, a fitted model elsewhere (Sec. 3.2).

Reads db1b_pairs.csv (aggregate_db1b.py) and hub_airports.csv (iata, latitude, longitude of each hub airport, from
OurAirports). Writes into --out:
    airfares.csv        the planner's file (bigbird/continental/prices.py): one-way dollars for each unordered pair of
                        hub airports, with the sampled passengers behind it
    airports.json       where each hub airport is, since flights are priced airport to airport
    airport_fares.csv   the same fares with quartiles and how each was made, for reading
    flight_model.json   the fitted model, for fares to or from a place that is not a hub airport
airfares.csv and airports.json go in the prices folder (bigbird/continental/prices/ or a profile's own).

The model is log(fare) = c0 + c1 log(miles) + c2 log(miles)^2 + u_a + u_b, with an effect u for each airport (small
airports cost more, big low-cost ones less). It is fitted by ridge regression on the pairs DB1B has, each weighted by
its sampled passengers up to PASSENGER_CAP so a few huge routes do not decide the fit. Distance alone is not enough:
thin routes cost about 35% more than busy ones of the same length, and the airport effects remove that bias (checked
by the cross-validation printed). An airport with no data (Canada, bush Alaska, very small airports) gets u = 0 and its
fares are marked "model_no_data". Effects of airports with only a few pairs can be large (Dutch Harbor's is x3.6) and
add up badly with a distant partner, so model fares are capped at the dearest route with at least CAP_MIN_PASSENGERS
sampled passengers.

A pair DB1B has but sampled thinly is shrunk towards the model: its log fare averages its own median and the model's,
weighted by its passengers and PRIOR_PASSENGERS (about 1.57 s^2 / t^2, with s = 0.44 the measured spread of one route's
tickets and t = 0.196 the model's cross-validated error on a route). Quartiles of a pair that has them are scaled by
the blend; the others use the median ratios. Seasons are not modelled: the four quarters' median fares differ by under
3%.

Hand quotes (--quotes pipeline/quotes/fare_quotes.csv) cover pairs DB1B cannot have (Canada, Saint-Pierre, bush
Alaska), each the cheapest fare on two dates. A quote is a booking price, not what travellers paid, so quoted pairs that
DB1B also has with at least CAP_MIN_PASSENGERS passengers calibrate them: r is the median of log(quote / DB1B median)
and q the spread of those log ratios around r. Every other quoted pair enters the fit with median exp(log quote - r)
and the weight of TICKET_SPREAD^2 / q^2 sampled passengers, as many tickets as tell a fare as well as one quote does,
and is blended with the model like any thin pair.

Usage:
    python -m pipeline.build_fares --pairs data/flights/db1b_pairs.csv \\
        --airports data/flights/hub_airports.csv --out data/flights \\
        [--hubs bigbird/continental/aba_hubs.json] [--quotes pipeline/quotes/fare_quotes.csv]
"""

import argparse
import json
import os

import numpy
import pandas

TICKET_SPREAD = 0.44  # the measured spread (log) of one route's tickets
QUOTE_SOURCE = "hand quotes"
RIDGE = 30.0
CAP_MIN_PASSENGERS = 100.0  # model fares are capped at the dearest route with at least this many sampled passengers
PASSENGER_CAP = 500.0
PRIOR_PASSENGERS = 8.0
EARTH_RADIUS_MILES = 3958.7613
FOLDS = 5


def hub_airport_codes(filename):
    with open(filename, encoding="utf-8") as f:
        hubs = json.load(f)["hubs"]
    return sorted({hub["airport"] for hub in hubs if hub.get("airport")})


def great_circle_miles(lat_1, lon_1, lat_2, lon_2):
    """Great-circle miles between points given as arrays (broadcast)."""
    p1, p2 = numpy.radians(lat_1), numpy.radians(lat_2)
    dl = numpy.radians(lon_2 - lon_1)
    h = numpy.sin((p2 - p1) / 2) ** 2 + numpy.cos(p1) * numpy.cos(p2) * numpy.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * numpy.arcsin(numpy.sqrt(h))


def design(log_miles, first, second, number_of_airports):
    """The design matrix: [1, m, m^2] and one column per airport, with a 1 in each of the pair's two airports."""
    rows = numpy.arange(len(log_miles))
    effects = numpy.zeros((len(log_miles), number_of_airports))
    effects[rows, first] += 1.0
    effects[rows, second] += 1.0
    return numpy.column_stack([numpy.ones(len(log_miles)), log_miles, log_miles**2, effects])


def fit(x, y, weights):
    """Weighted ridge regression, with the penalty on the airport effects only."""
    penalty = numpy.zeros(x.shape[1])
    penalty[3:] = RIDGE
    gram = x.T @ (x * weights[:, None]) + numpy.diag(penalty)
    return numpy.linalg.solve(gram, x.T @ (weights * y))


def quoted_pairs(filename, observed, index):
    """Turns the hand quotes into observed pairs, calibrated against DB1B as the module docstring describes.

    Args:
        observed: db1b_pairs.csv's whole-year rows.
        index: {airport code: column number}.

    Returns:
        (rows to add to observed, a summary of the calibration).
    """
    quotes = pandas.read_csv(filename, dtype=str).fillna("")
    known = {
        frozenset((a, b)): (float(m), float(n))
        for a, b, m, n in zip(observed["airport_a"], observed["airport_b"], observed["median"], observed["passengers"])
    }
    calibration, new = [], []
    for row in quotes.itertuples():
        values = [float(v) for v in (row.feb_one_way_usd, row.jun_one_way_usd) if v.strip()]
        if not values or row.origin not in index or row.destination not in index:
            continue
        log_quote = float(numpy.mean(numpy.log(values)))
        db1b = known.get(frozenset((row.origin, row.destination)))
        if db1b is not None and db1b[1] >= CAP_MIN_PASSENGERS:
            calibration.append((row.origin, row.destination, log_quote - numpy.log(db1b[0])))
        elif db1b is None:
            new.append((row.origin, row.destination, log_quote))
    if len(calibration) < 3:
        raise SystemExit(
            "{}: {} calibration pairs (quoted pairs DB1B has with at least {:.0f} passengers); need 3".format(
                filename, len(calibration), CAP_MIN_PASSENGERS
            )
        )
    logs = numpy.array([c[2] for c in calibration])
    r = float(numpy.median(logs))
    q = float(numpy.sqrt(numpy.mean((logs - r) ** 2)))
    weight = TICKET_SPREAD**2 / q**2
    rows = pandas.DataFrame(
        {
            "airport_a": [a for a, _, _ in new],
            "airport_b": [b for _, b, _ in new],
            "quarter": 0,
            "median": [float(numpy.exp(log_quote - r)) for _, _, log_quote in new],
            "p25": numpy.nan,
            "p75": numpy.nan,
            "passengers": weight,
        }
    )
    return rows, {
        "calibration_pairs": len(calibration),
        "ratio": float(numpy.exp(r)),
        "spread_log": q,
        "passengers_per_quote": weight,
        "quoted_pairs": len(new),
    }


def main():
    parser = argparse.ArgumentParser(description="Airfares between the hub airports")
    parser.add_argument("--pairs", required=True, help="db1b_pairs.csv from aggregate_db1b")
    parser.add_argument("--airports", required=True, help="hub_airports.csv: iata, latitude, longitude")
    parser.add_argument("--out", required=True, help="folder to write airport_fares.csv and flight_model.json")
    parser.add_argument("--hubs", default=os.path.join("bigbird", "continental", "aba_hubs.json"))
    parser.add_argument(
        "--label", default="BTS DB1B", help='what the "source" column says, e.g. "BTS DB1B 2024Q3-2025Q2"'
    )
    parser.add_argument("--quotes", help="pipeline/quotes/fare_quotes.csv, filled in (the top of this file)")
    args = parser.parse_args()

    codes = hub_airport_codes(args.hubs)
    number = len(codes)
    index = {code: i for i, code in enumerate(codes)}
    airports = pandas.read_csv(args.airports).set_index("iata")
    missing = [code for code in codes if code not in airports.index]
    if missing:
        raise SystemExit("no coordinates in {} for: {}".format(args.airports, " ".join(missing)))
    latitude = airports.loc[codes, "latitude"].to_numpy()
    longitude = airports.loc[codes, "longitude"].to_numpy()

    observed = pandas.read_csv(args.pairs)
    observed = observed[observed["quarter"] == 0].copy()
    observed = observed[observed["airport_a"].isin(index) & observed["airport_b"].isin(index)]
    quoted = set()
    if args.quotes:
        rows, summary = quoted_pairs(args.quotes, observed, index)
        print(
            "quotes: {calibration_pairs} calibration pairs, quote / DB1B {ratio:.2f} (log spread {spread_log:.3f}); "
            "{quoted_pairs} quoted pairs added, each worth {passengers_per_quote:.1f} sampled passengers".format(
                **summary
            )
        )
        quoted = {frozenset((a, b)) for a, b in zip(rows["airport_a"], rows["airport_b"])}
        observed = pandas.concat([observed, rows], ignore_index=True)
    first = observed["airport_a"].map(index).to_numpy()
    second = observed["airport_b"].map(index).to_numpy()
    miles = great_circle_miles(latitude[first], longitude[first], latitude[second], longitude[second])
    y = numpy.log(observed["median"].to_numpy())
    passengers = observed["passengers"].to_numpy()
    weights = numpy.minimum(passengers, PASSENGER_CAP)
    x = design(numpy.log(miles), first, second, number)

    # Cross-validation: the model's error (log) on pairs it was not fitted on.
    fold = numpy.arange(len(y)) % FOLDS
    error = numpy.zeros(len(y))
    for k in range(FOLDS):
        test = fold == k
        beta = fit(x[~test], y[~test], weights[~test])
        error[test] = y[test] - x[test] @ beta
    print(
        "pairs fitted: {}; error on a held-out pair (log): mean {:+.3f}, sd {:.3f}, typical {:.0%} of the fare".format(
            len(y), error.mean(), error.std(), numpy.mean(numpy.abs(numpy.expm1(error)))
        )
    )
    thin = passengers < 50
    print("  pairs under 50 sampled passengers: mean {:+.3f}, sd {:.3f}".format(error[thin].mean(), error[thin].std()))

    beta = fit(x, y, weights)
    has_data = numpy.zeros(number, dtype=bool)
    has_data[first] = True
    has_data[second] = True
    effects = numpy.where(has_data, beta[3:], 0.0)

    # Every unordered pair of hub airports.
    a_index, b_index = numpy.triu_indices(number, k=1)
    pair_miles = great_circle_miles(latitude[a_index], longitude[a_index], latitude[b_index], longitude[b_index])
    log_miles = numpy.log(pair_miles)
    log_model = beta[0] + beta[1] * log_miles + beta[2] * log_miles**2 + effects[a_index] + effects[b_index]
    cap = float(observed.loc[observed["passengers"] >= CAP_MIN_PASSENGERS, "median"].max())
    log_model = numpy.minimum(log_model, numpy.log(cap))
    table = pandas.DataFrame({"a": a_index, "b": b_index, "miles": pair_miles, "log_model": log_model})
    seen = observed.assign(a=first, b=second)[["a", "b", "median", "p25", "p75", "passengers"]]
    seen = seen.assign(
        low=seen["a"].where(seen["a"] < seen["b"], seen["b"]), high=seen["b"].where(seen["a"] < seen["b"], seen["a"])
    )
    seen = seen.drop(columns=["a", "b"]).rename(columns={"low": "a", "high": "b"})
    table = table.merge(seen, on=["a", "b"], how="left")
    n = table["passengers"].fillna(0.0).to_numpy()
    weight_of_data = n / (n + PRIOR_PASSENGERS)
    log_fare = numpy.where(
        n > 0,
        weight_of_data * numpy.log(table["median"].fillna(1.0)) + (1 - weight_of_data) * table["log_model"],
        table["log_model"],
    )
    fare = numpy.exp(log_fare)
    # Quartiles: the pair's own ratios to its median where it has them, else the median ratios of all pairs
    low_ratio = (observed["p25"] / observed["median"]).median()
    high_ratio = (observed["p75"] / observed["median"]).median()
    own_low = (table["p25"] / table["median"]).fillna(low_ratio).to_numpy()
    own_high = (table["p75"] / table["median"]).fillna(high_ratio).to_numpy()
    source = numpy.where(n > 0, "db1b", numpy.where(has_data[a_index] & has_data[b_index], "model", "model_no_data"))
    is_quoted = numpy.array([frozenset((codes[a], codes[b])) in quoted for a, b in zip(a_index, b_index)], dtype=bool)
    source = numpy.where(is_quoted, "quotes", source)
    result = pandas.DataFrame(
        {
            "airport_a": [codes[i] for i in a_index],
            "airport_b": [codes[i] for i in b_index],
            "miles": pair_miles.round(0),
            "fare": fare.round(0),
            "p25": (fare * own_low).round(0),
            "p75": (fare * own_high).round(0),
            "sampled_passengers": n,
            "weight_of_db1b": weight_of_data.round(3),
            "source": source,
        }
    )
    os.makedirs(args.out, exist_ok=True)
    result.to_csv(os.path.join(args.out, "airport_fares.csv"), index=False)
    names = {
        "db1b": args.label,
        "model": "fitted model (no tickets for this pair)",
        "model_no_data": "fitted model (no tickets for an airport of this pair)",
        "quotes": "{} (fare_quotes.csv) on DB1B's footing, blended with the model".format(QUOTE_SOURCE),
    }
    pd_fares = pandas.DataFrame(
        {
            "origin": result["airport_a"],
            "destination": result["airport_b"],
            "quarter": "",
            "fare_dollars": result["fare"].astype(int),
            "tickets": result["sampled_passengers"].astype(int),
            "source": result["source"].map(names),
        }
    )
    pd_fares.to_csv(os.path.join(args.out, "airfares.csv"), index=False)
    places = {"_about": "Hub airports. Coordinates: OurAirports (public domain)."}
    for code in codes:
        places[code] = {
            "name": str(airports.loc[code, "name"]),
            "latitude": round(float(airports.loc[code, "latitude"]), 5),
            "longitude": round(float(airports.loc[code, "longitude"]), 5),
        }
    with open(os.path.join(args.out, "airports.json"), "w", encoding="utf-8") as f:
        json.dump(places, f, indent=1, ensure_ascii=False)
    model = {
        "about": "log(fare) = curve[0] + curve[1] log(miles) + curve[2] log(miles)^2 + u_a + u_b, fare in "
        "dollars one way; an airport not listed has u = 0 (no data); see pipeline/build_fares.py",
        "curve": [float(c) for c in beta[:3]],
        "airport_effects": {code: round(float(effects[i]), 4) for i, code in enumerate(codes) if has_data[i]},
        "quartile_ratios": [float(low_ratio), float(high_ratio)],
        "prior_passengers": PRIOR_PASSENGERS,
        "fare_cap": cap,
        "cross_validation_sd_log": float(error.std()),
    }
    with open(os.path.join(args.out, "flight_model.json"), "w", encoding="utf-8") as f:
        json.dump(model, f, indent=1)

    print("\nwrote {} pairs to {}".format(len(result), args.out))
    print("model fares capped at ${:,.0f}".format(cap))
    print("pairs by source: " + ", ".join("{} {}".format(k, v) for k, v in result["source"].value_counts().items()))
    print("airports with no data (u = 0): " + " ".join(c for i, c in enumerate(codes) if not has_data[i]))


if __name__ == "__main__":
    main()
