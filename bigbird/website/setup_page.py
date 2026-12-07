"""The My Setup page (/setup): what lasts all year.

Home, travel, hours, money, the calendar, the year list (typed, picked or imported from eBird) and where the birder
birds (home area only, or home area and trips, which starts the year plan). Saving writes the one setup file
(my_setup.py) that every other page plans from.
"""

import csv
import functools
import json
import os
import re
import tempfile

from flask import redirect, render_template, request, url_for

from bigbird import wording
from bigbird.continental.model import model_scientific_names, model_species
from bigbird.inputs import HOME_DECIMALS, MOST_OUTINGS_A_WEEK, TRAVEL_MODES, read_csv_rows
from bigbird.names import to_model
from bigbird.road_times import begin_home_road_times, home_square_changed
from bigbird.situation import match_names, species_from_ebird_data_file
from bigbird.website import home_areas
from bigbird.website.changes import (
    booked_made_busy,
    calendar_change,
    calendar_from_form,
    calendar_months,
    calendar_note,
    calendar_trips,
    unbook_for_busy,
    with_note,
    year_key,
)
from bigbird.website.common import (
    FAMILIES_FILE,
    HOURS_CHOICES,
    picker_groups,
    saved_today,
    species_choices,
    today_of,
    typed_point,
)
from bigbird.website.home_areas import tables_of
from bigbird.website.my_setup import from_files, profile_and_situation, user_profile, week_start, write_saved
from bigbird.website.year_plan import TRIP_OUTING_HOURS, TRIP_STOPS, trips_offer


def register(app):
    @app.route("/setup", methods=["GET", "POST"])
    def setup():
        saved = saved_today(app)
        errors = {}
        message = None
        demo = False
        if request.method == "POST":
            values, errors = setup_from_form(app, request.form)
            if request.form.get("action") == "import":
                values, message = import_ebird_file(app, values, request.files.get("ebird_file"))
            elif len(errors) == 0:
                # A busy day of a booked trip unbooks that trip once the form confirms it (calendar_unbook lists the
                # trips whose line was shown). A form that didn't comes back unsaved with that line; saving again unbooks.
                before = (saved or {}).get("calendar") or {"busy": [], "free": []}
                states = calendar_states(before, values["calendar"])
                saved_now = saved_from_values(app, saved, values)
                unbooks = booked_made_busy(saved_now, states)
                confirmed = set(request.form.get("calendar_unbook", "").split(","))
                if all(trip["first"] in confirmed for trip in unbooks):
                    saved_now, refused = calendar_change(unbook_for_busy(saved_now, unbooks), states)
                    if refused is None:
                        return setup_saved(app, saved, saved_now, before, unbooks)
                    errors["calendar"] = refused
        elif request.args.get("demo") == "1":
            values = setup_values(from_files(app.config["DEMO"][0], app.config["DEMO"][1], today_of(app)))
            demo = True
        else:
            values = setup_values(saved)
        return setup_page(app, saved, values, errors, message, demo)


def setup_saved(app, saved, saved_now, before, unbooked=()):
    """Write My Setup's save and come back to My Setup with "Saved" and the line after a change.

    A new home's road times are fetched in the background, except in an area chosen by data, whose drives are
    estimated. The line names the calendar's days if they changed, and says "year" when the year is planned again.

    Args:
        saved: the setup before the save.
        saved_now: the setup to save.
        before: the calendar before the save.
        unbooked: the booked trips this save unbooks.
    """
    days = calendar_note(before, saved_now["calendar"])
    note = {"note": "setup"}
    if unbooked:
        note["unbooked"] = "~".join(wording.booked_text(trip) for trip in unbooked)
    if days is not None:
        note.update((key, days[key]) for key in ["busy", "free", "usual"])
    write_saved(app.config["SETUP"], saved_now)
    profile_values, _ = profile_and_situation(saved_now, today_of(app))
    profile = user_profile(profile_values)
    old_latitude = None if saved is None else saved["profile"].get("home_latitude")
    old_longitude = None if saved is None else saved["profile"].get("home_longitude")
    if (
        home_square_changed(old_latitude, old_longitude, profile.home_latitude, profile.home_longitude)
        and home_areas.hubs_area_of((profile.home_latitude, profile.home_longitude)) is None
    ):
        begin_home_road_times(profile.travel_folder, profile.home_latitude, profile.home_longitude)
    if (
        saved is not None
        and saved_now.get("where_you_bird") == "trips"
        and year_key(app, saved_now) != year_key(app, saved)
    ):
        note["year"] = "1"
    return redirect(with_note(url_for("setup"), note) + "&saved=1")  # with_note drops "saved", so it goes after


