"""The Alerts page (/alerts): the rare birds reported, each with a chase card.

A chase card (bigbird/screens/alerts.py) says whether to go now, later or not at all, with the chance each day that the
bird is still there (report Sec. 3.3). The page also has the form to add or change a report and the dismissed list.
With trips, the alerts are scoped to where the birder is now (alert_scope).
"""

import datetime

from flask import redirect, render_template, request, url_for

from bigbird import screens, wording
from bigbird.continental.hubs import assign_points_to_hubs
from bigbird.inputs import distance_km
from bigbird.names import to_model, to_regional
from bigbird.situation import SAME_TRIP_KM, check_situation_with_tables
from bigbird.website.common import (
    home_of,
    hotspot_choices,
    picker_groups,
    picker_items,
    saved_today,
    species_choices,
    today_of,
    typed_point,
)
from bigbird.website.home_areas import tables_of
from bigbird.website.my_setup import profile_and_situation, user_profile, write_saved


def register(app):
    @app.route("/alerts", methods=["GET", "POST"])
    def alerts():
        saved = saved_today(app)
        if saved is None:
            return render_template("setup_first.html", page="alerts")
        error = None
        form = None
        if request.method == "POST":
            saved, error, chosen = change_alerts(app, saved, request.form)
            if error is None:
                saved = trip_planned_again(app, saved)
                write_saved(app.config["SETUP"], saved)
                action = request.form.get("action")
                if action == "dismiss":
                    return redirect(url_for("alerts", dismissed=chosen) if chosen else url_for("alerts"))
                if action == "delete":
                    return redirect(url_for("alerts", deleted=chosen) if chosen else url_for("alerts"))
                return redirect(url_for("alerts", alert=chosen, saved="1" if action != "restore" else None))
            form = request.form
        # The chase card's "This week's outing" is today's outing as Next shows it.
        from bigbird.website.today_page import planned_as_next

        planned, instead = planned_as_next(app, saved, "alerts")
        if instead is not None:
            return instead
        situation_info, week_plan, weekly, _ = planned
        chosen = request.args.get("alert")
        card_data = None
        if chosen is not None:
            try:
                card_data = to_model(
                    screens.chase(situation_info, week_plan, to_regional(chosen), request.args.get("day"))
                )
            except ValueError as error_of_day:  # a day out of range in a hand-typed address
                card_data = to_model(screens.chase(situation_info, week_plan, to_regional(chosen), None))
                card_data["day_error"] = str(error_of_day)
        editing = request.args.get("edit")
        alert_list = saved["situation"].get("alerts", [])
        # None with "Home area only", so that page stays the regional page.
        scope = alert_scope(app, saved, situation_info, weekly["alerts"], today_of(app))
        shown = card_data["cards"][0] if card_data and card_data.get("cards") else None
        if scope is not None and shown is not None:
            near = next(
                (
                    alert
                    for alert in scope["near"] + scope["rest"]
                    if alert["species"] == shown["species"]
                    and alert["location"] == shown["location"]
                    and (alert.get("trip") or {}).get("kind") in ("this", "coming")
                ),
                None,
            )
            if near is not None:
                shown["trip"] = trip_card(near["trip"], shown)
        lists = form_lists(app, saved, scope)
        return render_template(
            "alerts.html",
            page="alerts",
            weekly=weekly,
            chosen=chosen,
            card_data=card_data,
            scope=scope,
            show_rest=scope is not None
            and (request.args.get("all") == "1" or any(alert["species"] == chosen for alert in scope["rest"])),
            map_center=scope["center"] if scope is not None and scope.get("center") else home_of(saved),
            form=alert_form_values(app, alert_list, editing, form),
            error=error,
            adding=request.args.get("add") == "1" or editing is not None or error is not None or len(alert_list) == 0,
            alert_index=alert_indexes(to_model(situation_info["alert_descriptions"])),
            saved=request.args.get("saved") == "1",
            dismissed=request.args.get("dismissed"),
            # An alert just saved outside the scope: the page says where it went, so it doesn't seem to vanish.
            saved_elsewhere=scope is not None
            and request.args.get("saved") == "1"
            and any(alert["species"] == chosen for alert in scope["rest"]),
            deleted=request.args.get("deleted"),
            dismissed_alerts=dismissed_rows(situation_info, saved["dismissed_alerts"]),
            species_groups=lists["species"],
            lists_note=lists["note"],
            home=home_of(saved),
            year_list=set(saved["situation"].get("species_seen", [])),
            hotspots=lists["hotspots"],
            report_days=report_days(today_of(app)),
        )


