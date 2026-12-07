"""The year plan with trips: the continental planner (report Sec. 4.1), run in the background for the website.

It plans for a birder who chose "Home area and trips" on My Setup, from the one setup file (my_setup.py).

- home_area: the hubs that count as home, those holding at least HOME_AREA_SHARE of the regional tables' hotspots.
- continental_inputs: the Big Year profile values and the situation the planner reads, from the setup.
- YearPlanner: one plan at a time in a background thread with one more queued, the model kept loaded, a warm start from
  the last plan, and a time guard that drops a plan slower than GUARD_SECONDS and keeps the last one.

The plan is saved as saved["year_plan"] = {"made", "inputs" (a key of what was planned), "season" (the data of
bigbird/continental/screens.season)}, and the pages show it until the next is made.
"""

import copy
import datetime
import hashlib
import json
import math
import os
import threading
import time

import numpy

from bigbird import wording
from bigbird.continental import screens as continental_screens
from bigbird.continental.hubs import assign_points_to_hubs, home_hub_of
from bigbird.continental.model import ContinentalModel, package_key
from bigbird.continental.planner import Stay, week_stays, week_value
from bigbird.continental.profile import load_big_year_profile
from bigbird.continental.situation import read_continental_situation
from bigbird.inputs import read_csv_rows
from bigbird.names import to_model
from bigbird.situation import first_day_of_week, iso_day, last_day_of_week, year_and_week
from bigbird.website.my_setup import calendar_weeks, normalized_done, profile_and_situation, rest_days, saved_season

DEFAULT_CONTINENTAL = "data/continental/aba_2016_2025"  # the year model
HOME_AREA_SHARE = 0.10  # a hub is in the home area when it holds at least this share of the regional hotspots
GUARD_SECONDS = 180.0  # a plan slower than this is dropped (a cold plan from Jan 1 takes about 102 s)
# How long a plan takes, as the pages say it, before a re-plan has been timed (then its own time is used). Measured on
# the January demo: a re-plan warm-started from the saved plan took 4.6-6.3 s, a first plan 27.9-28.7 s.
PLAN_SECONDS = 5.0
FIRST_PLAN_SECONDS = 30.0
TRIP_OUTING_HOURS = 10.0  # the year plan's day: 10 h outings of up to 6 stops (fixed: changing it rebuilds the tables)
TRIP_STOPS = 6  # the planner's packages are built with up to 6 stops a day (continental/profile.py)
# Hotspots a birder can't use, a reviewed list kept privately (it names hotspots). The site plans without them only when
# the list is here and the package set built with it is saved (exclusions_ready); otherwise it plans as before, so no
# page waits ~25 minutes for a build.
EXCLUDED_HOTSPOTS = "data/hubs_private/excluded_hotspots.json"
EXCLUSIONS = {"on": False, "well_birded": None}  # set by the year planner of the real year model (YearPlanner)
# A hotspot-week with fewer than this many checklists of its own in the training years is not planned
# (model.well_birded_only). On real 2025 checklists it lost 1.4% of the species while its trips found 91% of what they
# forecast (against 80%), and it halved the plan time. The site uses it once its package set is saved
# (well_birded_ready).
WELL_BIRDED_MIN = 5


def home_area(tables_folder, hubs):
    """The hub ids of the home area: those holding at least HOME_AREA_SHARE of the regional tables' hotspots."""
    rows = read_csv_rows(os.path.join(tables_folder, "hotspots.csv"))
    if not rows:
        return []
    numbers = assign_points_to_hubs(
        hubs, [float(row["latitude"]) for row in rows], [float(row["longitude"]) for row in rows]
    )
    counts = {}
    for number in numbers:
        if number >= 0:
            counts[int(number)] = counts.get(int(number), 0) + 1
    return sorted(hubs[number].id for number, count in counts.items() if count >= HOME_AREA_SHARE * len(rows))


