"""The Big Year profile: who is birding the ABA Area, how they travel, and when they are free.

A continental profile is a JSON file with the settings of DEFAULT_BIG_YEAR_PROFILE. As in `bigbird/inputs.py`, a
misspelled setting is an error. Null means no limit unless said otherwise.

Travel and limits:

- modes: how the birder moves between hubs, any of "car", "bike", "plane". A car or bike leg birds en route.
- local_mode: how the birder gets around inside a hub, "car" or "bike". With "car", a hub reached by plane needs a
  rental car.
- annual_budget_dollars, max_days_away: money and days away for the year.
- max_trip_days, min_trip_days: the longest and shortest trip, home to home, counting the days of leaving and coming
  back. A trip still going on Dec 31 counts its days to then; a trip with no night away is not judged.
- max_trips: the most trips in the year, those already taken included. It only stops new trips.
- trip_regions: the regions trips may go to (e.g. ["US-AZ", "CA-ON"]); home_area_hubs: more hubs that count as home.
- en_route_birding: a short outing on each day on the road by car or bike, at the hub that day's route passes.
- value_of_a_day_dollars: a leg takes the mode with the least money + this x travel days (with no money limit, the
  fewest days).

Days. Each date is one of four kinds:

- BIRD: free to bird and travel (available_weekdays or available_ranges).
- AWAY: free to travel and be away but not to bird (away_weekdays or away_ranges, "travel" in calendar).
- STAY: free to be anywhere but not to travel or bird (stay_weekdays or stay_ranges). A trip may go on over it, but no
  leg or stay takes it.
- HOME: must be at home; every other day, and every day in unavailable_ranges.

calendar ({"2026-07-04": "home", ...}) sets single dates over all of these. A stay's days are BIRD days and a leg's
BIRD or AWAY days. The default is every day BIRD; a weekend birder has HOME weekdays.

Prices:

- lodging_per_night, food_per_day, rental_car_per_day: the assumed daily costs away from home.
- prices: null for those assumed numbers, "default" for the tables in `bigbird/continental/prices/`, or a folder.
- home_airport: the birder's airport code; null for the airport of the home's hub. vehicle_mpg: the car's efficiency.
- lodging_style, food_style: multiply the tables' per diem figures (0.7 for motels, 1.3 for comfort).
- price_scale: multiplies every travel price, not the outings inside a hub, to check a result against prices 20% off.

Days out:

- outing_hours_limit: the longest day, door to door from the hub's base (10 h by default, report Sec. 3.2).
- max_stops_per_outing: null for as many hotspots as fit, up to MAX_STOPS_PER_OUTING (6), or 1 to 6.
- visit_time: "per_hotspot" for each hotspot's median checklist length where the tables have it, or "fixed" for
  hours_birding_per_visit everywhere (also the time where a hotspot has none).
- home_outings_per_week: the most outings a week at home, 1 to MOST_HOME_OUTINGS_A_WEEK (default that).

Objective and planning options:

- objective: "max_species" (the most expected species within the limits) or "efficient" (each day used costs
  min_new_species_per_day species). must_return_home: every trip must be home by Dec 31.
- selection_discount, selection_discount_one_to_four: plan with model.py's SELECTION_DISCOUNT of thin hotspot-weeks,
  optionally with another factor for its 1-4 bin. Off by default; the website and the continental tool turn it on.
- well_birded_min_checklists: only choose a hotspot in a week with at least this many checklists of its own.
- excluded_hotspots: the path of a reviewed list ({"hotspots": [{"locality_id", ...}]}) of hotspots a birder can't use,
  such as closed or official-use sites.
- drop_dead_stops: no outing stops at a hotspot with no chance of any species that week.
"""

import datetime
import json
import os

from bigbird.continental.prices import BASELINE_MPG
from bigbird.inputs import DEFAULT_PROFILE, NUMBER_OF_WEEKS, UserProfile

INTER_HUB_MODES = ["car", "bike", "plane"]
BIRD, AWAY, STAY, HOME = "bird", "away", "stay", "home"  # the four kinds of day
CALENDAR_KINDS = {"bird": BIRD, "travel": AWAY, "away": AWAY, "stay": STAY, "home": HOME}  # the words of "calendar"
MAX_STOPS_PER_OUTING = 6  # hotspots in an outing (report Sec. 3.2); outings.py tries every order of up to this many
MOST_HOME_OUTINGS_A_WEEK = 3  # outings a week from home: the most that held-out 2025 checklists support
OUTING_ANCHORS = 80  # a hub's outings start at its 80 hotspots worth most alone each week (outings.py)
VISIT_TIMES = ["per_hotspot", "fixed"]
LOCAL_MODES = ["car", "bike"]
WEEKDAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

