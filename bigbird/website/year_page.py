"""The Year page (/year): the rest of the year at a glance.

For a birder who stays in the home area it shows the regional plan's weeks and the money. With trips it adds the year
plan that the continental planner makes in the background (bigbird/website/year_plan.py): its trips, the home weeks
around them, and one Dec 31 number for both. Each trip links to its page (trip_page.py).
"""

from flask import redirect, render_template, request, url_for

from bigbird import screens
from bigbird.names import to_model
from bigbird.website import year_plan
from bigbird.website.common import home_of, saved_today, today_of
from bigbird.website.home_areas import tables_of
from bigbird.website.my_setup import SAVE_LOCK, read_saved, saved_season, write_saved
from bigbird.website.trip_day import trip_side_now
from bigbird.website.year_plan import trips_offer
from bigbird.website.year_rows import (
    first_weeks,
    past_trips,
    trip_end,
    trip_keys,
    trip_log_entry,
    trips_changed,
    week_rows,
    year_rows,
)


def register(app):
    # A suggested plan: "Use the new plan" takes it (keeping the old one for Undo), "Keep my plan" keeps the birder's
    # plan and does not offer the same trips again, and "Undo" goes back.
    @app.route("/year/plan", methods=["POST"])
    def year_plan_choice():
        saved = saved_today(app)
        if saved is None or not saved.get("year_plan"):
            return redirect(url_for("year"))
        current = saved["year_plan"]
        action = request.form.get("action")
        if action == "use" and current.get("suggestion"):
            current["previous"] = current["season"]
            current["season"] = current["suggestion"]["season"]
            current["suggestion"], current["used"] = None, True
        elif action == "keep" and current.get("suggestion"):
            current["declined"] = trip_keys(year_timeline(current["suggestion"]["season"]), "")
            current["suggestion"] = None
        elif action == "undo" and current.get("previous"):
            current["season"], current["previous"], current["used"] = current["previous"], None, False
        write_saved(app.config["SETUP"], saved)
        return redirect(url_for("year"))

    @app.route("/year")
    def year():
        saved = saved_today(app)
        if saved is None:
            return render_template("setup_first.html", page="year")
        # Today's outing as Next shows it, so the two pages agree.
        from bigbird.website.today_page import planned_as_next

        planned, instead = planned_as_next(app, saved, "year")
        if instead is not None:
            return instead
        situation_info, week_plan, data, _ = planned
        found = year_and_rows(app, saved, situation_info, week_plan, data)
        trips, rows, away = found["trips"], found["rows"], found["away"]
        today = today_of(app)
        # This week's row opens on its outing cards, each with its own controls, and a line for each outing done.
        shown = [outing for outing in data["outings"] if str(outing["day"]) not in away]
        gone = gone_outings(saved, today, away)
        week = {
            "outings": shown,
            "controls": dict(
                (str(outing["day"]), home_controls(saved, outing, app.config["NOW"]())) for outing in shown
            ),
            "gone": gone,
            "done": sum(1 for _, kind, _ in gone if kind == "done"),
            "error": None,
            "saved": False,
        }
        today_state = saved["today"] or {}
        opened = request.args.get("open")
        weeks = found["weeks"]
        if opened == "now":
            opened = next((row["id"] for row in weeks if row["now"]), None)
        elif opened and opened.startswith("t"):  # a trip's old row id: the first week it falls in
            opened = next(
                (
                    row["id"]
                    for row in weeks
                    for item in row["items"]
                    if item["kind"] == "trip" and "t{}".format(item["trip"]["number"]) == opened
                ),
                None,
            )
        since = seen_since(app, saved, trips, today)
        replanned = replanned_after_change(trips, today)
        preview = trips_preview(app, saved) if not trips else None
        suggestion = suggested(saved, trips, today)
        shown_weeks, later_weeks, later_open = first_weeks(weeks, opened)
        return render_template(
            "year.html",
            page="year",
            data=data,
            where=saved["where_you_bird"] if trips else "home",
            trips=trips,
            rows=rows,
            weeks=shown_weeks,
            later_weeks=later_weeks,
            later_open=later_open,
            past=past_trips(saved, today),
            week=week,
            opened=opened,
            since=since,
            replanned=replanned,
            uses_map=True,
            suggestion=suggestion,
            preview=preview,
            used_new=bool((saved.get("year_plan") or {}).get("used")),
            today_updated=bool(
                today_state.get("at")
                or today_state.get("at_point")
                or today_state.get("done")
                or today_state.get("seen")
            ),
        )


