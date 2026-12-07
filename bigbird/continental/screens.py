"""The Big Year screens as plain data: numbers, names, ISO dates and outcome codes, never sentences.

As `bigbird/screens/` does for the regional tool; the terminal (recommend.py) and the website lay them out.

    season(info)        this week's decision and the plan for the rest of the year, stay by stay
    today(info)         at a hub: today's outing and the rest of the stay (the regional planner, daily)
    chase(info, name)   an alerted bird: the plan that goes for it now against the plan without it
"""

import csv
import os

import numpy

from bigbird.continental.model import own_week_checklists
from bigbird.continental.planner import Stay, week_stays, week_value
from bigbird.continental.stay import HubLocal, plan_days
from bigbird.inputs import NUMBER_OF_WEEKS

# A chase is worth it when it adds more than CHASE_MARGIN species by Dec 31, as on the regional screens.
from bigbird.screens.alerts import EXTRA_TRIP_MARGIN as CHASE_MARGIN
from bigbird.screens.outing import TARGET_MIN_CHANCE, TARGETS_SHOWN
from bigbird.situation import iso_day, match_hotspot_names

CHASE_VERDICTS = [
    "on_plan",
    "worth_it",
    "not_worth_it",
    "cannot",
    "out_of_hubs",
    "on_list",
    "where_unknown",
    "out_of_reach_from_base",
    "hub_not_built",
]


def location_name(problem, location):
    return "home" if location == problem.home else problem.hubs[location].name


def expected_by_stay(problem, state, plan):
    """The new species each stay adds in date order, with the road days that lead to it, summing to the plan's value.

    Returns:
        {(stay week, its place among that week's stays): expected new species}.
    """
    by_stay = {}
    before = 0.0
    kept = {}
    for week in sorted(plan):
        stays = week_stays(plan[week])
        for number in range(len(stays)):
            kept[week] = week_value(stays[: number + 1])
            value = problem.evaluate(kept, state).value
            by_stay[(week, number)] = value - before
            before = value
    return by_stay


def stay_targets(problem, state, stay, week):
    """A stay's targets: the species not on the list with at least TARGET_MIN_CHANCE over its days."""
    packages = problem.model.packages[stay.hub]
    chances = packages.cumulative[week, stay.package, stay.days - 1]
    found = [
        (problem.model.species_names[packages.species_index[k]], float(chances[k]))
        for k in numpy.argsort(-chances)
        if chances[k] >= TARGET_MIN_CHANCE and not state.species_seen[packages.species_index[k]]
    ]
    return [{"species": name, "chance": chance} for name, chance in found[:TARGETS_SHOWN]], len(found)


# A trip outing lists every target at TARGET_MIN_CHANCE or more; a busy coast in winter has about 130.
TRIP_TARGETS_LISTED = 200


def stay_outings(problem, state, stay, week, dates, stay_total):
    """A stay's outings day by day, from its package, so the trip page shows what the plan counted.

    "new" splits the stay's expected new species over its days by what each day adds to the days before, so the days
    add up to the stay. A day's targets are the species not on the list it finds at TARGET_MIN_CHANCE or more, given
    the days before have not.

    Returns:
        One row per stay day: {"date", "stops" (None for a day the package leaves idle), "hours", "money", "new",
        "targets", "targets_more", ...}.
    """
    packages = problem.model.packages[stay.hub]
    where = hotspot_places(problem.model.folder, problem.hubs[stay.hub].id)
    cumulative = packages.cumulative[week, stay.package]  # [day, hub species]
    open_ = ~state.species_seen[packages.species_index]
    names = problem.model.species_names
    before = numpy.zeros(cumulative.shape[1])
    rows, adds = [], []
    for day in range(stay.days):
        now = cumulative[day]
        adds.append(float(((now - before) * open_).sum()))
        with numpy.errstate(divide="ignore", invalid="ignore"):
            alone = numpy.where(before < 1.0, (now - before) / (1.0 - before), 0.0)  # the day's own chance
        order = [k for k in numpy.argsort(-alone) if open_[k] and alone[k] >= TARGET_MIN_CHANCE]
        money_before = float(packages.money[week, stay.package, day - 1]) if day > 0 else 0.0
        stops = packages.stops(week, stay.package, day)
        rows.append(
            {
                "date": iso_day(dates[day]) if day < len(dates) else None,
                "stops": stops,
                "places": [where[name] for name in stops if name in where] if stops else [],
                "thin": thin_stops(problem.model.folder, problem.hubs[stay.hub].id, week, stops),
                "hours": float(packages.hours[week, stay.package, day]),
                "money": float(packages.money[week, stay.package, day]) - money_before,
                "targets": [
                    {"species": names[packages.species_index[k]], "chance": round(float(alone[k]), 3)}
                    for k in order[:TRIP_TARGETS_LISTED]
                ],
                "targets_more": max(len(order) - TRIP_TARGETS_LISTED, 0),
            }
        )
        before = now
    total = sum(adds)
    for row, add in zip(rows, adds):
        row["new"] = stay_total * add / total if total > 0 else 0.0
    return rows


