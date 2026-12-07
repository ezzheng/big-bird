"""A trip day planned again from where the birder is: Next on a day of a trip under way.

The year plan is kept as it is while a trip is under way (year_page.trip_under_way), so the day is planned by the
continental planner's day level (bigbird/continental/stay.py plan_days) from the stay itself: its hub, the outing days
left, the hotspots already birded on the trip, the birds seen today and "Back to base by". The rest of the year is the
saved plan's later stays, fixed as they are, so the weights and the year line come from the plan the birder has.
A hub's outing list is built once and kept (about 1-11 s the first time).
"""

import datetime

import numpy

from bigbird.continental import screens as continental_screens
from bigbird.continental.planner import Stay, week_stays, week_value
from bigbird.continental.profile import load_big_year_profile
from bigbird.continental.situation import read_continental_situation
from bigbird.continental.stay import HubLocal, plan_days
from bigbird.website import year_plan
from bigbird.website.common import home_of, today_of
from bigbird.website.my_setup import not_done_days, rest_days, saved_season


def stay_under_way(row, today, free=()):
    """(stay, its outing days left from today) for the stay today is a day of, or None on a day of travel.

    Args:
        row: the trip's year_timeline row.
        free: the days kept free.
    """
    text = today.isoformat()
    for stay in row["stay_data"]:
        if text in stay["dates"]:
            left = [day for day in stay["dates"] if day >= text and day not in free]
            return stay, left
    return None


def stay_arriving(row, today, free=()):
    """(stay, [today and its outing days]) when today is a travel day that reaches a stay's base, else None.

    The trip does not know the flight's times, so the day is planned only for the hours the birder gives
    (plan_trip_day).
    """
    tomorrow = (today + datetime.timedelta(days=1)).isoformat()
    for stay in row["stay_data"]:
        if stay["dates"] and stay["dates"][0] == tomorrow and today.isoformat() >= row["first"]:
            return stay, [today.isoformat()] + [day for day in stay["dates"] if day not in free]
    return None


def stay_leaving(row, today):
    """(the stay slept at last, [today]) on the trip's way home day, else None.

    As on an arrival day, an outing before the flight is planned only for the hours the birder gives.
    """
    text = today.isoformat()
    home = [
        leg
        for leg in row["legs"]
        if leg["to"] == "home" and (text in leg["dates"] or (not leg["dates"] and leg.get("day") == text))
    ]
    if not home or any(text in stay["dates"] for stay in row["stay_data"]):
        return None
    before = [stay for stay in row["stay_data"] if stay["dates"] and stay["dates"][-1] < text]
    if not before:
        return None
    named = [stay for stay in before if stay["hub_name"] == home[0]["from"]]  # the place the way home leaves from
    return max(named or before, key=lambda stay: stay["dates"][-1]), [text]


def stay_travelled(row, today, free=()):
    """The stay a day of travel can be birded at (stay_arriving, else stay_leaving), or None."""
    if stay_under_way(row, today, free) is not None:
        return None
    return stay_arriving(row, today, free) or stay_leaving(row, today)


def done_on_trip(saved, first, last=None):
    """The hotspots ticked Done on this trip so far; callers add Next's "Done earlier today"."""
    from bigbird.website.my_setup import trip_done

    return trip_done(saved, first, last)


def outings_before(saved, row, today):
    """The trip's outings before today, [(date, stay or None, stops)] in date order.

    A past day counts as its Done ticks say, else as it was last planned (earlier_cards). The year plan counts these
    days as birded, so the days planned again do too: their hotspots are not sent to again. A rest day, a day with a
    flight, and a day the birder says they didn't do (my_setup.not_done_days) have none unless ticked.
    """
    text = today.isoformat()
    skipped = set(rest_days(saved)) | flying_days(row)
    ticked = (saved.get("outings") or {}).get("done") or {}
    found = {}
    for stay in row["stay_data"]:
        for outing in stay.get("outings", []):
            if (
                outing["date"]
                and outing["stops"]
                and row["first"] <= outing["date"] < text
                and outing["date"] not in skipped
            ):
                found[outing["date"]] = (stay, list(outing["stops"]))
    for date, card in earlier_cards(saved, row["first"], today).items():
        if card.get("outing") and card["outing"]["stops"]:
            found[date] = (stay_at(row, date, card["outing"]["place"]), list(card["outing"]["stops"]))
        else:
            found.pop(date, None)
    for date, stops in ticked.items():
        if row["first"] <= date < text and stops:
            found[date] = (found[date][0] if date in found else stay_at(row, date), list(stops))
    for date in not_done_days(saved):
        found.pop(date, None)
    return [(date, stay, stops) for date, (stay, stops) in sorted(found.items())]


