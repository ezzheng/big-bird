"""What the birder can change, and the routes that change it.

Each thing a birder can change is saved in one place (my_setup.py), and each control acts on one thing, named in its
label: My Setup's calendar sets which days are busy, free or usual all year; a trip outing's card can rest that day; a
trip's page has "I've booked this" and "Skip this trip" (before it starts; "I didn't go on this trip" once it has,
next_page.skip_trip). Year and Next only show the plan, and their cards carry their own controls.

Routes:
    POST /outing/<day>            action "skip" or "unskip" for a trip outing; "back" is the page to return to
    POST /trip/<number>/booked    booked "yes", or anything else for not booked
    POST /trip/<number>/skip      "Skip this trip", before it starts
    POST /trip/<number>/unskip    the skipped trip back to the plan's choice

Every change comes back with one line saying what happened and where it shows (with_note, worded by
wording.change_line), so the birder never has to guess what else moved.
"""

import datetime

from flask import redirect, request, url_for

from bigbird import wording
from bigbird.website.common import saved_today, today_of
from bigbird.website.my_setup import saved_season, write_saved


def register(app):
    @app.route("/outing/<day>", methods=["POST"])
    def outing(day):
        saved = saved_today(app)
        back = safe_back(request.form.get("back"))
        if saved is None or not is_day(day):
            return redirect(back)
        saved, note = outing_change(app, saved, day, request.form)
        return redirect(with_note(back, note))

    @app.route("/trip/<int:number>/booked", methods=["POST"])
    def trip_booked(number):
        return trip_change(app, number, "booked" if request.form.get("booked") == "yes" else "unbooked")

    @app.route("/trip/<int:number>/skip", methods=["POST"])
    def trip_skip(number):
        return trip_change(app, number, "skip_trip")

    @app.route("/trip/<int:number>/unskip", methods=["POST"])
    def trip_unskip(number):
        return trip_change(app, number, "unskip_trip")

    # The line after a change (base.html) comes from the address the change came back to. home_controls_of(outing) gives
    # a home outing card's controls (year_page.home_controls).
    @app.context_processor
    def change_note():
        def home_controls_of(outing):
            from bigbird.website.year_page import home_controls

            saved = saved_today(app)
            return home_controls(saved, outing, app.config["NOW"]()) if saved is not None and outing else None

        args = request.args
        note = {key: args.get(key) for key in NOTE_KEYS if key != "saved"} if args.get("note") else None

        def booked_money_now():  # what the booked trips cost, for the money line
            saved = saved_today(app)
            return booked_money(saved) if saved is not None else None

        def plan_money_now():  # what the saved plan costs (Year's "Plan costs"), None before a plan with trips
            return planned_money(saved_today(app))

        def plan_seconds():  # how long the last year plan took
            from bigbird.website.year_plan import plan_seconds as seconds_of

            return seconds_of(saved_today(app))

        def trip_booked(trip):  # whether a Year row's or trip block's trip is booked
            from bigbird.website.trip_page import timeline_trip_booked

            saved = saved_today(app)
            return saved is not None and bool(trip) and timeline_trip_booked(saved, trip)

        return {
            "change_note": note,
            "home_controls_of": home_controls_of,
            "booked_money_now": booked_money_now,
            "trip_booked": trip_booked,
            "plan_money_now": plan_money_now,
            "plan_seconds": plan_seconds,
        }


def safe_back(back):
    """A page of this site to go back to, never another site's address."""
    if not back or not back.startswith("/") or back.startswith("//"):
        return url_for("year")
    return back


def is_day(text):
    try:
        datetime.date.fromisoformat(text)
        return True
    except (TypeError, ValueError):
        return False


def with_note(back, note):
    """The address with the change's line (note: {"note": code, ...}), replacing any earlier note on it."""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    parts = urlsplit(back)
    query = [(key, value) for key, value in parse_qsl(parts.query) if key not in NOTE_KEYS]
    query += [(key, value) for key, value in (note or {}).items() if value not in (None, "", [])]
    return urlunsplit(("", "", parts.path, urlencode(query), parts.fragment))


