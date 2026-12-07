"""The rows of the Year page and of Next's "what comes after today".

year_rows gives the rest of the year as one row per stretch: a trip (home to home) or a week at home (its free days).
week_rows gives one row per planner week, which is what Year shows. In both, a bird counts once: going through the rows
in date order, a species counts toward a row by (1 - p_earlier) x p_row, so the rows add up to Year's one Dec 31 number.
"""

import datetime

import numpy

from bigbird.names import to_model
from bigbird.situation import first_day_of_week, iso_day, last_day_of_week, year_and_week


def home_week_chances(problem, state, plan):
    """The regional plan's chances by week, {planner week: {species: chance the week's outings find it}}."""
    number = problem.number_of_table_species
    names = [to_model(name) for name in problem.species_names[:number]]
    chances = {}
    for week in sorted(plan):
        trips = plan[week] if isinstance(plan[week], list) else [plan[week]]
        if week < state.week or not trips:
            continue
        missing = numpy.ones(number)
        for trip in trips:
            missing = missing * (1 - problem.trip_probabilities_by_week[week, trip, :number])
        chances[week] = {names[index]: float(1 - missing[index]) for index in numpy.flatnonzero(missing < 1)}
    return chances


def trip_chances(trip_row, week_chances):
    """A trip row's chance of each species, over the planner weeks its days fall in."""
    weeks = sorted({year_and_week(day)[1] for day in days_of(trip_row["first"], trip_row["last"])})
    missing = {}
    for week in weeks:
        for name, chance in week_chances.get(str(week), {}).items():
            missing[name] = missing.get(name, 1.0) * (1 - chance)
    return {name: 1 - value for name, value in missing.items()}


def trip_end(trip):
    """A trip's last day (ISO), its way home included."""
    return max([trip["last"]] + [day for leg in trip["legs"] for day in leg["dates"]])


def trip_log_entry(row, ended):
    """A timeline trip as a trip-log entry (my_setup.py's trip log), with the plan's numbers and "logged": False."""
    places = [stay["hub"] for stay in row["stays"]]
    return {
        "number": row["number"],
        "started": row["first"],
        "ended": ended,
        "how": "flew" if any(leg["mode"] == "plane" for leg in row["legs"]) else "drove",
        "stays": [{"hub": stay["hub"], "dates": stay["dates"]} for stay in row["stays"]],
        "planned": {"places": places, "nights": row["nights"], "cost": row["cost"], "new": round(float(row["new"]), 1)},
        "logged": False,
    }


def days_of(first, last):
    start, end = datetime.date.fromisoformat(first).toordinal(), datetime.date.fromisoformat(last).toordinal()
    return [datetime.date.fromordinal(day).isoformat() for day in range(start, end + 1)]


def spans_of(days, away):
    """The days of days not in away, as runs [(first, last)]."""
    spans = []
    for day in days:
        if day in away:
            continue
        if (
            spans
            and datetime.date.fromisoformat(spans[-1][1]).toordinal() + 1
            == datetime.date.fromisoformat(day).toordinal()
        ):
            spans[-1] = (spans[-1][0], day)
        else:
            spans.append((day, day))
    return spans


