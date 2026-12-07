"""The Next page (/next; /today redirects there), with its pieces in next_page.py.

On a home outing day the birder gives where they are, what they have seen, and when they leave and must be home, and the
regional planner plans the rest of the day from that (bigbird/screens/today.py morning). On a day of a trip in the year
plan, the page is that trip's day instead, planned again from the stay under way (bigbird/website/trip_day.py). On any
other day it says what comes next.
"""

import datetime
import math

from flask import redirect, render_template, request, url_for

from bigbird import screens, wording
from bigbird.names import to_model, to_regional
from bigbird.website.common import (
    hotspot_choices,
    map_stops,
    picker_items,
    place_of,
    plan_or_wait,
    saved_today,
    species_choices,
    today_of,
    typed_point,
)
from bigbird.website.home_areas import tables_of
from bigbird.website.my_setup import (
    not_done_days,
    rest_days,
    saved_season,
    trip_done_by_day,
    with_done,
    with_not_done,
    write_saved,
)
from bigbird.website.next_page import after_that, days_until, done_today, next_up, outing_done, plan_today, skip_trip
from bigbird.website.year_page import year_and_rows


def register(app):
    # /today is Next's old address; a form sent here is sent on (307 keeps the POST).
    @app.route("/today", methods=["GET", "POST"])
    def today():
        return redirect(url_for("next", **request.args), 307 if request.method == "POST" else 302)

    # On a day of a trip, the trip's page; on a home outing day, today's outing; on any other day, what comes next.
    # Each ends with "After that" (Year's next row).
    @app.route("/next", methods=["GET", "POST"], endpoint="next")
    def next_page():
        saved = saved_today(app)
        if saved is None:
            return render_template("setup_first.html", page="next")
        on_trip = trip_today(app, saved)
        if on_trip is not None:
            return (
                trip_day_change(app, saved, on_trip) if request.method == "POST" else trip_day_next(app, saved, on_trip)
            )
        if request.method == "POST":
            return home_day_change(app, saved)
        planned, instead = planned_as_next(app, saved, "next")
        if instead is not None:
            return instead
        situation_info, week_plan, weekly, clock = planned
        found = year_and_rows(app, saved, situation_info, week_plan, weekly, ask=False)
        if outing_today(weekly) is None:
            return no_outing_next(app, saved, weekly, found)
        return outing_day_next(app, saved, situation_info, week_plan, weekly, found, clock)


def trip_day_change(app, saved, on_trip):
    """Handles a form sent from Next on a day of a trip, then plans the rest of the trip again (replan_rest).

    The form is "I didn't go on this trip" (next_page.skip_trip), "I didn't do this outing" or "I did this outing after
    all" for a day before today (my_setup.with_not_done), or the trip's inputs for today, set or cleared.
    """
    saved = dict(saved)
    action = request.form.get("action")
    if action == "skip_trip":
        saved = skip_trip(saved, on_trip["row"], today_of(app))
        saved["trip_replan"] = None
    else:
        # The days as shown before this change, so a card ticked Done stays the outing that was done.
        shown = None if action == "clear" else trip_day_context(app, saved, on_trip)["trip"]["days"]
        if action in ("not_done", "did"):
            # A past day not birded: the rest of the trip may go back to its hotspots, and the year's number counts it
            # as a day with no outing. "I did this outing after all" ticks it Done with its stops.
            day = request.form.get("day") or ""
            if not on_trip["row"]["first"] <= day < today_of(app).isoformat():
                return redirect(url_for("next"))
            saved = with_not_done(saved, day, action == "not_done")
            if action == "did":
                saved = with_done(saved, day, request.form.getlist("stop"), True, on_trip["row"]["first"])
        else:
            saved["trip_today"] = (
                None if action == "clear" else trip_inputs_from_form(app, request.form, on_trip["row"]["first"])
            )
        saved = replan_rest(app, saved, on_trip, shown)
    write_saved(app.config["SETUP"], saved)
    if action == "skip_trip":
        return redirect(url_for("next", skipped="1"))
    # The page comes back with a line saying what changed.
    from bigbird.website.changes import with_note

    codes = {"replan": "trip_replanned", "clear": "trip_cleared", "not_done": "not_done", "did": "done"}
    if action not in codes:
        return redirect(url_for("next"))
    return redirect(
        with_note(url_for("next"), {"note": codes[action], "day": request.form.get("day") or today_of(app).isoformat()})
    )


def trip_day_next(app, saved, on_trip):
    """Next on a day of a trip: the trip's page in Next's mode, with "After that" once Year's rows are ready."""
    ready = rows_if_ready(app, saved)
    after = after_that(ready["rows"], "t{}".format(on_trip["trip"]["number"]), weeks=ready["weeks"]) if ready else None
    return render_template(
        "trip.html", **dict(trip_day_context(app, saved, on_trip), page="next", next_mode=True, after=after)
    )