def home_controls(saved, outing, now=None):
    """A home outing card's controls (changes.html outing_controls): its day only."""
    return {"day": str(outing["day"]), "where": "home"}


def gone_outings(saved, today, away=()):
    """This week's outings marked done, each a line in place of its card: [(day, "done", stops)] in day order.

    The days in away are on a trip, whose Done ticks belong to the trip's page.
    """
    from bigbird.situation import first_day_of_week, iso_day, last_day_of_week, year_and_week

    year, week = year_and_week(today.isoformat())
    days = set(iso_day(day) for day in range(first_day_of_week(year, week), last_day_of_week(year, week) + 1)) - set(
        away
    )
    outings = saved.get("outings") or {}
    return sorted((day, "done", stops) for day, stops in (outings.get("done") or {}).items() if day in days)


def year_and_rows(app, saved, situation_info, week_plan, data, ask=True):
    """Year's plan and rows, for the Year page and Next's "After that".

    Args:
        ask: whether a new year plan may be asked for (Year); Next only reads the saved one.

    Returns:
        {"trips": year_with_trips's result (None for the home area only), "rows", "weeks", "away": the days on a trip,
        ...}.
    """
    trips = year_with_trips(app, saved, ask) if saved["where_you_bird"] == "trips" else None
    # While the year is planned again, Year shows the loading state rather than the last plan, and updates by itself.
    # A plan that takes too long keeps the last plan, and says so.
    if ask and trips and trips["status"] == "running":
        trips = dict(trips, plan=None, season=None, timeline=[], updated=None, fresh=False)
    season = trips["season"] if trips and trips["season"] and "trip_missing" in trips["season"] else None
    seen = set(saved["situation"].get("species_seen", []))
    # The trips' side counts the trip under way's rest days and outings not done, so Year's numbers agree with Next.
    side = trip_side_now(app, saved, season) if season is not None else None
    timeline = shown_timeline(saved, trips["timeline"], side) if season is not None else None
    if season is not None:
        side = counted_side(side, timeline, situation_info, week_plan, seen, today_of(app))
        # Home weeks come from the regional plan and trips from the year plan, in one Dec 31 number.
        home = screens.home_chances(situation_info["problem"], situation_info["state"], week_plan["plan"])
        names = [to_model(name) for name in situation_info["problem"].species_names[: len(home)]]
        trips["combined"] = combined_by_dec31(dict(zip(names, home)), side["trip_missing"], seen)
    away = year_plan.trip_days(season) if season is not None else set()
    this_week = [outing for outing in data["outings"] if str(outing["day"]) not in away]
    rows = year_rows(
        today_of(app),
        seen,
        situation_info["problem"],
        situation_info["state"],
        week_plan["plan"],
        this_week,
        data["rest_of_year"],
        timeline,
        side["week_chances"] if season else None,
        away,
    )
    hubs = {hub.name: hub for hub in app.config.get("HUBS", [])}
    weeks = week_rows(
        today_of(app),
        seen,
        situation_info["problem"],
        situation_info["state"],
        week_plan["plan"],
        this_week,
        data["rest_of_year"],
        timeline,
        side["week_chances"] if season else None,
        away,
        situation_info.get("tables"),
        hubs,
        [data["home"]["latitude"], data["home"]["longitude"]],
    )
    return {"trips": trips, "rows": rows, "away": away, "weeks": weeks}


def shown_timeline(saved, timeline, side):
    """The year's timeline as Year shows it.

    A trip the birder did not go on leaves at once (the year is planned again without it in the background), and the
    trip under way takes its number from Next's days (side["trip_new"]).
    """
    skipped = skipped_trips(saved)
    return [
        row
        if row["kind"] != "trip" or row["first"] not in side["trip_new"]
        else dict(row, new=side["trip_new"][row["first"]])
        for row in timeline
        if row["kind"] != "trip" or row["first"] not in skipped
    ]


