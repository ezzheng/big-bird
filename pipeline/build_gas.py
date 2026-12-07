"""The price of gasoline at each hub, from EIA (US) and Statistics Canada, averaged over a window of dates (Sec. 3.2).

Writes gas.csv in the planner's format (bigbird/continental/prices.py): for each region of the hub catalog (US-CA,
CA-ON, PM, ...) and for the two countries ("US", "CA"), the average price in US dollars per US gallon, its series, and
the window. It goes in the prices folder (bigbird/continental/prices/ or a profile's own). The cost per km is worked
out from the birder's miles per gallon, so a different car needs no new download.

US prices are EIA weekly retail prices (Area view; sheets Regions, States, Cities). A hub in a state EIA publishes
(STATE_SERIES) uses that state's series; any other state uses its PADD region, with New England, Central Atlantic and
Lower Atlantic as the three parts of PADD 1. OR, AZ, NV, AK and HI use "West Coast except California", because
California, which costs over $1 more, dominates the whole West Coast series. AK and HI are not published at all, so
their prices are marked "rough". An All Grades (EPM0) workbook runs about 4% above Regular (EPMR); the grade is printed.

Canadian prices are Statistics Canada table 18-10-0001-01: monthly cents per litre of regular unleaded at self-service
stations. A province uses its city or cities in the table; Saint-Pierre uses Newfoundland and Nunavut the Northwest
Territories (NEAREST_PROVINCE, marked "rough"). They are converted at USD_PER_CAD, an assumed constant near the
2023-2025 average.

A price is the mean of the weekly (EIA) or monthly (Statistics Canada) prices dated inside the window.

Usage:
    python -m pipeline.build_gas --eia data/raw/gas/PET_PRI_GND_A_EPM0_PTE_DPGAL_W.xls \\
        --statcan data/raw/gas/18100001.csv --out data/gas \\
        [--hubs bigbird/continental/aba_hubs.json] [--first 2023-01-01] [--last 2025-12-31] [--usd-per-cad 0.73]
"""

import argparse
import json
import os
import re

import pandas

USD_PER_CAD = 0.73
LITRES_PER_GALLON = 3.785411784
FUEL = "Regular unleaded gasoline at self service filling stations"

STATE_SERIES = {
    "CA": "California",
    "CO": "Colorado",
    "FL": "Florida",
    "MA": "Massachusetts",
    "MN": "Minnesota",
    "NY": "New York",
    "OH": "Ohio",
    "TX": "Texas",
    "WA": "Washington",
}
WEST_COAST_EXCEPT_CALIFORNIA = "West Coast (PADD 5) Except California"
PADD_REGION = {}
for _region, _states in {
    "New England (PADD 1A)": "CT ME MA NH RI VT",
    "Central Atlantic (PADD 1B)": "DE DC MD NJ NY PA",
    "Lower Atlantic (PADD 1C)": "FL GA NC SC VA WV",
    "Midwest": "IL IN IA KS KY MI MN MO NE ND OH OK SD TN WI",
    "Gulf Coast": "AL AR LA MS NM TX",
    "Rocky Mountain": "CO ID MT UT WY",
    WEST_COAST_EXCEPT_CALIFORNIA: "AK AZ HI NV OR WA",
}.items():
    for _state in _states.split():
        PADD_REGION[_state] = _region
ROUGH_STATES = {"AK", "HI"}  # not published; the West Coast price is only a guess for them

CITIES = {
    "AB": ["Calgary, Alberta", "Edmonton, Alberta"],
    "BC": ["Vancouver, British Columbia", "Victoria, British Columbia"],
    "MB": ["Winnipeg, Manitoba"],
    "NB": ["Saint John, New Brunswick"],
    "NL": ["St. John's, Newfoundland and Labrador"],
    "NS": ["Halifax, Nova Scotia"],
    "NT": ["Yellowknife, Northwest Territories"],
    "ON": ["Toronto, Ontario"],
    "PE": ["Charlottetown and Summerside, Prince Edward Island"],
    "QC": ["Montréal, Quebec", "Québec, Quebec"],
    "SK": ["Regina, Saskatchewan", "Saskatoon, Saskatchewan"],
    "YT": ["Whitehorse, Yukon"],
}
# Places Statistics Canada does not publish use the nearest province's price (rough).
NEAREST_PROVINCE = {
    "PM": "NL",
    "NU": "NT",
}


def read_eia(filename):
    """Reads the EIA workbook.

    Returns:
        (weekly dollars per gallon with one column per series, named as EIA names the area; the set of grades).
    """
    book = pandas.ExcelFile(filename)
    columns, grades = [], set()
    for sheet in book.sheet_names:
        if not sheet.startswith("Data"):
            continue
        raw = book.parse(sheet, header=None)
        dates = pandas.to_datetime(raw.iloc[3:, 0])
        for column in range(1, raw.shape[1]):
            found = re.match(
                r"Weekly (.+?) (All Grades|Regular|Midgrade|Premium) All Formulations", str(raw.iloc[2, column])
            )
            if found is None:
                raise SystemExit("cannot read the series name {!r} in sheet {}".format(raw.iloc[2, column], sheet))
            grades.add(found.group(2))
            columns.append(
                pandas.Series(
                    pandas.to_numeric(raw.iloc[3:, column]).to_numpy(), index=dates.to_numpy(), name=found.group(1)
                )
            )
    return pandas.concat(columns, axis=1).sort_index(), grades