def home_in_area(profile_values, hubs, area):
    """Whether the home is in the home area (trips need a home inside it)."""

    class Home:
        home_latitude = profile_values.get("home_latitude")
        home_longitude = profile_values.get("home_longitude")

    if Home.home_latitude is None or Home.home_longitude is None:
        return False
    number = home_hub_of(hubs, Home)
    return number is not None and hubs[number].id in area


def continental_inputs(saved, today, area):
    """The planner's inputs from the setup, (profile values, situation).

    The money is the one "money left", the outings a week at home are the birder's own, and the day is the year plan's
    fixed day (TRIP_OUTING_HOURS, TRIP_STOPS).
    """
    profile = saved["profile"]
    trips = saved["trips"]
    values = {
        "name": "Big Bird year plan",
        "home_latitude": profile["home_latitude"],
        "home_longitude": profile["home_longitude"],
        "modes": list(trips.get("modes") or ["car"]),
        "local_mode": "car",
        "annual_budget_dollars": saved["money_left"],
        "outing_hours_limit": TRIP_OUTING_HOURS,
        "home_outings_per_week": int(profile.get("outings_per_week", 1)),
        "trip_regions": trips.get("regions"),
        "home_area_hubs": list(area),
        # Discount thin hotspot-weeks, where the tables' guesses are known to run high.
        "selection_discount": True,
    }
    if EXCLUSIONS["on"]:
        values["excluded_hotspots"] = EXCLUDED_HOTSPOTS
        values["drop_dead_stops"] = True  # and no outing through a hotspot left out that week
    if EXCLUSIONS["well_birded"] is not None:
        values["well_birded_min_checklists"] = EXCLUSIONS["well_birded"]
    # The trip limits go in only when set, so a setup without them keeps its plan's key.
    if trips.get("max_days") is not None:
        values["max_trip_days"] = int(trips["max_days"])
    if trips.get("max_trips") is not None:
        values["max_trips"] = int(trips["max_trips"])
    if trips.get("min_days") is not None:  # the shortest trip
        values["min_trip_days"] = int(trips["min_days"])
    # The calendar, only when it has days. A rest day on a trip is a "stay" day (at the trip's base, no outing and no
    # leg, so the flights keep their dates); a busy day is a "home" day (no outing, and no trip away across it).
    kept_whole = set(
        (saved.get("outings") or {}).get("rest_kept", [])
    )  # a place's only day rested (changes.rest_on_trip)
    calendar = dict((day, "stay") for day in rest_days(saved) if day >= today.isoformat() and day not in kept_whole)
    calendar.update((day, "home") for day in (saved.get("calendar") or {}).get("busy", []) if day >= today.isoformat())
    calendar = dict((day, kind) for day, kind in calendar.items() if day[:4] == str(today.year))
    if calendar:
        values["calendar"] = calendar
    situation = {"date": today.isoformat(), "species_seen": list(saved["situation"].get("species_seen", []))}
    taken = trips_taken(saved, today)
    if taken:  # only when there are some, so a setup without a trip log keeps its plan's key
        situation["trips_taken"] = taken
    return values, situation


def trips_taken(saved, today):
    """This year's trips already over (the trip log), which count toward "Trips in the year, at most"."""
    year = str(today.year)
    return sum(
        1
        for entry in saved.get("trip_log", [])
        if str(entry.get("started", "")).startswith(year)
        and str(entry.get("ended") or "9999") < today.isoformat()
        and not entry.get("skipped")
    )


def inputs_key(values, situation, kept=None):
    """A key of what a plan was made from; a new plan is needed when it changes."""
    payload = [values, situation] if not kept else [values, situation, kept]
    if values.get("excluded_hotspots"):
        payload.append(
            list_digest(values["excluded_hotspots"])
        )  # the list's content, not only its path, as in the package key
    return hashlib.sha1(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]


def list_digest(path):
    """A digest of the exclusion list for the key, so a plan is made again when the list changes (None if missing)."""
    if not os.path.exists(path):
        return None
    with open(path, "rb") as f:
        return hashlib.sha1(f.read()).hexdigest()[:16]