def counted_side(side, timeline, situation_info, week_plan, seen, today):
    """The trips' side (trip_day.trip_side_now) scaled against the regional home plan (year_rows.trips_scaled).

    Each trip, counted in date order against the outings near home, then finds its own number, so a trip says one number
    on its page, in its weeks and in the Dec 31 sum.
    """
    from bigbird.situation import year_and_week
    from bigbird.website.year_rows import home_week_chances, trips_scaled

    # While a trip is under way the side is left as trip_side_now counts it, the trip's days as Next shows them.
    if side.get("trip_new"):
        return side
    problem, state, plan = situation_info["problem"], situation_info["state"], week_plan["plan"]
    weeks, missing = trips_scaled(
        timeline,
        side["week_chances"],
        side["trip_missing"],
        home_week_chances(problem, state, plan),
        seen,
        state.week,
        year_and_week("{}-12-31".format(today.year))[1],
        today.year,
        today.isoformat(),
    )
    return dict(side, week_chances=weeks, trip_missing=missing)


def trips_preview(app, saved):
    """What trips would add for a birder who stays in the home area.

    A year plan with trips is made in the background, once a day, as if "Home area and trips" were chosen, and saved as
    saved["trips_preview"] = {"inputs", "made", "expected_by_dec31", "money_planned"}.

    Returns:
        That preview, {"working": True} while it is being made (Year holds the line's place with a status line), or None
        when the home is not inside a home area.
    """
    offer = trips_offer(app, home_of(saved))
    if offer["reason"] is not None:
        return None
    as_trips = dict(saved, where_you_bird="trips")
    values, situation = year_plan.continental_inputs(as_trips, today_of(app), offer["area"])
    key = year_plan.inputs_key(values, situation)
    current = saved.get("trips_preview")
    if current is None or current.get("inputs") != key:
        if app.config["YEAR_PLANNER"] is None:
            app.config["YEAR_PLANNER"] = year_plan.YearPlanner(app.config["CONTINENTAL"])
        planner = app.config["YEAR_PLANNER"]
        if planner.running is None and planner.queued is None:
            planner.request(
                "preview-" + key, values, situation, lambda done_key, season: keep_preview(app, key, season)
            )
    # A preview made for an earlier setup (another home, other money) says nothing about this one.
    if current and current.get("inputs") == key and "expected_by_dec31" in current:
        return current
    return {"working": True}


def keep_preview(app, key, season):
    """Saves a finished preview, in the planner's thread.

    The save lock is held from the read to the save, so a change the birder saves meanwhile is never undone.
    """
    with SAVE_LOCK:
        saved = read_saved(app.config["SETUP"])
        if saved is None or "error" in season:
            return
        saved["trips_preview"] = {
            "inputs": key,
            "made": year_plan.made_now(app.config["NOW"]()),
            "expected_by_dec31": float(season["expected_by_dec31"]),
            "money_planned": float(season["money_planned"]),
            "trips": len(season.get("trips", [])),
        }
        write_saved(app.config["SETUP"], saved)


def suggested(saved, trips, today):
    """The suggested plan on Year, {"gain", "changes"} against the birder's plan, or None."""
    suggestion = (saved.get("year_plan") or {}).get("suggestion")
    if not trips or not trips.get("season") or not suggestion:
        return None
    changes = trips_changed(
        trip_keys(trips["timeline"], today.isoformat()),
        trip_keys(year_timeline(suggestion["season"]), today.isoformat()),
    )
    return {"gain": suggestion["gain"], "changes": changes} if changes else None


def seen_since(app, saved, trips, today):
    """What the plan changed on its own since the birder last looked at Year, such as a trip that moved.

    Changes from the birder's own edits are left out (the line after that edit says them). saved["year_seen"] keeps the
    day Year was last shown, the trips shown then (trip_keys), a digest of the setup, and today's changes so a reload
    shows the same line.

    Returns:
        {"date", "changes"} or None.
    """
    import hashlib
    import json

    if not trips or not trips.get("season"):
        return None
    now = trip_keys(trips["timeline"], today.isoformat())
    entered = {
        key: value
        for key, value in saved.items()
        if key not in ("year_plan", "year_seen", "today", "trip_today", "trip_log", "version")
    }
    setup = hashlib.sha1(json.dumps(entered, sort_keys=True, default=str).encode()).hexdigest()[:16]
    seen = saved.get("year_seen") or {}
    since = seen.get("since") if seen.get("date") == today.isoformat() else None
    # A plan made from an earlier setup is never recorded as seen: it could finish while a newer one runs, and its trips
    # would then show as moved.
    if not trips.get("fresh", True):
        return since
    # Trips seen that have ended since are not "dropped" (the trip log has them).
    before = [entry for entry in seen.get("trips") or [] if entry[1] >= today.isoformat()]
    if seen.get("trips") is not None and before != now and seen.get("setup") == setup:
        changes = trips_changed(before, now)
        if changes:
            since = {"date": seen.get("date"), "changes": changes}
    if seen.get("trips") != now or seen.get("setup") != setup or seen.get("date") != today.isoformat():
        # Under the save lock: a year plan the page just asked for can finish between this read and this save, and the
        # save would otherwise lose it.
        with SAVE_LOCK:
            fresh = read_saved(app.config["SETUP"])
            if fresh is not None:
                fresh["year_seen"] = {"date": today.isoformat(), "trips": now, "setup": setup, "since": since}
                write_saved(app.config["SETUP"], fresh)
    return since


