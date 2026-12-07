"""Price tables: what a Big Year costs, by place (report Sec. 3.2).

A profile's "prices" setting names a folder ("default" for `bigbird/continental/prices/`, whose README gives the
sources: DB1B airfares, EIA gas, rental car surveys, GSA per diem, ferry and tour fees). Where a table has no entry the
planner falls back to the single assumed price for just that number; a profile with no "prices" setting uses none of
this. Every file is optional:

    airports.json     {"SFO": {"name", "latitude", "longitude"}, ...}, so a flight goes airport to airport
    airfares.csv      origin, destination, quarter, fare_dollars, tickets, source: one-way fares, a pair's rows
                      averaged by tickets
    lodging.csv       hub_id, month (1-12, or 0 or empty for all year), lodging_dollars, meals_dollars, source
    gas.csv           region (e.g. US-CA; "US" for the country), dollars_per_gallon, source, as_of
    rental.csv        airport (or a country), season (SEASON_MONTHS), dollars_per_day, source, as_of
    access_costs.csv  hub_id, dollars, note: tours and ferries, in place of the catalog's access_cost_dollars

A fare is the average paid, not a price you can book, and lodging is the per diem ceiling, not a hotel's rate; a
profile's price_scale checks how much a result depends on them.
"""

import csv
import json
import math
import os

DEFAULT_PRICES_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "prices")

# The seasons of rental.csv. A winter is December and the January and February after it.
SEASON_MONTHS = {"winter": (12, 1, 2), "spring": (3, 4, 5), "summer": (6, 7, 8), "fall": (9, 10, 11)}
SEASON_OF_MONTH = {month: season for season, months in SEASON_MONTHS.items() for month in months}

# With price tables a car costs its gas only, with no wear; the all-in cost per km of TRAVEL_MODES is used only without
# them. BASELINE_GAS_PRICE is the price where the table has no entry for a place.
BASELINE_GAS_PRICE = 3.80  # dollars per US gallon (about the US average of Nov 2026, EIA weekly: $3.81)
BASELINE_MPG = 28.0
KM_PER_MILE = 1.609344


def fuel_dollars_per_km(price_per_gallon, miles_per_gallon):
    return price_per_gallon / (miles_per_gallon * KM_PER_MILE)


def local_car_dollars_per_km(prices, region, miles_per_gallon):
    """A car's gas per km on a hub's outings, at the region's price (else the baseline) and the given mpg."""
    return fuel_dollars_per_km(prices.gas_price(region) or BASELINE_GAS_PRICE, miles_per_gallon)


def read_rows(filename):
    with open(filename, encoding="utf-8", newline="") as f:
        return [
            {key.strip(): (value or "").strip() for key, value in row.items() if key is not None}
            for row in csv.DictReader(f)
        ]


def number(row, key, filename, minimum=0.0):
    try:
        value = float(row[key])
    except (KeyError, ValueError):
        raise ValueError("{}: '{}' is not a number in {}".format(filename, row.get(key), row)) from None
    if not math.isfinite(value) or value < minimum:
        raise ValueError("{}: {} must be at least {} in {}".format(filename, key, minimum, row))
    return value


