"""The recommendation tool (bigbird/recommend.py) and the inputs it uses: the area limit and typed-in alerts."""

import json
import os

import numpy
import pytest

from bigbird import planner, recommend, screens, wording
from bigbird.alerts import AlertModel
from bigbird.inputs import STAY_HOME, day_number, load_profile, save_tables, year_and_week
from bigbird.planner import BigYearProblem, best_greedy_plan
from bigbird.situation import read_situation, short_date
from bigbird.tests import toy_world
from bigbird.tests.conftest import PROJECT_FOLDER

CAR_PROFILE = os.path.join(PROJECT_FOLDER, "bigbird", "tests", "profile_400.json")


@pytest.fixture
def alert_model(toy_tables):
    return AlertModel(toy_world.make_toy_alert_settings(), toy_tables)


# a toy tables folder, with its alert model, in a temporary directory
@pytest.fixture
def toy_folder(tmp_path):
    return toy_world.save_toy_world(str(tmp_path / "toy"))


def write_situation(tmp_path, situation):
    filename = str(tmp_path / "situation.json")
    with open(filename, "w") as f:
        json.dump(situation, f)
    return filename


# user inputs in the model


def test_area_limit_removes_far_hotspots(toy_tables):
    profile = load_profile(CAR_PROFILE)
    profile.max_distance_from_home_km = 20.0
    problem = BigYearProblem(toy_tables, profile)
    names = [trip.name for trip in problem.trips if len(trip.hotspot_indices) == 1]
    assert names == ["Neighborhood Park", "Bayshore Marsh", "Mountain Preserve"]
    for trip in problem.trips:  # outings only combine those three
        assert set(trip.hotspot_indices) <= {0, 1, 2}
    unreachable = [name for name, reason, kind in problem.unreachable_hotspots]
    assert unreachable == ["Coastal Bluffs", "Distant Point"]
    assert all(kind == "area" for name, reason, kind in problem.unreachable_hotspots)


def test_profile_rejects_a_bad_area_limit(tmp_path):
    filename = str(tmp_path / "profile.json")
    with open(filename, "w") as f:
        json.dump({"max_distance_from_home_km": -5}, f)
    with pytest.raises(ValueError):
        load_profile(filename)


# the recommendation tool


def test_dates_and_weeks():
    assert year_and_week("2026-09-15") == (2026, 36)
    assert screens.week_of(0, 2026) == {"first": "2026-01-01", "last": "2026-01-07"}
    assert wording.week_range(screens.week_of(0, 2026)) == "Jan 1\u20137"
    assert wording.week_range(screens.week_of(51, 2026)) == "Dec 24\u201331"  # the last week runs to Dec 31
    assert wording.week_range(screens.week_of(4, 2026)) == "Jan 29\u2013Feb 4"
    assert short_date(day_number("2025-11-10")) == "Mon Nov 10"


def test_example_situation_runs(toy_folder, capsys):
    result = recommend.compute(
        toy_folder, CAR_PROFILE, os.path.join(PROJECT_FOLDER, "bigbird", "tests", "toy_situation.json")
    )
    assert "This week’s outing" in capsys.readouterr().out
    problem = result["situation"]["problem"]
    state = result["situation"]["state"]
    total_cost = sum(problem.trip_costs[trip] for trip in result["plan"].values())
    assert total_cost <= state.budget_remaining + 1e-9
    assert len(state.alerts) == 3


def test_year_list_from_typed_names_and_ebird_file(toy_folder, tmp_path):
    ebird_file = str(tmp_path / "MyEBirdData.csv")
    with open(ebird_file, "w") as f:
        f.write("Submission ID,Common Name,Scientific Name,Date\n")
        f.write("S1,Common resident 1,,2026-03-01\n")
        f.write("S2,Marsh resident 2 (some form),,2026-04-01\n")  # a form in brackets: still counts
        f.write("S3,Mountain resident 3,,2025-05-01\n")  # last year: does not count
        f.write("S4,Coastal resident 4,,2026-10-01\n")  # after today: does not count
        f.write("S5,gull sp.,,2026-02-01\n")  # not a species: ignored
    situation = {
        "date": "2026-09-15",
        "species_seen": ["Summer breeder 1", "Not a real bird"],
        "ebird_data_file": ebird_file,
    }
    info = read_situation(toy_folder, load_profile(CAR_PROFILE), situation)
    names = info["problem"].species_names
    seen = sorted(names[index] for index in numpy.nonzero(info["state"].species_seen)[0])
    assert seen == ["Common resident 1", "Marsh resident 2", "Summer breeder 1"]
    assert [name for name, suggestions in info["unmatched_names"]] == ["Not a real bird"]  # listed, not dropped
    assert info["not_one_species"] == ["gull sp."]
    assert info["state"].week == 36
    assert info["state"].budget_remaining == 400.0  # the profile's budget when none is given