def replanned_after_change(trips, today):
    """{"made", "busy"} when today's plan was made after the birder's own change, for Year's line, else None.

    "busy" lists the busy days added. Only a plan made from the setup as it is now counts; one still being planned again
    shows the status notice instead.
    """
    plan = (trips or {}).get("plan") or {}
    if (
        not trips
        or not trips.get("fresh")
        or plan.get("after_change") is None
        or not plan.get("made", "").startswith(today.isoformat())
    ):
        return None
    return {
        "made": plan["made"],
        "busy": [day for day in plan["after_change"].get("busy", []) if day >= today.isoformat()],
    }


def year_total(app, saved, as_planned=False):
    """The species on the list by Dec 31 as Year says them with trips: the list plus the Dec 31 number.

    Returns None when Year would not show it (home area only, no plan with trips yet, or the week not planned yet). Next
    on a trip uses this number too, so the two pages agree.

    Args:
        as_planned: count the trips as the year plan has them, rather than the trip under way as Next shows it.
    """
    if saved.get("where_you_bird") != "trips":
        return None
    season = saved_season(saved)
    if "trip_missing" not in season or "error" in season:
        return None
    from bigbird.website.common import outing_list_ready, without_days_away
    from bigbird.website.my_setup import profile_and_situation, user_profile
    from bigbird.website.year_plan import year_say

    profile_values, situation = profile_and_situation(saved, today_of(app))
    profile = user_profile(profile_values)
    if not outing_list_ready(tables_of(app, saved), profile, situation):
        return None
    say = year_say(app, saved)
    if say is not None and say["days_away"]:
        situation = without_days_away(situation, say["days_away"])
    situation_info, week_plan = screens.plan_with(tables_of(app, saved), profile, situation, year=say)
    home = screens.home_chances(situation_info["problem"], situation_info["state"], week_plan["plan"])
    names = [to_model(name) for name in situation_info["problem"].species_names[: len(home)]]
    seen = set(saved["situation"].get("species_seen", []))
    data = to_model(screens.weekend(situation_info, week_plan))
    if as_planned:
        trip_missing = season["trip_missing"]
    else:
        # The trips' side as year_and_rows counts it.
        side = trip_side_now(app, saved, season)
        timeline = shown_timeline(saved, year_timeline(season), side)
        trip_missing = counted_side(side, timeline, situation_info, week_plan, seen, today_of(app))["trip_missing"]
    return data["year_list"] + combined_by_dec31(dict(zip(names, home)), trip_missing, seen)


def combined_by_dec31(home, trip_missing, seen):
    """Expected new species by Dec 31 with trips: the sum over species not seen of 1 - (1 - p_home) x p_trips_miss.

    Args:
        home: {name: chance the home plan finds it}.
        trip_missing: {name: chance the trips miss it}; a name not there counts 1.
    """
    total = 0.0
    for name in set(home) | set(trip_missing):
        if name in seen:
            continue
        total += 1 - (1 - home.get(name, 0.0)) * trip_missing.get(name, 1.0)
    return total


