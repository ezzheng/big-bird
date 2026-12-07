"""The alerts screen (/alerts and the terminal's chase): a chase card for each rare bird reported, as data.

Each card gives the bird's chance on each day of the coming week (Eq. 1's belief times the detection probability
d, report Sec. 2), whether to go on a given day, swap an outing's day, keep the plan or make an extra trip (one
verdict code each, worded by bigbird/wording/outcomes.py), and whether the species may come back.
"""

import datetime

from bigbird.inputs import day_number
from bigbird.outings import HOURS_TOLERANCE
from bigbird.planner import State, best_greedy_plan, hotspots_of_trips
from bigbird.screens.outing import regular_chances
from bigbird.screens.plan import alert_chance_on_day, footer_notes, warnings_of, week_of
from bigbird.situation import DAYS_AHEAD, iso_day, match_names, outing_setup, short_date, unmatched_as_data
from bigbird.wording import rounded

LIKELY_AGAIN_PER_YEAR = 5.0  # a rarity "may come back" with over 5 birds a year at the tables' hotspots
# A bird on this week's outing: "go on <day>" when that day's chance is at least 10 points above the outing's day.
BETTER_DAY_POINTS = 0.10
# With a money limit, an extra trip is worth it when it gains more than 0.5 species by Dec 31 (assumed).
EXTRA_TRIP_MARGIN = 0.5
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def comes_back(birds_per_year):
    """Whether the tables' hotspots get more than LIKELY_AGAIN_PER_YEAR rare birds of the species a year."""
    return birds_per_year is not None and birds_per_year > LIKELY_AGAIN_PER_YEAR


def chase_day(text, today):
    """The day number of chase --day, from the situation's date up to DAYS_AHEAD days ahead.

    Accepts a weekday ("Tue", "tues", "Tuesday"; the next one from the date, which may be the date itself) or a date
    like 2026-11-17. A mistake raises ValueError saying what to fix.
    """
    key = text.strip().lower()
    for number in range(len(WEEKDAYS)):
        if len(key) >= 3 and WEEKDAYS[number].startswith(key):
            # days ahead = (the weekday wanted - today's weekday) mod 7, so 0 to 6
            return today + (number - datetime.date.fromordinal(today).weekday()) % 7
    try:
        day = datetime.date.fromisoformat(key).toordinal()
    except ValueError:
        raise ValueError(
            "--day must be a weekday (Mon, Tue, ..., Sun) or a date like 2026-11-17, not '{}'".format(text)
        ) from None
    if day < today:
        raise ValueError("--day {} is in the past (the situation's date is {})".format(text, short_date(today)))
    if day > today + DAYS_AHEAD:
        raise ValueError(
            "--day {} is more than {} days after the situation's date ({}): a rare bird is mostly gone "
            "by then".format(text, DAYS_AHEAD, short_date(today))
        )
    return day


def success_by_day(description, detection, chosen_day=None):
    """The chase card's "chance by day" row: [{"date": "2025-11-10", "chance"}] for 7 days from the date.

    The chosen day is added if it is the 8th. Each chance is alert_chance_on_day's.
    """
    row = []
    for day, _chance_there in description["probability_there_by_day"]:
        if day - description["probability_there_by_day"][0][0] < 7 or day == chosen_day:
            row.append({"date": iso_day(day), "chance": alert_chance_on_day(description, day, detection)})
    return row