def setup_page(app, saved, values, errors, message, demo):
    """The My Setup page for the values shown: saved, the demo birder's, or the form just sent with its errors."""
    families = year_list_choices(app)
    known = set(name for family, names in families for name in names)
    species = picker_groups(families)
    marks = values.get("calendar") or (saved or {}).get("calendar") or {"busy": [], "free": []}
    trips = calendar_trips(saved) if saved else []
    # The booked trips a busy day falls in, named under the calendar since saving unbooks them.
    unbooks = [
        trip["first"]
        for trip in trips
        if trip["booked"] and any(trip["first"] <= day <= trip["last"] for day in marks["busy"])
    ]
    cal = {
        "months": calendar_months({"calendar": marks}, today_of(app), trips),
        "trips": trips,
        "unbooks": unbooks,
        "busy": marks["busy"],
        "free": marks["free"],
        "refused": errors.get("calendar"),
    }
    home = (values["home_latitude"], values["home_longitude"]) if values["home_latitude"] is not None else None
    offer = trips_offer(app, home)
    if home is None and offer["reason"] == "outside":
        # With no home yet trips are offered, since they start from any supported area. A home saved outside every
        # area is set back to home area only (setup_from_form) and the line under the home says why.
        offer = dict(offer, reason=None, no_home=True)
    return render_template(
        "setup.html",
        page="setup",
        values=values,
        errors=errors,
        message=message,
        cal=cal,
        demo=demo,
        first_run=saved is None,
        saved=request.args.get("saved") == "1",
        dirty=demo or request.method == "POST",
        species=species,
        unknown=[name for name in values["year_list"] if name not in known],
        hours_choices=HOURS_CHOICES,
        stop_hours_choices=STOP_HOURS_CHOICES,
        costs=TRAVEL_MODES,
        default_home=DEFAULT_HOME,
        most_outings=MOST_OUTINGS_A_WEEK,
        trip_length_choices=LONGEST_TRIP_CHOICES,
        trips_choices=TRIPS_CHOICES,
        shortest_trip_choices=SHORTEST_TRIP_CHOICES,
        planned_trips=planned_trips(saved),
        trip_day=(TRIP_OUTING_HOURS, TRIP_STOPS),
        trips=offer,
        home_line=home_line_for(home, offer),
    )


def calendar_states(before, after):
    """The calendar's days that changed, as states for changes.calendar_change: {day: "busy" | "free" | "usual"}.

    ``after`` is None when the form had no calendar, and then nothing changes.
    """
    if after is None:
        return {}
    states = {}
    for day in set(before.get("busy", [])) | set(before.get("free", [])) | set(after["busy"]) | set(after["free"]):
        state = "busy" if day in after["busy"] else "free" if day in after["free"] else "usual"
        was = "busy" if day in before.get("busy", []) else "free" if day in before.get("free", []) else "usual"
        if state != was:
            states[day] = state
    return states


