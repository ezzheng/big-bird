"""Detection probability tables for one region (the Bay Area) from the eBird Basic Dataset (Sec. 3.1, 3.3).

For every hotspot h, week w and species s this estimates

    p(detect s | one visit to h in week w)
        = (complete checklists at h in week w that report s) / (all complete checklists at h in week w),

pooled over neighbouring weeks and shrunk toward the region's rate by a Beta prior. Only complete checklists are
used (the birder reported every species they identified), because only then does a missing species mean "looked,
but did not detect it".

The same pass decides which species are rare: a species is rare if at least half of its accepted records in the
region were flagged for review by eBird's filters (column REVIEWED). eBird's local reviewers set those filters per
county and season, so a species flagged nearly every time is one they consider unusual here. Rare species are found
only through alerts, so for them this measures how many birds turn up per year at our hotspots, where, in which
weeks, and how long each one is still reported after its first report: the alert model (alerts.json).

An EBD download comes as two tab-separated files (plain .txt, .txt.gz, or a .zip holding the .txt):
    the observations file (ebd_..._relXXX.txt):      one line per (checklist, species)
    the sampling event file (ebd_..._sampling.txt):  one line per checklist, including checklists on which
                                                     nothing was seen

Usage:
    python -m pipeline.build_tables <ebd_file> <sampling_file> <output_folder> [options]

Examples:
    python -m pipeline.build_tables data/raw/ebd_US-CA_....txt data/raw/ebd_US-CA_..._sampling.txt \
        data/tables/bay_area_2016_2024 --first-year 2016 --last-year 2024
    # a held-out test year with the same hotspots, so the two tables can be compared:
    python -m pipeline.build_tables <ebd_file> <sampling_file> data/tables/bay_area_2025 \
        --first-year 2025 --last-year 2025 --hotspots-from data/tables/bay_area_2016_2024/hotspots.csv
    # only the checklists at our hotspots, for the real-data replay (no tables):
    python -m pipeline.build_tables <ebd_file> <sampling_file> data/checklists/bay_area_2016_2025 --checklists-only \
        --first-year 2016 --last-year 2025 --hotspots-from data/tables/bay_area_2016_2024/hotspots.csv

Output: a tables folder (see bigbird/inputs.py for the files it contains), including
    species_rarity.csv      every species recorded in the region: how many records, how many were flagged,
                            whether it is rare, and (if rare) birds per year at our hotspots
    alerts.json             the alert model: the rare species with their measured arrival rates, where and when
                            rarities turn up, the measured stay types and re-report rate, and the assumed
                            detection probability (bigbird/alerts.py)
    rare_bird_stays.csv     one row per rare bird (for each definition of "one bird"): where, first and last
                            report, the nights with reports, censored or not
    stay_measurements.json  how long rare birds were still reported, for several definitions of "one bird",
                            with the fitted stay types (see measure_stays)
"""

import argparse
import array
import datetime
import math
import os
import time

import numpy

from bigbird.alerts import ALERTS_FILE_NAME, assumed_alert_behavior
from bigbird.inputs import (
    NUMBER_OF_WEEKS,
    Tables,
    day_number,
    distance_km,
    read_csv_rows,
    save_tables,
    write_csv_rows,
    write_json,
    year_and_week,
)
from pipeline.files import open_text_file, run_record

# Named groups of eBird county codes. --counties accepts one of these names, "all", or a
# comma-separated list of codes such as US-CA-085,US-CA-081.
COUNTY_GROUPS = {
    "bay_area": [
        "US-CA-001",  # Alameda
        "US-CA-013",  # Contra Costa
        "US-CA-041",  # Marin
        "US-CA-055",  # Napa
        "US-CA-075",  # San Francisco
        "US-CA-081",  # San Mateo
        "US-CA-085",  # Santa Clara
        "US-CA-087",  # Santa Cruz
        "US-CA-095",  # Solano
        "US-CA-097",  # Sonoma
    ],
}


DEFAULT_COUNTIES = "bay_area"


# Which hotspots become trips: every hotspot with at least MIN_CHECKLISTS complete checklists in
# the years used (500 is about 10 per week, enough to trust weekly estimates),
# unless --hotspots-from names an exact list (e.g. the training year's list, or a hand-picked one).
MIN_CHECKLISTS = 500


# eBird makes temporary "stakeout" hotspots for famous rarities (e.g. "stakeout Oriental
# Turtle-Dove, Palo Alto (2022)"); the chasers' checklists can push one over MIN_CHECKLISTS, but
# it is not a real birding spot. Hotspots whose name starts with this are never chosen.
STAKEOUT_PREFIX = "stakeout"


# eBird "parent" hotspots: one big area (a whole park) whose own name asks birders to use the
# smaller "child" hotspots inside it (single ponds and trails). Checklists only say which hotspot
# they were submitted to, so a parent cannot be split; we can only keep it or drop it. These were
# checked by hand: each has child hotspots within 0.4-1.6 km that
# are already among our hotspots, so dropping the parent loses no area, and it stops a plan from
# "visiting" a park and one of its own ponds as if they were different places. McLaren Park
# (L454384) is also a parent but is KEPT: none of its children is among our hotspots.
# Value: the reason, with a child hotspot that covers the same ground.
DROPPED_PARENT_HOTSPOTS = {
    "L279204": "Sunnyvale WPCP; children Sunnyvale WPCP--Landfill and --East Pond",
    "L271482": "Shoreline Park; children Shoreline Park--Shoreline Lake area and --kite flying area",
    "L109439": "Golden Gate Park; about 10 children (lakes, Arboretum, Strawberry Hill)",
    "L1006665": "Land's End; children GGNRA--Land's End Trail and Sutro Baths",
    "L231517": "Don Edwards NWR (SCL Co.); children Pond A16 and the Env. Ed. Ctr.",
    "L296043": "Alviso Marina County Park; nearby Don Edwards NWR pond and road hotspots",
    "L286953": "Candlestick Pt. SRA; child Candlestick SRA--Yosemite Slough restoration",
}


# Hotspots no outing can really reach, left out like the stakeouts. openrouteservice snaps Alcatraz to the
# shore road, 2 km from Fort Mason, but the island has no road access: only the ferry and a ticketed tour.
NO_ROAD_ACCESS_HOTSPOTS = {
    "L253857": "Alcatraz Island: no road access (ferry and tour only)",
}
# Hotspots the public cannot simply visit, by their eBird name: a name that contains one of these words (any
# case) is left out. In the Bay Area list this drops 6:
# EBMUD--Valle Vista Staging Area (permit required), Younger Lagoon (restricted), Spring Lakes Mobile
# Home Park--pond (private) and three Pajaro Dunes hotspots (restricted access). Names with "ONLY"
# (e.g. "FOR STATIONARY SEAWATCH ONLY") say what to record there, not who may go, and are kept.
RESTRICTED_NAME_WORDS = ["permit required", "restricted", "private"]


def is_restricted_name(name):
    """Whether a hotspot's eBird name says the public cannot simply visit (RESTRICTED_NAME_WORDS)."""
    for word in RESTRICTED_NAME_WORDS:
        if word in name.lower():
            return True
    return False


# A species is rare if at least this share of its accepted records were flagged for review.
# In the Bay Area the share is strongly two-sided (most species are under 10% or over 90%), so
# the exact cutoff matters little: 0.3 / 0.5 / 0.7 give 260 / 240 / 210 rare species.
RARE_IF_SHARE_FLAGGED_AT_LEAST = 0.5


# Smoothing of the weeks in which rarities are first found: pool +/- this many weeks.
ARRIVAL_WEEK_WINDOW = 2


# What counts as one rare bird (Sec. 3.3, see count_rare_birds). At one hotspot, records of a rare species
# belong to the same bird until NEW_BIRD_AFTER_DAYS days pass without any record; the next record after such a
# silence is a new bird.
NEW_BIRD_AFTER_DAYS = 14


# The same lost bird is often reported at two neighboring hotspots (e.g. two ponds of one park).
# Two rare birds of the same species count as ONE bird if the later one was first found within
# SAME_BIRD_KM of where the earlier one was first found, and within SAME_BIRD_DAYS days of it.
# 5 km is a short flight for a bird and about the size of one park or marsh complex.
SAME_BIRD_KM = 5.0


SAME_BIRD_DAYS = 14


# How long rare birds are still reported (see measure_stays). The stay measurement is repeated with these
# silences between birds, to show how much the NEW_BIRD_AFTER_DAYS choice matters.
GAP_DEFINITIONS_TO_COMPARE = [7, 14, 30]


# We report the share of birds still reported this many nights after their first report.
NIGHTS_TO_REPORT = [0, 1, 2, 3, 7, 14, 30, 60]


# The daily-or-weekly rule (fixed before measuring): daily steps are worth
# considering only if (share still reported after 1 night) - (share after 7 nights) is at least this.
DAILY_STEPS_IF_DROP_AT_LEAST = 0.10


# Number of stay types in the fitted mixture (the alert belief in bigbird/alerts.py uses these),
# and the fewest birds we fit them from; with fewer, the assumed stay types are kept.
NUMBER_OF_STAY_TYPES = 2


