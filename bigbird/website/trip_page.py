"""The trip page (/trip/N): one trip of the saved year plan, day by day.

It is reached from the trip's row on Year. Each day is a day of travel (that day's legs, by plane or car) or an outing
at the place the birder stays, taken from the year plan so the page shows what the plan counted. A day with a flight
never has an outing. /trip/N.pdf is the same page as a file: Chrome, driven by Playwright, prints the page's print view,
and without them the page says to use the browser's Print instead.
"""

import datetime
import math
import urllib.parse

from flask import Response, redirect, render_template, request, url_for

from bigbird import wording
from bigbird.website.alerts_page import trip_page_alerts
from bigbird.website.common import saved_today, today_of
from bigbird.website.my_setup import rest_days, trip_done_by_day
from bigbird.website.year_page import skipped_trips, trip_under_way, year_timeline, year_with_trips
from bigbird.website.year_plan import TRIP_OUTING_HOURS, TRIP_STOPS
from bigbird.website.year_rows import trip_end
from bigbird.wording.values import as_date


def register(app):
    # A trip's own changes post to bigbird/website/changes.py (/trip/<n>/booked, /skip, /unskip), its Done ticks to
    # Next.
    @app.route("/trip/<int:number>")
    def trip(number):
        found = trip_or_instead(app, number)
        if not isinstance(found, dict):
            return found
        printing = request.args.get("print") == "1"
        if found["under_way"]:
            # The trip under way is shown as Next shows it, and its PDF prints the days as Next plans them.
            from bigbird.website.today_page import trip_day_context, trip_today

            saved = saved_today(app)
            on_trip = trip_today(app, saved)
            if on_trip is not None and on_trip["row"]["number"] == number:
                return render_template(
                    "trip.html",
                    **dict(
                        trip_day_context(app, saved, on_trip, printing),
                        page="year",
                        after=None,
                        trip_alerts=trip_page_alerts(app, saved, number, True),
                    ),
                )
        return render_template(
            "trip.html",
            page="year",
            trip=found,
            printing=printing,
            live=False,
            uses_map=True,
            saved=request.args.get("saved") == "1",
            after=None,
            trip_alerts=trip_page_alerts(app, saved_today(app), number, False),
            kind=wording.kind_trip(found["first"], found["last"], today_of(app), found["places"]),
        )

    @app.route("/trip/<int:number>.pdf")
    def trip_pdf(number):
        found = trip_or_instead(app, number)
        if not isinstance(found, dict):
            return found
        maker = app.config.get("PDF_MAKER") or chrome_pdf
        pdf = maker(url_for("trip", number=number, print="1", _external=True))
        if pdf is None:
            return render_template(
                "trip.html",
                page="year",
                trip=found,
                printing=True,
                pdf_failed=True,
                uses_map=False,
                live=False,
                kind=wording.kind_trip(found["first"], found["last"], today_of(app), found["places"]),
            )
        name = "big-bird-trip-{}-{}.pdf".format(number, found["first"])
        return Response(
            pdf, mimetype="application/pdf", headers={"Content-Disposition": 'attachment; filename="{}"'.format(name)}
        )


def trip_or_instead(app, number):
    """Returns the trip's view, or the response to show instead (no setup, no trips, plan not ready, trip gone)."""
    saved = saved_today(app)
    if saved is None:
        return render_template("setup_first.html", page="year")
    if saved.get("where_you_bird") != "trips":
        return redirect(url_for("year"))
    trips = year_with_trips(app, saved)
    if trips is None:
        return redirect(url_for("year"))
    if not trips["season"]:
        return render_template("trip.html", page="year", trip=None, message=wording.trip_waiting(), uses_map=False)
    rows = [row for row in year_timeline(trips["season"]) if row["kind"] == "trip" and row["number"] == number]
    if not rows:
        return render_template("trip.html", page="year", trip=None, message=wording.trip_gone(), uses_map=False), 404
    hubs = {hub.name: hub for hub in app.config.get("HUBS", [])}
    view = trip_view(rows[0], trips["season"], today_of(app), saved["profile"], hubs, rest_days(saved))
    trip_state(saved, view)
    away = trip_under_way(
        trips["season"], today_of(app), (saved.get("year_plan") or {}).get("made"), skipped_trips(saved)
    )
    view["under_way"] = away is not None and away["number"] == number
    view["done"] = trip_done_by_day(saved, view["first"], view["last"])  # {day: hotspots ticked Done that day}
    return view


