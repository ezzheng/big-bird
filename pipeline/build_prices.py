"""Price tables for bigbird/continental/prices.py from public data you download (Sec. 3.2).

Usage:
    python -m pipeline.build_prices airfares --db1b DB1BMarket_*.zip [--home-airports SFO,SJC,OAK]
    python -m pipeline.build_prices lodging --gsa-json conus_lodging_fy2027.json [--manual manual_lodging.csv]
    python -m pipeline.build_prices lodging-dtmo --conus conus2027a.xls --oconus ovs26-11.xls [--manual ...]
    python -m pipeline.build_prices airports --ourairports airports.csv
    python -m pipeline.build_prices gas --csv my_gas_prices.csv
    python -m pipeline.build_prices rental --surveys spring.txt summer.txt fall.txt winter.txt [--ourairports airports.csv]
    python -m pipeline.build_prices rental-quotes --quotes pipeline/quotes/rental_quotes.csv   (after rental)

Each step writes its table into bigbird/continental/prices/ (or --prices-folder). Nothing is downloaded here. The
shipped tables use rental, rental-quotes and lodging-dtmo; the shipped airfares and gas come from build_fares.py and
build_gas.py (see bigbird/continental/prices/README.md).

airfares: the BTS Airline Origin and Destination Survey (DB1B) Market files, a 10% sample of tickets on US carriers,
domestic and the US end of international trips. Following BTS's own recipe, a pair's average fare is the
passenger-weighted mean, leaving out fares under $50 (taxes without a fare), per (origin, destination, quarter) among
the catalog's airports. A pair with fewer than --min-tickets sampled tickets, or with an airport the survey does not
cover, gets a fare from log fare = a + b log km fitted to the other pairs, marked "fitted". A fare is the average paid
per direction, not a bookable price; --fare-factor rescales if your files' record description reads differently.

lodging: GSA's per diem rates (api.gsa.gov/travel/perdiem/v2, "rates/conus/lodging/<fiscal year>"). A lower-48 hub
(hub_places.csv: its key city and county) gets its area's monthly rates if GSA lists the city or county, else the
standard rate. These are federal travel ceilings, not hotel prices. Alaska, Hawaii, Canada and Saint-Pierre are not in
the file: give them in --manual, or the profile's lodging_per_night is used.

lodging-dtmo: DTMO's Per Diem Rate Lookup files (travel.dod.mil; the CONUS file of a fiscal year and the OCONUS file
of a month), which hold GSA's lower-48 rates and the Defense and State Departments' rates for Alaska, Hawaii and
Canada, each locality with its seasons. A lower-48 hub gets its city's rows (hub_places.csv), else its county's, else
the standard rate; any other hub the locality hub_places_oconus.csv names. Each hub gets a row per month, its rate on
the 15th, with meals as the meal rate plus incidentals. Saint-Pierre is in neither file and keeps the profile's
numbers.

airports: rewrites airports.json from OurAirports' airports.csv (ourairports.com/data) and lists airports that moved.

gas: checks a CSV you make (region, dollars_per_gallon, source, as_of) and lists hub regions with no price.

rental: Cheapcarrental.com's seasonal surveys ("A Comparison of Car Rental Rates in the USA - Spring 2025" and so on:
the average daily rate of the cheapest car at 100 US airports, taxes and fees included), each page's text saved to a
file. Writes rental.csv with one row per airport and season, plus a "US" row per season, the mean of that survey's
airports, for airports it does not cover. FIXED_CODES corrects codes mistyped on the pages (RNE for Reno, ...); with
--ourairports every code must be a US airport there, so a new typo stops the build instead of pricing another airport.

rental-quotes: see build_rental_quotes.
"""

import argparse
import csv
import io
import json
import math
import os
import re
import sys
import zipfile

import numpy

from bigbird.continental.hubs import DEFAULT_CATALOG, load_hub_catalog
from bigbird.continental.prices import DEFAULT_PRICES_FOLDER, SEASON_MONTHS
from bigbird.inputs import distance_km

MIN_FARE = 50.0  # BTS: fares below this are taxes and fees without a fare
MIN_TICKETS = 20  # sampled tickets (a 10% sample) for a pair's own average to be used
STANDARD_LODGING = 113.0  # GSA FY2027 standard CONUS lodging rate (GSA bulletin FTR 27-01)
STANDARD_MEALS = 68.0  # GSA FY2027 standard meals and incidentals rate
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
FARE_FLOOR, FARE_CEILING = 50.0, 3000.0  # a fitted fare stays within these