def year_rows(today, seen, problem, state, plan, this_week, rest_of_year, timeline=None, week_chances=None, away=()):
    """The rest of the year as rows in date order, one per trip and one per week at home.

    Args:
        today: a date.
        seen: the year list (model names).
        plan: the regional plan (screens.plan_with).
        this_week: this week's outings (screens.weekend "outings").
        rest_of_year: screens.weekend's later weeks, [{"week", "outings"}].
        timeline: year_page.year_timeline's rows, or None for the home area only.
        week_chances: the year plan's chances by week.
        away: the days on a trip (year_plan.trip_days).

    Returns:
        [{"id", "kind" ("home" or "trip"), "first", "last", "spans", "new", "now", ...}]. This week's row takes the sum
        of its outing cards as its number, so the row and its cards agree.
    """
    away = set(away)
    today_text = today.isoformat()
    rows = []
    home = home_week_chances(problem, state, plan)
    year = today.year
    weeks = [(state.week, [outing["stops"] for outing in this_week or []])] + [
        (year_and_week(week["week"]["first"])[1], week["outings"]) for week in rest_of_year
    ]
    for week, outings in weeks:
        days = [iso_day(day) for day in range(first_day_of_week(year, week), last_day_of_week(year, week) + 1)]
        days = [day for day in days if day >= today_text]
        spans = spans_of(days, away)
        if not spans or (not outings and week != state.week):
            continue
        rows.append(
            {
                "id": "w{}".format(week),
                "kind": "home",
                "first": spans[0][0],
                "last": spans[-1][1],
                "spans": spans,
                "outings": outings,
                "count": len(outings),
                "week": week,
                "chances": home.get(week, {}),
                "now": week == state.week and today_text not in away,
            }
        )
    for trip in timeline or []:
        if trip["kind"] != "trip" or trip["first"] is None or trip["last"] < today_text:
            continue
        rows.append(
            {
                "id": "t{}".format(trip["number"]),
                "kind": "trip",
                "first": trip["first"],
                "last": trip["last"],
                "spans": [(trip["first"], trip["last"])],
                "trip": trip,
                "chances": trip_chances(trip, week_chances or {}),
                "days": len(days_of(trip["first"], trip["last"])),
                "modes": sorted({leg["mode"] for leg in trip["legs"]}, key=["car", "plane"].index),
                "now": trip["first"] <= today_text <= trip["last"],
            }
        )
    rows.sort(key=lambda row: (row["first"], row["kind"] != "trip"))
    missing = {}
    for row in rows:
        row["new"] = new_birds(row.pop("chances"), seen, missing)
        cards = [outing.get("expected_new_species") for outing in this_week or []]
        if row["kind"] == "home" and row["week"] == state.week and cards and None not in cards:
            row["new"] = float(sum(cards))
    return rows


def past_trips(saved, today):
    """This year's trips already over or skipped (the trip log), [{"number", "first", "last", "places", "how", ...}]."""
    year = str(today.year)
    past = []
    for entry in saved.get("trip_log", []):
        over = entry.get("ended") and entry["ended"] < today.isoformat()
        skipped = entry.get("skipped") and entry.get("started", "") <= today.isoformat()  # not taken: folded at once
        if str(entry.get("started", "")).startswith(year) and (over or skipped):
            past.append(
                {
                    "number": entry.get("number"),
                    "first": entry["started"],
                    "last": entry["ended"],
                    "places": [stay["hub"] for stay in entry.get("stays", [])],
                    "how": entry.get("how"),
                    "skipped": bool(entry.get("skipped")),
                }
            )
    return sorted(past, key=lambda entry: entry["first"])


def week_rows(
    today,
    seen,
    problem,
    state,
    plan,
    this_week,
    rest_of_year,
    timeline=None,
    week_chances=None,
    away=(),
    tables=None,
    hubs=None,
    home=None,
):
    """Year's rows, one per planner week from this week to Dec 31.

    Each row holds, in day order, the week's home outings and the part of any trip that falls in it, so a trip that
    crosses into the next week is in both rows. A trip's birds count in the week its outings fall in.

    Returns:
        [{"id": "w<week>", "week", "first", "last", "now", "next", "items", "new", "trip", "map"}], where each item is
        {"kind": "outing", "stops", "places", "day", "card", "new"} or {"kind": "trip", "trip", "from_day", "to_day",
        "days", "first", "last", "places", "new"}.
    """
    away = set(away)
    today_text = today.isoformat()
    year = today.year
    home_chances = home_week_chances(problem, state, plan)
    outings_by_week = week_outings(problem, state, plan, this_week, rest_of_year, tables)
    trips = [trip for trip in (timeline or []) if trip["kind"] == "trip" and trip["first"] is not None]
    last_week = year_and_week("{}-12-31".format(year))[1]
    rows = []
    missing = {}
    for week in range(state.week, last_week + 1):
        first, last = iso_day(first_day_of_week(year, week)), iso_day(last_day_of_week(year, week))
        items = []
        for outing in outings_by_week.get(week, []):
            items.append(
                dict(outing, kind="outing", sort=outing["day"] or first_free_day(first, last, away, today_text))
            )
        items += trip_items(trips, first, last, today_text, (week_chances or {}).get(str(week), {}))
        items.sort(key=lambda item: (item["sort"], item["kind"] != "outing"))
        # Home outings share the week's home chances equally.
        outings_here = [item for item in items if item["kind"] == "outing"]
        home_new = new_birds(home_chances.get(week, {}), seen, missing)
        for item in outings_here:
            item["new"] = home_new / len(outings_here)
        for item in items:
            if item["kind"] == "trip":
                item["new"] = new_birds(item.pop("chances"), seen, missing)
        cards = [item["new_card"] for item in outings_here]
        if week == state.week and cards and None not in cards:
            for item in outings_here:  # this week's outings say their own cards' numbers, so the row and cards agree
                item["new"] = float(item["new_card"])
        pins = week_pins(items, hubs)
        rows.append(
            {
                "id": "w{}".format(week),
                "week": week,
                "first": first,
                "last": last,
                "items": items,
                "none_reason": no_outing_reason(problem, state, plan, week)
                if not items and week > state.week
                else None,
                "new": sum(item["new"] for item in items),
                "now": week == state.week,
                "next": week == state.week + 1,
                "trip": any(item["kind"] == "trip" for item in items),
                "map": {"home": home, "outings": pins} if pins and home and None not in home else None,
            }
        )
    return rows


