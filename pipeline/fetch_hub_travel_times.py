"""Downloads the continental model's road times from openrouteservice (ORS), once (Sec. 3.2).

Two kinds of matrix are written, both in the format bigbird/inputs.py reads (save_travel_matrix):
    hubs/<hub id>/travel/   between the hub's hotspots and its base; the base's id is home_location_id of the base,
                            so the regional planner treats it as home
    hub_travel/             between the hub bases ("hub:<id>") and the given homes, each rounded to about 1 km so an
                            exact address is never sent
Each request is a block of sources x all destinations with at most DEFAULT_MAX_ELEMENTS pairs, the free plan's limit.
Each finished matrix is saved and saved matrices are skipped, so after "Quota exceeded" the script is simply run
again the next day. Fly-only hubs get no road matrix to other hubs, but their own hotspots still get one.
Attribution: openrouteservice.org by HeiGIT | Map data (c) OpenStreetMap contributors.

Usage:
    ORS_API_KEY=... python -m pipeline.fetch_hub_travel_times --model data/continental/aba_2016_2024 \\
        [--modes car bike] [--homes 37.4275,-122.1697 ...] [--hubs ca-bay-area ...]
"""

import argparse
import json
import os
import time
import urllib.error
import urllib.request

import numpy

from bigbird.continental.hubs import HUB_TRAVEL_FOLDER, load_hub_catalog
from bigbird.continental.model import has_tables, hub_folder
from bigbird.inputs import (
    TRAVEL_MODES,
    TravelMatrix,
    home_location_id,
    load_tables,
    load_travel_matrix,
    save_travel_matrix,
)

ORS_URL = "https://api.openrouteservice.org/v2/matrix/{}"
DEFAULT_MAX_ELEMENTS = 3000
SECONDS_BETWEEN_REQUESTS = 1.6  # the free plan allows about 40 matrix requests a minute


class QuotaExceeded(Exception):
    pass


def ors_request(ors_profile, locations, sources, destinations, key):
    """Sends one ORS matrix request; tests pass their own `request` instead."""
    body = json.dumps(
        {
            "locations": locations,
            "sources": sources,
            "destinations": destinations,
            "metrics": ["duration", "distance"],
            "units": "km",
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        ORS_URL.format(ors_profile),
        data=body,
        method="POST",
        headers={"Authorization": key, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        if error.code in (403, 429):
            raise QuotaExceeded(
                "openrouteservice: HTTP {} (quota); run again later, saved matrices are kept".format(error.code)
            ) from error
        raise


def fetch_matrix(
    places, ors_profile, key, request=ors_request, max_elements=DEFAULT_MAX_ELEMENTS, pause=SECONDS_BETWEEN_REQUESTS
):
    """The matrix between places given as [(location id, latitude, longitude)]: (seconds, km), nan with no route."""
    size = len(places)
    seconds = numpy.full((size, size), numpy.nan)
    kilometers = numpy.full((size, size), numpy.nan)
    locations = [[longitude, latitude] for location_id, latitude, longitude in places]
    rows_per_request = max(1, max_elements // size)
    for start in range(0, size, rows_per_request):
        sources = list(range(start, min(start + rows_per_request, size)))
        answer = request(ors_profile, locations, sources, list(range(size)), key)
        for k, row in enumerate(sources):
            seconds[row] = [numpy.nan if value is None else value for value in answer["durations"][k]]
            kilometers[row] = [numpy.nan if value is None else value for value in answer["distances"][k]]
        if pause:
            time.sleep(pause)
    return seconds, kilometers


def save(folder, ors_profile, places, seconds, kilometers):
    matrix = TravelMatrix(
        [place[0] for place in places],
        seconds,
        kilometers,
        {
            "ors_profile": ors_profile,
            "downloaded": time.strftime("%Y-%m-%d"),
            "source": "openrouteservice.org",
            "coordinates": [[place[1], place[2]] for place in places],
        },
    )
    save_travel_matrix(folder, ors_profile, matrix)


def fetch_all(
    model_folder,
    modes,
    key,
    homes=(),
    hub_ids=None,
    request=ors_request,
    pause=SECONDS_BETWEEN_REQUESTS,
    max_elements=DEFAULT_MAX_ELEMENTS,
    log=print,
):
    """Fetches every matrix of a model folder that is not saved yet; returns [(hub id or "hubs", mode)] fetched."""
    hubs = load_hub_catalog(os.path.join(model_folder, "hubs.json"))
    fetched = []
    for mode in modes:
        ors_profile = TRAVEL_MODES[mode]["ors_profile"]
        # Each hub: its hotspots and its base.
        for hub in hubs:
            if (hub_ids and hub.id not in hub_ids) or not has_tables(model_folder, hub.id):
                continue
            folder = os.path.join(hub_folder(model_folder, hub.id), "travel")
            if load_travel_matrix(folder, ors_profile) is not None:
                continue
            tables = load_tables(hub_folder(model_folder, hub.id))
            places = [(spot["locality_id"], spot["latitude"], spot["longitude"]) for spot in tables.hotspots]
            places.append(
                (home_location_id(hub.latitude, hub.longitude), round(hub.latitude, 2), round(hub.longitude, 2))
            )
            seconds, kilometers = fetch_matrix(places, ors_profile, key, request, max_elements, pause)
            save(folder, ors_profile, places, seconds, kilometers)
            fetched.append((hub.id, mode))
            log("{} {}: {} places".format(hub.id, mode, len(places)))
        # Between the hub bases and the homes.
        folder = os.path.join(model_folder, HUB_TRAVEL_FOLDER)
        if load_travel_matrix(folder, ors_profile) is None:
            places = [(hub.location_id(), hub.latitude, hub.longitude) for hub in hubs if not hub.fly_only]
            for latitude, longitude in homes:
                places.append((home_location_id(latitude, longitude), round(latitude, 2), round(longitude, 2)))
            seconds, kilometers = fetch_matrix(places, ors_profile, key, request, max_elements, pause)
            save(folder, ors_profile, places, seconds, kilometers)
            fetched.append(("hubs", mode))
            log("between hubs {}: {} places".format(mode, len(places)))
    return fetched


def main(arguments=None):
    parser = argparse.ArgumentParser(description="Download road times for a continental model from openrouteservice")
    parser.add_argument("--model", required=True)
    parser.add_argument("--modes", nargs="+", default=["car"], choices=["car", "bike"])
    parser.add_argument("--homes", nargs="*", default=[], help="homes as latitude,longitude")
    parser.add_argument("--hubs", nargs="*")
    args = parser.parse_args(arguments)
    key = os.environ.get("ORS_API_KEY")
    if not key:
        raise SystemExit("set ORS_API_KEY (a free openrouteservice key)")
    homes = [tuple(float(x) for x in home.split(",")) for home in args.homes]
    try:
        fetch_all(args.model, args.modes, key, homes, args.hubs)
    except QuotaExceeded as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
