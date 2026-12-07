"""A small hand-made continent for the continental tests, in the format of a model folder (bigbird/continental/model.py).

Every number is invented. Six hubs: Bay (with the Stanford home), Pass (on the drive from Bay to Desert), Desert, Gulf,
North, and Island (fly only). Built-in answers:
- 20 widespread species are everywhere all year, so one stay anywhere finds most of them;
- each hub has its own residents; Desert has summer specialties (weeks 18-35), Gulf spring migrants (weeks 14-19), North
  winter specialties (weeks 46-9), Island endemics all year;
- a good plan goes to the Gulf in spring, the Desert in summer, the North in winter and the Island once (by plane), and
  drives to the Desert through Pass.
Two rare species: Mega vagrant (alert only, at Gulf and Desert) and Gulf stray (rare in Bay, regular at Gulf).
"""

import os

import numpy

from bigbird.continental.model import build_packages, hub_folder
from bigbird.continental.profile import load_big_year_profile
from bigbird.inputs import NUMBER_OF_WEEKS, Tables, save_tables, write_json
from bigbird.tests.toy_world import weeks_between

ALL_YEAR = list(range(NUMBER_OF_WEEKS))

# (id, name, latitude, longitude, fly_only)
TOY_HUBS = [
    ("bay", "Toy Bay", 37.60, -122.30, False),
    ("pass", "Toy Pass", 36.36, -119.33, False),  # on the first day of the 2-day drive Bay -> Desert
    ("desert", "Toy Desert", 32.22, -110.97, False),
    ("gulf", "Toy Gulf", 29.57, -94.39, False),
    ("north", "Toy North", 46.79, -92.10, False),
    ("island", "Toy Island", 21.31, -157.86, True),
]

# (group, count, {hub id: probability at each of its hotspots}, weeks)
TOY_GROUPS = [
    ("Widespread", 20, {"bay": 0.4, "pass": 0.4, "desert": 0.4, "gulf": 0.4, "north": 0.4}, ALL_YEAR),
    ("Bay resident", 10, {"bay": 0.5}, ALL_YEAR),
    ("Pass resident", 5, {"pass": 0.5}, ALL_YEAR),
    ("Desert resident", 10, {"desert": 0.5}, ALL_YEAR),
    ("Desert summer", 8, {"desert": 0.5}, weeks_between(18, 35)),
    ("Gulf resident", 10, {"gulf": 0.5}, ALL_YEAR),
    ("Gulf migrant", 10, {"gulf": 0.5}, weeks_between(14, 19)),
    ("North resident", 8, {"north": 0.5}, ALL_YEAR),
    ("North winter", 6, {"north": 0.5}, weeks_between(46, 9)),
    ("Island endemic", 8, {"island": 0.6}, ALL_YEAR),
    ("Gulf stray", 1, {"gulf": 0.5, "bay": 0.01}, ALL_YEAR),
]
HOTSPOTS_PER_HUB = 4


def save_toy_continent(folder, profile=None, build=True):
    """Write the toy continent as a model folder (tables, hub catalog, alerts, the car's packages) and return it."""
    os.makedirs(folder, exist_ok=True)
    write_json(
        os.path.join(folder, "hubs.json"),
        {
            "radius_km": 120,
            "hubs": [
                {
                    "id": hub_id,
                    "name": name,
                    "latitude": latitude,
                    "longitude": longitude,
                    "airport": hub_id.upper()[:3],
                    "region": "TOY",
                    "fly_only": fly_only,
                    "access_cost_dollars": 0,
                }
                for hub_id, name, latitude, longitude, fly_only in TOY_HUBS
            ],
        },
    )
    species = []
    for group, count, _, _ in TOY_GROUPS:
        for number in range(count):
            species.append(
                {"common_name": "{} {}".format(group, number + 1) if count > 1 else group, "scientific_name": ""}
            )
    for hub_id, name, latitude, longitude, _ in TOY_HUBS:
        probabilities = numpy.zeros((HOTSPOTS_PER_HUB, NUMBER_OF_WEEKS, len(species)))
        column = 0
        for _, count, at, weeks in TOY_GROUPS:
            for _ in range(count):
                if hub_id in at:
                    for week in weeks:
                        probabilities[:, week, column] = at[hub_id]
                column += 1
        hotspots = []
        for spot in range(HOTSPOTS_PER_HUB):
            # spread over a few km, more than 1 km apart (the guard)
            hotspots.append(
                {
                    "locality_id": "{}-{}".format(hub_id.upper(), spot),
                    "name": "{} spot {}".format(name, spot + 1),
                    "county": "TOY",
                    "latitude": latitude + 0.03 * (spot + 1),
                    "longitude": longitude + 0.02 * spot,
                    "number_of_checklists": 1000,
                }
            )
        # keep only species with any chance in this hub (as a real hub table)
        keep = probabilities.max(axis=(0, 1)) > 0
        # 99 checklists in each 3-week window, so 33 a week is a whole number as in a real table (model.py own_week_checklists)
        tables = Tables(
            probabilities[:, :, keep],
            numpy.full((HOTSPOTS_PER_HUB, NUMBER_OF_WEEKS), 99.0),
            hotspots,
            [species[i] for i in range(len(species)) if keep[i]],
            {"source": "toy continent"},
        )
        save_tables(tables, hub_folder(folder, hub_id))
    write_json(os.path.join(hub_folder(folder, "bay"), "rare_species.json"), ["Gulf stray"])
    write_json(
        os.path.join(folder, "alerts.json"),
        {
            "detection_probability": 0.7,
            "report_probability": 0.8,
            "stay_types": [
                {"name": "short stay", "fraction": 0.5, "weekly_stay_probability": 0.1},
                {"name": "long stay", "fraction": 0.5, "weekly_stay_probability": 0.9},
            ],
            "rare_species": [
                {"common_name": "Mega vagrant", "alert_only": True, "arrivals_per_year": {"gulf": 1.0, "desert": 1.0}},
                {"common_name": "Gulf stray", "alert_only": False, "arrivals_per_year": {"bay": 2.0}},
            ],
        },
    )
    if build:
        build_packages(folder, profile or load_big_year_profile())
    return folder