PLACES = {}


def hotspot_places(folder, hub_id):
    """A hub's hotspots by name, {name: {"name", "latitude", "longitude"}}, read once per hub.

    The trip page links each outing to a map by coordinates, since a name can match the wrong place.
    """
    key = (folder, hub_id)
    if key not in PLACES:
        places = {}
        with open(os.path.join(folder, "hubs", hub_id, "hotspots.csv"), newline="") as handle:
            for row in csv.DictReader(handle):
                places[row["name"]] = {
                    "name": row["name"],
                    "latitude": round(float(row["latitude"]), 5),
                    "longitude": round(float(row["longitude"]), 5),
                }
        PLACES[key] = places
    return PLACES[key]


THIN_OWN_WEEK = 5
OWN_WEEK = {}


def thin_stops(folder, hub_id, week, stops):
    """The numbers (1, 2, ...) of an outing's stops with fewer than THIN_OWN_WEEK checklists of their own that week.

    Their chances lean on other weeks and nearby hotspots, and on real 2025 checklists such stops found less than
    forecast, so the outing card says so. Read once per hub.
    """
    if not stops:
        return []
    key = (folder, hub_id)
    if key not in OWN_WEEK:
        counts = os.path.join(folder, "hubs", hub_id, "checklist_counts.npy")
        if not os.path.exists(counts):  # tables without counts (some toy models): nothing to mark
            OWN_WEEK[key] = ({}, None)
            return []
        with open(os.path.join(folder, "hubs", hub_id, "hotspots.csv"), newline="") as handle:
            names = [row["name"] for row in csv.DictReader(handle)]
        own = own_week_checklists(numpy.load(counts))
        row_of = {}
        for row, name in enumerate(names):
            row_of.setdefault(name, row)
        OWN_WEEK[key] = (row_of, own)
    row_of, own = OWN_WEEK[key]
    return [
        number + 1 for number, name in enumerate(stops) if name in row_of and own[row_of[name], week] < THIN_OWN_WEEK
    ]


def leg_data(problem, leg):
    """A leg as the screens show it. "boat_via" is the gateway's name when the leg also takes the boat to an island."""
    gateway = problem.legs.boat_leg(leg["from"], leg["to"])
    return {
        "from": location_name(problem, leg["from"]),
        "to": location_name(problem, leg["to"]),
        "mode": leg["mode"],
        "boat_via": None if gateway is None else location_name(problem, gateway),
        "dates": [iso_day(day) for day in leg["dates"]],
        "money": leg["money"],
        "estimated": bool(problem.legs.estimated[leg["from"], leg["to"]]),
        "hours": float(leg.get("hours", 0.0)),
        "day": iso_day(leg_day(leg)) if "day" in leg or leg["dates"] else None,
    }


def leg_day(leg):
    """The date a leg is travelled: its first day, or for a short drive the day it shares."""
    return leg["dates"][0] if leg["dates"] else leg["day"]