def test_alerts_at_known_and_new_locations(toy_folder):
    situation = {
        "date": "2026-09-15",
        "budget_remaining_dollars": 150,
        "alerts": [
            {"species": "Mega rarity 2", "location": "distant point", "first_reported": "2026-09-01"},
            {
                "species": "Brand-new vagrant",
                "location_name": "Shoreline Park",
                "latitude": 37.432,
                "longitude": -122.088,
                "first_reported": "2026-09-14",
            },
            {"species": "Point specialty 1", "location": "TOY4", "first_reported": "2026-09-14"},
        ],
    }
    info = read_situation(toy_folder, load_profile(CAR_PROFILE), situation)
    problem = info["problem"]
    alerts = info["state"].alerts
    assert [problem.species_names[alert.species] for alert in alerts] == [
        "Mega rarity 2",
        "Brand-new vagrant",
        "Point specialty 1",
    ]
    assert alerts[0].hotspot == 4 and alerts[2].hotspot == 4
    # The new location is a sixth hotspot, where only the alerted bird can be found
    assert alerts[1].hotspot == 5
    trip_there = problem.trips_visiting_hotspot[5][0]
    assert problem.trips[trip_there].name == "Shoreline Park"
    assert problem.trip_probabilities_by_week[:, trip_there, :].max() == 0
    # Reported 2 weeks ago and silent since: less likely than a bird reported yesterday. The toy
    # world has weekly stay probabilities 0.25 and 0.9, so nightly 0.25^(1/7) and 0.9^(1/7); a bird
    # found yesterday is still there today with the average of those (see belief_on_day).
    assert (
        alerts[0].probability_present
        < alerts[1].probability_present
        == pytest.approx(0.7 * 0.25 ** (1 / 7) + 0.3 * 0.9 ** (1 / 7))
    )
    # A regular species with an alert is counted only through the alert, and the user is told
    # the made-up vagrant is flagged as a name we do not know (in case it is a typo)
    assert [note["code"] for note in info["notes"]] == ["alert_species_unknown", "alert_species_in_tables"]
    assert (
        info["notes"][0]["names"][0]["typed"] == "Brand-new vagrant"
        and info["notes"][1]["species"] == "Point specialty 1"
    )
    assert problem.trip_probabilities_by_week[:, :, alerts[2].species].max() == 0


def test_an_alert_species_the_caller_knows_is_never_not_a_species_we_know(toy_folder):
    # a species the website's year model knows (species_elsewhere) but the home area's tables lack is planned as a
    # rarity
    situation = {
        "date": "2026-09-15",
        "species_elsewhere": ["Brand-new vagrant"],
        "alerts": [
            {
                "species": "Brand-new vagrant",
                "location_name": "Shoreline Park",
                "latitude": 37.432,
                "longitude": -122.088,
                "first_reported": "2026-09-14",
            }
        ],
    }
    info = read_situation(toy_folder, load_profile(CAR_PROFILE), situation)
    assert info["notes"] == [{"code": "alert_species_elsewhere", "species": "Brand-new vagrant"}]
    assert [info["problem"].species_names[alert.species] for alert in info["state"].alerts] == ["Brand-new vagrant"]
    assert (
        wording.warning(info["notes"][0])
        == "Brand-new vagrant is not in the home area’s tables, so near home it is treated as a rarity."
    )