def kept_stays(saved, today):
    """The kept trips' stays, [{"week" (1-52), "hub", "days", "package"}] from today's week on.

    A trip is kept when it is booked ("I've booked this") or held while one of its outings is a rest day. Its stays are
    fixed when the year is planned again, so it never moves. The stays at home before it in its first week are fixed
    too, or the trip could slide earlier in the week. Only trips not yet begun are fixed: a trip under way keeps the
    whole plan (year_page.trip_under_way). A home stay two kept trips share is fixed once.
    """
    _, this_week = year_and_week(today.isoformat())
    stays, seen = [], set()
    for trip in sorted((saved.get("trips") or {}).get("kept", []), key=lambda trip: trip["first"]):
        if trip["first"] < today.isoformat():
            continue
        for stay in trip.get("home_before", []):
            left = [day for day in stay["dates"] if day >= today.isoformat()]
            key = (stay["week"], stay["hub"], tuple(stay["dates"]))
            if stay["week"] - 1 >= this_week and left and key not in seen:
                seen.add(key)
                stays.append(
                    {
                        "week": stay["week"],
                        "hub": stay["hub"],
                        "days": min(len(left), int(stay["days"])),
                        "package": stay["package"],
                    }
                )
        stays.extend(stay for stay in trip["stays"] if stay["week"] - 1 >= this_week)
    # A trip skipped before it starts makes each of its weeks a stay at home, so the plan does not offer it again.
    planned = set(stay["week"] for stay in stays)
    for trip in (saved.get("trips") or {}).get("skipped", []):
        for week in trip.get("weeks", []):
            if week - 1 >= this_week and week not in planned and trip.get("last", "") >= today.isoformat():
                planned.add(week)
                stays.append(
                    {
                        "week": week,
                        "home": True,
                        "days": max(1, min(int(saved["profile"].get("outings_per_week", 1)), 3)),
                        "package": 0,
                    }
                )
    return stays


WEEK_CHANCE_SHOWN = (
    0.0005  # a week's trip chances under this are left out (they could not move a week's number by a bird)
)


def trip_side(problem, state, route):
    """What the trips mean for the home days.

    Home stays are left out, since the regional planner plans the home days, and so is a species no trip can find.

    Returns:
        {"away_dates": the days on a trip, travel days included, "trip_missing": {species: chance the trips from this
        week on miss it}, "week_chances": {planner week (0-51, as text): {species: chance that week's trip days find
        it}}}.
    """
    away = set()
    for leg in route.legs:
        away.update(leg["dates"])
    for stay in route.stays:
        if stay["location"] != problem.home:
            away.update(stay["dates"])
    missing = numpy.ones(problem.number_of_species)
    by_week = {}
    for week, kind, hub, package, days in route.visits:
        if week >= state.week and problem.location_of_hub[hub] != problem.home:
            index = problem.model.packages[hub].species_index
            chances = problem.visit_chances(week, kind, hub, package, days)
            missing[index] *= 1 - chances
            week_missing = by_week.setdefault(week, numpy.ones(problem.number_of_species))
            week_missing[index] *= 1 - chances
    names = problem.model.species_names
    return {
        "away_dates": sorted(datetime.date.fromordinal(int(day)).isoformat() for day in away),
        "trip_missing": {names[index]: round(float(missing[index]), 6) for index in numpy.flatnonzero(missing < 1)},
        "week_chances": {
            str(week): {
                names[index]: round(float(1 - week_missing[index]), 4)
                for index in numpy.flatnonzero(1 - week_missing >= WEEK_CHANCE_SHOWN)
            }
            for week, week_missing in sorted(by_week.items())
        },
    }


# A plan made on its own (a new day, birds seen) replaces the birder's plan only when its objective beats the kept one
# by more than this share; otherwise a better one is offered as a suggestion. This is the search's own spread: the same
# state searched with 8 seeds lands within 0-6% of its objective (median 2.8% over 12 states).
KEEP_SHARE = 0.03