def trip_state(saved, view):
    """Adds the state of the trip's controls to view.

    "booked" is "I've booked this", "held" means the trip is kept (for example while one of its outings is a rest day),
    and "rests" lists its rest days.
    """
    entry = next(
        (entry for entry in (saved.get("trips") or {}).get("kept", []) if same_trip(entry["stays"], view["stays_key"])),
        None,
    )
    view["booked"] = bool(entry and entry.get("booked", True))
    view["kept"] = view["booked"]
    view["held"] = entry is not None
    spans = set(day for span in view["stay_spans"] for day in span)
    view["rests"] = sorted(spans & set(rest_days(saved)))
    return view


def timeline_trip_booked(saved, trip):
    """Whether a trip of the year's timeline has "I've booked this" ticked."""
    stays = trip.get("stay_data") or trip.get("stays") or []
    entry = next(
        (entry for entry in (saved.get("trips") or {}).get("kept", []) if same_trip(entry["stays"], stays)), None
    )
    return bool(entry and entry.get("booked", True))


def same_trip(stays, others):
    """Whether two lists of stays are the same trip: the same places in the same weeks (the days may differ)."""
    return [(stay["week"], stay["hub"]) for stay in stays] == [(stay["week"], stay["hub"]) for stay in others]


def trip_view(row, season, today, profile, hubs, free_days=()):
    """The trip as its page shows it.

    Args:
        row: the trip's row of year_timeline (its stays carry their outings).
        free_days: the days the birder keeps free.

    Returns:
        A dict with the trip's summary ("number", "first", "last", "places", "cost", ...), "days" (each with its travel
        legs and its outing or None), "map", "day_choices" (the days that can hold an outing), "stay_spans" (each stay's
        outing days) and "home_before" (the stays at home earlier in the trip's first week, kept with it).
    """
    first, last = as_date(row["first"]), as_date(trip_end(row))  # the way home's dates count
    # Home's airport is the profile's, or that of the hub nearest home.
    home_airport = profile.get("home_airport") or nearest_airport(
        hubs, profile.get("home_latitude"), profile.get("home_longitude")
    )

    def airport(place):
        return home_airport if place == "home" else getattr(hubs.get(place), "airport", None)

    legs = [
        dict(leg, from_airport=airport(leg["from"]), to_airport=airport(leg["to"])) if leg["mode"] == "plane" else leg
        for leg in row["legs"]
    ]
    flying = sorted(
        set(text for leg in legs if leg["mode"] == "plane" for text in (leg["dates"] or [leg.get("day")]) if text)
    )
    outing_of = {}
    for stay in row["stay_data"]:
        for outing in stay.get("outings", []):
            if outing["date"] and outing["stops"] and outing["date"] not in flying:
                # The Google Maps round trip starts and ends at the hub's centre, else at the first stop.
                hub = hubs.get(stay["hub_name"])
                places = outing.get("places") or []
                base = (
                    {"latitude": hub.latitude, "longitude": hub.longitude}
                    if hub is not None
                    else (places[0] if places else None)
                )
                outing_of[outing["date"]] = dict(outing, place=stay["hub_name"], places=places, base=base)
    days, count = [], 0
    for ordinal in range(first.toordinal(), last.toordinal() + 1):
        text = datetime.date.fromordinal(ordinal).isoformat()
        travel = [leg for leg in legs if text in leg["dates"] or (not leg["dates"] and leg.get("day") == text)]
        outing = outing_of.get(text)
        if outing is not None:
            count += 1
        if travel or outing:
            days.append({"date": text, "travel": travel, "outing": outing, "number": count if outing else None})
    # Any day without a flight can hold an outing, except a past day or a day of driving with no stay.
    free = set(free_days)
    spans = stay_spans(row["stay_data"], legs, first, flying, free)
    in_spans = set(text for span in spans for text in span)
    choices = [
        {
            "day": text,
            "chosen": text in outing_of or (text in in_spans and text not in free),
            "disabled": text in flying or text < today.isoformat() or text not in in_spans,
        }
        for text in (datetime.date.fromordinal(n).isoformat() for n in range(first.toordinal(), last.toordinal() + 1))
    ]
    # The stays at home earlier in the trip's first week are kept with the trip, so it keeps its days in that week.
    trip_week = row["stay_data"][0]["week"] if row["stay_data"] else None
    begins = min(stay["dates"][0] for stay in row["stay_data"] if stay["dates"]) if row["stay_data"] else ""
    home_before = [
        stay
        for stay in season.get("stays", [])
        if stay.get("at_home") and stay.get("week") == trip_week and stay["dates"] and stay["dates"][-1] < begins
    ]
    places = [stay["hub"] for stay in row["stays"]]
    modes = sorted(set(leg["mode"] for leg in legs if leg["mode"]))
    home = [profile.get("home_latitude"), profile.get("home_longitude")]
    return {
        "number": row["number"],
        "first": first.isoformat(),
        "last": last.isoformat(),
        "new": row["new"],
        "places": places,
        "modes": modes,
        "nights": row["nights"],
        "cost": row["cost"],
        "starts": wording.trip_starts(first, last, today),
        "when": wording.trip_when(first, last, today),
        "when_printed": wording.trip_when(first, last, today, printed=True),
        "days": days,
        "outings": count,
        "flying_days": flying,
        "outing_hours": TRIP_OUTING_HOURS,
        "outing_stops": TRIP_STOPS,
        "map": trip_map(days, legs, hubs, home),
        "stays_key": [
            {"week": stay["week"], "hub": stay["hub"], "days": stay["days"], "package": stay.get("package", 0)}
            for stay in row["stay_data"]
        ],
        "day_choices": choices,
        "stay_spans": spans,
        "home_before": [
            {
                "week": stay["week"],
                "hub": stay["hub"],
                "days": stay["days"],
                "package": stay.get("package", 0),
                "dates": stay["dates"],
            }
            for stay in home_before
        ],
        "outing_days": sum(1 for choice in choices if choice["chosen"] and not choice["disabled"]),
    }