def chase_on_day(
    problem, state, week_plan, description, row, chosen_day, birds_per_year, descriptions=(), trip_days=()
):
    """The verdict of a chase on a chosen day (chase --day), as (case, verdict).

    The verdict is a dict with "code" and its numbers (wording.outcomes chase_verdict). The cases:

    - "a": the bird is on one of this week's planned outings. "go_on_day" if the chosen day's chance, as shown
      (rounded to 5%), is at least BETTER_DAY_POINTS higher than on the outing's day; "swap_days" if that day holds
      the week's other outing and swapping pays (swap_verdict); otherwise "keep_plan".
    - "b": not on the plan, with a money limit: an extra trip on top of the week's outings. Its gain is the bird's
      chance that day, plus the trip's expected new regular species beyond this week's outings, minus what the
      plan's value by Dec 31 loses when it is re-planned with the trip's cost taken from the budget. "extra_trip"
      if the gain is more than EXTRA_TRIP_MARGIN, else "no_extra_trip".
    - "c": not on the plan, no money limit: "your_time", with the chance, the door-to-door time and how rare the
      bird is. The cost is the birder's time, which the tool cannot judge.
    - None: no affordable outing reaches the bird; the plan's own verdict.

    Args:
        descriptions, trip_days: every alert description, and the days of this week's outings in the order of
            week_plan["outings"], for case a when the chosen day holds the other outing.
        birds_per_year: rare birds of the species a year at the tables' hotspots (None if never recorded).
    """
    chance_of = {}
    for entry in row:
        chance_of[day_number(entry["date"])] = entry["chance"]
    success = chance_of[chosen_day]
    if "chase_trip" not in description:
        return None, description["verdict"]
    if description["planned"]:
        planned_day = description["planned_day"]
        planned_success = chance_of.get(planned_day, success)
        better = chosen_day != planned_day and rounded(success) >= rounded(planned_success) + BETTER_DAY_POINTS - 1e-9
        other = other_outing_on_day(week_plan, trip_days, chosen_day, description["chase_trip"])
        if better and other is not None:
            return "a", swap_verdict(
                problem,
                state,
                week_plan,
                description,
                descriptions,
                other,
                chosen_day,
                planned_day,
                success,
                planned_success,
                trip_days,
            )
        if better:
            return "a", {
                "code": "go_on_day",
                "chosen_day": iso_day(chosen_day),
                "chance_chosen": success,
                "planned_day": iso_day(planned_day),
                "chance_planned": planned_success,
            }
        return "a", {
            "code": "keep_plan",
            "reason": "same_day" if chosen_day == planned_day else "not_better",
            "planned_day": iso_day(planned_day),
            "chance_planned": planned_success,
            "chosen_day": iso_day(chosen_day),
            "chance_chosen": success,
        }
    trip = description["chase_trip"]
    if not problem.has_money_limit:
        return "c", {
            "code": "your_time",
            "chosen_day": iso_day(chosen_day),
            "chance_chosen": success,
            "trip_hours": float(problem.trips[trip].hours),
            "birds_per_year": birds_per_year,
            "comes_back": comes_back(birds_per_year),
        }
    # the regular species this trip finds beyond this week's planned outings
    week_stops = hotspots_of_trips(problem, week_plan["outings"])
    number = problem.number_of_table_species
    regular = float(
        regular_chances(problem, state, problem.trips[trip].hotspot_indices, week_stops)[
            ~state.species_seen[:number]
        ].sum()
    )
    cost = float(problem.trip_costs[trip])
    poorer = State(
        state.week,
        state.budget_remaining - cost,
        state.species_seen,
        state.alerts,
        state.outings_done_this_week,
        state.hotspots_done_this_week,
        state.hours_limits,
        state.outings_this_week,
    )
    loss = float(week_plan["expected_new_species"] - best_greedy_plan(problem, poorer)[1])
    gain = success + regular - loss
    return "b", {
        "code": "extra_trip" if gain > EXTRA_TRIP_MARGIN else "no_extra_trip",
        "chosen_day": iso_day(chosen_day),
        "gain": gain,
        "bird_expected": success,
        "others_expected": regular,
        "loss": loss,
        "cost": cost,
        "margin": EXTRA_TRIP_MARGIN,
    }


def best_day_this_week(row, last_day, planned_day):
    """The day a chase card judges when no day is chosen, for a bird on this week's plan.

    Of this week's remaining days in the card's row (to last_day), the one with the highest chance as shown (rounded
    to 5%); on a tie the planned day, else the earliest. The row of days answers "when is my best chance this
    week?" in bars, so the verdict answers the same question.

    Args:
        row: the card's success_by_day.
        last_day, planned_day: day numbers.

    Returns:
        A day number.
    """
    best = None
    for entry in row:
        day = day_number(entry["date"])
        if day > last_day:
            continue
        better = best is None or rounded(entry["chance"]) > rounded(best[1]) + 1e-9
        tie = best is not None and abs(rounded(entry["chance"]) - rounded(best[1])) < 1e-9
        if better or (tie and day == planned_day):
            best = (day, entry["chance"])
    return planned_day if best is None else best[0]