NOTE_KEYS = [
    "note",
    "day",
    "last",
    "hours",
    "was",
    "now",
    "count",
    "busy",
    "free",
    "usual",
    "trip",
    "place",
    "year",
    "unbooked",
    "saved",
]


def outing_change(app, saved, day, form):
    """One trip outing changed from its card: (saved, the note).

    ``day`` is the outing's ISO day, in a trip of the saved year plan. The form's "action" is "skip" (rest that day at
    the trip's base, nothing rebooked) or "unskip" (the outing back). A home outing has no controls: a planned outing
    counts as done once its day has passed (my_setup.as_of), and a day the birder can't go is marked busy in My Setup's
    calendar.
    """
    action = form.get("action")
    trip = trip_of_day(app, saved, day)
    if trip is None or action not in ("skip", "unskip"):
        return saved, None
    saved = dict(saved)
    key = year_key(app, saved)
    note = {"day": day}
    place = last_outing_at(saved, trip, day) if action == "skip" else None
    if under_way(app, saved, trip):
        # The year plan is held while the trip is under way, so only the day's outing goes and the rest of the trip is
        # planned again around it.
        if day <= today_of(app).isoformat():
            return saved, None
        saved = rest_under_way(app, saved, day, action == "skip")
        key = None  # no new year plan while the trip is under way
    else:
        # A place's only outing can be rested too: the birder still sleeps there and the flights and stays don't
        # change. Only that day's outing goes, and the line says so.
        saved = rest_on_trip(saved, trip, day, action == "skip")
    note.update(note="rest" if action == "skip" else "unrest", trip=str(trip["number"]))
    if place is not None:
        note.update(note="rest_only", place=place)
    write_saved(app.config["SETUP"], saved)
    if key is not None and year_key(app, saved) != key:
        note["year"] = "1"
    return saved, note


def year_key(app, saved):
    """The key of what the year plan with trips is made from (year_plan.inputs_key), or None for "Home area only".

    A change that moves it plans the year again in the background, and its line says so.
    """
    from bigbird.website import year_plan
    from bigbird.website.common import home_of

    if saved.get("where_you_bird") != "trips":
        return None
    offer = year_plan.trips_offer(app, home_of(saved))
    if offer["reason"] is not None:
        return None
    values, situation = year_plan.continental_inputs(saved, today_of(app), offer["area"])
    return year_plan.inputs_key(values, situation, year_plan.kept_stays(saved, today_of(app)))


def calendar_change(saved, states):
    """The calendar with days set.

    Args:
        saved: the saved setup.
        states: {ISO day: "busy" | "free" | "usual"}.

    Returns:
        (saved, None), or (saved unchanged, booked_conflict's text) when a day made busy falls in a booked trip, whose
        dates are fixed: the birder skips the trip or that day's outing first.
    """
    calendar = dict(saved.get("calendar") or {})
    busy, free = set(calendar.get("busy", [])), set(calendar.get("free", []))
    for day, state in states.items():
        busy.discard(day)
        free.discard(day)
        if state == "busy":
            busy.add(day)
        elif state == "free":
            free.add(day)
    conflict = booked_conflict(saved, sorted(busy - set(calendar.get("busy", []))))
    if conflict is not None:
        return saved, conflict
    saved = dict(saved)
    saved["calendar"] = {"busy": sorted(busy), "free": sorted(free)}
    # A day marked busy was not birded, so an outing counted done on it goes and the week plans it on another day.
    outings = dict(saved.get("outings") or {})
    gone = [day for day in busy if day in (outings.get("done") or {}) or day in (outings.get("planned") or {})]
    if gone:
        outings["done"] = dict((day, stops) for day, stops in (outings.get("done") or {}).items() if day not in busy)
        outings["planned"] = dict(
            (day, stops) for day, stops in (outings.get("planned") or {}).items() if day not in busy
        )
        saved["outings"] = outings
    return saved, None


def booked_trips(saved):
    """The booked trips, [{"first", "last", "places"}], each with its dates home to home.

    A kept entry from an older file may have only its stays and no dates: it holds the plan but has no days to refuse.
    """
    trips = []
    for entry in (saved.get("trips") or {}).get("kept", []):
        if entry.get("booked", True) and entry.get("first"):
            trips.append(
                {
                    "first": entry["first"],
                    "last": entry.get("last") or entry["first"],
                    "places": entry.get("places") or [stay["hub"] for stay in entry.get("stays", [])],
                }
            )
    return trips


