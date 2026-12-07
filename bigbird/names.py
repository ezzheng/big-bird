"""One set of bird names across the regional and continental tables.

The year list and every page use the continental tables' names (the newer eBird taxonomy, e.g. Western Marsh Wren).
The regional (Bay Area) tables were built with older names for a few species. The two meet only at the regional
planner: the website's saved setup goes in with the regional names (to_regional), and what the screens return comes
out with the model's names (to_model). The map is by place, in bigbird/name_map.csv, made by pipeline/name_map.py
(Willet -> Prairie Willet in California). A name not in the map is the same in both.
"""

import csv
import os

MAP_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "name_map.csv")
REGIONAL_REGION = "US-CA"  # where the regional tables are (the Bay Area)


def load_map(filename=MAP_FILE, region=REGIONAL_REGION):
    """Returns ({regional name: model name}, {model name: regional name}) for the region."""
    to_model_names, to_regional_names = {}, {}
    if os.path.exists(filename):
        with open(filename, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if row["region"] == region:
                    to_model_names[row["regional_name"]] = row["model_name"]
                    to_regional_names[row["model_name"]] = row["regional_name"]
    return to_model_names, to_regional_names


TO_MODEL, TO_REGIONAL = load_map()


def renamed(value, names):
    """Value with every string equal to a mapped name replaced, inside dicts (values only), lists and tuples."""
    if isinstance(value, str):
        return names.get(value, value)
    if isinstance(value, dict):
        return {key: renamed(item, names) for key, item in value.items()}
    if isinstance(value, list):
        return [renamed(item, names) for item in value]
    if isinstance(value, tuple):
        return tuple(renamed(item, names) for item in value)
    return value


def to_model(value):
    """Value in the year model's names, for the pages and the saved year list."""
    return renamed(value, TO_MODEL)


def to_regional(value):
    """Value in the regional tables' names, for the regional planner."""
    return renamed(value, TO_REGIONAL)