def keep_margin(objective):
    return KEEP_SHARE * abs(float(objective))


def same_trips(problem, a, b):
    """Whether two plans have the same away stays (hub and week).

    Returns None when the plans are equal, True when only home stays differ, and False when a trip differs.
    """
    if a == b:
        return None

    def away(plan):
        return sorted(
            (week, stay.hub)
            for week, value in plan.items()
            for stay in week_stays(value)
            if problem.location_of_hub[stay.hub] != problem.home
        )

    return away(a) == away(b)


def entered_key(values, situation, kept=None):
    """A key of what the birder entered, without what changes on its own (the date, birds seen, trips taken).

    A plan with the same key as the saved one's is made "on its own" (YearPlanner.plan's on_its_own).
    """
    return inputs_key(
        values,
        {key: value for key, value in situation.items() if key not in ("date", "species_seen", "trips_taken")},
        kept,
    )


def warm_plan(problem, season):
    """The warm start from a saved plan, {planner week (0-51): Stay or a tuple of them}, or None with no saved plan."""
    if not season or "stays" not in season or "error" in season:
        return None
    plan = {}
    for stay in season["stays"]:
        if stay.get("week") is None or not any(hub.id == stay["hub"] for hub in problem.hubs):
            return None
        week = int(stay["week"]) - 1
        earlier = week_stays(plan[week]) if week in plan else ()
        plan[week] = week_value(
            earlier + (Stay(problem.model.hub_number(stay["hub"]), int(stay["days"]), int(stay.get("package", 0))),)
        )
    return plan


def keeps_fixed(plan, fixed):
    """Whether a plan holds every fixed stay in its week."""
    return all(set(week_stays(value)) <= set(week_stays(plan.get(week, ()))) for week, value in (fixed or {}).items())


def booked_over_money(problem, state, fixed):
    """{"cost", "left"} in dollars when the booked trips cost more than the money left, else None.

    The cost is the fixed stays planned alone with no money limit (their travel, rooms and food).
    """
    if not fixed or not problem.has_money_limit:
        return None
    unlimited = copy.copy(state)
    unlimited.budget_remaining = math.inf
    cost = float(problem.evaluate(dict(fixed), unlimited).money)
    if cost <= state.budget_remaining + 1e-6:
        return None
    return {"cost": cost, "left": float(state.budget_remaining)}


def exclusions_ready(model_folder, extra=None):
    """Whether the year model's package set without the excluded hotspots is saved, for the site's day settings."""
    if not os.path.exists(EXCLUDED_HOTSPOTS):
        return False
    profile = load_big_year_profile(
        values=dict(
            {
                "selection_discount": True,
                "outing_hours_limit": TRIP_OUTING_HOURS,
                "local_mode": "car",
                "excluded_hotspots": EXCLUDED_HOTSPOTS,
                "drop_dead_stops": True,
            },
            **(extra or {}),
        )
    )
    return os.path.exists(os.path.join(model_folder, "model_{}.json".format(package_key(profile))))


def well_birded_ready(model_folder):
    """Whether the package set with both the exclusions and the well-birded rule is saved."""
    return exclusions_ready(model_folder, {"well_birded_min_checklists": WELL_BIRDED_MIN})


def set_switches(model_folder):
    """Sets the site's planning switches (the exclusions, the well-birded rule) for the year model it plans with.

    They are on only for the real year model with their package sets saved. They are set when the site is made
    (app.create_app) and by each YearPlanner, so a plan's inputs and key are the same before and after the first plan.
    """
    real = model_folder == DEFAULT_CONTINENTAL
    both = real and well_birded_ready(model_folder)
    EXCLUSIONS["on"] = both or (real and exclusions_ready(model_folder))
    EXCLUSIONS["well_birded"] = WELL_BIRDED_MIN if both else None