def booked_conflict(saved, days):
    """The first booked trip one of the days falls in, as text for the refusal ("Kauai|2027-04-24|2027-04-27"), or None."""
    for trip in booked_trips(saved):
        if any(trip["first"] <= day <= trip["last"] for day in days):
            return "|".join([trip["places"][0] if trip["places"] else "", trip["first"], trip["last"]])
    return None


def booked_made_busy(saved, states):
    """The booked trips (booked_trips' form) with a day that ``states`` newly makes busy.

    My Setup's calendar may mark a booked trip's day busy, and saving it then unbooks that trip (unbook_for_busy).
    """
    days = [
        day
        for day, state in states.items()
        if state == "busy" and day not in set((saved.get("calendar") or {}).get("busy", []))
    ]
    return [trip for trip in booked_trips(saved) if any(trip["first"] <= day <= trip["last"] for day in days)]


def unbook_for_busy(saved, trips):
    """Unbook booked_made_busy's trips: their kept entries go, with the rest days in their dates.

    The next year plan then places trips around the busy days afresh.
    """
    if not trips:
        return saved
    firsts = set(trip["first"] for trip in trips)
    saved = dict(saved)
    kept_trips = dict(saved.get("trips") or {})
    kept_trips["kept"] = [
        entry
        for entry in kept_trips.get("kept", [])
        if not (entry.get("booked", True) and entry.get("first") in firsts)
    ]
    if not kept_trips["kept"]:
        kept_trips.pop("kept")
    saved["trips"] = kept_trips
    outings = dict(saved.get("outings") or {})
    for key in ["rest", "rest_kept"]:
        if key in outings:
            outings[key] = [
                day for day in outings[key] if not any(trip["first"] <= day <= trip["last"] for trip in trips)
            ]
    saved["outings"] = outings
    return saved


def calendar_months(saved, today, trips):
    """The calendar as My Setup shows it, the months from this one to December.

    Args:
        saved: the saved setup.
        today: today's date.
        trips: calendar_trips' list.

    Returns:
        [{"first", "days", "trips"}] per month. "days" runs in weeks from Monday, with None before the 1st, each day
        {"day", "state" ("usual" | "busy" | "free"), "past", "trip" (the planned trip it falls in, or None)}.
    """
    # This week's days before today stay open, so an outing counted done that wasn't can be undone by marking its day
    # busy. Earlier weeks are past.
    from bigbird.website.my_setup import week_start

    week_first = week_start(today)
    calendar = saved.get("calendar") or {}
    busy, free = set(calendar.get("busy", [])), set(calendar.get("free", []))
    months = []
    for month in range(today.month, 13):
        first = datetime.date(today.year, month, 1)
        following = datetime.date(today.year + 1, 1, 1) if month == 12 else datetime.date(today.year, month + 1, 1)
        days = [None] * first.weekday()
        for ordinal in range(first.toordinal(), following.toordinal()):
            day = datetime.date.fromordinal(ordinal).isoformat()
            trip = next((trip for trip in trips if trip["first"] <= day <= trip["last"]), None)
            days.append(
                {
                    "day": day,
                    "state": "busy" if day in busy else "free" if day in free else "usual",
                    "past": day < week_first,
                    "trip": trip,
                }
            )
        months.append(
            {
                "first": first.isoformat(),
                "days": days,
                "trips": [
                    trip
                    for trip in trips
                    if trip["first"] < following.isoformat() and trip["last"] >= first.isoformat()
                ],
            }
        )
    return months