def test_an_alert_next_to_a_hotspot_is_a_visit_to_that_hotspot(toy_folder):
    # Bayshore Marsh (hotspot 1) is at 37.459, -122.106; 0.005 degrees of latitude is about 0.56 km
    situation = {
        "date": "2026-09-15",
        "alerts": [
            {
                "species": "Brand-new vagrant",
                "location_name": "Marsh levee",
                "latitude": 37.464,
                "longitude": -122.106,
                "first_reported": "2026-09-14",
            }
        ],
    }
    info = read_situation(toy_folder, load_profile(CAR_PROFILE), situation)
    assert info["state"].alerts[0].hotspot == 1
    assert sum(len(trip.hotspot_indices) == 1 for trip in info["problem"].trips) == 5  # no extra hotspot was added
    assert info["alert_descriptions"][0]["location"] == "Marsh levee"
    assert info["alert_descriptions"][0]["near"] == "Bayshore Marsh"


def test_the_chance_on_the_trip_day_uses_the_nightly_model(toy_folder, alert_model):
    # Toy nightly stay probabilities: 0.25^(1/7) for the 70% short-stayers, 0.9^(1/7) for the rest
    short, long = 0.25 ** (1 / 7), 0.9 ** (1 / 7)
    situation = {
        "date": "2026-09-15",
        "alerts": [{"species": "Mega rarity 1", "location": "Distant Point", "first_reported": "2026-09-14"}],
    }
    info = read_situation(toy_folder, load_profile(CAR_PROFILE), situation)
    # Found yesterday, trip today: one night
    assert info["state"].alerts[0].probability_present == pytest.approx(0.7 * short + 0.3 * long)
    assert info["alert_descriptions"][0]["last_reported"] == "2026-09-14"
    # A trip tomorrow (Sep 16, the same week): two nights; nothing is known about today yet
    situation["trip_date"] = "2026-09-16"
    info = read_situation(toy_folder, load_profile(CAR_PROFILE), situation)
    assert info["state"].alerts[0].probability_present == pytest.approx(0.7 * short**2 + 0.3 * long**2)
    assert info["alert_descriptions"][0]["belief_day"] == day_number("2026-09-16")
    # The same as belief_on_day (bigbird/alerts.py), which test_alerts.py checks by brute force
    assert info["state"].alerts[0].belief == pytest.approx(
        alert_model.belief_on_trip_day(
            day_number("2026-09-14"), day_number("2026-09-14"), day_number("2026-09-16"), day_number("2026-09-14")
        )
    )
    # The planner's "this week" is the week of `date`: a trip date in the next week is refused
    situation["trip_date"] = "2026-09-17"
    with pytest.raises(ValueError):
        read_situation(toy_folder, load_profile(CAR_PROFILE), situation)


# Every "still there" chance is for the trip day (report Sec. 2, Eq. 1). The toy alert model has 70% short stays (q =
# 0.25 a week) and 30% long stays (q = 0.9 a week), nightly q = weekly^(1/7), and a bird that is there is reported on a
# day with chance r = 1 - 0.2^(1/7).
def toy_nightly_numbers():
    fractions = [0.7, 0.3]
    nightly = [0.25 ** (1 / 7), 0.9 ** (1 / 7)]
    return fractions, nightly, 1 - 0.2 ** (1 / 7)


def alert_on(toy_folder, first_reported, last_reported=None, trip_date=None):
    alert = {"species": "Mega rarity 1", "location": "Distant Point", "first_reported": first_reported}
    if last_reported is not None:
        alert["last_reported"] = last_reported
    situation = {"date": "2026-09-15", "alerts": [alert]}
    if trip_date is not None:
        situation["trip_date"] = trip_date
    info = read_situation(toy_folder, load_profile(CAR_PROFILE), situation)
    return info["alert_descriptions"][0], info["state"].alerts[0]


