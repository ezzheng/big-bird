"""Hubs, the continental planner's places, and the travel between them (report Sec. 2.1 and 3.2).

The catalog (aba_hubs.json, next to this file) lists the 366 hubs of the ABA Area. A hotspot belongs to the nearest
hub base within the catalog's radius_km (150 km), so hubs never share a hotspot; a hotspot near no base is not planned
for. Inside a hub the regional planner plans day outings from the hub's base as it does from home.

Locations are the hubs, numbered as in the catalog, and the birder's home (the last number). A leg goes from one
location to another by one mode:

- car, bike: road km and hours from saved openrouteservice times between the bases, else ROAD_DISTANCE_FACTOR (1.3)
  times the straight line at the mode's intercity speed, marked estimated. Impossible to or from a fly_only hub.
- boat: only between an island hub and its gateway (the catalog's boat_from and boat_hours), with no money; the fare is
  the island's access cost. Any other leg to or from the island is the leg to or from its gateway plus the boat
  (`boat_leg`), and a car parked at the gateway counts as with the birder on the island (`same_car_place`).
- plane: great-circle km at an assumed fare model, or with price tables (prices.py) airport to airport at the table's
  fare plus the drive between each base and its airport. Two hubs that share an airport have no flight between them.

With price tables a car costs its gas only, at the two ends' regions' average price and the profile's miles per
gallon. Every price is multiplied by the profile's price_scale.

Each car situation has its own choice of mode (`choices`). With the own car (OWN_CAR) a leg home is driven when it
can be, since a flight would leave the car away; a rental (RENTAL) is never driven home; with no car (NO_CAR, a bike
birder who flew) there is no car leg. ANY_CAR applies no car rule. A leg of at most SHORT_LEG_HOURS takes no travel
day; otherwise ceil(hours / the mode's travel hours per day). Where the profile allows several modes, a leg takes the
one with the least money + value_of_a_day_dollars x travel days, or with no money limit the fewest travel days. On car
or bike legs of a day or more, each travel day's midpoint is matched to the nearest hub base within its radius, and
that hub gets a corridor outing that day (model.py).
"""

import json
import math
import os

import numpy

from bigbird.continental.prices import BASELINE_GAS_PRICE, fuel_dollars_per_km
from bigbird.inputs import (
    ROAD_DISTANCE_FACTOR,
    TRAVEL_MODES,
    distance_km,
    distance_km_between_all,
    home_location_id,
    leg_arrays,
    load_travel_matrix,
)

DEFAULT_CATALOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "aba_hubs.json")

# The modes between hubs (assumed values; the car's and bike's cost per km are bigbird/inputs.py's).
CONTINENTAL_MODES = {
    "car": {
        "cost_per_km": TRAVEL_MODES["car"]["cost_per_km"],
        "intercity_speed_kmh": 80.0,
        "travel_hours_per_day": 10.0,
        "ground": True,
    },
    "bike": {
        "cost_per_km": TRAVEL_MODES["bike"]["cost_per_km"],
        "intercity_speed_kmh": 15.0,
        "travel_hours_per_day": 7.0,
        "ground": True,
    },
    "plane": {
        "base_fare": 120.0,
        "fare_per_km": 0.10,
        "speed_kmh": 750.0,
        "overhead_hours": 3.5,
        "travel_hours_per_day": 14.0,
        "ground": False,
    },
    "boat": {"travel_hours_per_day": 10.0, "ground": False},  # island to gateway only; not a profile mode
}
SHORT_LEG_HOURS = 2.0  # a leg this short takes no travel day (a design choice)
ANY_CAR, OWN_CAR, RENTAL, NO_CAR = "any", "own car", "rental", "no car"  # the car situations a leg's mode depends on
# A hotspot's farthest base, for a catalog without radius_km. aba_hubs.json sets 150 km (report Sec. 2.1).
FALLBACK_RADIUS_KM = 120.0
HUB_TRAVEL_FOLDER = "hub_travel"  # inside a continental model folder: saved road times between hub bases


