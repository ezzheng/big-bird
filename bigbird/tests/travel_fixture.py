"""A small made-up travel matrix for the toy world (not openrouteservice data).

It has the format pipeline/fetch_travel_times.py saves, for the five toy hotspots (TOY0..TOY4) and the Stanford home.
The numbers are easy to work out by hand. Pairs not listed have no route (nan) and use the straight-line estimate; that
includes most legs between two hotspots, except TOY0 <-> TOY1 by car, for a multi-stop outing.
"""

import numpy

from bigbird.inputs import TravelMatrix, home_location_id, save_travel_matrix

HOME = home_location_id(37.4275, -122.1697)  # "home:37.43,-122.17"
LOCATION_IDS = ["TOY0", "TOY1", "TOY2", "TOY3", "TOY4", HOME]

# (from, to): (seconds, km). Directions differ on purpose.
CAR_LEGS = {
    (HOME, "TOY0"): (300, 2.0),
    ("TOY0", HOME): (360, 2.5),  # Neighborhood Park
    (HOME, "TOY1"): (900, 9.0),
    ("TOY1", HOME): (1080, 10.0),  # Bayshore Marsh
    (HOME, "TOY2"): (1800, 15.0),
    ("TOY2", HOME): (1800, 15.0),  # Mountain Preserve
    (HOME, "TOY3"): (3600, 40.0),
    ("TOY3", HOME): (3960, 42.0),  # Coastal Bluffs
    # Distant Point (TOY4): no route either way, so the straight-line estimate is used
    ("TOY0", "TOY1"): (600, 6.0),
    ("TOY1", "TOY0"): (660, 6.5),  # one leg between two hotspots, for outings
}
BIKE_LEGS = {
    (HOME, "TOY0"): (600, 2.0),
    ("TOY0", HOME): (600, 2.0),
    (HOME, "TOY1"): (2700, 11.0),
    ("TOY1", HOME): (2520, 11.0),  # downhill home is faster
    (HOME, "TOY2"): (7200, 20.0),
    ("TOY2", HOME): (5400, 20.0),
    (HOME, "TOY3"): (10800, 30.0),
    ("TOY3", HOME): (10800, 30.0),  # 30 road km: beyond the 25 km bike range
}


def make_matrix(legs, ors_profile):
    size = len(LOCATION_IDS)
    seconds = numpy.full((size, size), numpy.nan)
    kilometers = numpy.full((size, size), numpy.nan)
    for (from_id, to_id), (leg_seconds, leg_km) in legs.items():
        seconds[LOCATION_IDS.index(from_id), LOCATION_IDS.index(to_id)] = leg_seconds
        kilometers[LOCATION_IDS.index(from_id), LOCATION_IDS.index(to_id)] = leg_km
    return TravelMatrix(LOCATION_IDS, seconds, kilometers, {"ors_profile": ors_profile, "source": "test fixture"})


def write_travel_fixture(folder):
    """Write the car and bike matrices into folder and return it."""
    save_travel_matrix(folder, "driving-car", make_matrix(CAR_LEGS, "driving-car"))
    save_travel_matrix(folder, "cycling-regular", make_matrix(BIKE_LEGS, "cycling-regular"))
    return folder
