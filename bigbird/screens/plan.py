"""The regional plan every page starts from.

load_and_plan and plan_with read the setup and plan this week with the receding-horizon greedy planner
(bigbird/planner.py, report Sec. 2.1 and 4.1). From the same plan come this week's outings in day order, each
alert's chase verdict, an outing's "why now" or "can wait" line, one outing as data, warnings and notes, and the
chance the plan finds each species by Dec 31. The pages' own screens are week.py, today.py and alerts.py.
"""

import datetime

import numpy

from bigbird.inputs import NUMBER_OF_WEEKS, STAY_HOME, load_profile, read_json
from bigbird.outings import HOURS_TOLERANCE
from bigbird.planner import AlertsInPlan, best_greedy_plan, hotspots_of_trips, trips_in_week
from bigbird.screens.outing import data_label, stops_value, target_keys, targets
from bigbird.situation import first_day_of_week, iso_day, last_day_of_week, read_situation, unmatched_as_data

SHORT_OUTING_HOURS = 4.0  # a "short morning": at most 4 hours door to door
WHY_NOW_SHARE = 0.5  # "why now": the target's best later chance is under half of now
YEAR_LIST_STALE_DAYS = 7  # warning: year list last updated more than 7 days before the date
TABLES_STALE_DAYS = 548  # warning: the tables' newest data more than 18 months before the date


def load_and_plan(tables_folder, profile_file, situation_file, hours=None, use_saved_outings=True):
    """Reads the profile and situation files and plans this week.

    Args:
        hours: replaces the profile's outing_hours_limit for this outing; None keeps it.
        use_saved_outings: reuse the saved outing list (outings.build_trips_cached); False builds it.

    Returns:
        (situation_info, week_plan).
    """
    profile = load_profile(profile_file)
    if hours is not None:
        if hours <= 0:
            raise ValueError("--hours must be positive")
        profile.outing_hours_limit = float(hours)
    try:
        situation = read_json(situation_file)
    except ValueError as error:
        raise ValueError("situation file {} is not valid JSON ({})".format(situation_file, error)) from None
    return plan_with(tables_folder, profile, situation, use_saved_outings)


def plan_with(tables_folder, profile, situation, use_saved_outings=True, year=None):
    """Plans this week from a UserProfile and a situation dict; the website plans from the saved setup this way.

    Args:
        year: the continental plan's say over home weeks, or None. {"weights": {table species index: f_s weight}
            (App. B), "week_caps": {week: most outings}, "week_more": {week: extra outings}}, set on
            BigYearProblem as species_weights, week_outings_cap and week_outings_more.

    Returns:
        (situation_info, week_plan).
    """
    situation_info = read_situation(tables_folder, profile, situation, use_saved_outings)
    if year is not None:
        problem = situation_info["problem"]
        if year.get("weights"):
            weights = numpy.ones(problem.number_of_table_species)
            for index, weight in year["weights"].items():
                if index < problem.number_of_table_species:
                    weights[index] = weight
            problem.species_weights = weights
        problem.week_outings_cap = dict(year.get("week_caps", {}))
        problem.week_outings_more = dict(year.get("week_more", {}))
    return situation_info, plan_this_week(situation_info)


def plan_this_week(situation_info):
    """The receding-horizon plan for the rest of the year, this week's outings from it, and the chase verdicts.

    Returns:
        {"outings": this week's planned trips in day order, "action": the first or STAY_HOME, "plan": {week:
        [trips]} for the rest of the year, "expected_new_species": its value by Dec 31 (Eq. 2)}.
    """
    problem = situation_info["problem"]
    state = situation_info["state"]
    plan, expected_total = best_greedy_plan(problem, state)
    outings = outings_in_day_order(problem, state, trips_in_week(plan, state.week))
    days = situation_info["trip_days"]
    action = outings[0] if len(outings) > 0 else STAY_HOME
    chase_verdicts(
        problem, state, outings, days, plan, situation_info["alert_descriptions"], situation_info["date"].year
    )
    return {"action": action, "outings": outings, "plan": plan, "expected_new_species": expected_total}