STOP_HOURS_CHOICES = [0.5, 0.75, 1.0, 1.5, 2.0, 2.5, 3.0]
# The trip limits, each shown after "No limit": the longest and shortest trip in days, home to home, and the trips in
# the year.
LONGEST_TRIP_CHOICES = [3, 5, 7, 10, 14, 21]
SHORTEST_TRIP_CHOICES = [2, 3, 4, 5, 7]
TRIPS_CHOICES = [1, 2, 3, 4, 6, 8, 10, 12, 15, 20]


def home_line_for(home, offer):
    """The line under the home: which supported area it is in, or the nearest one, how far, and any coming area.

    None with no home yet, or with no year model to tell.
    """
    if home is None or None in home or offer["reason"] not in (None, "outside"):
        return None
    area, km, hours = home_areas.nearest_area(home)
    if offer["reason"] is None:
        inside = home_areas.hubs_area_of(home)  # an area chosen by data, whose drives are estimated
        return wording.home_area_line(True, (inside or area)["name"], estimated=inside is not None)
    coming = home_areas.coming_area_of(home)
    return wording.home_area_line(False, area["name"], km, hours, coming["name"] if coming else None)


def planned_trips(saved):
    """The number of trips in the saved year plan (the hint under "Trips in the year"), or None before there is one."""
    plan = (saved or {}).get("year_plan") or {}
    season = plan.get("season") or {}
    if "trips" not in season or "error" in season:
        return None
    return len(season["trips"])


DEFAULT_HOME = (37.43, -122.17)  # the empty map's centre before a home is chosen (Stanford)
# A new setup's money, "Up to $8,000", as for the demo birder. With no limit as the default, a new birder who picked
# trips would get a year of nights away without being told why.
NEW_SETUP_MONEY = 8000.0


def setup_values(saved):
    """The values My Setup shows from a saved setup, or defaults with no home for a new birder (None)."""
    if saved is None:
        return {
            "home_latitude": None,
            "home_longitude": None,
            "travel_mode": "car",
            "outings_per_week": 1,
            "outing_hours_limit": 8.0,
            "hours_birding_per_visit": 1.5,
            "max_stops_per_outing": 3,
            "money_left": NEW_SETUP_MONEY,
            "year_list": [],
            "where_you_bird": "home",
            "trip_regions": None,
            "trip_modes": ["car", "plane"],
            "max_trip_days": None,
            "min_trip_days": None,
            "max_trips": None,
            "calendar": {"busy": [], "free": []},
        }
    profile = saved["profile"]
    trips = saved.get("trips", {})
    return {
        "where_you_bird": saved.get("where_you_bird", "home"),
        "trip_regions": trips.get("regions"),
        "trip_modes": list(trips.get("modes", ["car", "plane"])),
        "max_trip_days": trips.get("max_days"),
        "min_trip_days": trips.get("min_days"),
        "max_trips": trips.get("max_trips"),
        "home_latitude": profile.get("home_latitude"),
        "home_longitude": profile.get("home_longitude"),
        "travel_mode": profile.get("travel_mode", "car"),
        "outings_per_week": profile.get("outings_per_week", 1),
        "outing_hours_limit": profile.get("outing_hours_limit", 8.0),
        "hours_birding_per_visit": profile.get("hours_birding_per_visit", 1.5),
        "max_stops_per_outing": profile.get("max_stops_per_outing", 3),
        "money_left": saved["money_left"],
        "year_list": list(saved["situation"].get("species_seen", [])),
        "calendar": dict(saved.get("calendar") or {"busy": [], "free": []}),
    }


