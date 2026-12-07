"""The Big Year situation: where the birder is in the year, read and checked (as `bigbird/situation.py`).

A continental situation file is JSON with these keys:

    date                          today, e.g. "2026-11-20"
    species_seen, ebird_data_file the year list (names, 4-letter codes, or eBird's "Download My Data" CSV)
    budget_remaining_dollars      money left (default: the profile's annual budget)
    expenses_file                 instead, a CSV of this year's spending: date, category (EXPENSE_CATEGORIES),
                                  dollars, estimated_dollars (optional), note (optional)
    days_away_used                nights away from home so far this year
    location                      "home" or a hub id
    away_since, flown             if away: the date the trip started, and whether the birder flew here
    car_at, rental_since          if away: where the own car is ("home", the default after a flight, or a hub id), and
                                  the date the rental was picked up (default away_since)
    stay                          if on a stay this week: {"hub", "done", "days_left", "seen_today", "flight_days"}
    alerts                        [{"species", "hub" or "latitude" and "longitude", "hotspot" (optional),
                                  "first_reported", "last_reported", "missed_on"}]
    trips_taken                   trips already over this year (default 0)

With an expenses file, money left is the annual budget less every row's dollars, and each category with estimates gets
a factor, its dollars over its estimates, that multiplies its future prices: spending 10% over on fares makes the
plan's fares 10% dearer. Every mistake is a ValueError of one line saying what to fix.
"""

import csv
import datetime
import math
import os

import numpy

from bigbird.continental.hubs import assign_points_to_hubs
from bigbird.continental.model import MOST_DAYS_A_WEEK, ContinentalModel, hub_planning_tables
from bigbird.continental.planner import COST_CATEGORIES, ContinentalProblem, ContinentalState
from bigbird.continental.rarities import ContinentalAlert
from bigbird.continental.stay import point_trip
from bigbird.inputs import day_number, year_and_week
from bigbird.situation import (
    DAYS_AHEAD,
    is_one_species,
    match_hotspot_names,
    match_names,
    nearest_hotspot,
    species_from_ebird_data_file,
    unmatched_text,
)

EXPENSE_CATEGORIES = COST_CATEGORIES + ["other"]
SITUATION_KEYS = [
    "_about",
    "date",
    "species_seen",
    "ebird_data_file",
    "budget_remaining_dollars",
    "expenses_file",
    "days_away_used",
    "location",
    "away_since",
    "flown",
    "car_at",
    "rental_since",
    "stay",
    "alerts",
    "trips_taken",
]
ALERT_KEYS = ["species", "hub", "latitude", "longitude", "hotspot", "first_reported", "last_reported", "missed_on"]