class YearPlanner:
    """Plans the year in one background thread, with the model kept loaded, one plan running and one queued."""

    def __init__(self, model_folder=DEFAULT_CONTINENTAL, guard_seconds=GUARD_SECONDS, clock=time.monotonic):
        self.model_folder = model_folder
        set_switches(model_folder)
        self.guard_seconds = guard_seconds
        self.clock = clock
        self.lock = threading.Lock()
        self.models = {}  # the loaded model for each day setting
        self.last_plan = None  # the last plan made (for the warm start)
        self.running = None  # (key, started) of the plan running
        self.queued = None  # (key, values, situation, on_done) waiting
        self.dropped = None  # the key of the last plan dropped by the time guard
        self.seconds = None  # how long the last re-plan took (seconds, by the clock), kept with its plan
        self.results = {}  # key -> season data (the newest few)
        self.thread = None

    def model_for(self, profile):
        # One model per package set (package_key) and per visit settings.
        key = (
            package_key(profile),
            profile.local_mode,
            profile.outing_hours_limit,
            profile.hours_birding_per_visit,
            profile.max_stops_per_outing,
        )
        if key not in self.models:
            self.models[key] = ContinentalModel(self.model_folder, profile)
        return self.models[key]

    def plan(self, values, situation, kept=None, warm=None, on_its_own=False):
        """Plans now (blocking) and returns the season's data.

        Args:
            kept: the kept trips' stays (kept_stays).
            warm: the saved plan the birder sees, used as the warm start, so the same inputs and saved plan always give
                the same plan.
            on_its_own: nothing the birder entered changed since the saved plan. The saved plan is then kept unless the
                new one beats it by more than keep_margin, and a better one is offered as season["suggestion"].
        """
        profile = load_big_year_profile(values=values)
        info = read_continental_situation(self.model_folder, profile, situation, model=self.model_for(profile))
        problem, state = info["problem"], info["state"]
        fixed = {}
        for stay in kept or []:
            week = int(stay["week"]) - 1
            if stay.get("home") and problem.home_hub is not None and week >= state.week and week not in fixed:
                fixed[week] = week_value(
                    (Stay(problem.home_hub, int(stay["days"]), 0),)
                )  # a skipped trip's week at home
            elif week >= state.week and any(hub.id == stay.get("hub") for hub in problem.hubs):
                earlier = week_stays(fixed[week]) if week in fixed else ()
                fixed[week] = week_value(
                    earlier + (Stay(problem.model.hub_number(stay["hub"]), int(stay["days"]), int(stay["package"])),)
                )
        start = warm_plan(problem, warm)
        plan, route = problem.plan_season(state, fixed=fixed or None, warm_start=start)
        # Booked trips that cost more than the money left are paid and never move, so the plan keeps them and has no
        # more to spend; otherwise the search finds no feasible plan and returns an empty one. Only a plan that lost a
        # booked stay is made again, since booked stays priced alone can cost a little more than inside the plan.
        over = None
        if not keeps_fixed(plan, fixed):
            over = booked_over_money(problem, state, fixed)
            if over is not None:
                state = copy.copy(state)
                state.budget_remaining = over["cost"]
                plan, route = problem.plan_season(state, fixed=fixed, warm_start=start)
        self.last_plan = plan
        season = continental_screens.season(info, (plan, route))
        season.update(trip_side(problem, state, route))
        if over is not None:
            season["booked_over_money"] = over
        if on_its_own and start is not None:
            # The birder's plan from next week on, with this week from the new plan (a day that passed may not fit the
            # old plan's week).
            held = {week: value for week, value in start.items() if week > state.week}
            if state.week in plan:
                held[state.week] = plan[state.week]
            held.update(fixed)
            held_route = problem.evaluate(held, state, problem.alert_forecasts(state))
            if held_route.feasible and same_trips(problem, held, plan) is False:
                gain = float(route.objective - held_route.objective)
                kept_season = continental_screens.season(info, (held, held_route))
                kept_season.update(trip_side(problem, state, held_route))
                if over is not None:
                    kept_season["booked_over_money"] = over
                if gain <= keep_margin(held_route.objective):
                    return kept_season  # not clearly better: the birder's plan stays as it was
                kept_season["suggestion"] = {"gain": gain, "season": season}
                return kept_season
        return season

    def request(self, key, values, situation, on_done, kept=None, warm=None, on_its_own=False):
        """Asks for a plan and returns at once; a newer request replaces the queued one.

        on_done(key, season) is called in the background thread with the result, except for a plan the guard dropped.
        """
        with self.lock:
            if self.running is not None and self.running[0] == key:
                return "running"
            self.queued = (key, values, situation, on_done, kept, warm, on_its_own)
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self.work, daemon=True)
                self.thread.start()
            return "queued"

    def work(self):
        while True:
            with self.lock:
                if self.queued is None:
                    self.running = None
                    return
                key, values, situation, on_done, kept, warm, on_its_own = self.queued
                self.queued = None
                self.running = (key, self.clock())
            started = self.clock()
            try:
                season = self.plan(values, situation, kept, warm, on_its_own)
            except Exception as error:  # a plan that fails shows the last plan, with the reason kept for the page
                season = {"error": str(error)}
            took = self.clock() - started
            with self.lock:
                if took > self.guard_seconds:
                    self.dropped = key
                    continue
                self.results[key] = season
                if warm is not None:  # a re-plan; a first plan takes longer (FIRST_PLAN_SECONDS)
                    self.seconds = took
            on_done(key, season)

    def status(self, key):
        """The plan's status for the page: "running", "too_long" (the guard dropped it) or "idle"."""
        with self.lock:
            if self.running is not None and self.running[0] == key:
                if self.clock() - self.running[1] > self.guard_seconds:
                    return "too_long"
                return "running"
            if self.queued is not None and self.queued[0] == key:
                return "running"
            if self.dropped == key:
                return "too_long"
            return "idle"

    def wait(self, timeout=None):
        """Waits until nothing runs or waits (for tests and scripts)."""
        thread = self.thread
        if thread is not None:
            thread.join(timeout)


