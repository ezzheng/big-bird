"""One chase card per verdict with real numbers: the Nov 10, 2025 demo situations on the Bay Area table.

Each test checks the outcome code, the words (bigbird/wording/), and that the words' numbers are the card's own.
"""

import json
import os

import pytest

from bigbird import recommend, wording
from bigbird.situation import DEFAULT_TABLES
from bigbird.tests.conftest import PROJECT_FOLDER

SITUATIONS = os.path.join(PROJECT_FOLDER, "data", "situations")
TABLES = os.path.join(PROJECT_FOLDER, DEFAULT_TABLES)
FREE = os.path.join(PROJECT_FOLDER, "bigbird", "demo", "profile.json")
BUDGET = os.path.join(PROJECT_FOLDER, "experiments", "profiles", "stanford_car_budget.json")
TWO = os.path.join(PROJECT_FOLDER, "experiments", "profiles", "stanford_car_two_outings.json")
HAVE_DATA = os.path.exists(TABLES) and os.path.exists(SITUATIONS)
pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        not HAVE_DATA,
        reason="needs data/tables/bay_area_2016_2025 (built from the eBird Basic Dataset; README.md, Data) and data/situations/ (the demo situation files, which are not shared)",
    ),
]


# the card of one alert on a chosen day, from a demo situation with some keys changed
def card(tmp_path, situation_name, profile, species, day, **changes):
    with open(os.path.join(SITUATIONS, situation_name)) as f:
        situation = json.load(f)
    situation.update(changes)
    filename = str(tmp_path / "situation.json")
    with open(filename, "w") as f:
        json.dump(situation, f)
    result = recommend.compute(TABLES, profile, filename, show=False, screen="chase", alert=species, day=day)
    return result["data"]["cards"][0]


def test_go_on_a_day(tmp_path):
    # one outing a week, planned for Tue Nov 11 through Hayward Regional Shoreline: the godwit,
    # reported today, is 70% today against 60% on Tuesday (10 points better as shown)
    shown = card(tmp_path, "real_2025_11_10.json", FREE, "Bar-tailed Godwit", "Mon", trip_date="2025-11-11")
    verdict = shown["verdict"]
    assert verdict["code"] == "go_on_day" and verdict["planned_day"] == "2025-11-11"
    assert wording.chase_verdict(verdict) == (
        "Go on Mon Nov 10",
        "Chance 70%, against 60% on Tue Nov 11, your planned day",
    )
    assert (
        wording.pct(shown["success_by_day"][0]["chance"]) == "70%"
        and wording.pct(shown["success_by_day"][1]["chance"]) == "60%"
    )


def test_swap_your_two_outings_days(tmp_path):
    shown = card(tmp_path, "real_2025_11_10.json", TWO, "Rusty Blackbird", "Mon")
    assert wording.chase_verdict(shown["verdict"]) == (
        "Swap days: Outing 2 on Mon Nov 10, Outing 1 on Tue Nov 11",
        "Rusty Blackbird 30% → 70%. Bar-tailed Godwit and Least Bittern 70% → 60%.",
    )


def test_go_with_your_plan(tmp_path):
    shown = card(tmp_path, "real_2025_11_10.json", FREE, "Bar-tailed Godwit", "Tue")
    assert wording.chase_verdict(shown["verdict"]) == (
        "Go with your plan on Mon Nov 10",
        "Chance 70%. Tue Nov 11 is only 60%.",
    )


def test_worth_an_extra_trip(tmp_path):
    # $400 a year with $300 left on Nov 10 (the demo has $55.62): an extra trip costs the rest of the plan little
    shown = card(tmp_path, "real_2025_11_10_budget.json", BUDGET, "Harlequin Duck", "Wed", budget_remaining_dollars=300)
    verdict = shown["verdict"]
    assert verdict["code"] == "extra_trip" and verdict["gain"] > 0.5
    headline, line = wording.chase_verdict(verdict)
    assert headline == "Worth an extra trip on Wed Nov 12"
    assert (
        line
        == "{} new birds by Dec 31: the trip finds {:.2f} + {:.1f}, and its {} costs the rest of the plan {:.1f}.".format(
            wording.signed(verdict["gain"], 1),
            verdict["bird_expected"],
            verdict["others_expected"],
            wording.money(verdict["cost"], cents=True),
            verdict["loss"],
        )
    )
    assert verdict["gain"] == pytest.approx(verdict["bird_expected"] + verdict["others_expected"] - verdict["loss"])


def test_not_worth_an_extra_trip(tmp_path):
    shown = card(tmp_path, "real_2025_11_10_budget.json", BUDGET, "Harlequin Duck", "Wed")
    verdict = shown["verdict"]
    assert verdict["code"] == "no_extra_trip"
    assert wording.chase_verdict(verdict) == (
        "Not worth an extra trip on Wed Nov 12",
        "−3.4 new birds by Dec 31: the trip finds 0.54 + 7.4, but its $54.50 costs the rest of the plan 11.3.",
    )


def test_no_verdict_the_cost_is_your_time(tmp_path):
    shown = card(tmp_path, "real_2025_11_10.json", FREE, "Harlequin Duck", "Thu")
    assert wording.chase_verdict(shown["verdict"]) == (
        "Worth it if you have 7 h 27 min on Thu Nov 13",
        "Chance 50% · About 10 a year here, so it may come back",
    )