def stay_at(row, date, place=None):
    """The stay a day's outing was birded from: that day's stay (of place, when given), else place's stay, or None."""
    stays = [stay for stay in row["stay_data"] if place is None or stay["hub_name"] == place]
    return next((stay for stay in stays if date in stay["dates"]), stays[0] if stays and place is not None else None)


def trip_of_stops(local, stops):
    """The number of the place's outing that visits exactly these hotspots, or None."""
    found = getattr(local, "trip_by_stops", None)
    if found is None:
        found = {}
        for number, trip in enumerate(local.problem.trips):
            found.setdefault(frozenset(local.hotspot_names[index] for index in trip.hotspot_indices), number)
        local.trip_by_stops = found
    return found.get(frozenset(stops))


def plan_after(season, problem, week):
    """The saved plan's stays after this week as a plan, {planner week: the week's stays}."""
    plan = {}
    for stay in season.get("stays", []):
        index = int(stay["week"]) - 1
        if index <= week or not any(hub.id == stay["hub"] for hub in problem.hubs):
            continue
        earlier = week_stays(plan[index]) if index in plan else ()
        plan[index] = week_value(
            earlier + (Stay(problem.model.hub_number(stay["hub"]), int(stay["days"]), int(stay.get("package", 0))),)
        )
    return plan


def hub_local(app, problem, hub):
    locals_ = app.config.setdefault("HUB_LOCALS", {})
    key = (id(problem.model), hub)
    if key not in locals_:
        locals_[key] = HubLocal(problem.model, hub, problem.profile)
    return {hub: locals_[key]}


def planner_of(app):
    if app.config.get("YEAR_PLANNER") is None:
        app.config["YEAR_PLANNER"] = year_plan.YearPlanner(app.config["CONTINENTAL"])
    return app.config["YEAR_PLANNER"]


def trip_alerts(saved, today):
    """The saved alerts a trip's days weigh, in the continental situation's form.

    These are the alerts saved with a point (alerts_page.change_alerts). The day level (stay.plan_days) weighs each at
    the stay's place: an outing that reaches the bird gains the chance it is still there times finding it (report Sec.
    2). An alert with no point is the home plan's, and one whose dates are past is left out.
    """
    found = []
    for alert in saved["situation"].get("alerts", []):
        first = alert.get("first_reported")
        last = alert.get("last_reported", first)
        if (
            "latitude" not in alert
            or "longitude" not in alert
            or not first
            or not last
            or not first <= last <= today.isoformat()
        ):
            continue
        entry = {
            "species": alert["species"],
            "latitude": float(alert["latitude"]),
            "longitude": float(alert["longitude"]),
            "first_reported": first,
            "last_reported": last,
        }
        if alert.get("missed_on"):
            entry["missed_on"] = list(alert["missed_on"])
        found.append(entry)
    return found


def weighed_alerts(info):
    """The alerts a trip's days weighed, [[species, latitude, longitude]], from read_trip_situation's info."""
    return [
        [alert["species"], alert["latitude"], alert["longitude"]]
        for alert, description in zip(info.get("alert_inputs", []), info["alerts"])
        if description.get("where") is None and not description.get("on_list") and "belief" in description
    ]


def read_trip_situation(app, saved, profile, situation, model):
    """The trip's continental situation with the alerts it weighs (trip_alerts) for species the year model knows.

    Without the alerts when they cannot be read, so an alert never stops the day from being planned.
    info["alert_inputs"] holds the alerts read, in the order of info["alerts"].
    """
    from bigbird.situation import match_names

    alerts = [
        alert
        for alert in trip_alerts(saved, datetime.date.fromisoformat(situation["date"]))
        if not match_names([alert["species"]], model.species_names, use_codes=True)[1]
    ]
    if alerts:
        try:
            info = read_continental_situation(
                app.config["CONTINENTAL"], profile, dict(situation, alerts=alerts), model=model
            )
            return dict(info, alert_inputs=alerts)
        except ValueError:
            pass
    return read_continental_situation(app.config["CONTINENTAL"], profile, situation, model=model)


