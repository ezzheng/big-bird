"""The --json format (bigbird/JSON_FORMAT.md), on toy situations that reach every kind of screen.

Every key a screen produces is documented and every documented key is produced, every outcome code's keys are
documented, and each target's chance by week matches an independent calculation.
"""

import json
import os

import pytest

from bigbird import recommend, screens
from bigbird.screens.plan import plan_this_week
from bigbird.tests import toy_world
from bigbird.tests.conftest import PROJECT_FOLDER
from bigbird.tests.json_keys import documented_paths, key_paths

CAR_PROFILE = os.path.join(PROJECT_FOLDER, "bigbird", "tests", "profile_400.json")
FORMAT_FILE = os.path.join(PROJECT_FOLDER, "bigbird", "JSON_FORMAT.md")


# profile_400.json with some settings changed
def profile_with(tmp_path, **changes):
    with open(CAR_PROFILE) as f:
        values = json.load(f)
    values.update(changes)
    filename = str(tmp_path / "profile_{}.json".format(len(os.listdir(str(tmp_path)))))
    with open(filename, "w") as f:
        json.dump(values, f)
    return filename


def write_situation(tmp_path, situation):
    filename = str(tmp_path / "situation_{}.json".format(len(os.listdir(str(tmp_path)))))
    with open(filename, "w") as f:
        json.dump(situation, f)
    return filename