def test_a_bird_reported_on_the_trip_day_is_there_that_day(toy_folder):
    # same day: no percentage, "reported today"; the planner counts it as there (chance 1), and
    # only its stay type is uncertain: first found 2 days ago, so P(type j) ~ fraction_j * q_j^2
    description, alert = alert_on(toy_folder, "2026-09-13", "2026-09-15")
    assert description["reported_on_trip_day"] and description["belief_day"] == day_number("2026-09-15")
    assert description["last_reported"] == "2026-09-15"
    assert alert.probability_present == pytest.approx(1.0)
    fractions, nightly, r = toy_nightly_numbers()
    weights = [fractions[j] * nightly[j] ** 2 for j in range(2)]
    assert alert.belief[0] == pytest.approx(weights[0] / sum(weights))
    # a week later: each type stays 7 more nights with its weekly chance
    assert description["probability_there_a_week_later"] == pytest.approx(
        (weights[0] * 0.25 + weights[1] * 0.9) / sum(weights)
    )


def test_a_bird_reported_yesterday_gets_the_chance_for_the_trip_day(toy_folder):
    # found yesterday, nothing since, trip today: (stays one more night) / 1 = sum of fraction_j * q_j
    description, alert = alert_on(toy_folder, "2026-09-14")
    fractions, nightly, r = toy_nightly_numbers()
    assert not description["reported_on_trip_day"] and description["belief_day"] == day_number("2026-09-15")
    assert description["probability_there"] == pytest.approx(fractions[0] * nightly[0] + fractions[1] * nightly[1])
    # reported today, trip tomorrow: the same one night ahead, and a percentage (not "reported today")
    tomorrow, alert = alert_on(toy_folder, "2026-09-15", trip_date="2026-09-16")
    assert not tomorrow["reported_on_trip_day"] and tomorrow["belief_day"] == day_number("2026-09-16")
    assert tomorrow["probability_there"] == pytest.approx(description["probability_there"])


def test_an_older_report_with_silent_days_gets_a_lower_chance_for_the_trip_day(toy_folder):
    # found 3 days ago (Sep 12), silent on Sep 13 and 14, trip today (Sep 15). By Bayes, per type:
    #   (A) left after the day it was found: fraction * (1 - q)
    #   (B) still there after Sep 14 with two silent days: fraction * q^3 * (1 - r)^2
    #   there on the trip day: fraction * q^3 * (1 - r)^2   (the same event as (B): the trip is the next day)
    description, alert = alert_on(toy_folder, "2026-09-12")
    fractions, nightly, r = toy_nightly_numbers()
    left = sum(fractions[j] * (1 - nightly[j]) for j in range(2))
    still = sum(fractions[j] * nightly[j] ** 3 * (1 - r) ** 2 for j in range(2))
    assert description["probability_there"] == pytest.approx(still / (left + still))
    yesterday, alert = alert_on(toy_folder, "2026-09-14")
    assert description["probability_there"] < yesterday["probability_there"]


def test_the_screens_say_reported_today_or_a_chance_for_the_trip_day(toy_folder, tmp_path, capsys):
    for last_reported, expected in [("2026-09-15", "Reported today"), ("2026-09-14", "Last reported Mon Sep 14")]:
        situation = {
            "date": "2026-09-15",
            "alerts": [
                {
                    "species": "Mega rarity 1",
                    "location": "Distant Point",
                    "first_reported": "2026-09-13",
                    "last_reported": last_reported,
                }
            ],
        }
        result = recommend.compute(toy_folder, CAR_PROFILE, write_situation(tmp_path, situation), screen="chase")
        output = capsys.readouterr().out
        card = result["data"]["cards"][0]
        assert expected in output and card["day"] == "2026-09-15"
        assert card["reported_on_the_day"] == (last_reported == "2026-09-15")
        if last_reported == "2026-09-15":
            # there (certain) x find (70%, assumed): the first day of the row is 70%
            assert card["success_by_day"][0] == {"date": "2026-09-15", "chance": pytest.approx(0.7)}
            # the bird is on this week's plan, so its card judges its best day this week: today, in brackets
            assert "Chance by day       [Tue 70%]" in output and card["judged_day"] == "2026-09-15"


