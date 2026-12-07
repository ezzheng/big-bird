"""The regional planner, day by day, inside a hub (report Sec. 2.1, the lower level, and App. B).

Inside a hub the regional machinery is used as it is: the hub's tables, its outing list from the base
(`bigbird/outings.py`, saved per hub), Eq. 2 and the guard (`bigbird/planner.py`). Each day it plans the rest of the
stay, one outing a day greedily with no hotspot twice, and recommends today's outing; the next day it plans again from
what was seen.

Each species is weighted by f_s, the chance that the rest of the year's continental plan misses it
(`ContinentalProblem.future_missed`). The year's expected new species is then
sum_s [1 - (1 - p_today(s)) f_s] over species not on the list, so the outing that maximises sum_s f_s p_today(s) is the
best one for the whole year (App. B). A day on the road runs the same planner with one outing of at most CORRIDOR_HOURS.
"""

import numpy

from bigbird.alerts import ASSUMED_DETECTION_PROBABILITY
from bigbird.continental.model import (
    CORRIDOR_HOURS,
    hub_folder,
    hub_local_profile,
    hub_planning_tables,
    outings_without_dead_stops,
)
from bigbird.continental.prices import load_prices
from bigbird.inputs import ROAD_DISTANCE_FACTOR, TRAVEL_MODES, distance_km
from bigbird.outings import build_trips_cached
from bigbird.planner import BigYearProblem
from bigbird.screens.outing import TARGET_MIN_CHANCE


def point_trip(hub, profile, point, cost_per_km=None):
    """A chase from the hub's base to a bird at a point away from every hotspot.

    The road distance is ROAD_DISTANCE_FACTOR times the straight line (report Sec. 3.2), at the local mode's speed.

    Args:
        cost_per_km: the car's cost per km (its gas, with price tables); None for the local mode's (TRAVEL_MODES).

    Returns:
        {"hours", "money"}, or None if the round trip and a visit do not fit in a day or the point is out of range.
    """
    mode = TRAVEL_MODES[profile.local_mode]
    road_km = ROAD_DISTANCE_FACTOR * distance_km(hub.latitude, hub.longitude, point[0], point[1])
    if mode["max_one_way_km"] is not None and road_km > mode["max_one_way_km"]:
        return None
    hours = 2 * road_km / mode["speed_kmh"] + profile.hours_birding_per_visit
    if hours > profile.outing_hours_limit + 1e-9:
        return None
    per_km = mode["cost_per_km"] if cost_per_km is None else cost_per_km
    return {"hours": hours, "money": mode["fixed_cost_per_trip"] + per_km * 2 * road_km}


class HubLocal:
    """One hub's regional planner. Building its outing list takes a few seconds the first time; then it is reused."""

    def __init__(self, model, hub_number, profile, use_saved_outings=True):
        hub = model.hubs[hub_number]
        self.hub_number = hub_number
        self.hub = hub
        self.tables = hub_planning_tables(model.folder, hub.id, model.alert_only, profile)
        local = hub_local_profile(model.folder, hub, profile, load_prices(profile.prices))
        self.car_cost_per_km = local.car_cost_per_km
        outing_list = (
            build_trips_cached(self.tables, local, hub_folder(model.folder, hub.id)) if use_saved_outings else None
        )
        self.problem = BigYearProblem(self.tables, local, outing_list=outing_list)
        index_of = {name: number for number, name in enumerate(model.species_names)}
        self.species_index = numpy.array([index_of[name] for name in self.tables.species_names()], dtype=int)
        self.hotspot_names = self.problem.hotspot_names
        self.big_year_profile = profile

    def point_trip(self, point):
        return point_trip(self.hub, self.big_year_profile, point, self.car_cost_per_km)


class HubLocals:
    """The hubs' regional planners, each built when first needed."""

    def __init__(self, model, profile, use_saved_outings=True):
        self.model = model
        self.profile = profile
        self.use_saved_outings = use_saved_outings
        self.built = {}

    def get(self, hub_number):
        if hub_number not in self.built:
            self.built[hub_number] = HubLocal(self.model, hub_number, self.profile, self.use_saved_outings)
        return self.built[hub_number]