def trip_missing_now(app, saved, season):
    """{species: chance the plan's trips miss it}, with the trip under way as Next shows it (trip_side_now)."""
    return trip_side_now(app, saved, season)["trip_missing"]


def trip_side_now(app, saved, season):
    """The trips' side of the year with the trip under way counted as Next shows its days.

    The year plan is kept as it is while a trip is under way, so its numbers would not follow a rested or replanned day.
    Here each of the trip's stays has its package taken out of the missing chances and its days as shown
    (today_page.trip_days_shown, shown_chances) put back, in the year's chances and in the stay's week. Birds seen today
    count as found. Year's numbers, Next's cards and year line, and the PDF then agree.

    Returns:
        {"trip_missing", "week_chances", "trip_new": {the trip's first day: its own number}}, or the season's own values
        with no trip under way (or no year model).
    """
    from bigbird.website.year_page import skipped_trips, trip_under_way

    missing = season.get("trip_missing") or {}
    weeks = season.get("week_chances") or {}
    plain = {"trip_missing": missing, "week_chances": weeks, "trip_new": {}}
    row = (
        trip_under_way(season, today_of(app), (saved.get("year_plan") or {}).get("made"), skipped_trips(saved))
        if "stays" in season
        else None
    )
    found = year_model(app, saved) if row is not None else None
    if found is None:
        return plain
    model, profile = found
    shown = shown_days(app, saved)
    if shown is None:
        return plain
    names = model.species_names
    days = shown_chances(app, model, profile, row, shown)
    chance = numpy.array([missing.get(name, 1.0) for name in names])
    week_missing = {}  # {planner week as text: the chance that week's trip days miss each species}
    trip_missing = numpy.ones(len(names))  # the chance the trip's days as shown miss each species
    for stay in row["stay_data"]:
        try:
            packages = model.packages[model.hub_number(stay["hub"])]
        except ValueError:  # a hub the year model does not have
            continue
        days_planned, week, package = int(stay["days"]), int(stay["week"]) - 1, int(stay.get("package", 0))
        if packages is None or days_planned < 1:
            continue
        index = packages.species_index
        planned = 1.0 - packages.cumulative[week, package, days_planned - 1].astype(float)
        kept = numpy.ones(len(names))
        for _, day_stay, day_missing in days:
            if day_stay is stay:
                kept *= day_missing
        trip_missing *= kept
        # Divide the stay's package out (a stay sure to find a bird leaves the rest unknown, counted as 1), then
        # multiply the days as shown in.
        others = numpy.where(planned > 1e-9, chance[index] / numpy.maximum(planned, 1e-9), 1.0)
        chance[index] = numpy.minimum(others, 1.0)
        chance = chance * kept
        # The same for the stay's planner week.
        key = str(week)
        if key not in week_missing:
            week_missing[key] = numpy.array([1.0 - weeks.get(key, {}).get(name, 0.0) for name in names])
        here = week_missing[key]
        others = numpy.where(planned > 1e-9, here[index] / numpy.maximum(planned, 1e-9), 1.0)
        here[index] = numpy.minimum(others, 1.0)
        week_missing[key] = here * kept
    # A week whose trip days are this trip's alone gets exactly this trip's days as shown, so the week's share is never
    # more than the trip's own number.
    ours = set((int(stay["week"]), stay["hub"]) for stay in row["stay_data"])
    for key in list(week_missing):
        shared = [
            stay
            for stay in season.get("stays", [])
            if str(int(stay.get("week", 0)) - 1) == key
            and not stay.get("at_home")
            and (int(stay["week"]), stay["hub"]) not in ours
        ]
        if not shared:
            week_missing[key] = numpy.ones(len(names))
            for _, day_stay, day_missing in days:
                if str(int(day_stay["week"]) - 1) == key:
                    week_missing[key] = week_missing[key] * day_missing
    seen = set(saved["situation"].get("species_seen", []))
    today = seen_today_on_trip(saved, row, today_of(app))
    for number, name in enumerate(names):
        if name in today:
            chance[number] = 0.0
    now = {names[number]: round(float(chance[number]), 6) for number in numpy.flatnonzero(chance < 1)}
    weeks = dict(weeks)
    for key, here in week_missing.items():
        # A bird seen today is in effect on the list, so no row counts it again.
        weeks[key] = {
            names[number]: round(float(1.0 - here[number]), 4)
            for number in numpy.flatnonzero(1.0 - here >= year_plan.WEEK_CHANCE_SHOWN)
            if names[number] not in today
        }
    # The trip's own number: its days' birds not on the list nor seen today, as Next's day cards add up.
    open_ = numpy.array([name not in seen and name not in today for name in names], dtype=float)
    return {
        "trip_missing": now,
        "week_chances": weeks,
        "trip_new": {row["first"]: float(((1.0 - trip_missing) * open_).sum())},
    }


