"""The birder's saved setup: what the website saves, and the profile and situation it plans with.

The website saves everything the birder enters in one file, data/my_setup.json (under data/, so it is never committed).
It holds the planner's own profile and situation settings, so the planner reads them unchanged::

    {"profile": {"home_latitude": 37.43, "home_longitude": -122.17, "travel_mode": "car", ...},
     "money_left": dollars left this year, or null for no limit,
     "situation": {"species_seen": [...], "alerts": [...], "done_this_week": [[...], ...]},
     "week_start": the first day of the planner week the week's settings belong to,
     "today": null or {"date", "at", "at_point", "done", "seen", "leaving", "home_by"},
     "dismissed_alerts": [...] (kept outside the situation, so the planner never sees them),
     "where_you_bird": "home" (home area only, the default) or "trips" (home area and trips),
     "trips": {"regions": null (the whole ABA Area) or ["US-AZ", ...], "modes": ["car", "plane"],
               "kept": [{"first", "last", "places", "stays", "home_before", "booked"}],
               "skipped": [{"first", "last", "weeks"}]},
     "trip_log": [{"number", "planned", "started", "how", "stays", "ended", "car_left_at", "logged"}],
     "expenses": [{"date", "category", "dollars", "estimated_dollars", "trip", "note"}],
     "year_plan": null or {"made", "season"} (the last year plan, shown until the next is made),
     "trip_today": null or Today's inputs on a day of a trip: {"date", "first", "done", "seen", "leaving", "back_by"},
     "trip_year_shown": absent or {"first", "year"} (today_page.remember_year_shown),
     "calendar": {"busy": [ISO dates], "free": [ISO dates]},
     "outings": {"hours": {day: hours}, "skipped": [days], "rest": [days], "planned": {day: [hotspots]},
                 "done": {day: [hotspots]}, "not_done": [days], "rest_kept": [days]}}

Each thing the birder can change is saved in one place:

- calendar: My Setup's calendar for the whole year. A busy day has no outing and no trip across it; a free day adds one
  outing that week. A day in neither follows the weekly pattern.
- outings.hours: an outing's own hours, set on its card. outings.skipped: home outings skipped by an older setup.
- outings.rest: trip outings skipped on their card, which become rest days at the trip's base, so the trip keeps its
  flights and stays. outings.rest_kept: those rest days on a place's only day, which the year plan keeps as planned.
- outings.planned: this week's home outings as last planned (with_planned). outings.done: the outings taken, including a
  planned home outing once its day has passed unless the day is busy (as_of). outings.not_done: trip outings before
  today the birder says they didn't do; otherwise such a day counts as birded as planned.
- trips.kept: trips marked "I've booked this", whose stays are fixed in every plan ("booked" False holds a trip with a
  skipped outing). trips.skipped: trips skipped before they start, whose weeks are planned at home.

Older files are normalized into this shape (migrated), so nothing a birder set is lost. "money_left" is the money left
this year for everything Big Bird plans: gas and tolls at home, and with trips also fares, rental cars, hotels and food.
The year list and the alerts are saved in the year model's names (bigbird/names.py); the regional planner gets its own
names only in profile_and_situation.

Today's date is never saved. as_of turns the saved setup into the setup of a given day: an older planner week's
settings are dropped, and an earlier day's Today rolls over (the birds seen join the year list, and the hotspots birded
become that day's outing done, within the same week).
"""

import datetime
import json
import os
import threading

from bigbird.inputs import DEFAULT_PROFILE, MOST_OUTINGS_A_WEEK, UserProfile, read_json, year_and_week
from bigbird.names import to_model, to_regional
from bigbird.situation import first_day_of_week, iso_day, last_day_of_week

MY_SETUP_FILE = "data/my_setup.json"
YEAR_DEFAULTS = {
    "where_you_bird": "home",
    "trips": {"regions": None, "modes": ["car", "plane"]},
    "trip_log": [],
    "expenses": [],
    "year_plan": None,
    "calendar": {"busy": [], "free": []},
    "outings": {"hours": {}, "skipped": [], "rest": [], "done": {}, "not_done": [], "planned": {}},
}
WEEK_KEYS = ["trip_dates", "trip_date", "trip_hours", "done_this_week", "outings_this_week"]  # this week's settings
PROFILE_KEYS = [
    "home_latitude",
    "home_longitude",
    "travel_mode",
    "outing_hours_limit",
    "hours_birding_per_visit",
    "max_stops_per_outing",
    "max_distance_from_home_km",
    "outings_per_week",
]  # what the birder can set


