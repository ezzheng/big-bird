"""Everything the planner reads, with its checks, and the writers for the same file formats.

Three kinds of input:

1. The user profile (experiments/profiles/*.json): home, travel mode, money and time.
2. The probability tables, a folder made by pipeline/build_tables.py (report Sec. 3.1):
   detection_probabilities.npy is p(detect species | one visit, hotspot, week) with shape (hotspots, 52, species);
   checklist_counts.npy is the number of checklists behind each hotspot-week; hotspots.csv and species.csv number
   the rows and columns; metadata.json says how they were built; alerts.json is the alert model (bigbird/alerts.py).
   The detection table includes rare species; those alerts.json calls rare are removed when a planning problem is
   set up (remove_species) and are found only through alerts.
3. The road times (data/travel/), saved by pipeline/fetch_travel_times.py from openrouteservice; a home added later
   is written by bigbird/road_times.py (Sec. 3.2).

Each format is written here too (save_tables, save_travel_matrix), so it is defined once. The situation file is read
in bigbird/situation.py.
"""

import csv
import datetime
import gzip
import json
import math
import os
import threading

import numpy

NUMBER_OF_WEEKS = 52  # one decision per week; week 0 is Jan 1-7
STAY_HOME = -1  # the "action number" for not taking a trip this week
COST_TOLERANCE = 1e-9  # small tolerance when comparing dollars, so rounding never blocks a trip


# How the birder gets around (a profile's "travel_mode"). For each mode:
#   cost_per_km:          dollars per km travelled
#   fixed_cost_per_trip:  dollars per trip whatever the distance (parking, food)
#   speed_kmh:            average door-to-door speed, used only by the straight-line estimate
#   max_one_way_km:       hotspots farther than this by road are out of reach (None for no limit; 25 km by bike is
#                         assumed)
#   ors_profile:          the openrouteservice routing profile with this mode's road times
TRAVEL_MODES = {
    "car": {
        "cost_per_km": 0.40,
        "fixed_cost_per_trip": 10.0,
        "speed_kmh": 50.0,
        "max_one_way_km": None,
        "ors_profile": "driving-car",
    },
    "bike": {
        "cost_per_km": 0.05,
        "fixed_cost_per_trip": 5.0,
        "speed_kmh": 15.0,
        "max_one_way_km": 25.0,
        "ors_profile": "cycling-regular",
    },
}


# Report Sec. 3.2: with no road time, road km = 1.3 x straight-line km (a common rule of thumb), time = km / speed_kmh.
ROAD_DISTANCE_FACTOR = 1.3


# Where pipeline/fetch_travel_times.py saves the road times (one .npz and one .json per ORS profile)
DEFAULT_TRAVEL_FOLDER = "data/travel"


# The most outings in one week, the most that real birders' checklists support. A profile's outings_per_week, and a
# week's own number, are 1 to this.
MOST_OUTINGS_A_WEEK = 3


# The default profile: a Stanford student with a car and no money limit. experiments/profiles/stanford_car_budget.json
# is the same with $400 a year.
DEFAULT_PROFILE = {
    "name": "Stanford birder (car)",
    "home_latitude": 37.4275,
    "home_longitude": -122.1697,
    "travel_mode": "car",  # how the birder gets around: "car" or "bike"
    "annual_budget_dollars": None,  # dollars for the year; None (null in JSON) for no money limit
    "outing_hours_limit": 8.0,  # most hours one outing may take, door to door; None for no limit
    "hours_birding_per_visit": 1.5,  # the median eBird checklist lasts 60 minutes, the mean 76
    "max_stops_per_outing": 3,  # most hotspots on one outing (bigbird/outings.py); 1 to 3
    "max_distance_from_home_km": None,  # bird only within this many km of home (straight line); None for anywhere
    "outings_per_week": 1,  # 1 to MOST_OUTINGS_A_WEEK; the outings of one week never share a hotspot
    "travel_folder": DEFAULT_TRAVEL_FOLDER,  # where the road times are saved
}