# every screen's data on toy situations that reach every kind: {screen: [data, ...]}
@pytest.fixture(scope="module")
def all_data(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("json")
    folder = toy_world.save_toy_world(str(tmp_path / "toy"))
    names = toy_world.make_toy_tables().species_names()
    two = profile_with(tmp_path, outings_per_week=2, annual_budget_dollars=None)
    free = profile_with(tmp_path, annual_budget_dollars=None)
    alerts = [
        {
            "species": "Mega rarity 1",
            "location": "Neighborhood Park",
            "first_reported": "2026-09-14",
            "confirmed": False,
            "photo": True,
            "checklists": 2,
        },
        {
            "species": "Mega rarity 2",
            "location_name": "Marsh levee",
            "latitude": 37.464,
            "longitude": -122.106,
            "first_reported": "2026-09-13",
        },
        {
            "species": "Brand-new vagrant",
            "location_name": "Someone's yard",
            "latitude": 37.40,
            "longitude": -122.10,
            "first_reported": "2026-09-14",
        },
        {"species": "Common resident 1", "location": "Distant Point", "first_reported": "2026-09-14"},
    ]
    early = [dict(alert, first_reported="2026-09-09") for alert in alerts[:2]]  # for a situation on Sep 10
    september = {
        "date": "2026-09-15",
        "species_seen": ["Common resident 1", "Not a bird", "gull sp."],
        "year_list_updated": "2026-09-01",
        "alerts": alerts,
    }
    runs = [
        (CAR_PROFILE, dict(september, budget_remaining_dollars=150), {}),  # stay home (saving money)
        (CAR_PROFILE, dict(september, budget_remaining_dollars=400), {}),
        (two, {"date": "2026-09-10", "alerts": early}, {}),  # two outings
        (two, {"date": "2026-09-10", "done_this_week": ["Bayshore Marsh"]}, {}),  # one done, one to come
        (two, {"date": "2026-09-10", "done_this_week": [["Bayshore Marsh"], ["Distant Point"]]}, {}),  # done
        (CAR_PROFILE, {"date": "2026-12-28", "budget_remaining_dollars": 20, "species_seen": names}, {}),  # nothing
        (free, dict(september, budget_remaining_dollars=50), {}),
        (CAR_PROFILE, {"date": "2026-05-12"}, {"hours": 1.0}),  # no outing fits
        (
            CAR_PROFILE,
            september,
            {
                "screen": "morning",
                "done": "Bayshore Marsh;Nowhere",
                "seen": "Comon resident 2;gull sp.",
                "hours_left": 6.0,
            },
        ),
        (two, {"date": "2026-09-10"}, {"screen": "morning", "done": "Neighborhood Park", "hours_left": 8.0}),
        (CAR_PROFILE, september, {"screen": "morning", "done": "Bayshore Marsh", "hours_left": 0.5}),
        (CAR_PROFILE, september, {"screen": "morning"}),  # not started
        (CAR_PROFILE, september, {"screen": "chase"}),
        (CAR_PROFILE, september, {"screen": "chase", "day": "Thu"}),
        (two, {"date": "2026-09-10", "alerts": early}, {"screen": "chase", "day": "Sat"}),
        (CAR_PROFILE, september, {"screen": "chase", "alert": "Mega rarity 9"}),  # no such alert
        (CAR_PROFILE, {"date": "2026-09-15"}, {"screen": "chase"}),  # no alerts
        (CAR_PROFILE, {"date": "2026-09-15", "alerts": alerts[:1] * 2}, {"screen": "chase", "alert": "Mega rarity 1"}),
    ]
    data = {"weekend": [], "morning": [], "chase": []}
    for profile, situation, options in runs:
        result = recommend.compute(folder, profile, write_situation(tmp_path, situation), show=False, **options)
        screen_data = json.loads(json.dumps(result["data"]))
        data[screen_data["screen"]].append(screen_data)
    # no day at home left this week (the website's calendar: the year plan caps this week's outings at 0)
    info, _ = screens.load_and_plan(folder, CAR_PROFILE, write_situation(tmp_path, {"date": "2026-09-15"}), None, True)
    info["problem"].week_outings_cap = {info["state"].week: 0}
    data["weekend"].append(json.loads(json.dumps(screens.weekend(info, plan_this_week(info)))))
    return data


@pytest.mark.parametrize("screen", ["weekend", "morning", "chase"])
def test_json_format_lists_exactly_the_keys_of_each_screen(all_data, screen):
    with open(FORMAT_FILE, encoding="utf-8") as f:
        documented = documented_paths(f.read(), screen)
    produced = set()
    for data in all_data[screen]:
        key_paths(data, "", produced)
    assert sorted(produced - documented) == [], "keys missing from JSON_FORMAT.md"
    assert sorted(documented - produced) == [], "keys in JSON_FORMAT.md that no screen produces"


# the keys of each outcome code the screens produce are on that code's line of JSON_FORMAT.md
def test_json_format_lists_the_keys_of_every_outcome_code(all_data):
    with open(FORMAT_FILE, encoding="utf-8") as f:
        text = f.read().split("## Outcome codes")[1]
    lines = {}
    for line in text.split("\n"):
        if line.startswith("- `"):
            head, keys = line[2:].split(":", 1)
            for code in head.replace("`", "").split(","):
                lines[code.strip()] = keys
    found = []
    for screen_data in all_data["weekend"] + all_data["morning"] + all_data["chase"]:
        objects = list(screen_data.get("warnings", []))
        objects += [alert["verdict"] for alert in screen_data.get("alerts", [])]
        objects += [card["verdict"] for card in screen_data.get("cards", []) if "verdict" in card]
        objects += [
            outing["reason"]
            for outing in screen_data.get("outings", []) + screen_data.get("also_good", [])
            if outing["reason"] is not None
        ]
        if screen_data.get("message") is not None:
            objects.append(screen_data["message"])
        found += objects
    assert len(found) > 10
    for item in found:
        assert item["code"] in lines, item["code"]
        for key in item:
            if key != "code":
                assert "`{}`".format(key) in lines[item["code"]], (item["code"], key)


def test_chance_by_week_matches_the_tables(all_data):
    """Each target's chance by week against the tables.

    Outing 1 gives 1 - prod over its stops of (1 - p). Outing 2, beyond outing 1, gives (1 - prod over its stops of
    (1 - p)) x prod over outing 1's stops of (1 - p).
    """
    tables = toy_world.make_toy_tables()
    index = dict((name, number) for number, name in enumerate(tables.species_names()))
    stop_index = dict((hotspot["name"], number) for number, hotspot in enumerate(tables.hotspots))
    two_outings = [data for data in all_data["weekend"] if len(data["outings"]) == 2][0]
    checked = 0
    for number, outing in enumerate(two_outings["outings"]):
        earlier = [] if number == 0 else two_outings["outings"][0]["stops"]
        for target in outing["targets"]:
            species = index[target["species"]]
            assert len(target["chance_by_week"]) == 52
            for week in range(52):
                missed_here = 1.0
                for stop in outing["stops"]:
                    missed_here *= 1 - tables.probabilities[stop_index[stop], week, species]
                missed_earlier = 1.0
                for stop in earlier:
                    missed_earlier *= 1 - tables.probabilities[stop_index[stop], week, species]
                assert target["chance_by_week"][week] == pytest.approx((1 - missed_here) * missed_earlier, abs=1e-6)
            # this week's value is the target's own chance
            assert target["chance_by_week"][two_outings["week"] - 1] == pytest.approx(target["chance"], abs=1e-6)
            checked += 1
    assert checked > 0