def home_day_change(app, saved):
    """Handles a form sent from Next at home: "Plan an outing today" (next_page.plan_today), or today's inputs."""
    if request.form.get("action") == "plan_today":
        _, instead = plan_or_wait(app, saved, "next")
        if instead is not None:
            return instead
        changed, error = plan_today(app, saved)
        if error is not None:
            return redirect(url_for("next", error="plan_today_" + error["code"]))
        write_saved(app.config["SETUP"], changed)
        from bigbird.website.changes import with_note

        return redirect(with_note(url_for("next"), {"note": "planned_today", "day": today_of(app).isoformat()}))
    saved = dict(saved)
    if request.form.get("action") == "clear":
        saved["today"] = None
    else:
        today_inputs, error = today_from_form(app, request.form)
        if error is not None:
            return redirect(url_for("next", error=error))
        saved["today"] = today_inputs
    write_saved(app.config["SETUP"], saved)
    if request.form.get("action") == "clear":
        return redirect(url_for("next"))
    # The page that plans today says which time limit held (today_times_note).
    from bigbird.website.changes import with_note

    return redirect(with_note(url_for("next"), {"note": "today_times", "day": today_of(app).isoformat()}))


def no_outing_next(app, saved, weekly, found):
    """Next with no outing today: what comes next, with a way to plan today anyway.

    Today's saved inputs stay in the file (they apply again if an outing returns to today) but draw no route.

    Args:
        found: year_page.year_and_rows's result.
    """
    today = today_of(app)
    # Today's outing ticked done: no other outing today, and the page says so with "Not done yet".
    done = today.isoformat() if done_today(saved, today) else None
    coming = next_up(weekly, found["rows"], today, found["away"])
    after = after_that(found["rows"], coming["row"]["id"] if coming and coming["row"] else None, today, found["weeks"])
    if coming and coming["kind"] == "outing":  # this week's: After that is the row after this week's
        after = after_that(found["rows"], None, today, found["weeks"])
    error = request.args.get("error", "")
    if coming and coming["kind"] == "trip":
        from bigbird.website.trip_page import trip_or_instead

        view = trip_or_instead(app, coming["row"]["trip"]["number"])
        if isinstance(view, dict):
            return render_template(
                "trip.html",
                page="next",
                next_mode=True,
                trip=view,
                coming=coming,
                after=after,
                uses_map=True,
                printing=False,
                live=False,
                error=None,
                plan_error=error,
                done_today=done,
                kind=wording.kind_trip(view["first"], view["last"], today, view["places"]),
            )
    return render_template(
        "next.html",
        page="next",
        weekly=weekly,
        coming=coming,
        after=after,
        plan_error=error,
        done_today=done,
        skipped=skipped_this_week(saved, today),
        map_data=next_map(coming, weekly),
        days=days_until(coming["date"], today) if coming else 0,
    )


def outing_day_next(app, saved, situation_info, week_plan, weekly, found, clock):
    """Next on a home outing day: the rest of the day planned again from where the birder is (screens/today.py)."""
    state = saved["today"] or {}
    now = clock["now"]
    at_point = state.get("at_point")
    done = list(state.get("done", [])) + ([state["at"]] if state.get("at") else [])
    data = to_model(
        screens.morning(
            situation_info,
            week_plan,
            ";".join(done),
            ";".join(to_regional(state.get("seen", []))),
            clock["hours_left"] if clock["hours_left"] > 0 else None,
            at_point=tuple(at_point) if at_point else None,
        )
    )
    # A trip's alert has no home-area rarity note here (as in planned_as_next).
    kept = set(item["species"] for item in weekly.get("warnings", []) if item.get("code") == "alert_species_elsewhere")
    data["warnings"] = [
        item
        for item in data.get("warnings", [])
        if item.get("code") != "alert_species_elsewhere" or item["species"] in kept
    ]
    home = (data["home"]["latitude"], data["home"]["longitude"])
    start = (state.get("at") and place_of(situation_info, state["at"])) or (tuple(at_point) if at_point else home)
    nearest = hotspot_choices(app, start)
    map_data = today_map(data, weekly)
    map_data["hotspots"] = [[name, latitude, longitude] for name, km, latitude, longitude in nearest]
    extra = {}
    if request.args.get("note") == "today_times":
        extra["change_note"] = today_times_note(saved, state, clock, outing_today(weekly))
    return render_template(
        "today.html",
        page="next",
        data=data,
        weekly=weekly,
        state=state,
        clock=clock,
        **extra,
        skipped=skipped_this_week(saved, today_of(app)),
        outing=outing_today(weekly),
        map_data=map_data,
        home=home,
        error=request.args.get("error"),
        hotspots=picker_items(nearest),
        seen_groups=seen_groups(app, weekly, state),
        times=time_choices(now),
        after=after_that(found["rows"], None, today_of(app), found["weeks"]),
    )