def plan_seconds(saved):
    """How long the next plan will take, in seconds.

    FIRST_PLAN_SECONDS with no plan saved, else the last re-plan's measured time, or PLAN_SECONDS before one has run.
    """
    plan = (saved or {}).get("year_plan")
    if not plan:
        return FIRST_PLAN_SECONDS
    return float(plan["seconds"]) if plan.get("seconds") else PLAN_SECONDS


def made_now(now):
    return (
        now.replace(second=0, microsecond=0).isoformat(timespec="minutes")
        if isinstance(now, datetime.datetime)
        else str(now)
    )


def trips_offer(app, home):
    """Whether this birder can plan trips.

    Args:
        home: (latitude, longitude) or None.

    Returns:
        {"reason": None, "outside" (a home outside every home area) or "no_model", "regions": the states and provinces
        trips can go to, "area": the home area's hub ids}.
    """
    folder = app.config.get("CONTINENTAL")
    if not folder or not os.path.exists(os.path.join(folder, "hubs.json")):
        return {"reason": "no_model", "regions": [], "area": []}
    if "HUBS" not in app.config:
        from bigbird.continental.hubs import load_hub_catalog

        hubs = load_hub_catalog(os.path.join(folder, "hubs.json"))
        app.config["HUBS"] = hubs
        wording.know_hubs(hubs)  # trips are named by their regions (bigbird/wording/trip_names.py)
        app.config["HOME_AREA"] = home_area(app.config["TABLES"], hubs)
    hubs, area = app.config["HUBS"], app.config["HOME_AREA"]
    regions = sorted(set(hub.region for hub in hubs if hub.region), key=wording.region_name)
    inside = home is not None and home_in_area({"home_latitude": home[0], "home_longitude": home[1]}, hubs, area)
    if not inside and home is not None:
        # A home in an area chosen from data (home_areas.hubs_area_of): its hubs are the home area.
        from bigbird.website.home_areas import hubs_area_of

        other = hubs_area_of(home)
        if other is not None:
            inside, area = True, [hub.id for hub in hubs if hub.id in other["hubs"]]
    return {"reason": None if inside else "outside", "regions": regions, "area": area}