def seen_today_on_trip(saved, row, today):
    """The names seen today on the trip under way (Next's "Seen today"); they join the year list tomorrow."""
    found = saved.get("trip_today") or {}
    if found.get("date") != today.isoformat() or found.get("first") != row["first"]:
        return set()
    return set(found.get("seen") or [])


def year_model(app, saved):
    """(the year model, this setup's Big Year profile), or None when they cannot be read."""
    try:
        offer = year_plan.trips_offer(app, home_of(saved))
        values, _ = year_plan.continental_inputs(saved, today_of(app), offer["area"])
        values.pop("calendar", None)
        profile = load_big_year_profile(values=values)
        planner = planner_of(app)
        with planner.lock:
            return planner.model_for(profile), profile
    except (ValueError, OSError, KeyError):
        return None


def shown_days(app, saved):
    """The trip under way's days as Next shows them (today_page.trip_days_shown), or None off a trip."""
    from bigbird.website.today_page import trip_days_shown, trip_today

    on_trip = trip_today(app, saved)
    if on_trip is None:
        return None
    return trip_days_shown(saved, on_trip, today_of(app))[0]


def local_of(app, model, profile, hub):
    """A hub's local planner for the year model, built once and kept (as hub_local)."""
    locals_ = app.config.setdefault("HUB_LOCALS", {})
    key = (id(model), hub)
    if key not in locals_:
        locals_[key] = HubLocal(model, hub, profile)
    return locals_[key]


def shown_chances(app, model, profile, row, days):
    """The chance each outing day as shown misses each species, [(date, stay, array over the year model's species)].

    An outing is its place's outing of exactly its stops (trip_of_stops), else its targets' chances (a Done tick of only
    some stops). An alerted bird it goes for counts its chance.
    """
    names = model.species_names
    index_of = {name: number for number, name in enumerate(names)}
    found = []
    for day in sorted(days, key=lambda day: day["date"]):
        outing = day.get("outing")
        if not outing or not outing.get("stops"):
            continue
        stay = stay_at(row, day["date"], outing.get("place"))
        if stay is None:
            continue
        missing = numpy.ones(len(names))
        try:
            hub = model.hub_number(stay["hub"])
            local = local_of(app, model, profile, hub)
            trip = trip_of_stops(local, outing["stops"])
        except (ValueError, OSError, KeyError):
            local, trip = None, None
        if trip is not None:
            q = local.problem.trip_probabilities_by_week[int(stay["week"]) - 1][trip].astype(float)
            missing[local.species_index] = 1.0 - q
        else:
            for target in outing.get("targets") or []:
                if target["species"] in index_of:
                    missing[index_of[target["species"]]] *= 1.0 - float(target["chance"])
        for alert in outing.get("alerts") or []:
            if alert["species"] in index_of:
                missing[index_of[alert["species"]]] *= 1.0 - float(alert["chance"])
        found.append((day["date"], stay, missing))
    return found


def renumbered(app, saved, row, days):
    """The trip's days with each outing's new birds counted again in date order from shown_chances.

    Each bird counts once from the trip's first outing, so the days add up to the trip's own number on Year
    (trip_side_now's "trip_new").

    Returns:
        (days, their sum), or (days as given, None) when the year model cannot be read.
    """
    found = year_model(app, saved)
    if found is None:
        return days, None
    model, profile = found
    names = model.species_names
    seen = set(saved["situation"].get("species_seen", [])) | seen_today_on_trip(saved, row, today_of(app))
    open_ = numpy.array([name not in seen for name in names], dtype=float)
    new_of = {}
    so_far = numpy.ones(len(names))
    for date, _, missing in shown_chances(app, model, profile, row, days):
        new_of[date] = float(((1.0 - missing) * so_far * open_).sum())
        so_far *= missing
    out = []
    for day in days:
        if day.get("outing") and day["date"] in new_of:
            # Counted from the trip's first outing ("beyond outings 1 and 2", parts.trip_outing).
            day = dict(day, outing=dict(day["outing"], new=new_of[day["date"]], beyond_earlier=True))
        out.append(day)
    first = next((day["number"] for day in out if day.get("outing")), None)
    out = [
        dict(day, outing=dict(day["outing"], since=first))
        if day.get("outing") and day["outing"].get("replanned")
        else day
        for day in out
    ]
    return out, sum(new_of.values())