def skipped_this_week(saved, today):
    """This week's outings skipped from today on; Next shows each with "Bring back this outing"."""
    from bigbird.website.year_page import gone_outings

    return [entry for entry in gone_outings(saved, today) if entry[1] == "skipped"]


def today_times_note(saved, state, clock, outing):
    """The line after "Update today" on an outing day (wording.change_line's "today_times").

    It carries Leaving at and Be home by as the clock has them, "most" (MOST_OUTING_HOURS), "window" (the hours
    between), "too_long" (no shorter outing is worth it) and "somewhere" (the birder said where they are).
    """
    note = {"note": "today_times", "day": clock["now"].date().isoformat()}
    if outing is None or clock["late"]:
        return note
    return dict(
        note,
        leaving=clock["leaving"],
        home_by=clock["home_by"],
        window=clock["hours_left"],
        most=MOST_OUTING_HOURS,
        too_long=bool(clock.get("too_long")),
        somewhere=bool(state.get("at") or state.get("at_point")),
    )


def trip_today(app, saved):
    """Today on a trip of the saved year plan, or None on a day at home or with "Home area only".

    The year plan is kept as it is until the birder is home (year_page.year_with_trips), so Next shows the trip's plan
    for the day, as the trip page does.

    Returns:
        {"trip": trip_page.trip_view's, "day": the trip's day today or None, "today", "day_number", "days", "free"}.
    """
    from bigbird.website.common import home_of
    from bigbird.website.trip_page import trip_state, trip_view
    from bigbird.website.year_page import skipped_trips, trip_under_way
    from bigbird.website.year_plan import trips_offer

    if saved.get("where_you_bird") != "trips":
        return None
    season = saved_season(saved)
    today = today_of(app)
    row = trip_under_way(season, today, (saved.get("year_plan") or {}).get("made"), skipped_trips(saved))
    if row is None:
        return None
    trips_offer(app, home_of(saved))  # loads the hubs (the outing's Google Maps link) once
    hubs = {hub.name: hub for hub in app.config.get("HUBS", [])}
    free = rest_days(saved)
    trip = trip_state(saved, trip_view(row, season, today, saved["profile"], hubs, free))
    first, last = datetime.date.fromisoformat(trip["first"]), datetime.date.fromisoformat(trip["last"])
    return {
        "trip": trip,
        "day": next((day for day in trip["days"] if day["date"] == today.isoformat()), None),
        "today": today.isoformat(),
        "day_number": (today - first).days + 1,
        "days": (last - first).days + 1,
        "free": today.isoformat() in free,
        "row": row,
    }