def read_expenses(filename, year):
    """The birder's expenses: {"spent", "rows", "factors": {category: factor}, "estimated_rows": {category: rows}}."""
    try:
        with open(filename, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
    except OSError as error:
        raise ValueError("expenses_file: cannot read {} ({})".format(filename, error.strerror)) from None
    spent, actual, estimated, counted = 0.0, {}, {}, {}
    for number, row in enumerate(rows, 2):
        where = "expenses_file {} line {}".format(os.path.basename(filename), number)
        if None in row:
            raise ValueError(
                '{}: more fields than the header (a comma in a number? write 1000 or "$1,000")'.format(where)
            )
        row = {(key or "").strip(): (value or "").strip() for key, value in row.items()}
        if not row.get("date") and not row.get("dollars"):
            continue  # an empty line
        try:
            date = datetime.date.fromisoformat(row.get("date", ""))
        except ValueError:
            raise ValueError("{}: date '{}' is not like 2026-03-14".format(where, row.get("date", ""))) from None
        if date.year != year:
            raise ValueError("{}: {} is not in {}".format(where, row["date"], year))
        category = row.get("category", "").lower()
        if category not in EXPENSE_CATEGORIES:
            raise ValueError(
                "{}: category '{}' is not one of {}".format(
                    where, row.get("category", ""), ", ".join(EXPENSE_CATEGORIES)
                )
            )
        try:
            dollars = float(row.get("dollars", "").replace("$", "").replace(",", ""))
            estimate = row.get("estimated_dollars", "").replace("$", "").replace(",", "")
            estimate = float(estimate) if estimate else None
        except ValueError:
            raise ValueError("{}: dollars and estimated_dollars must be numbers".format(where)) from None
        if dollars < 0 or (estimate is not None and estimate <= 0):
            raise ValueError("{}: dollars must be 0 or more and estimated_dollars more than 0".format(where))
        spent += dollars
        if estimate is not None and category in COST_CATEGORIES:
            actual[category] = actual.get(category, 0.0) + dollars
            estimated[category] = estimated.get(category, 0.0) + estimate
            counted[category] = counted.get(category, 0) + 1
    factors = {category: actual[category] / estimated[category] for category in estimated}
    return {"spent": spent, "rows": len(rows), "factors": factors, "estimated_rows": counted}


def check_situation(situation, model):
    if not isinstance(situation, dict):
        raise ValueError("the situation must be one JSON object {...}")
    for key in situation:
        if key not in SITUATION_KEYS:
            raise ValueError("unknown key '{}' in the situation; allowed: {}".format(key, ", ".join(SITUATION_KEYS)))
    if "date" not in situation:
        raise ValueError('the situation needs a "date", e.g. "2026-11-20"')
    datetime.date.fromisoformat(situation["date"])
    location = situation.get("location", "home")
    hub_ids = [hub.id for hub in model.hubs]
    if location != "home" and location not in hub_ids:
        raise ValueError("location '{}' is not \"home\" or a hub id".format(location))
    if "expenses_file" in situation and "budget_remaining_dollars" in situation:
        raise ValueError("give budget_remaining_dollars or expenses_file, not both (the expenses say what is left)")
    if situation.get("car_at", "home") != "home" and situation["car_at"] not in hub_ids:
        raise ValueError("car_at '{}' is not \"home\" or a hub id".format(situation["car_at"]))
    if situation.get("rental_since"):
        datetime.date.fromisoformat(situation["rental_since"])
    stay = situation.get("stay")
    if stay is not None:
        if not isinstance(stay, dict) or stay.get("hub") not in hub_ids:
            raise ValueError('"stay" needs the "hub" id of this week\'s stay')
    for number, alert in enumerate(situation.get("alerts", [])):
        where = "alert {} ({})".format(number + 1, alert.get("species", "no species"))
        for key in alert:
            if key not in ALERT_KEYS:
                raise ValueError("{}: unknown key '{}'".format(where, key))
        if "species" not in alert or "first_reported" not in alert:
            raise ValueError('{}: needs "species" and "first_reported"'.format(where))
        if "hub" not in alert and not ("latitude" in alert and "longitude" in alert):
            raise ValueError('{}: needs "hub" or "latitude" and "longitude"'.format(where))
        if "hub" in alert and alert["hub"] not in hub_ids:
            raise ValueError("{}: hub '{}' is not in the catalog".format(where, alert["hub"]))


def stay_flight_days(situation, today):
    """The day numbers of a stay that are flights: travel only, no outing.

    They are the stay's "flight_days", and today when the birder flew from home today.
    """
    stay = situation.get("stay") or {}
    days = set(day_number(date) for date in stay.get("flight_days", []))
    if (
        situation.get("flown")
        and situation.get("location", "home") != "home"
        and situation.get("away_since")
        and day_number(situation["away_since"]) == today
    ):
        days.add(today)
    return days


def read_continental_situation(model_folder, profile, situation, model=None):
    """Read everything and build the problem and today's state, as a dict (like bigbird/situation.py read_situation)."""
    model = model or ContinentalModel(model_folder, profile)
    check_situation(situation, model)
    date = datetime.date.fromisoformat(situation["date"])
    today = date.toordinal()
    year, week = year_and_week(situation["date"])
    expenses = read_expenses(situation["expenses_file"], year) if situation.get("expenses_file") else None
    problem = ContinentalProblem(
        model,
        profile,
        year,
        os.path.join(model_folder, "hub_travel"),
        cost_factors=expenses["factors"] if expenses else None,
    )

    # The year list
    names = set(situation.get("species_seen", []))
    updated = None
    if "ebird_data_file" in situation:
        from_file, updated = species_from_ebird_data_file(situation["ebird_data_file"], date)
        names |= from_file
    stay = situation.get("stay")
    if stay is not None:
        names |= set(stay.get("seen_today", []))
    matched, unmatched = match_names(
        sorted(name for name in names if is_one_species(name)), model.species_names, use_codes=True
    )
    seen = numpy.zeros(model.number_of_species(), dtype=bool)
    for name in matched:
        seen[model.species_names.index(name)] = True

    # Where the birder is
    location = (
        problem.home
        if situation.get("location", "home") == "home"
        else int(problem.location_of_hub[model.hub_number(situation["location"])])
    )
    away_since = (
        day_number(situation["away_since"]) if situation.get("away_since") and location != problem.home else None
    )
    if location != problem.home and away_since is None:
        away_since = today
    rental_since = None
    if situation.get("flown") and location != problem.home:
        rental_since = day_number(situation["rental_since"]) if situation.get("rental_since") else away_since
    car_at = None  # planner.py CarState.of: home after a flight, else with the birder
    if location != problem.home and situation.get("car_at"):
        car_at = (
            problem.home
            if situation["car_at"] == "home"
            else int(problem.location_of_hub[model.hub_number(situation["car_at"])])
        )

    # The alerts, each with the chance the bird is still there today (the nightly model)
    alerts = []
    descriptions = []
    rarities = model.rarities
    for alert_input in situation.get("alerts", []):
        species_matched, species_unmatched = match_names([alert_input["species"]], model.species_names, use_codes=True)
        if species_unmatched:
            raise ValueError("alert: species not in the model: {}".format(unmatched_text(species_unmatched)))
        species = model.species_names.index(species_matched[0])
        if "hub" in alert_input:
            hub = model.hub_number(alert_input["hub"])
        else:
            hub = int(assign_points_to_hubs(model.hubs, [alert_input["latitude"]], [alert_input["longitude"]])[0])
            if hub < 0:
                descriptions.append({"species": species_matched[0], "out_of_hubs": True})
                continue
        # Where in the hub: a hotspot named, or the hub's hotspot within SAME_TRIP_KM of the coordinates, or the point
        # itself if a round trip from the base fits a day. An alert with only a hub is "where unknown" and is not
        # planned for.
        hotspot, point, where = None, None, None
        if model.packages[hub] is None:
            where = "hub_not_built"
        else:
            tables = hub_planning_tables(model.folder, model.hubs[hub].id, model.alert_only)
            if alert_input.get("hotspot"):
                rows, missing = match_hotspot_names([alert_input["hotspot"]], tables.hotspots)
                if missing:
                    raise ValueError(
                        "alert for {}: '{}' is not a hotspot of hub {}: {}".format(
                            alert_input["species"], alert_input["hotspot"], model.hubs[hub].id, unmatched_text(missing)
                        )
                    )
                hotspot = rows[0]
            elif "latitude" in alert_input:
                hotspot = nearest_hotspot(
                    tables.hotspots, float(alert_input["latitude"]), float(alert_input["longitude"])
                )
                if hotspot is None:
                    point = (float(alert_input["latitude"]), float(alert_input["longitude"]))
                    if point_trip(model.hubs[hub], profile, point) is None:
                        where = "out_of_reach_from_base"
            else:
                where = "where_unknown"
        first = day_number(alert_input["first_reported"])
        last = day_number(alert_input.get("last_reported", alert_input["first_reported"]))
        if not first <= last <= today:
            raise ValueError(
                "alert for {}: expected first_reported <= last_reported <= date".format(species_matched[0])
            )
        missed = [day_number(day) for day in alert_input.get("missed_on", [])]
        observed = max(last, today - 1)
        description = {
            "species": species_matched[0],
            "species_number": species,
            "hub": hub,
            "hotspot": hotspot,
            "point": point,
            "where": where,
            "first_reported": alert_input["first_reported"],
            "last_reported": last,
            "on_list": bool(seen[species]),
        }
        if rarities is not None and not seen[species] and where is None:
            if last == today:
                belief = rarities.belief_on_trip_day(first, last, today, today)  # reported today: it is there
            else:
                belief = rarities.belief_on_trip_day(first, last, today, observed, missed)
            chance_by_day = []
            for day in range(today, today + DAYS_AHEAD + 1):
                chance = (
                    1.0 if day == last else float(rarities.belief_on_trip_day(first, last, day, observed, missed).sum())
                )
                chance_by_day.append((day, chance))
            description["belief"] = belief
            description["chance_there_by_day"] = chance_by_day
            alerts.append(ContinentalAlert(None, species, hub, hotspot, belief, point))
        descriptions.append(description)

    budget = situation.get("budget_remaining_dollars", profile.annual_budget_dollars)
    if expenses is not None and profile.has_money_limit():
        budget = profile.annual_budget_dollars - expenses["spent"]
    budget = math.inf if (budget is None or not profile.has_money_limit()) else float(budget)
    days_left = (
        math.inf if profile.max_days_away is None else profile.max_days_away - situation.get("days_away_used", 0)
    )
    week_used = stay is not None
    # On a stay, the plan starts the day after it, since the stay's days are the today screen's. What those days still
    # cost (the package's outings and the nights beyond the profile's lodging) is set aside as stay_reserve.
    first_day = today
    stay_reserve = 0.0
    if stay is not None:
        if stay.get("days_left") is not None:
            first_day = today + max(int(stay["days_left"]), 1)
        else:
            first_day = max([date for date in problem.dates_by_week[week] if date >= today] or [today]) + 1
        # A flight out after today ends the stay; the plan's leg leaves that day.
        leaving = [date for date in stay_flight_days(situation, today) if today < date < first_day]
        if leaving:
            first_day = min(leaving)
        stay_hub = model.hub_number(stay["hub"])
        stay_dates = [date for date in problem.dates_by_week[week] if today <= date < first_day]
        if stay_dates and model.packages[stay_hub] is not None and profile.has_money_limit():
            stay_reserve = float(problem.package_money[stay_hub][week, 0, min(len(stay_dates), MOST_DAYS_A_WEEK) - 1])
            if location != problem.home:
                stay_reserve += problem.stay_lodging_extra(stay_hub, stay_dates)
            budget -= stay_reserve
    state = ContinentalState(
        week,
        budget,
        days_left,
        location,
        seen,
        tuple(alerts),
        rental_since,
        away_since,
        first_day=first_day,
        week_used=week_used,
        car_at=car_at,
        stayed_until=first_day - 1 if stay is not None else None,
        trips_taken=int(situation.get("trips_taken", 0)),
    )
    return {
        "date": date,
        "today": today,
        "model": model,
        "problem": problem,
        "state": state,
        "situation": situation,
        "unmatched_names": unmatched,
        "year_list_updated": updated,
        "alerts": descriptions,
        "stay": stay,
        "expenses": expenses,
        "stay_reserve": stay_reserve,
        "flight_days": stay_flight_days(situation, today),
    }