def test_the_chase_card_follows_the_plan(toy_folder, tmp_path, capsys):
    situation = {
        "date": "2026-09-15",
        "budget_remaining_dollars": 150,
        "alerts": [{"species": "Mega rarity 1", "location": "Neighborhood Park", "first_reported": "2026-09-14"}],
    }
    result = recommend.compute(toy_folder, CAR_PROFILE, write_situation(tmp_path, situation), screen="chase")
    output = capsys.readouterr().out
    assert "Last reported Mon Sep 14 · First reported Mon Sep 14" in output
    description = result["situation"]["alert_descriptions"][0]
    problem, state = result["situation"]["problem"], result["situation"]["state"]
    hotspot = description["hotspot"]
    through = problem.trips_visiting_hotspot[hotspot]
    # "go now" exactly when this week's planned outing goes there, checked directly
    plan, value = planner.best_greedy_plan(problem, state)
    action = first_trip(plan, state.week)
    planned = action != STAY_HOME and hotspot in problem.trips[action].hotspot_indices
    assert description["planned"] == planned and (description["verdict"]["code"] == "on_plan") == planned
    if planned:
        assert description["chase_trip"] == action
    else:  # the card shows this week's affordable outing through the bird with the most expected new species
        expected = problem.expected_new_species_this_week(state)
        assert expected[description["chase_trip"]] == max(
            expected[trip] for trip in through if problem.can_afford(state, trip)
        )
        later = [
            week
            for week in sorted(plan)
            if week > state.week and hotspot in problem.trips[plan[week][0]].hotspot_indices
        ]
        assert description["verdict"]["code"] in ["saves_money", "later_visit", "not_in_plan"]
        assert (description["verdict"].get("visit") is not None) == (len(later) > 0)
    headline, line = wording.chase_verdict(description["verdict"])
    assert headline in output and line in output


def test_a_chase_the_plan_skips_says_why_and_never_promises_the_bird_later(toy_folder, tmp_path):
    # with $150 in September the toy plan stays home to save money for the fall; the verdict says so, and gives the
    # chance the bird is still there when the plan next goes to that hotspot (worked out here from the belief)
    profile = load_profile(CAR_PROFILE)
    problem = BigYearProblem(toy_world.make_toy_tables(), profile)
    situation = {"date": "2026-09-15", "budget_remaining_dollars": 150}
    first = recommend.compute(toy_folder, CAR_PROFILE, write_situation(tmp_path, situation), show=False)
    assert first["action"] == STAY_HOME and len(first["plan"]) > 0
    problem = first["situation"]["problem"]
    next_week = min(first["plan"])
    visited_later = problem.hotspot_names[problem.trips[first["plan"][next_week][0]].hotspot_indices[0]]
    situation["alerts"] = [{"species": "Mega rarity 1", "location": visited_later, "first_reported": "2026-09-14"}]
    result = recommend.compute(toy_folder, CAR_PROFILE, write_situation(tmp_path, situation), show=False)
    description = result["situation"]["alert_descriptions"][0]
    if result["action"] == STAY_HOME:
        state, plan = result["situation"]["state"], result["plan"]
        verdict = description["verdict"]
        assert verdict["code"] == "saves_money" and verdict["saved_for"] == screens.week_of(min(plan), 2026)
        # the reason in numbers: the chase outing's cost, and the plan's own new birds in the week saved for
        assert verdict["cost"] == pytest.approx(problem.trip_costs[description["chase_trip"]])
        assert verdict["expected_then"] == pytest.approx(screens.expected_by_week(problem, state, plan)[min(plan)])
        visits = [
            week for week in sorted(plan) if description["hotspot"] in problem.trips[plan[week][0]].hotspot_indices
        ]
        if len(visits) > 0:
            weekly_stay = numpy.array([0.25, 0.9])
            still_there = float((description["belief"] * weekly_stay ** (visits[0] - state.week)).sum())
            assert verdict["still_there"] == pytest.approx(still_there)
            assert verdict["visit"] == screens.week_of(visits[0], 2026)
    # with no money limit nothing is saved: the reason is the rest of the year
    free = os.path.join(PROJECT_FOLDER, "bigbird", "demo", "profile.json")
    result = recommend.compute(
        toy_folder,
        free,
        write_situation(
            tmp_path,
            {
                "date": "2026-05-12",
                "alerts": [
                    {"species": "Mega rarity 1", "location": "Neighborhood Park", "first_reported": "2026-05-11"},
                    {"species": "Mega rarity 2", "location": "Distant Point", "first_reported": "2026-05-11"},
                ],
            },
        ),
        show=False,
    )
    visited = (
        [] if result["action"] == STAY_HOME else result["situation"]["problem"].trips[result["action"]].hotspot_indices
    )
    skipped = [
        d for d in result["situation"]["alert_descriptions"] if "chase_trip" in d and d["hotspot"] not in visited
    ]
    later = [week for week in result["plan"] if week > result["situation"]["state"].week]
    for description in skipped:
        visits = [
            week
            for week in sorted(later)
            if description["hotspot"] in result["situation"]["problem"].trips[result["plan"][week][0]].hotspot_indices
        ]
        if len(visits) > 0:  # the plan goes there later: it says when, and the chance it is still there then
            assert description["verdict"]["code"] == "later_visit"
            assert description["verdict"]["visit"] == screens.week_of(visits[0], 2026)
        else:
            assert description["verdict"] == {"code": "not_in_plan"}