def trip_day_page(app, saved, on_trip):
    """Today on a day of a stay under way, planned again from the stay (trip_day.py) with today's trip inputs.

    On a day of travel, or when the stay cannot be planned, the day stays as planned.

    Returns:
        trip_today's dict with "card" (the day planned again, or None), "year_now", "year_was" (species by Dec 31 now
        and before today's changes, or None), "clock", "inputs", "places", "species" (the form's choices) and "arriving"
        or "leaving" (the place a day of travel reaches or leaves from, else None).
    """
    from bigbird.website import trip_day
    from bigbird.website.year_page import year_total

    now = app.config["NOW"]()
    found = saved.get("trip_today") or {}
    inputs = (
        found if found.get("date") == now.date().isoformat() and found.get("first") == on_trip["row"]["first"] else {}
    )
    clock = trip_day.trip_clock(
        now, inputs, quarter, clock_on, datetime.datetime.combine(now.date(), datetime.time(*LAST_TIME))
    )
    asked = {
        "done": inputs.get("done", []),
        "seen": inputs.get("seen", []),
        "hours": clock["hours"] if clock["set"] else None,
    }
    page = dict(on_trip, card=None, year_now=None, year_was=None, clock=clock, inputs=inputs, times=time_choices(now))
    # On a day of travel to or from a stay, Next offers to plan an outing there for the hours the birder gives.
    free = rest_days(saved)
    on_stay = trip_day.stay_under_way(on_trip["row"], now.date(), free) is not None
    arriving = None if on_stay else trip_day.stay_arriving(on_trip["row"], now.date(), free)
    leaving = None if on_stay or arriving else trip_day.stay_leaving(on_trip["row"], now.date())
    page["arriving"] = arriving[0]["hub_name"] if arriving else None
    page["leaving"] = leaving[0]["hub_name"] if leaving else None
    try:
        data = trip_day.plan_trip_day(app, saved, on_trip["row"], asked)
    except (ValueError, OSError, KeyError):  # a stay the year model cannot plan: the day as planned
        data = None
    if data is not None and data.get("message") is None:
        number = (
            on_trip["day"]["number"]
            if on_trip["day"] and on_trip["day"].get("number")
            else sum(
                1 for day in on_trip["trip"]["days"] if day["outing"] is not None and day["date"] < on_trip["today"]
            )
            + 1
        )
        hubs = {hub.name: hub for hub in app.config.get("HUBS", [])}
        page["card"] = trip_day.trip_day_card(data, number, hubs, app.config["CONTINENTAL"])
        # The year line is Year's number, which counts the trip under way as Next shows its days (trip_side_now). Once
        # the birder has changed this trip, "(was N)" gives the number the line last said with the trip unchanged
        # (year_shown_unchanged), else the year plan's. With Year's number not ready, no year line is said.
        spans = set(day for span in on_trip["trip"].get("stay_spans", []) for day in span)
        rested = set(on_trip["trip"].get("rests") or []) | (set(not_done_days(saved)) & spans)
        weighed = (saved.get("trip_replan") or {}).get("alerts")
        changed = bool(rested or weighed or inputs.get("seen") or inputs.get("done") or clock["set"])
        first = on_trip["row"]["first"]
        try:
            year = year_total(app, saved)
            plain = None
            if year is not None and changed:
                plain = year_shown_unchanged(saved, first)
                if plain is None:
                    plain = year_total(app, saved, as_planned=True)
            elif year is not None:
                remember_year_shown(app, saved, first, year)
        except (ValueError, OSError):
            year = plain = None
        page["year_now"] = year
        if plain is not None and round(plain) != round(year):
            page["year_was"] = plain
    # The form's choices: the hotspots of this trip's outings and of the day planned again, and the species they hope
    # for.
    places, species = [], []
    stays = [stay for stay in on_trip["trip"]["days"] if stay["outing"] is not None]
    for day in stays + ([page["card"]] if page["card"] else []):
        for stop in day["outing"]["stops"]:
            if stop not in places:
                places.append(stop)
        for target in day["outing"]["targets"]:
            if target["species"] not in species:
                species.append(target["species"])
    # As parts.picker's items, (name, km), with no distance on a trip's list.
    page["places"] = [(stop, None) for stop in places]
    page["species"] = [(name, None) for name in sorted(species, key=str.lower)]
    return page


def year_shown_unchanged(saved, first):
    """The year line's last number with the trip under way unchanged (a later change's "(was N)"), or None.

    Saved as "trip_year_shown" = {"first": the trip's first day, "year": the number}.
    """
    found = saved.get("trip_year_shown") or {}
    return found.get("year") if found.get("first") == first else None


def remember_year_shown(app, saved, first, year):
    """Saves the year line's number when it changes, under the save lock (this runs on a GET)."""
    from bigbird.website.my_setup import SAVE_LOCK, read_saved, write_saved

    kept = year_shown_unchanged(saved, first)
    if kept is not None and round(kept) == round(year):
        return
    with SAVE_LOCK:
        fresh = read_saved(app.config["SETUP"]) or saved
        fresh["trip_year_shown"] = {"first": first, "year": round(float(year), 3)}
        write_saved(app.config["SETUP"], fresh)