def calendar_trips(saved):
    """The planned trips shaded on the calendar: [{"number", "first", "last", "places", "booked", "cost", "mark"}].

    From the saved year plan, with the booked trips included even while the plan is being made again.
    """
    from bigbird.website.year_page import skipped_trips, year_timeline

    season = saved_season(saved)
    trips, seen = [], set()
    booked = booked_trips(saved)
    if "stays" in season and "error" not in season:
        skipped = set(skipped_trips(saved))
        for row in year_timeline(season):
            if row["kind"] == "trip" and row["first"] is not None and row["first"] not in skipped:
                places = [stay["hub"] for stay in row["stays"]]
                is_booked = any(trip["first"] == row["first"] for trip in booked)
                trips.append(
                    {
                        "number": row["number"],
                        "first": row["first"],
                        "last": row["last"],
                        "places": places,
                        "booked": is_booked,
                        "cost": float(row["cost"] or 0),
                    }
                )
                seen.add(row["first"])
    for trip in booked:
        if trip["first"] not in seen:
            trips.append(dict(trip, number=None, booked=True))
    # Each trip's mark on the calendar is 1, 2, 3 by date, so back-to-back trips can be told apart.
    return [dict(trip, mark=n) for n, trip in enumerate(sorted(trips, key=lambda trip: trip["first"]), 1)]


def booked_money(saved):
    """What the booked trips of the saved plan cost, the sum of each trip page's own number.

    None with no booked trip or with "Home area only".
    """
    if not saved or saved.get("where_you_bird") != "trips":
        return None
    costs = [trip.get("cost") for trip in calendar_trips(saved) if trip["booked"]]
    return sum(float(cost or 0) for cost in costs) if costs else None


def planned_money(saved):
    """The saved year plan's money_planned (Year's "Plan costs"), or None with no plan of trips saved."""
    season = saved_season(saved)
    return float(season["money_planned"]) if season.get("money_planned") is not None else None


def calendar_from_form(form, today):
    """The calendar from My Setup's form, {"busy": [...], "free": [...]}, keeping only real dates of this year."""

    def days(name):
        found = set()
        for text in form.get(name, "").split(","):
            text = text.strip()
            if is_day(text) and text[:4] == str(today.year):
                found.add(text)
        return found

    busy, free = days("calendar_busy"), days("calendar_free")
    return {"busy": sorted(busy), "free": sorted(free - busy)}


def calendar_note(before, after):
    """The calendar's line after My Setup's save, or None when the calendar did not change.

    The note counts the days that became busy, free and usual again, and names the day when only one changed.
    """
    old_busy, old_free = set(before.get("busy", [])), set(before.get("free", []))
    new_busy, new_free = set(after.get("busy", [])), set(after.get("free", []))
    busy, free = new_busy - old_busy, new_free - old_free
    usual = (old_busy | old_free) - (new_busy | new_free)
    changed = busy | free | usual
    if not changed:
        return None
    note = {"note": "calendar", "busy": str(len(busy)), "free": str(len(free)), "usual": str(len(usual))}
    if len(changed) == 1:
        day = next(iter(changed))
        note.update(note="busy" if busy else "free" if free else "usual", day=day)
    return note


def trip_of_day(app, saved, day):
    """The trip of the saved year plan a day falls in (home to home), as trip_page.trip_view's dict with its "row"."""
    from bigbird.website.my_setup import rest_days
    from bigbird.website.trip_page import trip_view
    from bigbird.website.year_page import skipped_trips, year_timeline

    if saved.get("where_you_bird") != "trips":
        return None
    season = saved_season(saved)
    if "stays" not in season or "error" in season:
        return None
    skipped = set(skipped_trips(saved))
    for row in year_timeline(season):
        if (
            row["kind"] == "trip"
            and row["first"]
            and row["first"] <= day <= row["last"]
            and row["first"] not in skipped
        ):
            hubs = {hub.name: hub for hub in app.config.get("HUBS", [])}
            view = trip_view(row, season, today_of(app), saved["profile"], hubs, rest_days(saved))
            return dict(view, row=row)
    return None


def trip_by_number(app, saved, number):
    from bigbird.website.year_page import year_timeline

    season = saved_season(saved)
    if "stays" not in season or "error" in season:
        return None
    for row in year_timeline(season):
        if row["kind"] == "trip" and row["number"] == number:
            return trip_of_day(app, saved, row["first"])
    return None