MIN_BIRDS_TO_FIT_STAYS = 30


# Effort limits. Very long outings cover many habitats and would inflate detection rates
# compared with a normal "one visit to one hotspot".
MAX_DURATION_MINUTES = 360


MAX_DISTANCE_KM = 10


MAX_OBSERVERS = 10


# Smoothing: pool checklists from +/- WEEK_WINDOW neighboring weeks (wrapping Dec -> Jan).
WEEK_WINDOW = 1


# Strength of the Beta prior (in "pseudo-checklists") that pulls each hotspot's estimate toward
# the region-wide detection rate for that week. See shrink_toward_prior() below.
PRIOR_STRENGTH = 5.0


# Hotspot-weeks with fewer checklists than this are reported as "sparse" in the summary.
SPARSE_CHECKLIST_COUNT = 5


COUNTABLE_CATEGORIES = ["species", "issf", "form"]  # issf/form rows are subspecies; their COMMON NAME is the species


COUNTABLE_DOMESTIC_SPECIES = ["Rock Pigeon"]  # eBird files feral pigeons as "domestic", but they count


EFFORT_PROTOCOLS = ["Traveling", "Stationary"]


PRINT_EVERY = 5_000_000  # progress message every this many lines


STAY_MEASUREMENTS_FILE_NAME = "stay_measurements.json"


RARE_BIRD_STAYS_FILE_NAME = "rare_bird_stays.csv"


def column_positions(header_line):
    """Maps each column name of a tab-separated header line to its position.

    Looking columns up by name (instead of hard-coding positions) keeps this working if eBird
    adds or reorders columns in a future release.
    """
    names = header_line.rstrip("\r\n").split("\t")
    positions = {}
    for position in range(len(names)):
        positions[names[position].strip()] = position
    return positions


def to_number(text, default):
    """Text as a number, or default when the field is empty."""
    if text == "":
        return default
    return float(text)


def parse_counties(text):
    """The --counties argument as a list of county codes (an empty list keeps every county)."""
    if text == "all":
        return []
    if text in COUNTY_GROUPS:
        return COUNTY_GROUPS[text]
    return [code.strip() for code in text.split(",") if code.strip() != ""]


def read_checklists(sampling_filename, counties, first_year, last_year, visit_localities=None):
    """Reads and filters the checklists of the sampling event file (one line per checklist).

    We keep a checklist only if it is complete, a Traveling or Stationary count, within the
    effort limits, and in the counties and years we care about.

    Shared checklists: when several birders go out together, eBird stores one copy per birder,
    all with the same GROUP IDENTIFIER. We keep only the first copy so a group outing counts once.

    visit_localities: None, or a set of locality ids. Then we also list every VISIT at those places:
      one per birder's copy of a kept checklist, including the copies of shared checklists that are
      not kept, each pointing to the checklist that IS kept (so a group outing is still one checklist
      when we look at what was found). Used by compute_checklists.

    Returns:
      checklist_number_of_event: dict, sampling event id -> checklist number (0, 1, 2, ...)
      checklist_weeks: week of each kept checklist (indexed by checklist number)
      checklist_localities: locality id of each kept checklist
      hotspot_info: dict, locality id -> name, county, coordinates, and checklist count (hotspots only)
      visits: list of (observer id, date, start in minutes after midnight or -1 if not recorded,
              duration in minutes, locality id, kept checklist number); empty without visit_localities
    """
    checklist_number_of_event = {}
    checklist_weeks = array.array("i")  # a compact list of ints (uses far less memory than a Python list)
    checklist_localities = []
    hotspot_info = {}
    groups_already_seen = set()
    kept_number_of_group = {}  # group identifier -> number of the copy we kept
    visits = []
    counties_to_keep = set(counties)

    f = open_text_file(sampling_filename)
    columns = column_positions(f.readline())

    # Older EBD releases called the protocol column "PROTOCOL TYPE"
    if "PROTOCOL NAME" in columns:
        protocol_column = columns["PROTOCOL NAME"]
    else:
        protocol_column = columns["PROTOCOL TYPE"]
    complete_column = columns["ALL SPECIES REPORTED"]
    county_column = columns["COUNTY CODE"]
    duration_column = columns["DURATION MINUTES"]
    distance_column = columns["EFFORT DISTANCE KM"]
    observers_column = columns["NUMBER OBSERVERS"]
    date_column = columns["OBSERVATION DATE"]
    group_column = columns["GROUP IDENTIFIER"]
    event_column = columns["SAMPLING EVENT IDENTIFIER"]
    locality_column = columns["LOCALITY ID"]
    locality_type_column = columns["LOCALITY TYPE"]
    locality_name_column = columns["LOCALITY"]
    latitude_column = columns["LATITUDE"]
    longitude_column = columns["LONGITUDE"]
    if visit_localities is not None:  # only needed to list visits
        observer_column = columns["OBSERVER ID"]
        start_column = columns["TIME OBSERVATIONS STARTED"]

    lines_read = 0
    for line in f:
        lines_read += 1
        if lines_read % PRINT_EVERY == 0:
            print("  ... read {:,} checklists".format(lines_read))
        parts = line.rstrip("\r\n").split("\t")

        # Complete checklists with recorded effort only
        if parts[complete_column] != "1":
            continue
        if parts[protocol_column] not in EFFORT_PROTOCOLS:
            continue

        # Region filter
        county = parts[county_column]
        if len(counties_to_keep) > 0 and county not in counties_to_keep:
            continue

        # Effort filter (Stationary counts have no distance, so an empty distance means 0 km)
        duration = to_number(parts[duration_column], math.inf)
        distance = to_number(parts[distance_column], 0.0)
        observers = to_number(parts[observers_column], 1.0)
        if duration > MAX_DURATION_MINUTES or distance > MAX_DISTANCE_KM or observers > MAX_OBSERVERS:
            continue

        # Year filter
        year, week = year_and_week(parts[date_column])
        if first_year is not None and year < first_year:
            continue
        if last_year is not None and year > last_year:
            continue

        # Keep only one copy of each shared (group) checklist
        locality = parts[locality_column]
        group = parts[group_column]
        if group != "":
            if group in groups_already_seen:
                if visit_localities is not None and locality in visit_localities:
                    visits.append(
                        (
                            parts[observer_column],
                            parts[date_column],
                            start_minutes(parts[start_column]),
                            duration,
                            locality,
                            kept_number_of_group[group],
                        )
                    )
                continue
            groups_already_seen.add(group)
            kept_number_of_group[group] = len(checklist_weeks)

        # This checklist passes every filter: give it the next checklist number
        if visit_localities is not None and locality in visit_localities:
            visits.append(
                (
                    parts[observer_column],
                    parts[date_column],
                    start_minutes(parts[start_column]),
                    duration,
                    locality,
                    len(checklist_weeks),
                )
            )
        checklist_number_of_event[parts[event_column]] = len(checklist_weeks)
        checklist_weeks.append(week)
        checklist_localities.append(locality)

        # Locality type "H" means an eBird hotspot (a public, shared birding location)
        if parts[locality_type_column] == "H":
            if locality not in hotspot_info:
                hotspot_info[locality] = {
                    "locality_id": locality,
                    "name": parts[locality_name_column],
                    "county": county,
                    "latitude": float(parts[latitude_column]),
                    "longitude": float(parts[longitude_column]),
                    "number_of_checklists": 0,
                }
            hotspot_info[locality]["number_of_checklists"] += 1
    f.close()

    return checklist_number_of_event, checklist_weeks, checklist_localities, hotspot_info, visits


def start_minutes(text):
    """A start time like "07:45:00" in minutes after midnight (465), or -1 if it was not recorded."""
    if text == "":
        return -1
    hours, minutes = text.split(":")[:2]
    return int(hours) * 60 + int(minutes)


def choose_hotspots(hotspot_info, min_checklists, hotspot_rows):
    """Chooses which hotspots become trips in the planning problem.

    Without hotspot_rows: every hotspot with at least min_checklists complete checklists, busiest first, except
    stakeouts (STAKEOUT_PREFIX), the parents in DROPPED_PARENT_HOTSPOTS, the places in NO_ROAD_ACCESS_HOTSPOTS and
    restricted names.

    Args:
        hotspot_rows: None, or rows of a hotspots.csv (dicts with locality_id, name, county, latitude, longitude)
            listing exactly which hotspots to use, in that order. This is how a test year gets the same hotspots
            as the training years. A listed hotspot with no usable checklists in these years is still kept (its
            estimates fall back to the region-wide rate), so the two sets of tables always line up.

    Returns:
        A list of locality ids. Listed hotspots with no checklists are added to hotspot_info.
    """
    if hotspot_rows is not None:
        chosen = []
        for row in hotspot_rows:
            locality = row["locality_id"]
            if locality not in hotspot_info:
                print(
                    "  NOTE: hotspot {} ({}) has no usable checklists in these years; its estimates "
                    "use the region-wide rate".format(locality, row["name"])
                )
                hotspot_info[locality] = {
                    "locality_id": locality,
                    "name": row["name"],
                    "county": row["county"],
                    "latitude": float(row["latitude"]),
                    "longitude": float(row["longitude"]),
                    "number_of_checklists": 0,
                }
            chosen.append(locality)
        return chosen

    chosen = []
    for locality in hotspot_info:
        is_stakeout = hotspot_info[locality]["name"].lower().startswith(STAKEOUT_PREFIX)
        is_dropped_parent = locality in DROPPED_PARENT_HOTSPOTS
        no_road_access = locality in NO_ROAD_ACCESS_HOTSPOTS
        restricted = is_restricted_name(hotspot_info[locality]["name"])
        if (
            hotspot_info[locality]["number_of_checklists"] >= min_checklists
            and not is_stakeout
            and not is_dropped_parent
            and not no_road_access
            and not restricted
        ):
            chosen.append(locality)
    chosen.sort(key=lambda locality: hotspot_info[locality]["number_of_checklists"], reverse=True)
    return chosen