def trip_planned_again(app, saved):
    """On a trip under way, plan the rest of the trip again with the alerts as they now are.

    Next, the trip page and the chase card's verdict then all read one plan (today_page.replan_rest). Outings ticked
    Done today stay. Off a trip the setup comes back as it was. Returns a copy of the setup.
    """
    import time

    from bigbird.website.today_page import replan_rest, trip_days_shown, trip_today

    on_trip = trip_today(app, saved)
    if on_trip is None:
        return saved
    started = time.time()
    shown, _ = trip_days_shown(saved, on_trip, today_of(app))
    saved = replan_rest(app, saved, on_trip, shown)
    app.logger.info("trip planned again with the alerts in %.1f s", time.time() - started)
    app.config["TRIP_ALERT_SECONDS"] = time.time() - started
    return saved


def form_lists(app, saved, scope):
    """The add form's lists: {"species": picker groups, "hotspots": [(heading or None, items)], "note": None or a line}.

    At home they are the home area's species and hotspots, nearest home first. On a trip under way they are the
    species of the trip's places in the year model and their hotspots, nearest where the birder sleeps first. A trip
    that starts within the chase card's days (DAYS_AHEAD) adds its species and hotspots to the home area's, its
    hotspots under their own heading.
    """
    current = trip_now(app, saved) if scope is not None and scope["where"] == "trip" else None
    lists = trip_lists(app, current, scope.get("center")) if current is not None else None
    if lists is not None:
        return {
            "species": picker_groups(lists["families"]),
            "hotspots": [(None, lists["hotspots"])],
            "note": wording.trip_alert_lists(scope["trip"]["places"]),
        }
    home = {
        "species": picker_groups(species_choices(app)),
        "hotspots": [(None, picker_items(hotspot_choices(app, home_of(saved))))],
        "note": None,
    }
    coming = trip_coming(app, saved) if scope is not None else None
    lists = trip_lists(app, coming, trip_center(app, coming)) if coming is not None else None
    if lists is None:
        return home
    places = list(dict.fromkeys(stay["hub"] for stay in coming["stays"]))
    return {
        "species": picker_groups(merged_families(species_choices(app), lists["families"])),
        "hotspots": [
            (wording.home_hotspots_heading(), home["hotspots"][0][1]),
            (wording.coming_trip_hotspots_heading(places), lists["hotspots"]),
        ],
        "note": wording.coming_trip_alert_lists(places, coming["first"]),
    }


def trip_coming(app, saved):
    """The year plan's next trip, not skipped, that starts after today and within DAYS_AHEAD days, or None.

    A trip under way is trip_now's.
    """
    from bigbird.situation import DAYS_AHEAD
    from bigbird.website.year_page import skipped_trips, year_timeline

    if saved.get("where_you_bird") != "trips":
        return None
    season = (saved.get("year_plan") or {}).get("season") or {}
    if "stays" not in season or "error" in season:
        return None
    today = today_of(app)
    last = (today + datetime.timedelta(days=DAYS_AHEAD)).isoformat()
    skipped = skipped_trips(saved)
    return next(
        (
            row
            for row in year_timeline(season)
            if row["kind"] == "trip"
            and row["first"]
            and today.isoformat() < row["first"] <= last
            and row["first"] not in skipped
        ),
        None,
    )


def trip_center(app, row):
    """Where a trip sleeps first (latitude, longitude), or None."""
    hubs = trip_hubs(app, row)
    return (hubs[0].latitude, hubs[0].longitude) if hubs else None


