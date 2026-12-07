"""Airfares between the hubs' airports, from the BTS DB1B Market table (Sec. 3.2).

DB1B is a 10% sample of US airline tickets. --raw is a folder of the prezipped quarterly DB1BMarket files from
transtats.bts.gov, read as they are, a chunk at a time and only the columns used.

Kept are tickets between two hub airports in the years asked for that are not bulk fares and cost between FARE_MIN
and FARE_MAX dollars. Connecting tickets stay, since a birder pays the cheapest way the market offers. MktFare is the
fare of one market, so a round trip is already split between its directions. The output has one row per unordered
airport pair and quarter (quarter 0 is the whole year) with the passenger-weighted median and quartiles. Pairs with
fewer than MIN_PASSENGERS sampled passengers are left out; the planner then uses the fare model fitted on the rest
(build_fares.py). DB1B covers only carriers that report to the DOT, so small bush carriers and most Canadian routes
are missing; the coverage report at the end lists the hub airports with no tickets.

Usage:
    python -m pipeline.aggregate_db1b --raw data/raw/db1b --out data/flights/db1b_pairs.csv \\
        [--hubs bigbird/continental/aba_hubs.json] [--first-year 2023] [--last-year 2025]
"""

import argparse
import contextlib
import glob
import json
import os
import zipfile
from collections import Counter

import numpy
import pandas

FARE_MIN = 25.0  # below this: award tickets and errors
FARE_MAX = 5000.0  # above this: errors
MIN_PASSENGERS = 10  # sampled passengers a pair and quarter needs before its fare is trusted
CHUNK_ROWS = 500000
MERGE_EVERY = 20  # chunks between merges of the partial sums
ALIASES = {"UTQ": "BRW"}  # Utqiagvik changed its code; the hub catalog still says BRW
COLUMNS = ["Year", "Quarter", "Origin", "Dest", "MktCoupons", "BulkFare", "Passengers", "MktFare", "NonStopMiles"]
KEYS = ["a", "b", "quarter", "year", "fare", "nonstop"]
QUARTILES = (0.25, 0.5, 0.75)


def hub_airports(filename):
    """The set of airport codes in the hub catalog."""
    with open(filename, encoding="utf-8") as f:
        hubs = json.load(f)["hubs"]
    return {hub["airport"] for hub in hubs if hub.get("airport")}


def raw_files(path):
    """The sorted .zip and .csv files of a folder, or the one file given."""
    if os.path.isfile(path):
        return [path]
    files = sorted(glob.glob(os.path.join(path, "*.zip")) + glob.glob(os.path.join(path, "*.csv")))
    if not files:
        raise SystemExit("no .zip or .csv files in {}".format(path))
    return files


@contextlib.contextmanager
def open_table(path):
    """Opens a .csv, or the one .csv inside a .zip (the BTS zips also hold a readme.html), in binary mode."""
    if not path.lower().endswith(".zip"):
        with open(path, "rb") as f:
            yield f
        return
    with zipfile.ZipFile(path) as archive:
        names = [name for name in archive.namelist() if name.lower().endswith(".csv")]
        if len(names) != 1:
            raise SystemExit("{} should hold exactly one .csv, it holds: {}".format(path, ", ".join(names) or "none"))
        with archive.open(names[0]) as f:
            yield f


def merged(parts):
    """Adds partial sums (series of passengers indexed by KEYS) into one."""
    return pandas.concat(parts).groupby(level=list(range(len(KEYS)))).sum()


def read_tickets(files, airports, first_year, last_year):
    """Reads the ticket files.

    Returns:
        (passengers by KEYS, {pair: non-stop miles}, Counter of kept rows by (year, quarter), number of rows read).
    """
    parts, miles, kept, rows_read = [], {}, Counter(), 0
    for path in files:
        with open_table(path) as f:
            present = list(pandas.read_csv(f, nrows=0).columns)
        missing = [name for name in COLUMNS if name not in present]
        if missing:
            raise SystemExit("{} has no column {} (is it the DB1BMarket table?)".format(path, ", ".join(missing)))
        print("reading", os.path.basename(path), flush=True)
        with open_table(path) as f:
            for chunk in pandas.read_csv(f, usecols=COLUMNS, chunksize=CHUNK_ROWS, dtype={"Origin": str, "Dest": str}):
                rows_read += len(chunk)
                parts, kept = add_chunk(chunk, airports, first_year, last_year, parts, miles, kept)
                if len(parts) >= MERGE_EVERY:
                    parts = [merged(parts)]
    if not parts:
        raise SystemExit("no ticket between two hub airports in the years {}-{}".format(first_year, last_year))
    return merged(parts), miles, kept, rows_read