class Hub:
    """One hub of the catalog."""

    def __init__(self, values, radius_km):
        self.id = values["id"]
        self.name = values["name"]
        self.latitude = float(values["latitude"])
        self.longitude = float(values["longitude"])
        self.airport = values.get("airport")
        self.region = values.get("region")
        self.fly_only = bool(values.get("fly_only", False))
        self.access_cost_dollars = float(values.get("access_cost_dollars", 0.0))
        self.radius_km = float(values.get("radius_km", radius_km))
        self.boat_from = values.get("boat_from")  # the gateway hub's id, if reached by boat
        self.boat_hours = float(values["boat_hours"]) if self.boat_from else None
        # This hub's own checklist minimum and hotspot cap for build_hub_tables.py --design popular (None: the build's).
        self.min_checklists = values.get("min_checklists")
        self.max_hotspots = values.get("max_hotspots")

    def location_id(self):
        return "hub:" + self.id


def load_hub_catalog(filename=DEFAULT_CATALOG):
    """Read a hub catalog as a list of Hub."""
    with open(filename, encoding="utf-8") as f:
        values = json.load(f)
    hubs = [Hub(hub, values.get("radius_km", FALLBACK_RADIUS_KM)) for hub in values["hubs"]]
    ids = [hub.id for hub in hubs]
    if len(set(ids)) != len(ids):
        raise ValueError("hub ids must be unique in {}".format(filename))
    for hub in hubs:
        if hub.boat_from is not None and (
            hub.boat_from not in ids or hub.boat_from == hub.id or hubs[ids.index(hub.boat_from)].boat_from is not None
        ):
            raise ValueError("hub {}: boat_from must be another hub that is not itself reached by boat".format(hub.id))
    return hubs


def distance_km_points_to(latitudes, longitudes, to_latitudes, to_longitudes):
    """Straight-line km from each point to each target, as an array [point, target].

    It is distance_km_between_all's formula operation for operation, so the numbers are the same, on the point-target
    pairs only; the continental build places every eBird locality this way.
    """
    earth_radius_km = 6371.0
    phi, lam = (
        numpy.radians(numpy.asarray(latitudes, dtype=float)),
        numpy.radians(numpy.asarray(longitudes, dtype=float)),
    )
    to_phi = numpy.radians(numpy.asarray(to_latitudes, dtype=float))
    to_lam = numpy.radians(numpy.asarray(to_longitudes, dtype=float))
    delta_phi = to_phi[None, :] - phi[:, None]
    delta_lambda = to_lam[None, :] - lam[:, None]
    a = (
        numpy.sin(delta_phi / 2) ** 2
        + numpy.cos(phi)[:, None] * numpy.cos(to_phi)[None, :] * numpy.sin(delta_lambda / 2) ** 2
    )
    return 2 * earth_radius_km * numpy.arcsin(numpy.sqrt(numpy.minimum(a, 1.0)))


def assign_points_to_hubs(hubs, latitudes, longitudes):
    """The hub number of each point: the nearest base within its own radius, or -1."""
    latitudes = numpy.asarray(latitudes, dtype=float)
    longitudes = numpy.asarray(longitudes, dtype=float)
    if len(latitudes) == 0:
        return numpy.zeros(0, dtype=int)
    km = distance_km_points_to(latitudes, longitudes, [hub.latitude for hub in hubs], [hub.longitude for hub in hubs])
    radius = numpy.array([hub.radius_km for hub in hubs])
    km = numpy.where(km <= radius[None, :], km, numpy.inf)
    nearest = numpy.argmin(km, axis=1)
    return numpy.where(numpy.isfinite(km[numpy.arange(len(latitudes)), nearest]), nearest, -1)


