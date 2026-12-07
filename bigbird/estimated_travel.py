"""Estimated drive times written as a road-time matrix, for a home in an area with no downloaded road times.

The day planner (bigbird/outings.py) reads a TravelMatrix from a profile's travel folder. For such a home this module
writes the same files a road-time download writes (driving-car.npz and .json, see inputs.save_travel_matrix), filled
from a fitted estimate instead of openrouteservice (report Sec. 3.2):

    road km = straight-line km x DRIVE_DETOUR,   hours = road km / DRIVE_SPEED_KMH

Both constants were fitted on half of the Bay Area's routed road times and checked on the other half (median error
10.5 min, 17%). The matrix's metadata says it is an estimate, and bigbird/situation.py marks every leg read from it
estimated, so the cards say "Travel (estimated)". Only the car is estimated this way; a bike falls back to the
straight-line estimate in bigbird/inputs.py. Nothing here calls an outside service.
"""

import json
import os

import numpy

from bigbird.inputs import (
    TRAVEL_MODES,
    TravelMatrix,
    distance_km_between_all,
    home_location_id,
    save_travel_matrix,
    travel_matrix_files,
)

DRIVE_DETOUR = 1.3372  # road km / straight-line km, the median over half the Bay Area's routed pairs
DRIVE_SPEED_KMH = 68.17  # road km / hours, the median over the same pairs
# Saved matrices are recognised as estimates by this exact text (is_estimate), so it stays as written.
ESTIMATE_SOURCE = "estimated drive: straight-line km x {} at {} km/h".format(DRIVE_DETOUR, DRIVE_SPEED_KMH)
CAR = TRAVEL_MODES["car"]["ors_profile"]


def estimated_matrix(location_ids, latitudes, longitudes):
    """The estimated TravelMatrix (seconds and road km) between places; symmetric, 0 from a place to itself."""
    road_km = DRIVE_DETOUR * distance_km_between_all(latitudes, longitudes)
    seconds = road_km / DRIVE_SPEED_KMH * 3600.0
    return TravelMatrix(
        location_ids,
        seconds,
        road_km,
        {"profile": CAR, "source": ESTIMATE_SOURCE, "drive_detour": DRIVE_DETOUR, "drive_speed_kmh": DRIVE_SPEED_KMH},
    )


def write_home_matrix(travel_folder, hotspots, home):
    """Writes the estimated car matrix for a tables folder's hotspots and one home, unless it is already there.

    One folder per home keeps each home's outing list (bigbird/outings.py fingerprints the matrix files) from changing
    when another home is added.

    Args:
        travel_folder: where driving-car.npz and .json are written.
        hotspots: the tables' hotspot rows (locality_id, latitude, longitude).
        home: (latitude, longitude).

    Returns:
        travel_folder.
    """
    ids = [hotspot["locality_id"] for hotspot in hotspots] + [home_location_id(home[0], home[1])]
    _, metadata_file = travel_matrix_files(travel_folder, CAR)
    if os.path.exists(metadata_file):
        with open(metadata_file, encoding="utf-8") as f:
            if json.load(f).get("location_ids") == ids:
                return travel_folder
    latitudes = [float(hotspot["latitude"]) for hotspot in hotspots] + [float(home[0])]
    longitudes = [float(hotspot["longitude"]) for hotspot in hotspots] + [float(home[1])]
    save_travel_matrix(travel_folder, CAR, estimated_matrix(ids, latitudes, longitudes))
    return travel_folder


def is_estimate(travel_folder):
    """Whether this travel folder's car matrix is the estimate (False for a real download or no matrix)."""
    _, metadata_file = travel_matrix_files(travel_folder, CAR)
    if not os.path.exists(metadata_file):
        return False
    with open(metadata_file, encoding="utf-8") as f:
        return str(json.load(f).get("source", "")).startswith("estimated drive")


def mark_all_estimated(legs):
    """Marks every leg of a TravelLegs (bigbird/outings.py) estimated, in place."""
    legs.estimated = numpy.ones(numpy.shape(legs.estimated), dtype=bool)
    return legs