def other_outing_on_day(week_plan, trip_days, day, chase_trip):
    """The index (0 or 1) of this week's planned outing on day other than chase_trip, or None."""
    outings = week_plan["outings"]
    for number in range(min(len(outings), len(trip_days))):
        if trip_days[number] == day and outings[number] != chase_trip:
            return number
    return None


def swap_verdict(
    problem,
    state,
    week_plan,
    description,
    descriptions,
    other,
    chosen_day,
    planned_day,
    success,
    planned_success,
    trip_days=(),
):
    """Case a when the better day already holds this week's other outing: swap the two outings' days or not.

    The swap is suggested only if it gains this bird more than it costs the other outing's alerted birds, every
    chance as shown (rounded to 5%); a tie keeps the plan. A swap that puts an outing on a day shorter than it
    (state.hours_limits) is never suggested (reason "too_long"). The week's plan itself never changes.

    Args:
        other: the index (0 or 1) of the other outing in week_plan["outings"].
        trip_days: the outings' days.

    Returns:
        {"code": "swap_days", "bird_outing", "other_outing", "chosen_day", "planned_day", "net_change", "changes":
        [{"species", "before", "after"}], this bird first}, or "keep_plan" with reason "swap_does_not_pay" or
        "too_long".
    """
    detection = problem.alert_model.detection_probability
    other_trip = week_plan["outings"][other]
    bird_trip = week_plan["outings"][1 - other]
    limits = state.hours_limits
    if limits is not None and len(trip_days) == len(limits):
        limit_of = dict(zip(trip_days, limits))
        if (
            problem.trip_hours[bird_trip] > limit_of.get(chosen_day, float("inf")) + HOURS_TOLERANCE
            or problem.trip_hours[other_trip] > limit_of.get(planned_day, float("inf")) + HOURS_TOLERANCE
        ):
            return {
                "code": "keep_plan",
                "reason": "too_long",
                "planned_day": iso_day(planned_day),
                "chance_planned": planned_success,
                "chosen_day": iso_day(chosen_day),
                "chance_chosen": success,
                "bird_outing": state.outings_done_this_week + (1 - other) + 1,
            }
    gain = rounded(success) - rounded(planned_success)
    loss = 0.0
    changes = [{"species": description["species"], "before": planned_success, "after": success}]
    for other_bird in descriptions:
        if "probability_there_by_day" not in other_bird or other_bird is description:
            continue
        if other_bird["hotspot"] not in problem.trips[other_trip].hotspot_indices:
            continue
        chance_by_day = dict(other_bird["probability_there_by_day"])
        now = detection * chance_by_day[chosen_day]
        after = detection * chance_by_day[planned_day]
        loss += rounded(now) - rounded(after)
        changes.append({"species": other_bird["species"], "before": now, "after": after})
    net_change = gain - loss
    if loss < gain - 1e-9:  # strictly more gained than lost (a tie keeps the plan)
        bird_outing = 1 - other
        return {
            "code": "swap_days",
            "bird_outing": state.outings_done_this_week + bird_outing + 1,
            "other_outing": state.outings_done_this_week + other + 1,
            "chosen_day": iso_day(chosen_day),
            "planned_day": iso_day(planned_day),
            "net_change": net_change,
            "changes": changes,
        }
    return {
        "code": "keep_plan",
        "reason": "swap_does_not_pay",
        "planned_day": iso_day(planned_day),
        "chance_planned": planned_success,
        "chosen_day": iso_day(chosen_day),
        "chance_chosen": success,
        "net_change": net_change,
        "changes": changes,
    }