def add_chunk(chunk, airports, first_year, last_year, parts, miles, kept):
    """Appends one chunk's partial sum to parts and updates miles and kept in place."""
    origin = chunk["Origin"].replace(ALIASES)
    dest = chunk["Dest"].replace(ALIASES)
    keep = (
        origin.isin(airports)
        & dest.isin(airports)
        & (origin != dest)
        & chunk["Year"].between(first_year, last_year)
        & (chunk["BulkFare"].fillna(0) != 1)
        & chunk["MktFare"].between(FARE_MIN, FARE_MAX)
    )
    if not keep.any():
        return parts, kept
    chunk, origin, dest = chunk[keep], origin[keep], dest[keep]
    low = origin.where(origin <= dest, dest)
    high = dest.where(origin <= dest, origin)
    rows = pandas.DataFrame(
        {
            "a": low,
            "b": high,
            "quarter": chunk["Quarter"].astype(int),
            "year": chunk["Year"].astype(int),
            "fare": chunk["MktFare"].round().astype(int),
            "nonstop": (chunk["MktCoupons"] == 1).astype(int),
            "passengers": chunk["Passengers"].astype(float),
        }
    )
    parts.append(rows.groupby(KEYS)["passengers"].sum())
    for (a, b), value in chunk.assign(a=low, b=high).groupby(["a", "b"])["NonStopMiles"].max().items():
        miles[(a, b)] = max(miles.get((a, b), 0.0), float(value))
    for (year, quarter), n in rows.groupby(["year", "quarter"]).size().items():
        kept[(year, quarter)] += int(n)
    return parts, kept


def weighted_quantiles(fares, weights, fractions):
    """For each fraction q, the first fare at which the passengers up to it reach q of all passengers."""
    order = numpy.argsort(fares, kind="stable")
    fares, weights = fares[order], weights[order]
    cumulative = numpy.cumsum(weights)
    return [
        float(fares[min(int(numpy.searchsorted(cumulative, q * cumulative[-1])), len(fares) - 1)]) for q in fractions
    ]


def summarize(tickets, miles):
    """Returns one row per (pair, quarter) and per pair (quarter 0), and how many were dropped for too few passengers."""
    table = tickets.rename("passengers").reset_index()
    rows, dropped = [], 0
    for quarter_of_rows in (False, True):
        keys = ["a", "b", "quarter"] if quarter_of_rows else ["a", "b"]
        for key, group in table.groupby(keys):
            total = float(group["passengers"].sum())
            if total < MIN_PASSENGERS:
                dropped += 1
                continue
            a, b = key[0], key[1]
            q1, median, q3 = weighted_quantiles(group["fare"].to_numpy(), group["passengers"].to_numpy(), QUARTILES)
            nonstop = float(group.loc[group["nonstop"] == 1, "passengers"].sum()) / total
            rows.append(
                {
                    "airport_a": a,
                    "airport_b": b,
                    "quarter": key[2] if quarter_of_rows else 0,
                    "passengers": total,
                    "years": int(group["year"].nunique()),
                    "p25": q1,
                    "median": median,
                    "p75": q3,
                    "nonstop_share": round(nonstop, 3),
                    "nonstop_miles": miles.get((a, b), float("nan")),
                }
            )
    return pandas.DataFrame(rows).sort_values(["airport_a", "airport_b", "quarter"]), dropped


def coverage_report(result, airports, kept, rows_read, dropped):
    """Prints what the data covers."""
    print("\nrows read {:,}; rows kept by year and quarter:".format(rows_read))
    for (year, quarter), n in sorted(kept.items()):
        print("  {} Q{}: {:,}".format(year, quarter, n))
    overall = result[result["quarter"] == 0]
    seen = set(overall["airport_a"]) | set(overall["airport_b"])
    possible = len(airports) * (len(airports) - 1) // 2
    print(
        "\nairport pairs with a fare: {} of {}; pair-quarters left out for under {} passengers: {}".format(
            len(overall), possible, MIN_PASSENGERS, dropped
        )
    )
    print(
        "hub airports with no fare to any other hub airport ({}): {}".format(
            len(airports - seen), " ".join(sorted(airports - seen)) or "none"
        )
    )
    pairs_of = Counter()
    for a, b in zip(overall["airport_a"], overall["airport_b"]):
        pairs_of[a] += 1
        pairs_of[b] += 1
    thin = sorted(code for code in seen if pairs_of[code] < 5)
    print("hub airports with a fare to fewer than 5 others: {}".format(" ".join(thin) or "none"))


def main():
    parser = argparse.ArgumentParser(description="Median airfares between the hub airports, from DB1B")
    parser.add_argument("--raw", required=True, help="folder of DB1BMarket .zip/.csv files, or one file")
    parser.add_argument("--out", required=True, help="CSV to write")
    parser.add_argument("--hubs", default=os.path.join("bigbird", "continental", "aba_hubs.json"))
    parser.add_argument("--first-year", type=int, default=2023)
    parser.add_argument("--last-year", type=int, default=2025)
    args = parser.parse_args()

    airports = hub_airports(args.hubs)
    files = raw_files(args.raw)
    tickets, miles, kept, rows_read = read_tickets(files, airports, args.first_year, args.last_year)
    result, dropped = summarize(tickets, miles)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    result.to_csv(args.out, index=False)
    print("wrote {} rows to {}".format(len(result), args.out))
    coverage_report(result, airports, kept, rows_read, dropped)


if __name__ == "__main__":
    main()