class Observations:
    """Everything kept from the observations file.

    species_list:          one dict per species recorded in the region and years (common_name,
                           scientific_name, taxonomic_order); a species' number is its position here
    number_of_records:     per species, how many accepted records (any checklist, any location)
    number_flagged:        per species, how many of those records eBird's filters flagged for review
    detection_checklists,  two parallel lists for the detection table: entry i says "species
    detection_species:     detection_species[i] was detected on kept checklist detection_checklists[i]"
    hotspot_species, hotspot_days, hotspot_weeks, hotspot_numbers:
                           parallel lists, one entry per accepted record made at one of OUR hotspots
                           (any checklist type): species, date (as a day number, see day_number in
                           inputs.py), week of the year, and hotspot. Used to count rare birds.
    smallest_year, largest_year: the range of years actually seen
    """

    def __init__(self):
        self.species_list = []
        self.number_of_records = []
        self.number_flagged = []
        self.detection_checklists = array.array("i")  # compact lists of ints (far less memory than Python lists)
        self.detection_species = array.array("i")
        self.hotspot_species = array.array("i")
        self.hotspot_days = array.array("i")
        self.hotspot_weeks = array.array("i")
        self.hotspot_numbers = array.array("i")
        self.smallest_year = None
        self.largest_year = None

    def number_of_species(self):
        return len(self.species_list)


def read_observations(
    ebd_filename, checklist_number_of_event, counties, first_year, last_year, hotspot_number_of_locality
):
    """Reads the observations file (one line per (checklist, taxon)).

    We keep countable species in our counties and years, and drop escaped exotics (EXOTIC CODE "X")
    and records that failed review (APPROVED != 1). Every such record counts toward the rarity
    evidence; records on kept (complete) checklists also go into the detection table.

    Args:
        hotspot_number_of_locality: dict, locality id of each chosen hotspot -> its hotspot number.

    Returns:
        An Observations object.
    """
    observations = Observations()
    species_number_of_name = {}
    counties_to_keep = set(counties)

    f = open_text_file(ebd_filename)
    columns = column_positions(f.readline())
    category_column = columns["CATEGORY"]
    common_name_column = columns["COMMON NAME"]
    scientific_name_column = columns["SCIENTIFIC NAME"]
    taxonomic_order_column = columns["TAXONOMIC ORDER"]
    exotic_column = columns["EXOTIC CODE"]
    approved_column = columns["APPROVED"]
    reviewed_column = columns["REVIEWED"]
    county_column = columns["COUNTY CODE"]
    date_column = columns["OBSERVATION DATE"]
    locality_column = columns["LOCALITY ID"]
    event_column = columns["SAMPLING EVENT IDENTIFIER"]

    lines_read = 0
    for line in f:
        lines_read += 1
        if lines_read % PRINT_EVERY == 0:
            print("  ... read {:,} observations".format(lines_read))
        parts = line.rstrip("\r\n").split("\t")

        # Region filter
        if len(counties_to_keep) > 0 and parts[county_column] not in counties_to_keep:
            continue

        # Is it a countable species? (skips "duck sp.", hybrids, slashes, domestic forms, ...)
        category = parts[category_column]
        common_name = parts[common_name_column]
        if category not in COUNTABLE_CATEGORIES:
            if not (category == "domestic" and common_name in COUNTABLE_DOMESTIC_SPECIES):
                continue
        if parts[exotic_column] == "X":
            continue
        if parts[approved_column] != "1":
            continue

        # Year filter
        year, week = year_and_week(parts[date_column])
        if first_year is not None and year < first_year:
            continue
        if last_year is not None and year > last_year:
            continue
        if observations.smallest_year is None or year < observations.smallest_year:
            observations.smallest_year = year
        if observations.largest_year is None or year > observations.largest_year:
            observations.largest_year = year

        # Give each new species the next species number
        taxonomic_order = float(parts[taxonomic_order_column])
        if common_name not in species_number_of_name:
            species_number_of_name[common_name] = len(observations.species_list)
            observations.species_list.append(
                {
                    "common_name": common_name,
                    "scientific_name": parts[scientific_name_column],
                    "taxonomic_order": taxonomic_order,
                }
            )
            observations.number_of_records.append(0)
            observations.number_flagged.append(0)
        species = species_number_of_name[common_name]

        # Subspecies rows have their own taxonomic order; keep the smallest one for sorting
        if taxonomic_order < observations.species_list[species]["taxonomic_order"]:
            observations.species_list[species]["taxonomic_order"] = taxonomic_order

        # Rarity evidence: every accepted record, and whether eBird's filters flagged it
        observations.number_of_records[species] += 1
        if parts[reviewed_column] == "1":
            observations.number_flagged[species] += 1

        # Records at our hotspots (any checklist type: rarities are often reported incidentally)
        hotspot = hotspot_number_of_locality.get(parts[locality_column], -1)
        if hotspot >= 0:
            observations.hotspot_species.append(species)
            observations.hotspot_days.append(day_number(parts[date_column]))
            observations.hotspot_weeks.append(week)
            observations.hotspot_numbers.append(hotspot)

        # The detection table: only records on kept (complete) checklists
        checklist = checklist_number_of_event.get(parts[event_column])
        if checklist is not None:
            observations.detection_checklists.append(checklist)
            observations.detection_species.append(species)
    f.close()
    return observations


def find_rare_species(observations):
    """Which species are rare: at least RARE_IF_SHARE_FLAGGED_AT_LEAST of their records were flagged.

    Returns a list of True/False, one per species (in the Observations species numbering).
    """
    is_rare = []
    for species in range(observations.number_of_species()):
        share_flagged = observations.number_flagged[species] / observations.number_of_records[species]
        is_rare.append(share_flagged >= RARE_IF_SHARE_FLAGGED_AT_LEAST)
    return is_rare


class RareBird:
    """One rare bird at our hotspots, as seen in the eBird records.

    species, hotspot:  which rare species, and the hotspot where it was FIRST found
    first_day:         day number (see day_number in inputs.py) of its first record
    first_week:        week of the year of its first record (its ARRIVAL WEEK)
    last_day:          day number of its last record, at any hotspot merged into it
    report_days:       the set of day numbers with at least one record
    censored:          True if its true stay is unknown because the data starts or ends too
                       close to it (see mark_censored_birds)
    """

    def __init__(self, species, hotspot, first_day, first_week):
        self.species = species
        self.hotspot = hotspot
        self.first_day = first_day
        self.first_week = first_week
        self.last_day = first_day
        self.report_days = {first_day}
        self.censored = False

    def nights_reported(self):
        """How many nights after its first report it was last reported (0 for a one-day bird)."""
        return self.last_day - self.first_day