def trip_day_context(app, saved, on_trip, printing=False):
    """The template's values for Next on a day of a trip, and for the trip's page and PDF then.

    Today's outing is first and open, with every day of the trip listed under it (trip.html). The outing days from today
    on are the rest of the trip as last planned again (trip_day.plan_rest_of_trip) when there is one; else today's
    outing is planned again (trip_day_page) and the later days are the trip's plan.
    """
    from bigbird.website import trip_day

    saved = rest_planned_today(app, saved, on_trip)
    page = trip_day_page(app, saved, on_trip)
    page.pop("today", None)  # its ISO text; the templates' "today" is the date (the context's)
    today = today_of(app)
    card = (
        None
        if page["card"] is None
        else dict(page["card"], arrival=page.get("arriving") is not None, leaving=page.get("leaving") is not None)
    )
    days, done = trip_days_shown(saved, on_trip, today, card)
    # Each outing's new birds counted once in date order, adding up to the trip's own number on Year.
    days, total = trip_day.renumbered(app, saved, on_trip["row"], days)
    # "Planned again today" only on an outing still to go.
    days = [
        dict(day, outing=dict(day["outing"], replanned=False))
        if day["outing"]
        and day["outing"].get("replanned")
        and (day["date"] < today.isoformat() or outing_done(day["outing"], done.get(day["date"], [])))
        else day
        for day in days
    ]
    todays = [day for day in days if day["date"] == today.isoformat()]
    outing_now = next((day for day in todays if day["outing"]), None)
    rest = sum(
        day["outing"]["new"]
        for day in days
        if day["outing"]
        and day["date"] >= today.isoformat()
        and not outing_done(day["outing"], done.get(day["date"], []))
    )
    # A later day's card can be rested (changes.rest_under_way); the hint is given once, on the first of them.
    later = [day["date"] for day in days if day["outing"] and day["date"] > today.isoformat()]
    trip = dict(on_trip["trip"], under_way=True, done=done, days=days, rest_hint_day=later[0] if later else None)
    # The PDF's header counts the trip as its days now are.
    trip["outings"] = sum(1 for day in days if day["outing"])
    if total is not None:
        trip["new"] = total
    if trip.get("map"):  # the pins follow the outings' numbers, an arrival day's outing included
        hubs = {hub.name: hub for hub in app.config.get("HUBS", [])}
        trip["map"] = dict(
            trip["map"],
            outings=[
                [
                    {
                        "label": str(day["number"]),
                        "name": day["outing"]["place"],
                        "at": [hubs[day["outing"]["place"]].latitude, hubs[day["outing"]["place"]].longitude],
                    }
                ]
                for day in days
                if day["outing"] and day["outing"]["place"] in hubs
            ],
        )
    # Today's map: where the birder sleeps and today's stops, numbered as its card's; the trip's map on a day with no
    # outing.
    if outing_now and outing_now["outing"].get("places"):
        outing = outing_now["outing"]
        start = outing.get("base") or outing["places"][0]
        trip["map"] = {
            "home": [start["latitude"], start["longitude"]],
            "home_pin": {"label": "S", "title": wording.sleep_pin_title(outing["place"])},
            "outings": [map_stops(outing["places"], outing_now["number"])],
        }
        trip["map_note"], trip["map_label"] = wording.trip_day_map_note(), wording.trip_day_map_label()
    page["card"] = outing_now
    return dict(
        page,
        trip=trip,
        todays=todays,
        live=True,
        uses_map=True,
        printing=printing,
        outing_done=outing_done,
        summary=wording.trip_day_summary(
            today.isoformat(), trip["first"], trip["last"], outing_now["outing"]["new"] if outing_now else None, rest
        ),
        kind=wording.kind_trip_day(on_trip["day_number"], on_trip["days"], trip["places"]),
    )


def trip_days_shown(saved, on_trip, today, today_card=None):
    """The trip's days as Next, the trip page, its PDF and Alerts show them: (days, {day: hotspots ticked Done}).

    The outing days from today on are the rest of the trip as planned again today ("trip_replan"); else the later days
    as last planned again, with today_card (from trip_day_page) for today. The days before today are as they went, and a
    rest day has no outing.
    """
    from bigbird.website import trip_day

    first = on_trip["row"]["first"]
    done = trip_done_by_day(saved, first, on_trip["trip"]["last"])  # by day: a card is done by its own day's ticks
    replanned, made = trip_day.saved_rest(saved, first, today)
    planned_today = on_trip["day"]
    if made != today.isoformat():
        replanned = {date: card for date, card in replanned.items() if date > today.isoformat()}
        if today_card is not None:
            keep = (
                planned_today
                if planned_today
                and planned_today["outing"]
                and outing_done(planned_today["outing"], done.get(today.isoformat(), []))
                else None
            )
            replanned[today.isoformat()] = keep if keep is not None else today_card
    replanned = dict(trip_day.earlier_cards(saved, first, today), **replanned)  # the days before today as they went
    # A rest day, or a past outing marked not done, has no outing and one line in its place; a missed outing keeps its
    # stops for "I did this outing after all".
    rests = set(on_trip["trip"].get("rests") or [])
    missed = set(day for day in not_done_days(saved) if day < today.isoformat()) - rests
    planned_days = []
    for day in on_trip["trip"]["days"]:
        if day["date"] in rests and day["outing"]:
            day = dict(day, outing=None, rest=True)
        elif day["date"] in missed and (day["outing"] or (replanned.get(day["date"]) or {}).get("outing")):
            day = dict(
                day,
                outing=None,
                not_done=True,
                missed=(replanned.get(day["date"]) or {}).get("outing") or day["outing"],
            )
        planned_days.append(day)
    replanned = {date: card for date, card in replanned.items() if date not in rests and date not in missed}
    return trip_day.days_with_rest(planned_days, replanned, today), done