def setup_from_form(app, form):
    """The values from the My Setup form, checked: (values, {field: one-line error})."""
    errors = {}
    values = {
        "travel_mode": form.get("travel_mode", "car"),
        "year_list": form.getlist("species_seen"),
        "calendar": calendar_from_form(form, today_of(app)) if "calendar_busy" in form else None,
        "where_you_bird": "trips" if form.get("where_you_bird") == "trips" else "home",
        "trip_regions": form.getlist("trip_regions") if form.get("trip_regions_mode") == "pick" else None,
        "trip_modes": [mode for mode in form.getlist("trip_modes") if mode in ["car", "plane"]],
    }
    point = typed_point(form, "home_latitude", "home_longitude")
    if values["where_you_bird"] == "trips" and (point is None or trips_offer(app, point)["reason"] is not None):
        values["where_you_bird"] = "home"  # trips need a home in a supported area
    if values["where_you_bird"] == "trips":
        if values["trip_regions"] is not None and len(values["trip_regions"]) == 0:
            errors["trip_regions"] = wording.form_error("trip_regions")
        if len(values["trip_modes"]) == 0:
            errors["trip_modes"] = wording.form_error("trip_modes")
    elif form.get("where_you_bird") is None:  # a form without the section keeps the saved choice
        values["where_you_bird"] = None
    for field, choices in [
        ("max_trip_days", LONGEST_TRIP_CHOICES),
        ("min_trip_days", SHORTEST_TRIP_CHOICES),
        ("max_trips", TRIPS_CHOICES),
    ]:
        values[field] = choice_from_form(form, field, choices, errors)
    if (
        values["min_trip_days"] is not None
        and values["max_trip_days"] is not None
        and values["min_trip_days"] > values["max_trip_days"]
    ):
        errors["min_trip_days"] = wording.form_error("trip_lengths")  # the planner refuses it (profile.py)
    for field, kind in [
        ("outings_per_week", int),
        ("max_stops_per_outing", int),
        ("outing_hours_limit", float),
        ("hours_birding_per_visit", float),
    ]:
        try:
            values[field] = kind(form.get(field, ""))
        except ValueError:
            errors[field] = wording.form_error("choose")
            values[field] = None
    if point is None:  # typed_point rejects "north", "nan", "91"
        values["home_latitude"], values["home_longitude"] = None, None
        errors["home"] = wording.form_error("home")
    else:
        values["home_latitude"], values["home_longitude"] = (
            round(point[0], HOME_DECIMALS),
            round(point[1], HOME_DECIMALS),
        )
    values["money_left"] = money_from_form(form, errors)
    if len(errors) == 0:
        profile_values, situation = profile_and_situation(saved_from_values(app, None, values), today_of(app))
        try:
            user_profile(profile_values)
        except ValueError as error:
            errors["profile"] = str(error)
    return values, errors


def choice_from_form(form, field, choices, errors):
    """One of a field's choices as an int, or None for "" (no limit). A value not among the choices adds an error."""
    text = form.get(field, "")
    if text == "":
        return None
    try:
        value = int(text)
    except ValueError:
        value = None
    if value not in choices:
        errors[field] = wording.form_error("choose")
        return None
    return value


def money_from_form(form, errors):
    """The money left for the year: None with no limit, else the amount typed ("$1,200" reads as 1200).

    Not a number of dollars, it is None with an error added to ``errors``.
    """
    if form.get("money") != "limit":
        return None
    text = form.get("money_left", "").strip().replace("$", "").replace(",", "")
    try:
        amount = float(text)
        if amount < 0 or amount != amount or abs(amount) == float("inf"):
            raise ValueError
        return amount
    except ValueError:
        errors["money_left"] = wording.form_error("money")
        return None