def read_statcan(filename):
    """Reads the Statistics Canada table: monthly cents per litre (index "YYYY-MM"), one column per geography."""
    table = pandas.read_csv(filename, encoding="utf-8-sig", usecols=["REF_DATE", "GEO", "Type of fuel", "VALUE"])
    table = table[table["Type of fuel"] == FUEL]
    return table.pivot(index="REF_DATE", columns="GEO", values="VALUE").sort_index()


def window_mean(series, first, last, what):
    inside = series[(series.index >= first) & (series.index <= last)].dropna()
    if inside.empty:
        raise SystemExit("no {} prices between {} and {}".format(what, first, last))
    return float(inside.mean())


def canadian_dollars_per_gallon(statcan, cities, month_first, month_last, usd_per_cad):
    """US dollars per US gallon from the mean of some cities' monthly cents per litre."""
    cents = [window_mean(statcan[city], month_first, month_last, "Statistics Canada " + city) for city in cities]
    return sum(cents) / len(cents) / 100.0 * LITRES_PER_GALLON * usd_per_cad


def main():
    parser = argparse.ArgumentParser(description="Gas price by region")
    parser.add_argument("--eia", required=True)
    parser.add_argument("--statcan", required=True)
    parser.add_argument("--out", required=True, help="folder to write gas.csv (the prices folder)")
    parser.add_argument("--hubs", default=os.path.join("bigbird", "continental", "aba_hubs.json"))
    parser.add_argument("--first", default="2023-01-01")
    parser.add_argument("--last", default="2025-12-31")
    parser.add_argument("--usd-per-cad", type=float, default=USD_PER_CAD)
    args = parser.parse_args()

    with open(args.hubs, encoding="utf-8") as f:
        hubs = json.load(f)["hubs"]
    eia, grades = read_eia(args.eia)
    statcan = read_statcan(args.statcan)
    first, last = pandas.Timestamp(args.first), pandas.Timestamp(args.last)
    month_first, month_last = args.first[:7], args.last[:7]
    print("EIA grade: {}; window {} to {}".format(", ".join(sorted(grades)), args.first, args.last))
    if grades != {"Regular"}:
        print("  note: not Regular gasoline, so US prices run about 4% high")

    as_of = "average of {} to {}".format(args.first, args.last)
    rows, matches = {}, {}
    for hub in hubs:
        region = hub["region"]
        if region in rows:
            continue
        if region.startswith("US-"):
            state = region[3:]
            if state in STATE_SERIES:
                series, kind = STATE_SERIES[state], "state series"
            elif state in PADD_REGION:
                series = PADD_REGION[state]
                kind = "rough" if state in ROUGH_STATES else "regional series"
            else:
                raise SystemExit("no EIA region for the state {} of hub {}".format(state, hub["id"]))
            price = window_mean(eia[series], first, last, "EIA " + series)
            label = "EIA weekly, " + series
        elif region.startswith("CA-") or region == "PM":
            province = "PM" if region == "PM" else region[3:]
            rough = province in NEAREST_PROVINCE
            province = NEAREST_PROVINCE.get(province, province)
            if province not in CITIES:
                raise SystemExit("no Statistics Canada city for the province {} of hub {}".format(province, hub["id"]))
            price = canadian_dollars_per_gallon(statcan, CITIES[province], month_first, month_last, args.usd_per_cad)
            kind = "rough" if rough else "Canadian city"
            label = "Statistics Canada, " + " + ".join(CITIES[province])
        else:
            raise SystemExit("hub {} has the region {!r}, which is neither US nor Canada".format(hub["id"], region))
        matches[region] = kind
        rows[region] = {
            "region": region,
            "dollars_per_gallon": round(price, 3),
            "source": label + (" (rough: not published for this place)" if kind == "rough" else ""),
            "as_of": as_of,
        }
    rows["US"] = {
        "region": "US",
        "dollars_per_gallon": round(window_mean(eia["U.S."], first, last, "EIA U.S."), 3),
        "source": "EIA weekly, U.S.",
        "as_of": as_of,
    }
    rows["CA"] = {
        "region": "CA",
        "dollars_per_gallon": round(
            canadian_dollars_per_gallon(statcan, ["Canada"], month_first, month_last, args.usd_per_cad), 3
        ),
        "source": "Statistics Canada, Canada",
        "as_of": as_of,
    }
    result = pandas.DataFrame(list(rows.values()))
    os.makedirs(args.out, exist_ok=True)
    result.to_csv(os.path.join(args.out, "gas.csv"), index=False)

    print("\nwrote {} regions to {}".format(len(result), os.path.join(args.out, "gas.csv")))
    print(
        "regions by match: " + ", ".join("{} {}".format(k, v) for k, v in pandas.Series(matches).value_counts().items())
    )
    print("rough: " + (" ".join(r for r, k in matches.items() if k == "rough") or "none"))
    hubs_regions = result[result["region"].isin(matches)]
    low, high = (
        hubs_regions.loc[hubs_regions["dollars_per_gallon"].idxmin()],
        hubs_regions.loc[hubs_regions["dollars_per_gallon"].idxmax()],
    )
    print(
        "cheapest: {} ${:.2f}; dearest: {} ${:.2f}".format(
            low["region"], low["dollars_per_gallon"], high["region"], high["dollars_per_gallon"]
        )
    )
    latest = eia.index.max()
    year_ago = latest - pandas.Timedelta(days=364)
    us_window = window_mean(eia["U.S."], first, last, "EIA U.S.")
    us_latest = window_mean(eia["U.S."], year_ago, latest, "EIA U.S.")
    print(
        "U.S. average: window ${:.3f}, last 52 weeks ${:.3f}, latest week ${:.3f}".format(
            us_window, us_latest, float(eia["U.S."].dropna().iloc[-1])
        )
    )


if __name__ == "__main__":
    main()