def cost_sources(problem):
    """What the plan's costs are based on by category: "table" or what stands in for one; None without price tables."""
    prices = problem.prices
    if prices is None:
        return None
    return {
        "fares": "table" if prices.fares else "formula",
        "lodging": "table" if prices.lodging_by_hub else "profile",
        "gas": "table" if prices.gas else "baseline",
        "rental": "table" if prices.rentals else "profile",
    }


def trip_data(problem, route):
    """The plan's trips away with what each costs by category, to log against what is spent."""
    trips = []
    for trip in route.trips:
        if not trip["weeks"] and sum(trip["money"].values()) == 0:
            continue
        trips.append(
            {
                "weeks": [week + 1 for week in trip["weeks"]],
                "hubs": [problem.hubs[hub].name for hub in trip["hubs"]],
                "nights": trip["nights"],
                "money": dict(trip["money"]),
                "total": sum(trip["money"].values()),
            }
        )
    return trips


def season(info, plan_and_route=None):
    """Screen 1, the season: this week's decision and the plan for the rest of the year."""
    problem, state = info["problem"], info["state"]
    plan, route = plan_and_route or problem.plan_season(state)
    by_stay = expected_by_stay(problem, state, plan)
    end_of_week = max(problem.dates_by_week[state.week] or [info["today"]])
    stays = []
    previous_legs = 0
    for index, stay_info in enumerate(route.stays):
        stay = stay_info["stay"]
        week = stay_info["week"]
        number_in_week = sum(1 for other in route.stays[:index] if other["week"] == week)
        # The legs since the stay before, by their place in the route, since a short drive has no dates of its own.
        legs_in = route.legs[previous_legs : stay_info["legs_before"]]
        previous_legs = stay_info["legs_before"]
        targets, number_of_targets = stay_targets(problem, state, stay, week)
        packages = problem.model.packages[stay.hub]
        stays.append(
            {
                "week": week + 1,
                "hub": problem.hubs[stay.hub].id,
                "hub_name": problem.hubs[stay.hub].name,
                "at_home": stay_info["location"] == problem.home,
                "dates": [iso_day(d) for d in stay_info["dates"]],
                "days": stay.days,
                "package": int(stay.package),
                "legs_in": [leg_data(problem, leg) for leg in legs_in],
                "expected_new_species": by_stay[(week, number_in_week)],
                "targets": targets,
                "targets_more": number_of_targets - len(targets),
                "first_outing": packages.stops(week, stay.package, 0),
                "outings": []
                if stay_info["location"] == problem.home
                # Only a trip's page shows them.
                else stay_outings(problem, state, stay, week, stay_info["dates"], by_stay[(week, number_in_week)]),
            }
        )
    this_week = [stay for stay, stay_info in zip(stays, route.stays) if stay_info["dates"][0] <= end_of_week]
    travel_now = [leg_data(problem, leg) for leg in route.legs if leg_day(leg) <= end_of_week]
    alerts = []
    for description in info["alerts"]:
        if description.get("out_of_hubs") or description.get("on_list") or description.get("where"):
            code = (
                "out_of_hubs"
                if description.get("out_of_hubs")
                else ("on_list" if description.get("on_list") else description["where"])
            )
            alerts.append({"species": description["species"], "code": code})
            continue
        visit = [s for s in route.stays if s["stay"].hub == description["hub"]]
        entry = {
            "species": description["species"],
            "hub": problem.hubs[description["hub"]].name,
            "chance_there_today": description["chance_there_by_day"][0][1],
        }
        if visit:
            entry.update({"code": "in_plan", "date": iso_day(visit[0]["dates"][0])})
        else:
            entry["code"] = "not_in_plan"
        alerts.append(entry)
    return {
        "screen": "season",
        "date": info["date"].isoformat(),
        "week": state.week + 1,
        "location": location_name(problem, state.location),
        "year_list": int(state.species_seen.sum()),
        "unmatched": [typed for typed, suggestions in info["unmatched_names"]],
        "money_left": None if not problem.has_money_limit else state.budget_remaining + info.get("stay_reserve", 0.0),
        "this_week": this_week,
        "travel_this_week": travel_now,
        "stays": stays,
        "expected_by_dec31": route.value,
        "money_planned": route.money,
        "nights_away": route.nights_away,
        "days_used": route.days_used,
        "alerts": alerts,
        "feasible": route.feasible,
        "trips": trip_data(problem, route),
        "money_at_home": dict(route.at_home),
        "money_by_category": dict(route.money_by_category),
        "cost_sources": cost_sources(problem),
        "expenses": None
        if info.get("expenses") is None
        else dict(info["expenses"], factors=dict(problem.cost_factors)),
        "notes": ["average_ebirder", "assumed_costs" if problem.prices is None else "estimated_costs"]
        + (["estimated_times"] if any(leg["estimated"] for s in stays for leg in s["legs_in"]) else []),
    }