def saved_from_values(app, saved, values):
    """A saved setup with My Setup's values; the week's settings, Today and the alerts are kept from ``saved``."""
    if saved is None:
        saved = {
            "profile": {},
            "situation": {},
            "money_left": None,
            "week_start": week_start(today_of(app)),
            "today": None,
        }
    saved = dict(saved)
    profile = dict(saved["profile"])
    for key in [
        "home_latitude",
        "home_longitude",
        "travel_mode",
        "outings_per_week",
        "outing_hours_limit",
        "hours_birding_per_visit",
        "max_stops_per_outing",
    ]:
        profile[key] = values[key]
    saved["profile"] = profile
    saved["money_left"] = values["money_left"]
    if values.get("where_you_bird") is not None:  # the trip options are kept while home only
        saved["where_you_bird"] = values["where_you_bird"]
        if values["where_you_bird"] == "trips":
            # The form edits only these fields; the rest of "trips", set on the trip pages, is kept.
            trips = dict(saved.get("trips") or {}, regions=values["trip_regions"], modes=values["trip_modes"])
            for key, field in [
                ("max_days", "max_trip_days"),
                ("min_days", "min_trip_days"),
                ("max_trips", "max_trips"),
            ]:
                if values.get(field) is not None:  # only when set, so a setup without limits keeps its plan key
                    trips[key] = values[field]
                else:
                    trips.pop(key, None)
            saved["trips"] = trips
    situation = dict(saved["situation"])
    situation["species_seen"] = list(values["year_list"])
    saved["situation"] = situation
    return saved


def year_model_species(app):
    """Every species the year model knows (continental/model.py model_species), or none on a site without one."""
    return model_species(app.config["CONTINENTAL"]) if app.config.get("CONTINENTAL") else frozenset()


def year_list_choices(app):
    """The year list's checklist on My Setup, by family in taxonomic order: [(family, [names])].

    Every species the year model knows (the ABA Area's) and every species of the home area's tables, so a birder can
    tick a bird seen far from home. It matches my_setup.profile_and_situation, where a name the year model knows is a
    species. Without a year model, the home area's species.
    """
    model = year_model_species(app)
    if not model:
        return species_choices(app)
    scientific = dict(model_scientific_names(app.config["CONTINENTAL"]))
    for row in read_csv_rows(os.path.join(tables_of(app, saved_today(app)), "species.csv")):
        scientific[to_model(row["common_name"])] = row.get("scientific_name") or ""
    by_name, by_scientific, aba_families = aba_order()
    with open(FAMILIES_FILE, newline="", encoding="utf-8") as f:
        family_of_genus = dict((row["genus"], row["family"]) for row in csv.DictReader(f))
    # Name each checklist family as families.csv names any genus of it, so a family is one group.
    named = {}
    for genus, place in sorted(by_scientific.items(), key=lambda item: item[1]):
        if " " not in genus and genus in family_of_genus:
            named.setdefault(aba_families[place], family_of_genus[genus])

    def genus_of(name):
        return ((scientific.get(name) or "").split() or [""])[0]

    def place(name):
        found = by_name.get(name, by_scientific.get(scientific.get(name) or ""))
        # A split the checklist lacks is placed by its genus.
        return found if found is not None else by_scientific.get(genus_of(name))

    def family(name):
        if genus_of(name) in family_of_genus:
            return family_of_genus[genus_of(name)]
        found = place(name)
        return named.get(aba_families[found], aba_families[found]) if found is not None else "Other birds"

    groups = {}
    extinct = aba_checklist()[3]
    rare_codes = rare_aba_codes(app.config["CONTINENTAL"])
    for name in sorted(set(scientific) | set(model), key=lambda name: (place(name) is None, place(name) or 0, name)):
        exact = by_name.get(name, by_scientific.get(scientific.get(name) or ""))  # never by genus alone
        if not_a_species(name) or rare_codes.get(name) == NOT_COUNTABLE_CODE or exact in extinct:
            continue
        groups.setdefault(family(name), []).append(name)
    return list(groups.items())


def not_a_species(name):
    """Whether a name is not one species: eBird's spuh, slash, hybrid and domestic entries ("Wandering sp.",
    "Greater/Lesser Scaup", "Mallard x American Black Duck"), which never count on a year list."""
    return re.search(r"\bsp\.|/|\sx\s|\bhybrid\b|\bDomestic\b|\(", name, re.IGNORECASE) is not None


