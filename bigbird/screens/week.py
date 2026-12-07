"""This week's screen (/week and the terminal's weekend) as data.

The week's outings with their targets, data and reasons, the other outings worth knowing, the alerts this week's
outings reach, and the rest of the year week by week (also the Year page's home-area rows). It makes one call of
the regional planner.
"""

import math

import numpy

from bigbird.inputs import STAY_HOME, day_number
from bigbird.screens.plan import (
    alert_chance_on_day,
    alerts_at,
    also_good,
    expected_by_week,
    footer_notes,
    outing_data,
    stops_of_week,
    warnings_of,
    week_of,
)
from bigbird.situation import iso_day, last_day_of_week

NOTHING_WORTH_SPECIES = 0.5  # under 0.5 expected new species: "nothing worth the trip" (assumed)


def weekend(situation_info, week_plan):
    """This week's screen as data.

    "outings" lists this week's planned outings in day order, each with its number and day; a later outing's
    numbers are given the earlier ones (stops_value with earlier_stops).
    """
    problem = situation_info["problem"]
    state = situation_info["state"]
    date = situation_info["date"]
    action = week_plan["action"]
    outings = week_plan["outings"]
    plan = week_plan["plan"]
    profile = problem.profile
    days = situation_info["trip_days"]
    defaulted = situation_info["trip_days_defaulted"]
    updated = situation_info["year_list_updated"]
    data = {
        "screen": "weekend",
        "date": date.isoformat(),
        "week": state.week + 1,
        "week_dates": week_of(state.week, date.year),
        "days_left_in_week": last_day_of_week(date.year, state.week) - date.toordinal() + 1,
        "profile": profile.name,
        "travel_mode": profile.travel_mode,
        "outing_hours_limit": profile.outing_hours_limit,
        "home": {"latitude": profile.home_latitude, "longitude": profile.home_longitude},
        "money_left": None if math.isinf(state.budget_remaining) else float(state.budget_remaining),
        "year_list": int(state.species_seen.sum())
        + len(situation_info["unmatched_names"])
        + len(situation_info.get("seen_elsewhere", [])),
        "year_list_in_tables": int(state.species_seen.sum()),
        "year_list_complete_up_to": updated.isoformat() if updated is not None else None,
        "alerts_in_range": len(
            [description for description in situation_info["alert_descriptions"] if "chase_trip" in description]
        ),
        "warnings": warnings_of(situation_info),
        "kind": "outing",
        "also_good": [],
        "nothing": None,
        "stay_home": None,
        "done": None,
        "no_day": None,
        "outings_per_week": problem.outings_per_week,
        "outings_this_week": problem.outings_allowed(state),
        "outings_done_this_week": state.outings_done_this_week,
        "done_this_week": [problem.hotspot_names[stop] for stop in state.hotspots_done_this_week],
        "trip_days": [
            {"day": iso_day(days[number]), "default": bool(defaulted[number])} for number in range(len(days))
        ],
        "outings": [],
        "no_second_outing": None,
        "week_boundary": situation_info["week_boundary"],
    }

    # With an outing already done this week, the trips still usable are those that share none of its hotspots.
    usable = None
    if problem.outings_allowed(state) > 1 and len(state.hotspots_done_this_week) > 0:
        usable = problem.trips_passing_guard(state.hotspots_done_this_week)

    # "Nothing worth the trip" depends only on this week's best affordable outing. Staying home to save money for
    # later is a different message.
    expected_this_week = problem.expected_new_species_this_week(state)
    affordable = numpy.array([problem.can_afford(state, a) for a in range(problem.number_of_trips)], dtype=bool)
    if usable is not None:
        affordable = affordable & usable
    best_any = int(numpy.argmax(numpy.where(affordable, expected_this_week, -1))) if affordable.any() else None
    later = [week for week in sorted(plan) if week > state.week]
    next_outing = None
    if len(later) > 0:
        next_outing = {"week": week_of(later[0], date.year), "stops": stops_of_week(problem, plan[later[0]])}
    if problem.outings_allowed(state) == 0 and state.outings_done_this_week == 0:
        # No outing done and no day at home left: every day left is on a trip, busy or skipped. This is not "done".
        data["kind"] = "no day"
        data["no_day"] = {"next_outing": next_outing}
    elif state.outings_done_this_week >= problem.outings_allowed(state):
        data["kind"] = "done"
        data["done"] = {"next_outing": next_outing}
    elif best_any is None or expected_this_week[best_any] < NOTHING_WORTH_SPECIES:
        data["kind"] = "nothing"
        data["nothing"] = {
            "best_outing": None if best_any is None else stops_of_week(problem, [best_any])[0],
            "best_expected": None if best_any is None else float(expected_this_week[best_any]),
            "next_outing": next_outing,
            "number_of_outings": problem.number_of_trips,
            "cheapest_trip": float(problem.trip_costs.min())
            if problem.has_money_limit
            and problem.number_of_trips > 0
            and state.budget_remaining <= problem.trip_costs.min()
            else None,
        }
    else:
        if action == STAY_HOME:
            data["kind"] = "stay home"
            data["stay_home"] = {
                "saved_for": next_outing,
                "value_by_dec31": float(week_plan["expected_new_species"]),
                "best_expected_now": float(expected_this_week[best_any]),
            }
        earlier_stops = []
        for number in range(len(outings)):
            option = outing_data(
                problem,
                situation_info,
                outings[number],
                plan,
                week_plan["expected_new_species"] if number == 0 else None,
                True,
                earlier_stops,
            )
            option["number"] = state.outings_done_this_week + number + 1
            option["day"] = iso_day(days[number])
            option["day_default"] = bool(defaulted[number])
            option["hours_limit"] = situation_info["trip_hours"][number]
            option["alerts_here"] = alerts_at(problem, situation_info, outings[number], days[number])
            data["outings"].append(option)
            earlier_stops = earlier_stops + list(problem.trips[outings[number]].hotspot_indices)
        if problem.outings_allowed(state) > 1 and 0 < len(outings) < len(days):  # fewer outings than the week allows
            data["no_second_outing"] = "saves_money" if problem.has_money_limit and len(later) > 0 else "nothing_more"
        for label, other in also_good(problem, state, action, outings[1:], usable):
            option = outing_data(problem, situation_info, other, plan, None, False)
            option["label"] = label
            option["day"] = iso_day(days[0]) if len(days) > 0 else data["date"]
            option["alerts_here"] = alerts_at(problem, situation_info, other, day_number(option["day"]))
            data["also_good"].append(option)

    data["alerts"] = []
    for description in situation_info["alert_descriptions"]:
        if "probability_there" not in description:
            continue
        on_outing = description.get("planned", False)  # this week's outing goes there (chase_verdicts)
        alert = {
            "species": description["species"],
            "scientific_name": situation_info["scientific_names"].get(description["species"]),
            "location": description["location"],
            "near": description.get("near"),
            "on_this_weeks_outing": on_outing,
            "can_chase": "chase_trip" in description,  # some affordable outing goes there
            "last_reported": description["last_reported"],
            "probability_there": description["probability_there"],
            "day": iso_day(description["belief_day"]),
            "verdict": description["verdict"],
        }
        if on_outing:
            # judged on the day of the outing that goes there (the chance falls every night)
            day = description["planned_day"]
            alert["day"] = iso_day(day)
            alert["probability_there"] = dict(description["probability_there_by_day"])[day]
        alert["reported_on_the_day"] = description["last_reported"] == alert["day"]
        alert["chance"] = alert_chance_on_day(
            description, day_number(alert["day"]), problem.alert_model.detection_probability
        )
        alert["first_reported"] = description["first_reported"]
        alert["spans_next_week"] = description["probability_there_by_day"][-1][0] > last_day_of_week(
            date.year, state.week
        )
        data["alerts"].append(alert)
    # the birds on this week's outings first; the rest keep the file's order
    data["alerts"] = sorted(data["alerts"], key=lambda alert: not alert["on_this_weeks_outing"])
    by_week = expected_by_week(problem, state, plan)
    data["rest_of_year"] = [
        {
            "week": week_of(week, date.year),
            "outings": [
                [problem.hotspot_names[stop] for stop in problem.trips[trip].hotspot_indices] for trip in plan[week]
            ],
            "expected_new_species": by_week[week],
        }
        for week in later
    ]
    # A stay-home week's reason in numbers: what the money buys now, and what the plan's next outing finds with it in
    # the week it is saved for (stay_home in JSON_FORMAT.md).
    if data["kind"] == "stay home" and len(later) > 0:
        data["stay_home"].update(
            {
                "cost_now": float(problem.trip_costs[best_any]),
                "expected_then": float(by_week[later[0]]),
                "cost_then": float(sum(problem.trip_costs[trip] for trip in plan[later[0]])),
                "same_outing": list(plan[later[0]]) == [best_any],
            }
        )
    data["expected_this_week"] = float(sum(outing["expected_new_species"] for outing in data["outings"]))
    data["expected_by_dec31"] = float(week_plan["expected_new_species"])
    data["money_planned"] = (
        float(sum(problem.trip_costs[trip] for week in plan for trip in plan[week]))
        if problem.has_money_limit
        else None
    )
    # in the data for --json only, not on the text screen
    data["out_of_reach"] = [
        {"hotspot": name, "reason": reason, "kind": kind} for name, reason, kind in problem.unreachable_hotspots
    ]
    data["notes"] = ["sensitive_species"]
    if any(trip.estimated for trip in problem.trips):
        data["notes"].append("estimated_times")
    data["footer"] = footer_notes(problem)
    return data