def plan_days(
    local,
    week,
    number_of_days,
    seen,
    weights,
    done=(),
    alerts=(),
    detection=ASSUMED_DETECTION_PROBABILITY,
    max_hours=None,
    money_left=None,
    first_day_hours=None,
):
    """Plan the rest of a stay: one outing a day for number_of_days days, fewer if nothing more adds anything.

    Each day's outing has the largest f_s-weighted gain (Eq. 4 with App. B's weights), alerted birds included.

    Args:
        week: the planner week.
        seen: True/False per model species (the year list plus today's).
        weights: f_s per model species, the chance the rest of the year's plan misses it (1 with no plan after this).
        done: hotspot rows already birded on this stay; the guard keeps away from them.
        alerts: ContinentalAlert at this hub.
        detection: the chance of finding an alerted bird that is there (d, Sec. 2).
        max_hours: only outings this short (CORRIDOR_HOURS on a day on the road).
        money_left: the most these days' outings may cost together, or None. The days get the money the plan set
            aside for them plus the plan's slack, so a year never goes over budget.
        first_day_hours: the longest outing today (the hours from leaving to back at base); later days keep the
            profile's.

    Returns:
        A list of days, today's first: {"trip", "stops", "hotspots", "hours", "money", "expected_new_species",
        "targets", "alerts", "chase_only"}.
    """
    problem = local.problem
    if problem.number_of_trips == 0:
        return []
    q = problem.trip_probabilities_by_week[week]  # [trip, local species]
    worth = (~seen[local.species_index]).astype(float) * weights[local.species_index]
    missing = numpy.ones(len(local.species_index))
    passes = problem.trips_passing_guard(list(done))
    clean = outings_without_dead_stops(problem, week, getattr(local, "big_year_profile", None))
    if clean is not None:
        passes = passes & clean
    if max_hours is not None:
        passes = passes & (problem.trip_hours <= max_hours + 1e-9)
    # Alerted birds at this hub not yet on the list: [alert, chance still to find it, trips that reach it].
    open_alerts = []
    for alert in alerts:
        if (
            alert.hub == local.hub_number
            and not seen[alert.species]
            and (alert.hotspot is not None or alert.point is not None)
        ):
            trips = numpy.zeros(problem.number_of_trips, dtype=bool)
            if alert.hotspot is not None:
                trips[problem.trips_visiting_hotspot.get(alert.hotspot, [])] = True
            open_alerts.append([alert, 1.0, trips])
    visited = set(done)
    days = []
    for day in range(number_of_days):
        if money_left is not None:
            passes = passes & (problem.trip_costs <= money_left + 1e-9)
        allowed, hours_now = passes, max_hours
        if day == 0 and first_day_hours is not None:
            allowed = passes & (problem.trip_hours <= first_day_hours + 1e-9)
            hours_now = first_day_hours if max_hours is None else min(max_hours, first_day_hours)
        gains = (q @ (worth * missing).astype(numpy.float32)).astype(float)
        for entry in open_alerts:
            alert, still, trips = entry
            gains = gains + trips * (still * alert.probability_present * detection * weights[alert.species])
        gains = numpy.where(allowed, gains, -numpy.inf)
        trip = int(numpy.argmax(gains))
        best_gain = gains[trip]
        # A chase only: back to an alerted bird's hotspot already birded on this stay (its one-stop outing), or to a
        # bird at a point. Only the bird counts, since a repeat visit mostly finds the same regular birds.
        chase = None
        for number, entry in enumerate(open_alerts):
            alert, still, trips = entry
            value = still * alert.probability_present * detection * weights[alert.species]
            if alert.hotspot is not None and alert.hotspot in visited:
                one_stop = [
                    t
                    for t in problem.trips_visiting_hotspot.get(alert.hotspot, [])
                    if len(problem.trips[t].hotspot_indices) == 1
                ]
                if not one_stop or (hours_now is not None and problem.trip_hours[one_stop[0]] > hours_now + 1e-9):
                    continue
                option = {
                    "trip": one_stop[0],
                    "stops": [problem.hotspot_names[alert.hotspot]],
                    "hotspots": [alert.hotspot],
                    "hours": float(problem.trip_hours[one_stop[0]]),
                    "money": float(problem.trip_costs[one_stop[0]]),
                }
            elif alert.point is not None:
                found = local.point_trip(alert.point)
                if found is None or (hours_now is not None and found["hours"] > hours_now + 1e-9):
                    continue
                option = {
                    "trip": None,
                    "stops": ["Reported location ({:.4f}, {:.4f})".format(*alert.point)],
                    "hotspots": [],
                    "hours": found["hours"],
                    "money": found["money"],
                }
            else:
                continue
            if money_left is not None and option["money"] > money_left + 1e-9:
                continue
            if (
                value > 1e-9
                and (chase is None or value > chase[0])
                and (not numpy.isfinite(best_gain) or value > best_gain)
            ):
                chase = (value, number, option)
        if chase is not None:
            value, number, option = chase
            alert, still, trips = open_alerts[number]
            found = still * alert.probability_present * detection
            option.update(
                {
                    "expected_new_species": found,
                    "targets": [],
                    "chase_only": True,
                    "alerts": [{"species": int(alert.species), "chance": float(found)}],
                }
            )
            open_alerts[number][1] = still * (1 - alert.probability_present * detection)
            days.append(option)
            if money_left is not None:
                money_left -= option["money"]
            continue
        if not numpy.isfinite(best_gain) or best_gain <= 1e-9:
            break
        chances = q[trip].astype(float) * missing
        expected = float((chances * (~seen[local.species_index])).sum())
        reached = []
        for entry in open_alerts:
            alert, still, trips = entry
            if trips[trip]:
                found = still * alert.probability_present * detection
                expected += found
                reached.append({"species": int(alert.species), "chance": float(found)})
                entry[1] = still * (1 - alert.probability_present * detection)
        targets = [
            (int(local.species_index[s]), float(chances[s]))
            for s in numpy.argsort(-chances)
            if chances[s] >= TARGET_MIN_CHANCE and not seen[local.species_index[s]]
        ]
        days.append(
            {
                "trip": trip,
                "stops": [problem.hotspot_names[stop] for stop in problem.trips[trip].hotspot_indices],
                "hotspots": list(problem.trips[trip].hotspot_indices),
                "hours": float(problem.trip_hours[trip]),
                "money": float(problem.trip_costs[trip]),
                "expected_new_species": expected,
                "targets": targets,
                "alerts": reached,
                "chase_only": False,
            }
        )
        missing = missing * (1 - q[trip].astype(float))
        if money_left is not None:
            money_left -= float(problem.trip_costs[trip])
        passes = passes & problem.trips_passing_guard(problem.trips[trip].hotspot_indices)
        visited.update(problem.trips[trip].hotspot_indices)
    return days


def plan_road_day(local, week, seen, weights, alerts=(), detection=ASSUMED_DETECTION_PROBABILITY, money_left=None):
    """A day on the road: the best short outing at the hub the route passes that day, or None."""
    days = plan_days(
        local,
        week,
        1,
        seen,
        weights,
        alerts=alerts,
        detection=detection,
        max_hours=CORRIDOR_HOURS,
        money_left=money_left,
    )
    return days[0] if days else None