def test_the_chase_card_says_go_now_when_the_plan_goes_there(toy_folder, tmp_path):
    # a bird at a hotspot of this week's planned outing gets "go now"; one elsewhere "wait"
    first = recommend.compute(toy_folder, CAR_PROFILE, write_situation(tmp_path, {"date": "2026-05-12"}), show=False)
    problem = first["situation"]["problem"]
    assert first["action"] != STAY_HOME
    on_outing = problem.trips[first["action"]].hotspot_indices[0]
    elsewhere = [
        hotspot
        for hotspot in problem.trips_visiting_hotspot
        if hotspot not in problem.trips[first["action"]].hotspot_indices
    ][0]
    names = problem.hotspot_names
    situation = {
        "date": "2026-05-12",
        "alerts": [
            {"species": "Mega rarity 1", "location": names[on_outing], "first_reported": "2026-05-12"},
            {"species": "Mega rarity 2", "location": names[elsewhere], "first_reported": "2026-05-12"},
        ],
    }
    result = recommend.compute(toy_folder, CAR_PROFILE, write_situation(tmp_path, situation), show=False)
    visited = [] if result["action"] == STAY_HOME else problem.trips[result["action"]].hotspot_indices
    for description in result["situation"]["alert_descriptions"]:
        assert (description["verdict"]["code"] == "on_plan") == (description["hotspot"] in visited)


def test_an_alert_for_a_species_already_seen_is_ignored(toy_folder):
    situation = {
        "date": "2026-09-15",
        "species_seen": ["Mega rarity 2"],
        "alerts": [{"species": "Mega rarity 2", "location": "Distant Point", "first_reported": "2026-09-14"}],
    }
    info = read_situation(toy_folder, load_profile(CAR_PROFILE), situation)
    assert len(info["state"].alerts) == 0
    assert info["alert_descriptions"][0]["on_list"]


def test_a_sure_cheap_alert_late_in_the_year_is_chased(toy_folder, tmp_path):
    # Everything ordinary is already seen and money is short: the only thing worth doing is to
    # chase a bird reported this week at the cheapest hotspot.
    all_ordinary = [species["common_name"] for species in toy_world.make_toy_tables().species]
    situation = {
        "date": "2026-12-20",
        "budget_remaining_dollars": 15,
        "species_seen": all_ordinary,
        "alerts": [{"species": "Mega rarity 1", "location": "Neighborhood Park", "first_reported": "2026-12-19"}],
    }
    result = recommend.compute(toy_folder, CAR_PROFILE, write_situation(tmp_path, situation), show=False)
    assert result["action_name"] == "Neighborhood Park"

    situation["alerts"] = []
    result = recommend.compute(toy_folder, CAR_PROFILE, write_situation(tmp_path, situation), show=False)
    assert result["action"] == STAY_HOME


def test_alerts_need_an_alert_model(tmp_path):
    folder = str(tmp_path / "no_alerts")
    save_tables(toy_world.make_toy_tables(), folder)
    situation = {
        "date": "2026-09-15",
        "alerts": [{"species": "Mega rarity 1", "location": "Distant Point", "first_reported": "2026-09-14"}],
    }
    with pytest.raises(ValueError):
        read_situation(folder, load_profile(CAR_PROFILE), situation)
    # Without alerts it works, and uses the receding horizon planner
    situation["alerts"] = []
    result = recommend.compute(folder, CAR_PROFILE, write_situation(tmp_path, situation), show=False)
    problem, state = result["situation"]["problem"], result["situation"]["state"]
    assert result["action"] == STAY_HOME or problem.can_afford(state, result["action"])