def no_outing_reason(problem, state, plan, week):
    """Why a later week at home has no outing, from what the planner already holds.

    Returns "busy" (the calendar leaves no day at home), "money" (the money left after earlier outings is less than the
    cheapest outing), "saves" (the plan keeps the money for weeks that find more) or "nothing" (no outing is worth it).
    """
    if (getattr(problem, "week_outings_cap", None) or {}).get(week) == 0:
        return "busy"
    if not hasattr(problem, "has_money_limit"):  # a problem made up in a test: no reason given
        return None
    if not problem.has_money_limit:
        return "nothing"
    spent = 0.0
    for earlier, trips in plan.items():
        if state.week <= earlier < week:
            spent += sum(float(problem.trip_costs[trip]) for trip in (trips if isinstance(trips, list) else [trips]))
    if problem.number_of_trips == 0 or state.budget_remaining - spent < float(problem.trip_costs.min()):
        return "money"
    return "saves"


def week_outings(problem, state, plan, this_week, rest_of_year, tables):
    """Each week's home outings, {planner week: [{"stops", "places", "day", "card", "new_card"}]}.

    This week's come from its outing cards, later weeks' from rest_of_year, and their places from the tables.
    """
    outings_by_week = {
        state.week: [
            {
                "stops": outing["stops"],
                "places": outing.get("places") or [],
                "day": str(outing["day"]),
                "card": outing,
                "new_card": outing.get("expected_new_species"),
            }
            for outing in this_week or []
        ]
    }
    for week in rest_of_year:
        number = year_and_week(week["week"]["first"])[1]
        trips = plan.get(number, [])
        trips = trips if isinstance(trips, list) else [trips]
        places = (
            [[place_of(problem, tables, stop) for stop in problem.trips[trip].hotspot_indices] for trip in trips]
            if tables is not None and len(trips) == len(week["outings"])
            else [[] for _ in week["outings"]]
        )
        outings_by_week[number] = [
            {"stops": stops, "places": where, "day": None, "card": None, "new_card": None}
            for stops, where in zip(week["outings"], places)
        ]
    return outings_by_week


def trip_items(trips, first, last, today_text, week_trip_chances):
    """The part of each trip in the week first..last, as week row items.

    The week's trip chances go with the first trip in it only, so they count once.
    """
    items = []
    for trip in trips:
        trip_last = trip_end(trip)
        if trip_last < first or trip["first"] > last or trip_last < today_text:
            continue
        all_days = days_of(trip["first"], trip_last)
        here = [day for day in all_days if first <= day <= last]
        sleeps = [stay["hub"] for stay in trip["stays"] if any(first <= day <= last for day in stay["dates"])]
        items.append(
            {
                "kind": "trip",
                "trip": trip,
                "from_day": all_days.index(here[0]) + 1,
                "to_day": all_days.index(here[-1]) + 1,
                "days": len(all_days),
                "first": here[0],
                "last": here[-1],
                "places": unique(sleeps) or unique([stay["hub"] for stay in trip["stays"]]),
                "chances": week_trip_chances,
                "sort": here[0],
            }
        )
        week_trip_chances = {}
    return items