def year_with_trips(app, saved, ask=True):
    """The saved year plan with trips, asking for a new one in the background when the setup or the day has changed.

    Returns:
        {"plan", "status" ("running", "too_long", "idle" or "trip_under_way"), "season", "away" (the trip under way's
        row), "timeline", "updated", "fresh"}, or None when trips cannot be planned.
    """
    offer = trips_offer(app, home_of(saved))
    if offer["reason"] is not None:
        return None
    values, situation = year_plan.continental_inputs(saved, today_of(app), offer["area"])
    kept = year_plan.kept_stays(saved, today_of(app))
    key = year_plan.inputs_key(values, situation, kept)
    if app.config["YEAR_PLANNER"] is None:
        app.config["YEAR_PLANNER"] = year_plan.YearPlanner(app.config["CONTINENTAL"])
    planner = app.config["YEAR_PLANNER"]
    current = saved["year_plan"]
    status = "idle"
    # A plan saved without day-by-day outings is made again once.
    stale = current is not None and any(
        "outings" not in stay for stay in (current.get("season") or {}).get("stays", [])
    )
    # A trip under way keeps its plan: the planner plans from home, so a plan made on a trip day would move the trip the
    # birder is on. The plan is made again on the first day home.
    away = (
        None
        if current is None or stale
        else trip_under_way(current.get("season") or {}, today_of(app), current.get("made"), skipped_trips(saved))
    )
    if away is not None:
        status = "trip_under_way"
    elif ask and (current is None or current.get("inputs") != key or stale):
        entered = year_plan.entered_key(values, situation, kept)
        on_its_own = current is not None and not stale and current.get("entered") == entered
        planner.request(
            key,
            values,
            situation,
            lambda done_key, season: keep_year_plan(app, done_key, season, entered),
            kept,
            None if stale or current is None else current.get("season"),
            on_its_own,
        )
        status = planner.status(key)
    if current is not None and "error" in current.get("season", {}):
        current = None
    season = current["season"] if current else None
    # fresh: the plan shown was made from the setup as it is now.
    return {
        "plan": current,
        "status": status,
        "season": season,
        "away": away,
        "timeline": year_timeline(season) if season else [],
        "updated": current["made"] if current else None,
        "fresh": current is not None and current.get("inputs") == key,
    }


def trip_under_way(season, today, made=None, skipped=()):
    """The trip of the plan that today falls in (its way home included), as its row of year_timeline, or None.

    On a trip's first day it is under way only if the plan was made before that day: a plan made today that leaves today
    is still a suggestion the birder can change.

    Args:
        made: the plan's "made" time (ISO).
        skipped: the first days of trips the birder did not go on (skipped_trips); they are never under way.
    """
    if "stays" not in season or "error" in season:
        return None
    for row in year_timeline(season):
        if row["kind"] == "trip" and row["first"] is not None:
            last = trip_end(row)
            if row["first"] in skipped:
                continue
            if row["first"] <= today.isoformat() <= last and (
                row["first"] < today.isoformat() or str(made or "")[:10] < row["first"]
            ):
                return dict(row, last=last)
    return None


def skipped_trips(saved):
    """The first days of the trips the birder did not go on or skipped before they started."""
    return [entry["started"] for entry in saved.get("trip_log", []) if entry.get("skipped")] + [
        entry["first"] for entry in (saved.get("trips") or {}).get("skipped", [])
    ]


def keep_year_plan(app, key, season, entered=None):
    """Saves a finished year plan, in the planner's thread.

    A plan starts today, so the trips of the plan it replaces that ended before today go into the trip log first.
    """
    from bigbird.website.my_setup import SAVE_LOCK

    with SAVE_LOCK:
        keep_year_plan_now(app, key, season, entered)


def keep_year_plan_now(app, key, season, entered):
    saved = read_saved(app.config["SETUP"])
    if saved is None:
        return
    saved["trip_log"] = logged_trips(saved, app.config["NOW"]().date())
    # A suggestion the birder already turned down ("Keep my plan") for the same trips is not offered again.
    suggestion = season.pop("suggestion", None)
    declined = (saved.get("year_plan") or {}).get("declined")
    if (
        suggestion is not None
        and declined is not None
        and trip_keys(year_timeline(suggestion["season"]), "") == declined
    ):
        suggestion = None
    # When what the birder entered differs from the plan it replaces, Year says the plan was made again and names the
    # busy days added; the calendar's busy days are kept with the plan to tell.
    earlier = saved.get("year_plan") or {}
    busy = sorted((saved.get("calendar") or {}).get("busy", []))
    after_change = None
    if entered is not None and earlier.get("entered") is not None and earlier.get("entered") != entered:
        after_change = {"busy": sorted(set(busy) - set(earlier["busy"])) if "busy" in earlier else []}
    # How long this plan took, which the pages then give for the next one (year_plan.plan_seconds).
    planner = app.config.get("YEAR_PLANNER")
    took = getattr(planner, "seconds", None)
    seconds = round(took, 1) if took else earlier.get("seconds")
    saved["year_plan"] = {
        "made": year_plan.made_now(app.config["NOW"]()),
        "inputs": key,
        "season": season,
        "entered": entered,
        "suggestion": suggestion,
        "declined": declined,
        "busy": busy,
        "after_change": after_change,
        "previous": earlier.get("previous"),
        "seconds": seconds,
    }
    write_saved(app.config["SETUP"], saved)