def merged_families(first, second):
    """Two species lists by family as one: [(family, [names])].

    The first's families keep their order, each followed by the second's names it lacks; then the second's other
    families.
    """
    merged = [(family, list(names)) for family, names in first]
    index = dict((family, number) for number, (family, _) in enumerate(merged))
    known = set(name for _, names in first for name in names)
    for family, names in second:
        extra = [name for name in names if name not in known]
        if not extra:
            continue
        if family in index:
            merged[index[family]][1].extend(extra)
        else:
            index[family] = len(merged)
            merged.append((family, extra))
        known.update(extra)
    return merged


def trip_now(app, saved):
    """The trip under way today (year_page.trip_under_way's row), or None."""
    from bigbird.website.year_page import skipped_trips, trip_under_way

    if saved.get("where_you_bird") != "trips":
        return None
    plan = saved.get("year_plan") or {}
    season = plan.get("season") or {}
    if "stays" not in season or "error" in season:
        return None
    return trip_under_way(season, today_of(app), plan.get("made"), skipped_trips(saved))


def trip_hubs(app, current):
    """The year model's hubs of a trip's stays (a stay names its hub by id or by name)."""
    from bigbird.website.year_plan import trips_offer

    trips_offer(app, None)  # loads the year model's hubs once
    hubs = app.config.get("HUBS") or []
    names = list(dict.fromkeys(stay["hub"] for stay in current.get("stays", [])))
    return [hub for name in names for hub in hubs if name in (hub.id, hub.name)]