def chase(situation_info, week_plan, alert_name, day_text=None):
    """The chase cards as data.

    With a day, each card's verdict judges that day (chase_on_day). Without, a bird on this week's plan is judged on
    its best remaining day this week (best_day_this_week), and any other bird keeps the plan's own verdict
    (chase_verdicts). Every card has the "chance by day" row and "judged_day", the day its verdict is about (None
    when it is not about one day).

    Args:
        alert_name: one alert's species, any case; None for every alert.
        day_text: chase --day, a weekday or a date up to DAYS_AHEAD days ahead, or None.
    """
    problem = situation_info["problem"]
    descriptions = situation_info["alert_descriptions"]
    today = situation_info["date"].toordinal()
    data = {
        "screen": "chase",
        "date": situation_info["date"].isoformat(),
        "message": None,
        "warnings": [],
        "cards": [],
        "footer": footer_notes(problem)[1:],
        "chosen_day": None,
        "week_boundary": situation_info["week_boundary"],
        "home": {"latitude": problem.profile.home_latitude, "longitude": problem.profile.home_longitude},
    }
    chosen_day = None
    if day_text is not None:
        chosen_day = chase_day(day_text, today)
        data["chosen_day"] = iso_day(chosen_day)
    if alert_name is not None:
        names, unmatched = match_names([alert_name], [description["species"] for description in descriptions])
        if len(unmatched) > 0:
            data["message"] = {"code": "no_alert_for", "names": unmatched_as_data(unmatched)}
            return data
        descriptions = [description for description in descriptions if description["species"] == names[0]]
    if len(descriptions) == 0:
        data["message"] = {"code": "no_alerts"}
        return data
    data["warnings"] = warnings_of(situation_info)
    if alert_name is not None and len(descriptions) > 1:  # the same species reported at several places
        data["warnings"].append(
            {"code": "several_alerts", "count": len(descriptions), "species": descriptions[0]["species"]}
        )
    setup = None
    detection = problem.alert_model.detection_probability
    for description in descriptions:
        card = {
            "species": description["species"],
            "scientific_name": situation_info["scientific_names"].get(description["species"]),
            "location": description["location"],
            "near": description.get("near"),
            "on_list": description.get("on_list", False),
        }
        if card["on_list"]:
            data["cards"].append(card)
            continue
        hotspot_row = situation_info["tables"].hotspots[description["hotspot"]]
        birds_per_year = situation_info["rarity"].get(description["species"])
        card.update(
            {
                "today": iso_day(today),
                "first_reported": description["first_reported"],
                "last_reported": description["last_reported"],
                "confirmed": description.get("confirmed"),
                "checklists": description.get("checklists"),
                "photo": description.get("photo"),
                "birds_per_year": birds_per_year,
                "comes_back": comes_back(birds_per_year),
                "place": {
                    "name": hotspot_row["name"],
                    "latitude": hotspot_row["latitude"],
                    "longitude": hotspot_row["longitude"],
                },
                "travel": None,
                "day": iso_day(description["belief_day"]),
                "probability_there": description["probability_there"],
                "probability_there_a_week_later": description["probability_there_a_week_later"],
                "detection": detection,
                "verdict": description["verdict"],
            }
        )
        card["reported_on_the_day"] = card["last_reported"] == card["day"]
        card["success_by_day"] = success_by_day(description, detection, chosen_day)
        card["planned_day"] = iso_day(description["planned_day"]) if description.get("planned") else None
        card["case"] = None
        card["judged_day"] = data["chosen_day"]
        judged = chosen_day
        if chosen_day is None and description.get("planned"):
            last_day = day_number(week_of(situation_info["state"].week, situation_info["date"].year)["last"])
            judged = best_day_this_week(card["success_by_day"], last_day, description["planned_day"])
            card["judged_day"] = iso_day(judged)
            if judged == description["planned_day"]:
                judged = None  # the best day is the plan's: its own verdict, "Go on <day>"
        if judged is not None:
            card["case"], card["verdict"] = chase_on_day(
                problem,
                situation_info["state"],
                week_plan,
                description,
                card["success_by_day"],
                judged,
                birds_per_year,
                situation_info["alert_descriptions"],
                situation_info["trip_days"],
            )
        if "chase_trip" in description:
            trip = problem.trips[description["chase_trip"]]
            if setup is None:
                setup = outing_setup(situation_info["tables"], problem.profile)
            legs = setup.legs
            card["travel"] = {
                "one_way_hours": float(legs.hours[legs.home, description["hotspot"]]),
                "mode": trip.travel_mode,
                "estimated": bool(legs.estimated[legs.home, description["hotspot"]]),
                "stops": [problem.hotspot_names[stop] for stop in trip.hotspot_indices],
                "planned": description["planned"],
                "hours": float(trip.hours),
                "money": float(trip.money_cost) if problem.has_money_limit else None,
            }
        data["cards"].append(card)
    return data
