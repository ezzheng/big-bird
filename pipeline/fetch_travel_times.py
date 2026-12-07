"""Downloads road travel times between the homes and the regional hotspots from openrouteservice (Sec. 3.2).

The planner needs, for each travel mode, the road time and distance between every home and hotspot and between
hotspots. The 1.3x straight-line estimate is wrong where it matters most in the Bay Area: bridges that ban bikes, the
Santa Cruz Mountains, freeways. openrouteservice (ORS, openrouteservice.org, by HeiGIT) is a free router on
OpenStreetMap whose Matrix API returns times and distances between many places at once. This asks for every ordered
pair of the tables folder's hotspots and the birders' homes, by car (driving-car) and bike (cycling-regular), and
saves the result; the planner only reads the saved files (bigbird/inputs.py). Both directions are kept, since they
differ (one-way streets, hills on a bike). The matrices in data/travel/ have 320 hotspots plus the homes: the tables
now have 313, and the extra rows are never read.

The standard free plan (account.heigit.org/info/plans) allows 500 Matrix requests a day, 40 a minute, and 3,500
origin-destination pairs per request, on api.heigit.org (the old api.openrouteservice.org host has a tenth of that
quota). Requests are blocks of 50 origins x 70 destinations, one every 3 seconds (bigbird/road_times.py). After each
request the answers so far are saved to <ors_profile>.partial.npz, so if the quota runs out, running the same command
after it resets skips the finished requests.

Hotspot coordinates are public (eBird). Each home is rounded to about 1 km (2 decimals) before it is sent. The API key
is read from ORS_API_KEY and is never printed or saved.

--check-routes compares five saved routes with the OSRM public routers (routing.openstreetmap.de). OSRM is a different
router on the same OpenStreetMap data, so it is not an independent check of the map; the Google Maps column is left
blank for a lookup by hand.

Usage:
    ORS_API_KEY=... python -m pipeline.fetch_travel_times --tables data/tables/bay_area_2016_2024 [--profiles ...]
    ORS_API_KEY=... python -m pipeline.fetch_travel_times --add-home 37.39 -122.14
        (only the new home's legs, both directions; the rest is kept)
    python -m pipeline.fetch_travel_times --tables data/tables/bay_area_2016_2024 --check-routes   (no key needed)

Output, in --out (default data/travel; never committed): driving-car.npz / .json and cycling-regular.npz / .json.
"""

import argparse
import datetime
import glob
import json
import os
import time
import urllib.request

import numpy

from bigbird.inputs import (
    ATTRIBUTION,
    DEFAULT_TRAVEL_FOLDER,
    HOME_DECIMALS,
    ROAD_DISTANCE_FACTOR,
    TRAVEL_MODES,
    TravelMatrix,
    distance_km,
    home_location_id,
    load_profile,
    load_travel_matrix,
    read_csv_rows,
    save_travel_matrix,
)
from bigbird.road_times import (
    DESTINATIONS_PER_REQUEST,
    MAX_PAIRS_PER_REQUEST,
    ORIGINS_PER_REQUEST,
    SECONDS_BETWEEN_REQUESTS,
    add_home,
    make_ors_sender,
)


def rounded_home(latitude, longitude):
    """A home rounded to about 1 km: (latitude, longitude)."""
    return round(latitude, HOME_DECIMALS), round(longitude, HOME_DECIMALS)


def matrix_hours_and_km(matrix, from_id, to_id):
    """Road (hours, km) between two locations of a saved matrix, or None if it does not have them."""
    if from_id not in matrix.index_of_id or to_id not in matrix.index_of_id:
        return None
    i = matrix.index_of_id[from_id]
    j = matrix.index_of_id[to_id]
    if numpy.isnan(matrix.seconds[i, j]) or numpy.isnan(matrix.kilometers[i, j]):
        return None
    return matrix.seconds[i, j] / 3600, matrix.kilometers[i, j]


def travel_leg(matrix, mode, from_id, from_point, to_id, to_point):
    """One leg by one mode: from the road matrix, else ROAD_DISTANCE_FACTOR x the straight line.

    Args:
        matrix: a TravelMatrix for this mode, or None.
        from_id, to_id: location ids in the matrix.
        from_point, to_point: (latitude, longitude), for the straight-line estimate.

    Returns:
        (hours, road km, whether the numbers came from the matrix).
    """
    if matrix is not None:
        from_matrix = matrix_hours_and_km(matrix, from_id, to_id)
        if from_matrix is not None:
            hours, km = from_matrix
            return hours, km, True
    road_km = ROAD_DISTANCE_FACTOR * distance_km(from_point[0], from_point[1], to_point[0], to_point[1])
    return road_km / TRAVEL_MODES[mode]["speed_kmh"], road_km, False