def today(info, plan_and_route=None, locals_=None, first_day_hours=None, outing_on_flight_day=False):
    """Screen 2, today at a hub: the regional planner on every day of a stay.

    Args:
        first_day_hours: today's outing at most this long (the website's "Back to base by"); None for the profile's.
        outing_on_flight_day: plan an outing today though a flight lands today, within first_day_hours.
    """
    problem, state = info["problem"], info["state"]
    stay = info["stay"]
    if stay is None:
        return {"screen": "today", "date": info["date"].isoformat(), "message": "not_on_a_stay"}
    hub = problem.model.hub_number(stay["hub"])
    plan, route = plan_and_route or problem.plan_season(state)
    weights = problem.future_missed(state, plan)
    local = locals_.get(hub) if locals_ is not None else HubLocal(problem.model, hub, problem.profile)
    done, unmatched_done = [], []
    if stay.get("done"):
        done, unmatched_done = match_hotspot_names(stay["done"], local.tables.hotspots)
    # The stay's days from today until state.first_day, without the days with a flight, which are travel only. With
    # outing_on_flight_day and first_day_hours, today is an outing day too, within those hours.
    flights = info.get("flight_days", set())
    if outing_on_flight_day and first_day_hours:
        flights = set(flights) - {info["today"]}
    if stay.get("days_left") is not None:
        stay_dates = list(range(info["today"], info["today"] + max(int(stay["days_left"]), 1)))
    else:
        stay_dates = [d for d in problem.dates_by_week[state.week] if info["today"] <= d < state.first_day] or [
            info["today"]
        ]
    leaving = [d for d in flights if d > info["today"]]
    stay_dates = [d for d in stay_dates if not leaving or d <= min(leaving)]  # nothing after a flight out
    outing_dates = [d for d in stay_dates if d not in flights]
    if not outing_dates:
        return {
            "screen": "today",
            "date": info["date"].isoformat(),
            "hub": problem.hubs[hub].name,
            "message": "flying_today",
            "done": [],
            "not_matched": [],
            "days": [],
            "expected_rest_of_stay": 0.0,
            "next_stay": None,
        }
    # The money for the rest of this stay's outings: what the rest of the year's plan leaves.
    allowance = (
        max(state.budget_remaining - route.money, 0.0) + info.get("stay_reserve", 0.0)
        if problem.has_money_limit
        else None
    )
    days = plan_days(
        local,
        state.week,
        len(outing_dates),
        state.species_seen,
        weights,
        done,
        state.alerts,
        problem.detection_probability,
        money_left=allowance,
        first_day_hours=first_day_hours,
    )
    # The year with these days: per species not on the list, 1 - (1 - the chance the rest of this stay finds it) x f_s.
    # Adding the stay's number to the plan's would count a bird both could find twice.
    q = local.problem.trip_probabilities_by_week[state.week]
    rest_missing = numpy.ones(problem.number_of_species)
    for day in days:
        if day["trip"] is not None and not day.get("chase_only"):
            rest_missing[local.species_index] *= 1.0 - q[day["trip"]].astype(float)
        for alert in day["alerts"]:
            rest_missing[alert["species"]] *= 1.0 - alert["chance"]
    by_dec31 = float(((~state.species_seen) * (1.0 - rest_missing * weights)).sum())
    names = problem.model.species_names
    out = []
    for number, day in enumerate(days):
        out.append(
            {
                "day": number + 1,
                "date": iso_day(outing_dates[number]),
                "stops": day["stops"],
                "hours": day["hours"],
                "money": day["money"],
                "thin": thin_stops(problem.model.folder, problem.hubs[hub].id, state.week, day["stops"]),
                "expected_new_species": day["expected_new_species"],
                "targets": [{"species": names[s], "chance": c} for s, c in day["targets"][:TARGETS_SHOWN]],
                "alerts": [{"species": names[a["species"]], "chance": a["chance"]} for a in day["alerts"]],
            }
        )
    return {
        "screen": "today",
        "date": info["date"].isoformat(),
        "hub": problem.hubs[hub].name,
        "message": "flying_today" if info["today"] in flights else None,
        "done": [local.hotspot_names[row] for row in done],
        "not_matched": [t for t, s in unmatched_done],
        "days": out,
        "expected_rest_of_stay": float(sum(d["expected_new_species"] for d in days)),
        "expected_by_dec31": by_dec31,
        "year_list": int(state.species_seen.sum()),
        "next_stay": next(
            ({"hub": problem.hubs[s["stay"].hub].name, "dates": [iso_day(d) for d in s["dates"]]} for s in route.stays),
            None,
        ),
    }


