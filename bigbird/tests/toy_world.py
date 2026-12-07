"""A small hand-made world for the tests, in the format of the real tables; every number is invented.

Its main built-in answer: 15 fall migrants are found only in weeks 36-44, mostly at the expensive Distant Point. A good
planner saves money for one or two fall trips there; a short-sighted one spends its budget early and misses them. It also
has a made-up rare-bird alert model (24 rare species, about 34 alerts a year).
"""

import os

import numpy

from bigbird.alerts import ALERTS_FILE_NAME, assumed_alert_behavior
from bigbird.inputs import NUMBER_OF_WEEKS, Tables, save_tables, write_json

# Hotspots: (name, latitude, longitude). Distances from Stanford set the trip costs.
TOY_HOTSPOTS = [
    ("Neighborhood Park", 37.430, -122.160),  # ~1 km away: cheap
    ("Bayshore Marsh", 37.459, -122.106),  # ~7 km
    ("Mountain Preserve", 37.350, -122.250),  # ~11 km
    ("Coastal Bluffs", 37.250, -122.410),  # ~29 km
    ("Distant Point", 38.000, -122.970),  # ~95 km: expensive
]


def weeks_between(first, last):
    """The weeks from first to last inclusive, wrapping around the new year if last < first."""
    if first <= last:
        return list(range(first, last + 1))
    return list(range(first, NUMBER_OF_WEEKS)) + list(range(0, last + 1))


ALL_YEAR = weeks_between(0, NUMBER_OF_WEEKS - 1)

# Groups of species: (group name, number of species, {hotspot index: detection probability}, weeks present)
TOY_SPECIES_GROUPS = [
    ("Common resident", 40, {0: 0.5, 1: 0.4, 2: 0.4, 3: 0.4, 4: 0.3}, ALL_YEAR),
    ("Marsh resident", 15, {1: 0.6}, ALL_YEAR),
    ("Winter waterbird", 25, {1: 0.5, 3: 0.3}, weeks_between(40, 12)),
    ("Mountain resident", 15, {2: 0.5}, ALL_YEAR),
    ("Summer breeder", 20, {2: 0.5, 0: 0.2}, weeks_between(14, 32)),
    ("Spring migrant", 10, {0: 0.3, 2: 0.3}, weeks_between(15, 19)),
    ("Coastal resident", 15, {3: 0.6, 4: 0.6}, ALL_YEAR),
    ("Fall migrant", 15, {4: 0.35, 3: 0.15}, weeks_between(36, 44)),
    ("Point specialty", 10, {4: 0.4}, ALL_YEAR),
]
FALL_MIGRANT_WEEKS = weeks_between(36, 44)

# Rare birds: (group name, number of species, arrivals a year of each species), about 34 alerts a year in all. A regular
# rarity turns up most years, often more than once; a mega rarity may not come again for years.
TOY_RARE_SPECIES_GROUPS = [
    ("Regular rarity", 16, 2.0),
    ("Mega rarity", 8, 0.25),
]
# How likely an arrival is at each hotspot (rarities favour the coast in this toy world)
TOY_ALERT_HOTSPOT_WEIGHTS = [0.05, 0.25, 0.10, 0.25, 0.35]


def make_toy_alert_settings():
    """The toy world's alert model, in the format of alerts.json (bigbird/alerts.py)."""
    rare_species = []
    for group_name, count, arrivals_per_year in TOY_RARE_SPECIES_GROUPS:
        for number_in_group in range(count):
            rare_species.append(
                {"common_name": "{} {}".format(group_name, number_in_group + 1), "arrivals_per_year": arrivals_per_year}
            )
    hotspot_weights = {}
    for index in range(len(TOY_HOTSPOTS)):
        hotspot_weights["TOY{}".format(index)] = TOY_ALERT_HOTSPOT_WEIGHTS[index]
    settings = assumed_alert_behavior()  # how long birds stay, re-reports, detection (alerts.py)
    settings["hotspot_weights"] = hotspot_weights
    settings["rare_species"] = rare_species
    return settings


def make_toy_tables():
    number_of_species = 0
    for group in TOY_SPECIES_GROUPS:
        number_of_species += group[1]

    probabilities = numpy.zeros((len(TOY_HOTSPOTS), NUMBER_OF_WEEKS, number_of_species))
    species = []
    species_index = 0
    for group_name, count, probability_at_hotspot, weeks in TOY_SPECIES_GROUPS:
        for number_in_group in range(count):
            species.append({"common_name": "{} {}".format(group_name, number_in_group + 1), "scientific_name": ""})
            for hotspot, probability in probability_at_hotspot.items():
                for week in weeks:
                    probabilities[hotspot, week, species_index] = probability
            species_index += 1

    hotspots = []
    for index in range(len(TOY_HOTSPOTS)):
        name, latitude, longitude = TOY_HOTSPOTS[index]
        hotspots.append(
            {
                "locality_id": "TOY{}".format(index),
                "name": name,
                "county": "TOY",
                "latitude": latitude,
                "longitude": longitude,
                "number_of_checklists": 100 * NUMBER_OF_WEEKS,
            }
        )

    # Pretend every estimate is based on 100 checklists (the toy probabilities are exact anyway)
    checklist_counts = numpy.full((len(TOY_HOTSPOTS), NUMBER_OF_WEEKS), 100.0)
    metadata = {"source": "toy world (bigbird/tests/toy_world.py)"}
    return Tables(probabilities, checklist_counts, hotspots, species, metadata)


def save_toy_world(folder):
    """Write the toy world (tables and alerts.json) as a tables folder and return it."""
    save_tables(make_toy_tables(), folder)
    write_json(os.path.join(folder, ALERTS_FILE_NAME), make_toy_alert_settings())
    return folder