def outings_in_day_order(problem, state, outings):
    """Which of this week's two outings goes on the earlier day.

    The day does not matter for regular birds, whose chances are weekly. A rare bird's chance of still being there
    falls every night, so if only one outing reaches an alerted bird it goes first; otherwise the plan's first
    outing does. A day made shorter then takes the outing that fits it.
    """
    if len(outings) < 2:
        return outings

    def reaches_an_alert(trip):
        for alert in state.alerts:
            if not state.species_seen[alert.species] and alert.hotspot in problem.trips[trip].hotspot_indices:
                return True
        return False

    ordered = outings
    if reaches_an_alert(outings[1]) and not reaches_an_alert(outings[0]):
        ordered = [outings[1], outings[0]]
    # a day made shorter (state.hours_limits, in day order) takes the outing that fits it
    limits = state.hours_limits
    if limits is not None and any(problem.trip_hours[ordered[k]] > limits[k] + HOURS_TOLERANCE for k in range(2)):
        ordered = [ordered[1], ordered[0]]
    return ordered


def chase_verdicts(problem, state, outings, days, plan, alert_descriptions, year):
    """Adds the plan's verdict to every alert in range.

    The plan already counts every alerted bird, weighted by its chance of still being there each week
    (planner.AlertsInPlan), so the verdict is the plan's own: "on_plan" when this week's outing visits the bird's
    hotspot. Otherwise the verdict says why not, without promising the bird for later: "saves_money" (the plan
    stays home to save money), "later_visit" (it goes there in a later week, with the chance the bird is still
    there then), or "not_in_plan". "out_of_reach" and "cannot_afford" are for birds no affordable outing reaches.

    For a bird some affordable outing reaches, the description also gets "chase_trip" (the planned outing, or this
    week's affordable outing there with the most expected new species) and "planned"; a planned bird also gets
    "planned_outing" (its index in outings) and "planned_day".

    Args:
        outings, days: this week's planned trips and their days (plan_this_week).
    """
    expected_this_week = problem.expected_new_species_this_week(state)
    later_outings = [week for week in sorted(plan) if week > state.week]
    by_week = None  # the plan's expected new birds week by week, computed when a verdict needs it
    for description in alert_descriptions:
        if "probability_there" not in description:
            continue  # already on the list
        hotspot = description["hotspot"]
        if hotspot not in problem.trips_visiting_hotspot:
            description["verdict"] = {"code": "out_of_reach"}
            continue
        through = [trip for trip in problem.trips_visiting_hotspot[hotspot] if problem.can_afford(state, trip)]
        if len(through) == 0:
            description["verdict"] = {"code": "cannot_afford"}
            continue
        planned = [
            number for number in range(len(outings)) if hotspot in problem.trips[outings[number]].hotspot_indices
        ]
        if len(planned) > 0:
            number = planned[0]
            description["chase_trip"] = outings[number]
            description["planned"] = True
            description["planned_outing"] = number  # in the order of `outings`
            description["planned_day"] = days[number] if number < len(days) else description["belief_day"]
            description["verdict"] = {
                "code": "on_plan",
                "day": iso_day(description["planned_day"]),
                "outing": None if problem.outings_allowed(state) == 1 else state.outings_done_this_week + number + 1,
            }
            continue
        best = through[0]
        for trip in through:
            if expected_this_week[trip] > expected_this_week[best]:
                best = trip
        description["chase_trip"] = best
        description["planned"] = False
        # A later visit comes with the chance the bird is still there then, so it is never presented as a promise.
        visits = [week for week in later_outings if hotspot in hotspots_of_trips(problem, plan[week])]
        visit = None
        if len(visits) > 0:
            weeks_ahead = visits[0] - state.week
            still_there = problem.alert_model.probability_present_in_coming_weeks(
                description["belief"], weeks_ahead + 1
            )
            visit = {"visit": week_of(visits[0], year), "still_there": float(still_there[weeks_ahead])}
        if len(outings) == 0 and problem.has_money_limit and len(later_outings) > 0:
            # the reason in numbers: what the chase costs, and what the plan's next outing finds in the week the
            # money is saved for
            if by_week is None:
                by_week = expected_by_week(problem, state, plan)
            verdict = {
                "code": "saves_money",
                "saved_for": week_of(later_outings[0], year),
                "visit": None,
                "cost": float(problem.trip_costs[best]),
                "expected_then": float(by_week[later_outings[0]]),
            }
            if visit is not None:
                verdict.update(visit)
        elif visit is not None:
            verdict = {"code": "later_visit"}
            verdict.update(visit)
        else:
            verdict = {"code": "not_in_plan"}
        description["verdict"] = verdict