def chase(info, name=None):
    """Screen 3, chase cards: for each alerted bird (or the one named), the best plan that goes for it against the best.

    The chase is its earliest possible stay, this week or next, of 1 or 2 days. The verdict is "on_plan" when the plan
    already goes there within two weeks, "worth_it" when going adds more than CHASE_MARGIN to the objective by Dec 31,
    "not_worth_it" otherwise, and "cannot" when no such trip fits.
    """
    problem, state = info["problem"], info["state"]
    base_plan, base = problem.plan_season(state)
    cards = []
    for description in info["alerts"]:
        if name is not None and description["species"].lower() != name.lower():
            continue
        card = {"species": description["species"]}
        if description.get("out_of_hubs") or description.get("on_list") or description.get("where"):
            card["verdict"] = (
                "out_of_hubs"
                if description.get("out_of_hubs")
                else ("on_list" if description.get("on_list") else description["where"])
            )
            cards.append(card)
            continue
        hub = description["hub"]
        card.update(
            {
                "hub": problem.hubs[hub].name,
                "chance_there_by_day": [
                    {"date": iso_day(day), "chance": chance} for day, chance in description["chance_there_by_day"]
                ],
                "detection": problem.detection_probability,
            }
        )
        planned = [s for s in base.stays if s["stay"].hub == hub and s["week"] <= state.week + 1]
        best = None
        for week in [state.week, state.week + 1]:
            if week >= NUMBER_OF_WEEKS or (week == state.week and state.week_used) or not problem.hubs_allowed[hub]:
                continue
            for days in [1, 2]:
                for package in range(problem.model.packages[hub].cumulative.shape[1]):
                    plan, route = problem.plan_season(
                        state, fixed={week: Stay(hub, days, package)}, warm_start=base_plan
                    )
                    if route.feasible and (best is None or route.objective > best[1].objective):
                        best = (plan, route, week)
        if planned:
            stay_info = planned[0]
            card.update({"verdict": "on_plan", "arrival": iso_day(stay_info["dates"][0])})
        elif best is None:
            card["verdict"] = "cannot"
        else:
            plan, route, week = best
            stay_info = [s for s in route.stays if s["week"] == week][0]
            arrival = stay_info["dates"][0]
            by_day = dict(description["chance_there_by_day"])
            gain = route.objective - base.objective
            card.update(
                {
                    "verdict": "worth_it" if gain > CHASE_MARGIN else "not_worth_it",
                    "gain_by_dec31": gain,
                    "arrival": iso_day(arrival),
                    "chance_on_arrival": by_day.get(arrival, None),
                    "extra_money": route.money - base.money,
                    "travel": [leg_data(problem, leg) for leg in route.legs[: stay_info["legs_before"]]][-2:],
                }
            )
        cards.append(card)
    return {
        "screen": "chase",
        "date": info["date"].isoformat(),
        "cards": cards,
        "message": None if cards else ("no_alert_for" if name else "no_alerts"),
    }