def plan_trip_day(app, saved, row, inputs, with_inputs=True):
    """Today planned from the stay: continental screens.today's data, or None when today is not a day of a stay.

    On a day of travel to or from a stay (stay_arriving, stay_leaving), today is planned at that stay only when the
    birder gave the hours they have there.

    Args:
        row: the trip's year_timeline row.
        inputs: Next's saved trip inputs, {"done", "seen", "hours"} or {}.
        with_inputs: False plans the day as it stood before the inputs (the year line's "was").
    """
    from bigbird.continental import screens as continental_screens

    today = today_of(app)
    free = rest_days(saved)
    found = stay_under_way(row, today, free)
    travel_day = found is None and with_inputs and bool(inputs.get("hours"))
    if travel_day:
        found = stay_travelled(row, today, free)
    if found is None:
        return None
    stay, left = found
    offer = year_plan.trips_offer(app, home_of(saved))
    values, _ = year_plan.continental_inputs(saved, today, offer["area"])
    values.pop("calendar", None)  # the stay's days are given as the stay's, below
    profile = load_big_year_profile(values=values)
    planner = planner_of(app)
    done = done_on_trip(saved, row["first"], row.get("last")) + (list(inputs.get("done", [])) if with_inputs else [])
    done += [stop for _, _, stops in outings_before(saved, row, today) for stop in stops if stop not in done]
    seen_today = list(inputs.get("seen", [])) if with_inputs else []
    flown = any(leg["mode"] == "plane" for leg in row["legs"] if leg["from"] == "home")
    situation = {
        "date": today.isoformat(),
        "species_seen": list(saved["situation"].get("species_seen", [])),
        "location": stay["hub"],
        "away_since": row["first"],
        "flown": flown,
        "stay": {"hub": stay["hub"], "done": done, "days_left": max(len(left), 1), "seen_today": seen_today},
    }
    taken = year_plan.trips_taken(saved, today)
    if taken:
        situation["trips_taken"] = taken
    with planner.lock:  # the model is the planner's, which a year plan may be loading
        model = planner.model_for(profile)
    info = read_trip_situation(app, saved, profile, situation, model)
    problem, state = info["problem"], info["state"]
    plan = plan_after(saved_season(saved), problem, state.week)
    route = problem.evaluate(plan, state)
    hub = problem.model.hub_number(stay["hub"])
    hours = inputs.get("hours") if with_inputs else None
    data = continental_screens.today(
        info, (plan, route), hub_local(app, problem, hub), first_day_hours=hours, outing_on_flight_day=travel_day
    )
    data["stay"] = stay
    return data


def trip_day_card(data, number, hubs, folder):
    """The outing card of the day planned again, shaped as the trip page's (parts.trip_outing), or None with no outing.

    Args:
        folder: the year model's folder (its hubs' hotspots, for the Google Maps link).
    """
    from bigbird.continental.screens import hotspot_places

    if data is None or not data.get("days"):
        return None
    first = data["days"][0]
    stay = data["stay"]
    hub = hubs.get(stay["hub_name"])
    where = hotspot_places(folder, stay["hub"]) if hub is not None else {}
    places = [where[name] for name in first["stops"] if name in where]
    base = (
        {"latitude": hub.latitude, "longitude": hub.longitude} if hub is not None else (places[0] if places else None)
    )
    # Its new birds are counted from the year list as it is, so the card does not say "beyond outing 1".
    outing = {
        "new": first["expected_new_species"],
        "hours": first["hours"],
        "money": first["money"],
        "place": stay["hub_name"],
        "stops": first["stops"],
        "thin": first.get("thin", []),
        "places": places,
        "base": base,
        "targets": first["targets"],
        "targets_more": 0,
        "replanned": True,
        "alerts": first.get("alerts", []),
    }
    return {"date": first["date"], "number": number, "outing": outing, "travel": []}


