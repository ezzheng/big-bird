"""The situation: what the birder tells the planner about this week, read and checked.

A situation file (JSON) says where the birder is in the year: the date, the year list (typed in or from eBird's
"Download My Data" CSV), the money left, and the rare-bird alerts they know about. Optional keys:

- "trip_dates": the days of this week's outings, up to the profile's outings_per_week.
- "done_this_week": the hotspots of outings already taken this week.
- "outings_this_week": this week's number of outings, done ones included, when it differs from outings_per_week.
- "trip_hours" and "usual_hours": a longer or shorter day this week. The profile's outing_hours_limit is then the
  longest day's, and the days not chosen and every later week keep usual_hours.

read_situation checks the file (one line saying what to fix, never a traceback), matches the names the birder typed,
works out each alert's belief that the bird is still there on the outing day (report Sec. 2, Eq. 1), and builds the
planning problem (bigbird/planner.py) and its current state. It is separate from bigbird/inputs.py because it needs
the planner, which needs the inputs.
"""

import csv
import datetime
import difflib
import json
import math
import os
import unicodedata

import numpy

from bigbird.alerts import ALERTS_FILE_NAME, Alert, AlertModel, rare_species_names_in_folder
from bigbird.estimated_travel import is_estimate, mark_all_estimated
from bigbird.inputs import (
    MOST_OUTINGS_A_WEEK,
    NUMBER_OF_WEEKS,
    Tables,
    day_number,
    distance_km,
    load_tables,
    read_json,
    remove_species,
    year_and_week,
)
from bigbird.outings import OutingSetup, build_trips_cached, outing_list_file_name, outing_list_fingerprint
from bigbird.planner import BigYearProblem, State

DEFAULT_PROFILE_FILE = "bigbird/demo/profile.json"  # the tool's birder: car, no money limit
DEFAULT_SITUATION_FILE = "bigbird/demo/situation.json"  # this week: the date, the year list, money, alerts

# The tool plans on every year of data (2016-2025). The experiments plan on 2016-2024 and test on 2025.
DEFAULT_TABLES = "data/tables/bay_area_2016_2025"


# An alert given by coordinates within this distance of a hotspot is treated as at that hotspot: 1 km is a short walk,
# so one outing gets both the rarity and the hotspot's ordinary species.
SAME_TRIP_KM = 1.0


def four_letter_code(name):
    """The bird-banding 4-letter code of a common name ("Black-bellied Plover" is BBPL).

    One word gives its first 4 letters; two words 2 + 2; three words 1 + 1 + 2; four or more the first letter of the
    first 4. Hyphens split words. Some codes are shared by several species; match_names does not use those.
    """
    words = [word for word in name.replace("-", " ").replace("'", "").split() if word != ""]
    if len(words) == 1:
        code = words[0][:4]
    elif len(words) == 2:
        code = words[0][:2] + words[1][:2]
    elif len(words) == 3:
        code = words[0][:1] + words[1][:1] + words[2][:2]
    else:
        code = "".join(word[:1] for word in words[:4])
    return code.upper()


def match_names(typed, known, aliases=None, use_codes=False):
    """Matches typed names to known names, ignoring case.

    Args:
        typed: the strings typed.
        known: species or hotspot names.
        aliases: optional {alias: known name}, e.g. locality ids.
        use_codes: also accept 4-letter codes (for species).

    Returns:
        (matched known names in typed order, [(typed, suggestions)] for the rest). Every typed name is matched or listed.
    """
    by_lower = {}
    for name in known:
        by_lower[name.lower()] = name
    if aliases is not None:
        for alias, name in aliases.items():
            by_lower.setdefault(alias.lower(), name)
    codes = {}
    if use_codes:
        for name in known:
            codes.setdefault(four_letter_code(name), []).append(name)
    matched = []
    unmatched = []
    for text in typed:
        key = text.strip().lower()
        if key == "":
            continue
        if key in by_lower:
            matched.append(by_lower[key])
            continue
        if " (" in key and key.split(" (")[0] in by_lower:  # "Dark-eyed Junco (Oregon)"
            matched.append(by_lower[key.split(" (")[0]])
            continue
        if use_codes and len(key) == 4 and key.isalpha() and len(codes.get(key.upper(), [])) == 1:
            matched.append(codes[key.upper()][0])
            continue
        suggestions = difflib.get_close_matches(key, list(by_lower), n=3, cutoff=0.6)
        if use_codes and len(codes.get(key.upper(), [])) > 1:
            suggestions = codes[key.upper()][:3]
        unmatched.append(
            (
                text.strip(),
                [by_lower[suggestion] if suggestion in by_lower else suggestion for suggestion in suggestions],
            )
        )
    return matched, unmatched


