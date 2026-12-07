"""Today's screen (/today and the terminal's morning): the day-of re-plan, as data.

From where the birder is, with what they have seen and the hours left, the best few ways to spend the rest of the
day (one or two more stops, or home now), each valued exactly, and when they would be home.
"""

import numpy

from bigbird.inputs import STAY_HOME, TRAVEL_MODES
from bigbird.outings import HOURS_TOLERANCE, fastest_order, legs_with_start
from bigbird.screens.outing import alert_chances, stops_value, target_keys
from bigbird.screens.plan import (
    alerts_at_stops,
    footer_notes,
    place,
    saved_for_later,
    stops_of_week,
    warnings_of,
    week_of,
)
from bigbird.situation import (
    is_one_species,
    iso_day,
    match_hotspot_names,
    match_names,
    nearest_hotspot,
    outing_setup,
    unmatched_as_data,
)

HEAD_HOME_PER_HOUR = 0.3  # head home when the best option adds under 0.3 new species per added hour (assumed)
MORNING_OPTIONS_SHOWN = 3  # the best 3 options, the rest of the planned outing among them
PAIRS_CHECKED = 50  # two-stop options valued exactly after a quick score, for speed only


class MorningOption:
    """One option for the rest of the day.

    Attributes:
        stops: the next stops in order (empty to head home).
        hours: from now until home.
        added_hours: hours more than going straight home.
        km: the distance until home.
        expected, at_least_one: as stops_value.
    """

    def __init__(self, stops, hours, added_hours, km, expected, at_least_one):
        self.stops = stops
        self.hours = hours
        self.added_hours = added_hours
        self.km = km
        self.expected = expected
        self.at_least_one = at_least_one

    def per_added_hour(self):
        """Expected new species per hour more than going straight home."""
        return self.expected / max(self.added_hours, 1e-6)


def morning_options(problem, state, setup, legs, at, done, seen, hours_left, planned_rest, keep_clear=()):
    """Every way to spend the rest of the day with 1 or 2 more stops, and the rest of the planned outing.

    A stop must be reachable by the mode on its own, not done, and pass the guard with every stop of the day
    (bigbird/outings.py). Each set of stops is driven in its fastest order from at. Options are ranked by expected
    new species, since the hours left are a hard limit and time saved is not otherwise used.

    Args:
        setup: OutingSetup (bigbird/outings.py) for the profile's travel mode.
        legs: setup.legs, or with one more place where the birder is (outings.legs_with_start).
        at: where the birder is, a hotspot or that one more place.
        done: hotspots already visited today.
        seen: the year list plus what was seen today.
        hours_left: until the birder must be home.
        planned_rest: the planned outing's stops not done yet.
        keep_clear: the stops of this week's other planned outing, which stays as planned.

    Returns:
        (options, most expected new species first; the planned-rest option or None).
    """
    visit = problem.profile.hours_birding_per_visit
    home = legs.home
    straight_home = legs.hours[at, home]
    usable = setup.can_be_a_stop.copy()
    at_a_hotspot = [at] if at < home else []  # a place away from every hotspot needs no guard
    for stop in list(done) + at_a_hotspot + list(keep_clear):
        usable[stop] = False
        usable = usable & setup.allowed[stop]
    candidates = numpy.nonzero(usable)[0]

    def option(stops):
        order, road_hours, km = fastest_order(legs, stops, start=at)
        hours = road_hours + visit * len(stops)
        expected, at_least_one = stops_value(problem, state, order, seen)
        return MorningOption(order, hours, hours - straight_home, km, expected, at_least_one)

    # every single stop, exactly
    options = []
    for first in candidates:
        single = option([int(first)])
        if single.hours <= hours_left + HOURS_TOLERANCE:
            options.append(single)

    # Pairs: a quick score for every pair (exact unless both stops have an alert for the same species), then the
    # exact option for the PAIRS_CHECKED best.
    number = problem.number_of_table_species
    unseen = (~seen[:number]).astype(float)
    chance_missed = 1 - problem.hotspot_probabilities_by_week[state.week, :, :number].astype(
        float
    )  # [hotspot, species]
    alert_bonus = numpy.zeros(len(chance_missed))
    for hotspot in range(len(chance_missed)):
        alert_bonus[hotspot] = sum(alert_chances(problem, state, [hotspot], seen).values())
    number_unseen = unseen.sum()
    scored = []
    for first in candidates:
        seconds = candidates[(candidates > first) & setup.allowed[first, candidates]]
        if len(seconds) == 0:
            continue
        one_way = legs.hours[at, first] + legs.hours[first, seconds] + legs.hours[seconds, home]
        other_way = legs.hours[at, seconds] + legs.hours[seconds, first] + legs.hours[first, home]
        hours = numpy.minimum(one_way, other_way) + 2 * visit
        fits = hours <= hours_left + HOURS_TOLERANCE
        values = number_unseen - chance_missed[seconds] @ (unseen * chance_missed[first])
        values = values + alert_bonus[first] + alert_bonus[seconds]
        for index in numpy.nonzero(fits)[0]:
            scored.append((values[index], int(first), int(seconds[index])))
    scored.sort(reverse=True)
    for _score, first, second in scored[:PAIRS_CHECKED]:
        options.append(option([first, second]))
    options.sort(key=lambda choice: (-choice.expected, -choice.per_added_hour()))

    rest = None
    if len(planned_rest) > 0:
        rest = option(planned_rest)
    return options, rest