# One writer at a time. A POST holds this from its first read of the setup to its last save (app.py), and the year
# planner's thread from its read to its save (year_page.keep_year_plan), so neither overwrites a change the other saved
# meanwhile. A GET that saves holds it from the read it saves back to that save.
SAVE_LOCK = threading.RLock()


def read_saved(filename):
    """The saved setup, normalized, or None before the first save."""
    if not os.path.exists(filename):
        return None
    return normalized(read_json(filename))


def write_saved(filename, saved):
    """Save the setup as indented UTF-8 JSON, making the folder if needed.

    The file is written beside the old one and moved into place in one step, so a reader never sees half a file. Each
    save by the birder (a POST) counts the version stamp up by one; the year planner's own saves keep it, so a plan
    finishing never makes an open tab out of date (app.add_save_guard).
    """
    folder = os.path.dirname(filename)
    if folder != "":
        os.makedirs(folder, exist_ok=True)
    saved = dict(saved, version=saved_version(filename) + (1 if birder_saves() else 0))
    partial = "{}.{}.part".format(filename, threading.get_ident())
    with open(partial, "w", encoding="utf-8") as f:
        json.dump(saved, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(partial, filename)


def saved_season(saved):
    """The saved year plan's season (bigbird/continental/screens.py), or {} before there is one."""
    return ((saved or {}).get("year_plan") or {}).get("season") or {}


def saved_version(filename):
    """The saved setup's version stamp on disk, 0 before the first save or for a file without one."""
    try:
        return int(read_json(filename).get("version") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return 0


def birder_saves():
    """Whether this save is the birder's (a page's POST), not the year planner's thread."""
    from flask import has_request_context, request

    return has_request_context() and request.method == "POST"


def normalized(saved):
    """A saved setup with every key present, since an older or hand-made file may lack some.

    A file with the planner's two money settings keeps one number, money_left: the money left, else the year's money.
    """
    saved = dict(saved)
    profile = dict(saved.get("profile", {}))
    situation = dict(saved.get("situation", {}))
    if "money_left" not in saved:
        money = situation.get("budget_remaining_dollars", profile.get("annual_budget_dollars"))
        saved["money_left"] = None if profile.get("annual_budget_dollars", money) is None else money
    for key in ["annual_budget_dollars", "name", "travel_folder"]:
        profile.pop(key, None)
    situation.pop("budget_remaining_dollars", None)
    situation.pop("date", None)
    saved["profile"] = profile
    saved["situation"] = situation
    saved.setdefault("week_start", None)
    saved.setdefault("today", None)
    saved.setdefault("dismissed_alerts", [])
    for key, default in YEAR_DEFAULTS.items():
        saved.setdefault(key, json.loads(json.dumps(default)))
    # The year list, the alerts and today's birds are kept in the year model's names.
    for key in ["species_seen", "alerts"]:
        if key in situation:
            situation[key] = to_model(situation[key])
    saved["dismissed_alerts"] = to_model(saved["dismissed_alerts"])
    if saved["today"] is not None:
        saved["today"] = dict(saved["today"], seen=to_model(saved["today"].get("seen", [])))
    return migrated(saved)


def migrated(saved):
    """An older file in the current shape (the calendar and each outing's own settings).

    - trips.free_days (trip days with no outing) become outings.rest.
    - trips.kept entries without "booked" are booked.
    - situation.trip_dates (this week's chosen outing days) make the week's other days busy. When more days were chosen
      than the default outings a week allows (counting outings done), the latest become free days, so the week keeps
      its number of outings.
    - situation.trip_hours become outings.hours of those days; situation.outings_this_week goes, as the chosen days
      carry it.
    - situation.done_this_week is kept as it is.
    """
    calendar = dict(saved["calendar"])
    calendar["busy"] = sorted(set(calendar.get("busy", [])))
    calendar["free"] = sorted(set(calendar.get("free", [])) - set(calendar["busy"]))
    outings = dict(saved["outings"])
    for key, default in [("hours", {}), ("skipped", []), ("rest", []), ("done", {}), ("not_done", []), ("planned", {})]:
        outings[key] = json.loads(json.dumps(outings.get(key, default)))
    trips = dict(saved["trips"])
    if "free_days" in trips:
        outings["rest"] = sorted(set(outings["rest"]) | set(trips.pop("free_days")))
    if trips.get("kept"):
        trips["kept"] = [dict(entry, booked=entry.get("booked", True)) for entry in trips["kept"]]
    situation = saved["situation"]
    chosen = list(situation.pop("trip_dates", [situation["trip_date"]] if "trip_date" in situation else []))
    situation.pop("trip_date", None)
    hours = dict(zip(chosen, situation.pop("trip_hours", [])))  # each chosen day's hours, by its place in trip_dates
    situation.pop("outings_this_week", None)
    if chosen and saved.get("week_start"):
        year, week = year_and_week(saved["week_start"])
        week_days = [iso_day(day) for day in range(first_day_of_week(year, week), last_day_of_week(year, week) + 1)]
        chosen = sorted(day for day in chosen if day in week_days)  # a day outside the setup's week was never planned
    if chosen and saved.get("week_start"):
        busy = set(calendar["busy"]) | (set(week_days) - set(chosen))
        done = len(normalized_done(situation.get("done_this_week", [])))
        extra = len(chosen) + done - int(saved["profile"].get("outings_per_week", 1))
        free = set(calendar["free"]) | (set(chosen[len(chosen) - extra :]) if extra > 0 else set())
        calendar = {"busy": sorted(busy - free), "free": sorted(free)}
    for day in chosen:
        if day in hours:
            outings["hours"][day] = hours[day]
    saved["calendar"], saved["outings"], saved["trips"] = calendar, outings, trips
    return saved


def from_files(profile_file, situation_file, today):
    """A saved setup from a profile file and a situation file (the demo birder and the tests).

    The alerts' dates move by the days between the file's date and ``today``, so a demo alert "reported 2 days ago"
    stays 2 days old. The week's settings are kept only when today is the file's own date.
    """
    profile = read_json(profile_file)
    situation = read_json(situation_file)
    file_date = datetime.date.fromisoformat(situation["date"])
    shift = (today - file_date).days
    saved = normalized(
        {
            "profile": dict((key, profile[key]) for key in PROFILE_KEYS if key in profile),
            "situation": situation,
            "money_left": situation.get("budget_remaining_dollars", profile.get("annual_budget_dollars"))
            if profile.get("annual_budget_dollars") is not None
            else None,
            "week_start": week_start(today),
        }
    )
    if shift != 0:
        for key in WEEK_KEYS:
            saved["situation"].pop(key, None)
        moved = []
        for alert in saved["situation"].get("alerts", []):
            alert = dict(alert)
            for key in ["first_reported", "last_reported"]:
                if key in alert:
                    alert[key] = moved_day(alert[key], shift)
            if "missed_on" in alert:
                alert["missed_on"] = [moved_day(missed, shift) for missed in alert["missed_on"]]
            moved.append(alert)
        saved["situation"]["alerts"] = moved
    return saved


def moved_day(text, days):
    """An ISO date moved by a number of days."""
    return (datetime.date.fromisoformat(text) + datetime.timedelta(days=days)).isoformat()


def week_start(date):
    """The first day of a date's planner week, as an ISO date (planner weeks start on Jan 1, bigbird/inputs.py)."""
    year, week = year_and_week(date.isoformat())
    return iso_day(first_day_of_week(year, week))


def as_of(saved, today):
    """The saved setup as of a day: (setup, whether it changed). The caller saves it if it changed.

    Settings of an older week are dropped, an earlier day's Today (near home or on a trip) rolls over, and a planned
    home outing whose day has passed counts as done unless that day is busy.
    """
    saved = json.loads(json.dumps(saved))  # a copy
    situation = saved["situation"]
    changed = False
    this_week = week_start(today)
    old_today = saved.get("today")
    if old_today is not None and old_today["date"] != today.isoformat():
        day = datetime.date.fromisoformat(old_today["date"])
        if day.year == today.year:
            for name in old_today.get("seen", []):
                if name not in situation.setdefault("species_seen", []):
                    situation["species_seen"].append(name)
        birded = list(old_today.get("done", []))
        if old_today.get("at") and old_today["at"] not in birded:
            birded.append(old_today["at"])
        if len(birded) > 0 and week_start(day) == this_week:
            # That day's outing is done, saved by its date like a Done ticked on its card.
            outings = dict(saved.get("outings") or {})
            done = dict(outings.get("done") or {})
            done[old_today["date"]] = in_order(done.get(old_today["date"], []), birded)
            outings["done"] = done
            saved["outings"] = outings
        saved["today"] = None
        changed = True
    # Today on a trip, from an earlier day: the birds seen join the year list, and the hotspots birded are that day's
    # outing done, so the trip's later days are planned without them.
    old_trip_day = saved.get("trip_today")
    if old_trip_day and old_trip_day.get("date") != today.isoformat():
        if datetime.date.fromisoformat(old_trip_day["date"]).year == today.year:
            for name in old_trip_day.get("seen", []):
                if name not in situation.setdefault("species_seen", []):
                    situation["species_seen"].append(name)
        if old_trip_day.get("done"):
            saved = with_done(saved, old_trip_day["date"], old_trip_day["done"], True)
        saved["trip_today"] = None
        changed = True
    # A planned outing whose day has passed counts as done, unless the birder marked that day busy.
    planned = dict((saved.get("outings") or {}).get("planned") or {})
    passed = dict((day, stops) for day, stops in planned.items() if day < today.isoformat())
    if passed:
        outings = dict(saved.get("outings") or {})
        busy = set((saved.get("calendar") or {}).get("busy", []))
        done = dict(outings.get("done") or {})
        for day, stops in passed.items():
            if day not in busy and day not in done and stops:
                done[day] = list(stops)
        outings["done"] = done
        outings["planned"] = dict((day, stops) for day, stops in planned.items() if day not in passed)
        saved["outings"] = outings
        changed = True
    if saved.get("week_start") != this_week:
        for key in WEEK_KEYS:
            situation.pop(key, None)
        saved["week_start"] = this_week
        # An outing's own hours and skip of an earlier week are spent; a trip's rest days and the calendar stay. A month
        # of done outings is kept, so a trip that began last week still plans around its days done.
        outings = dict(saved.get("outings") or {})
        outings["hours"] = dict((day, hours) for day, hours in (outings.get("hours") or {}).items() if day >= this_week)
        outings["skipped"] = [day for day in outings.get("skipped", []) if day >= this_week]
        kept_from = (today - datetime.timedelta(days=31)).isoformat()
        outings["done"] = dict((day, stops) for day, stops in (outings.get("done") or {}).items() if day >= kept_from)
        outings["not_done"] = [day for day in outings.get("not_done", []) if day >= kept_from]
        saved["outings"] = outings
        changed = True
    return saved, changed


def profile_and_situation(saved, today):
    """The profile settings and the situation the regional planner uses on a day.

    This week's outings come from the calendar and each outing's own settings:

    - Their number is the default outings a week plus one for each free day of the week (from today, or earlier with an
      outing done that day), never fewer than the outings done and at most MOST_OUTINGS_A_WEEK.
    - "days_away" holds the days no outing may take: busy days, outings skipped near home, and days whose outing is
      done. common.without_days_away adds the year plan's days on a trip.
    - "trip_dates" and "trip_hours" hold the days an outing is held on: each free day, then each day given its own hours
      on its card. The latest drop when more are held than outings are left.
    - "done_this_week" holds the outings done this week.
    """
    profile = dict(DEFAULT_PROFILE)
    profile.update(saved["profile"])
    profile["name"] = "My setup"
    # A home in an area chosen by data plans with estimated drives.
    from bigbird.website.home_areas import travel_folder_of

    travel = travel_folder_of((profile.get("home_latitude"), profile.get("home_longitude")))
    if travel is not None:
        profile["travel_folder"] = travel
    profile["annual_budget_dollars"] = saved["money_left"]
    situation = dict(saved["situation"])
    situation["date"] = today.isoformat()
    for key in ["trip_date", "trip_dates", "trip_hours", "outings_this_week"]:  # older keys (migrated)
        situation.pop(key, None)
    year, week = year_and_week(today.isoformat())
    first, last = first_day_of_week(year, week), last_day_of_week(year, week)
    week_days = [iso_day(day) for day in range(first, last + 1)]
    text = today.isoformat()
    calendar = saved.get("calendar") or {}
    outings = saved.get("outings") or {}
    busy = set(calendar.get("busy", [])) & set(week_days)
    # A Done on a day of a trip belongs to the trip (trip_done), not to the week's outings from home.
    season = saved_season(saved) if saved.get("where_you_bird") == "trips" else {}
    on_trip = set(season.get("away_dates", []))
    if "stays" in season:
        from bigbird.website.year_plan import trip_days

        on_trip = set(trip_days(season))
    done_by_day = dict(
        (day, stops)
        for day, stops in (outings.get("done") or {}).items()
        if day in week_days and stops and day not in on_trip
    )
    done = normalized_done(situation.get("done_this_week", [])) + [
        list(done_by_day[day]) for day in sorted(done_by_day)
    ]
    free = sorted(
        day
        for day in set(calendar.get("free", [])) & set(week_days)
        if day not in busy and (day >= text or day in done_by_day)
    )
    outings_done = len(done)
    allowed = min(max(int(profile.get("outings_per_week", 1)) + len(free), outings_done), MOST_OUTINGS_A_WEEK)
    blocked = busy | (set(outings.get("skipped", [])) & set(week_days)) | set(done_by_day)
    hours_of = dict((day, hours) for day, hours in (outings.get("hours") or {}).items() if day in week_days)
    held = [day for day in free if day >= text and day not in blocked]
    held += [day for day in sorted(hours_of) if day >= text and day not in blocked and day not in held]
    held = sorted(held[: max(allowed - outings_done, 0)])
    if held:
        situation["trip_dates"] = held
        from bigbird.website.common import CARD_MOST_HOURS

        usual = float(profile.get("outing_hours_limit", 8.0))
        most = max(usual, CARD_MOST_HOURS)
        hours = [min(float(hours_of.get(day, usual)), most) for day in held]
        if any(limit != usual for limit in hours):
            situation["trip_hours"] = hours
        # A day longer than the default: this week plans with an outing list built for the card's longest choice, and
        # every other day keeps the default ("usual_hours", bigbird/situation.py).
        if max(hours) > usual + 1e-9:
            profile["outing_hours_limit"] = most
            situation["usual_hours"] = usual
    if blocked:
        situation["days_away"] = sorted(set(situation.get("days_away", [])) | blocked)
    if done:
        situation["done_this_week"] = done
    if allowed != int(profile.get("outings_per_week", 1)):
        situation["outings_this_week"] = allowed
    if saved["money_left"] is not None:
        situation["budget_remaining_dollars"] = saved["money_left"]
    # Every name the year model knows is a species, so the regional planner never asks "did you mean" about a year-list
    # or alert species that the home area's tables lack.
    from bigbird.website.home_areas import FOLDERS

    if FOLDERS["continental"] and (situation.get("species_seen") or situation.get("alerts")):
        from bigbird.continental.model import model_species

        known = model_species(FOLDERS["continental"])
        alerted = [alert.get("species") for alert in situation.get("alerts", []) if isinstance(alert, dict)]
        elsewhere = list(
            dict.fromkeys(name for name in list(situation.get("species_seen", [])) + alerted if name in known)
        )
        if elsewhere:
            situation["species_elsewhere"] = elsewhere
    # The regional planner works in its own names.
    for key in ["species_seen", "alerts", "species_elsewhere"]:
        if key in situation:
            situation[key] = to_regional(situation[key])
    return profile, situation


def calendar_weeks(saved, today, away=()):
    """The home plan's later weeks from the calendar.

    Args:
        saved: the saved setup.
        today: today's date.
        away: ISO dates on a trip, counted as busy.

    Returns:
        (caps, more): {planner week: the most outings that week} for later weeks with fewer usual days than the default
        outings a week, and {planner week: extra outings} for weeks with free days (at most MOST_OUTINGS_A_WEEK in all).
    """
    calendar = saved.get("calendar") or {}
    most = int(saved["profile"].get("outings_per_week", 1))
    busy = set(calendar.get("busy", [])) | set(away)
    _, this_week = year_and_week(today.isoformat())
    weeks = set(
        year_and_week(day)[1]
        for day in set(calendar.get("busy", [])) | set(calendar.get("free", []))
        if day > today.isoformat() and day[:4] == str(today.year)
    )
    caps, more = {}, {}
    for week in sorted(week for week in weeks if week > this_week):
        days = [
            iso_day(day) for day in range(first_day_of_week(today.year, week), last_day_of_week(today.year, week) + 1)
        ]
        usual = [day for day in days if day not in busy]
        free = [day for day in usual if day in set(calendar.get("free", []))]
        count = min(most + len(free), MOST_OUTINGS_A_WEEK, len(usual))
        if count < most:
            caps[week] = count
        elif count > most:
            more[week] = count - most
    return caps, more


def trip_done(saved, first, last=None):
    """The hotspots birded on a trip so far: the outings ticked Done on its days, plus an older file's trips.done."""
    names = set(((saved.get("trips") or {}).get("done") or {}).get(first, []))
    for day, stops in ((saved.get("outings") or {}).get("done") or {}).items():
        if first <= day and (last is None or day <= last):
            names |= set(stops)
    return sorted(names)


def trip_done_by_day(saved, first, last):
    """A trip's Done ticks by day: {ISO day: hotspots ticked Done that day}.

    A trip day's card is done only by ticks on its own day, so ticking a later outing doesn't tick an earlier day at the
    same hotspots. An older file's trips.done (with no day of its own) counts on every day.
    """
    legacy = set(((saved.get("trips") or {}).get("done") or {}).get(first, []))
    ticked = (saved.get("outings") or {}).get("done") or {}
    found = {}
    day = datetime.date.fromisoformat(first)
    while day.isoformat() <= last:
        names = legacy | set(ticked.get(day.isoformat(), []))
        if names:
            found[day.isoformat()] = sorted(names)
        day += datetime.timedelta(days=1)
    return found


def in_order(saved_stops, stops):
    """The stops of a day done in the order birded: those already saved, then the new ones as posted, each once."""
    return list(dict.fromkeys(list(saved_stops) + list(stops)))


def with_done(saved, day, stops, done, trip_first=None):
    """A copy of the setup with an outing ticked done or not on its day.

    Unticked, its stops also leave an older file's trips.done for the trip that begins on ``trip_first``.
    """
    saved = dict(saved)
    outings = dict(saved.get("outings") or {})
    by_day = dict(outings.get("done") or {})
    if done and stops:
        by_day[day] = in_order(by_day.get(day, []), stops)
        if day in outings.get("not_done", []):  # done after all
            outings["not_done"] = [other for other in outings["not_done"] if other != day]
    else:
        left = [stop for stop in by_day.get(day, []) if stop not in set(stops)] if stops else []
        if left:
            by_day[day] = left
        else:
            by_day.pop(day, None)
        trips = dict(saved.get("trips") or {})
        legacy = dict(trips.get("done") or {})
        if trip_first in legacy:
            names = sorted(set(legacy[trip_first]) - set(stops))
            if names:
                legacy[trip_first] = names
            else:
                legacy.pop(trip_first)
            if legacy:
                trips["done"] = legacy
            else:
                trips.pop("done", None)
            saved["trips"] = trips
    outings["done"] = by_day
    saved["outings"] = outings
    return saved


def rest_days(saved):
    """The rest days on a trip (outings skipped on its cards), which the year plan treats as days at the base."""
    return list((saved.get("outings") or {}).get("rest", []))


def not_done_days(saved):
    """The ISO days of trip outings before today that the birder didn't do."""
    return list((saved.get("outings") or {}).get("not_done", []))


def with_not_done(saved, day, not_done):
    """A copy of the setup with an outing before today marked not done, or back to birded as planned.

    Marking it not done also clears that day's Done ticks.
    """
    saved = (
        with_done(saved, day, list(((saved.get("outings") or {}).get("done") or {}).get(day, [])), False)
        if not_done
        else dict(saved)
    )
    outings = dict(saved.get("outings") or {})
    days = set(outings.get("not_done", []))
    outings["not_done"] = sorted(days | {day} if not_done else days - {day})
    saved["outings"] = outings
    return saved


def user_profile(profile_values):
    """The profile as the planner's UserProfile; raises ValueError with one line saying what to fix."""
    try:
        return UserProfile(profile_values)
    except (TypeError, ValueError) as error:
        raise ValueError(str(error)) from error


def with_planned(saved, today, outings_planned):
    """Remember this week's planned home outings from today on in outings.planned.

    Days before today keep what was last planned for them, so as_of counts each as done once its day has passed.

    Returns:
        (a copy of the setup, whether it changed).
    """
    text = today.isoformat()
    outings = dict(saved.get("outings") or {})
    before = dict(outings.get("planned") or {})
    now = dict((day, stops) for day, stops in before.items() if day < text)
    now.update(
        (str(outing["day"]), list(outing.get("stops") or []))
        for outing in outings_planned
        if str(outing["day"]) >= text and outing.get("stops")
    )
    if now == before:
        return saved, False
    outings["planned"] = now
    return dict(saved, outings=outings), True


def normalized_done(done):
    """The "done_this_week" setting as a list of outings (a plain list of names is one outing)."""
    if len(done) > 0 and isinstance(done[0], str):
        return [done]
    return list(done)
