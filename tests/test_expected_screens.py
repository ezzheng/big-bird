"""The real screens do not change by accident.

Each case runs one screen of bigbird/recommend.py on a real situation and compares the text with the saved file in
tests/expected_screens/. If a change to a screen is intended, regenerate the files and say why in the commit message:

    python -m tests.test_expected_screens
"""

import os
import sys

import pytest

from bigbird import recommend
from bigbird.situation import DEFAULT_TABLES
from bigbird.tests.conftest import PROJECT_FOLDER

EXPECTED_FOLDER = os.path.join(PROJECT_FOLDER, "tests", "expected_screens")
SITUATIONS = os.path.join(PROJECT_FOLDER, "data", "situations")
BUDGET = os.path.join(PROJECT_FOLDER, "experiments", "profiles", "stanford_car_budget.json")
DEFAULT = os.path.join(PROJECT_FOLDER, "bigbird", "demo", "profile.json")
TWO_OUTINGS = os.path.join(PROJECT_FOLDER, "experiments", "profiles", "stanford_car_two_outings.json")

# name: (situation file, profile, keyword arguments of recommend.compute)
CASES = {
    "weekend_nov10": ("real_2025_11_10.json", DEFAULT, {}),
    "weekend_nov10_budget": ("real_2025_11_10_budget.json", BUDGET, {}),
    "weekend_nov10_budget_4h": ("real_2025_11_10_budget.json", BUDGET, {"hours": 4.0}),
    "weekend_dec27_budget": ("real_2025_12_27.json", BUDGET, {}),
    "weekend_realistic_list": ("realistic_list_2025_11_10.json", DEFAULT, {}),
    "morning_nov10_budget": (
        "real_2025_11_10_budget.json",
        BUDGET,
        {
            "screen": "morning",
            "done": "Don Edwards NWR--Ravenswood Salt Pond SF2",
            "seen": "northern harrier;NOPI;Hermit Thursh;gull sp.",
            "hours_left": 4.5,
        },
    ),
    "chase_nov10_budget": ("real_2025_11_10_budget.json", BUDGET, {"screen": "chase"}),
    "chase_nov10": ("real_2025_11_10.json", DEFAULT, {"screen": "chase", "alert": "Bar-tailed Godwit"}),
    "chase_nov10_declines": ("real_2025_11_10.json", DEFAULT, {"screen": "chase", "alert": "Harlequin Duck"}),
    "weekend_nov10_bike": (
        "real_2025_11_10.json",
        os.path.join(PROJECT_FOLDER, "experiments", "profiles", "stanford_bike.json"),
        {},
    ),
    # two outings a week, and the chase card for a chosen day: the bird on outing 2 on Tue with today
    # better, an extra trip at $400, and no money limit
    "weekend_nov10_two_outings": ("real_2025_11_10.json", TWO_OUTINGS, {}),
    "chase_nov10_day_on_the_plan": (
        "real_2025_11_10.json",
        TWO_OUTINGS,
        {"screen": "chase", "alert": "Rusty Blackbird", "day": "Mon"},
    ),
    "chase_nov10_day_budget": (
        "real_2025_11_10_budget.json",
        BUDGET,
        {"screen": "chase", "alert": "Harlequin Duck", "day": "Wed"},
    ),
    "chase_nov10_day_no_money_limit": (
        "real_2025_11_10.json",
        DEFAULT,
        {"screen": "chase", "alert": "Harlequin Duck", "day": "Thu"},
    ),
}
HAVE_DATA = os.path.exists(os.path.join(PROJECT_FOLDER, DEFAULT_TABLES)) and os.path.exists(SITUATIONS)
pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        not HAVE_DATA,
        reason="needs data/tables/bay_area_2016_2025 (built from the eBird Basic Dataset; README.md, Data) and "
        "data/situations/ (the demo situation files, which are not shared)",
    ),
]


# the text of one case's screen
def screen_text(name):
    situation, profile, options = CASES[name]
    result = recommend.compute(
        os.path.join(PROJECT_FOLDER, DEFAULT_TABLES),
        profile,
        os.path.join(SITUATIONS, situation),
        show=False,
        **options,
    )
    return "\n".join(result["lines"]) + "\n"


@pytest.mark.parametrize("name", sorted(CASES))
def test_screen_matches_the_saved_text(name):
    with open(os.path.join(EXPECTED_FOLDER, name + ".txt"), encoding="utf-8") as f:
        expected = f.read()
    assert screen_text(name) == expected


# On the Nov 10 demo the Rusty Blackbird is on outing 2 (Tue Nov 11, with trip_dates set to Mon and Tue). Monday is
# outing 1's day, so the card never says "go on Mon" and weighs swapping the days against outing 1's two alerted birds.
def test_chase_on_the_other_outings_day_suggests_a_swap(tmp_path):
    import json

    with open(os.path.join(SITUATIONS, "real_2025_11_10.json")) as f:
        situation = json.load(f)
    situation["trip_dates"] = ["2025-11-10", "2025-11-11"]
    filename = str(tmp_path / "situation.json")
    with open(filename, "w") as f:
        json.dump(situation, f)
    result = recommend.compute(
        os.path.join(PROJECT_FOLDER, DEFAULT_TABLES),
        TWO_OUTINGS,
        filename,
        show=False,
        screen="chase",
        alert="Rusty Blackbird",
        day="Mon",
    )
    verdict = result["data"]["cards"][0]["verdict"]
    assert verdict["code"] == "swap_days" and (verdict["bird_outing"], verdict["other_outing"]) == (2, 1)
    assert "  Swap days: Outing 2 on Mon Nov 10, Outing 1 on Tue Nov 11" in result["lines"]
    assert "  Rusty Blackbird 30% → 70%. Bar-tailed Godwit and Least Bittern 70% → 60%." in result["lines"]


# regenerate every saved screen, only after an intended change
if __name__ == "__main__":
    os.chdir(PROJECT_FOLDER)
    for case in sorted(CASES):
        with open(os.path.join(EXPECTED_FOLDER, case + ".txt"), "w", encoding="utf-8") as f:
            f.write(screen_text(case))
        print("wrote", case)
    sys.exit(0)