SCALE_STEPS = 16  # bisection steps for each trip's factor
SCALE_MOST = (
    64.0  # a factor past which every chance of the trip is 1: its number cannot be reached, the rows keep theirs
)


def trips_scaled(timeline, week_chances, trip_missing, home, seen, first_week, last_week, year, today_text):
    """Scales each trip's chances so that its weeks on Year add up to the trip's own number.

    A trip's own number counts it against the year plan's home stays, while Year's weeks count it against the regional
    plan's outings near home. One factor per trip makes the trip, counted in date order against the regional home weeks
    (as week_rows counts them), find its own number. The same scaled chances then give the Dec 31 number, so the trip,
    its weeks and Dec 31 agree.

    Args:
        timeline: year_page.year_timeline's rows (a trip's "new" is its own number).
        week_chances, trip_missing: the trips' side (trip_day.trip_side_now).
        home: home_week_chances.
        first_week, last_week: the planner weeks Year shows.

    Returns:
        (week_chances, trip_missing) scaled, or as given when there is no trip to scale.
    """
    trips = [
        trip
        for trip in (timeline or [])
        if trip["kind"] == "trip" and trip["first"] is not None and trip_end(trip) >= today_text
    ]
    owner = {}  # planner week as text: the trip whose share its chances are
    for week in range(first_week, last_week + 1):
        first, last = iso_day(first_day_of_week(year, week)), iso_day(last_day_of_week(year, week))
        here = [trip for trip in trips if not (trip_end(trip) < first or trip["first"] > last)]
        if here and week_chances.get(str(week)):
            owner[str(week)] = here[0]["first"]
    if not owner:
        return week_chances, trip_missing
    target = {trip["first"]: float(trip.get("new") or 0.0) for trip in trips}
    factor = {first: 1.0 for first in set(owner.values()) if target[first] > 0.0}
    if not factor:
        return week_chances, trip_missing

    def scaled_week(key):
        k = factor.get(owner.get(key), 1.0)
        return {name: min(1.0, chance * k) for name, chance in week_chances.get(key, {}).items()}

    def walk(missing, start, until, first=None):  # count the weeks start..until into missing; the trip `first`'s share
        share = 0.0
        for week in range(start, until + 1):
            new_birds(home.get(week, {}), seen, missing)  # the week's home outings first, as week_rows counts them
            key = str(week)
            if key in owner:
                found = new_birds(scaled_week(key), seen, missing)
                if owner[key] == first:
                    share += found
        return share

    # Fit each trip's factor by bisection, in date order: a trip's share depends only on itself and the trips before it.
    # Two passes settle trips whose weeks interleave.
    order = sorted(factor, key=lambda first: min(int(key) for key, owned in owner.items() if owned == first))
    for _ in range(2):
        for first in order:
            start = min(int(key) for key, owned in owner.items() if owned == first)
            until = max(int(key) for key, owned in owner.items() if owned == first)
            before = {}
            walk(before, first_week, start - 1)

            def share_of(k, first=first, before=before, start=start, until=until):
                factor[first] = k
                return walk(dict(before), start, until, first)

            low, high = 0.0, 1.0
            while share_of(high) < target[first] and high < SCALE_MOST:
                low, high = high, high * 2
            for _ in range(SCALE_STEPS):
                middle = (low + high) / 2
                if share_of(middle) < target[first]:
                    low = middle
                else:
                    high = middle
            factor[first] = (low + high) / 2
    weeks = dict(week_chances)
    ratio = {}
    for key in owner:
        if owner[key] not in factor:
            continue
        weeks[key] = scaled_week(key)
        for name, chance in week_chances[key].items():
            before, after = 1.0 - chance, 1.0 - weeks[key][name]
            ratio[name] = ratio.get(name, 1.0) * (after / before if before > 1e-9 else 1.0)
    missing_scaled = dict(trip_missing)
    for name, value in ratio.items():
        missing_scaled[name] = min(1.0, max(0.0, missing_scaled.get(name, 1.0) * value))
    return weeks, missing_scaled