def test_hours_override_rebuilds_the_trips_and_lists_what_is_too_far(toy_folder, tmp_path, capsys):
    # With the profile's 8 hours, Distant Point (about 6.5 h by the straight-line estimate) is a
    # trip; with --hours 3 it is over the limit, and the tool says so by name
    situation = write_situation(tmp_path, {"date": "2026-09-15"})
    result = recommend.compute(toy_folder, CAR_PROFILE, situation, show=False)
    assert "Distant Point" in [trip.name for trip in result["situation"]["problem"].trips]
    result = recommend.compute(toy_folder, CAR_PROFILE, situation, hours=3)
    problem = result["situation"]["problem"]
    assert problem.profile.outing_hours_limit == 3.0
    assert "Distant Point" not in [trip.name for trip in problem.trips]
    too_far = [row for row in result["data"]["out_of_reach"] if row["hotspot"] == "Distant Point"]
    assert len(too_far) == 1 and too_far[0]["kind"] == "hours" and "outing limit is 3.0" in too_far[0]["reason"]
    with pytest.raises(ValueError):
        recommend.compute(toy_folder, CAR_PROFILE, situation, show=False, hours=0)


def test_the_tool_recommends_receding_horizons_own_first_trip(toy_folder, tmp_path):
    # the recommendation is the first trip of the receding-horizon plan, and the plan's value is the "By Dec 31" number
    situation = {
        "date": "2026-09-15",
        "budget_remaining_dollars": 150,
        "alerts": [
            {"species": "Mega rarity 1", "location": "Neighborhood Park", "first_reported": "2026-09-14"},
            {"species": "Mega rarity 2", "location": "Coastal Bluffs", "first_reported": "2026-09-13"},
        ],
    }
    result = recommend.compute(toy_folder, CAR_PROFILE, write_situation(tmp_path, situation), show=False)
    problem, state = result["situation"]["problem"], result["situation"]["state"]
    planner_action = receding_horizon_action(problem, state)
    assert result["action"] == planner_action
    assert result["expected_new_species"] == pytest.approx(planner.best_greedy_plan(problem, state)[1])


# the receding-horizon action: the first week of the best greedy plan
def receding_horizon_action(problem, state):
    return first_trip(best_greedy_plan(problem, state)[0], state.week)


# the first trip a plan takes in a week, or STAY_HOME
def first_trip(plan, week):
    trips = plan.get(week, [])
    return trips[0] if len(trips) > 0 else STAY_HOME


# a mistake in an input file gives one line saying what to fix, not a traceback
@pytest.mark.parametrize(
    "situation, message",
    [
        ({"budget_remaining_dollars": 50}, 'needs a "date"'),
        ({"date": "Nov 14"}, '"date" must be a date like 2026-11-14'),
        ({"date": "2026-11-14", "dat": "x"}, "unknown key 'dat'"),
        ({"date": "2026-11-14", "budget_remaining_dollars": -5}, "0 or more"),
        ({"date": "2026-11-14", "species_seen": "Mallard"}, "must be a list"),
        ({"date": "2026-11-14", "species_seen": ["Mallard", 3]}, "must be a list of names"),
        ({"date": "2026-11-14", "alerts": None}, '"alerts" must be a list'),
        (
            {"date": "2026-11-14", "alerts": [{"species": "Snowy Owl", "first_reported": "2026-11-10"}]},
            'needs "location"',
        ),
        ({"date": "2026-11-14", "alerts": [{"species": "Snowy Owl", "location": "TOY1"}]}, 'needs "first_reported"'),
        (
            {
                "date": "2026-11-14",
                "alerts": [{"species": "Snowy Owl", "location": "Nowhere", "first_reported": "2026-11-10"}],
            },
            "not a hotspot in the tables",
        ),
        (
            {
                "date": "2026-11-14",
                "alerts": [{"species": "Snowy Owl", "location": "TOY1", "first_reported": "2026-11-20"}],
            },
            "first_reported <= last_reported <= date",
        ),
        (
            {"date": "2026-11-14", "trip_date": "2026-11-12"},
            "trip_date must be on or after date (Sat Nov 14), not 2026-11-12",
        ),
    ],
)
def test_situation_mistakes_give_one_line(toy_folder, tmp_path, monkeypatch, situation, message):
    filename = write_situation(tmp_path, situation)
    monkeypatch.setattr(recommend, "DEFAULT_TABLES", toy_folder)
    monkeypatch.setattr("sys.argv", ["bigbird/recommend.py", "weekend", "--situation", filename])
    with pytest.raises(SystemExit) as stop:
        recommend.main()
    assert message in str(stop.value) and "\n" not in str(stop.value)