def write_csv(filename, header, rows):
    os.makedirs(os.path.dirname(filename) or ".", exist_ok=True)
    with open(filename, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")  # csv's default \r\n shows in git as trailing whitespace
        writer.writerow(header)
        writer.writerows(rows)


def read_csv_rows(filename):
    with open(filename, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def open_text(filename):
    if filename.endswith(".zip"):
        archive = zipfile.ZipFile(filename)
        names = [name for name in archive.namelist() if name.lower().endswith((".csv", ".txt"))]
        if len(names) != 1:
            raise ValueError("{}: expected one .csv inside, found {}".format(filename, names))
        return io.TextIOWrapper(archive.open(names[0]), encoding="utf-8", newline="")
    return open(filename, encoding="utf-8", newline="")


def catalog_airports(catalog):
    return sorted(set(hub.airport.upper() for hub in load_hub_catalog(catalog) if hub.airport))


def airport_km(airports, a, b):
    (lat_a, lon_a), (lat_b, lon_b) = airports[a], airports[b]
    return distance_km(lat_a, lon_a, lat_b, lon_b)


def load_airports(prices_folder):
    with open(os.path.join(prices_folder, "airports.json"), encoding="utf-8") as f:
        return {
            code: (entry["latitude"], entry["longitude"])
            for code, entry in json.load(f).items()
            if not code.startswith("_")
        }


COLUMN_NAMES = {
    "origin": ["origin"],
    "destination": ["dest", "destination"],
    "fare": ["mktfare", "market_fare", "marketfare"],
    "passengers": ["passengers", "pax"],
    "quarter": ["quarter"],
}


def find_columns(header, filename):
    lower = {name.strip().lower(): position for position, name in enumerate(header)}
    found = {}
    for key, options in COLUMN_NAMES.items():
        positions = [lower[name] for name in options if name in lower]
        if not positions:
            raise ValueError(
                "{}: no {} column (looked for {}); its columns are {}".format(
                    filename, key, ", ".join(options), ", ".join(header[:40])
                )
            )
        found[key] = positions[0]
    return found


def read_db1b(filenames, airports, fare_factor=1.0, min_fare=MIN_FARE, log=print):
    """Sums DB1B market fares at the given airports.

    Returns:
        {(origin, destination, quarter): [sum of fare x passengers, passengers]}.
    """
    totals = {}
    rows = used = 0
    for filename in filenames:
        with open_text(filename) as f:
            reader = csv.reader(f)
            columns = find_columns(next(reader), filename)
            for row in reader:
                rows += 1
                try:
                    origin, destination = (
                        row[columns["origin"]].strip().upper(),
                        row[columns["destination"]].strip().upper(),
                    )
                    if origin not in airports or destination not in airports or origin == destination:
                        continue
                    fare = float(row[columns["fare"]]) * fare_factor
                    passengers = float(row[columns["passengers"]])
                    quarter = int(float(row[columns["quarter"]]))
                except (ValueError, IndexError):
                    continue
                if fare < min_fare or passengers <= 0:
                    continue
                total = totals.setdefault((origin, destination, quarter), [0.0, 0.0])
                total[0] += fare * passengers
                total[1] += passengers
                used += 1
    log(
        "DB1B: {:,} rows read, {:,} at the catalog's airports and above ${:.0f}; {} pair-quarters".format(
            rows, used, min_fare, len(totals)
        )
    )
    return totals


def fit_distance_model(pair_fares, coordinates):
    """Fits log fare = a + b log km over the pairs with enough tickets; returns (a, b, r_squared, pairs used)."""
    x, y = [], []
    for (origin, destination), (fare, _) in pair_fares.items():
        km = airport_km(coordinates, origin, destination)
        if km > 50 and fare > 0:
            x.append(math.log(km))
            y.append(math.log(fare))
    if len(x) < 5:
        raise ValueError(
            "only {} pairs have enough tickets to fit a distance model; lower --min-tickets or give more DB1B files".format(
                len(x)
            )
        )
    b, a = numpy.polyfit(x, y, 1)
    predicted = a + b * numpy.array(x)
    residual = ((numpy.array(y) - predicted) ** 2).sum()
    total = ((numpy.array(y) - numpy.mean(y)) ** 2).sum()
    return float(a), float(b), float(1 - residual / total) if total > 0 else 0.0, len(x)


def build_airfares(
    db1b_files, prices_folder, catalog, home_airports=(), min_tickets=MIN_TICKETS, fare_factor=1.0, log=print
):
    coordinates = load_airports(prices_folder)
    wanted = sorted(set(catalog_airports(catalog)) | set(code.upper() for code in home_airports))
    unknown = [code for code in wanted if code not in coordinates]
    if unknown:
        raise ValueError(
            "no coordinates for airports {} in airports.json (add them, or run the airports step)".format(unknown)
        )
    totals = read_db1b(db1b_files, set(wanted), fare_factor, log=log)
    by_pair = {}
    for (origin, destination, _), (money, passengers) in totals.items():
        entry = by_pair.setdefault((origin, destination), [0.0, 0.0])
        entry[0] += money
        entry[1] += passengers
    enough = {
        pair: (money / passengers, passengers)
        for pair, (money, passengers) in by_pair.items()
        if passengers >= min_tickets
    }
    a, b, r_squared, fitted_on = fit_distance_model(enough, coordinates)
    log(
        "distance model from {} airport pairs: fare = {:.2f} x km^{:.2f} (R^2 {:.2f})".format(
            fitted_on, math.exp(a), b, r_squared
        )
    )
    rows = []
    for (origin, destination, quarter), (money, passengers) in sorted(totals.items()):
        if (origin, destination) in enough:
            rows.append(
                [origin, destination, quarter, round(money / passengers, 2), int(passengers), "BTS DB1B market fare"]
            )
    observed_pairs = len(enough)
    fitted_pairs = 0
    for origin in wanted:
        for destination in wanted:
            if origin == destination or (origin, destination) in enough:
                continue
            km = airport_km(coordinates, origin, destination)
            fare = min(max(math.exp(a + b * math.log(max(km, 50.0))), FARE_FLOOR), FARE_CEILING)
            rows.append(
                [
                    origin,
                    destination,
                    "",
                    round(fare, 2),
                    0,
                    "fitted: distance model from DB1B pairs (R2 {:.2f})".format(r_squared),
                ]
            )
            fitted_pairs += 1
    write_csv(
        os.path.join(prices_folder, "airfares.csv"),
        ["origin", "destination", "quarter", "fare_dollars", "tickets", "source"],
        rows,
    )
    log("airfares.csv: {} pairs from DB1B, {} fitted, {} rows".format(observed_pairs, fitted_pairs, len(rows)))
    return {"observed_pairs": observed_pairs, "fitted_pairs": fitted_pairs, "a": a, "b": b, "r_squared": r_squared}


def normalize_place(text):
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", text.lower().replace("saint", "st").replace("st.", "st")).split())


def gsa_rows(path):
    with open(path, encoding="utf-8") as f:
        values = json.load(f)
    if isinstance(values, dict):
        lists = [value for value in values.values() if isinstance(value, list)]
        values = lists[0] if lists else []
    return values


def find_area(rows, state, city, county):
    """The GSA row of a place in the state: its city's, else one whose county list ("King / Pierce") has its county."""
    in_state = [row for row in rows if (row.get("State") or row.get("ST") or "").upper() == state.upper()]
    wanted_city, wanted_county = normalize_place(city), normalize_place(county)
    for row in in_state:
        if normalize_place(row.get("City", "")) == wanted_city:
            return row
    for row in in_state:
        counties = [normalize_place(part) for part in (row.get("County") or "").split("/")]
        if wanted_county and wanted_county in counties:
            return row
    return None


def build_lodging(
    gsa_json,
    prices_folder,
    catalog,
    manual=None,
    fiscal_year="2027",
    standard_lodging=STANDARD_LODGING,
    standard_meals=STANDARD_MEALS,
    log=print,
):
    rows = gsa_rows(gsa_json)
    if not rows:
        raise ValueError("{}: no rate rows found in the GSA file".format(gsa_json))
    places = {row["hub_id"]: row for row in read_csv_rows(os.path.join(prices_folder, "hub_places.csv"))}
    hub_ids = [hub.id for hub in load_hub_catalog(catalog)]
    out, matched, standard = [], [], []
    for hub_id in hub_ids:
        place = places.get(hub_id)
        if place is None:
            continue
        area = find_area(rows, place["state"], place["city"], place.get("county", ""))
        if area is None:
            out.append([hub_id, "", standard_lodging, standard_meals, "GSA FY{} standard rate".format(fiscal_year)])
            standard.append(hub_id)
            continue
        meals = float(area.get("Meals", standard_meals))
        for month_number, month in enumerate(MONTHS, 1):
            out.append(
                [
                    hub_id,
                    month_number,
                    float(area[month]),
                    meals,
                    "GSA FY{} per diem, {} ({})".format(fiscal_year, area.get("City", ""), area.get("County", "")),
                ]
            )
        matched.append("{} -> {}".format(hub_id, area.get("City", "")))
    manual_hubs = set()
    if manual:
        manual_rows = read_csv_rows(manual)
        blank = [row["hub_id"] for row in manual_rows if not (row.get("lodging_dollars") or "").strip()]
        manual_rows = [row for row in manual_rows if (row.get("lodging_dollars") or "").strip()]
        if blank:
            log("manual rows with no lodging_dollars, left out: {}".format(", ".join(blank)))
        manual_hubs = set(row["hub_id"] for row in manual_rows)
        out = [row for row in out if row[0] not in manual_hubs]
        out += [
            [
                row["hub_id"],
                row.get("month", ""),
                float(row["lodging_dollars"]),
                float(row["meals_dollars"]),
                row.get("source") or "manual",
            ]
            for row in manual_rows
        ]
    missing = [hub for hub in hub_ids if hub not in places and hub not in manual_hubs]
    write_csv(
        os.path.join(prices_folder, "lodging.csv"),
        ["hub_id", "month", "lodging_dollars", "meals_dollars", "source"],
        out,
    )
    log(
        "lodging.csv: {} hubs with their own GSA area, {} at the standard rate, {} by hand; {} hubs with no lodging "
        "price (the profile's lodging_per_night is used): {}".format(
            len(matched),
            len(standard),
            len(manual_hubs),
            len(missing),
            ", ".join(missing[:12]) + (" ..." if len(missing) > 12 else ""),
        )
    )
    for line in matched:
        log("  area: " + line)
    return {"matched": matched, "standard": standard, "manual": sorted(manual_hubs), "missing": missing}


STATE_NAMES = {
    "AL": "ALABAMA",
    "AZ": "ARIZONA",
    "AR": "ARKANSAS",
    "CA": "CALIFORNIA",
    "CO": "COLORADO",
    "CT": "CONNECTICUT",
    "DE": "DELAWARE",
    "DC": "DISTRICT OF COLUMBIA",
    "FL": "FLORIDA",
    "GA": "GEORGIA",
    "ID": "IDAHO",
    "IL": "ILLINOIS",
    "IN": "INDIANA",
    "IA": "IOWA",
    "KS": "KANSAS",
    "KY": "KENTUCKY",
    "LA": "LOUISIANA",
    "ME": "MAINE",
    "MD": "MARYLAND",
    "MA": "MASSACHUSETTS",
    "MI": "MICHIGAN",
    "MN": "MINNESOTA",
    "MS": "MISSISSIPPI",
    "MO": "MISSOURI",
    "MT": "MONTANA",
    "NE": "NEBRASKA",
    "NV": "NEVADA",
    "NH": "NEW HAMPSHIRE",
    "NJ": "NEW JERSEY",
    "NM": "NEW MEXICO",
    "NY": "NEW YORK",
    "NC": "NORTH CAROLINA",
    "ND": "NORTH DAKOTA",
    "OH": "OHIO",
    "OK": "OKLAHOMA",
    "OR": "OREGON",
    "PA": "PENNSYLVANIA",
    "RI": "RHODE ISLAND",
    "SC": "SOUTH CAROLINA",
    "SD": "SOUTH DAKOTA",
    "TN": "TENNESSEE",
    "TX": "TEXAS",
    "UT": "UTAH",
    "VT": "VERMONT",
    "VA": "VIRGINIA",
    "WA": "WASHINGTON",
    "WV": "WEST VIRGINIA",
    "WI": "WISCONSIN",
    "WY": "WYOMING",
}


def read_dtmo(filename):
    """Reads a DTMO rate table (.xls or .xlsx).

    Returns:
        [{"area", "location", "county", "begin", "end", "lodging", "meals"}], with begin and end as (month, day) and
        meals the meal rate plus incidentals.
    """
    import pandas  # imported here so the other steps run without pandas

    table = pandas.read_excel(filename)
    table.columns = [str(column).strip() for column in table.columns]
    area = "State" if "State" in table.columns else "State/Country"
    needed = [area, "Location", "Season Begin", "Season End", "Lodging", "Local Meal Rate", "Local Incidental"]
    missing = [name for name in needed if name not in table.columns]
    if missing:
        raise ValueError("{}: no column {} (is it DTMO's per diem file?)".format(filename, ", ".join(missing)))

    def month_day(text):
        month, day = str(text).strip().split("/")[:2]
        return int(month), int(day)

    rows = []
    for record in table.to_dict("records"):
        if not isinstance(record[area], str) or not isinstance(record["Location"], str):
            continue
        rows.append(
            {
                "area": record[area].strip().upper(),
                "location": record["Location"].strip().upper(),
                "county": str(record.get("County", "") or "").strip().upper(),
                "begin": month_day(record["Season Begin"]),
                "end": month_day(record["Season End"]),
                "lodging": float(record["Lodging"]),
                "meals": float(record["Local Meal Rate"]) + float(record["Local Incidental"] or 0),
            }
        )
    return rows


def dtmo_name(text):
    """A place name as DTMO spells it: upper case, with "ST." as "SAINT" and "STE." as "SAINTE"."""
    return re.sub(r"\bSTE\.\s*", "SAINTE ", re.sub(r"\bST\.\s*", "SAINT ", text.strip().upper()))


def dtmo_counties(county):
    """The ways DTMO's county column may write a county from hub_places.csv (eBird's name).

    "<X> COUNTY" comes first, then a Louisiana "<X> PARISH", and a Virginia independent city ("Richmond City") as
    "RICHMOND (CITY)".
    """
    county = county.strip().upper()
    out = [county + " COUNTY", county + " PARISH", county]
    if county.endswith(" CITY"):
        out.append(county[: -len(" CITY")] + " (CITY)")
    return out


def monthly_rates(rows):
    """A locality's rate in each month, from its season holding the 15th.

    Returns:
        [(lodging, meals)] for months 1-12, or None if a month falls in no season.
    """
    out = []
    for month in range(1, 13):
        day = (month, 15)
        inside = [row for row in rows if (row["begin"] <= day <= row["end"]) if row["begin"] <= row["end"]] + [
            row for row in rows if row["begin"] > row["end"] and (day >= row["begin"] or day <= row["end"])
        ]
        if not inside:
            return None
        out.append((inside[0]["lodging"], inside[0]["meals"]))
    return out


def dtmo_rows_of_place(conus, place):
    """The DTMO CONUS rows of a hub_places.csv row (state, city, county), and the name they go by.

    These are the city's rows (in its county, if DTMO lists the name in more than one), else the first locality of
    the county; ([], None) if neither is listed.
    """
    state = STATE_NAMES[place["state"].strip().upper()]
    in_state = [row for row in conus if row["area"] == state]
    city = [row for row in in_state if row["location"] in (place["city"].strip().upper(), dtmo_name(place["city"]))]
    counties = dtmo_counties(place.get("county", ""))
    county = counties[0]
    if len(set(row["county"] for row in city)) > 1:
        city = [row for row in city if row["county"] in counties] or city
        city = [row for row in city if row["county"] == city[0]["county"]]
    chosen, name = city, "{} ({})".format(place["city"].upper(), city[0]["county"] if city else "")
    if not chosen:
        chosen = [row for row in in_state if row["county"] in counties]
        county = chosen[0]["county"] if chosen else county
        first = chosen[0]["location"] if chosen else None
        chosen = [row for row in chosen if row["location"] == first]
        name = "{} ({}, for {})".format(first, county, place["city"].upper())
    return (chosen, name) if chosen else ([], None)


def is_standard(rows):
    """Whether the rows are at the standard CONUS rate all year (DTMO lists standard counties too, at $113 and $68)."""
    return all(row["lodging"] <= STANDARD_LODGING and row["meals"] <= STANDARD_MEALS for row in rows)


def build_lodging_dtmo(conus_file, oconus_file, prices_folder, catalog, manual=None, log=print):
    """Writes lodging.csv from DTMO's two files (lodging-dtmo in the module docstring)."""
    conus = read_dtmo(conus_file)
    oconus = read_dtmo(oconus_file)
    standard = [row for row in conus if row["location"] == "STANDARD CONUS RATE"]
    places = {row["hub_id"]: row for row in read_csv_rows(os.path.join(prices_folder, "hub_places.csv"))}
    abroad = {row["hub_id"]: row for row in read_csv_rows(os.path.join(prices_folder, "hub_places_oconus.csv"))}
    out, found, at_standard, missing = [], [], [], []
    for hub in load_hub_catalog(catalog):
        if hub.id in places:
            chosen, name = dtmo_rows_of_place(conus, places[hub.id])
            if not chosen:
                chosen, name = standard, "STANDARD CONUS RATE"
                at_standard.append(hub.id)
            source = "DTMO {} CONUS per diem, {}".format(os.path.basename(conus_file), name)
        elif hub.id in abroad:
            place = abroad[hub.id]
            chosen = [
                row
                for row in oconus
                if row["area"] == place["area"].strip().upper() and row["location"] == place["location"].strip().upper()
            ]
            if not chosen:
                raise ValueError(
                    "hub_places_oconus.csv: {} names {} / {}, which is not in {}".format(
                        hub.id, place["area"], place["location"], oconus_file
                    )
                )
            source = "DTMO {} OCONUS per diem, {} {}".format(
                os.path.basename(oconus_file), place["area"], place["location"]
            )
        else:
            missing.append(hub.id)
            continue
        months = monthly_rates(chosen)
        if months is None:
            raise ValueError("{}: the seasons of {} leave a month out".format(hub.id, source))
        for number, (lodging, meals) in enumerate(months, 1):
            out.append([hub.id, number, lodging, meals, source])
        found.append("{} -> {}".format(hub.id, source.split(" per diem, ")[1]))
    manual_hubs = set()
    if manual:
        manual_rows = [row for row in read_csv_rows(manual) if (row.get("lodging_dollars") or "").strip()]
        manual_hubs = set(row["hub_id"] for row in manual_rows)
        out = [row for row in out if row[0] not in manual_hubs]
        out += [
            [
                row["hub_id"],
                row.get("month", ""),
                float(row["lodging_dollars"]),
                float(row["meals_dollars"]),
                row.get("source") or "manual",
            ]
            for row in manual_rows
        ]
        missing = [hub for hub in missing if hub not in manual_hubs]
    write_csv(
        os.path.join(prices_folder, "lodging.csv"),
        ["hub_id", "month", "lodging_dollars", "meals_dollars", "source"],
        out,
    )
    log(
        "lodging.csv: {} hubs from DTMO ({} at the standard rate), {} by hand; no lodging price (the profile's numbers): {}".format(
            len(found), len(at_standard), len(manual_hubs), ", ".join(missing) or "none"
        )
    )
    for line in found:
        log("  " + line)
    return {"found": found, "standard": at_standard, "manual": sorted(manual_hubs), "missing": missing}


def update_airports(ourairports_csv, prices_folder, catalog, log=print, moved_km=5.0):
    wanted = catalog_airports(catalog)
    found = {}
    rank = {"large_airport": 3, "medium_airport": 2, "small_airport": 1}
    with open(ourairports_csv, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            code = (row.get("iata_code") or "").strip().upper()
            if code in wanted:
                score = (rank.get(row.get("type", ""), 0), row.get("scheduled_service") == "yes")
                if code not in found or score > found[code][0]:
                    found[code] = (score, float(row["latitude_deg"]), float(row["longitude_deg"]), row.get("name", ""))
    path = os.path.join(prices_folder, "airports.json")
    with open(path, encoding="utf-8") as f:
        existing = json.load(f)
    moved, missing = [], [code for code in wanted if code not in found]
    for code, (_, latitude, longitude, name) in found.items():
        old = existing.get(code)
        if old is not None:
            km = distance_km(old["latitude"], old["longitude"], latitude, longitude)
            if km > moved_km:
                moved.append((code, round(km, 1)))
        existing[code] = {"name": name, "latitude": round(latitude, 4), "longitude": round(longitude, 4)}
    existing["_about"] = (
        "Airport locations (degrees) from OurAirports (ourairports.com/data, public domain); used to price flights "
        "airport to airport and the drive between an airport and its hub."
    )
    with open(path, "w", encoding="utf-8") as f:
        json.dump(existing, f, indent=1)
        f.write("\n")
    log(
        "airports.json: {} updated from OurAirports; {} moved more than {:.0f} km: {}; not found: {}".format(
            len(found), len(moved), moved_km, moved or "none", missing or "none"
        )
    )
    return {"updated": sorted(found), "moved": moved, "missing": missing}


# Codes mistyped on the 2025 survey pages: (city as printed, code as printed) -> the airport's code.
FIXED_CODES = {
    ("Reno", "RNE"): "RNO",
    ("Madison", "MAD"): "MSN",
    ("Omaha", "OMH"): "OMA",
    ("Detroit", "DTWQ"): "DTW",
    ("Das Moines", "DSN"): "DSM",
    ("Palm Beach", "TBI"): "PBI",
    ("Long Beach", "LGP"): "LGB",
    ("Washington", "ISD"): "IAD",
}
SURVEY_TITLE = re.compile(r"Rates in the USA - (Winter|Spring|Summer|Fall) (\d{4})")
SURVEY_PLACE = re.compile(r"^(.+?)\s*\(([A-Za-z]{3,4})\)\s*$")
SURVEY_PRICE = re.compile(r"^\$\s*(\d+(?:\.\d+)?)\s*$")


def read_rental_survey(text, filename="survey"):
    """Reads one survey page's text into (season, year, [(city, code, dollars)]).

    Each "City (CODE)" line followed by a "$NN" line is one airport.
    """
    title = SURVEY_TITLE.search(text)
    if title is None:
        raise ValueError(
            "{}: no title 'A Comparison of Car Rental Rates in the USA - <Season> <year>'".format(filename)
        )
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    rows = []
    for number, line in enumerate(lines[:-1]):
        place, price = SURVEY_PLACE.match(line), SURVEY_PRICE.match(lines[number + 1])
        if place and price:
            city, code = place.group(1).strip(), place.group(2).upper()
            rows.append((city, FIXED_CODES.get((city, code), code), float(price.group(1))))
    if not rows:
        raise ValueError("{}: no 'City (CODE)' and '$price' lines found".format(filename))
    return title.group(1).lower(), int(title.group(2)), rows


def us_airport_codes(ourairports_csv):
    """The IATA codes of US airports in OurAirports, plus the 3-letter codes in their keywords.

    A renamed airport keeps its old code in the keywords (Palm Beach's PBI, now DJT).
    """
    codes = set()
    with open(ourairports_csv, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            if row.get("iso_country") not in ("US", "PR"):
                continue
            if row.get("iata_code"):
                codes.add(row["iata_code"].strip().upper())
            for word in (row.get("keywords") or "").split(","):
                if re.fullmatch(r"[A-Z]{3}", word.strip()):
                    codes.add(word.strip())
    return codes


def build_rental(survey_files, prices_folder, catalog, ourairports=None, log=print):
    """Writes rental.csv from the survey pages (rental in the module docstring)."""
    known = us_airport_codes(ourairports) if ourairports else None
    out, seasons, covered = [], {}, {}
    for filename in survey_files:
        with open(filename, encoding="utf-8") as f:
            season, year, rows = read_rental_survey(f.read(), filename)
        if season in seasons:
            raise ValueError("{}: a second {} survey (the first was {})".format(filename, season, seasons[season]))
        seasons[season] = filename
        codes = [code for city, code, dollars in rows]
        doubled = sorted(set(code for code in codes if codes.count(code) > 1))
        if doubled:
            raise ValueError("{}: an airport listed twice: {}".format(filename, ", ".join(doubled)))
        if known is not None:
            unknown = ["{} ({})".format(city, code) for city, code, dollars in rows if code not in known]
            if unknown:
                raise ValueError(
                    "{}: not US airports in OurAirports (a typo? add it to FIXED_CODES): {}".format(
                        filename, ", ".join(unknown)
                    )
                )
        label = "Cheapcarrental.com survey, {} {} (cheapest car at the airport, taxes and fees)".format(season, year)
        as_of = "{} {}".format(season, year) + (" / {}".format(year + 1) if season == "winter" else "")
        for _, code, dollars in rows:
            out.append([code, season, dollars, label, as_of])
        mean = sum(dollars for city, code, dollars in rows) / len(rows)
        out.append(["US", season, round(mean, 2), label + ", mean of its {} airports".format(len(rows)), as_of])
        covered[season] = set(codes)
        log("{} {}: {} airports, mean ${:.2f} a day".format(season, year, len(rows), mean))
    missing = [season for season in SEASON_MONTHS if season not in seasons]
    hub_airports = sorted(set(hub.airport for hub in load_hub_catalog(catalog) if hub.airport))
    in_every = [code for code in hub_airports if all(code in covered[season] for season in seasons)]
    write_csv(
        os.path.join(prices_folder, "rental.csv"), ["airport", "season", "dollars_per_day", "source", "as_of"], out
    )
    log(
        "rental.csv: {} rows; hub airports in every survey: {} of {} (the others get the US mean)".format(
            len(out), len(in_every), len(hub_airports)
        )
    )
    if missing:
        log("no survey for: {} (the profile's rental_car_per_day is used then)".format(", ".join(missing)))
    return {"rows": len(out), "seasons": sorted(seasons), "hub_airports_covered": in_every, "missing_seasons": missing}


QUOTE_SOURCE = "hand quotes"
SURVEY_FILE = "rental_survey.csv"
RENTAL_HEADER = ["airport", "season", "dollars_per_day", "source", "as_of"]


def read_rental_quotes(filename):
    """Reads rental_quotes.csv: ({airport: {season: dollars a day}} of the quotes, the same for calibration rows)."""
    quotes, calibration = {}, {}
    for row in read_csv_rows(filename):
        code = row["airport"].strip().upper()
        days = {}
        for season in SEASON_MONTHS:
            usd, shown = row.get(season + "_total_usd", "").strip(), row.get(season + "_total_shown", "").strip()
            if shown and not usd:
                raise ValueError(
                    "{}: {} {} is in {} only; enter it in US dollars ({}_total_usd)".format(
                        filename, code, season, row.get("currency_shown") or "another currency", season
                    )
                )
            if usd:
                days[season] = float(usd) / 7.0
        if days:
            (calibration if row.get("why", "").upper().startswith("CALIBRATION") else quotes)[code] = days
    return quotes, calibration


def build_rental_quotes(quotes_file, prices_folder, catalog, log=print):
    """Merges hand quotes for the airports the surveys skip into rental.csv, every airport on a week's basis.

    The planner's rentals last days to weeks, so every price is a week's rental per day. A quote is the 7-day total
    of the cheapest car (Kayak); a survey number is the cheapest car's daily rate, which a week's rental undercuts. The
    calibration rows (survey airports quoted the same way) give, per season, the median of quote / survey, and every
    survey number is multiplied by it. Quotes are used as they are (total / 7), a calibration airport's too for the
    seasons quoted. A season with no calibration quote gets the mean of the other seasons' ratios, and a quoted
    airport's unquoted season the mean of its quoted seasons. A "CA" row per season, the mean of the Canadian quotes,
    prices a Canadian airport with no quote. The surveys' own numbers are kept in rental_survey.csv (made from
    rental.csv on the first run) and rental.csv is rebuilt from it, so running this again gives the same file.
    """
    path, survey_path = os.path.join(prices_folder, "rental.csv"), os.path.join(prices_folder, SURVEY_FILE)
    if not os.path.exists(survey_path):
        rows = [row for row in read_csv_rows(path) if not row["source"].startswith(QUOTE_SOURCE)]
        write_csv(survey_path, RENTAL_HEADER, [[row[column] for column in RENTAL_HEADER] for row in rows])
        log("{}: the surveys' own rows, kept ({} rows)".format(SURVEY_FILE, len(rows)))
    survey_rows = read_csv_rows(survey_path)
    survey = {(row["airport"], row["season"]): float(row["dollars_per_day"]) for row in survey_rows}
    quotes, calibration = read_rental_quotes(quotes_file)
    ratios = {}
    for season in SEASON_MONTHS:
        pairs = [
            days[season] / survey[(code, season)]
            for code, days in calibration.items()
            if season in days and (code, season) in survey
        ]
        if pairs:
            ratios[season] = float(numpy.median(pairs))
            log(
                "{}: quote / survey at {} calibration airports, median {:.2f} (range {:.2f}-{:.2f})".format(
                    season, len(pairs), ratios[season], min(pairs), max(pairs)
                )
            )
    if not ratios:
        raise ValueError("{}: no calibration airport has both a quote and a survey price".format(quotes_file))
    for season in SEASON_MONTHS:
        ratios.setdefault(season, float(numpy.mean(list(ratios.values()))))
    hubs = load_hub_catalog(catalog)
    country_of = {hub.airport.upper(): hub.region.split("-")[0] for hub in hubs if hub.airport and hub.region}
    replaced = sorted(code for code in quotes if any(row["airport"] == code for row in survey_rows))
    label = "{} ({}): a 7-day total / 7".format(QUOTE_SOURCE, os.path.basename(quotes_file))
    out = []
    for row in survey_rows:
        code, season = row["airport"], row["season"]
        if code in quotes or code == "CA":
            continue
        if season in calibration.get(code, {}):  # a calibration airport's own quote, not the survey scaled
            out.append(
                [code, season, round(calibration[code][season], 2), label + " (a calibration airport)", "2026-11"]
            )
        else:
            out.append(
                [
                    code,
                    season,
                    round(float(row["dollars_per_day"]) * ratios[season], 2),
                    "{} x {:.2f} (a week's rental against the survey's day, the {} calibration ratio)".format(
                        row["source"], ratios[season], season
                    ),
                    row["as_of"],
                ]
            )
    canada = {season: [] for season in SEASON_MONTHS}
    for code in sorted(quotes):
        days = quotes[code]
        for season in SEASON_MONTHS:
            if season in days:
                dollars, note = days[season], label
            else:
                dollars = float(numpy.mean(list(days.values())))
                note = label + "; this season not quoted: the mean of " + " and ".join(sorted(days))
            out.append([code, season, round(dollars, 2), note, "2026-11"])
            if country_of.get(code) == "CA":
                canada[season].append(dollars)
    for season, values in canada.items():
        if values:
            out.append(
                [
                    "CA",
                    season,
                    round(float(numpy.mean(values)), 2),
                    "{}, mean of {} Canadian airports".format(label, len(values)),
                    "2026-11",
                ]
            )
    write_csv(path, RENTAL_HEADER, out)
    log(
        "rental.csv: {} airports from quotes ({}), the survey's scaled to a week, {} rows in all{}".format(
            len(quotes),
            " ".join(sorted(quotes)),
            len(out),
            "; quotes replaced the survey at " + " ".join(replaced) if replaced else "",
        )
    )
    return {"ratios": ratios, "airports": sorted(quotes), "rows": len(out)}


def check_gas(csv_file, prices_folder, catalog, log=print):
    rows = read_csv_rows(csv_file)
    out = []
    for row in rows:
        try:
            price = float(row["dollars_per_gallon"])
        except (KeyError, ValueError) as error:
            raise ValueError("{}: bad dollars_per_gallon in {}".format(csv_file, row)) from error
        if not 1.0 <= price <= 12.0:
            raise ValueError("{}: ${} a gallon for {} is not plausible".format(csv_file, price, row.get("region")))
        out.append([row["region"].strip(), price, row.get("source") or "user", row.get("as_of", "")])
    regions = {row[0] for row in out}
    hub_regions = sorted(set(hub.region for hub in load_hub_catalog(catalog) if hub.region))
    without = [region for region in hub_regions if region not in regions and region.split("-")[0] not in regions]
    write_csv(os.path.join(prices_folder, "gas.csv"), ["region", "dollars_per_gallon", "source", "as_of"], out)
    log(
        "gas.csv: {} regions; hub regions with no price (the baseline ${:.2f} is used): {}".format(
            len(out), 3.80, ", ".join(without) if without else "none"
        )
    )
    return {"regions": len(out), "without_price": without}


def main(arguments=None):
    parser = argparse.ArgumentParser(description="Build the price tables from public data (see the top of this file)")
    parser.add_argument("--prices-folder", default=DEFAULT_PRICES_FOLDER)
    parser.add_argument("--catalog", default=DEFAULT_CATALOG)
    steps = parser.add_subparsers(dest="step", required=True)
    airfares = steps.add_parser("airfares")
    airfares.add_argument("--db1b", nargs="+", required=True, help="DB1B market files (.csv or .zip)")
    airfares.add_argument("--home-airports", default="", help="more airports to price from, e.g. SFO,SJC,OAK")
    airfares.add_argument("--min-tickets", type=int, default=MIN_TICKETS)
    airfares.add_argument("--fare-factor", type=float, default=1.0)
    lodging = steps.add_parser("lodging")
    lodging.add_argument("--gsa-json", required=True)
    lodging.add_argument(
        "--manual", help="a CSV: hub_id, month (empty = all year), lodging_dollars, meals_dollars, source"
    )
    lodging.add_argument("--fiscal-year", default="2027")
    airports = steps.add_parser("airports")
    airports.add_argument("--ourairports", required=True)
    gas = steps.add_parser("gas")
    gas.add_argument("--csv", required=True)
    dtmo = steps.add_parser("lodging-dtmo")
    dtmo.add_argument("--conus", required=True, help="DTMO's CONUS per diem file of a fiscal year (.xls)")
    dtmo.add_argument("--oconus", required=True, help="DTMO's OCONUS per diem file of a month (.xls)")
    dtmo.add_argument(
        "--manual", help="a CSV: hub_id, month (empty = all year), lodging_dollars, meals_dollars, source"
    )
    rental = steps.add_parser("rental")
    rental.add_argument("--surveys", nargs="+", required=True, help="each survey page's text, one file per season")
    rental.add_argument("--ourairports", help="OurAirports' airports.csv, to check every code is a US airport")
    rental_quotes = steps.add_parser("rental-quotes")
    rental_quotes.add_argument("--quotes", required=True, help="pipeline/quotes/rental_quotes.csv, filled in")
    args = parser.parse_args(arguments)
    if args.step == "airfares":
        build_airfares(
            args.db1b,
            args.prices_folder,
            args.catalog,
            [c for c in args.home_airports.split(",") if c],
            args.min_tickets,
            args.fare_factor,
        )
    elif args.step == "lodging":
        build_lodging(args.gsa_json, args.prices_folder, args.catalog, args.manual, args.fiscal_year)
    elif args.step == "airports":
        update_airports(args.ourairports, args.prices_folder, args.catalog)
    elif args.step == "lodging-dtmo":
        build_lodging_dtmo(args.conus, args.oconus, args.prices_folder, args.catalog, args.manual)
    elif args.step == "rental":
        build_rental(args.surveys, args.prices_folder, args.catalog, args.ourairports)
    elif args.step == "rental-quotes":
        build_rental_quotes(args.quotes, args.prices_folder, args.catalog)
    else:
        check_gas(args.csv, args.prices_folder, args.catalog)
    return 0


if __name__ == "__main__":
    sys.exit(main())