def new_birds(chances, seen, missing):
    """Expected new birds of one part of the year, each species not yet seen counting (1 - p_earlier) x p.

    missing ({species: chance every earlier part missed it}) is updated in place.
    """
    new = 0.0
    for name, chance in chances.items():
        if name in seen:
            continue
        before = missing.get(name, 1.0)
        new += before * chance
        missing[name] = before * (1 - chance)
    return new


def week_pins(items, hubs):
    """The week map's pins, [[{label, name, at}]].

    A home outing's stops are numbered by outing ("1.2" is outing 1, stop 2); a trip's places are lettered in the order
    the trip goes (A, B, C), so places far apart never share one number.
    """
    from bigbird.website.common import map_stops

    pins = []
    outings_seen = 0
    letters = iter("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    home_outings = sum(1 for item in items if item["kind"] == "outing" and item["places"])
    for item in items:
        if item["kind"] == "outing" and item["places"]:
            outings_seen += 1
            pins.append(map_stops(item["places"], str(outings_seen) if home_outings > 1 or len(items) > 1 else None))
        elif item["kind"] == "trip" and hubs is not None:
            spots = [hubs[place] for place in item["places"] if place in hubs]
            if spots:
                pins.append(
                    [
                        {"label": next(letters, "·"), "name": spot.name, "at": [spot.latitude, spot.longitude]}
                        for spot in spots
                    ]
                )
    return pins


def unique(names):
    return list(dict.fromkeys(names))


def first_free_day(first, last, away, today_text):
    for day in days_of(first, last):
        if day >= today_text and day not in away:
            return day
    return first


def place_of(problem, tables, stop):
    row = tables.hotspots[stop]
    return {"name": problem.hotspot_names[stop], "latitude": row["latitude"], "longitude": row["longitude"]}


# Year shows this many weeks; the later ones go behind "Show the rest of the year".
FIRST_WEEKS = 8


def first_weeks(rows, opened=None, first=FIRST_WEEKS):
    """Splits Year's week rows into (shown, rest, rest_open).

    rest_open is True when the week the address opens is among the later ones. Two or fewer later weeks are shown with
    the rest, since hiding one or two rows saves nothing.
    """
    if len(rows) <= first + 2:
        return list(rows), [], False
    shown, rest = list(rows[:first]), list(rows[first:])
    return shown, rest, any(row["id"] == opened for row in rest)


def trips_changed(before, now):
    """The trips that changed since Year was last shown, each as (first day, last day, places) in before and now.

    Returns:
        [{"kind", "places", "first", "last", "was_first", "was_last"}] in date order. A trip with the same places on
        other dates "moved"; a trip only in now is "new"; one only in before is "dropped".
    """
    before = [tuple(entry) for entry in before or []]
    now = [tuple(entry) for entry in now or []]
    changes = []
    unmatched_before = [entry for entry in before if entry not in now]
    unmatched_now = [entry for entry in now if entry not in before]
    for entry in list(unmatched_now):
        same = next((old for old in unmatched_before if list(old[2]) == list(entry[2])), None)
        if same is not None:
            changes.append(
                {
                    "kind": "moved",
                    "places": list(entry[2]),
                    "first": entry[0],
                    "last": entry[1],
                    "was_first": same[0],
                    "was_last": same[1],
                }
            )
            unmatched_before.remove(same)
            unmatched_now.remove(entry)
    changes += [{"kind": "new", "places": list(e[2]), "first": e[0], "last": e[1]} for e in unmatched_now]
    changes += [{"kind": "dropped", "places": list(e[2]), "first": e[0], "last": e[1]} for e in unmatched_before]
    return sorted(changes, key=lambda change: change["first"])


def trip_keys(timeline, today_text):
    return [
        [trip["first"], trip_end(trip), unique([stay["hub"] for stay in trip["stays"]])]
        for trip in timeline or []
        if trip["kind"] == "trip" and trip["first"] is not None and trip["last"] >= today_text
    ]