class UserProfile:
    """A user profile: the settings of DEFAULT_PROFILE as attributes, checked."""

    def __init__(self, values):
        self.name = values["name"]
        self.home_latitude = float(values["home_latitude"])
        self.home_longitude = float(values["home_longitude"])
        self.travel_mode = values["travel_mode"]
        self.annual_budget_dollars = values["annual_budget_dollars"]
        if self.annual_budget_dollars is not None:
            self.annual_budget_dollars = float(self.annual_budget_dollars)
        self.outing_hours_limit = values["outing_hours_limit"]
        self.hours_birding_per_visit = float(values["hours_birding_per_visit"])
        self.max_stops_per_outing = values["max_stops_per_outing"]
        self.max_distance_from_home_km = values["max_distance_from_home_km"]
        self.travel_folder = values["travel_folder"]
        self.outings_per_week = values["outings_per_week"]

        if self.travel_mode not in TRAVEL_MODES:
            raise ValueError(
                "unknown travel_mode '{}'; choose from {}".format(self.travel_mode, list(TRAVEL_MODES.keys()))
            )
        if self.annual_budget_dollars is not None and self.annual_budget_dollars < 0:
            raise ValueError("annual_budget_dollars must be at least 0")
        if self.max_distance_from_home_km is not None and self.max_distance_from_home_km <= 0:
            raise ValueError("max_distance_from_home_km must be positive (or null for no limit)")
        if self.outing_hours_limit is not None and self.outing_hours_limit <= 0:
            raise ValueError("outing_hours_limit must be positive (or null for no limit)")
        if not isinstance(self.max_stops_per_outing, int) or not 1 <= self.max_stops_per_outing <= 3:
            raise ValueError("max_stops_per_outing must be 1, 2 or 3")
        # True and False count as integers in Python, so they are excluded by name.
        if isinstance(self.outings_per_week, bool) or self.outings_per_week not in range(1, MOST_OUTINGS_A_WEEK + 1):
            raise ValueError(
                "outings_per_week must be 1 to {}, not {}".format(
                    MOST_OUTINGS_A_WEEK, json.dumps(self.outings_per_week)
                )
            )


def load_profile(filename=None):
    """Reads a profile from a JSON file, or returns the default profile when no file is given.

    Settings missing from the file keep their default value. An unknown setting raises ValueError.
    """
    values = dict(DEFAULT_PROFILE)
    if filename is not None:
        with open(filename, encoding="utf-8") as f:
            try:
                from_file = json.load(f)
            except json.JSONDecodeError as error:
                raise ValueError("profile {} is not valid JSON ({})".format(filename, error)) from None
        if not isinstance(from_file, dict):
            raise ValueError("profile {} must be one JSON object {{...}}".format(filename))
        for key in from_file:
            if key not in DEFAULT_PROFILE:
                raise ValueError(
                    "unknown setting '{}' in {}; allowed settings are {}".format(
                        key, filename, list(DEFAULT_PROFILE.keys())
                    )
                )
        values.update(from_file)
    try:
        return UserProfile(values)
    except (TypeError, ValueError) as error:
        raise ValueError("profile {}: {}".format(filename or "(default)", error)) from None


def open_csv(filename, mode):
    """Opens a CSV file to read ("r") or write ("w"); a name ending in ".gz" is gzip-compressed."""
    if filename.endswith(".gz"):
        return gzip.open(filename, mode + "t", newline="", encoding="utf-8")
    return open(filename, mode, newline="", encoding="utf-8")


def read_csv_rows(filename):
    """Reads a CSV file into a list of dicts, one per row, keyed by column name."""
    with open_csv(filename, "r") as f:
        return list(csv.DictReader(f))


def read_json(filename):
    with open(filename, encoding="utf-8") as f:
        return json.load(f)