# The ABA checklist's code 6 (extinct, extirpated or never established): nobody can count one this year, so the year
# list's checklist leaves them out. The year model's rare species carry the same code (alerts.json aba_code).
NOT_COUNTABLE_CODE = 6


@functools.lru_cache(maxsize=4)
def rare_aba_codes(model_folder):
    """The year model's rare species' ABA codes, {common name: code} from alerts.json, or {} without it."""
    filename = os.path.join(model_folder, "alerts.json")
    if not os.path.exists(filename):
        return {}
    with open(filename, encoding="utf-8") as f:
        return dict((rare["common_name"], rare.get("aba_code")) for rare in json.load(f).get("rare_species", []))


# The ABA checklist (version 8.19), for the year list's taxonomic order.
ABA_CHECKLIST = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "data",
    "raw",
    "aba_checklist_8.19",
    "ABA_Checklist-8.19.csv",
)


def aba_order():
    """The ABA checklist's taxonomic order: ({common name: place}, {scientific name or genus: place}, [family at each
    place])."""
    return aba_checklist()[:3]


@functools.lru_cache(maxsize=1)
def aba_checklist():
    """The ABA checklist read once: aba_order's three, and the places of its code 6 species.

    A bracketed note after a common name is dropped. A name with the AOS name in brackets inside it ("Eurasian (Common)
    Moorhen") is found by both names, so the year model's AOS names sit in their family.
    """
    by_name, by_scientific, families, family, not_countable = {}, {}, [], "Other birds", set()
    if not os.path.exists(ABA_CHECKLIST):
        return by_name, by_scientific, families, frozenset()
    with open(ABA_CHECKLIST, newline="", encoding="utf-8") as f:
        for row in csv.reader(f):
            if len(row) > 1 and row[0].strip() and not row[1].strip() and row[0].strip().endswith(")"):
                family = re.sub(r"\s*\([^()]*\)$", "", row[0].strip())  # "Ducks, Geese, and Swans (Anatidae)"
            elif len(row) > 3 and row[1].strip() and row[3].strip():
                by_name.setdefault(re.sub(r"\s*\(.*\)", "", row[1]).strip(), len(families))
                inside = re.match(r"^(.*?)\S+ \(([^()]+)\) (.+)$", row[1].strip())  # "Eurasian (Common) Hoopoe"
                if inside:
                    by_name.setdefault("{}{} {}".format(*inside.groups()), len(families))
                by_scientific.setdefault(row[3].strip(), len(families))
                by_scientific.setdefault(row[3].split()[0], len(families))  # its genus: the first place of it
                if len(row) > 5 and row[5].strip() == str(NOT_COUNTABLE_CODE):
                    not_countable.add(len(families))
                families.append(family)
    return by_name, by_scientific, families, frozenset(not_countable)


def import_ebird_file(app, values, upload):
    """Import the year list from eBird's "Download my data" CSV.

    Returns:
        (values with the species added, a message): {"code": "imported", "added", "total", "unmatched"}, or
        {"code": "import_none"} or {"code": "import_failed"}.
    """
    if upload is None or upload.filename == "":
        return values, {"code": "import_none"}
    folder = tempfile.mkdtemp()
    filename = os.path.join(folder, "ebird.csv")
    upload.save(filename)
    try:
        names = to_model(sorted(species_from_ebird_data_file(filename, today_of(app))[0]))
    except (KeyError, ValueError, UnicodeDecodeError, csv.Error):
        return values, {"code": "import_failed"}
    finally:
        os.remove(filename)
        os.rmdir(folder)
    known = [name for family, group in year_list_choices(app) for name in group]
    matched, unmatched = match_names(sorted(names), known)
    values = dict(values)
    added = [name for name in matched if name not in values["year_list"]]
    values["year_list"] = values["year_list"] + added
    return values, {
        "code": "imported",
        "added": len(added),
        "total": len(matched),
        "unmatched": [text for text, suggestions in unmatched],
    }