def best_outing_this_week(problem, state, expected_this_week, allowed, excluded):
    """This week's affordable allowed trip, not in excluded, with the most expected new species, or None."""
    best = None
    for trip in range(problem.number_of_trips):
        if (
            not allowed[trip]
            or trip in excluded
            or not problem.can_afford(state, trip)
            or expected_this_week[trip] <= 0
        ):
            continue
        if best is None or expected_this_week[trip] > expected_this_week[best]:
            best = trip
    return best


def also_good(problem, state, chosen, also_excluded=(), usable=None):
    """The "other outings this week": up to two besides the recommendation, by this week's expected new species.

    The one with the most ("most_birds", or "next_most_birds" when it finds fewer than the recommendation), and the
    best outing of SHORT_OUTING_HOURS or less ("short") when the recommendation is longer. Only the plan is valued
    over the year; these get a "can wait" line saying when the plan goes to their stops.

    Args:
        chosen: the recommended outing or STAY_HOME.
        also_excluded: this week's other planned outings, never shown as alternatives.
        usable: True/False per trip allowed this week at all; None for every trip.

    Returns:
        [(label code, trip)].
    """
    expected_this_week = problem.expected_new_species_this_week(state)
    everything = numpy.ones(problem.number_of_trips, dtype=bool) if usable is None else usable
    # no alternative longer than this week's longest day (an outing list built for a longer day has longer outings)
    if getattr(problem, "later_hours_limit", None) is not None:
        longest = max(
            [problem.later_hours_limit] + [limit for limit in (state.hours_limits or []) if limit < float("inf")]
        )
        everything = everything & (problem.trip_hours <= longest + HOURS_TOLERANCE)
    options = []
    most = best_outing_this_week(problem, state, expected_this_week, everything, [chosen] + list(also_excluded))
    if most is not None:
        more = chosen == STAY_HOME or expected_this_week[most] > expected_this_week[chosen]
        options.append(("most_birds" if more else "next_most_birds", most))
    if chosen == STAY_HOME or problem.trip_hours[chosen] > SHORT_OUTING_HOURS:
        short = best_outing_this_week(
            problem,
            state,
            expected_this_week,
            everything & (problem.trip_hours <= SHORT_OUTING_HOURS),
            [chosen] + list(also_excluded) + [option[1] for option in options],
        )
        if short is not None:
            options.append(("short", short))
    return options