def rest_planned_today(app, saved, on_trip):
    """Plans the rest of the trip once on the day's first visit (replan_rest) and saves it.

    Today's card, the later days, Next's numbers, the trip page and its PDF then all come from one plan, before and
    after an update. Later visits that day read the saved plan. The planning time is logged.
    """
    import time

    from bigbird.website import trip_day
    from bigbird.website.my_setup import SAVE_LOCK, read_saved, write_saved

    today = today_of(app)
    first = on_trip["row"]["first"]
    _, made = trip_day.saved_rest(saved, first, today)
    if made == today.isoformat():
        return saved
    started = time.time()
    planned = replan_rest(app, saved, on_trip, on_trip["trip"]["days"])
    if planned is saved or not planned.get("trip_replan"):
        return saved
    app.logger.info("trip day planned in %.1f s", time.time() - started)
    app.config["TRIP_DAY_SECONDS"] = time.time() - started
    # Only the trip's plan is saved, under the save lock, so a year plan finishing meanwhile in the planner's thread is
    # not lost.
    with SAVE_LOCK:
        fresh = read_saved(app.config["SETUP"]) or saved
        fresh["trip_replan"] = planned["trip_replan"]
        write_saved(app.config["SETUP"], fresh)
    return dict(saved, trip_replan=planned["trip_replan"])


def replan_rest(app, saved, on_trip, shown):
    """The setup with every outing day left on the trip planned again (trip_day.plan_rest_of_trip) after a change.

    The cards ticked Done today are kept as they are. A trip the year model cannot plan keeps what it had.

    Args:
        shown: the trip's days as the page showed them before the change, or None for Clear today (back to the plan).
    """
    from bigbird.website import trip_day

    today = today_of(app)
    first = on_trip["row"]["first"]
    if shown is None:
        return trip_day.with_rest(saved, first, today, None)
    done = trip_done_by_day(saved, first, on_trip["trip"]["last"])
    keep = {
        day["date"]: {
            "date": day["date"],
            "number": None,
            "travel": [],
            "arrival": day.get("arrival", False),
            "outing": day["outing"],
        }
        for day in shown
        if day["date"] >= today.isoformat() and day["outing"] and outing_done(day["outing"], done.get(day["date"], []))
    }
    now = app.config["NOW"]()
    found = saved.get("trip_today") or {}
    inputs = found if found.get("date") == now.date().isoformat() and found.get("first") == first else {}
    clock = trip_day.trip_clock(
        now, inputs, quarter, clock_on, datetime.datetime.combine(now.date(), datetime.time(*LAST_TIME))
    )
    asked = {
        "done": inputs.get("done", []),
        "seen": inputs.get("seen", []),
        "hours": clock["hours"] if clock["set"] else None,
    }
    try:
        weighed = []
        cards = trip_day.plan_rest_of_trip(app, saved, on_trip["row"], asked, keep, weighed)
    except (ValueError, OSError, KeyError):
        return saved
    if cards is None:
        return trip_day.with_rest(saved, first, today, list(keep.values()) or None)
    return trip_day.with_rest(
        saved, first, today, sorted(cards + list(keep.values()), key=lambda card: card["date"]), weighed
    )


def trip_inputs_from_form(app, form, first):
    """Today's trip inputs from the form, as saved in "trip_today"; my_setup.py rolls them over tomorrow."""
    return {
        "date": today_of(app).isoformat(),
        "first": first,
        "done": form.getlist("done"),
        "seen": form.getlist("seen"),
        "leaving": form.get("leaving") or None,
        "back_by": form.get("back_by") or None,
    }


LAST_TIME = (23, 45)  # the day's last quarter hour: Next never plans past midnight
MOST_OUTING_HOURS = 10.0  # the longest outing Next plans between its two times (a trip day too)
EARLIEST_LEAVING = (5, 0)  # Leaving at's default when the page is opened in the night


def today_from_form(app, form):
    """Today's inputs from the form, as saved; my_setup.py rolls them over tomorrow.

    "at" is a hotspot's name, or "at_point" is [latitude, longitude] for "Somewhere else".

    Returns:
        (today's inputs, None), or (None, an error code) when "Somewhere else" has no usable point.
    """
    today = {
        "date": today_of(app).isoformat(),
        "at": None,
        "at_point": None,
        "done": form.getlist("done"),
        "seen": form.getlist("seen"),
        "leaving": form.get("leaving") or None,
        "home_by": form.get("home_by") or None,
    }
    if form.get("at_where") == "place":
        point = typed_point(form, "at_latitude", "at_longitude")
        if point is None:
            return None, "at_point"
        today["at_point"] = point
    else:
        today["at"] = form.get("at") or None
    return today, None