def simple_words(text):
    """The words of a name for forgiving search, in lower case without accents or punctuation.

    "Anna's Hummingbird" gives ["annas", "hummingbird"].
    """
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    text = text.replace("'", "")
    cleaned = "".join(character if character.isalnum() else " " for character in text)
    return cleaned.split()


def within_one_mistake(a, b):
    """Whether two words are at most one typing mistake apart (Damerau-Levenshtein distance at most 1)."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        different = [i for i in range(len(a)) if a[i] != b[i]]
        if len(different) == 1:
            return True  # one wrong letter
        return (
            len(different) == 2
            and different[1] == different[0] + 1
            and a[different[0]] == b[different[1]]
            and a[different[1]] == b[different[0]]
        )  # a swap
    shorter, longer = (a, b) if len(a) < len(b) else (b, a)
    for i in range(len(longer)):
        if longer[:i] + longer[i + 1 :] == shorter:
            return True  # one letter more or less
    return False


def word_matches(typed, word):
    """Whether a typed word starts the word, or from 4 letters on is one mistake from the word or its start."""
    if word.startswith(typed):
        return True
    return len(typed) >= 4 and (within_one_mistake(typed, word) or within_one_mistake(typed, word[: len(typed)]))


def find_names(query, names, use_codes=False):
    """The names that match what the birder typed, in the names' own order.

    Case, punctuation and word order do not matter; every typed word must match a word of the name (word_matches).
    With use_codes a 4-letter banding code matches its species ("NOPI" for Northern Pintail). The website's live
    filter (bigbird/website/app.py /find) uses this.
    """
    typed_words = simple_words(query)
    if len(typed_words) == 0:
        return list(names)
    code = query.strip().upper() if use_codes and len(query.strip()) == 4 and query.strip().isalpha() else None
    found = []
    for name in names:
        name_words = simple_words(name)
        if code is not None and four_letter_code(name) == code:
            found.append(name)
        elif all(any(word_matches(typed, word) for word in name_words) for typed in typed_words):
            found.append(name)
    return found


def hotspots_nearest_first(hotspots, latitude, longitude):
    """[(hotspot row, straight-line km)], nearest first."""
    measured = [
        (hotspot, distance_km(latitude, longitude, float(hotspot["latitude"]), float(hotspot["longitude"])))
        for hotspot in hotspots
    ]
    return sorted(measured, key=lambda pair: pair[1])


def match_hotspot_names(typed, hotspots):
    """Matches typed hotspot names or eBird locality ids to the tables' hotspots.

    Returns:
        (hotspot indices in typed order, [(typed, suggestions)]), as match_names.
    """
    names = [hotspot["name"] for hotspot in hotspots]
    aliases = {}
    for hotspot in hotspots:
        # a stop that pools several eBird hotspots is found by any member's name or id
        for member_id, member_name in zip(hotspot.get("members", []), hotspot.get("member_names", [])):
            aliases.setdefault(member_id, hotspot["name"])
            if member_name != hotspot["name"]:
                aliases.setdefault(member_name, hotspot["name"])
        aliases[hotspot["locality_id"]] = hotspot["name"]
    matched, unmatched = match_names(typed, names, aliases)
    return [names.index(name) for name in matched], unmatched


def unmatched_as_data(unmatched):
    """Unmatched names as data for the screens: [{"typed": "Blak Phoebe", "suggestions": ["Black Phoebe"]}]."""
    return [{"typed": text, "suggestions": list(suggestions)} for text, suggestions in unmatched]


def unmatched_text(unmatched):
    """Unmatched names for an error message: "'Blak Phoebe' (did you mean Black Phoebe?)"."""
    parts = []
    for text, suggestions in unmatched:
        if len(suggestions) > 0:
            parts.append("'{}' (did you mean {}?)".format(text, " or ".join(suggestions)))
        else:
            parts.append("'{}'".format(text))
    return ", ".join(parts)


def species_from_ebird_data_file(filename, date):
    """The species on this year's list from eBird's "Download My Data" CSV, from Jan 1 through date.

    Returns:
        (set of names, the newest sighting date kept or None).
    """
    species = set()
    newest = None
    with open(filename, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            observation_date = datetime.date.fromisoformat(row["Date"])
            if observation_date.year == date.year and observation_date <= date:
                species.add(row["Common Name"].strip())
                if newest is None or observation_date > newest:
                    newest = observation_date
    return species, newest


def is_one_species(name):
    """Whether an eBird entry is one species: "gull sp.", "Western/Clark's Grebe" and hybrids are not."""
    return not (" sp." in name or "/" in name or " x " in name or name.endswith(" sp"))


def short_date(day):
    """A day number as "Mon Nov 10", for error messages (the screens use bigbird/wording/)."""
    date = datetime.date.fromordinal(day)
    return "{} {} {}".format(date.strftime("%a"), date.strftime("%b"), date.day)


def nearest_hotspot(hotspots, latitude, longitude):
    """The index of the nearest hotspot if it is within SAME_TRIP_KM, else None.

    Used for an alert's place and for Today's "Somewhere else".
    """
    nearest = None
    nearest_distance = None
    for index in range(len(hotspots)):
        distance = distance_km(
            latitude, longitude, float(hotspots[index]["latitude"]), float(hotspots[index]["longitude"])
        )
        if nearest_distance is None or distance < nearest_distance:
            nearest = index
            nearest_distance = distance
    if nearest_distance is not None and nearest_distance <= SAME_TRIP_KM:
        return nearest
    return None


def add_alert_locations(tables, alert_inputs):
    """Gives every alert a hotspot in the tables.

    An alert at a hotspot, or given by coordinates within SAME_TRIP_KM of one, uses that hotspot. An alert anywhere
    else gets a new hotspot with detection probability 0 for every ordinary species.

    Returns:
        (tables with any new hotspots added, the hotspot index of each alert).
    """
    hotspots = list(tables.hotspots)
    probabilities = tables.probabilities
    checklist_counts = tables.checklist_counts

    index_of_location = {}
    for index in range(len(hotspots)):
        index_of_location[hotspots[index]["locality_id"].lower()] = index
        index_of_location[hotspots[index]["name"].lower()] = index

    hotspot_of_alert = []
    for alert_input in alert_inputs:
        if "location" in alert_input:
            key = alert_input["location"].lower()
            if key not in index_of_location:
                raise ValueError(
                    "alert location '{}' is not a hotspot in the tables; give "
                    "location_name, latitude, and longitude instead".format(alert_input["location"])
                )
            hotspot_of_alert.append(index_of_location[key])
            continue

        # the tables' hotspots only, not other alerts' places
        near = nearest_hotspot(tables.hotspots, float(alert_input["latitude"]), float(alert_input["longitude"]))
        if near is not None:
            hotspot_of_alert.append(near)
            continue

        key = alert_input["location_name"].lower()
        if key not in index_of_location:
            index_of_location[key] = len(hotspots)
            hotspots.append(
                {
                    "locality_id": "ALERT{}".format(len(hotspots)),
                    "name": alert_input["location_name"],
                    "county": "",
                    "latitude": float(alert_input["latitude"]),
                    "longitude": float(alert_input["longitude"]),
                    "number_of_checklists": 0,
                }
            )
            # one more hotspot row: nothing ordinary is expected there
            probabilities = numpy.concatenate([probabilities, numpy.zeros((1,) + probabilities.shape[1:])])
            checklist_counts = numpy.concatenate([checklist_counts, numpy.zeros((1, NUMBER_OF_WEEKS))])
        hotspot_of_alert.append(index_of_location[key])

    new_tables = Tables(probabilities, checklist_counts, hotspots, tables.species, tables.metadata)
    return new_tables, hotspot_of_alert


def make_alert_model(alert_settings, tables, alert_inputs):
    """The alert model, with every species the birder has an alert for, and notes as outcome codes.

    A species not in alerts.json is added as a rare species with 0 arrivals a year. A species that is in the tables
    becomes rare too, so that the plan counts it only through the alert, never twice (BigYearProblem); a note says
    so.
    """
    alert_settings = dict(alert_settings)
    alert_settings["rare_species"] = list(alert_settings["rare_species"])
    known_rare_species = set(rare_species["common_name"] for rare_species in alert_settings["rare_species"])
    table_species = set(tables.species_names())
    notes = []
    for alert_input in alert_inputs:
        name = alert_input["species"]
        if name not in known_rare_species:
            alert_settings["rare_species"].append({"common_name": name, "arrivals_per_year": 0.0})
            known_rare_species.add(name)
            if name in table_species:
                notes.append({"code": "alert_species_in_tables", "species": name})
    return AlertModel(alert_settings, tables), notes


# The keys a situation file and each of its alerts may have.
SITUATION_KEYS = [
    "_about",
    "date",
    "trip_date",
    "trip_dates",
    "trip_hours",
    "usual_hours",
    "done_this_week",
    "outings_this_week",
    "budget_remaining_dollars",
    "species_seen",
    "ebird_data_file",
    "year_list_updated",
    "alerts",
    "days_away",
    "species_elsewhere",
]


# Days ahead for which the screens give a rare bird's chance of still being there (the chase card's row, --day).
DAYS_AHEAD = 7


ALERT_KEYS = [
    "species",
    "location",
    "location_name",
    "latitude",
    "longitude",
    "first_reported",
    "last_reported",
    "missed_on",
    "confirmed",
    "photo",
    "checklists",
]


def parse_date(text, where):
    """A date from the situation file, or a ValueError that says what to fix."""
    try:
        return datetime.date.fromisoformat(str(text))
    except ValueError:
        raise ValueError("{} must be a date like 2026-11-14, not '{}'".format(where, text)) from None


def check_situation(situation):
    """Checks a situation before it is used; each mistake raises a ValueError saying what to fix."""
    if not isinstance(situation, dict):
        raise ValueError("the situation file must be one JSON object {...}")
    for key in situation:
        if key not in SITUATION_KEYS:
            raise ValueError(
                "unknown key '{}' in the situation file; allowed: {}".format(key, ", ".join(SITUATION_KEYS))
            )
    if "date" not in situation:
        raise ValueError('the situation file needs a "date", e.g. "date": "2026-11-14"')
    for key in ["date", "trip_date", "year_list_updated"]:
        if key in situation:
            parse_date(situation[key], '"{}"'.format(key))
    if "trip_date" in situation and "trip_dates" in situation:
        raise ValueError('give "trip_dates" (a list) or "trip_date" (one date), not both')
    trip_dates = situation.get("trip_dates", [])
    if not isinstance(trip_dates, list):
        raise ValueError('"trip_dates" must be a list of dates, e.g. ["2026-11-17", "2026-11-21"]')
    for text in trip_dates:
        parse_date(text, '"trip_dates"')
    trip_hours = situation.get("trip_hours", [])
    if (
        not isinstance(trip_hours, list)
        or len(trip_hours) > len(trip_dates)
        or not all(
            not isinstance(hours, bool) and isinstance(hours, (int, float)) and hours > 0 for hours in trip_hours
        )
    ):
        raise ValueError('"trip_hours" must be a list of hours above 0, one for each of "trip_dates", e.g. [8, 3]')
    usual = situation.get("usual_hours")
    if usual is not None and (isinstance(usual, bool) or not isinstance(usual, (int, float)) or usual <= 0):
        raise ValueError('"usual_hours" must be hours above 0, e.g. 8')
    days_away = situation.get("days_away", [])
    if not isinstance(days_away, list):
        raise ValueError('"days_away" must be a list of dates, e.g. ["2026-11-20", "2026-11-21"]')
    for text in days_away:
        parse_date(text, '"days_away"')
    if "outings_this_week" in situation and situation["outings_this_week"] not in range(1, MOST_OUTINGS_A_WEEK + 1):
        raise ValueError(
            '"outings_this_week" must be 1 to {}, not {}'.format(
                MOST_OUTINGS_A_WEEK, json.dumps(situation["outings_this_week"])
            )
        )
    done = situation.get("done_this_week", [])
    if not isinstance(done, list) or not (
        all(isinstance(name, str) for name in done)
        or all(isinstance(outing, list) and all(isinstance(name, str) for name in outing) for outing in done)
    ):
        raise ValueError(
            '"done_this_week" must be a list of hotspot names (one outing), e.g. ["Coyote Hills RP"], '
            "or a list of such lists (one per outing)"
        )
    money = situation.get("budget_remaining_dollars")
    if money is not None and (isinstance(money, bool) or not isinstance(money, (int, float)) or money < 0):
        raise ValueError('"budget_remaining_dollars" must be a number of dollars, 0 or more (or leave it out)')
    species_seen = situation.get("species_seen", [])
    if not isinstance(species_seen, list) or not all(isinstance(name, str) for name in species_seen):
        raise ValueError('"species_seen" must be a list of names, e.g. ["Black Phoebe", "Mallard"]')
    if not isinstance(situation.get("alerts", []), list):
        raise ValueError('"alerts" must be a list of alerts, [{...}, ...] (or leave it out)')
    if "ebird_data_file" in situation and not os.path.exists(situation["ebird_data_file"]):
        raise ValueError("ebird_data_file '{}' not found".format(situation["ebird_data_file"]))
    for number, alert in enumerate(situation.get("alerts", [])):
        where = "alert {} ({})".format(
            number + 1, alert.get("species", "no species") if isinstance(alert, dict) else alert
        )
        if not isinstance(alert, dict):
            raise ValueError("{}: each alert must be a JSON object {{...}}".format(where))
        for key in alert:
            if key not in ALERT_KEYS:
                raise ValueError("{}: unknown key '{}'; allowed: {}".format(where, key, ", ".join(ALERT_KEYS)))
        for key in ["species", "first_reported"]:
            if key not in alert:
                raise ValueError('{}: needs "{}"'.format(where, key))
        if "location" not in alert and not all(key in alert for key in ["location_name", "latitude", "longitude"]):
            raise ValueError(
                '{}: needs "location" (a hotspot) or "location_name", "latitude" and ' '"longitude"'.format(where)
            )
        for key in ["first_reported", "last_reported"]:
            if key in alert:
                parse_date(alert[key], '{}: "{}"'.format(where, key))
        for missed in alert.get("missed_on", []):
            parse_date(missed, '{}: "missed_on"'.format(where))


def match_alert_species(alert_inputs, tables, alert_settings, elsewhere=()):
    """The alerts with their species matched like the year list to the tables and alerts.json.

    A name that matches nothing is kept as a new rarity, with a note and suggestions in case it is a typo. A name in
    elsewhere (the situation's "species_elsewhere") is a real species these tables lack, and its note says so.

    Returns:
        (alerts with matched names, notes as outcome codes).
    """
    known = tables.species_names() + [rare["common_name"] for rare in alert_settings["rare_species"]]
    matched_alerts = []
    notes = []
    for alert_input in alert_inputs:
        names, unmatched = match_names([alert_input["species"]], known, use_codes=True)
        alert_input = dict(alert_input)
        if len(names) == 1:
            alert_input["species"] = names[0]
        elif alert_input["species"] in set(elsewhere):
            notes.append({"code": "alert_species_elsewhere", "species": alert_input["species"]})
        else:
            notes.append({"code": "alert_species_unknown", "names": unmatched_as_data(unmatched)})
        matched_alerts.append(alert_input)
    return matched_alerts, notes


def last_day_of_week(year, week):
    """The day number of a planner week's last day; the last week (51) runs to Dec 31 (inputs.year_and_week)."""
    if week == NUMBER_OF_WEEKS - 1:
        return datetime.date(year, 12, 31).toordinal()
    return first_day_of_week(year, week) + 6


def first_day_of_week(year, week):
    """The day number of a planner week's first day, Jan 1 + 7 x week."""
    return datetime.date(year, 1, 1).toordinal() + 7 * week


def week_boundary_line(date, week, outings_per_week):
    """Where this planner week ends, for the weekly and chase screens, or None.

    Planner weeks are 7-day blocks from Jan 1, so a week can end in the middle of a weekend. When fewer days are left
    (today included) than outings_per_week + 2, the screens say where it ends, from
    {"week": 45, "last_day": "2025-11-11", "next_day": "2025-11-12"} (wording.outcomes week_boundary).
    """
    last = last_day_of_week(date.year, week)
    days_left = last - date.toordinal() + 1
    if days_left >= outings_per_week + 2:
        return None
    return {"week": week + 1, "last_day": iso_day(last), "next_day": iso_day(last + 1)}


def iso_day(day):
    return datetime.date.fromordinal(int(day)).isoformat()


def done_this_week_of(situation, tables):
    """The outings already taken this week, from "done_this_week".

    A list of hotspot names or locality ids is one outing; a list of such lists is one outing each. A name that
    matches no hotspot raises a ValueError naming it.

    Returns:
        (number of outings done, hotspot indices of all of them).
    """
    done = situation.get("done_this_week", [])
    if len(done) == 0:
        return 0, ()
    outings = done if isinstance(done[0], list) else [done]
    hotspots = []
    for outing in outings:
        matched, unmatched = match_hotspot_names(outing, tables.hotspots)
        if len(unmatched) > 0:
            raise ValueError('"done_this_week": not a hotspot in the tables: {}'.format(unmatched_text(unmatched)))
        hotspots.extend(matched)
    return len(outings), tuple(hotspots)


def trip_days_of(situation, date, week, outings_left, outings_done=0, hours_limit=None):
    """The days of this week's outings still to come, with which are defaults and each day's hour limit.

    "trip_dates" (or the one-date "trip_date") gives them; each must be on or after the date and in the same planner
    week. With no day given and no outing done yet, the first outing is on the date itself; the other missing days
    are filled from the week's last day back. For example, Mon Nov 10, 2025 (the week of Nov 5-11) with 2 outings and
    no trip_dates gives Mon Nov 10 and Tue Nov 11 (default).

    Args:
        outings_left: this week's number of outings (outings_this_week_of) minus the outings done.
        hours_limit: the profile's outing_hours_limit. "trip_hours" gives each chosen day's limit, at most this;
            a day not chosen gets "usual_hours", else this.

    Returns:
        (sorted day numbers, whether each is a default, each day's hour limit).
    """
    if "trip_date" in situation:
        given = [situation["trip_date"]]
    else:
        given = list(situation.get("trip_dates", []))
    if len(given) > outings_left:
        raise ValueError(
            "{} trip date{} but only {} outing{} left this week (outings_per_week in the profile, "
            "minus done_this_week)".format(
                len(given), "" if len(given) == 1 else "s", outings_left, "" if outings_left == 1 else "s"
            )
        )
    today = date.toordinal()
    away = set(situation.get("days_away", []))  # the year plan's days on a trip this week
    key = "trip_date" if "trip_date" in situation else "trip_dates"
    days = []
    defaulted = []
    hours = []
    for number, text in enumerate(given):
        limit = (
            situation.get("trip_hours", [])[number] if number < len(situation.get("trip_hours", [])) else hours_limit
        )
        if limit is not None and hours_limit is not None and limit > hours_limit + 1e-9:
            raise ValueError(
                '"trip_hours" {:g} is more than the profile\'s outing_hours_limit {:g}'.format(limit, hours_limit)
            )
        hours.append(limit)
        day = day_number(text)
        if year_and_week(text) != (date.year, week):
            raise ValueError(
                "{} must be within this week, {} to {}, not {}".format(
                    key,
                    short_date(first_day_of_week(date.year, week)),
                    short_date(last_day_of_week(date.year, week)),
                    text,
                )
            )
        if day < today:
            raise ValueError("{} must be on or after date ({}), not {}".format(key, short_date(today), text))
        if text in away:
            raise ValueError("{} {} is a day of your trip (days_away), not a day at home".format(key, text))
        days.append(day)
        defaulted.append(False)
    # The days not chosen: today for the week's first outing, then from the week's last day back, never before today.
    # A day on a trip is skipped; with no day at home left, there are no more defaults.
    home = [day for day in range(today, last_day_of_week(date.year, week) + 1) if iso_day(day) not in away]
    later = 0
    while len(days) < outings_left:
        on_the_date = len(given) == 0 and len(days) == 0 and outings_done == 0 and today in home
        if on_the_date:
            days.append(today)
        elif away:
            free = [day for day in home if day not in days]
            if not free:
                break
            days.append(free[-1])
        else:
            day = max(last_day_of_week(date.year, week) - later, today)
            later += 1
            days.append(day)
        defaulted.append(not on_the_date)
        hours.append(situation.get("usual_hours", hours_limit))  # a day not chosen has the usual hours
    order = sorted(range(len(days)), key=lambda number: days[number])
    return (
        [days[number] for number in order],
        [defaulted[number] for number in order],
        [hours[number] for number in order],
    )


def planning_tables(tables_folder, alert_inputs):
    """The tables the planner uses.

    Rare species are found only through alerts, so they are taken out of the detection table.

    Returns:
        (all the tables, the tables without rare species and with a hotspot for each alert away from the tables'
        hotspots, the hotspot of each alert, the number of the tables' own hotspots).
    """
    all_tables = load_tables(tables_folder)
    tables = remove_species(all_tables, rare_species_names_in_folder(tables_folder))
    number_of_our_hotspots = tables.number_of_hotspots()
    tables, hotspot_of_alert = add_alert_locations(tables, alert_inputs)
    return all_tables, tables, hotspot_of_alert, number_of_our_hotspots


def outing_list_ready(tables_folder, profile, situation):
    """Whether the outing list for this profile and situation is saved.

    A screen then takes about half a second; otherwise the first one builds the list in 4-11 s, and the website shows
    a "Planning your week" page meanwhile.
    """
    check_situation(situation)
    if not os.path.exists(os.path.join(tables_folder, "detection_probabilities.npy")):
        return True  # no tables: the screen itself says so
    tables = planning_tables(tables_folder, situation.get("alerts", []))[1]
    return os.path.exists(os.path.join(tables_folder, outing_list_file_name(outing_list_fingerprint(tables, profile))))


def outings_this_week_of(situation, profile):
    """This week's number of outings, done ones included: "outings_this_week", else the profile's outings_per_week."""
    return situation.get("outings_this_week", profile.outings_per_week)


def this_weeks_outings(situation, tables, profile):
    """This week's outings from the situation.

    Returns:
        (outings done, their hotspots, the days of the rest, which of those days are defaults, each day's hour limit).
    """
    date = datetime.date.fromisoformat(situation["date"])
    _, week = year_and_week(situation["date"])
    outings_done, hotspots_done = done_this_week_of(situation, tables)
    allowed = outings_this_week_of(situation, profile)
    if outings_done > allowed:
        raise ValueError(
            '"done_this_week" has {} outings, but this week allows {} (outings_per_week, or '
            "outings_this_week)".format(outings_done, allowed)
        )
    trip_days, trip_days_defaulted, trip_hours = trip_days_of(
        situation, date, week, allowed - outings_done, outings_done, profile.outing_hours_limit
    )
    return outings_done, hotspots_done, trip_days, trip_days_defaulted, trip_hours


def outing_setup(tables, profile):
    """The OutingSetup for a screen that needs the legs (Today's re-plan, a chase card).

    Every leg is marked estimated when the road times are the estimated drive, as read_situation marks the outings.
    """
    setup = OutingSetup(tables, profile)
    if is_estimate(profile.travel_folder):
        mark_all_estimated(setup.legs)
    return setup


def check_situation_with_tables(tables_folder, profile, situation):
    """Checks a situation against the tables without planning (the website's My setup, before saving)."""
    check_situation(situation)
    tables = planning_tables(tables_folder, situation.get("alerts", []))[1]
    this_weeks_outings(situation, tables, profile)


def read_situation(tables_folder, profile, situation, use_saved_outings=True):
    """Reads everything and builds the planning problem and the current state.

    Args:
        use_saved_outings: reuse the outing list saved in the tables folder while its inputs are unchanged
            (outings.build_trips_cached); False builds it fresh.

    Returns:
        A dict with the problem, the state, and what to tell the birder about the inputs.
    """
    check_situation(situation)
    if not os.path.exists(os.path.join(tables_folder, "detection_probabilities.npy")):
        raise ValueError(
            "no tables in '{}': build them with python -m pipeline.build_tables (README.md, Data)".format(tables_folder)
        )
    date = datetime.date.fromisoformat(situation["date"])
    _, week = year_and_week(situation["date"])
    today = day_number(situation["date"])
    alert_inputs = situation.get("alerts", [])

    all_tables, tables, hotspot_of_alert, number_of_our_hotspots = planning_tables(tables_folder, alert_inputs)

    alerts_file = os.path.join(tables_folder, ALERTS_FILE_NAME)
    alert_model = None
    notes = []
    if os.path.exists(alerts_file):
        alert_settings = read_json(alerts_file)
        alert_inputs, notes = match_alert_species(
            alert_inputs, tables, alert_settings, situation.get("species_elsewhere", ())
        )
        alert_model, more_notes = make_alert_model(alert_settings, tables, alert_inputs)
        notes = notes + more_notes
    elif len(alert_inputs) > 0:
        raise ValueError(
            "{} not found: without an alert model the planner cannot judge how long " "rarities stay".format(
                alerts_file
            )
        )
    problem = BigYearProblem(
        tables,
        profile,
        alert_model,
        outing_list=build_trips_cached(tables, profile, tables_folder) if use_saved_outings else None,
    )
    # A day longer than the usual hours: the profile's limit is that day's, so the outing list has outings that long,
    # and "usual_hours" keeps later weeks at the usual hours (planner.build_greedy_plan).
    usual = situation.get("usual_hours")
    problem.later_hours_limit = (
        float(usual)
        if usual is not None and profile.outing_hours_limit is not None and usual < profile.outing_hours_limit - 1e-9
        else None
    )
    # With the estimated drive (bigbird/estimated_travel.py) every outing's times are estimates, so the cards say
    # "estimated" and the footer credits no road-time service.
    if is_estimate(profile.travel_folder):
        for trip in problem.trips:
            trip.estimated = True

    # The alerts are judged on the first outing day still to come, or on the date when every outing is done.
    outings_done, hotspots_done, trip_days, trip_days_defaulted, trip_hours = this_weeks_outings(
        situation, tables, profile
    )
    trip_day = trip_days[0] if len(trip_days) > 0 else today

    species_index_of_name = {}
    for index in range(problem.number_of_species):
        species_index_of_name[problem.species_names[index]] = index
    # The year list. Every name that does not match is listed with suggestions, never dropped.
    names_seen = set(situation.get("species_seen", []))
    year_list_updated = None
    if "ebird_data_file" in situation:
        names_from_file, year_list_updated = species_from_ebird_data_file(situation["ebird_data_file"], date)
        names_seen |= names_from_file
    if "year_list_updated" in situation:
        year_list_updated = datetime.date.fromisoformat(situation["year_list_updated"])
    not_one_species = sorted(name for name in names_seen if not is_one_species(name))
    matched, unmatched = match_names(
        sorted(name for name in names_seen if is_one_species(name)), problem.species_names, use_codes=True
    )
    # "species_elsewhere" are real species these tables lack (from the continental model): a bird seen far from this
    # area stays on the year list, counted, and is not called unmatched.
    elsewhere = set(situation.get("species_elsewhere", []))
    seen_elsewhere = sorted(typed for typed, suggestions in unmatched if typed in elsewhere)
    unmatched = [(typed, suggestions) for typed, suggestions in unmatched if typed not in elsewhere]
    species_seen = numpy.zeros(problem.number_of_species, dtype=bool)
    for name in matched:
        species_seen[species_index_of_name[name]] = True

    # The alerts, each with its belief that the bird is still there.
    alerts = []
    alert_descriptions = []
    for number in range(len(alert_inputs)):
        alert_input = alert_inputs[number]
        species = species_index_of_name[alert_input["species"]]
        hotspot = hotspot_of_alert[number]
        description = {
            "species": alert_input["species"],
            "location": tables.hotspots[hotspot]["name"],
            "by_coordinates": "location" not in alert_input and hotspot >= number_of_our_hotspots,
        }
        for key in ["confirmed", "photo", "checklists"]:
            if key in alert_input:
                description[key] = alert_input[key]
        if "location_name" in alert_input and alert_input["location_name"] != tables.hotspots[hotspot]["name"]:
            description["location"] = alert_input["location_name"]
            description["near"] = tables.hotspots[hotspot]["name"]  # within SAME_TRIP_KM: one trip
        if species_seen[species]:
            description["on_list"] = True  # already on the year list: nothing to chase
            alert_descriptions.append(description)
            continue

        # Eq. 1 on the outing day. Every day up to yesterday (or the last report, if that is today) is observed, and days
        # after the last report are silent. A bird reported on the outing day itself is there that day.
        first_day = day_number(alert_input["first_reported"])
        last_day = day_number(alert_input.get("last_reported", alert_input["first_reported"]))
        if not first_day <= last_day <= today:
            raise ValueError(
                "alert for {}: expected first_reported <= last_reported <= date".format(alert_input["species"])
            )
        last_observed_day = max(last_day, today - 1)
        missed_days = [day_number(missed_date) for missed_date in alert_input.get("missed_on", [])]
        belief = alert_model.belief_on_trip_day(first_day, last_day, trip_day, last_observed_day, missed_days)
        description["reported_on_trip_day"] = last_day == trip_day
        description["belief"] = belief
        alerts.append(Alert(None, species, hotspot, belief))
        description["hotspot"] = hotspot
        description["first_reported"] = iso_day(first_day)
        description["last_reported"] = iso_day(last_day)
        description["probability_there"] = float(belief.sum())
        description["probability_there_a_week_later"] = float((belief * alert_model.weekly_stay_probabilities).sum())
        description["belief_day"] = trip_day
        # [(day, chance)] from today to DAYS_AHEAD days ahead, with no new reports; the day of a report counts as present
        description["probability_there_by_day"] = []
        for day in range(today, today + DAYS_AHEAD + 1):
            if day == last_day:
                chance = 1.0
            else:
                chance = float(
                    alert_model.belief_on_trip_day(first_day, last_day, day, last_observed_day, missed_days).sum()
                )
            description["probability_there_by_day"].append((day, chance))
        alert_descriptions.append(description)

    # Money left: the situation's number, else the profile's budget. A profile with no money limit has an infinite
    # budget, and a number in the situation is then ignored with a note.
    budget = situation.get("budget_remaining_dollars", profile.annual_budget_dollars)
    if profile.annual_budget_dollars is None:
        if budget is not None:
            notes.append({"code": "money_not_used", "dollars": float(budget)})
        budget = None
    budget = math.inf if budget is None else float(budget)
    # a day made shorter than the usual hours limits this week's outings (None: every day has the usual hours)
    hours_limits = None
    if any(hours is not None and hours != profile.outing_hours_limit for hours in trip_hours):
        hours_limits = [hours if hours is not None else math.inf for hours in trip_hours]
    state = State(
        week,
        budget,
        species_seen,
        tuple(alerts),
        outings_done,
        hotspots_done,
        hours_limits,
        situation.get("outings_this_week"),
    )
    return {
        "date": date,
        "trip_days": trip_days,
        "trip_days_defaulted": trip_days_defaulted,
        "trip_hours": trip_hours,  # each of those days' hour limit (the usual outing_hours_limit unless shortened)
        "trip_day": trip_day,  # the first day of this week's outings still to come (or the date)
        "week_boundary": week_boundary_line(date, week, outings_this_week_of(situation, profile)),
        "problem": problem,
        "state": state,
        "tables": tables,
        "metadata": tables.metadata,
        "unmatched_names": unmatched,
        "seen_elsewhere": seen_elsewhere,  # on the year list, real species these tables lack (counted, not planned for)
        "not_one_species": not_one_species,
        "year_list_updated": year_list_updated,
        "alert_descriptions": alert_descriptions,
        "notes": notes,
        "rarity": read_rarity(tables_folder),
        # every species of the region in the tables' (taxonomic) order, rare ones included, with its scientific name
        "scientific_names": dict(
            (species["common_name"], species["scientific_name"]) for species in all_tables.species
        ),
        "all_species": all_tables.species_names(),
    }


def read_rarity(tables_folder):
    """{species name: rare birds per year at the tables' hotspots}, from species_rarity.csv."""
    rarity = {}
    filename = os.path.join(tables_folder, "species_rarity.csv")
    if not os.path.exists(filename):
        return rarity
    with open(filename, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row["rare"] == "yes" and row["rare_birds_per_year_at_our_hotspots"] != "":
                rarity[row["common_name"]] = float(row["rare_birds_per_year_at_our_hotspots"])
    return rarity