def trip_clock(now, inputs, quarter, clock_on, last):
    """A trip day's clock: leaving, back to base by, and the hours between.

    Leaving is the birder's choice or now rounded up to the quarter hour; back to base by is the birder's choice or the
    year plan's day after leaving. The hours cap today's outing when the birder set them.
    """
    soonest = quarter(now, up=True)
    leaving = min(soonest, last)
    chosen = clock_on(now.date(), inputs.get("leaving"))
    if chosen is not None:
        leaving = min(max(chosen, soonest), last)
    back_by = clock_on(now.date(), inputs.get("back_by"))
    if back_by is None:
        back_by = min(quarter(leaving + datetime.timedelta(hours=year_plan.TRIP_OUTING_HOURS), up=False), last)
    hours = (back_by - leaving).total_seconds() / 3600
    return {
        "leaving": leaving,
        "back_by": back_by,
        "hours": hours,
        "late": hours <= 0,
        "set": bool(inputs.get("back_by") or inputs.get("leaving")),
    }


def flying_days(row):
    """The trip's days with a flight; a flight day has no outing."""
    return set(
        text for leg in row["legs"] if leg["mode"] == "plane" for text in (leg["dates"] or [leg.get("day")]) if text
    )


def days_left_by_stay(row, today, free=(), travel_hours=False, keep=()):
    """Every outing day left on the trip, by stay: [(stay, [ISO dates from today on])] in date order.

    A day kept free or with a flight has no outing. A day of travel (stay_travelled) is an outing day of the stay it
    reaches or leaves when the birder gave hours for it (travel_hours).

    Args:
        keep: dates whose card stays as it is (an outing ticked Done today).
    """
    text = today.isoformat()
    flights = flying_days(row)
    travelled = stay_travelled(row, today, free) if travel_hours else None
    found = []
    for stay in row["stay_data"]:
        dates = [
            day for day in stay["dates"] if day >= text and day not in free and day not in flights and day not in keep
        ]
        if travelled is not None and stay is travelled[0] and text not in keep:
            dates = sorted([text] + dates)
        if dates:
            found.append((stay, dates))
    return found


def trip_context(app, saved, row, anchor, days_left, inputs):
    """(info, plan, route): the trip's continental situation, and the rest of the year's plan without this trip's stays.

    Args:
        anchor: the stay the birder is at today, or the one they are travelling to.
    """
    today = today_of(app)
    offer = year_plan.trips_offer(app, home_of(saved))
    values, _ = year_plan.continental_inputs(saved, today, offer["area"])
    values.pop("calendar", None)
    profile = load_big_year_profile(values=values)
    planner = planner_of(app)
    flown = any(leg["mode"] == "plane" for leg in row["legs"] if leg["from"] == "home")
    situation = {
        "date": today.isoformat(),
        "species_seen": list(saved["situation"].get("species_seen", [])),
        "location": anchor["hub"],
        "away_since": row["first"],
        "flown": flown,
        "stay": {
            "hub": anchor["hub"],
            "done": [],
            "days_left": max(days_left, 1),
            "seen_today": list(inputs.get("seen", [])),
        },
    }
    taken = year_plan.trips_taken(saved, today)
    if taken:
        situation["trips_taken"] = taken
    with planner.lock:
        model = planner.model_for(profile)
    info = read_trip_situation(app, saved, profile, situation, model)
    problem, state = info["problem"], info["state"]
    season = saved_season(saved)
    ours = set((int(stay["week"]), stay["hub"]) for stay in row["stay_data"])
    others = dict(
        season, stays=[stay for stay in season.get("stays", []) if (int(stay["week"]), stay["hub"]) not in ours]
    )
    plan = plan_after(others, problem, state.week)
    return info, plan, problem.evaluate(plan, state)