def trip_lists(app, current, center=None):
    """A trip's species and hotspots, or None when the year model has no tables for its places.

    Returns:
        {"families": [(family, [names])], "hotspots": [(name, km from center)], "points": {name: (latitude, longitude)}}.
    """
    import csv
    import os

    from bigbird.continental.model import alert_only_species, hub_folder, hub_rare_species
    from bigbird.website.common import FAMILIES_FILE, species_by_family

    folder = app.config.get("CONTINENTAL")
    hubs = trip_hubs(app, current) if folder else []
    species, scientific, hotspots = [], {}, {}
    for hub in hubs:
        species_file = os.path.join(hub_folder(folder, hub.id), "species.csv")
        hotspots_file = os.path.join(hub_folder(folder, hub.id), "hotspots.csv")
        if not os.path.exists(species_file) or not os.path.exists(hotspots_file):
            continue
        with open(species_file, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                scientific.setdefault(row["common_name"], row.get("scientific_name") or "")
        species += hub_rare_species(folder, hub.id)
        with open(hotspots_file, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                hotspots.setdefault(row["name"], (float(row["latitude"]), float(row["longitude"])))
    if not hotspots:
        return None
    from bigbird.continental.model import model_scientific_names

    known = model_scientific_names(folder)
    for name in species + alert_only_species(folder):
        scientific.setdefault(name, known.get(name, ""))
    # In eBird's taxonomic order of genera (families.csv's order), then by name; an unknown genus goes last.
    with open(FAMILIES_FILE, newline="", encoding="utf-8") as f:
        order = dict((row["genus"], number) for number, row in enumerate(csv.DictReader(f)))
    rows = sorted(
        ({"common_name": name, "scientific_name": sci} for name, sci in scientific.items()),
        key=lambda row: (order.get((row["scientific_name"].split() or [""])[0], len(order)), row["common_name"]),
    )
    if center is None:
        center = next(iter(hotspots.values()))
    near = sorted((distance_km(center[0], center[1], point[0], point[1]), name) for name, point in hotspots.items())
    return {"families": species_by_family(rows), "hotspots": [(name, km) for km, name in near], "points": hotspots}


def trip_hotspots(app, saved):
    """The hotspots of the trip under way, or of the one that starts soon: {name: (latitude, longitude)}, or {}."""
    current = trip_now(app, saved) or trip_coming(app, saved)
    if current is None:
        return {}
    lists = trip_lists(app, current)
    return lists["points"] if lists else {}


REPORT_DAYS = 14  # an alert's dates: today and the 14 days before (older reports are gone birds)


def alert_form_values(app, alert_list, editing, form):
    """The add or change form's values: a new alert reported today, the alert being changed (?edit=N), or the form as
    sent back with an error."""
    today = today_of(app).isoformat()
    values = {
        "index": None,
        "species": None,
        "where": "hotspot",
        "location": None,
        "location_name": "",
        "latitude": "",
        "longitude": "",
        "first_reported": today,
        "last_reported": today,
        "missed_on": "",
    }
    if form is not None:
        for key in values:
            values[key] = form.get(key, values[key])
    elif editing is not None and editing.isdigit() and int(editing) < len(alert_list):
        alert = alert_list[int(editing)]
        for key in values:
            values[key] = alert.get(key, values[key])
        values.update(
            {
                "index": editing,
                "where": "hotspot" if "location" in alert else "place",
                "last_reported": alert.get("last_reported", alert["first_reported"]),
                "missed_on": (alert.get("missed_on") or [""])[-1],
            }
        )
    return values


def change_alerts(app, saved, form):
    """The saved setup with an alert added, changed, dismissed, restored or deleted.

    A dismissed alert moves unchanged from the situation's alerts to saved["dismissed_alerts"], which the planner never
    sees; "restore" moves it back and "delete" removes it for good. The form's index counts in the list the action works
    on.

    Returns:
        (saved, error or None, the species to show, or None after a dismissal or a deletion).
    """
    saved = dict(saved)
    situation = dict(saved["situation"])
    alert_list = list(situation.get("alerts", []))
    dismissed = list(saved["dismissed_alerts"])
    action = form.get("action")
    index = form.get("index")
    in_list = dismissed if action in ["restore", "delete"] else alert_list
    index = int(index) if index is not None and index.isdigit() and int(index) < len(in_list) else None
    if action in ["dismiss", "restore", "delete"]:
        moved = None
        # The species must be the one at that index, so a stale page (two tabs) can't remove another bird.
        if index is not None and in_list[index].get("species") == form.get("species"):
            alert = in_list.pop(index)
            moved = alert["species"]
            if action == "dismiss":
                dismissed.append(alert)
            elif action == "restore":
                alert_list.append(alert)
        situation["alerts"] = alert_list
        saved["situation"] = situation
        saved["dismissed_alerts"] = dismissed
        return saved, None, moved
    species = form.get("species")
    if not species:
        return saved, {"code": "alert_species"}, None
    alert = {"species": species}
    if form.get("where") == "place":
        point = typed_point(form, "latitude", "longitude")
        if point is None:
            return saved, {"code": "alert_point"}, None
        alert.update(
            {
                "location_name": form.get("location_name", "").strip() or wording.place_default(),
                "latitude": point[0],
                "longitude": point[1],
            }
        )
    else:
        if not form.get("location"):
            return saved, {"code": "alert_hotspot"}, None
        alert["location"] = form.get("location")
        # A hotspot of a trip is not one of the home area's hotspots, so it is saved as a place with its point.
        trip = trip_hotspots(app, saved)
        if alert["location"] in trip:
            latitude, longitude = trip[alert["location"]]
            alert = {
                "species": species,
                "location_name": alert.pop("location"),
                "latitude": latitude,
                "longitude": longitude,
            }
    first, last, missed = form.get("first_reported", ""), form.get("last_reported", ""), form.get("missed_on", "")
    if not first or not last or last < first:
        return saved, {"code": "alert_dates"}, None
    alert["first_reported"] = first
    alert["last_reported"] = last
    if missed:
        if missed <= last:
            return saved, {"code": "alert_missed"}, None
        alert["missed_on"] = [missed]
    if index is None:
        alert_list.append(alert)
    else:
        alert_list[index] = alert
    situation["alerts"] = alert_list
    saved["situation"] = situation
    profile_values, checked = profile_and_situation(saved, today_of(app))
    try:
        check_situation_with_tables(tables_of(app, saved), user_profile(profile_values), checked)
    except ValueError as error:
        return saved, {"code": "not_saved", "message": str(error)}, None
    return saved, None, species


def alert_indexes(descriptions):
    """Which saved alert each chase card changes: {species: {place: index in the saved list}}.

    A species reported at two places is two cards, so the index is keyed by place as well as species.
    """
    indexes = {}
    for number, description in enumerate(descriptions):
        indexes.setdefault(description["species"], {})[description["location"]] = number
    return indexes


def dismissed_rows(situation_info, dismissed):
    """The dismissed alerts as the page lists them: [{"species", "place", "last_reported"}].

    An alert's "location" may be a hotspot's name or its eBird id ("L389606"); both show as the hotspot's name. An
    alert away from a hotspot shows its place name.
    """
    names = {}
    for hotspot in situation_info["tables"].hotspots:
        names[hotspot["locality_id"].lower()] = hotspot["name"]
        names[hotspot["name"].lower()] = hotspot["name"]
    rows = []
    for alert in dismissed:
        if alert.get("location"):
            place = names.get(alert["location"].lower(), alert["location"])
        else:
            place = alert.get("location_name", wording.place_default())
        rows.append(
            {
                "species": alert["species"],
                "place": place,
                "last_reported": alert.get("last_reported", alert["first_reported"]),
            }
        )
    return rows


def report_days(today):
    """An alert's possible report days, today and the REPORT_DAYS before: [("2026-11-14", "Today"), ...]."""
    return [
        (
            (today - datetime.timedelta(days=number)).isoformat(),
            wording.day_or_today((today - datetime.timedelta(days=number)).isoformat(), today.isoformat()),
        )
        for number in range(REPORT_DAYS + 1)
    ]


def alert_scope(app, saved, situation_info, alerts, today):
    """The alerts scoped to where the birder is now, with the rest counted under one fold.

    On a trip under way, the alerts near are those in a hub of the trip's stays that an outing still to go comes near
    (every alert falls in one hub, continental/hubs.py assign_points_to_hubs). At home they are the alerts in the home
    area: at or near one of the regional tables' hotspots, or in a hub of the home area (year_plan.home_area). An alert
    in the places of a trip starting within the chase card's days is judged against that trip's planned outings.

    Returns:
        None with "Home area only" or without the year model's hubs. Otherwise {"where": "trip" or "home", "near":
        [alert rows], "rest": [alert rows], "trip": the trip under way's summary or None, "center": (lat, lon) for the
        alert form's map on a trip}. A row in a trip's places gets "trip": {"kind": "this", ...} for the trip under way,
        {"kind": "coming", ...} for one starting soon, or {"kind": "later", "number", "first", "last", "places"} for a
        later trip that stays in the alert's hub.
    """
    if saved.get("where_you_bird") != "trips":
        return None
    from bigbird.website.year_page import skipped_trips, trip_under_way, year_timeline
    from bigbird.website.year_plan import trips_offer

    trips_offer(app, home_of(saved))  # loads the year model's hubs and the home area
    hubs = app.config.get("HUBS") or []
    if not hubs:
        return None
    plan = saved.get("year_plan") or {}
    season = plan.get("season") or {}
    planned = "stays" in season and "error" not in season
    trips = [row for row in year_timeline(season) if row["kind"] == "trip" and row["first"]] if planned else []
    current = trip_under_way(season, today, plan.get("made"), skipped_trips(saved)) if planned else None
    outings, weighed = outings_to_go(app, saved) if current is not None else ([], set())
    # An alert in the places of a trip that starts within the chase card's days is judged against its planned outings.
    coming = trip_coming(app, saved) if current is None and planned else None
    coming_days = coming_outings(app, saved, coming) if coming is not None else []
    places = alert_places(situation_info)
    numbers = assign_points_to_hubs(hubs, [places[key][0] for key in places], [places[key][1] for key in places])
    hub_of = {
        key: (hubs[number].id, hubs[number].name) if number >= 0 else (None, None)
        for key, number in zip(places, numbers)
    }
    home_area = set(app.config.get("HOME_AREA") or [])
    near, rest = [], []
    for alert in alerts:
        key = (to_regional(alert["species"]), alert["location"])
        hub = hub_of.get(key, (None, None))
        point = places.get(key)
        alert = dict(alert, trip=None)
        if current is not None and in_trip(current, hub):
            alert["trip"] = dict(
                closest_outing(outings, point), kind="this", **planned_for(outings, alert, weighed, current, hub, today)
            )
            alert["trip"]["own"] = own_chance_by_day(outings, alert["species"])
            alert["trip"]["rest_near"] = rest_day_near(app, saved, current, point, today)
            # Near this trip only when an outing left goes near it, not just because the birder sleeps in its hub.
            if alert["trip"]["left"] or alert["trip"]["goes"]:
                near.append(alert)
            else:
                rest.append(alert)
            continue
        if coming is not None and in_trip(coming, hub):
            alert["trip"] = dict(
                closest_outing(coming_days, point),
                kind="coming",
                number=coming["number"],
                first=coming["first"],
                last=coming["last"],
                places=[stay["hub"] for stay in coming.get("stays", [])],
                own=own_chance_by_day(coming_days, alert["species"]),
            )
            near.append(alert)
            continue
        later = next((row for row in trips if row["first"] > today.isoformat() and in_trip(row, hub)), None)
        if later is not None:
            alert["trip"] = {
                "kind": "later",
                "number": later["number"],
                "first": later["first"],
                "last": later["last"],
                "places": [stay["hub"] for stay in later.get("stays", [])],
            }
        if current is None and (point is not None and point[2] or hub[0] in home_area):
            near.append(alert)
        else:
            rest.append(alert)
    if current is not None:
        # The birds this trip's outings go to come first; the sort is stable, so the rest keep their order.
        near.sort(key=lambda alert: not alert["trip"]["goes"])
    summary, center = None, None
    if current is not None:
        summary = {
            "first": current["first"],
            "last": current["last"],
            "places": list(dict.fromkeys(stay["hub"] for stay in current["stays"])),
        }
        stay = next(
            (stay for stay in current["stay_data"] if today.isoformat() <= stay["dates"][-1]), current["stay_data"][-1]
        )
        base = next((one for one in hubs if stay["hub"] in (one.id, one.name)), None)
        center = (base.latitude, base.longitude) if base is not None else None
    return {
        "where": "trip" if current is not None else "home",
        "near": near,
        "rest": rest,
        "trip": summary,
        "center": center,
    }


def trip_judged(scope):
    """The scope's alerts judged by a trip's outings (the trip under way, or one starting within the chase card's days)."""
    if scope is None:
        return []
    return [
        alert
        for alert in scope["near"] + scope["rest"]
        if alert.get("trip") and alert["trip"]["kind"] in ("this", "coming")
    ]


def without_trip_rarity_notes(app, saved, situation_info, weekly):
    """The weekly screen's data without the home area's rarity note for species whose every alert is judged with a trip.

    Such a note ("not in the home area's tables, so near home it is treated as a rarity") would read as if the alert
    had gone to the wrong place.
    """
    notes = [item for item in weekly.get("warnings", []) if item.get("code") == "alert_species_elsewhere"]
    if not notes:
        return weekly
    scope = alert_scope(app, saved, situation_info, weekly.get("alerts", []), today_of(app))
    if scope is None:
        return weekly
    judged = set(to_model(alert["species"]) for alert in trip_judged(scope))
    elsewhere = set(
        to_model(alert["species"]) for alert in scope["near"] + scope["rest"] if alert not in trip_judged(scope)
    )
    gone = judged - elsewhere
    warnings = [
        item
        for item in weekly["warnings"]
        if not (item.get("code") == "alert_species_elsewhere" and to_model(item["species"]) in gone)
    ]
    return dict(weekly, warnings=warnings)


def trip_page_alerts(app, saved, number, under_way):
    """The alerts a trip's page and its PDF list: those judged with trip ``number``.

    Returns:
        [{"species", "place", "verdict"}], the verdict being the chase card's heading ("Look for it on Tue May 4"), or []
        while the week's plan is not ready.
    """
    if saved.get("where_you_bird") != "trips" or not saved["situation"].get("alerts"):
        return []
    from bigbird.website.today_page import planned_as_next

    planned, instead = planned_as_next(app, saved, "year")
    if instead is not None:
        return []
    situation_info, _, weekly, _ = planned
    rows = []
    for alert in trip_judged(alert_scope(app, saved, situation_info, weekly.get("alerts", []), today_of(app))):
        trip = alert["trip"]
        if (trip["kind"] == "this") != under_way or (trip["kind"] == "coming" and trip["number"] != number):
            continue
        rows.append(
            {
                "species": to_model(alert["species"]),
                "place": alert["location"],
                "verdict": wording.trip_chase_verdict(trip)[0],
            }
        )
    return rows


def alert_places(situation_info):
    """Where each alert is: {(species, location): (latitude, longitude, at a regional hotspot)}, in regional names.

    The point is the hotspot the regional situation planned the alert with: one of the tables' hotspots, or a place
    added for the alert whose locality id starts with "ALERT" (situation.py add_alert_locations).
    """
    hotspots = situation_info["tables"].hotspots
    places = {}
    for description in situation_info["alert_descriptions"]:
        if description.get("hotspot") is None:
            continue
        row = hotspots[description["hotspot"]]
        places[(description["species"], description["location"])] = (
            float(row["latitude"]),
            float(row["longitude"]),
            not str(row["locality_id"]).startswith("ALERT"),
        )
    return places


def in_trip(row, hub):
    """Whether a hub (id, name) is one of a trip's stays' hubs."""
    return hub[0] is not None and any(stay["hub"] in hub for stay in row["stay_data"])


def weighed_alerts(saved, today):
    """The alerts the rest of the trip was planned with today: {(species, place name)}.

    From the saved plan's own record (trip_day.weighed_alerts), so the card never says a bird was weighed that the plan
    could not read.
    """
    plan = saved.get("trip_replan") or {}
    if plan.get("made") != today.isoformat():
        return set()
    weighed = {(species, float(latitude), float(longitude)) for species, latitude, longitude in plan.get("alerts", [])}
    return {
        (alert["species"], alert.get("location_name"))
        for alert in saved["situation"].get("alerts", [])
        if "latitude" in alert and (alert["species"], float(alert["latitude"]), float(alert["longitude"])) in weighed
    }


def planned_for(outings, alert, weighed, current, hub, today):
    """What the trip's plan did with an alert.

    Returns:
        {"weighed": the rest of the trip was planned with it, "left": an outing still to go is from a stay in the
        alert's hub, "planned": the first day from today whose outing goes for it, or None}.
    """
    planned = next((date for date, _, birds, _ in outings if alert["species"] in birds), None)
    left = any(
        stay["hub"] in hub and date in stay["dates"] for date, _, _, _ in outings for stay in current["stay_data"]
    )
    return {"weighed": (alert["species"], alert["location"]) in weighed, "left": left, "planned": planned}


REST_NEAR_KM = 100  # a rest day slept this near an alert: the card says the birder may go then


def rest_day_near(app, saved, current, point, today):
    """A rest day of the trip under way, from today on, slept within REST_NEAR_KM of an alert, or None.

    Big Bird plans no outing on a rest day, but the birder may go for the bird that day.

    Returns:
        {"day", "km" from the place slept to the bird} or None.
    """
    from bigbird.website.my_setup import rest_days

    if point is None:
        return None
    hubs = app.config.get("HUBS") or []
    for day in sorted(rest_days(saved)):
        if day < today.isoformat():
            continue
        stay = next((stay for stay in current["stay_data"] if day in stay["dates"]), None)
        base = next((one for one in hubs if stay is not None and stay["hub"] in (one.id, one.name)), None)
        if base is None:
            continue
        km = distance_km(point[0], point[1], base.latitude, base.longitude)
        if km <= REST_NEAR_KM:
            return {"day": day, "km": km}
    return None


def outings_to_go(app, saved):
    """The outings of the trip under way still to go, as Next shows them.

    From today on, leaving out outings ticked Done and rest days. They come from the same plan of the trip's days as
    Next (today_page.trip_days_shown), not the year plan's.

    Returns:
        ([(date, [stop places], {alerted birds it goes for}, {species: own chance})], weighed_alerts).
    """
    from bigbird.website.next_page import outing_done
    from bigbird.website.today_page import rest_planned_today, trip_days_shown, trip_today

    on_trip = trip_today(app, saved)
    if on_trip is None:
        return [], set()
    saved = rest_planned_today(app, saved, on_trip)
    today = today_of(app)
    days, done = trip_days_shown(saved, on_trip, today)
    return [
        (
            day["date"],
            day["outing"].get("places") or [],
            set(alert["species"] for alert in day["outing"].get("alerts") or []),
            own_chances(day["outing"]),
        )
        for day in days
        if day["outing"] is not None
        and day["date"] >= today.isoformat()
        and not outing_done(day["outing"], done.get(day["date"], []))
    ], weighed_alerts(saved, today)


def own_chances(outing):
    """The trip's own chance of each bird on one outing: {species: chance}, from its targets and alerted birds."""
    found = {}
    for item in list(outing.get("targets") or []) + list(outing.get("alerts") or []):
        found[item["species"]] = max(found.get(item["species"], 0.0), float(item["chance"]))
    return found


def coming_outings(app, saved, row):
    """The planned outings of a trip not begun, in outings_to_go's form with no alerted birds, rest days left out."""
    from bigbird.website.my_setup import rest_days
    from bigbird.website.trip_page import trip_view

    hubs = {hub.name: hub for hub in app.config.get("HUBS", [])}
    season = (saved.get("year_plan") or {}).get("season") or {}
    rests = set(rest_days(saved))
    try:
        view = trip_view(row, season, today_of(app), saved["profile"], hubs, rests)
    except (KeyError, ValueError):
        return []
    return [
        (day["date"], day["outing"].get("places") or [], set(), own_chances(day["outing"]))
        for day in view["days"]
        if day["outing"] is not None and day["date"] not in rests
    ]


def own_chance_by_day(outings, species):
    """The trip's own chance of one bird by day, {date: chance}, over the outings that expect it."""
    return {date: chances[species] for date, _, _, chances in outings if species in chances}


def closest_outing(outings, point):
    """The outing that comes closest to an alert at ``point``.

    Returns:
        {"day": its date or None, "goes": a stop is within SAME_TRIP_KM (a birder there walks over to the bird),
        "km": to the nearest stop}.
    """
    best = {"day": None, "goes": False, "km": None}
    if point is None:
        return best
    for date, places, _, _ in outings:
        for place in places:
            km = distance_km(point[0], point[1], float(place["latitude"]), float(place["longitude"]))
            if best["km"] is None or km < best["km"] - 1e-9:
                best = {"day": date, "goes": km <= SAME_TRIP_KM, "km": km}
    return best


def trip_card(trip, card):
    """The chase card's trip verdict for an alert near a trip.

    The day is the day the plan goes for the bird, else the closest outing's day. The chance, and the day outlined in
    the card's row of days, come from the closest outing's day (``trip["day"]``) when it is in that row. The chance is
    never below the trip's own chance for the bird on the verdict's day, so a bird the trip's tables already expect is
    not made to look harder by being alerted.
    """
    found = dict(trip, chance=None)
    if trip.get("planned"):
        found["day"] = trip["planned"]
    for entry in card.get("success_by_day", []):
        if entry["date"] == trip["day"]:
            found["chance"] = entry["chance"]
            card["judged_day"] = trip["day"]
    own = (trip.get("own") or {}).get(found["day"])
    if own is not None and found["day"] is not None and (trip.get("goes") or trip.get("planned")):
        found["chance"] = max(found["chance"] or 0.0, own)
    return found