API_KEY_VARIABLE = "ORS_API_KEY"
USER_AGENT = "bigbird-course-project"  # a generic client name, nothing about the user
OSRM_ROUTE_URL = "https://routing.openstreetmap.de/routed-{}/route/v1/driving/{},{};{},{}?overview=false"

# The five routes of --check-routes: (mode, destination locality id, why this route).
CHECK_ROUTES = [
    ("bike", "L216132", "Coyote Hills: across the Bay by the Dumbarton Bridge bike path"),
    ("bike", "L459755", "Pescadero Marsh: over the Santa Cruz Mountains"),
    ("car", "L109489", "Bodega Bay harbor: far, mostly freeway"),
    ("car", "L218324", "Pt. Reyes--Abbotts Lagoon: far, slow roads at the end"),
    ("bike", "L225431", "Hayward Regional Shoreline: the straight line follows the San Mateo Bridge, which bans bikes"),
]


def read_locations(tables_folder, profile_files):
    """The places to route between: every hotspot of the tables folder, then every distinct rounded home.

    Returns:
        (location ids, [(latitude, longitude)]).
    """
    location_ids = []
    points = []
    for row in read_csv_rows(os.path.join(tables_folder, "hotspots.csv")):
        location_ids.append(row["locality_id"])
        points.append((float(row["latitude"]), float(row["longitude"])))
    for filename in sorted(profile_files):
        profile = load_profile(filename)
        home_id = home_location_id(profile.home_latitude, profile.home_longitude)
        if home_id not in location_ids:
            location_ids.append(home_id)
            points.append(rounded_home(profile.home_latitude, profile.home_longitude))
    return location_ids, points


def request_blocks(
    number_of_locations, origins_per_request=ORIGINS_PER_REQUEST, destinations_per_request=DESTINATIONS_PER_REQUEST
):
    """Splits an n x n matrix into requests: [(origin indices, destination indices)], each pair in exactly one."""
    if origins_per_request * destinations_per_request > MAX_PAIRS_PER_REQUEST:
        raise ValueError("a request may have at most {} pairs".format(MAX_PAIRS_PER_REQUEST))
    blocks = []
    for origin_start in range(0, number_of_locations, origins_per_request):
        origins = list(range(origin_start, min(origin_start + origins_per_request, number_of_locations)))
        for destination_start in range(0, number_of_locations, destinations_per_request):
            destinations = list(
                range(destination_start, min(destination_start + destinations_per_request, number_of_locations))
            )
            blocks.append((origins, destinations))
    return blocks


def fetch_matrix(
    points, ors_profile, send, pause_seconds=SECONDS_BETWEEN_REQUESTS, sleep=time.sleep, progress_file=None
):
    """Downloads the whole matrix for one ORS profile.

    Args:
        points: [(latitude, longitude)].
        send: (ors_profile, request body) -> the ORS answer as a dict (make_ors_sender); tests pass a fake.
        sleep: waits between requests; tests pass one that does not wait.
        progress_file: None, or a .npz where the answers so far are saved after each request. If it exists for the
            same points, the requests it has are skipped.

    Returns:
        (seconds, kilometers, number of requests, number of pairs ORS could not route); a pair with no route is nan.
    """
    number_of_locations = len(points)
    seconds = numpy.full((number_of_locations, number_of_locations), numpy.nan)
    kilometers = numpy.full((number_of_locations, number_of_locations), numpy.nan)
    blocks = request_blocks(number_of_locations)
    done = numpy.zeros(len(blocks), dtype=bool)
    if progress_file is not None and os.path.exists(progress_file):
        saved = numpy.load(progress_file)
        if saved["points"].shape == numpy.array(points).shape and numpy.allclose(saved["points"], numpy.array(points)):
            seconds, kilometers, done = saved["seconds"], saved["kilometers"], saved["done"]
            print("  {}: resuming, {} of {} requests already saved".format(ors_profile, int(done.sum()), len(blocks)))
    requests_sent = 0
    for block_number in range(len(blocks)):
        if done[block_number]:
            continue
        origins, destinations = blocks[block_number]
        if requests_sent > 0:
            sleep(pause_seconds)
        requests_sent += 1
        locations = [[points[i][1], points[i][0]] for i in origins + destinations]  # ORS takes [longitude, latitude]
        body = {
            "locations": locations,
            "sources": list(range(len(origins))),
            "destinations": list(range(len(origins), len(origins) + len(destinations))),
            "metrics": ["duration", "distance"],
            "units": "km",
        }
        answer = send(ors_profile, body)
        for row in range(len(origins)):
            for column in range(len(destinations)):
                duration = answer["durations"][row][column]
                distance = answer["distances"][row][column]
                if duration is not None and distance is not None:
                    seconds[origins[row], destinations[column]] = duration
                    kilometers[origins[row], destinations[column]] = distance
        done[block_number] = True
        if progress_file is not None:
            numpy.savez(progress_file, points=numpy.array(points), seconds=seconds, kilometers=kilometers, done=done)
        print("  {}: request {} of {} done".format(ors_profile, block_number + 1, len(blocks)))
    unroutable = int(numpy.isnan(seconds).sum())
    return seconds, kilometers, len(blocks), unroutable