def morning(situation_info, week_plan, done_text, seen_text, hours_left, at_point=None):
    """The day-of re-plan as data.

    Args:
        done_text, seen_text: hotspot and species names separated by ";". The birder is at the last hotspot done.
        hours_left: until the birder must be home; None for the day's hour limit.
        at_point: (latitude, longitude) where the birder is instead (Today's "Somewhere else"). Within
            SAME_TRIP_KM of a hotspot it is that hotspot; farther, the options start there with estimated legs,
            and "at" is None with "at_place" the point.
    """
    problem = situation_info["problem"]
    state = situation_info["state"]
    hotspots = situation_info["tables"].hotspots
    done, unmatched_done = match_hotspot_names([text for text in done_text.split(";") if text.strip() != ""], hotspots)
    at = done[-1] if len(done) > 0 else None
    point_place = None  # where the birder is when it is not a hotspot
    if at_point is not None:
        nearest = nearest_hotspot(hotspots, at_point[0], at_point[1])
        if nearest is not None:
            at = nearest
            if at not in done:
                done.append(at)
        else:
            point_place = {"name": None, "latitude": float(at_point[0]), "longitude": float(at_point[1])}
            at = None
    typed_seen = [text.strip() for text in seen_text.split(";") if text.strip() != ""]
    not_one = [text for text in typed_seen if not is_one_species(text)]
    seen_names, unmatched_seen = match_names(
        [text for text in typed_seen if is_one_species(text)], problem.species_names, use_codes=True
    )
    seen = state.species_seen.copy()
    new_today = []
    for name in seen_names:
        index = problem.species_names.index(name)
        if not seen[index]:
            new_today.append(name)
        seen[index] = True
    # With 2 outings this week, only the one whose day is today (else the first) is re-planned.
    outings = week_plan["outings"]
    days = situation_info["trip_days"]
    today = situation_info["date"].toordinal()
    planned = week_plan["action"]
    other = None
    if len(outings) == 2:
        today_number = 1 if days[1] == today and days[0] != today else 0
        planned = outings[today_number]
        other = {"trip": outings[1 - today_number], "day": days[1 - today_number]}
    mode = problem.profile.travel_mode
    if hours_left is None:  # today's outing day's own limit, else the usual one
        hours_left = problem.profile.outing_hours_limit
        if today in days and situation_info["trip_hours"][days.index(today)] is not None:
            hours_left = situation_info["trip_hours"][days.index(today)]
        if hours_left is None:
            hours_left = 12.0
    warnings = []
    if len(unmatched_done) > 0:
        warnings.append({"code": "hotspots_not_matched", "names": unmatched_as_data(unmatched_done)})
    if len(unmatched_seen) > 0:
        warnings.append({"code": "species_not_matched", "names": unmatched_as_data(unmatched_seen)})
    if len(not_one) > 0:
        warnings.append({"code": "not_one_species", "names": not_one})
    data = {
        "screen": "morning",
        "date": situation_info["date"].isoformat(),
        "at": problem.hotspot_names[at] if at is not None else None,
        "at_place": place(problem, situation_info, at) if at is not None else point_place,
        "home": {"latitude": problem.profile.home_latitude, "longitude": problem.profile.home_longitude},
        "hours_left": float(hours_left),
        "done": [problem.hotspot_names[stop] for stop in done],
        "seen_today": seen_names,
        "new_today": new_today,
        "warnings": warnings + warnings_of(situation_info),
        "planned_outing": [problem.hotspot_names[stop] for stop in problem.trips[planned].hotspot_indices]
        if planned != STAY_HOME
        else None,
        "other_outing": None
        if other is None
        else {"day": iso_day(other["day"]), "stops": stops_of_week(problem, [other["trip"]])[0]},
        "options": [],
        "head_home_rate": None,
        "head_home_below": HEAD_HOME_PER_HOUR,
        "straight_home_hours": None,
        "footer": footer_notes(problem),
    }
    if at is None and point_place is None:
        return data

    setup = outing_setup(situation_info["tables"], problem.profile)
    legs = setup.legs
    if point_place is not None:
        legs, at = legs_with_start(
            legs, situation_info["tables"], problem.profile, point_place["latitude"], point_place["longitude"]
        )
    planned_rest = []
    if planned != STAY_HOME:
        planned_rest = [stop for stop in problem.trips[planned].hotspot_indices if stop not in done and stop != at]
    keep_clear = [] if other is None else problem.trips[other["trip"]].hotspot_indices
    options, rest = morning_options(problem, state, setup, legs, at, done, seen, hours_left, planned_rest, keep_clear)
    # The rest of the planned outing takes the last place if it fits in the hours left; a warning says so if not.
    shown = options[:MORNING_OPTIONS_SHOWN]
    if rest is not None and rest.hours > hours_left + HOURS_TOLERANCE:
        data["warnings"].append({"code": "rest_no_longer_fits", "hours": float(rest.hours)})
        rest = None
    if rest is not None and all(option.stops != rest.stops for option in shown):
        shown = options[: MORNING_OPTIONS_SHOWN - 1] + [rest]
    data["straight_home_hours"] = float(legs.hours[at, legs.home])
    for option in shown:
        saved = saved_for_later(problem, state, week_plan["plan"], option.stops)
        data["options"].append(
            {
                "stops": [problem.hotspot_names[stop] for stop in option.stops],
                "places": [place(problem, situation_info, stop) for stop in option.stops],
                "rest_of_plan": rest is not None and option.stops == rest.stops,
                "saved_for": None
                if saved is None
                else {"stop": problem.hotspot_names[saved[0]], "week": week_of(saved[1], situation_info["date"].year)},
                "expected_new_species": option.expected,
                "chance_of_at_least_one": option.at_least_one,
                "per_added_hour": option.per_added_hour(),
                "added_hours": float(option.added_hours),
                "hours_until_home": float(option.hours),
                "added_money": float(TRAVEL_MODES[mode]["cost_per_km"] * max(option.km - legs.km[at, legs.home], 0.0))
                if problem.has_money_limit
                else None,
                "alerts_here": [
                    alert
                    for alert in alerts_at_stops(problem, situation_info, option.stops, today)
                    if alert["species"] not in seen_names
                ],
            }
        )
        data["options"][-1].update(
            target_keys(problem, state, option.stops, situation_info["scientific_names"], seen, strips=False)
        )
    # "head home" when no option adds HEAD_HOME_PER_HOUR per added hour
    best_rate = max([option.per_added_hour() for option in options], default=0.0)
    if rest is not None:
        best_rate = max(best_rate, rest.per_added_hour())
    if best_rate < HEAD_HOME_PER_HOUR:
        data["head_home_rate"] = float(best_rate)
    return data