def point_along(latitude_1, longitude_1, latitude_2, longitude_2, fraction):
    """The point a fraction of the way along the great circle from point 1 to point 2."""
    phi_1, lambda_1 = math.radians(latitude_1), math.radians(longitude_1)
    phi_2, lambda_2 = math.radians(latitude_2), math.radians(longitude_2)
    a = [math.cos(phi_1) * math.cos(lambda_1), math.cos(phi_1) * math.sin(lambda_1), math.sin(phi_1)]
    b = [math.cos(phi_2) * math.cos(lambda_2), math.cos(phi_2) * math.sin(lambda_2), math.sin(phi_2)]
    angle = math.acos(max(-1.0, min(1.0, sum(x * y for x, y in zip(a, b)))))
    if angle < 1e-12:
        return latitude_1, longitude_1
    weight_a = math.sin((1 - fraction) * angle) / math.sin(angle)
    weight_b = math.sin(fraction * angle) / math.sin(angle)
    x, y, z = [weight_a * p + weight_b * q for p, q in zip(a, b)]
    return math.degrees(math.atan2(z, math.hypot(x, y))), math.degrees(math.atan2(y, x))


class ContinentalLegs:
    """Every leg between the locations (hubs, then home) for a profile.

    Attributes:
        money, days, hours, km: [a, b], the chosen mode's numbers, inf where no mode goes.
        mode: [a, b], an index into modes, -1 where none.
        ground: [a, b], True for a car or bike leg.
        estimated: [a, b], a ground leg without a saved road time.

    Args:
        cost_factors: {category: factor} from the birder's spending (situation.py). "fares" multiplies the flights'
            money and "gas" the car and bike legs'.
    """

    def __init__(self, hubs, profile, travel_folder=None, prices=None, cost_factors=None):
        factors = cost_factors or {}
        self.hubs = hubs
        self.profile = profile
        self.prices = prices
        self.home = len(hubs)
        self.number_of_locations = len(hubs) + 1
        # The boat islands' gateway numbers, -1 elsewhere (and at home).
        ids = [hub.id for hub in hubs]
        self.boat_gateway = numpy.array([ids.index(hub.boat_from) if hub.boat_from else -1 for hub in hubs] + [-1])
        islands = numpy.flatnonzero(self.boat_gateway >= 0)
        self.modes = list(profile.modes) + (["boat"] if len(islands) else [])
        latitudes = [hub.latitude for hub in hubs] + [profile.home_latitude]
        longitudes = [hub.longitude for hub in hubs] + [profile.home_longitude]
        self.latitudes, self.longitudes = latitudes, longitudes
        location_ids = [hub.location_id() for hub in hubs] + [
            home_location_id(profile.home_latitude, profile.home_longitude)
        ]
        great_circle_km = distance_km_between_all(latitudes, longitudes)
        fly_only = numpy.array([hub.fly_only for hub in hubs] + [False])

        size = self.number_of_locations
        home_hub = home_hub_of(hubs, profile)
        self.regions = [hub.region for hub in hubs] + [None if home_hub is None else hubs[home_hub].region]
        self.airport_codes = [hub.airport for hub in hubs] + [
            profile.home_airport or (None if home_hub is None else hubs[home_hub].airport)
        ]
        candidates = []  # per mode: (money, days, hours, km, estimated)
        for mode in self.modes:
            settings = CONTINENTAL_MODES[mode]
            if mode == "boat":
                hours = numpy.full((size, size), numpy.inf)
                for island in islands:
                    gateway = self.boat_gateway[island]
                    hours[island, gateway] = hours[gateway, island] = hubs[island].boat_hours
                possible = numpy.isfinite(hours)
                km, money, estimated = great_circle_km, numpy.zeros((size, size)), numpy.zeros((size, size), dtype=bool)
            elif settings["ground"]:
                matrix = None
                if travel_folder is not None:
                    matrix = load_travel_matrix(travel_folder, TRAVEL_MODES[mode]["ors_profile"])
                hours, km, from_matrix = leg_arrays(matrix, mode, location_ids, latitudes, longitudes)
                hours = numpy.where(
                    from_matrix, hours, ROAD_DISTANCE_FACTOR * great_circle_km / settings["intercity_speed_kmh"]
                )
                km = numpy.where(from_matrix, km, ROAD_DISTANCE_FACTOR * great_circle_km)
                possible = ~(fly_only[:, None] | fly_only[None, :])
                money = settings["cost_per_km"] * km
                if prices is not None and mode == "car":
                    money = self.priced_fuel(km)
                estimated = ~from_matrix
            else:
                km = great_circle_km
                hours = settings["overhead_hours"] + km / settings["speed_kmh"]
                money = settings["base_fare"] + settings["fare_per_km"] * km
                possible = numpy.ones((size, size), dtype=bool)
                estimated = numpy.zeros((size, size), dtype=bool)
                if prices is not None and prices.has_airports():
                    money, hours, km, possible = self.priced_flights(settings, latitudes, longitudes, money, hours, km)
            if mode != "boat":
                possible[islands, :] = False  # reached only through the gateway (LegChoice joins the boat on)
                possible[:, islands] = False
            days = numpy.where(hours <= SHORT_LEG_HOURS, 0.0, numpy.ceil(hours / settings["travel_hours_per_day"]))
            infinite = numpy.full((size, size), numpy.inf)
            money = money * profile.price_scale * factors.get("gas" if settings["ground"] else "fares", 1.0)
            candidates.append(
                (
                    numpy.where(possible, money, infinite),
                    numpy.where(possible, days, infinite),
                    numpy.where(possible, hours, infinite),
                    numpy.where(possible, km, infinite),
                    estimated,
                )
            )

        # The chosen mode of every leg with no car rule (the legs' own arrays) and in each car situation.
        car = self.modes.index("car") if "car" in self.modes else -1
        drivable_home = numpy.isfinite(candidates[car][0][:, self.home]) if car >= 0 else numpy.zeros(size, dtype=bool)
        self.choices = {}
        for situation in [ANY_CAR, OWN_CAR, RENTAL, NO_CAR]:
            allowed = [numpy.ones((size, size), dtype=bool) for mode in self.modes]
            if car >= 0 and situation == OWN_CAR:
                for number in range(len(self.modes)):
                    if number != car:
                        allowed[number][:, self.home] = ~drivable_home  # driven home when it can be
            elif car >= 0 and situation == RENTAL:
                allowed[car][:, self.home] = False  # a rental is not driven home
            elif car >= 0 and situation == NO_CAR:
                allowed[car][:, :] = False
            self.choices[situation] = LegChoice(self, candidates, allowed, profile)
        chosen = self.choices[ANY_CAR]
        for name in ["mode", "money", "days", "hours", "km", "estimated", "reachable", "ground"]:
            setattr(self, name, getattr(chosen, name))
        self.corridors = chosen.corridors

    def mode_name(self, a, b):
        return None if self.mode[a, b] < 0 else self.modes[self.mode[a, b]]

    def boat_leg(self, a, b):
        """The gateway whose boat a leg a -> b takes besides its own mode, or None.

        That is a leg to or from a boat island that does not start or end at its gateway.
        """
        for island, other in ((b, a), (a, b)):
            gateway = self.boat_gateway[island]
            if gateway >= 0 and other not in (island, gateway):
                return int(gateway)
        return None

    def same_car_place(self, a, b):
        """Whether two places are one for the own car: the same, or a boat island and its gateway."""
        return a == b or (a is not None and b is not None and (self.boat_gateway[a] == b or self.boat_gateway[b] == a))

    def gas_prices(self):
        """Gas at each location by its region, $ a gallon; BASELINE_GAS_PRICE where the table has no region."""
        return numpy.array([self.prices.gas_price(region) or BASELINE_GAS_PRICE for region in self.regions])

    def priced_fuel(self, km):
        """The money of car legs with price tables: gas only, at the two ends' average price and the profile's mpg."""
        price = self.gas_prices()
        pair_price = (price[:, None] + price[None, :]) / 2
        return fuel_dollars_per_km(pair_price, self.profile.vehicle_mpg) * km

    def priced_flights(self, settings, latitudes, longitudes, money, hours, km):
        """Flights airport to airport with price tables.

        Returns:
            (money, hours, km, possible), in place of the formula's base-to-base money, hours and km passed in.
        """
        prices = self.prices
        size = self.number_of_locations
        car = CONTINENTAL_MODES["car"]
        airport_latitudes, airport_longitudes = list(latitudes), list(longitudes)
        transfer_km = numpy.zeros(size)
        for place, code in enumerate(self.airport_codes):
            where = prices.airport(code)
            if where is not None:
                airport_latitudes[place], airport_longitudes[place] = where
                transfer_km[place] = ROAD_DISTANCE_FACTOR * distance_km(
                    latitudes[place], longitudes[place], where[0], where[1]
                )
        transfer_km[self.boat_gateway >= 0] = 0.0  # a boat island is not driven to from its airport
        self.transfer_km = transfer_km
        airport_km = distance_km_between_all(airport_latitudes, airport_longitudes)
        fare = settings["base_fare"] + settings["fare_per_km"] * airport_km
        possible = numpy.ones((size, size), dtype=bool)
        for a in range(size):
            for b in range(size):
                if a == b:
                    continue
                code_a, code_b = self.airport_codes[a], self.airport_codes[b]
                if code_a and code_b and code_a.upper() == code_b.upper():
                    possible[a, b] = False  # one airport: no flight between them
                    continue
                listed = prices.fare(code_a, code_b)
                if listed is not None:
                    fare[a, b] = listed
        transfer_money = transfer_km * fuel_dollars_per_km(self.gas_prices(), self.profile.vehicle_mpg)
        transfer_hours = transfer_km / car["intercity_speed_kmh"]
        money = fare + transfer_money[:, None] + transfer_money[None, :]
        hours = (
            settings["overhead_hours"]
            + airport_km / settings["speed_kmh"]
            + transfer_hours[:, None]
            + transfer_hours[None, :]
        )
        return money, hours, airport_km, possible

    def corridor_days(self, a, b, choice=None):
        """The hub of each travel day of a ground leg, or -1 for none, a hub already passed, or one of its ends."""
        choice = self.choices[ANY_CAR] if choice is None else choice
        key = (a, b)
        if key in choice.corridors:
            return choice.corridors[key]
        per_day = []
        if a != b and choice.ground[a, b] and self.profile.en_route_birding and choice.days[a, b] >= 1:
            number_of_days = int(choice.days[a, b])
            points = [
                point_along(
                    self.latitudes[a],
                    self.longitudes[a],
                    self.latitudes[b],
                    self.longitudes[b],
                    (day + 0.5) / number_of_days,
                )
                for day in range(number_of_days)
            ]
            on_the_way = assign_points_to_hubs(self.hubs, [p[0] for p in points], [p[1] for p in points])
            for hub in on_the_way:
                usable = hub >= 0 and hub != a and hub != b and hub not in per_day and not self.hubs[hub].fly_only
                per_day.append(int(hub) if usable else -1)
        choice.corridors[key] = per_day
        return per_day

    def corridor(self, a, b):
        """The hubs passed on a ground leg, each once."""
        return [hub for hub in self.corridor_days(a, b) if hub >= 0]

    def corridor_incidence(self):
        """incidence[a, b, h] = 1 if the leg a -> b passes hub h, to add up the corridor birds of many legs at once."""
        if getattr(self, "incidence", None) is None:
            self.incidence = numpy.zeros((self.number_of_locations, self.number_of_locations, len(self.hubs)))
            for a in range(self.number_of_locations):
                for b in range(self.number_of_locations):
                    for hub in self.corridor(a, b):
                        self.incidence[a, b, hub] = 1.0
        return self.incidence