DEFAULT_BIG_YEAR_PROFILE = {
    "name": "Big Year birder",
    "home_latitude": 37.4275,
    "home_longitude": -122.1697,
    "modes": ["car", "plane"],
    "local_mode": "car",
    "annual_budget_dollars": None,
    "max_days_away": None,
    "max_trip_days": None,
    "min_trip_days": None,
    "max_trips": None,
    "available_weekdays": WEEKDAY_NAMES,
    "available_ranges": [],
    "away_weekdays": [],
    "away_ranges": [],
    "stay_weekdays": [],
    "stay_ranges": [],
    "calendar": {},
    "unavailable_ranges": [],
    "lodging_per_night": 90.0,  # assumed
    "food_per_day": 35.0,  # assumed (only away from home)
    "rental_car_per_day": 55.0,  # assumed
    "value_of_a_day_dollars": 150.0,  # assumed
    "prices": None,
    "home_airport": None,
    "vehicle_mpg": BASELINE_MPG,
    "lodging_style": 1.0,
    "food_style": 1.0,
    "price_scale": 1.0,
    "outing_hours_limit": 10.0,  # assumed; report Sec. 3.2
    "hours_birding_per_visit": 1.5,
    "max_stops_per_outing": None,
    "visit_time": "per_hotspot",
    "en_route_birding": True,
    "objective": "max_species",
    "min_new_species_per_day": None,
    "must_return_home": True,
    "selection_discount": False,
    "well_birded_min_checklists": None,
    "excluded_hotspots": None,
    "drop_dead_stops": False,
    "selection_discount_one_to_four": None,
    "home_outings_per_week": None,
    "trip_regions": None,  # where trips may go: null (all of the ABA Area) or ["US-AZ", "CA-ON", ...]
    "home_area_hubs": None,  # hub ids that count as home (day outings, no lodging); null: the home's hub
}
OBJECTIVES = {"max_species": 0.0, "efficient": 0.25}  # the price of a day in each mode (efficient: assumed)


