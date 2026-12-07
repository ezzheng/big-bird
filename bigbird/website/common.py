"""What every page of the website shares.

The saved setup as of today and this week's plan from it (the regional planner in bigbird/screens/, with the year plan
deciding which home days are away when trips are planned), a typed latitude and longitude, the pickers' species and
hotspots, and the maps' stops. Nothing here decides about birds.
"""

import csv
import os
from urllib.parse import urlencode

from flask import render_template, request, url_for

from bigbird import screens, wording
from bigbird.inputs import read_csv_rows
from bigbird.names import to_model
from bigbird.road_times import road_time_state
from bigbird.situation import hotspots_nearest_first, outing_list_ready
from bigbird.website.home_areas import tables_of
from bigbird.website.my_setup import SAVE_LOCK, as_of, profile_and_situation, read_saved, user_profile, write_saved
from bigbird.website.year_plan import year_say

# A season strip's bar heights: a chance in [level k, level k+1) gets bar height k + 1 of 9, as on eBird's bar charts.
STRIP_LEVELS = [0.0, 0.003, 0.01, 0.025, 0.05, 0.10, 0.20, 0.40, 0.60]
HOURS_CHOICES = [hours / 2 for hours in range(2, 25)]  # 1 h to 12 h in half hours (an outing card's hours, My Setup)
# An outing card's longest day, as for a trip day (year_plan.TRIP_OUTING_HOURS), or My Setup's default when that is
# longer. A day longer than the default builds an outing list for it once, behind "Planning your week".
CARD_MOST_HOURS = 10.0


def today_of(app):
    """Today's date by the app's clock."""
    return app.config["NOW"]().date()


def saved_today(app):
    """The saved setup as of today (my_setup.as_of), saved again if that changed it, or None before the first save.

    The save reads the setup again under the save lock: a GET holds no lock, and a year plan that the planner's thread
    saves between the first read and this save must not be overwritten.
    """
    saved = read_saved(app.config["SETUP"])
    if saved is None:
        return None
    saved, changed = as_of(saved, today_of(app))
    if changed:
        with SAVE_LOCK:
            saved, changed = as_of(read_saved(app.config["SETUP"]), today_of(app))
            if changed:
                write_saved(app.config["SETUP"], saved)
    return saved


def road_notice_for(app):
    """{"state": "working" or "failed", "line"} while a new home's road times are being fetched or after the fetch
    failed, else None."""
    saved = saved_today(app)
    if saved is None:
        return None
    profile_values, _ = profile_and_situation(saved, today_of(app))
    profile = user_profile(profile_values)
    state = road_time_state(profile.travel_folder, profile.home_latitude, profile.home_longitude)
    if state == "working":
        return {"state": state, "line": wording.road_times_waiting()}
    if state == "failed":
        return {"state": state, "line": wording.road_times_failed()}
    return None


def plan_or_wait(app, saved, page):
    """This week's plan from the saved setup, or the page to show instead.

    Returns:
        ((situation_info, week_plan), None), or (None, page): "Planning your week" when the outing list isn't built yet
        (it reloads itself with ?plan=1, which builds it), or the page that names a problem.
    """
    profile_values, situation = profile_and_situation(saved, today_of(app))
    try:
        profile = user_profile(profile_values)
        if request.args.get("plan") != "1" and not outing_list_ready(tables_of(app, saved), profile, situation):
            arguments = dict(request.args)
            arguments["plan"] = "1"
            return None, render_template("planning.html", page=page, again=url_for(page, **arguments))
        say = year_say(app, saved)
        if say is not None and say["days_away"]:
            situation = without_days_away(situation, say["days_away"])
        return screens.plan_with(tables_of(app, saved), profile, situation, year=say), None
    except (ValueError, OSError) as error:
        return None, (render_template("problem.html", page=page, message=str(error)), 400)


def without_days_away(situation, days_away):
    """This week's situation with the year plan's days on a trip, which are never an outing day at home.

    A home outing day chosen on one of those days is dropped.
    """
    situation = dict(situation)
    # Add to the days the calendar already keeps from an outing (busy, skipped, done).
    situation["days_away"] = sorted(set(situation.get("days_away", [])) | set(days_away))
    if "trip_date" in situation:
        situation["trip_dates"] = [situation.pop("trip_date")]
    if situation.get("trip_dates"):
        kept = [number for number, day in enumerate(situation["trip_dates"]) if day not in days_away]
        hours = situation.get("trip_hours", [])
        situation["trip_dates"] = [situation["trip_dates"][number] for number in kept]
        if hours:
            situation["trip_hours"] = [hours[number] for number in kept if number < len(hours)]
    return situation