def year_and_week(date_string):
    """Converts a date such as "2025-03-01" to (year, week 0..51).

    Week 0 is Jan 1-7, week 1 is Jan 8-14, and so on; the last week (51) also takes Dec 30 and 31.
    """
    date = datetime.date.fromisoformat(date_string)
    day_of_year = date.timetuple().tm_yday  # 1 .. 366
    week = min((day_of_year - 1) // 7, NUMBER_OF_WEEKS - 1)
    return date.year, week


def day_number(date_string):
    """The date's day number (Python's ordinal), so that the difference of two is the days between them."""
    return datetime.date.fromisoformat(date_string).toordinal()


def distance_km(latitude_1, longitude_1, latitude_2, longitude_2):
    earth_radius_km = 6371.0
    phi_1 = math.radians(latitude_1)
    phi_2 = math.radians(latitude_2)
    delta_phi = math.radians(latitude_2 - latitude_1)
    delta_lambda = math.radians(longitude_2 - longitude_1)
    a = math.sin(delta_phi / 2) ** 2 + math.cos(phi_1) * math.cos(phi_2) * math.sin(delta_lambda / 2) ** 2
    return 2 * earth_radius_km * math.asin(math.sqrt(a))


class Tables:
    """The probability tables of one region, as held in a tables folder.

    Attributes:
        probabilities: array (hotspots, weeks, species) of detection probabilities for one visit.
        checklist_counts: array (hotspots, weeks).
        hotspots: dicts with locality_id, name, county, latitude, longitude, number_of_checklists.
        species: dicts with common_name, scientific_name.
        metadata: how the tables were built.
    """

    def __init__(self, probabilities, checklist_counts, hotspots, species, metadata):
        number_of_hotspots, number_of_weeks, number_of_species = probabilities.shape
        if number_of_weeks != NUMBER_OF_WEEKS:
            raise ValueError("expected {} weeks, found {}".format(NUMBER_OF_WEEKS, number_of_weeks))
        if len(hotspots) != number_of_hotspots or len(species) != number_of_species:
            raise ValueError("the hotspot/species lists do not match the probability table's shape")
        if probabilities.min() < 0 or probabilities.max() > 1:
            raise ValueError("detection probabilities must be between 0 and 1")

        self.probabilities = probabilities
        self.checklist_counts = checklist_counts
        self.hotspots = hotspots
        self.species = species
        self.metadata = metadata

    def number_of_hotspots(self):
        return len(self.hotspots)

    def number_of_species(self):
        return len(self.species)

    def species_names(self):
        return [species["common_name"] for species in self.species]

    def locality_ids(self):
        return [hotspot["locality_id"] for hotspot in self.hotspots]


def load_tables(folder):
    """Loads Tables from a folder written by save_tables."""
    probabilities = numpy.load(os.path.join(folder, "detection_probabilities.npy"))
    checklist_counts = numpy.load(os.path.join(folder, "checklist_counts.npy"))

    hotspots = []
    for row in read_csv_rows(os.path.join(folder, "hotspots.csv")):
        hotspots.append(
            {
                "locality_id": row["locality_id"],
                "name": row["name"],
                "county": row["county"],
                "latitude": float(row["latitude"]),
                "longitude": float(row["longitude"]),
                "number_of_checklists": int(float(row["number_of_checklists"])),
            }
        )
        for column in ("visit_hours", "reference_minutes"):  # optional, see OPTIONAL_HOTSPOT_COLUMNS
            if row.get(column) not in (None, ""):
                hotspots[-1][column] = float(row[column])
        for column in LIST_HOTSPOT_COLUMNS:  # optional (a compact model's stops)
            if row.get(column) not in (None, ""):
                hotspots[-1][column] = json.loads(row[column])

    species = []
    for row in read_csv_rows(os.path.join(folder, "species.csv")):
        species.append({"common_name": row["common_name"], "scientific_name": row["scientific_name"]})

    metadata_file = os.path.join(folder, "metadata.json")
    metadata = read_json(metadata_file) if os.path.exists(metadata_file) else {}
    return Tables(probabilities, checklist_counts, hotspots, species, metadata)


def remove_species(tables, names_to_remove):
    """The same tables without some species; names not in the tables are ignored.

    Used to take rare species out of the detection table, since they are found only through alerts.
    """
    names_to_remove = set(names_to_remove)
    kept_columns = []
    for index in range(tables.number_of_species()):
        if tables.species[index]["common_name"] not in names_to_remove:
            kept_columns.append(index)
    return Tables(
        tables.probabilities[:, :, kept_columns],
        tables.checklist_counts,
        tables.hotspots,
        [tables.species[index] for index in kept_columns],
        tables.metadata,
    )


# Road times and distances (report Sec. 3.2). They come from openrouteservice (ORS): pipeline/fetch_travel_times.py
# downloads them once, and this module only reads the saved files. One travel matrix is saved per ORS profile
# (driving-car, cycling-regular), with seconds[i, j] and kilometers[i, j] from location i to location j. Locations are
# hotspots (eBird locality ids) and homes (home_location_id). Both directions are stored because they differ, and a
# pair ORS could not route is nan.
#
# A missing road time falls back to the straight-line estimate (ROAD_DISTANCE_FACTOR), and the leg is marked
# estimated. The saved Bay Area matrices have every pair, so the fallback is used only for a place that is not a
# hotspot (an alert given by coordinates), a home not yet in the matrix (bigbird/road_times.py adds it), and the
# tests' toy world.

ATTRIBUTION = "Travel times: openrouteservice.org by HeiGIT | Map data (c) OpenStreetMap contributors"
HOME_DECIMALS = 2  # homes are rounded to 2 decimals of latitude and longitude, about 1 km


def home_location_id(latitude, longitude):
    """The name of a home in a travel matrix, e.g. "home:37.43,-122.17".

    Homes are rounded to about 1 km before they are sent to ORS, so the exact address never leaves this computer, and
    every profile whose home rounds to the same point uses the same rows.
    """
    return "home:{:.{d}f},{:.{d}f}".format(latitude, longitude, d=HOME_DECIMALS)


def travel_matrix_files(folder, ors_profile):
    """The (arrays, metadata) files of one saved travel matrix."""
    return os.path.join(folder, ors_profile + ".npz"), os.path.join(folder, ors_profile + ".json")


class TravelMatrix:
    """Road times and distances for one ORS profile.

    Attributes:
        location_ids: one name per row and column (hotspot locality ids and home ids).
        seconds, kilometers: arrays [from, to], nan where ORS found no route.
        metadata: saved next to the arrays (ORS profile, date, coordinates sent).
    """

    def __init__(self, location_ids, seconds, kilometers, metadata):
        self.location_ids = list(location_ids)
        self.seconds = numpy.asarray(seconds, dtype=float)
        self.kilometers = numpy.asarray(kilometers, dtype=float)
        self.metadata = metadata
        self.index_of_id = {}
        for index in range(len(self.location_ids)):
            self.index_of_id[self.location_ids[index]] = index


# A home being added and the planner can use the same files. The lock keeps a reader from seeing a new list of places
# with the previous arrays, or the other way around.
_travel_matrix_lock = threading.Lock()


def load_travel_matrix(folder, ors_profile):
    """Reads a saved TravelMatrix, or returns None when the folder has none for this profile."""
    arrays_file, metadata_file = travel_matrix_files(folder, ors_profile)
    with _travel_matrix_lock:
        if not os.path.exists(arrays_file) or not os.path.exists(metadata_file):
            return None
        with open(metadata_file, encoding="utf-8") as f:
            metadata = json.load(f)
        with numpy.load(arrays_file) as arrays:
            seconds = numpy.array(arrays["seconds"], dtype=float)
            kilometers = numpy.array(arrays["kilometers"], dtype=float)
    return TravelMatrix(metadata["location_ids"], seconds, kilometers, metadata)


def distance_km_between_all(latitudes, longitudes):
    """Straight-line km between every pair of points, as an array [i, j]; distance_km's formula over arrays."""
    earth_radius_km = 6371.0
    phi = numpy.radians(numpy.asarray(latitudes, dtype=float))
    lam = numpy.radians(numpy.asarray(longitudes, dtype=float))
    delta_phi = phi[None, :] - phi[:, None]
    delta_lambda = lam[None, :] - lam[:, None]
    a = (
        numpy.sin(delta_phi / 2) ** 2
        + numpy.cos(phi)[:, None] * numpy.cos(phi)[None, :] * numpy.sin(delta_lambda / 2) ** 2
    )
    return 2 * earth_radius_km * numpy.arcsin(numpy.sqrt(numpy.minimum(a, 1.0)))


def leg_arrays(matrix, mode, location_ids, latitudes, longitudes):
    """Every leg between a list of places by one mode: the matrix where it has the pair, else the straight-line estimate.

    Args:
        matrix: a TravelMatrix for this mode, or None.
        mode: a key of TRAVEL_MODES.
        location_ids, latitudes, longitudes: one entry per place (hotspots and the home).

    Returns:
        Arrays [from, to] of (road hours, road km, True where the numbers came from the matrix).
    """
    road_km = ROAD_DISTANCE_FACTOR * distance_km_between_all(latitudes, longitudes)
    hours = road_km / TRAVEL_MODES[mode]["speed_kmh"]
    from_matrix = numpy.zeros(road_km.shape, dtype=bool)
    if matrix is None:
        return hours, road_km, from_matrix

    # The matrix's rows for the places it has.
    places = []
    rows = []
    for place in range(len(location_ids)):
        if location_ids[place] in matrix.index_of_id:
            places.append(place)
            rows.append(matrix.index_of_id[location_ids[place]])
    block = numpy.ix_(places, places)
    matrix_block = numpy.ix_(rows, rows)
    seconds = matrix.seconds[matrix_block]
    kilometers = matrix.kilometers[matrix_block]
    routed = ~numpy.isnan(seconds) & ~numpy.isnan(kilometers)
    hours[block] = numpy.where(routed, seconds / 3600, hours[block])
    road_km[block] = numpy.where(routed, kilometers, road_km[block])
    from_matrix[block] = routed
    return hours, road_km, from_matrix


# Writers for the same files, used by pipeline/ and by the tests' toy world.


def write_csv_rows(filename, header, rows):
    with open_csv(filename, "w") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        for row in rows:
            writer.writerow(row)


def write_json(filename, values):
    with open(filename, "w", encoding="utf-8") as f:
        json.dump(values, f, indent=2)


HOTSPOT_COLUMNS = ["index", "locality_id", "name", "county", "latitude", "longitude", "number_of_checklists"]
# Hub tables only (pipeline/build_hub_tables.py), each written when every hotspot has it. visit_hours is the median
# length of the hotspot's checklists. reference_minutes is the checklist length the chances are for, which the
# continental planner scales to a visit's length. members and member_names list the eBird hotspots a pooled stop
# stands for, busiest first, as JSON.
OPTIONAL_HOTSPOT_COLUMNS = ["visit_hours", "reference_minutes", "members", "member_names"]
LIST_HOTSPOT_COLUMNS = ("members", "member_names")


SPECIES_COLUMNS = ["index", "common_name", "scientific_name"]


def save_tables(tables, folder):
    """Saves Tables to a folder, creating it if needed."""
    os.makedirs(folder, exist_ok=True)
    numpy.save(os.path.join(folder, "detection_probabilities.npy"), tables.probabilities)
    numpy.save(os.path.join(folder, "checklist_counts.npy"), tables.checklist_counts)

    columns = HOTSPOT_COLUMNS + [
        column
        for column in OPTIONAL_HOTSPOT_COLUMNS
        if tables.hotspots and all(column in hotspot for hotspot in tables.hotspots)
    ]
    hotspot_rows = []
    for index in range(len(tables.hotspots)):
        hotspot = tables.hotspots[index]
        hotspot_rows.append(
            [index]
            + [
                json.dumps(list(hotspot[column]), ensure_ascii=False)
                if column in LIST_HOTSPOT_COLUMNS
                else hotspot[column]
                for column in columns[1:]
            ]
        )
    write_csv_rows(os.path.join(folder, "hotspots.csv"), columns, hotspot_rows)

    species_rows = []
    for index in range(len(tables.species)):
        species = tables.species[index]
        species_rows.append([index, species["common_name"], species["scientific_name"]])
    write_csv_rows(os.path.join(folder, "species.csv"), SPECIES_COLUMNS, species_rows)

    write_json(os.path.join(folder, "metadata.json"), tables.metadata)


def save_travel_matrix(folder, ors_profile, matrix):
    """Saves a TravelMatrix; the new files replace the old ones only after both are written."""
    os.makedirs(folder, exist_ok=True)
    arrays_file, metadata_file = travel_matrix_files(folder, ors_profile)
    temporary_arrays = arrays_file[:-4] + ".writing.npz"
    temporary_meta = metadata_file + ".writing"
    numpy.savez(temporary_arrays, seconds=matrix.seconds, kilometers=matrix.kilometers)
    metadata = dict(matrix.metadata)
    metadata["location_ids"] = matrix.location_ids
    with open(temporary_meta, "w", encoding="utf-8") as f:
        json.dump(metadata, f, indent=2)
        f.write("\n")
    with _travel_matrix_lock:
        os.replace(temporary_arrays, arrays_file)
        os.replace(temporary_meta, metadata_file)