def trip_change(app, number, action):
    """Save a change on a trip's page, then go back to that page with its line (to Year if the trip is gone)."""
    saved = saved_today(app)
    if saved is None:
        return redirect(url_for("year"))
    view = trip_by_number(app, saved, number)
    if view is None:
        return redirect(url_for("year"))
    today = today_of(app)
    key = year_key(app, saved)
    if action in ("booked", "unbooked"):
        saved = booked_change(saved, view, action == "booked")
    elif action == "skip_trip":
        # A trip under way (begun, or beginning today in a plan made before today) uses "I didn't go on this trip".
        made = str((saved.get("year_plan") or {}).get("made") or "")[:10]
        if view["first"] < today.isoformat() or (view["first"] == today.isoformat() and made < view["first"]):
            return redirect(url_for("trip", number=number))
        # A booked trip asks once on its page before it is skipped (confirm=yes); skipping unbooks it.
        from bigbird.website.trip_page import trip_state

        if trip_state(saved, dict(view))["booked"] and request.form.get("confirm") != "yes":
            return redirect(url_for("trip", number=number, confirm_skip="1") + "#skip-trip")
        saved = skip_ahead(saved, view, True)
    elif action == "unskip_trip":
        saved = skip_ahead(saved, view, False)
    write_saved(app.config["SETUP"], saved)
    note = {
        "note": action,
        "day": view["first"],
        "last": view["last"],
        "trip": wording.trip_name(view["places"]),
        "year": "1" if year_key(app, saved) != key else None,
    }
    back = url_for("year") if action == "skip_trip" else url_for("trip", number=number)
    return redirect(with_note(back, note))


def booked_change(saved, view, booked):
    """Book or unbook a trip ("I've booked this").

    A booked trip's stays are fixed in every plan from now on (year_plan.kept_stays), so no plan moves its dates and
    places, though a plan may still change its outings. Unbooking keeps the trip held only while one of its outings is
    rested, so the rest day keeps its place.
    """
    trips = dict(saved.get("trips") or {})
    from bigbird.website.trip_page import same_trip

    found = next((entry for entry in trips.get("kept", []) if same_trip(entry["stays"], view["stays_key"])), None)
    kept = [entry for entry in trips.get("kept", []) if entry is not found]
    rests = set((saved.get("outings") or {}).get("rest", [])) & set(day for span in view["stay_spans"] for day in span)
    if booked or rests:
        # A trip already held keeps the days it was held with.
        stays = found["stays"] if found else view["stays_key"]
        kept.append(
            {
                "first": view["first"],
                "last": view["last"],
                "places": list(view["places"]),
                "stays": [dict(stay) for stay in stays if stay["days"] > 0],
                "home_before": view["home_before"],
                "booked": booked,
            }
        )
    trips["kept"] = kept
    if not kept:
        trips.pop("kept")
    saved = dict(saved)
    saved["trips"] = trips
    return saved


def last_outing_at(saved, view, day):
    """The place whose only outing left on the trip is on ``day``, or None.

    Resting that outing keeps the place's stay at one day, so the line says only the outing goes.
    """
    from bigbird.website.trip_page import same_trip

    kept = (saved.get("trips") or {}).get("kept", [])
    found = next((entry for entry in kept if same_trip(entry["stays"], view["stays_key"])), None)
    stays = found["stays"] if found else view["stays_key"]
    for number, span in enumerate(view["stay_spans"]):
        if day in span and number < len(stays) and stays[number]["days"] <= 1:
            return view["places"][number] if number < len(view["places"]) else stays[number]["hub"]
    return None


def under_way(app, saved, view):
    """Whether the trip under way (year_page.trip_under_way) is this one."""
    from bigbird.website.year_page import skipped_trips, trip_under_way

    away = trip_under_way(
        saved_season(saved), today_of(app), (saved.get("year_plan") or {}).get("made"), skipped_trips(saved)
    )
    return away is not None and away["number"] == view["number"]