class BigYearProfile:
    """A Big Year profile: the settings of DEFAULT_BIG_YEAR_PROFILE as attributes, checked."""

    def __init__(self, values):
        for key in DEFAULT_BIG_YEAR_PROFILE:
            setattr(self, key, values[key])
        self.home_latitude = float(self.home_latitude)
        self.home_longitude = float(self.home_longitude)
        if (
            not isinstance(self.modes, list)
            or len(self.modes) == 0
            or any(mode not in INTER_HUB_MODES for mode in self.modes)
        ):
            raise ValueError("modes must be a non-empty list of {}".format(INTER_HUB_MODES))
        if self.local_mode not in LOCAL_MODES:
            raise ValueError("local_mode must be one of {}".format(LOCAL_MODES))
        if "plane" not in self.modes and self.local_mode not in self.modes:
            raise ValueError(
                "local_mode '{}' must also be in modes when there is no plane (the birder travels with it)".format(
                    self.local_mode
                )
            )
        if self.annual_budget_dollars is not None:
            self.annual_budget_dollars = float(self.annual_budget_dollars)
            if self.annual_budget_dollars < 0:
                raise ValueError("annual_budget_dollars must be at least 0")
        if self.max_days_away is not None and (isinstance(self.max_days_away, bool) or self.max_days_away < 0):
            raise ValueError("max_days_away must be a number of days, 0 or more (or null)")
        if self.max_trip_days is not None and (
            isinstance(self.max_trip_days, bool) or not isinstance(self.max_trip_days, int) or self.max_trip_days < 1
        ):
            raise ValueError("max_trip_days must be a whole number of days, 1 or more (or null)")
        if self.min_trip_days is not None and (
            isinstance(self.min_trip_days, bool) or not isinstance(self.min_trip_days, int) or self.min_trip_days < 1
        ):
            raise ValueError("min_trip_days must be a whole number of days, 1 or more (or null)")
        if (
            self.min_trip_days is not None
            and self.max_trip_days is not None
            and self.min_trip_days > self.max_trip_days
        ):
            raise ValueError("min_trip_days must not be more than max_trip_days")
        if self.max_trips is not None and (
            isinstance(self.max_trips, bool) or not isinstance(self.max_trips, int) or self.max_trips < 0
        ):
            raise ValueError("max_trips must be a whole number, 0 or more (or null)")
        if not isinstance(self.calendar, dict):
            raise ValueError('calendar must be {"2026-07-04": "home", ...}')
        self.kind_of_date = {}
        for text, kind in self.calendar.items():
            try:
                date = datetime.date.fromisoformat(text)
            except (TypeError, ValueError):
                raise ValueError("calendar: '{}' is not a date like 2026-07-04".format(text)) from None
            if kind not in CALENDAR_KINDS:
                raise ValueError("calendar: {} is '{}', not one of {}".format(text, kind, ", ".join(CALENDAR_KINDS)))
            self.kind_of_date[date] = CALENDAR_KINDS[kind]
        for key in ["available_weekdays", "away_weekdays", "stay_weekdays"]:
            for name in getattr(self, key):
                if name not in WEEKDAY_NAMES:
                    raise ValueError("{}: '{}' is not one of {}".format(key, name, WEEKDAY_NAMES))
        if self.objective not in OBJECTIVES:
            raise ValueError("objective must be one of {}".format(list(OBJECTIVES)))
        if self.min_new_species_per_day is None:
            self.min_new_species_per_day = OBJECTIVES[self.objective]
        if not isinstance(self.must_return_home, bool):
            raise ValueError("must_return_home must be true or false")
        if not isinstance(self.selection_discount, bool):
            raise ValueError("selection_discount must be true or false")
        if self.well_birded_min_checklists is not None and (
            isinstance(self.well_birded_min_checklists, bool)
            or not isinstance(self.well_birded_min_checklists, int)
            or self.well_birded_min_checklists < 1
        ):
            raise ValueError("well_birded_min_checklists must be null or a whole number of at least 1")
        if not isinstance(self.drop_dead_stops, bool):
            raise ValueError("drop_dead_stops must be true or false")
        if self.excluded_hotspots is not None and not (
            isinstance(self.excluded_hotspots, str) and os.path.exists(self.excluded_hotspots)
        ):
            raise ValueError("excluded_hotspots must be null or the path of an existing list")
        factor = self.selection_discount_one_to_four
        if factor is not None and (
            isinstance(factor, bool) or not isinstance(factor, (int, float)) or not 0 < factor <= 1.5
        ):
            raise ValueError("selection_discount_one_to_four must be null or a number above 0 and at most 1.5")
        for key in ["available_ranges", "away_ranges", "stay_ranges", "unavailable_ranges"]:
            for pair in getattr(self, key):
                if not isinstance(pair, list) or len(pair) != 2:
                    raise ValueError("{} must be a list of [first date, last date] pairs".format(key))
                if datetime.date.fromisoformat(pair[0]) > datetime.date.fromisoformat(pair[1]):
                    raise ValueError("{}: {} is after {}".format(key, pair[0], pair[1]))
        for key in [
            "lodging_per_night",
            "food_per_day",
            "rental_car_per_day",
            "value_of_a_day_dollars",
            "outing_hours_limit",
            "hours_birding_per_visit",
            "min_new_species_per_day",
        ]:
            value = float(getattr(self, key))
            if value < 0:
                raise ValueError("{} must be at least 0".format(key))
            setattr(self, key, value)
        if self.max_stops_per_outing is not None and (
            isinstance(self.max_stops_per_outing, bool)
            or self.max_stops_per_outing not in range(1, MAX_STOPS_PER_OUTING + 1)
        ):
            raise ValueError(
                "max_stops_per_outing must be null (as many as fit) or a whole number from 1 to {}".format(
                    MAX_STOPS_PER_OUTING
                )
            )
        if self.home_outings_per_week is not None and (
            isinstance(self.home_outings_per_week, bool)
            or self.home_outings_per_week not in range(1, MOST_HOME_OUTINGS_A_WEEK + 1)
        ):
            raise ValueError(
                "home_outings_per_week must be null or a whole number from 1 to {}".format(MOST_HOME_OUTINGS_A_WEEK)
            )
        self.home_outings_limit = (
            MOST_HOME_OUTINGS_A_WEEK if self.home_outings_per_week is None else self.home_outings_per_week
        )
        for key in ["trip_regions", "home_area_hubs"]:
            value = getattr(self, key)
            if value is not None and (not isinstance(value, list) or not all(isinstance(item, str) for item in value)):
                raise ValueError("{} must be null or a list of names".format(key))
        # The stops a day may have: the birder's cap, or the planner's most.
        self.stops_limit = MAX_STOPS_PER_OUTING if self.max_stops_per_outing is None else self.max_stops_per_outing
        if self.visit_time not in VISIT_TIMES:
            raise ValueError("visit_time must be one of {}".format(VISIT_TIMES))
        if self.prices is not None and not isinstance(self.prices, str):
            raise ValueError('prices must be null, "default" or a folder name')
        if self.home_airport is not None:
            if not isinstance(self.home_airport, str) or len(self.home_airport) != 3 or not self.home_airport.isalpha():
                raise ValueError('home_airport must be a 3-letter airport code such as "SFO" (or null)')
            self.home_airport = self.home_airport.upper()
        for key in ["vehicle_mpg", "lodging_style", "food_style", "price_scale"]:
            value = getattr(self, key)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not value > 0:
                raise ValueError("{} must be a number above 0".format(key))
            setattr(self, key, float(value))

    def has_money_limit(self):
        return self.annual_budget_dollars is not None

    def day_kind(self, date):
        """The kind of a date: BIRD, AWAY, STAY or HOME."""

        def inside(ranges):
            return any(
                datetime.date.fromisoformat(first) <= date <= datetime.date.fromisoformat(last)
                for first, last in ranges
            )

        if date in self.kind_of_date:
            return self.kind_of_date[date]
        if inside(self.unavailable_ranges):
            return HOME
        weekday = WEEKDAY_NAMES[date.weekday()]
        if weekday in self.available_weekdays or inside(self.available_ranges):
            return BIRD
        if weekday in self.away_weekdays or inside(self.away_ranges):
            return AWAY
        if weekday in self.stay_weekdays or inside(self.stay_ranges):
            return STAY
        return HOME

    def is_available(self, date):
        return self.day_kind(date) == BIRD

    def day_kinds(self, year):
        """The kind of every date of a year, indexed by day of year - 1."""
        first = datetime.date(year, 1, 1)
        days = (datetime.date(year, 12, 31) - first).days + 1
        return [self.day_kind(first + datetime.timedelta(days=k)) for k in range(days)]

    def available_dates(self, year, week):
        """The BIRD dates of a planner week. Week w starts on Jan 1 + 7w; the last week runs to Dec 31."""
        first = datetime.date(year, 1, 1) + datetime.timedelta(days=7 * week)
        last = datetime.date(year, 12, 31) if week == NUMBER_OF_WEEKS - 1 else first + datetime.timedelta(days=6)
        dates = []
        day = first
        while day <= last:
            if self.is_available(day):
                dates.append(day)
            day += datetime.timedelta(days=1)
        return dates

    def days_available_by_week(self, year):
        """The BIRD days of each of the 52 weeks, at most 7 (the last week's 8th or 9th day is not used)."""
        return [min(len(self.available_dates(year, week)), 7) for week in range(NUMBER_OF_WEEKS)]

    def local_profile(self, base_latitude, base_longitude, travel_folder, car_cost_per_km=None):
        """The profile the regional planner uses inside a hub.

        Home is the hub's base, travel is the local mode, and there is no money limit (the continental level counts
        money).

        Args:
            car_cost_per_km: a car's cost per km there (its gas, with price tables); None for TRAVEL_MODES's.
        """
        values = dict(DEFAULT_PROFILE)
        values.update(
            {
                "name": "{} (local)".format(self.name),
                "home_latitude": base_latitude,
                "home_longitude": base_longitude,
                "travel_mode": self.local_mode,
                "annual_budget_dollars": None,
                "outing_hours_limit": self.outing_hours_limit,
                "hours_birding_per_visit": self.hours_birding_per_visit,
                "max_stops_per_outing": min(self.stops_limit, 3),
                "outings_per_week": 1,
                "travel_folder": travel_folder,
            }
        )
        local = UserProfile(values)
        # Set after UserProfile's checks, which allow only the regional range; outings.py reads these.
        local.max_stops_per_outing = self.stops_limit
        local.visit_time = self.visit_time
        local.car_cost_per_km = car_cost_per_km
        local.outing_anchors = OUTING_ANCHORS
        return local


def load_big_year_profile(filename=None, values=None):
    """Read a Big Year profile from a file and/or values; missing settings keep their defaults."""
    settings = dict(DEFAULT_BIG_YEAR_PROFILE)
    given = {}
    if filename is not None:
        with open(filename, encoding="utf-8") as f:
            try:
                given = json.load(f)
            except json.JSONDecodeError as error:
                raise ValueError("profile {} is not valid JSON ({})".format(filename, error)) from None
    if values is not None:
        given = dict(given)
        given.update(values)
    if not isinstance(given, dict):
        raise ValueError("the profile must be one JSON object {...}")
    for key in given:
        if key not in DEFAULT_BIG_YEAR_PROFILE and key != "_about":
            raise ValueError(
                "unknown setting '{}' in the Big Year profile; allowed: {}".format(
                    key, ", ".join(DEFAULT_BIG_YEAR_PROFILE)
                )
            )
    settings.update({key: value for key, value in given.items() if key != "_about"})
    try:
        return BigYearProfile(settings)
    except (TypeError, ValueError) as error:
        raise ValueError("Big Year profile {}: {}".format(filename or "(given)", error)) from None