def plan_rest_of_trip(app, saved, row, inputs, keep=None, weighed=None):
    """Plans every outing day left on the trip again ("Plan the rest of this trip again").

    The flights, dates and places slept stay as they are; only which hotspots each day visits is chosen again, by the
    continental planner's day level (stay.py plan_days), from what is known now. The days are planned greedily in date
    order, each species weighted by the chance that the rest of the year's plan and the trip's days planned before all
    miss it, so a bird today's outing will likely find is worth little on a later day. The result is saved as
    "trip_replan" (with_rest), so a reload shows the same days and the trip's PDF prints them.

    Args:
        inputs: Next's trip inputs, {"done", "seen", "hours"}.
        keep: {date: card} of cards ticked Done today; they are not planned again and their stops count as birded.
        weighed: a list to which the alerts the days weighed are added (weighed_alerts).

    Returns:
        The cards of every outing day left in date order (trip_day_card's shape, with "arrival" or "leaving" on a day of
        travel), or None when no outing day is left or the year model cannot plan the trip's hubs.
    """
    keep = keep or {}
    today = today_of(app)
    # The days kept free and the rest days have no outing.
    free = sorted(set((saved.get("trips") or {}).get("free_days", [])) | set(rest_days(saved)))
    by_stay = days_left_by_stay(row, today, free, bool(inputs.get("hours")), keep)
    if not by_stay:
        return None
    current = stay_under_way(row, today, free)
    anchor = current[0] if current is not None else by_stay[0][0]
    info, plan, route = trip_context(app, saved, row, anchor, len(by_stay[0][1]), inputs)
    problem, state = info["problem"], info["state"]
    if weighed is not None:
        weighed.extend(weighed_alerts(info))
    weights = problem.future_missed(state, plan).copy()
    seen = state.species_seen
    money = (
        max(state.budget_remaining - route.money, 0.0) + info.get("stay_reserve", 0.0)
        if problem.has_money_limit
        else None
    )
    done_names = done_on_trip(saved, row["first"], row.get("last")) + list(inputs.get("done", []))
    found_missing = numpy.ones(problem.number_of_species)  # the chance the trip's days planned so far miss each species
    # The outings taken (the days before today and the cards ticked Done today): their hotspots are birded and the birds
    # they likely found count as found, so a later day is planned for what they likely missed.
    taken = outings_before(saved, row, today) + [
        (date, stay_at(row, date, card["outing"]["place"]), card["outing"]["stops"])
        for date, card in sorted(keep.items())
    ]
    hub_ids = set(hub.id for hub in problem.hubs)
    for _date, stay, stops in taken:
        done_names += stops
        if stay is None or stay["hub"] not in hub_ids:
            continue
        hub = problem.model.hub_number(stay["hub"])
        local = hub_local(app, problem, hub)[hub]
        trip = trip_of_stops(local, stops)
        if trip is not None:
            missed = 1.0 - local.problem.trip_probabilities_by_week[int(stay["week"]) - 1][trip].astype(float)
            weights[local.species_index] *= missed
            found_missing[local.species_index] *= missed
    done_set = set(done_names)
    hubs = {hub.name: hub for hub in app.config.get("HUBS", [])}
    names = problem.model.species_names
    cards = []
    for stay, dates in by_stay:
        hub = problem.model.hub_number(stay["hub"])
        local = hub_local(app, problem, hub)[hub]
        # The hotspots birded, matched by their exact names.
        done = [row for row, name in enumerate(local.hotspot_names) if name in done_set]
        week = int(stay["week"]) - 1
        hours = inputs.get("hours") if dates[0] == today.isoformat() else None
        days = plan_days(
            local,
            week,
            len(dates),
            seen,
            weights,
            done,
            state.alerts,
            problem.detection_probability,
            money_left=money,
            first_day_hours=hours,
        )
        q = local.problem.trip_probabilities_by_week[week]
        where = continental_screens.hotspot_places(app.config["CONTINENTAL"], stay["hub"])
        place = hubs.get(stay["hub_name"])
        for date, day in zip(dates, days):
            missing_here = numpy.ones(len(local.species_index))
            if day["trip"] is not None and not day.get("chase_only"):
                missing_here = 1.0 - q[day["trip"]].astype(float)
            # Its new birds: what it adds to the trip's days before it.
            open_ = (~seen[local.species_index]) * found_missing[local.species_index]
            new = float(((1.0 - missing_here) * open_).sum()) + sum(alert["chance"] for alert in day["alerts"])
            places = [where[name] for name in day["stops"] if name in where]
            base = (
                {"latitude": place.latitude, "longitude": place.longitude}
                if place is not None
                else (places[0] if places else None)
            )
            cards.append(
                {
                    "date": date,
                    "number": None,
                    "travel": [],
                    "arrival": date < stay["dates"][0],
                    "leaving": date > stay["dates"][-1],
                    "outing": {
                        "new": new,
                        "hours": day["hours"],
                        "money": day["money"],
                        "place": stay["hub_name"],
                        "stops": day["stops"],
                        "thin": continental_screens.thin_stops(
                            app.config["CONTINENTAL"], stay["hub"], week, day["stops"]
                        ),
                        "places": places,
                        "base": base,
                        "targets_more": 0,
                        "replanned": True,
                        "beyond_earlier": True,
                        "targets": [{"species": names[s], "chance": round(c, 3)} for s, c in day["targets"]],
                        # the alerted birds it reaches (Alerts says "Look for it on" that day)
                        "alerts": [
                            {"species": names[alert["species"]], "chance": round(alert["chance"], 3)}
                            for alert in day["alerts"]
                        ],
                    },
                }
            )
            found_missing[local.species_index] *= missing_here
            weights[local.species_index] *= missing_here
            for alert in day["alerts"]:
                weights[alert["species"]] *= 1.0 - alert["chance"]
                found_missing[alert["species"]] *= 1.0 - alert["chance"]
            if money is not None:
                money -= day["money"]
        for date in dates[len(days) :]:  # nothing left worth an outing (or the money is spent): no outing that day
            if date in stay["dates"]:
                cards.append({"date": date, "number": None, "travel": [], "arrival": False, "outing": None})
    return cards


