"""One setup file and one set of bird names for the website, invisible to the planner."""

import copy

from bigbird import names
from bigbird.website.my_setup import YEAR_DEFAULTS, normalized, profile_and_situation


def old_setup():
    """A setup file in the older regional format: regional bird names, no year-plan keys."""
    return {
        "profile": {"home_latitude": 37.43, "home_longitude": -122.17, "outings_per_week": 2},
        "situation": {
            "species_seen": ["Willet", "Marsh Wren", "Mallard"],
            "alerts": [{"species": "Willet", "location": "L1", "first_reported": "2025-11-01"}],
        },
        "money_left": None,
        "today": None,
        "dismissed_alerts": [],
    }


def test_the_name_map_is_species_names_only_and_both_ways():
    assert names.TO_MODEL["Willet"] == "Prairie Willet" and names.TO_MODEL["Marsh Wren"] == "Western Marsh Wren"
    for regional, model in names.TO_MODEL.items():
        assert names.TO_REGIONAL[model] == regional
    assert names.to_model("Mallard") == "Mallard" and names.to_model("Mandarin Duck") == "Mandarin Duck"
    value = {"species": "Willet", "list": ["Marsh Wren", ("Willet", 1)], "n": 3}
    assert names.to_regional(names.to_model(value)) == value


def test_an_old_setup_file_still_loads_with_the_model_names_and_the_year_defaults():
    saved = normalized(copy.deepcopy(old_setup()))
    assert saved["situation"]["species_seen"] == ["Prairie Willet", "Western Marsh Wren", "Mallard"]
    assert saved["situation"]["alerts"][0]["species"] == "Prairie Willet"
    for key, default in YEAR_DEFAULTS.items():
        assert saved[key] == default
    assert saved["where_you_bird"] == "home"
    assert normalized(copy.deepcopy(saved)) == saved  # loading twice changes nothing


def test_the_regional_engine_gets_its_own_names_at_its_door():
    import datetime

    saved = normalized(copy.deepcopy(old_setup()))
    profile, situation = profile_and_situation(saved, datetime.date(2025, 11, 10))
    assert situation["species_seen"] == ["Willet", "Marsh Wren", "Mallard"]
    assert situation["alerts"][0]["species"] == "Willet"
    assert saved["situation"]["species_seen"][0] == "Prairie Willet"  # the saved file is not changed