def today_clock(now, state, situation_info, weekly):
    """Today's clock: when the birder leaves, when they must be home, and the hours between.

    Leaving is the time chosen, never earlier than now rounded up to the quarter hour. Home by is the time chosen, or
    the day's outing hours after leaving, at most 11:45 pm. The hours between are at most MOST_OUTING_HOURS.

    Returns:
        {"now", "leaving", "home_by" (datetimes), "hours_left", "late": True when no time is left today}.
    """
    soonest = quarter(now, up=True)
    last = datetime.datetime.combine(now.date(), datetime.time(*LAST_TIME))
    # Opened in the night, the default is EARLIEST_LEAVING rather than now, so no one is sent out in the dark; a time
    # chosen earlier still counts.
    leaving = min(max(soonest, datetime.datetime.combine(now.date(), datetime.time(*EARLIEST_LEAVING))), last)
    chosen = clock_on(now.date(), state.get("leaving"))
    if chosen is not None:
        leaving = min(max(chosen, soonest), last)
    home_by = clock_on(now.date(), state.get("home_by"))
    if home_by is None:
        outing = outing_today(weekly)
        hours = (
            outing["hours_limit"]
            if outing is not None and outing.get("hours_limit")
            else situation_info["problem"].profile.outing_hours_limit or 8.0
        )
        home_by = min(quarter(leaving + datetime.timedelta(hours=hours), up=False), last)
    hours_left = min((home_by - leaving).total_seconds() / 3600, MOST_OUTING_HOURS)
    return {"now": now, "leaving": leaving, "home_by": home_by, "hours_left": hours_left, "late": hours_left <= 0}


def planned_as_next(app, saved, page):
    """This week's plan with today's outing fitted to today's clock, so Next, Year and Alerts show the same outing.

    Returns:
        ((situation_info, week_plan, weekly, clock), None), or (None, the page to show instead) from plan_or_wait.
    """
    planned, instead = plan_or_wait(app, saved, page)
    if instead is not None:
        return None, instead
    situation_info, week_plan = planned
    weekly = to_model(screens.weekend(situation_info, week_plan))
    state = saved["today"] or {}
    clock = today_clock(app.config["NOW"](), state, situation_info, weekly)
    fitted = fitted_to_clock(app, saved, state, clock, weekly, page)
    if fitted is not None:
        situation_info, week_plan = fitted
        weekly = to_model(screens.weekend(situation_info, week_plan))
    from bigbird.website.alerts_page import without_trip_rarity_notes

    weekly = without_trip_rarity_notes(app, saved, situation_info, weekly)
    remember_planned(app, weekly)
    return (situation_info, week_plan, weekly, clock), None


def remember_planned(app, weekly):
    """Saves this week's home outings as shown (my_setup.with_planned), so a passed day's outing counts as done.

    Saved under the save lock, and only when the plan from today on changed.
    """
    from bigbird.website.my_setup import SAVE_LOCK, as_of, read_saved, with_planned

    today = today_of(app)
    with SAVE_LOCK:
        current = read_saved(app.config["SETUP"])
        if current is None:
            return
        current, rolled = as_of(current, today)
        current, changed = with_planned(current, today, weekly.get("outings") or [])
        if rolled or changed:
            write_saved(app.config["SETUP"], current)


def fitted_to_clock(app, saved, state, clock, weekly, page="next"):
    """Today's outing planned again to fit between Leaving at and Be home by (not saved).

    A Be home by later than the planned limit lengthens the outing (up to MOST_OUTING_HOURS), an earlier one shortens
    it.

    Returns:
        plan_or_wait's (situation_info, week_plan), or None when the planned outing fits or the day has begun. When no
        shorter outing is worth it, the planned one stays and clock["too_long"] is set.
    """
    outing = outing_today(weekly)
    if outing is None or clock["late"] or state.get("done") or state.get("at") or state.get("at_point"):
        return None
    longer = bool(state.get("home_by")) and clock["hours_left"] > (outing.get("hours_limit") or outing["hours"]) + 0.25
    if not longer and outing["hours"] <= clock["hours_left"] + 1e-6:
        return None
    outings = dict(saved.get("outings") or {})
    outings["hours"] = dict(outings.get("hours") or {}, **{weekly["date"]: math.floor(clock["hours_left"] * 4) / 4})
    planned, instead = plan_or_wait(app, dict(saved, outings=outings), page)
    if instead is not None or outing_today(to_model(screens.weekend(*planned))) is None:
        clock["too_long"] = not longer  # a longer day's outing list is not built yet: the planned one stays
        return None
    return planned