def why_line(problem, state, action, plan, year, is_recommended):
    """The one-line reason for an outing, or None.

    "Why now": a target whose best chance on any outing in a later week is under WHY_NOW_SHARE of its chance on this
    outing now (the one with the biggest drop). Otherwise "can wait" (not for the recommended outing): the first
    later week in which the plan visits one of the outing's stops.

    Args:
        action: the outing shown.
        plan: {week: [trips]}, the recommended plan for the rest of the year.
        year: the situation's year, for the week's dates.
        is_recommended: the recommended outing gets only "why now".

    Returns:
        {"code": "why_now", "species", "chance_now", "later_best"}, {"code": "can_wait", "hotspot", "week"} or None
        (wording.outcomes outing_reason).
    """
    if action == STAY_HOME:
        return None
    stops = problem.trips[action].hotspot_indices
    best = None
    if state.week + 1 < NUMBER_OF_WEEKS:
        for species, chance_now in targets(problem, state, stops):
            later_best = float(problem.trip_probabilities_by_week[state.week + 1 :, :, species].max())
            if later_best < WHY_NOW_SHARE * chance_now:
                drop = chance_now - later_best
                if best is None or drop > best[0]:
                    best = (drop, problem.species_names[species], chance_now, later_best)
    if best is not None:
        drop, name, chance_now, later_best = best
        return {"code": "why_now", "species": name, "chance_now": chance_now, "later_best": later_best}
    if is_recommended:
        return None
    later = saved_for_later(problem, state, plan, stops)
    if later is not None:
        return {"code": "can_wait", "hotspot": problem.hotspot_names[later[0]], "week": week_of(later[1], year)}
    return None


def week_of(week, year):
    """The days of a planner week: {"first": "2025-09-10", "last": "2025-09-16"}."""
    return {"first": iso_day(first_day_of_week(year, week)), "last": iso_day(last_day_of_week(year, week))}