def saved_rest(saved, first, today):
    """The saved rest of this trip: ({date: card} from today on, the day they were planned), or ({}, None)."""
    found = saved.get("trip_replan") or {}
    if found.get("first") != first:
        return {}, None
    return {card["date"]: card for card in found.get("days", []) if card["date"] >= today.isoformat()}, found.get(
        "made"
    )


def earlier_cards(saved, first, today):
    """The trip's days before today as they were last planned again, {date: card} (see outings_before)."""
    found = saved.get("trip_replan") or {}
    if found.get("first") != first:
        return {}
    return {card["date"]: card for card in found.get("days", []) if card["date"] < today.isoformat()}


def with_rest(saved, first, today, cards, weighed=()):
    """A copy of the setup with the rest of this trip saved as "trip_replan", the days before today kept as they were.

    Args:
        cards: the days from today on, or None to clear them.
        weighed: the alerts the days were planned with, saved so the Alerts page can say the plan weighed them.
    """
    earlier = sorted(earlier_cards(saved, first, today).values(), key=lambda card: card["date"])
    saved = dict(saved)
    if cards is None:
        saved["trip_replan"] = {"first": first, "made": None, "days": earlier} if earlier else None
    else:
        saved["trip_replan"] = {"first": first, "made": today.isoformat(), "days": earlier + list(cards)}
        if weighed:
            saved["trip_replan"]["alerts"] = [list(alert) for alert in weighed]
    return saved


def days_with_rest(days, replanned, today):
    """The trip's days as Next and the PDF show them.

    trip_page.trip_view's days, each outing day replaced by its card planned again (replanned: {date: card}), an arrival
    or way home day's outing added after its travel, and every outing numbered again in date order.
    """
    text = today.isoformat()
    out = []
    dates = set(day["date"] for day in days)
    for day in days:
        card = replanned.get(day["date"])
        if card is not None:
            added = card["outing"] is not None and day["outing"] is None
            day = dict(
                day,
                outing=card["outing"],
                arrival=added and not card.get("leaving"),
                leaving=added and bool(card.get("leaving")),
            )
        out.append(dict(day))
    for date, card in replanned.items():  # a day of the trip the plan had no row for
        if date not in dates and date >= text and card["outing"] is not None:
            out.append(dict(card, travel=[]))
    out.sort(key=lambda day: day["date"])
    count = 0
    for day in out:
        if day["outing"] is not None:
            count += 1
            day["number"] = count
    # The days planned again count each bird from the trip's first outing when the outings before them counted as taken
    # ("beyond_earlier"), else from the first day planned again.
    first = next((day["number"] for day in out if day["outing"] is not None), None)
    since = next((day["number"] for day in out if day["outing"] is not None and day["outing"].get("replanned")), None)
    for day in out:
        if day["outing"] is not None and day["outing"].get("replanned"):
            day["outing"] = dict(day["outing"], since=first if day["outing"].get("beyond_earlier") else since)
    return out