def year_timeline(season):
    """The year plan as rows in date order.

    Consecutive days at home are one row {"kind": "home", "first", "last", "new"}; each trip is a row {"kind": "trip",
    "number", "first", "last", "stays", "legs", "new", "nights", "cost", "targets", "stay_data"}, where stay_data holds
    the trip's stays with their day-by-day outings.
    """
    rows = []
    trips = list(season.get("trips", []))
    for stay in season["stays"]:
        if stay["at_home"]:
            # A stay at home after a trip: its legs in are that trip's way home.
            last_trip = rows[-1] if rows and rows[-1]["kind"] == "trip" else None
            if last_trip is not None:
                last_trip["legs"].extend(leg for leg in stay["legs_in"] if leg["from"] != "home")
            if rows and rows[-1]["kind"] == "home":
                rows[-1]["last"] = stay["dates"][-1]
                rows[-1]["new"] += stay["expected_new_species"]
            else:
                rows.append(
                    {
                        "kind": "home",
                        "first": stay["dates"][0],
                        "last": stay["dates"][-1],
                        "new": stay["expected_new_species"],
                    }
                )
            continue
        legs_in = stay["legs_in"]
        out = [number for number, leg in enumerate(legs_in) if leg["from"] == "home"]
        if out:  # the legs before the one out from home are the last trip's way home
            last_trip = next((row for row in reversed(rows) if row["kind"] == "trip"), None)
            if last_trip is not None:
                last_trip["legs"].extend(legs_in[: out[-1]])
            legs_in = legs_in[out[-1] :]
        starts = bool(out) or not rows or rows[-1]["kind"] != "trip"
        if starts:
            number = sum(1 for row in rows if row["kind"] == "trip") + 1
            money = trips[number - 1] if number - 1 < len(trips) else {"nights": None, "total": None}
            rows.append(
                {
                    "kind": "trip",
                    "number": number,
                    "first": None,
                    "last": None,
                    "stays": [],
                    "legs": [],
                    "new": 0.0,
                    "nights": money["nights"],
                    "cost": money["total"],
                    "targets": stay["targets"],
                    "stay_data": [],
                }
            )
        trip = rows[-1]
        trip["stays"].append({"hub": stay["hub_name"], "dates": stay["dates"]})
        trip["stay_data"].append(stay)
        trip["legs"].extend(legs_in)
        trip["new"] += stay["expected_new_species"]
        trip["first"] = trip["first"] or (
            legs_in[0]["dates"][0] if legs_in and legs_in[0]["dates"] else stay["dates"][0]
        )
        trip["last"] = stay["dates"][-1]
    # Each trip's dates run home to home: the day of the way home counts, as birders count a trip.
    for row in rows:
        if row["kind"] == "trip":
            row["new"] = float(row["new"])
            row["last"] = trip_end(row)
    return rows


def logged_trips(saved, today):
    """The trip log with the saved plan's trips that ended before today added once each (year_rows.trip_log_entry)."""
    log = list(saved.get("trip_log", []))
    season = saved_season(saved)
    if "stays" not in season:
        return log
    known = {(entry.get("started"), tuple(stay.get("hub") for stay in entry.get("stays", []))) for entry in log}
    for row in year_timeline(season):
        if row["kind"] != "trip" or row["last"] is None:
            continue
        ended = trip_end(row)
        if ended < today.isoformat() and (row["first"], tuple(stay["hub"] for stay in row["stays"])) not in known:
            log.append(trip_log_entry(row, ended))
    return log