class Prices:
    """The price tables of one folder."""

    def __init__(self, folder=None):
        self.folder = folder
        self.airports = {}  # IATA code -> (latitude, longitude)
        self.fares = {}  # (origin, destination) -> dollars, ticket-weighted over quarters
        self.lodging_by_hub = {}  # hub id -> (lodging, meals), the mean of its months
        self.lodging_months = {}  # hub id -> {month (1-12; 0: all year): (lodging, meals)}
        self.gas = {}  # region -> dollars per gallon
        self.access = {}  # hub id -> dollars
        self.rentals = {}  # (airport or country, season) -> dollars a day
        self.sources = {}  # what was read: file -> sources and dates named in it

    @classmethod
    def load(cls, folder):
        """Read a prices folder. Missing files are fine; a bad file is an error that names it."""
        prices = cls(folder)
        if not os.path.isdir(folder):
            raise ValueError("prices folder '{}' does not exist".format(folder))
        path = os.path.join(folder, "airports.json")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                for code, entry in json.load(f).items():
                    if code.startswith("_"):
                        continue
                    prices.airports[code.upper()] = (float(entry["latitude"]), float(entry["longitude"]))
            prices.sources["airports.json"] = [str(len(prices.airports)) + " airports"]
        path = os.path.join(folder, "airfares.csv")
        if os.path.exists(path):
            sums = {}
            for row in read_rows(path):
                key = (row["origin"].upper(), row["destination"].upper())
                fare = number(row, "fare_dollars", path)
                tickets = number(row, "tickets", path, 0.0) if row.get("tickets") else 1.0
                total = sums.setdefault(key, [0.0, 0.0])
                total[0] += fare * max(tickets, 1e-9)
                total[1] += max(tickets, 1e-9)
            prices.fares = {key: total[0] / total[1] for key, total in sums.items()}
            prices.sources["airfares.csv"] = sorted(set(row.get("source", "") for row in read_rows(path)))
        path = os.path.join(folder, "lodging.csv")
        if os.path.exists(path):
            months = {}
            for row in read_rows(path):
                rate = (number(row, "lodging_dollars", path), number(row, "meals_dollars", path))
                months.setdefault(row["hub_id"], []).append(rate)
                month = int(number(row, "month", path)) if row.get("month") else 0
                if not 0 <= month <= 12:
                    raise ValueError("{}: month {} is not 1-12 (or empty for all year) in {}".format(path, month, row))
                prices.lodging_months.setdefault(row["hub_id"], {})[month] = rate
            prices.lodging_by_hub = {
                hub: (sum(m[0] for m in rows) / len(rows), sum(m[1] for m in rows) / len(rows))
                for hub, rows in months.items()
            }
            prices.sources["lodging.csv"] = sorted(set(row.get("source", "") for row in read_rows(path)))
        path = os.path.join(folder, "gas.csv")
        if os.path.exists(path):
            for row in read_rows(path):
                prices.gas[row["region"]] = number(row, "dollars_per_gallon", path, 0.01)
            prices.sources["gas.csv"] = sorted(
                set("{} ({})".format(row.get("source", ""), row.get("as_of", "")) for row in read_rows(path))
            )
        path = os.path.join(folder, "rental.csv")
        if os.path.exists(path):
            for row in read_rows(path):
                season = row.get("season", "").lower()
                if season not in SEASON_MONTHS:
                    raise ValueError(
                        "{}: season '{}' is not one of {} in {}".format(
                            path, row.get("season"), list(SEASON_MONTHS), row
                        )
                    )
                prices.rentals[(row["airport"].upper(), season)] = number(row, "dollars_per_day", path, 0.01)
            prices.sources["rental.csv"] = sorted(
                set("{} ({})".format(row.get("source", ""), row.get("as_of", "")) for row in read_rows(path))
            )
        path = os.path.join(folder, "access_costs.csv")
        if os.path.exists(path):
            for row in read_rows(path):
                prices.access[row["hub_id"]] = number(row, "dollars", path)
            prices.sources["access_costs.csv"] = [str(len(prices.access)) + " hubs"]
        return prices

    def has_airports(self):
        return len(self.airports) > 0

    def airport(self, code):
        return self.airports.get(code.upper()) if code else None

    def fare(self, origin, destination):
        """A one-way fare, or None: the pair as listed, else the other way round (fares are close to symmetric)."""
        if not origin or not destination:
            return None
        key = (origin.upper(), destination.upper())
        if key in self.fares:
            return self.fares[key]
        return self.fares.get((key[1], key[0]))

    def lodging(self, hub_id, month=None):
        """(lodging, meals) a night, or None.

        In a month (1-12), the month's row, else the all-year row, else the mean of the hub's rows; with no month, the
        mean.
        """
        if month is not None and hub_id in self.lodging_months:
            listed = self.lodging_months[hub_id]
            if month in listed:
                return listed[month]
            if 0 in listed:
                return listed[0]
        return self.lodging_by_hub.get(hub_id)

    def gas_price(self, region):
        """Dollars per gallon for a region such as "US-CA": the region's, else the country's, else None."""
        if region in self.gas:
            return self.gas[region]
        if region and "-" in region:
            return self.gas.get(region.split("-")[0])
        return None

    def rental(self, airport, month, country=None):
        """A rental car's day picked up at an airport in a month: the airport's, else the country's, else None."""
        season = SEASON_OF_MONTH[month]
        if airport and (airport.upper(), season) in self.rentals:
            return self.rentals[(airport.upper(), season)]
        return self.rentals.get((country, season)) if country else None

    def access_cost(self, hub_id):
        return self.access.get(hub_id)

    def describe(self):
        """What was read, for the footers of the screens."""
        return {
            "folder": self.folder,
            "airports": len(self.airports),
            "fares": len(self.fares),
            "hubs_with_lodging": len(self.lodging_by_hub),
            "gas_regions": len(self.gas),
            "rental_airports": len(set(airport for airport, season in self.rentals)),
            "sources": self.sources,
        }


def load_prices(setting):
    """The prices a profile's "prices" setting asks for: None, "default", or a folder."""
    if setting is None:
        return None
    return Prices.load(DEFAULT_PRICES_FOLDER if setting == "default" else setting)