def trip_days(season):
    """The days on a trip (ISO dates): every day from a trip's first to its last, home to home.

    A trip can hold a day with no leg and no stay (a free day, or a stay that ends before the flight home). The home
    planner must not put an outing there.
    """
    from bigbird.website.year_page import year_timeline

    days = set(season.get("away_dates", []))
    if "stays" in season:
        for row in year_timeline(season):
            if row["kind"] == "trip" and row["first"] is not None:
                first, last = datetime.date.fromisoformat(row["first"]), datetime.date.fromisoformat(row["last"])
                days.update((first + datetime.timedelta(days=n)).isoformat() for n in range((last - first).days + 1))
    return sorted(days)


def year_say(app, saved):
    """What the year plan and the calendar say about the home days, for screens.plan_with.

    Returns None when nothing applies. Otherwise {"weights": the chance the trips miss each table species, "week_caps":
    the outings that fit the days left at home each week, "week_more": weeks with a free day, "days_away"}.
    """
    say = trips_say(app, saved)
    # A later week with fewer usual days than its outings gets fewer, a week with a free day one more.
    today = app.config["NOW"]().date()
    caps, more = calendar_weeks(saved, today, trip_days(saved_season(saved)) if say else ())
    # This week never has more outings than those done plus the days left at home that can take one.
    profile, situation = profile_and_situation(saved, today)
    week_year, this_week = year_and_week(today.isoformat())
    blocked = set(situation.get("days_away", [])) | set(say["days_away"] if say else [])
    left = len(situation.get("done_this_week", [])) + sum(
        1 for day in range(today.toordinal(), last_day_of_week(week_year, this_week) + 1) if iso_day(day) not in blocked
    )
    if left < situation.get("outings_this_week", int(profile.get("outings_per_week", 1))):
        caps[this_week] = left
    if not caps and not more:
        return say
    say = dict(say) if say is not None else {"weights": {}, "week_caps": {}, "days_away": []}
    week_caps = dict(say["week_caps"])
    for week, cap in caps.items():
        week_caps[week] = min(cap, week_caps.get(week, cap))
    say["week_caps"] = week_caps
    say["week_more"] = more
    return say


def trips_say(app, saved):
    """The year plan's trips' say over home days (year_say without the calendar)."""
    if saved.get("where_you_bird") != "trips" or not saved.get("year_plan"):
        return None
    season = saved["year_plan"].get("season") or {}
    if "trip_missing" not in season:
        return None
    from bigbird.website.home_areas import tables_of

    rows = read_csv_rows(os.path.join(tables_of(app, saved), "species.csv"))
    weights = {}
    for number, row in enumerate(rows):
        index = int(row.get("index", number))
        weight = season["trip_missing"].get(to_model(row["common_name"]), 1.0)
        if weight < 1.0:
            weights[index] = weight
    today = app.config["NOW"]().date()
    _, this_week = year_and_week(today.isoformat())
    away = {}
    for day in trip_days(season):
        year, week = year_and_week(day)
        away.setdefault(week, set()).add(day)
    most = int(saved["profile"].get("outings_per_week", 1))
    caps = {}
    for week, days_away in away.items():
        year = int(season.get("date", today.isoformat())[:4])
        first, last = first_day_of_week(year, week), last_day_of_week(year, week)
        if week == this_week:
            # This week: the outings done, and one on each day left at home from today.
            first = today.toordinal()
            done = len(normalized_done(saved["situation"].get("done_this_week", [])))
            caps[week] = done + sum(1 for day in range(first, last + 1) if iso_day(day) not in days_away)
        else:
            caps[week] = max(0, min(most, last - first + 1 - len(days_away)))
    return {"weights": weights, "week_caps": caps, "days_away": sorted(away.get(this_week, set()))}