def compute(
    tables_folder, profile_files, output_folder, modes, send, pause_seconds=SECONDS_BETWEEN_REQUESTS, sleep=time.sleep
):
    """Downloads and saves the matrices for the given travel modes, skipping those already saved."""
    location_ids, points = read_locations(tables_folder, profile_files)
    homes = {}
    for index in range(len(location_ids)):
        if location_ids[index].startswith("home:"):
            homes[location_ids[index]] = list(points[index])
    print(
        "{} locations ({} hotspots, {} homes): {} requests per mode".format(
            len(points), len(points) - len(homes), len(homes), len(request_blocks(len(points)))
        )
    )
    matrices = {}
    for mode in modes:
        ors_profile = TRAVEL_MODES[mode]["ors_profile"]
        if load_travel_matrix(output_folder, ors_profile) is not None:
            print(
                "  {} is already saved in {}/; skipped (delete it to download again)".format(ors_profile, output_folder)
            )
            matrices[mode] = load_travel_matrix(output_folder, ors_profile)
            continue
        os.makedirs(output_folder, exist_ok=True)
        progress_file = os.path.join(output_folder, ors_profile + ".partial.npz")
        seconds, kilometers, number_of_requests, unroutable = fetch_matrix(
            points, ors_profile, send, pause_seconds, sleep, progress_file
        )
        metadata = {
            "source": "openrouteservice Matrix API v2",
            "ors_profile": ors_profile,
            "travel_mode": mode,
            "downloaded_on": datetime.date.today().isoformat(),
            "attribution": ATTRIBUTION,
            "tables_folder": tables_folder,
            "number_of_requests": number_of_requests,
            "pairs_without_route": unroutable,
            "homes_rounded_to_decimals": 2,
            "homes": homes,
            "points": [list(point) for point in points],
        }
        matrix = TravelMatrix(location_ids, seconds, kilometers, metadata)
        save_travel_matrix(output_folder, ors_profile, matrix)
        os.remove(progress_file)
        matrices[mode] = matrix
        print("  saved {} ({} pairs without a route)".format(ors_profile, unroutable))
    print("Wrote {}/. {}".format(output_folder, ATTRIBUTION))
    return matrices


def osrm_route(mode, from_point, to_point):
    """One route from the OSRM public router: (hours, km)."""
    url = OSRM_ROUTE_URL.format(mode, from_point[1], from_point[0], to_point[1], to_point[0])
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=60) as response:
        route = json.loads(response.read().decode("utf-8"))["routes"][0]
    return route["duration"] / 3600, route["distance"] / 1000


def check_routes(tables_folder, travel_folder, profile_file, route_source=osrm_route):
    """Prints and returns the five check routes: saved ORS times, OSRM, and the straight-line estimate.

    Args:
        route_source: (mode, from_point, to_point) -> (hours, km); osrm_route by default.
    """
    profile = load_profile(profile_file)
    home_id = home_location_id(profile.home_latitude, profile.home_longitude)
    home_point = rounded_home(profile.home_latitude, profile.home_longitude)
    hotspots = {}
    for row in read_csv_rows(os.path.join(tables_folder, "hotspots.csv")):
        hotspots[row["locality_id"]] = row
    rows = []
    print("Route check, home -> hotspot (OSRM uses the same OpenStreetMap data as ORS: NOT an independent check)")
    print(
        "  {:5s} {:52s} {:>13s} {:>13s} {:>15s}   {}".format(
            "mode", "to", "ORS h / km", "OSRM h / km", "1.3 x line", "Google Maps h / km (fill in by hand)"
        )
    )
    for mode, locality_id, why in CHECK_ROUTES:
        hotspot = hotspots[locality_id]
        point = (float(hotspot["latitude"]), float(hotspot["longitude"]))
        matrix = load_travel_matrix(travel_folder, TRAVEL_MODES[mode]["ors_profile"])
        ors = matrix_hours_and_km(matrix, home_id, locality_id) if matrix is not None else None
        straight_hours, straight_km, _ = travel_leg(None, mode, home_id, home_point, locality_id, point)
        other = route_source(mode, home_point, point)
        rows.append(
            {
                "mode": mode,
                "hotspot": hotspot["name"],
                "why": why,
                "ors": ors,
                "osrm": other,
                "straight_line": (straight_hours, straight_km),
            }
        )
        ors_text = "{:.2f} / {:.0f}".format(ors[0], ors[1]) if ors is not None else "missing"
        print(
            "  {:5s} {:52s} {:>13s} {:>13s} {:>15s}   ______".format(
                mode,
                hotspot["name"][:52],
                ors_text,
                "{:.2f} / {:.0f}".format(other[0], other[1]),
                "{:.2f} / {:.0f}".format(straight_hours, straight_km),
            )
        )
        print("        ({})".format(why))
    return rows