def typed_point(form, latitude_name, longitude_name):
    """A latitude and longitude the birder typed, rounded to 4 decimals.

    Returns None when they are blank, not numbers, or not a place on earth ("nan" and "inf" included, since they
    would be saved and then break the distances).
    """
    try:
        latitude = float(form.get(latitude_name, ""))
        longitude = float(form.get(longitude_name, ""))
    except ValueError:
        return None
    if latitude != latitude or longitude != longitude:  # "nan" is not equal to itself
        return None
    if abs(latitude) > 90 or abs(longitude) > 180:  # also "inf": it is larger than every bound
        return None
    return [round(latitude, 4), round(longitude, 4)]


# Genus to family, from the eBird/Clements taxonomy 2025, for every genus in the supported areas' tables.
FAMILIES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "families.csv")


def species_by_family(species_rows):
    """The species rows grouped by family, in their (taxonomic) order: [(family, [common name, ...])]."""
    with open(FAMILIES_FILE, newline="", encoding="utf-8") as f:
        family_of_genus = dict((row["genus"], row["family"]) for row in csv.DictReader(f))
    groups = []
    for row in species_rows:
        genus = (row.get("scientific_name") or "").split()[:1]
        family = family_of_genus.get(genus[0], "Other birds") if genus else "Other birds"
        if len(groups) == 0 or groups[-1][0] != family:
            groups.append((family, []))
        groups[-1][1].append(row["common_name"])
    return groups


def species_choices(app):
    """Every species of the home area by family, under the year model's names: [(family, [names])]."""
    rows = read_csv_rows(os.path.join(tables_of(app, saved_today(app)), "species.csv"))
    return [(family, to_model(names)) for family, names in species_by_family(rows)]


def picker_groups(families):
    """Species by family as the picker's groups: [(family, [(name, None)])], with no distances."""
    return [(family, [(name, None) for name in names]) for family, names in families]


def hotspot_choices(app, point, first=()):
    """The hotspots nearest first from a (latitude, longitude): [(name, km, latitude, longitude)], ``first`` on top."""
    rows = read_csv_rows(os.path.join(tables_of(app, saved_today(app)), "hotspots.csv"))
    nearest = [
        (row["name"], km, float(row["latitude"]), float(row["longitude"]))
        for row, km in hotspots_nearest_first(rows, point[0], point[1])
    ]
    return [choice for choice in nearest if choice[0] in first] + [
        choice for choice in nearest if choice[0] not in first
    ]


def picker_items(choices):
    """Hotspot choices as the picker's items: [(name, km)]."""
    return [(name, km) for name, km, latitude, longitude in choices]


def home_of(saved):
    """The birder's home (latitude, longitude)."""
    return saved["profile"]["home_latitude"], saved["profile"]["home_longitude"]


def place_of(situation_info, name):
    """Where a hotspot is (latitude, longitude), by its name, or None."""
    for hotspot in situation_info["tables"].hotspots:
        if hotspot["name"] == name:
            return float(hotspot["latitude"]), float(hotspot["longitude"])
    return None


def strip_heights(chances):
    """A season strip's bar heights: for each weekly chance, a level from 0 (empty) to 9 (STRIP_LEVELS)."""
    heights = []
    for chance in chances:
        level = 0
        if chance > 0:
            for number in range(len(STRIP_LEVELS)):
                if chance >= STRIP_LEVELS[number]:
                    level = number + 1
        heights.append(level)
    return heights


def map_stops(places, prefix=None):
    """One outing's stops for the map: [{"label", "name", "at": [latitude, longitude]}].

    Labels are "1", "2", ..., or "1.1", "1.2", ... with ``prefix`` (the outing's number when the week has two).
    """
    return [
        {
            "label": str(number + 1) if prefix is None else "{}.{}".format(prefix, number + 1),
            "name": wording.hotspot_text(place["name"]),
            "at": [place["latitude"], place["longitude"]],
        }
        for number, place in enumerate(places)
    ]


def google_maps_url(start, places, home, travel_mode):
    """An outing as a Google Maps round trip from ``start`` through the stops in order and back home.

    Each place is a {"latitude", "longitude"}; coordinates, not names, since a name can match the wrong place. It is
    Google Maps' public "dir" link (https://developers.google.com/maps/documentation/urls), so nothing here talks to
    Google. For example, home (37.43, -122.17) and one stop at (37.46, -122.11) by car give::

        https://www.google.com/maps/dir/?api=1&origin=37.43%2C-122.17&destination=37.43%2C-122.17
        &travelmode=driving&waypoints=37.46%2C-122.11
    """

    def point(place):
        return "{},{}".format(place["latitude"], place["longitude"])

    arguments = [
        ("api", "1"),
        ("origin", point(start)),
        ("destination", point(home)),
        ("travelmode", "bicycling" if travel_mode == "bike" else "driving"),
    ]
    if len(places) > 0:
        arguments.append(("waypoints", "|".join(point(place) for place in places)))
    return "https://www.google.com/maps/dir/?" + urlencode(arguments)