def rest_under_way(app, saved, day, rest):
    """Rest a later day of the trip under way, or bring its outing back.

    The day joins outings.rest and the rest of the trip is planned again from Next's days as they were
    (today_page.replan_rest; cards ticked Done today stay), so that day has no outing and other days may take its
    hotspots. The flights and where the birder sleeps don't change, since the year plan is held while the trip is under
    way. A day that is not a day at a place slept at changes nothing.
    """
    from bigbird.website.today_page import replan_rest, trip_day_context, trip_today

    on_trip = trip_today(app, saved)
    if (
        on_trip is None
        or not any(day in span for span in on_trip["trip"]["stay_spans"])
        or (day in set((saved.get("outings") or {}).get("rest", []))) == rest
    ):
        return saved
    shown = trip_day_context(app, saved, on_trip)["trip"]["days"]
    saved = dict(saved)
    outings = dict(saved.get("outings") or {})
    rests = set(outings.get("rest", []))
    outings["rest"] = sorted(rests | {day} if rest else rests - {day})
    saved["outings"] = outings
    return replan_rest(app, saved, trip_today(app, saved), shown)


def rest_on_trip(saved, view, day, rest):
    """Rest a trip outing before the trip, or bring it back.

    The day becomes a rest day at the trip's base (outings.rest) and the trip is held as planned (a "kept" entry,
    booked or not) with that stay one day shorter, or one longer when the outing comes back. The flights and places keep
    their dates and only the rest of the trip is planned again. A day with no outing to give back changes nothing.
    """
    from bigbird.website.trip_page import same_trip

    if (day in set((saved.get("outings") or {}).get("rest", []))) == rest or not any(
        day in span for span in view["stay_spans"]
    ):
        return saved
    saved = dict(saved)
    outings = dict(saved.get("outings") or {})
    rests = set(outings.get("rest", []))
    rests = rests | {day} if rest else rests - {day}
    outings["rest"] = sorted(rests)
    # A rest day on a place's only day goes in rest_kept: the year planner keeps that day as planned (the stay has no
    # other day to fit in), and only the trip's day plans drop the outing.
    only = set(outings.get("rest_kept", []))
    planned_days = dict(
        (tuple(span), view["stays_key"][n]["days"])
        for n, span in enumerate(view["stay_spans"])
        if n < len(view["stays_key"])
    )
    for span, days in planned_days.items():
        if day in span and days <= 1:
            only = only | {day} if rest else only - {day}
    outings["rest_kept"] = sorted(only)
    saved["outings"] = outings
    trips = dict(saved.get("trips") or {})
    kept = list(trips.get("kept", []))
    found = next((entry for entry in kept if same_trip(entry["stays"], view["stays_key"])), None)
    stays = [dict(stay) for stay in (found["stays"] if found else view["stays_key"])]
    # A stay's days less the rest days, between 1 (the planner has no stay of 0 days) and the days the plan gave it.
    planned = view["stays_key"]
    for number, span in enumerate(view["stay_spans"]):
        if day in span and number < len(stays):
            most = planned[number]["days"] if number < len(planned) else stays[number]["days"]
            stays[number]["days"] = min(max(stays[number]["days"] + (-1 if rest else 1), 1), most)
    held = {
        "first": view["first"],
        "last": view["last"],
        "places": list(view["places"]),
        "stays": stays,
        "home_before": view["home_before"],
        "booked": bool(found and found.get("booked")),
    }
    kept = [entry for entry in kept if entry is not found]
    if held["booked"] or any(day in rests for span in view["stay_spans"] for day in span):
        kept.append(held)
    trips["kept"] = kept
    if not kept:
        trips.pop("kept")
    saved["trips"] = trips
    return saved


def skip_ahead(saved, view, skip):
    """Skip a trip before it starts, or undo that.

    Its weeks are planned at home (year_plan.kept_stays fixes a home stay in each), so the plan doesn't offer the same
    trip again, and a booked trip is unbooked. Undone, the plan is free to choose those weeks again.
    """
    saved = booked_change(saved, view, False) if skip else dict(saved)
    trips = dict(saved.get("trips") or {})
    skipped = [entry for entry in trips.get("skipped", []) if entry["first"] != view["first"]]
    if skip:
        weeks = sorted(set(int(stay["week"]) for stay in view["stays_key"]))
        skipped.append({"first": view["first"], "last": view["last"], "places": list(view["places"]), "weeks": weeks})
    trips["skipped"] = skipped
    if not skipped:
        trips.pop("skipped")
    saved["trips"] = trips
    return saved