def count_rare_birds(
    observations, is_rare, hotspot_latitudes, hotspot_longitudes, new_bird_after_days=NEW_BIRD_AFTER_DAYS
):
    """Counts the rare birds that turned up at our hotspots (Sec. 3.3).

    Step 1, one hotspot at a time: going through the records of one rare species at one hotspot in
    date order, a record belongs to the same bird as the record before it, unless more than
    new_bird_after_days days of silence came in between. Then it is a new bird. A vagrant that stays
    three weeks and is reported by 40 birders is one bird; a second vagrant of the same species at
    the same vagrant trap a month later is another. There is no grouping by year, so a bird that
    winters from December to February is one bird.

    Step 2, merge birds that are probably one bird seen at neighboring hotspots. Going through one
    species in order of first record, a bird is NOT counted again if an already counted bird of that
    species was first found at most SAME_BIRD_DAYS earlier, at a hotspot at most SAME_BIRD_KM away.
    (Compared with where that bird was FIRST found, so a chain of hotspots 4 km apart does not merge
    into one long bird.) The merged records extend the counted bird's stay. Only birds first found
    at DIFFERENT hotspots are merged: at one hotspot, step 1 has already decided (otherwise, with a
    7-day silence rule, step 2 would join birds that step 1 had just split).
    Example: Tropical Kingbird first found at pond A on Oct 1, at pond B (2 km from A) on Oct 5, and
    at a beach 30 km away on Oct 5: 2 birds (A, whose stay now includes B's records, and the beach).

    Args:
        hotspot_latitudes, hotspot_longitudes: lists, the coordinates of our hotspots.

    Returns:
        A list of RareBird, ordered by species and first record.
    """
    species = numpy.array(observations.hotspot_species, dtype=numpy.int64)
    days = numpy.array(observations.hotspot_days, dtype=numpy.int64)
    weeks = numpy.array(observations.hotspot_weeks, dtype=numpy.int64)
    hotspots = numpy.array(observations.hotspot_numbers, dtype=numpy.int64)
    if len(species) == 0:
        return []
    rare = numpy.array(is_rare, dtype=bool)
    keep = rare[species]
    species, days, weeks, hotspots = species[keep], days[keep], weeks[keep], hotspots[keep]

    # Step 1. Sort by species, then hotspot, then date. numpy.lexsort sorts by the LAST key first.
    order = numpy.lexsort((days, hotspots, species))
    candidates = []
    current = None
    for record in order:
        same_place = current is not None and current.species == species[record] and current.hotspot == hotspots[record]
        if same_place and days[record] - current.last_day <= new_bird_after_days:
            current.last_day = int(days[record])
            current.report_days.add(int(days[record]))
        else:
            current = RareBird(int(species[record]), int(hotspots[record]), int(days[record]), int(weeks[record]))
            candidates.append(current)

    # Step 2. By species, then first record (then hotspot, so ties are broken the same way every time)
    candidates.sort(key=lambda bird: (bird.species, bird.first_day, bird.hotspot))
    birds = []
    counted_of_this_species = []
    for candidate in candidates:
        if len(counted_of_this_species) > 0 and counted_of_this_species[0].species != candidate.species:
            counted_of_this_species = []
        same_bird = None
        # Counted birds are in order of first record, so look back from the newest and stop once
        # they were first found more than SAME_BIRD_DAYS before this candidate
        for bird in reversed(counted_of_this_species):
            if candidate.first_day - bird.first_day > SAME_BIRD_DAYS:
                break
            if bird.hotspot == candidate.hotspot:
                continue  # at one hotspot, step 1's silence rule has already decided
            distance = distance_km(
                hotspot_latitudes[bird.hotspot],
                hotspot_longitudes[bird.hotspot],
                hotspot_latitudes[candidate.hotspot],
                hotspot_longitudes[candidate.hotspot],
            )
            if distance <= SAME_BIRD_KM:
                same_bird = bird
                break
        if same_bird is None:
            counted_of_this_species.append(candidate)
            birds.append(candidate)
        else:
            same_bird.last_day = max(same_bird.last_day, candidate.last_day)
            same_bird.report_days |= candidate.report_days
    return birds


def mark_censored_birds(birds, first_data_day, last_data_day, window_days):
    """Marks the birds whose true stay cannot be known (censoring).

    Our records start on first_data_day and end on last_data_day. A bird last reported shortly
    before the end might have been reported again after it; a bird first reported shortly after the
    start might have been there before it (so the "first report" we see is not its real first).
    "Shortly" means within window_days: a later record more than window_days after the last one
    would be a new bird anyway (count_rare_birds), so with window_days = new_bird_after_days, every
    other bird's last record is truly its last. We mark the uncertain ones as censored: we know they
    were reported for AT LEAST their nights_reported(), not exactly that long.
    """
    number_censored = 0
    for bird in birds:
        bird.censored = bird.first_day - window_days < first_data_day or bird.last_day + window_days > last_data_day
        if bird.censored:
            number_censored += 1
    return number_censored


def rare_bird_counts(birds, number_of_species, number_of_hotspots):
    """How many rare birds of each species, at each hotspot, and in each arrival week.

    Returns:
      birds_per_species:   array, number of birds of each species (0 for regular species)
      birds_per_hotspot:   array, number of rare birds (all species together) at each hotspot
      arrival_week_counts: array of 52, number of birds first recorded in each week
    """
    birds_per_species = numpy.zeros(number_of_species)
    birds_per_hotspot = numpy.zeros(number_of_hotspots)
    arrival_week_counts = numpy.zeros(NUMBER_OF_WEEKS)
    for bird in birds:
        birds_per_species[bird.species] += 1
        birds_per_hotspot[bird.hotspot] += 1
        arrival_week_counts[bird.first_week] += 1
    return birds_per_species, birds_per_hotspot, arrival_week_counts


def share_still_reported(birds, nights):
    """The share of birds still reported `nights` nights after their first report.

    "Still reported after n nights" means its last record is at least n days after its first. This
    is about reports, not presence: a bird can be there unreported, so the true stays are a little
    longer than what we measure.
    Censored birds: a censored bird reported for fewer than n nights might have reached n after the
    data ends, so we do not know its answer and leave it out. Every other bird counts.
    Returns (share, number of birds whose answer we know).
    """
    still_reported = 0
    known_to_have_stopped = 0
    for bird in birds:
        if bird.nights_reported() >= nights:
            still_reported += 1
        elif not bird.censored:
            known_to_have_stopped += 1
    known = still_reported + known_to_have_stopped
    if known == 0:
        return None, 0
    return still_reported / known, known