def warnings_of(situation_info):
    """The warnings at the top of a screen (stale inputs, unmatched names) as outcome codes (wording.outcomes)."""
    warnings = []
    date = situation_info["date"]
    updated = situation_info["year_list_updated"]
    if updated is not None and (date - updated).days > YEAR_LIST_STALE_DAYS:
        warnings.append({"code": "year_list_old", "days": (date - updated).days, "newest": updated.isoformat()})
    last_year = situation_info["metadata"].get("last_year")
    if last_year is not None:
        age = (date - datetime.date(int(last_year), 12, 31)).days
        if age > TABLES_STALE_DAYS:
            warnings.append({"code": "tables_old", "months": age * 12 // 365, "last_year": int(last_year)})
    if len(situation_info["unmatched_names"]) > 0:
        warnings.append({"code": "species_not_matched", "names": unmatched_as_data(situation_info["unmatched_names"])})
    if len(situation_info["not_one_species"]) > 0:
        warnings.append({"code": "not_one_species", "names": list(situation_info["not_one_species"])})
    return warnings + list(situation_info["notes"])


def footer_notes(problem):
    """The notes at the bottom of a screen: the caution, and the road-time credit when openrouteservice was used."""
    notes = ["optimism"]
    if not all(trip.estimated for trip in problem.trips):
        notes.append("road_times")
    return notes


def saved_for_later(problem, state, plan, stops):
    """(stop, week) for the earliest later week of the plan that visits any of the stops, or None.

    The "can wait" rule of both the weekly screen (why_line) and the day-of screen. The stop is the first of the
    stops, in their own order, that the plan visits that week.
    """
    for week in sorted(plan):
        if week > state.week:
            for stop in stops:
                if stop in hotspots_of_trips(problem, plan[week]):
                    return stop, week
    return None


def place(problem, situation_info, hotspot):
    """A stop as data for the map: its name and where it is."""
    row = situation_info["tables"].hotspots[hotspot]
    return {"name": problem.hotspot_names[hotspot], "latitude": row["latitude"], "longitude": row["longitude"]}


def home_chances(problem, state, plan):
    """The chance the plan finds each table species by Dec 31; 0 for a species already seen.

    1 - prod over the plan's outings, this week's and later, of (1 - the outing's chance), as in Eq. 2.
    """
    missing = (~state.species_seen[: problem.number_of_table_species]).astype(float)
    for week, trips in plan.items():
        if week < state.week:
            continue
        for trip in trips if isinstance(trips, list) else [trips]:
            missing = missing * (1 - problem.trip_probabilities_by_week[week, trip])
    return 1 - missing - state.species_seen[: problem.number_of_table_species]


def outing_data(problem, situation_info, action, plan, value_by_dec31, is_recommended, earlier_stops=()):
    """One outing as data for the weekly screen.

    Args:
        value_by_dec31: the plan's expected new species by Dec 31 for the recommendation; None for the others.
        earlier_stops: the stops of this week's earlier outings, given which this one is valued.
    """
    state = situation_info["state"]
    trip = problem.trips[action]
    stops = trip.hotspot_indices
    visit = problem.profile.hours_birding_per_visit
    expected, at_least_one = stops_value(problem, state, stops, earlier_stops=earlier_stops)
    data_labels = []
    for stop in stops:  # in driving order
        count = float(problem.checklist_counts[stop, state.week])
        data_labels.append({"checklists": count, "label": "NONE" if count == 0 else data_label(count)})
    data = {
        "stops": [problem.hotspot_names[stop] for stop in stops],
        "places": [place(problem, situation_info, stop) for stop in stops],
        "travel_mode": trip.travel_mode,
        "driving_hours": float(trip.hours - visit * len(stops)),
        "hours_per_stop": visit,
        "hours": float(trip.hours),
        "money": float(trip.money_cost) if problem.has_money_limit else None,
        "estimated": bool(trip.estimated),
        "expected_new_species": expected,
        "chance_of_at_least_one": at_least_one,
    }
    data.update(target_keys(problem, state, stops, situation_info["scientific_names"], earlier_stops=earlier_stops))
    data.update(
        {
            "data": data_labels,
            "reason": why_line(problem, state, action, plan, situation_info["date"].year, is_recommended),
            "value_by_dec31": None if value_by_dec31 is None else float(value_by_dec31),
        }
    )
    return data


def alert_chance_on_day(description, day, detection):
    """The chance of finding an alerted bird on a day: P(still there that day) x the detection probability d.

    The outing cards, the alerts list and the chase card's row of days all use this, so one bird on one day has one
    chance everywhere.
    """
    chance_there = dict(description["probability_there_by_day"]).get(day, description["probability_there"])
    return float(chance_there * detection)


def alerts_at(problem, situation_info, trip, day):
    """The alerted birds not on the year list that an outing reaches: [{"species", "chance"}] on its day."""
    return alerts_at_stops(problem, situation_info, problem.trips[trip].hotspot_indices, day)


def alerts_at_stops(problem, situation_info, stops, day):
    """The alerted birds not on the year list that these stops reach on a day: [{"species", "chance"}]."""
    found = []
    for description in situation_info["alert_descriptions"]:
        if "probability_there_by_day" in description and description["hotspot"] in stops:
            found.append(
                {
                    "species": description["species"],
                    "chance": alert_chance_on_day(description, day, problem.alert_model.detection_probability),
                }
            )
    return found


def expected_by_week(problem, state, plan):
    """{week: the expected new species that week's outings add}, adding up to the plan's total by Dec 31.

    Regular species are counted with Eq. 2 week by week, and alerted birds as the planner counts them (AlertsInPlan).
    """
    number = problem.number_of_table_species
    probability_missing = (~state.species_seen[:number]).astype(float)
    forecasts = problem.alert_forecasts(state)
    in_plan = AlertsInPlan(problem, forecasts) if len(forecasts) > 0 else None
    by_week = {}
    for week in sorted(plan):
        before = probability_missing.sum() - (in_plan.expected_species_found() if in_plan is not None else 0.0)
        for trip in plan[week]:
            probability_missing = probability_missing * (1 - problem.trip_probabilities_by_week[week, trip, :number])
            if in_plan is not None:
                in_plan.add_visit(week - state.week, trip)
        after = probability_missing.sum() - (in_plan.expected_species_found() if in_plan is not None else 0.0)
        by_week[week] = float(before - after)
    return by_week


def stops_of_week(problem, trips):
    """One list of hotspot names per trip."""
    return [[problem.hotspot_names[stop] for stop in problem.trips[trip].hotspot_indices] for trip in trips]