def stay_spans(stay_data, legs, first, flying, free):
    """Each stay's possible outing days, one list of ISO days per stay.

    A span runs from the stay's first day (the trip's first day for the first stay) to the day before the next stay or
    the way home. It leaves out flying days and keeps only the stay's own days and the days kept free.
    """
    starts = [as_date(stay["dates"][0]) for stay in stay_data if stay["dates"]]
    home_leg = [as_date(text) for leg in legs if leg["to"] == "home" for text in leg["dates"]]
    spans = []
    for number, stay in enumerate(stay_data):
        if not stay["dates"]:
            spans.append([])
            continue
        end = as_date(stay["dates"][-1])
        begins = first if number == 0 else as_date(stay["dates"][0])
        following = (
            starts[number + 1]
            if number + 1 < len(starts)
            else (min(home_leg) if home_leg else end + datetime.timedelta(days=1))
        )
        span = [datetime.date.fromordinal(n).isoformat() for n in range(begins.toordinal(), following.toordinal())]
        spans.append([text for text in span if text not in flying and (text in stay["dates"] or text in free)])
    return spans


def trip_map(days, legs, hubs, home):
    """The trip's map: {"home", "outings", "legs"}, or None with no pin or no home.

    "outings" has a pin per outing day at its hub, numbered as the cards; "legs" has a line per leg in order.
    """
    pins = []
    for day in days:
        if day["outing"] is not None and day["outing"]["place"] in hubs:
            hub = hubs[day["outing"]["place"]]
            pins.append([{"label": str(day["number"]), "name": hub.name, "at": [hub.latitude, hub.longitude]}])

    def at(place):
        if place == "home":
            return home
        return [hubs[place].latitude, hubs[place].longitude] if place in hubs else None

    lines = [{"from": at(leg["from"]), "to": at(leg["to"]), "mode": leg["mode"]} for leg in legs]
    lines = [line for line in lines if line["from"] is not None and line["to"] is not None and None not in line["from"]]
    return {"home": home, "outings": pins, "legs": lines} if pins and None not in home else None


def nearest_airport(hubs, latitude, longitude):
    """The airport of the hub nearest a place, or None. A flat-earth distance is enough to choose among hubs."""
    if latitude is None or longitude is None:
        return None
    with_airport = [hub for hub in hubs.values() if getattr(hub, "airport", None)]
    if not with_airport:
        return None
    scale = math.cos(math.radians(latitude))
    return min(
        with_airport, key=lambda hub: (hub.latitude - latitude) ** 2 + ((hub.longitude - longitude) * scale) ** 2
    ).airport


def google_flights_url(leg, date):
    """A Google Flights search for the leg's one-way flights that day (the planner knows only its own fare estimate)."""
    query = "Flights from {} to {} on {} one way".format(
        leg.get("from_airport") or leg["from"], leg.get("to_airport") or leg["to"], date
    )
    return "https://www.google.com/travel/flights?q=" + urllib.parse.quote(query)


def chrome_pdf(url, timeout_ms=60000):
    """The page's print view as a PDF, printed by Chrome through Playwright.

    Returns None when Playwright or Chrome is missing or the page does not load in time.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome")
            try:
                page = browser.new_page()
                page.emulate_media(media="print")
                page.goto(url, wait_until="networkidle", timeout=timeout_ms)
                return page.pdf(
                    format="Letter",
                    print_background=False,
                    margin={"top": "14mm", "bottom": "14mm", "left": "12mm", "right": "12mm"},
                )
            finally:
                browser.close()
    except Exception:  # no Chrome, or a page that does not load: the page's fallback says what to do
        return None