class LegChoice:
    """The legs with each leg's best allowed mode (allowed[mode][a, b]) by the profile's rule."""

    def __init__(self, legs, candidates, allowed, profile):
        size = legs.number_of_locations
        infinite = numpy.full((size, size), numpy.inf)
        candidates = [
            (
                numpy.where(ok, money, infinite),
                numpy.where(ok, days, infinite),
                numpy.where(ok, hours, infinite),
                numpy.where(ok, km, infinite),
                estimated,
            )
            for (money, days, hours, km, estimated), ok in zip(candidates, allowed)
        ]
        if profile.has_money_limit():
            scores = [money + profile.value_of_a_day_dollars * days for money, days, hours, km, estimated in candidates]
        else:
            scores = [days * 1e6 + money for money, days, hours, km, estimated in candidates]
        scores = numpy.array(scores)  # [mode, a, b]
        self.modes = legs.modes
        self.mode = numpy.argmin(scores, axis=0)
        reachable = numpy.isfinite(scores.min(axis=0))
        self.mode = numpy.where(reachable, self.mode, -1)
        rows, columns = numpy.indices((size, size))
        chosen = numpy.maximum(self.mode, 0)
        self.money = numpy.array([c[0] for c in candidates])[chosen, rows, columns]
        self.days = numpy.array([c[1] for c in candidates])[chosen, rows, columns]
        self.hours = numpy.array([c[2] for c in candidates])[chosen, rows, columns]
        self.km = numpy.array([c[3] for c in candidates])[chosen, rows, columns]
        self.estimated = numpy.array([c[4] for c in candidates])[chosen, rows, columns]
        # A leg to or from a boat island, other than its gateway's, is the gateway's leg plus the boat.
        travel_hours_per_day = numpy.array([CONTINENTAL_MODES[mode]["travel_hours_per_day"] for mode in legs.modes])
        for island in numpy.flatnonzero(legs.boat_gateway >= 0):
            gateway = legs.boat_gateway[island]
            if not reachable[gateway, island]:
                continue
            others = numpy.array([p for p in range(size) if p not in (island, gateway)], dtype=int)
            for to_rows, to_columns, via_rows, via_columns, boat in (
                (others, island, others, gateway, (gateway, island)),
                (island, others, gateway, others, (island, gateway)),
            ):
                self.mode[to_rows, to_columns] = self.mode[via_rows, via_columns]
                self.money[to_rows, to_columns] = self.money[via_rows, via_columns] + self.money[boat]
                self.hours[to_rows, to_columns] = self.hours[via_rows, via_columns] + self.hours[boat]
                self.km[to_rows, to_columns] = self.km[via_rows, via_columns] + self.km[boat]
                self.estimated[to_rows, to_columns] = self.estimated[via_rows, via_columns]
                reachable[to_rows, to_columns] = reachable[via_rows, via_columns]
                hours = self.hours[to_rows, to_columns]
                per_day = travel_hours_per_day[numpy.maximum(self.mode[to_rows, to_columns], 0)]
                self.days[to_rows, to_columns] = numpy.where(hours <= SHORT_LEG_HOURS, 0.0, numpy.ceil(hours / per_day))
        for array, value in [
            (self.money, numpy.inf),
            (self.days, numpy.inf),
            (self.hours, numpy.inf),
            (self.km, numpy.inf),
        ]:
            array[~reachable] = value
        self.estimated[~reachable] = False
        numpy.fill_diagonal(self.money, 0.0)
        numpy.fill_diagonal(self.days, 0.0)
        numpy.fill_diagonal(self.hours, 0.0)
        numpy.fill_diagonal(self.km, 0.0)
        numpy.fill_diagonal(self.mode, -1)
        self.reachable = reachable | numpy.eye(size, dtype=bool)
        mode_is_ground = numpy.array([CONTINENTAL_MODES[mode]["ground"] for mode in legs.modes])
        self.ground = (self.mode >= 0) & mode_is_ground[numpy.maximum(self.mode, 0)]
        self.corridors = {}

    def mode_name(self, a, b):
        return None if self.mode[a, b] < 0 else self.modes[self.mode[a, b]]


def home_hub_of(hubs, profile):
    """The number of the hub the birder's home is in, or None."""
    hub = assign_points_to_hubs(hubs, [profile.home_latitude], [profile.home_longitude])[0]
    return None if hub < 0 else int(hub)