def report_rates(birds):
    """How often a bird that is still around is reported again, per day and per week.

    We only look strictly BETWEEN a bird's first and last report, where we know it was there. (The
    first and last days are reported by definition, so counting them would make the rate too high.)
      Daily rate:   (days strictly between the first and last report that have a record)
                    / (days strictly between them), over all birds together
      Weekly rate:  the same with 7-day blocks counted from the first report: block 0 holds the
                    first report and the last block holds the last one; the blocks in between are
                    the ones we count. This is the report_probability of the weekly alert model.
    Example: first report on day 0, more on days 1 and 9, last on day 20. Daily: 2 of the 19 days
    1-19 have a record (days 1 and 9). Weekly: blocks 0-6, 7-13, 14-20; only block 1 (days 7-13) is
    in between, and it has the record on day 9, so 1 of 1 weeks.
    Caveat: a silence longer than new_bird_after_days splits a bird in two, so long silences are
    never "in between". That makes the rates a little too high, most of all for the 7-day definition.
    Returns (daily rate, number of days counted, weekly rate, number of weeks counted); a rate is
    None if nothing was counted.
    """
    reported_days = 0
    days_counted = 0
    reported_weeks = 0
    weeks_counted = 0
    for bird in birds:
        if bird.last_day - bird.first_day >= 2:
            days_counted += bird.last_day - bird.first_day - 1
            reported_days += len(bird.report_days) - 2
        last_block = (bird.last_day - bird.first_day) // 7
        blocks_with_a_report = set()
        for day in bird.report_days:
            blocks_with_a_report.add((day - bird.first_day) // 7)
        for block in range(1, last_block):
            weeks_counted += 1
            if block in blocks_with_a_report:
                reported_weeks += 1
    daily_rate = reported_days / days_counted if days_counted > 0 else None
    weekly_rate = reported_weeks / weeks_counted if weeks_counted > 0 else None
    return daily_rate, days_counted, weekly_rate, weeks_counted


def log_likelihood_by_type(nights, censored, nightly_stay_probabilities):
    """The log-likelihood of each bird's stay under each stay type (used by fit_stay_mixture).

    A bird of type j is still reported each further night with probability q_j, independently of
    how long it has already stayed (a geometric distribution). So, for a bird reported for k nights:
      not censored: it stayed k more nights and then left:   P = q_j^k * (1 - q_j)
      censored:     we only know it stayed at least k nights: P = q_j^k
    Returns an array [bird, type] of log P (logs, because multiplying many small numbers underflows).
    q is kept a hair away from 0 and 1 so the logs are finite (0 * log 0 should count as 0).
    """
    q = numpy.clip(nightly_stay_probabilities, 1e-12, 1 - 1e-12)
    left = (~censored).astype(float)
    # [:, None] and [None, :] line up birds (rows) with types (columns)
    return nights[:, None] * numpy.log(q)[None, :] + left[:, None] * numpy.log(1 - q)[None, :]


def mixture_log_likelihood_and_weights(nights, censored, fractions, nightly_stay_probabilities):
    """The E-step of fit_stay_mixture: the log-likelihood of all stays, and each bird's type weights.

    log(fraction_j * P(stay_i | j)) for every bird and type, then each row is normalized to sum to 1.
    Subtracting the row maximum before exp() ("log-sum-exp") keeps the numbers from underflowing to 0.
    """
    log_joint = numpy.log(numpy.clip(fractions, 1e-300, None))[None, :] + log_likelihood_by_type(
        nights, censored, nightly_stay_probabilities
    )
    row_max = log_joint.max(axis=1, keepdims=True)
    joint = numpy.exp(log_joint - row_max)
    log_likelihood = float((row_max[:, 0] + numpy.log(joint.sum(axis=1))).sum())
    return log_likelihood, joint / joint.sum(axis=1, keepdims=True)


def fit_stay_mixture(nights, censored, number_of_types, max_iterations=10_000, tolerance=1e-10):
    """Fits the stay types to the measured stays by expectation-maximization (Sec. 3.3).

    This is maximum likelihood with missing data (Kochenderfer et al., ch. 4); the missing data is each bird's
    stay type.

      nights:    array, nights each bird was reported (last report day - first report day)
      censored:  array of True/False, whose stay is only known to be AT LEAST that long
    The model: a bird has stay type j with probability fraction_j, and is then still reported each
    further night with probability q_j (see log_likelihood_by_type).
    EM repeats two steps, and each repetition can only raise the likelihood:
      E-step: for every bird, the probability it is of each type given its stay (Bayes' rule):
              w[i, j] = fraction_j * P(stay_i | type j) / sum over types of the same
      M-step: refit each type as if the birds were split between the types by those weights:
              fraction_j = average of w[:, j]
              q_j = (nights stayed by type j) / (nights stayed + departures of type j)
                  = sum_i w[i, j] * nights_i / (sum_i w[i, j] * nights_i + sum over NOT censored i of w[i, j])
      The q_j formula is "chance of staying one more night = stays / (stays + leavings)": every
      night a bird is still reported is one "stay", and every bird seen leaving is one "leaving".
      A censored bird adds its nights but no leaving, because we never saw it leave.
    Start: types from equal-sized groups of birds sorted by stay (shortest group = type 0), each
    with q = mean / (1 + mean) (kept within 0.05-0.995), the single-type answer for an uncensored group.
    Returns (fractions, nightly stay probabilities, log-likelihood), types sorted from shortest stay.
    """
    nights = numpy.asarray(nights, dtype=float)
    censored = numpy.asarray(censored, dtype=bool)
    sorted_nights = numpy.sort(nights)
    fractions = numpy.full(number_of_types, 1.0 / number_of_types)
    q = numpy.zeros(number_of_types)
    for j, group in enumerate(numpy.array_split(sorted_nights, number_of_types)):
        mean = group.mean()
        q[j] = min(max(mean / (1 + mean), 0.05), 0.995)

    previous_log_likelihood = -numpy.inf
    for _ in range(max_iterations):
        log_likelihood, weights = mixture_log_likelihood_and_weights(nights, censored, fractions, q)
        if log_likelihood - previous_log_likelihood < tolerance:
            break
        previous_log_likelihood = log_likelihood

        # M-step
        fractions = weights.mean(axis=0)
        for j in range(number_of_types):
            stays = (weights[:, j] * nights).sum()
            leavings = (weights[:, j] * (~censored)).sum()
            if stays + leavings > 0:
                q[j] = stays / (stays + leavings)
    log_likelihood, weights = mixture_log_likelihood_and_weights(nights, censored, fractions, q)

    order = numpy.argsort(q)
    return fractions[order], q[order], log_likelihood


def measure_stays(birds, number_of_years):
    """All stay measurements for one definition of "one bird" (saved to stay_measurements.json).

    birds: list of RareBird, already marked censored or not
    """
    measurement = {"number_of_birds": len(birds), "arrivals_per_year": round(len(birds) / number_of_years, 2)}
    measurement["number_censored"] = sum(1 for bird in birds if bird.censored)

    shares = {}
    for nights in NIGHTS_TO_REPORT:
        share, known = share_still_reported(birds, nights)
        shares[str(nights)] = {"share": None if share is None else round(share, 4), "birds_known": known}
    measurement["share_still_reported_after_nights"] = shares
    if shares["1"]["share"] is not None and shares["7"]["share"] is not None:
        measurement["drop_from_1_to_7_nights"] = round(shares["1"]["share"] - shares["7"]["share"], 4)
    else:
        measurement["drop_from_1_to_7_nights"] = None

    daily_rate, days_counted, weekly_rate, weeks_counted = report_rates(birds)
    measurement["daily_report_rate"] = None if daily_rate is None else round(daily_rate, 4)
    measurement["days_counted_for_daily_rate"] = days_counted
    measurement["weekly_report_rate"] = None if weekly_rate is None else round(weekly_rate, 4)
    measurement["weeks_counted_for_weekly_rate"] = weeks_counted

    measurement["fit"] = None
    if len(birds) >= MIN_BIRDS_TO_FIT_STAYS:
        nights = numpy.array([bird.nights_reported() for bird in birds])
        censored = numpy.array([bird.censored for bird in birds])
        fractions, q, log_likelihood = fit_stay_mixture(nights, censored, NUMBER_OF_STAY_TYPES)
        measurement["fit"] = {
            "fractions": [round(float(value), 4) for value in fractions],
            "nightly_stay_probabilities": [round(float(value), 4) for value in q],
            "weekly_stay_probabilities": [round(float(value) ** 7, 4) for value in q],
            "log_likelihood": round(log_likelihood, 3),
        }
    return measurement


def measure_all_gap_definitions(
    observations, is_rare, hotspot_latitudes, hotspot_longitudes, first_data_day, last_data_day, number_of_years
):
    """Counts rare birds and measures their stays under every definition in GAP_DEFINITIONS_TO_COMPARE.

    The main definition (NEW_BIRD_AFTER_DAYS) is the one used for arrivals and the alert model; the
    others only show how much the choice matters. Censoring uses the same window as the definition
    (see mark_censored_birds): 14 days for the main one.
    Also counts how many rare records exist in the region and how many are at our hotspots (only
    those are used: records at other hotspots, stakeouts and personal locations are left out).
    Returns (a dictionary {silence in days: list of RareBird}, a dictionary for stay_measurements.json).
    """
    rare_records_in_region = 0
    for species in range(observations.number_of_species()):
        if is_rare[species]:
            rare_records_in_region += observations.number_of_records[species]
    rare_records_at_our_hotspots = 0
    for species in observations.hotspot_species:
        if is_rare[species]:
            rare_records_at_our_hotspots += 1

    stay_measurements = {
        "what": "how long rare birds at our hotspots were STILL REPORTED after their first report",
        "main_definition_days": NEW_BIRD_AFTER_DAYS,
        "rare_records_in_region": rare_records_in_region,
        "rare_records_at_our_hotspots": rare_records_at_our_hotspots,
        "daily_steps_if_drop_at_least": DAILY_STEPS_IF_DROP_AT_LEAST,
        "by_gap_definition": {},
    }
    birds_by_gap = {}
    every_drop_is_large = True
    for gap_days in sorted(set(GAP_DEFINITIONS_TO_COMPARE + [NEW_BIRD_AFTER_DAYS])):
        birds = count_rare_birds(observations, is_rare, hotspot_latitudes, hotspot_longitudes, gap_days)
        mark_censored_birds(birds, first_data_day, last_data_day, gap_days)
        measurement = measure_stays(birds, number_of_years)
        stay_measurements["by_gap_definition"][str(gap_days)] = measurement
        drop = measurement["drop_from_1_to_7_nights"]
        if drop is None or drop < DAILY_STEPS_IF_DROP_AT_LEAST:
            every_drop_is_large = False
        birds_by_gap[gap_days] = birds
    stay_measurements["drop_at_least_threshold_for_every_definition"] = every_drop_is_large
    return birds_by_gap, stay_measurements


def stay_types_from_fit(fit):
    """The stay types of the alert model, from a fit (see fit_stay_mixture).

    The simulation and planners take weekly steps, so they need the chance of staying a whole week:
    a bird that stays each night with probability q stays 7 nights in a row with probability q^7.
    The tool's "still there on trip day" uses the nightly q itself.
    """
    names = (
        ["short stay", "long stay"]
        if len(fit["fractions"]) == 2
        else ["stay type {}".format(j + 1) for j in range(len(fit["fractions"]))]
    )
    stay_types = []
    for j in range(len(fit["fractions"])):
        stay_types.append(
            {
                "name": names[j],
                "fraction": fit["fractions"][j],
                "nightly_stay_probability": fit["nightly_stay_probabilities"][j],
                "weekly_stay_probability": fit["weekly_stay_probabilities"][j],
            }
        )
    return stay_types


def rare_bird_rows(birds_by_gap, observations, hotspots):
    """One row per rare bird and definition of "one bird", for rare_bird_stays.csv.

    report_nights lists the nights after the first report that have a record, e.g. "0;1;5".
    """
    rows = []
    for gap_days in sorted(birds_by_gap):
        for bird in birds_by_gap[gap_days]:
            nights = sorted(day - bird.first_day for day in bird.report_days)
            rows.append(
                [
                    gap_days,
                    observations.species_list[bird.species]["common_name"],
                    hotspots[bird.hotspot]["locality_id"],
                    hotspots[bird.hotspot]["name"],
                    datetime.date.fromordinal(bird.first_day).isoformat(),
                    datetime.date.fromordinal(bird.last_day).isoformat(),
                    bird.nights_reported(),
                    len(bird.report_days),
                    "yes" if bird.censored else "no",
                    ";".join(str(night) for night in nights),
                ]
            )
    return rows


def make_alert_settings(
    observations,
    is_rare,
    birds_per_species,
    birds_per_hotspot,
    arrival_week_counts,
    hotspot_locality_ids,
    number_of_years,
    stay_measurement,
):
    """The alert model measured from the data (the content of alerts.json; see bigbird/alerts.py).

    Measured: which species are rare, how many birds of each turn up per year at our hotspots
    (arrivals_per_year), which hotspots they turn up at (hotspot_weights), and when (arrival weeks);
    and, from how long the birds were still reported (stay_measurement, see measure_stays), the
    stay types and the weekly re-report rate (report_probability).
    Assumed: how easily a chaser finds a bird that is there (detection_probability). The stay types
    and report_probability also stay assumed if there were too few birds to measure them.
    Every rare species is listed, even with 0 arrivals at our hotspots (e.g. seabirds seen only from
    boats), so that it is still taken out of the detection table and can be typed in as an alert.
    """
    settings = assumed_alert_behavior()
    settings["measured_from_data"] = ["rare_species", "arrivals_per_year", "hotspot_weights", "arrival_week_weights"]
    settings["assumed"] = ["detection_probability"]
    if stay_measurement["fit"] is not None:
        settings["stay_types"] = stay_types_from_fit(stay_measurement["fit"])
        settings["measured_from_data"].append("stay_types")
    else:
        settings["assumed"].append("stay_types")
    if stay_measurement["fit"] is not None and stay_measurement["weekly_report_rate"] is not None:
        settings["report_probability"] = stay_measurement["weekly_report_rate"]
        settings["measured_from_data"].append("report_probability")
    else:
        settings["assumed"].append("report_probability")
    if stay_measurement["fit"] is not None and stay_measurement["daily_report_rate"] is not None:
        settings["daily_report_probability"] = stay_measurement["daily_report_rate"]
        settings["measured_from_data"].append("daily_report_probability")

    rare_species = []
    species_order = sorted(
        range(observations.number_of_species()), key=lambda s: observations.species_list[s]["taxonomic_order"]
    )
    for species in species_order:
        if is_rare[species]:
            rare_species.append(
                {
                    "common_name": observations.species_list[species]["common_name"],
                    "arrivals_per_year": round(birds_per_species[species] / number_of_years, 4),
                }
            )
    settings["rare_species"] = rare_species

    hotspot_weights = {}
    for index in range(len(hotspot_locality_ids)):
        if birds_per_hotspot[index] > 0:
            hotspot_weights[hotspot_locality_ids[index]] = float(birds_per_hotspot[index])
    if len(hotspot_weights) == 0:
        # No rare bird at any of our hotspots (only happens with very little data): spread evenly
        for locality_id in hotspot_locality_ids:
            hotspot_weights[locality_id] = 1.0
    settings["hotspot_weights"] = hotspot_weights

    pooled_weeks = pool_neighboring_weeks(arrival_week_counts, ARRIVAL_WEEK_WINDOW, week_axis=0)
    if pooled_weeks.sum() > 0:
        settings["arrival_week_weights"] = [round(float(value / pooled_weeks.sum()), 6) for value in pooled_weeks]
    return settings


def species_rarity_rows(observations, is_rare, birds_per_species, in_table, number_of_years):
    """One row per species for species_rarity.csv, in taxonomic order."""
    rows = []
    species_order = sorted(
        range(observations.number_of_species()), key=lambda s: observations.species_list[s]["taxonomic_order"]
    )
    for species in species_order:
        records = observations.number_of_records[species]
        flagged = observations.number_flagged[species]
        birds_per_year = ""
        if is_rare[species]:
            birds_per_year = "{:.3f}".format(birds_per_species[species] / number_of_years)
        rows.append(
            [
                observations.species_list[species]["common_name"],
                observations.species_list[species]["scientific_name"],
                records,
                flagged,
                "{:.3f}".format(flagged / records),
                "yes" if is_rare[species] else "no",
                birds_per_year,
                "yes" if in_table[species] else "no",
            ]
        )
    return rows


def remove_duplicate_detections(detection_checklists, detection_species, number_of_species):
    """Removes duplicate (checklist, species) pairs.

    A checklist can list one species several times, e.g. "Dark-eyed Junco (Oregon)" and
    "Dark-eyed Junco (Slate-colored)". For detection we only care whether it was seen at all.
    Trick: combine each pair into a single number, checklist * number_of_species + species,
    so numpy.unique can find the distinct pairs, then split the number back apart.
    """
    if len(detection_checklists) == 0:
        return numpy.zeros(0, dtype=numpy.int64), numpy.zeros(0, dtype=numpy.int64)
    pair_codes = numpy.array(detection_checklists, dtype=numpy.int64) * number_of_species
    pair_codes += numpy.array(detection_species, dtype=numpy.int64)
    pair_codes = numpy.unique(pair_codes)
    return pair_codes // number_of_species, pair_codes % number_of_species


def pool_neighboring_weeks(counts, window, week_axis):
    """Pools counts from neighbouring weeks.

    The pooled count for week w is the sum of counts for weeks w - window ... w + window.
    numpy.roll shifts the array along the week axis, wrapping week 51 around to week 0,
    since late December and early January have similar birds.
    """
    pooled = numpy.zeros_like(counts)
    for shift in range(-window, window + 1):
        pooled += numpy.roll(counts, shift, axis=week_axis)
    return pooled


def shrink_toward_prior(detections, checklists, prior, prior_strength):
    """Shrinks a detection rate toward a prior (the Beta-Bernoulli posterior mean, Sec. 3.1).

    Treat detection on a checklist as a coin flip with unknown probability theta, and put a
    Beta(m * prior, m * (1 - prior)) prior on theta; i.e. pretend we already saw m checklists
    that behaved like the region as a whole. After k detections in n checklists, the
    posterior mean is (k + m * prior) / (n + m).
      - With lots of data (n >> m) this is basically k / n.
      - With little data it falls back toward the prior instead of jumping to 0 or 1.
      - With m = 0 it is exactly k / n (and we use 0 when n = 0).
    """
    numerator = detections + prior_strength * prior
    denominator = checklists + prior_strength
    return numpy.divide(numerator, denominator, out=numpy.zeros_like(numerator * denominator), where=denominator > 0)


def count_combinations(index_arrays, shape):
    """Counts how many times each combination of indices occurs.

    For example, with shape (52, 300) and index arrays (weeks, species) this returns a 52 x 300
    table whose entry [w, s] is the number of times (w, s) appears. numpy.bincount counts how
    often each integer appears; numpy.ravel_multi_index turns each (w, s) into one integer.
    """
    flat_indices = numpy.ravel_multi_index(index_arrays, shape)
    total = 1
    for size in shape:
        total *= size
    return numpy.bincount(flat_indices, minlength=total).reshape(shape).astype(float)


def build_probability_tables(
    checklist_weeks,
    checklist_hotspots,
    detection_checklists,
    detection_species,
    number_of_hotspots,
    number_of_species,
    week_window,
    prior_strength,
):
    """Turns checklist and detection counts into probability tables.

    Returns:
      hotspot_probabilities: array (hotspots, weeks, species) of p(detect species | hotspot, week)
      hotspot_checklists: array (hotspots, weeks) of the (pooled) number of checklists behind each estimate
    """
    weeks = numpy.array(checklist_weeks, dtype=numpy.int64)
    hotspots = numpy.array(checklist_hotspots, dtype=numpy.int64)
    detection_weeks = weeks[detection_checklists]
    detection_hotspots = hotspots[detection_checklists]

    # Region-wide counts (all kept checklists, at a chosen hotspot or not)
    region_checklists = count_combinations((weeks,), (NUMBER_OF_WEEKS,))
    region_detections = count_combinations((detection_weeks, detection_species), (NUMBER_OF_WEEKS, number_of_species))

    # Counts at the chosen hotspots only (hotspot number -1 means "not a chosen hotspot")
    at_hotspot = hotspots >= 0
    hotspot_checklists = count_combinations(
        (hotspots[at_hotspot], weeks[at_hotspot]), (number_of_hotspots, NUMBER_OF_WEEKS)
    )
    detection_at_hotspot = detection_hotspots >= 0
    hotspot_detections = count_combinations(
        (
            detection_hotspots[detection_at_hotspot],
            detection_weeks[detection_at_hotspot],
            detection_species[detection_at_hotspot],
        ),
        (number_of_hotspots, NUMBER_OF_WEEKS, number_of_species),
    )

    # Smooth across neighboring weeks
    region_checklists = pool_neighboring_weeks(region_checklists, week_window, week_axis=0)
    region_detections = pool_neighboring_weeks(region_detections, week_window, week_axis=0)
    hotspot_checklists = pool_neighboring_weeks(hotspot_checklists, week_window, week_axis=1)
    hotspot_detections = pool_neighboring_weeks(hotspot_detections, week_window, week_axis=1)

    # Region-wide detection rate for each (week, species); 0 for weeks with no checklists
    region_probabilities = shrink_toward_prior(region_detections, region_checklists[:, None], 0.0, 0.0)

    # Hotspot rates, shrunk toward the region-wide rate for the same week.
    # The [None, :, :] and [:, :, None] add a length-1 axis so numpy can line up the shapes.
    hotspot_probabilities = shrink_toward_prior(
        hotspot_detections,
        hotspot_checklists[:, :, None],
        region_probabilities[None, :, :],
        prior_strength,
    )
    return hotspot_probabilities, hotspot_checklists


def print_summary(tables):
    """Prints how well supported each hotspot is, and how many species a visit finds."""
    expected_species_per_visit = tables.probabilities.sum(axis=2)  # sum over species
    print(
        "\n  {:45s} {:>10s} {:>12s}   {}".format(
            "Hotspot", "checklists", "fewest/week", "best week (expected species per visit)"
        )
    )
    for index in range(tables.number_of_hotspots()):
        hotspot = tables.hotspots[index]
        best_week = int(expected_species_per_visit[index].argmax())
        print(
            "  {:45s} {:10d} {:12.0f}   week {:2d} ({:.1f})".format(
                hotspot["name"][:45],
                hotspot["number_of_checklists"],
                tables.checklist_counts[index].min(),
                best_week,
                expected_species_per_visit[index, best_week],
            )
        )
    sparse_cells = int((tables.checklist_counts < SPARSE_CHECKLIST_COUNT).sum())
    if sparse_cells > 0:
        print(
            "\n  NOTE: {} hotspot-weeks have fewer than {} checklists; those estimates lean on the region-wide prior.".format(
                sparse_cells, SPARSE_CHECKLIST_COUNT
            )
        )


def print_rarity_summary(alert_settings, birds_per_hotspot, hotspots, number_of_years):
    """Prints a short summary of the rare species and where they turned up."""
    rare_species = alert_settings["rare_species"]
    arrivals = sum(species["arrivals_per_year"] for species in rare_species)
    print(
        "\n  {} rare species (at least {:.0%} of records flagged by eBird's filters); about {:.0f} rare birds "
        "per year at our hotspots".format(len(rare_species), RARE_IF_SHARE_FLAGGED_AT_LEAST, arrivals)
    )
    order = numpy.argsort(-birds_per_hotspot)
    print("  Hotspots with the most rare birds per year:")
    for index in order[:5]:
        if birds_per_hotspot[index] > 0:
            print("    {:45s} {:5.1f}".format(hotspots[index]["name"][:45], birds_per_hotspot[index] / number_of_years))


def print_stay_summary(stay_measurements, birds, observations):
    """Prints how long rare birds were still reported (all of it is in stay_measurements.json)."""
    print(
        "\n  Rare records: {:,} in the region, {:,} of them at our hotspots ({:.0%} left out)".format(
            stay_measurements["rare_records_in_region"],
            stay_measurements["rare_records_at_our_hotspots"],
            1 - stay_measurements["rare_records_at_our_hotspots"] / max(stay_measurements["rare_records_in_region"], 1),
        )
    )
    print("  Share of rare birds STILL REPORTED n nights after the first report, for each definition of one bird")
    print(
        "  {:>22s} {:>7s} {:>9s}".format("new bird after silence", "birds", "censored")
        + "".join("{:>7s}".format("n=" + str(nights)) for nights in NIGHTS_TO_REPORT)
        + "   1-to-7 drop   reports/day  reports/week"
    )
    for gap, measurement in stay_measurements["by_gap_definition"].items():
        line = "  {:>17s} days {:7d} {:9d}".format(gap, measurement["number_of_birds"], measurement["number_censored"])
        for nights in NIGHTS_TO_REPORT:
            share = measurement["share_still_reported_after_nights"][str(nights)]["share"]
            line += "{:>7s}".format("-" if share is None else "{:.2f}".format(share))
        for value in [
            measurement["drop_from_1_to_7_nights"],
            measurement["daily_report_rate"],
            measurement["weekly_report_rate"],
        ]:
            line += "{:>14s}".format("-" if value is None else "{:.3f}".format(value))
        print(line)
        if measurement["fit"] is not None:
            fit = measurement["fit"]
            types = []
            for j in range(len(fit["fractions"])):
                types.append(
                    "{:.0%} stay each night w.p. {:.3f} (each week {:.3f})".format(
                        fit["fractions"][j], fit["nightly_stay_probabilities"][j], fit["weekly_stay_probabilities"][j]
                    )
                )
            print("  {:>27s}fit: {}".format("", "; ".join(types)))
    print(
        "  Daily steps worth considering here (1-to-7 drop >= {} for every definition)? {}".format(
            DAILY_STEPS_IF_DROP_AT_LEAST,
            "yes" if stay_measurements["drop_at_least_threshold_for_every_definition"] else "no",
        )
    )

    # The species with the most birds: how long they were typically still reported
    birds_of_species = {}
    for bird in birds:
        birds_of_species.setdefault(bird.species, []).append(bird.nights_reported())
    most = sorted(birds_of_species, key=lambda species: -len(birds_of_species[species]))[:10]
    print("  Species with the most rare birds (main definition): birds, median nights reported, share of one-day birds")
    for species in most:
        nights = numpy.array(birds_of_species[species])
        print(
            "    {:32s} {:5d} {:6.0f} {:7.0%}".format(
                observations.species_list[species]["common_name"][:32],
                len(nights),
                numpy.median(nights),
                (nights == 0).mean(),
            )
        )


CHECKLISTS_FILE_NAME = "checklists.csv.gz"


def compute_checklists(ebd_filename, sampling_filename, output_folder, counties, first_year, last_year, hotspot_rows):
    """Writes every checklist at our hotspots with what was found (--checklists-only).

    The real-data replay (experiments/replay.py) needs real checklists rather than the table: the held-out year's
    checklists stand in for the world. This writes one row per visit (a birder's copy of a kept checklist), with
    the observer, date, start time, minutes, hotspot, the kept checklist it belongs to, and that checklist's
    countable species. A shared group checklist appears once per birder, all rows pointing to the one kept copy, so
    a test can follow each birder while counting the checklist once. Nothing else is written, so a tables folder
    that experiments are reading is never touched.
    """
    start_time = time.time()
    hotspot_number_of_locality = {}
    for index in range(len(hotspot_rows)):
        hotspot_number_of_locality[hotspot_rows[index]["locality_id"]] = index
    print("Reading checklists from", sampling_filename)
    checklist_number_of_event, checklist_weeks, checklist_localities, hotspot_info, visits = read_checklists(
        sampling_filename, counties, first_year, last_year, visit_localities=set(hotspot_number_of_locality)
    )
    print("Reading observations from", ebd_filename)
    observations = read_observations(
        ebd_filename, checklist_number_of_event, counties, first_year, last_year, hotspot_number_of_locality
    )
    detection_checklists, detection_species = remove_duplicate_detections(
        observations.detection_checklists, observations.detection_species, observations.number_of_species()
    )
    # Only the detections on checklists at our hotspots (numpy.isin picks them out of tens of millions)
    kept = numpy.array(sorted(set(visit[5] for visit in visits)), dtype=numpy.int64)
    keep = numpy.isin(detection_checklists, kept)
    species_on_checklist = {}
    for checklist, species in zip(detection_checklists[keep].tolist(), detection_species[keep].tolist()):
        species_on_checklist.setdefault(checklist, []).append(observations.species_list[species]["common_name"])
    rows = []
    for observer, date, start_minutes, minutes, locality, checklist in visits:
        rows.append(
            [
                observer,
                date,
                start_minutes,
                minutes,
                locality,
                checklist,
                ";".join(sorted(species_on_checklist.get(checklist, []))),
            ]
        )
    os.makedirs(output_folder, exist_ok=True)
    write_csv_rows(
        os.path.join(output_folder, CHECKLISTS_FILE_NAME),
        ["observer", "date", "start_minutes", "minutes", "locality", "checklist", "species"],
        rows,
    )
    write_json(
        os.path.join(output_folder, "checklists.json"),
        {
            **run_record(),
            "what": "every visit (a birder's copy of a kept checklist) at our hotspots, with the checklist's species",
            "ebd_file": ebd_filename,
            "first_year": first_year,
            "last_year": last_year,
            "number_of_hotspots": len(hotspot_rows),
            "visits": len(rows),
            "kept_checklists": int(len(kept)),
        },
    )
    print(
        "Wrote {:,} visits ({:,} kept checklists) to {}/ in {:.1f} seconds".format(
            len(rows), len(kept), output_folder, time.time() - start_time
        )
    )
    return rows


def compute(
    ebd_filename,
    sampling_filename,
    output_folder,
    counties=None,
    first_year=None,
    last_year=None,
    min_checklists=MIN_CHECKLISTS,
    hotspot_rows=None,
    week_window=WEEK_WINDOW,
    prior_strength=PRIOR_STRENGTH,
):
    """Reads the eBird files, builds the tables, and writes them out.

    hotspot_rows: None (choose hotspots with at least min_checklists checklists), or the rows of a
                  hotspots.csv listing exactly which hotspots to use
    """
    if counties is None:
        counties = parse_counties(DEFAULT_COUNTIES)
    start_time = time.time()

    print("Reading checklists from", sampling_filename)
    checklist_number_of_event, checklist_weeks, checklist_localities, hotspot_info, visits = read_checklists(
        sampling_filename, counties, first_year, last_year
    )
    print("  kept {:,} complete checklists ({:,} hotspots)".format(len(checklist_weeks), len(hotspot_info)))
    if len(checklist_weeks) == 0:
        raise ValueError("No checklists passed the filters. Check --counties and the year range.")

    chosen_hotspots = choose_hotspots(hotspot_info, min_checklists, hotspot_rows)
    if len(chosen_hotspots) == 0:
        raise ValueError("No hotspots were chosen. Check --hotspots-from or --min-checklists.")
    print("  using {} hotspots".format(len(chosen_hotspots)))
    hotspot_number_of_locality = {}
    for index in range(len(chosen_hotspots)):
        hotspot_number_of_locality[chosen_hotspots[index]] = index
    checklist_hotspots = []
    for locality in checklist_localities:
        checklist_hotspots.append(hotspot_number_of_locality.get(locality, -1))

    print("Reading observations from", ebd_filename)
    observations = read_observations(
        ebd_filename, checklist_number_of_event, counties, first_year, last_year, hotspot_number_of_locality
    )
    number_of_species = observations.number_of_species()
    print(
        "  {:,} detections on kept checklists; {} species recorded in the region".format(
            len(observations.detection_checklists), number_of_species
        )
    )
    if len(observations.detection_checklists) == 0:
        raise ValueError("No countable species were found on the kept checklists.")

    detection_checklists, detection_species = remove_duplicate_detections(
        observations.detection_checklists, observations.detection_species, number_of_species
    )
    probabilities, checklist_counts = build_probability_tables(
        checklist_weeks,
        checklist_hotspots,
        detection_checklists,
        detection_species,
        len(chosen_hotspots),
        number_of_species,
        week_window,
        prior_strength,
    )

    # The detection table lists every species detected on at least one kept checklist (rare ones
    # too: they are taken out when a planning problem is set up), in taxonomic order
    in_table = numpy.bincount(detection_species, minlength=number_of_species) > 0
    species_order = sorted(range(number_of_species), key=lambda s: observations.species_list[s]["taxonomic_order"])
    table_columns = []
    species = []
    for s in species_order:
        if in_table[s]:
            table_columns.append(s)
            species.append(
                {
                    "common_name": observations.species_list[s]["common_name"],
                    "scientific_name": observations.species_list[s]["scientific_name"],
                }
            )
    probabilities = probabilities[:, :, table_columns]

    # Rare species and the alert model
    if first_year is not None and last_year is not None:
        number_of_years = last_year - first_year + 1
    else:
        number_of_years = observations.largest_year - observations.smallest_year + 1
    is_rare = find_rare_species(observations)
    first_data_day = datetime.date(first_year or observations.smallest_year, 1, 1).toordinal()
    last_data_day = datetime.date(last_year or observations.largest_year, 12, 31).toordinal()
    birds_by_gap, stay_measurements = measure_all_gap_definitions(
        observations,
        is_rare,
        [hotspot_info[locality]["latitude"] for locality in chosen_hotspots],
        [hotspot_info[locality]["longitude"] for locality in chosen_hotspots],
        first_data_day,
        last_data_day,
        number_of_years,
    )
    birds = birds_by_gap[NEW_BIRD_AFTER_DAYS]
    birds_per_species, birds_per_hotspot, arrival_week_counts = rare_bird_counts(
        birds, number_of_species, len(chosen_hotspots)
    )
    alert_settings = make_alert_settings(
        observations,
        is_rare,
        birds_per_species,
        birds_per_hotspot,
        arrival_week_counts,
        chosen_hotspots,
        number_of_years,
        stay_measurements["by_gap_definition"][str(NEW_BIRD_AFTER_DAYS)],
    )

    metadata = dict(run_record())  # when, the command, the code commit
    metadata.update(
        {
            "source": "eBird Basic Dataset",
            "ebd_file": ebd_filename,
            "sampling_file": sampling_filename,
            "built_on": datetime.date.today().isoformat(),
            "counties": counties if len(counties) > 0 else "all",
            "first_year": first_year,
            "last_year": last_year,
            "number_of_years": number_of_years,
            "number_of_checklists": len(checklist_weeks),
            "hotspots": "listed in a hotspots.csv"
            if hotspot_rows is not None
            else "at least {} complete checklists".format(min_checklists),
            "max_duration_minutes": MAX_DURATION_MINUTES,
            "max_distance_km": MAX_DISTANCE_KM,
            "max_observers": MAX_OBSERVERS,
            "week_window": week_window,
            "prior_strength": prior_strength,
            "rare_if_share_flagged_at_least": RARE_IF_SHARE_FLAGGED_AT_LEAST,
            "number_of_rare_species": int(sum(is_rare)),
            "same_bird_km": SAME_BIRD_KM,
            "same_bird_days": SAME_BIRD_DAYS,
            "new_bird_after_days": NEW_BIRD_AFTER_DAYS,
            "dropped_parent_hotspots": sorted(DROPPED_PARENT_HOTSPOTS)
            if hotspot_rows is None
            else "not used (hotspots listed)",
            "no_road_access_hotspots": sorted(NO_ROAD_ACCESS_HOTSPOTS)
            if hotspot_rows is None
            else "not used (hotspots listed)",
            "restricted_name_words": RESTRICTED_NAME_WORDS if hotspot_rows is None else "not used (hotspots listed)",
        }
    )
    hotspots = [hotspot_info[locality] for locality in chosen_hotspots]
    tables = Tables(probabilities, checklist_counts, hotspots, species, metadata)
    save_tables(tables, output_folder)
    write_json(os.path.join(output_folder, ALERTS_FILE_NAME), alert_settings)
    write_csv_rows(
        os.path.join(output_folder, "species_rarity.csv"),
        [
            "common_name",
            "scientific_name",
            "records",
            "records_flagged",
            "share_flagged",
            "rare",
            "rare_birds_per_year_at_our_hotspots",
            "in_detection_table",
        ],
        species_rarity_rows(observations, is_rare, birds_per_species, in_table, number_of_years),
    )
    write_json(os.path.join(output_folder, STAY_MEASUREMENTS_FILE_NAME), stay_measurements)
    write_csv_rows(
        os.path.join(output_folder, RARE_BIRD_STAYS_FILE_NAME),
        [
            "new_bird_after_days",
            "common_name",
            "locality_id",
            "first_found_at",
            "first_report",
            "last_report",
            "nights_reported",
            "days_with_reports",
            "censored",
            "report_nights",
        ],
        rare_bird_rows(birds_by_gap, observations, hotspots),
    )

    print_summary(tables)
    print_rarity_summary(alert_settings, birds_per_hotspot, hotspots, number_of_years)
    print_stay_summary(stay_measurements, birds, observations)
    print("\nWrote tables to {}/ in {:.1f} seconds".format(output_folder, time.time() - start_time))
    return tables


def main():
    parser = argparse.ArgumentParser(
        description="Build p(detect species | hotspot, week) tables from an eBird Basic Dataset download."
    )
    parser.add_argument("ebd_file", help="EBD observations file (.txt, .txt.gz, or .zip)")
    parser.add_argument("sampling_file", help="EBD sampling event file (.txt, .txt.gz, or .zip)")
    parser.add_argument("output_folder", help="folder to write the tables to")
    parser.add_argument(
        "--counties",
        default=DEFAULT_COUNTIES,
        help="'all', a group name ({}), or comma-separated county codes (default: %(default)s)".format(
            ", ".join(COUNTY_GROUPS.keys())
        ),
    )
    parser.add_argument("--first-year", type=int, default=None, help="earliest year to use (inclusive)")
    parser.add_argument("--last-year", type=int, default=None, help="latest year to use (inclusive)")
    parser.add_argument(
        "--min-checklists",
        type=int,
        default=MIN_CHECKLISTS,
        help="use every hotspot with at least this many complete checklists (default: %(default)s)",
    )
    parser.add_argument(
        "--hotspots-from",
        default=None,
        help="a hotspots.csv (e.g. from the training tables folder) listing exactly which hotspots to use",
    )
    parser.add_argument(
        "--week-window",
        type=int,
        default=WEEK_WINDOW,
        help="pool checklists from +/- this many weeks (default: %(default)s)",
    )
    parser.add_argument(
        "--prior-strength",
        type=float,
        default=PRIOR_STRENGTH,
        help="strength of the shrinkage prior, in checklists (default: %(default)s)",
    )
    parser.add_argument(
        "--checklists-only",
        action="store_true",
        help="do not build tables: only write checklists.csv.gz (every checklist at the "
        "--hotspots-from hotspots, with its species) to output_folder",
    )
    arguments = parser.parse_args()

    hotspot_rows = None
    if arguments.hotspots_from is not None:
        hotspot_rows = read_csv_rows(arguments.hotspots_from)
    if arguments.checklists_only:
        if hotspot_rows is None:
            raise SystemExit("--checklists-only needs --hotspots-from (the hotspots of the tables they are for)")
        compute_checklists(
            arguments.ebd_file,
            arguments.sampling_file,
            arguments.output_folder,
            parse_counties(arguments.counties),
            arguments.first_year,
            arguments.last_year,
            hotspot_rows,
        )
        return

    compute(
        arguments.ebd_file,
        arguments.sampling_file,
        arguments.output_folder,
        counties=parse_counties(arguments.counties),
        first_year=arguments.first_year,
        last_year=arguments.last_year,
        min_checklists=arguments.min_checklists,
        hotspot_rows=hotspot_rows,
        week_window=arguments.week_window,
        prior_strength=arguments.prior_strength,
    )


if __name__ == "__main__":
    main()