def clock_on(day, text):
    """A saved clock time on this day, or None when it is blank or not a time (as in a hand-edited file)."""
    try:
        return datetime.datetime.combine(day, datetime.time.fromisoformat(text))
    except (TypeError, ValueError):
        return None


def quarter(time, up):
    """A time rounded to a quarter hour, up or down, as the selects offer."""
    minutes = time.hour * 60 + time.minute + (1 if time.second or time.microsecond else 0)
    minutes = ((minutes + 14) // 15) * 15 if up else (minutes // 15) * 15
    return datetime.datetime.combine(time.date(), datetime.time(0)) + datetime.timedelta(minutes=minutes)


def outing_today(weekly):
    """This week's outing whose day is today (from the weekly screen's data), or None."""
    for outing in weekly["outings"]:
        if outing["day"] == weekly["date"]:
            return outing
    return None


def time_choices(now):
    """The day's times in 15-minute steps from now (rounded up) to 11:45 pm: [("HH:MM", "3:45 pm"), ...]."""
    minutes = (
        (quarter(now, up=True) - datetime.datetime.combine(now.date(), datetime.time(0))).seconds // 60
        if quarter(now, up=True).date() == now.date()
        else 24 * 60
    )
    minutes = min(minutes, LAST_TIME[0] * 60 + LAST_TIME[1])  # late in the evening: 11:45 pm is the only choice
    times = []
    while minutes <= LAST_TIME[0] * 60 + LAST_TIME[1]:
        time = datetime.time(minutes // 60, minutes % 60)
        times.append((time.strftime("%H:%M"), wording.clock(time)))
        minutes += 15
    return times


def seen_groups(app, weekly, state):
    """Seen today's choices as the picker's groups, [(heading, [(name, None)])].

    First the species already ticked and today's targets, then every other species of the region by family.
    """
    likely = likely_species(weekly, state)
    groups = (
        [(wording.seen_first_heading(outing_today(weekly) is not None), [(name, None) for name in likely])]
        if len(likely) > 0
        else []
    )
    for family, names in species_choices(app):
        others = [(name, None) for name in names if name not in likely]
        if len(others) > 0:
            groups.append((family, others))
    return groups


def likely_species(weekly, state):
    """The species Seen today's list starts with: those already ticked, then today's (or the week's first) targets."""
    likely = list(state.get("seen", []))
    outing = outing_today(weekly) or (weekly["outings"][0] if weekly["outings"] else None)
    if outing is not None:
        for target in outing["targets"]:
            if target["species"] not in likely:
                likely.append(target["species"])
    return likely


def arrival(clock, hours):
    """When the birder is home, hours after leaving (a datetime)."""
    return clock["leaving"] + datetime.timedelta(hours=hours)


def today_map(data, weekly):
    """Today's map: home, where the birder is, and the first option's stops (or today's planned outing)."""
    home = [data["home"]["latitude"], data["home"]["longitude"]]
    if data["at_place"] is not None and len(data["options"]) > 0:
        name = data["at_place"]["name"]
        return {
            "home": home,
            "start": {
                "name": wording.hotspot_text(name) if name else wording.marked_place(),
                "at": [data["at_place"]["latitude"], data["at_place"]["longitude"]],
            },
            "outings": [map_stops(data["options"][0]["places"])],
        }
    outing = outing_today(weekly)
    return {"home": home, "outings": [] if outing is None else [map_stops(outing["places"])]}


def rows_if_ready(app, saved):
    """year_page.year_and_rows's result when the week is planned already, else None (Next never waits for it)."""
    from bigbird.website.common import outing_list_ready, without_days_away
    from bigbird.website.my_setup import profile_and_situation, user_profile
    from bigbird.website.year_plan import year_say

    profile_values, situation = profile_and_situation(saved, today_of(app))
    try:
        profile = user_profile(profile_values)
        if not outing_list_ready(tables_of(app, saved), profile, situation):
            return None
        say = year_say(app, saved)
        if say is not None and say["days_away"]:
            situation = without_days_away(situation, say["days_away"])
        situation_info, week_plan = screens.plan_with(tables_of(app, saved), profile, situation, year=say)
    except (ValueError, OSError):
        return None
    weekly = to_model(screens.weekend(situation_info, week_plan))
    return year_and_rows(app, saved, situation_info, week_plan, weekly, ask=False)


def next_map(coming, weekly):
    """The map of this week's next outing (home and its numbered stops), or None."""
    if not coming or coming["kind"] != "outing":
        return None
    return {
        "home": [weekly["home"]["latitude"], weekly["home"]["longitude"]],
        "outings": [map_stops(coming["outing"]["places"], None)],
    }