def test_file_mistakes_give_one_line(toy_folder, tmp_path, monkeypatch):
    bad_json = str(tmp_path / "bad.json")
    with open(bad_json, "w") as f:
        f.write("{ not json")
    good = write_situation(tmp_path, {"date": "2026-11-14"})
    for arguments, message in [
        (["--situation", bad_json], "is not valid JSON"),
        (["--situation", good, "--profile", bad_json], "is not valid JSON"),
        (["--situation", str(tmp_path / "missing.json")], "No such file"),
        (["--situation", good, "--hours", "-2"], "--hours must be positive"),
    ]:
        monkeypatch.setattr(recommend, "DEFAULT_TABLES", toy_folder)
        monkeypatch.setattr("sys.argv", ["bigbird/recommend.py", "weekend"] + arguments)
        with pytest.raises(SystemExit) as stop:
            recommend.main()
        assert message in str(stop.value)
    monkeypatch.setattr(recommend, "DEFAULT_TABLES", str(tmp_path))
    monkeypatch.setattr("sys.argv", ["bigbird/recommend.py", "weekend", "--situation", good])
    with pytest.raises(SystemExit) as stop:
        recommend.main()
    assert "no tables in" in str(stop.value)


def test_no_options_means_the_weekend_plan_for_the_default_files(toy_folder, tmp_path, monkeypatch, capsys):
    """With no options the tool plans this week from profile.json and situation.json; morning and chase use them too."""
    monkeypatch.setattr(recommend, "DEFAULT_TABLES", toy_folder)
    monkeypatch.setattr(recommend, "DEFAULT_PROFILE_FILE", CAR_PROFILE)
    monkeypatch.setattr(recommend, "DEFAULT_SITUATION_FILE", write_situation(tmp_path, {"date": "2026-05-12"}))
    for argv, title in [
        (["bigbird/recommend.py"], "Big Bird · This week"),
        (["bigbird/recommend.py", "chase"], "You have no alerts"),
        (["bigbird/recommend.py", "morning", "--done", "Bayshore Marsh", "--hours-left", "3"], "Big Bird · Today"),
    ]:
        monkeypatch.setattr("sys.argv", argv)
        recommend.main()
        assert title in capsys.readouterr().out


def test_a_situation_with_only_a_date_and_an_ebird_file_works(toy_folder, tmp_path):
    """The year list comes from the birder's eBird "Download My Data" file: this year's species up to the date."""
    ebird_file = str(tmp_path / "MyEBirdData.csv")
    names = toy_world.make_toy_tables().species_names()
    with open(ebird_file, "w") as f:
        f.write("Submission ID,Common Name,Scientific Name,Date\n")
        f.write("S1,{},,2026-03-01\nS2,{},,2026-04-20\nS3,{},,2025-12-30\n".format(names[0], names[1], names[2]))
    situation = write_situation(tmp_path, {"date": "2026-05-12", "ebird_data_file": ebird_file})
    result = recommend.compute(toy_folder, CAR_PROFILE, situation, show=False)
    seen = result["situation"]["state"].species_seen
    assert seen[0] and seen[1] and not seen[2]  # last year's sighting does not count
    assert int(seen.sum()) == 2 and "Year list 2 species" in "\n".join(result["lines"])