def main():
    parser = argparse.ArgumentParser(
        description="Download road travel times from openrouteservice (needs ORS_API_KEY)."
    )
    parser.add_argument("--tables", default=None, help="tables folder whose hotspots.csv lists the hotspots")
    parser.add_argument(
        "--profiles",
        nargs="+",
        default=None,
        help="profiles whose homes to include (default: bigbird/demo/profile.json and every experiments/profiles/*.json)",
    )
    parser.add_argument("--out", default=DEFAULT_TRAVEL_FOLDER, help="folder to save to (default: %(default)s)")
    parser.add_argument("--modes", default="car,bike", help="comma-separated travel modes (default: %(default)s)")
    parser.add_argument(
        "--add-home",
        nargs=2,
        type=float,
        metavar=("LATITUDE", "LONGITUDE"),
        help="add this home to the saved matrices (rounded to about 1 km); the other legs stay",
    )
    parser.add_argument(
        "--check-routes",
        action="store_true",
        help="do not download; compare five saved routes with the OSRM public router",
    )
    arguments = parser.parse_args()

    if arguments.add_home is not None:
        api_key = os.environ.get(API_KEY_VARIABLE, "").strip()
        if api_key == "":
            raise SystemExit(
                "Set your openrouteservice key first, e.g.  export {}=...  (it is never saved)".format(API_KEY_VARIABLE)
            )
        latitude, longitude = arguments.add_home
        for mode in [mode.strip() for mode in arguments.modes.split(",") if mode.strip() != ""]:
            if mode not in TRAVEL_MODES:
                raise SystemExit("unknown travel mode '{}'".format(mode))
            ors_profile = TRAVEL_MODES[mode]["ors_profile"]
            matrix = load_travel_matrix(arguments.out, ors_profile)
            if matrix is None:
                raise SystemExit(
                    "No saved {} matrix in {}/. Download it before adding a home.".format(ors_profile, arguments.out)
                )
            added, requests_sent = add_home(
                matrix, latitude, longitude, make_ors_sender(api_key, progress_is_saved=False)
            )
            home_id = home_location_id(*rounded_home(latitude, longitude))
            if requests_sent == 0:
                print("{} already has {}.".format(ors_profile, home_id))
            else:
                save_travel_matrix(arguments.out, ors_profile, added)
                print("Added {} to {} ({} requests).".format(home_id, ors_profile, requests_sent))
        return

    if arguments.tables is None:
        raise SystemExit("Pass --tables, the folder whose hotspots.csv lists the hotspots.")
    profile_files = arguments.profiles
    if profile_files is None:
        profile_files = ["bigbird/demo/profile.json"] + sorted(
            glob.glob(os.path.join("experiments", "profiles", "*.json"))
        )
    if arguments.check_routes:
        check_routes(arguments.tables, arguments.out, "bigbird/demo/profile.json")
        return

    api_key = os.environ.get(API_KEY_VARIABLE, "").strip()
    if api_key == "":
        raise SystemExit(
            "Set your openrouteservice key first, e.g.  export {}=...  (it is never saved)".format(API_KEY_VARIABLE)
        )
    modes = [mode.strip() for mode in arguments.modes.split(",") if mode.strip() != ""]
    for mode in modes:
        if mode not in TRAVEL_MODES:
            raise SystemExit("unknown travel mode '{}'".format(mode))
    compute(arguments.tables, profile_files, arguments.out, modes, make_ors_sender(api_key))


if __name__ == "__main__":
    main()
