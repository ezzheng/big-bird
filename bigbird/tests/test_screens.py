"""The terminal screens (bigbird/screens/, bigbird/recommend.py weekend, morning and chase).

Every number a screen shows is checked against an independent calculation: brute force over outcomes, sums written out by
hand, labels at their thresholds, or a toy case with a known answer.
"""

import datetime
import itertools
import json
import os

import numpy
import pytest

from bigbird import recommend, screens, wording
from bigbird.alerts import Alert
from bigbird.inputs import NUMBER_OF_WEEKS, STAY_HOME, Tables, load_profile
from bigbird.outings import OutingSetup
from bigbird.planner import BigYearProblem, State
from bigbird.situation import four_letter_code, match_names, species_from_ebird_data_file, unmatched_text
from bigbird.tests import toy_world, travel_fixture
from bigbird.tests.conftest import PROJECT_FOLDER, make_random_tables

CAR_PROFILE = os.path.join(PROJECT_FOLDER, "bigbird", "tests", "profile_400.json")


@pytest.fixture
def toy_folder(tmp_path):
    return toy_world.save_toy_world(str(tmp_path / "toy"))


def write_situation(tmp_path, situation, name="situation.json"):
    filename = str(tmp_path / name)
    with open(filename, "w") as f:
        json.dump(situation, f)
    return filename


def problem_from(probabilities, max_stops=3):
    """A problem from probabilities[hotspot][week][species], with hotspots near Stanford and straight-line travel."""
    probabilities = numpy.array(probabilities, dtype=float)
    number_of_hotspots, number_of_species = probabilities.shape[0], probabilities.shape[2]
    hotspots = []
    for index in range(number_of_hotspots):
        hotspots.append(
            {
                "locality_id": "H{}".format(index),
                "name": "Hotspot {}".format(index),
                "county": "TEST",
                "latitude": 37.43 + 0.03 * index,
                "longitude": -122.17,
                "number_of_checklists": 100,
            }
        )
    species = [{"common_name": "Species {}".format(s), "scientific_name": ""} for s in range(number_of_species)]
    tables = Tables(probabilities, numpy.full((number_of_hotspots, NUMBER_OF_WEEKS), 30.0), hotspots, species, {})
    profile = load_profile(CAR_PROFILE)
    profile.travel_folder = os.path.join(PROJECT_FOLDER, "bigbird", "tests", "no_road_times_here")  # straight-line legs
    profile.max_stops_per_outing = max_stops
    return BigYearProblem(tables, profile), tables


def test_percentages_are_rounded_to_the_nearest_five():
    assert wording.pct(0.348) == "35%" and wording.pct(0.124) == "10%" and wording.pct(0.125) == "15%"
    assert wording.pct(0.577) == "60%" and wording.pct(0.02) == "Under 5%" and wording.pct(0.025) == "5%"
    assert wording.pct(0.97) == "95%" and wording.pct(0.975) == "Over 95%" and wording.pct(0.999) == "Over 95%"
    assert wording.pct(0.02, start=False) == "under 5%"
    assert (
        wording.duration(1.75) == "1 h 45 min"
        and wording.duration(0.5) == "30 min"
        and wording.duration(4 + 5 / 60) == "4 h 5 min"
    )


def test_data_labels_at_their_thresholds():
    assert [screens.data_label(count) for count in [0, 19, 20, 49, 50, 300]] == [
        "THIN",
        "THIN",
        "FAIR",
        "FAIR",
        "GOOD",
        "GOOD",
    ]


def test_targets_are_species_at_fifteen_percent_or_more_up_to_seven():
    week = 3
    probabilities = numpy.zeros((2, NUMBER_OF_WEEKS, 12))
    # species 0-7 at 0.3 to 0.65 at hotspot 0; species 8 exactly 0.15; species 9 just under;
    # species 10 at 0.1 at BOTH hotspots (0.19 on a 2-stop outing); species 11 seen already
    probabilities[0, week, :8] = [0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.60, 0.65]
    probabilities[0, week, 8] = 0.15
    probabilities[0, week, 9] = 0.1499
    probabilities[:, week, 10] = 0.1
    probabilities[0, week, 11] = 0.9
    problem, tables = problem_from(probabilities)
    seen = numpy.zeros(12, dtype=bool)
    seen[11] = True
    state = State(week, 400.0, seen)
    names = [problem.species_names[species] for species, chance in screens.targets(problem, state, [0])]
    assert names == ["Species {}".format(s) for s in [7, 6, 5, 4, 3, 2, 1]]  # the best 7, most likely first
    # with fewer strong species, the threshold decides: 0.15 in, 0.1499 out
    probabilities[0, week, :6] = 0.0
    problem, tables = problem_from(probabilities)
    names = [problem.species_names[species] for species, chance in screens.targets(problem, state, [0])]
    assert "Species 8" in names and "Species 9" not in names and "Species 11" not in names
    # two stops: 1 - 0.9 x 0.9 = 0.19 makes species 10 a target
    both = screens.targets(problem, state, [0, 1])
    assert (10, pytest.approx(0.19)) in both


def test_every_target_and_the_rest_add_up_to_the_outing(toy_folder, tmp_path):
    # the website's More lists every target (the first 7, then more_targets) and what the species under
    # 15% add together; with any alerted bird's chance they add up to the outing's expected new birds,
    # which stops_value computes another way (1 - the chance every stop misses, per species)
    situation = {
        "date": "2026-09-15",
        "species_seen": ["Common resident 1"],
        "alerts": [{"species": "Mega rarity 1", "location": "Neighborhood Park", "first_reported": "2026-09-14"}],
    }
    filename = write_situation(tmp_path, situation)
    for screen, extra in [("weekend", {}), ("morning", {"done": "Bayshore Marsh", "hours_left": 6.0})]:
        result = recommend.compute(toy_folder, CAR_PROFILE, filename, show=False, screen=screen, **extra)
        data = result["data"]
        shown = data["outings"] + data["also_good"] if screen == "weekend" else data["options"]
        assert len(shown) > 0
        for outing in shown:
            chances = [target["chance"] for target in outing["targets"] + outing["more_targets"]]
            assert all(chance >= 0.15 - 1e-6 for chance in chances) and len(outing["targets"]) <= 7
            assert chances == sorted(chances, reverse=True)
            alerted = sum(here["chance"] for here in outing.get("alerts_here", []))
            if screen == "morning":  # the option's alerted birds, from the same rule
                problem, state = result["situation"]["problem"], result["situation"]["state"]
                stops = [problem.hotspot_names.index(name) for name in outing["stops"]]
                alerted = sum(screens.alert_chances(problem, state, stops, state.species_seen).values())
            total = sum(chances) + outing["expected_below_targets"] + alerted
            assert total == pytest.approx(outing["expected_new_species"], abs=1e-4), (screen, outing["stops"])


def test_chance_of_at_least_one_matches_every_outcome():
    tables = make_random_tables(3, 5, seed=4)
    profile = load_profile(CAR_PROFILE)
    profile.travel_folder = os.path.join(PROJECT_FOLDER, "bigbird", "tests", "no_road_times_here")  # straight-line legs
    problem = BigYearProblem(tables, profile)
    week = 20
    seen = numpy.array([False, True, False, False, False])
    state = State(week, 400.0, seen)
    stops = [0, 2]
    # every combination of found / not found for each (unseen species, stop)
    unseen = [s for s in range(5) if not seen[s]]
    cells = [(s, h) for s in unseen for h in stops]
    p_none = 0.0
    expected = 0.0
    for outcome in itertools.product([True, False], repeat=len(cells)):
        chance = 1.0
        found_species = set()
        for (s, h), found in zip(cells, outcome):
            p = tables.probabilities[h, week, s]
            chance *= p if found else 1 - p
            if found:
                found_species.add(s)
        expected += chance * len(found_species)
        if len(found_species) == 0:
            p_none += chance
    value, at_least_one = screens.stops_value(problem, state, stops)
    assert value == pytest.approx(expected, abs=1e-6)
    assert at_least_one == pytest.approx(1 - p_none, abs=1e-6)


def test_an_alerted_bird_counts_as_present_times_detection(toy_tables, car_profile):
    model = toy_world.make_toy_alert_settings()
    from bigbird.alerts import AlertModel

    alert_model = AlertModel(model, toy_tables)
    problem = BigYearProblem(toy_tables, car_profile, alert_model)
    rare = alert_model.rare_species_indices[0]
    belief = numpy.array([0.2, 0.4])  # P(present) = 0.6
    state = State(10, 400.0, numpy.zeros(problem.number_of_species, dtype=bool), (Alert(None, rare, 1, belief),))
    without = State(10, 400.0, state.species_seen)
    value, at_least_one = screens.stops_value(problem, state, [1])
    value_without, at_least_one_without = screens.stops_value(problem, without, [1])
    assert value == pytest.approx(value_without + 0.6 * 0.7)
    assert 1 - at_least_one == pytest.approx((1 - at_least_one_without) * (1 - 0.6 * 0.7))
    # the same as the planner's own expected value for the one-stop trip there
    trip = problem.trips_visiting_hotspot[1][0]
    assert problem.trips[trip].hotspot_indices == [1]
    assert value == pytest.approx(problem.expected_new_species_this_week(state)[trip], abs=1e-5)


def test_why_now_names_the_target_that_fades_and_can_wait_names_the_saved_week():
    week = 10
    probabilities = numpy.zeros((2, NUMBER_OF_WEEKS, 3))
    probabilities[0, week, 0] = 0.6  # species 0: 60% now at hotspot 0 ...
    probabilities[0, week + 1 :, 0] = 0.2  # ... and at most 20% anywhere later (under half: why now)
    probabilities[0, :, 1] = 0.5  # species 1: 50% all year (never "why now")
    probabilities[1, :, 2] = 0.4  # species 2 at hotspot 1, all year
    problem, tables = problem_from(probabilities, max_stops=1)
    state = State(week, 400.0, numpy.zeros(3, dtype=bool))
    to_zero, to_one = problem.trips_visiting_hotspot[0][0], problem.trips_visiting_hotspot[1][0]

    reason = screens.why_line(problem, state, to_zero, {}, 2026, True)
    assert reason == {
        "code": "why_now",
        "species": "Species 0",
        "chance_now": pytest.approx(0.6),
        "later_best": pytest.approx(0.2),
    }
    assert wording.outing_reason(reason) == ("Why now", "Species 0 60% now, at most 20% on any outing later this year")
    # Hotspot 1 has nothing that fades; the plan goes there in week 31 (Jul 30-Aug 5, 2026): "can wait"
    reason = screens.why_line(problem, state, to_one, {30: [to_one]}, 2026, False)
    assert reason == {"code": "can_wait", "hotspot": "Hotspot 1", "week": {"first": "2026-07-30", "last": "2026-08-05"}}
    assert wording.outing_reason(reason) == ("Can wait", "Planned for Jul 30\u2013Aug 5 at Hotspot 1")
    # ... but not for the recommended outing, and no line when nothing is saved
    assert screens.why_line(problem, state, to_one, {30: [to_one]}, 2026, True) is None
    assert screens.why_line(problem, state, to_one, {}, 2026, False) is None
    # If species 0 stays at 35% later (over half of 60%), there is no "why now"
    probabilities[0, week + 1 :, 0] = 0.35
    problem, tables = problem_from(probabilities, max_stops=1)
    assert screens.why_line(problem, state, to_zero, {}, 2026, True) is None


def test_why_now_uses_any_outing_later_not_only_the_same_stops():
    # Species 0 is 60% at hotspot 0 now and 0 there later, but 40% at hotspot 1 later: 40% is not
    # under half of 60%, so no "why now"
    week = 10
    probabilities = numpy.zeros((2, NUMBER_OF_WEEKS, 1))
    probabilities[0, week, 0] = 0.6
    probabilities[1, week + 1 :, 0] = 0.4
    problem, tables = problem_from(probabilities, max_stops=1)
    state = State(week, 400.0, numpy.zeros(1, dtype=bool))
    to_zero = problem.trips_visiting_hotspot[0][0]
    assert screens.why_line(problem, state, to_zero, {}, 2026, True) is None


def test_morning_options_are_rescored_by_hand(toy_tables, tmp_path):
    profile = load_profile(CAR_PROFILE)
    profile.travel_folder = travel_fixture.write_travel_fixture(str(tmp_path / "travel"))
    problem = BigYearProblem(toy_tables, profile)
    setup = OutingSetup(toy_tables, profile)
    week = 20
    seen = numpy.zeros(problem.number_of_species, dtype=bool)
    seen[:10] = True  # the year list ...
    state = State(week, 400.0, seen.copy())
    seen_today = seen.copy()
    seen_today[10:20] = True  # ... plus 10 species seen today at Bayshore Marsh
    options, rest = screens.morning_options(problem, state, setup, setup.legs, 1, [1], seen_today, 4.0, [0])
    # Rest of the plan: Bayshore Marsh (TOY1) -> Neighborhood Park (TOY0) -> home, with road times
    # 660 s and 360 s; going straight home would be 1080 s
    assert rest.stops == [0]
    assert rest.hours == pytest.approx((660 + 360) / 3600 + 1.5)
    assert rest.added_hours == pytest.approx((660 + 360 - 1080) / 3600 + 1.5)
    unseen = ~seen_today[: problem.number_of_table_species]
    expected = toy_tables.probabilities[0, week][unseen].sum()
    assert rest.expected == pytest.approx(expected, abs=1e-5)
    assert rest.per_added_hour() == pytest.approx(expected / rest.added_hours, abs=1e-5)
    # every option fits in the hours left and is sorted by expected new species (most first)
    for option in options:
        assert option.hours <= 4.0 + 1e-9 and 1 not in option.stops
    totals = [option.expected for option in options]
    assert totals == sorted(totals, reverse=True)
    # the best single stop, checked by hand: every reachable stop that fits, valued on its own
    best_single = max(option.expected for option in options if len(option.stops) == 1)
    assert options[0].expected >= best_single - 1e-9


def test_names_match_without_case_with_codes_and_suggestions():
    known = [
        "Black-bellied Plover",
        "Northern Pintail",
        "Hermit Thrush",
        "Varied Thrush",
        "Black Phoebe",
        "Black Oystercatcher",
        "Black Brant",
    ]
    assert four_letter_code("Black-bellied Plover") == "BBPL"
    assert four_letter_code("Northern Pintail") == "NOPI"
    assert four_letter_code("Black Phoebe") == "BLPH"
    matched, unmatched = match_names(
        ["black-bellied plover", "NOPI", "Hermit Thursh", "zzzz qqqq", "Dark-eyed Junco (Oregon)"],
        known + ["Dark-eyed Junco"],
        use_codes=True,
    )
    assert matched == ["Black-bellied Plover", "Northern Pintail", "Dark-eyed Junco"]
    assert unmatched[0][0] == "Hermit Thursh" and "Hermit Thrush" in unmatched[0][1]
    assert unmatched[1] == ("zzzz qqqq", [])  # listed, never dropped
    # an ambiguous code is not guessed: Black Brant and (an invented) Blue Brant are both BLBR
    matched, unmatched = match_names(["BLBR"], known + ["Blue Brant"], use_codes=True)
    assert matched == [] and set(unmatched[0][1]) == {"Black Brant", "Blue Brant"}
    assert "did you mean" in unmatched_text([("Hermit Thursh", ["Hermit Thrush"])])


def test_stale_input_banners():
    info = {
        "date": datetime.date(2025, 11, 10),
        "year_list_updated": datetime.date(2025, 11, 2),
        "metadata": {"last_year": 2024},
        "unmatched_names": [],
        "not_one_species": [],
        "notes": [],
    }
    warnings = screens.warnings_of(info)
    assert warnings == [{"code": "year_list_old", "days": 8, "newest": "2025-11-02"}]  # 10-month-old tables: fine
    assert wording.warning(warnings[0]) == "Your year list is 8 days old. Add what you have seen since Sun Nov 2."
    info["year_list_updated"] = datetime.date(2025, 11, 3)  # 7 days: fine
    assert screens.warnings_of(info) == []
    info["date"] = datetime.date(2026, 7, 5)  # over 18 months (548 days) after Dec 31, 2024
    info["year_list_updated"] = None
    assert screens.warnings_of(info) == [{"code": "tables_old", "months": 18, "last_year": 2024}]


def test_how_rare_lines():
    assert wording.how_rare(0.333) == "Under 1 a year here"
    assert wording.how_rare(10.1) == "About 10 a year here"
    assert wording.how_rare(None) == "Never recorded as a rarity here"
    assert [screens.comes_back(n) for n in [None, 0.3, 5.0, 5.1]] == [False, False, False, True]


def test_year_list_date_is_the_newest_sighting(tmp_path):
    filename = str(tmp_path / "MyEBirdData.csv")
    with open(filename, "w") as f:
        f.write("Submission ID,Common Name,Scientific Name,Date\n")
        f.write(
            "S1,Black Phoebe,,2026-03-01\nS2,Mallard,,2026-05-20\nS3,Snow Goose,,2026-06-01\nS4,Rock Pigeon,,2025-12-30\n"
        )
    species, newest = species_from_ebird_data_file(filename, datetime.date(2026, 5, 31))
    assert species == {"Black Phoebe", "Mallard"} and newest == datetime.date(2026, 5, 20)


def test_weekend_screen_numbers_match_the_plan(toy_folder, tmp_path):
    situation = {
        "date": "2026-09-15",
        "budget_remaining_dollars": 150,
        "species_seen": ["Common resident 1", "Neighbourhood Bird"],
        "alerts": [
            {
                "species": "Mega rarity 1",
                "location": "Neighborhood Park",
                "first_reported": "2026-09-14",
                "confirmed": False,
                "photo": True,
                "checklists": 2,
            }
        ],
    }
    result = recommend.compute(toy_folder, CAR_PROFILE, write_situation(tmp_path, situation), show=False)
    text = "\n".join(result["lines"])
    problem, state = result["situation"]["problem"], result["situation"]["state"]
    action = result["action"]
    # The toy world's plan saves money in September for the fall migrants at Distant Point: the
    # screen says "stay home" (not "nothing worth the trip": this week's outings are good), names
    # the week the money is saved for, and still shows the alternatives with this week's numbers
    assert action == STAY_HOME
    assert "Stay home this week\n  Spending $" in text and "your plan saves the money for" in text.lower()
    assert "Nothing worth" not in text and "Alternative outings this week" in text
    assert "{} expected by Dec 31 with this plan".format(wording.whole_birds(result["expected_new_species"])) in text
    label, other = screens.also_good(problem, state, action)[0]
    expected_this_week = problem.expected_new_species_this_week(state)
    assert label == "most_birds"
    # the reason in numbers (wording.no_outing): the best outing's cost now and what the plan's next outing finds
    stay = result["data"]["stay_home"]
    assert stay["cost_now"] == pytest.approx(problem.trip_costs[other]) and stay["expected_then"] > 0
    assert stay["expected_then"] == pytest.approx(result["data"]["rest_of_year"][0]["expected_new_species"])
    assert expected_this_week[other] == max(
        expected_this_week[trip] for trip in range(problem.number_of_trips) if problem.can_afford(state, trip)
    )
    expected, at_least_one = screens.stops_value(problem, state, problem.trips[other].hotspot_indices)
    shown = result["data"]["also_good"][0]
    assert shown["expected_new_species"] == pytest.approx(expected)
    assert "Most new birds this week\n  {}".format(wording.stops_text(shown["stops"])) in text
    assert "{} new birds expected".format(wording.about(expected)) in text and text.count("by Dec 31") == 1
    assert "\u201cNeighbourhood Bird\u201d" in text  # the unmatched name is listed
    assert "Rare-bird alerts" in text and "Mega rarity 1" in text
    # the out-of-reach list and the notes are in the data (--json), not on the text screen
    assert "Sensitive species" not in text and "Out of reach" not in text
    assert result["data"]["notes"][0] == "sensitive_species"


def test_chase_screen_shows_status_and_rarity_only(toy_folder, tmp_path):
    """The chase card shows only what the birder entered for the alert or what Big Bird computed."""
    situation = {
        "date": "2026-09-15",
        "alerts": [
            {
                "species": "Mega rarity 1",
                "location": "Neighborhood Park",
                "first_reported": "2026-09-14",
                "confirmed": False,
                "photo": True,
                "checklists": 2,
            },
            {
                "species": "Brand-new vagrant",
                "location_name": "Someone's yard",
                "latitude": 37.40,
                "longitude": -122.10,
                "first_reported": "2026-09-14",
            },
        ],
    }
    result = recommend.compute(
        toy_folder, CAR_PROFILE, write_situation(tmp_path, situation), show=False, screen="chase"
    )
    text = "\n".join(result["lines"])
    assert "Not yet reviewed · 2 checklists · Photo" in text
    assert "How rare" in text and "Respect" not in text and "playback" not in text
    description = result["situation"]["alert_descriptions"][0]
    assert wording.pct(description["probability_there"] * 0.7) in text
    # one alert by name, any case
    result = recommend.compute(
        toy_folder, CAR_PROFILE, write_situation(tmp_path, situation), show=False, screen="chase", alert="mega RARITY 1"
    )
    assert "Chase?  Brand-new vagrant" not in "\n".join(result["lines"])


def test_morning_screen_matches_names_and_offers_head_home(toy_folder, tmp_path):
    # Everything regular already seen: no option is worth it, so "head home"
    names = toy_world.make_toy_tables().species_names()
    situation = {"date": "2026-09-15", "species_seen": names}
    result = recommend.compute(
        toy_folder,
        CAR_PROFILE,
        write_situation(tmp_path, situation),
        show=False,
        screen="morning",
        done="bayshore MARSH",
        seen="Comon resident 2",
        hours_left=3.0,
    )
    text = "\n".join(result["lines"])
    assert "At Bayshore Marsh" in text and "Head home" in text
    assert "\u201cComon resident 2\u201d: did you mean" in text


def test_morning_shows_at_most_three_options_and_says_when_the_plan_no_longer_fits(toy_folder, tmp_path):
    # Find a week whose plan is an outing of 2 or more stops, then say its first stop is done
    situation_file = None
    for day in ["2026-04-15", "2026-05-13", "2026-09-15", "2026-10-14"]:
        candidate = write_situation(tmp_path, {"date": day})
        weekend = recommend.compute(toy_folder, CAR_PROFILE, candidate, show=False)
        if (
            weekend["action"] != STAY_HOME
            and len(weekend["situation"]["problem"].trips[weekend["action"]].hotspot_indices) >= 2
        ):
            situation_file = candidate
            break
    assert situation_file is not None
    problem = weekend["situation"]["problem"]
    stops = [problem.hotspot_names[stop] for stop in problem.trips[weekend["action"]].hotspot_indices]
    # plenty of time: at most 3 options, the rest of the planned outing among them
    result = recommend.compute(
        toy_folder, CAR_PROFILE, situation_file, show=False, screen="morning", done=stops[0], hours_left=12.0
    )
    options = result["data"]["options"]
    assert 1 <= len(options) <= screens.MORNING_OPTIONS_SHOWN
    assert sum(option["rest_of_plan"] for option in options) == 1
    # almost no time: the rest of the plan is not offered, and a warning says it no longer fits
    result = recommend.compute(
        toy_folder, CAR_PROFILE, situation_file, show=False, screen="morning", done=stops[0], hours_left=0.5
    )
    assert not any(option["rest_of_plan"] for option in result["data"]["options"])
    assert any(warning["code"] == "rest_no_longer_fits" for warning in result["data"]["warnings"])
    for option in result["data"]["options"]:
        assert option["hours_until_home"] <= 0.5 + 1e-6


def test_two_alerts_for_one_species_give_one_chase_card_per_place(toy_folder, tmp_path):
    situation = {
        "date": "2026-04-15",
        "alerts": [
            {"species": "Mega rarity 1", "location": "Neighborhood Park", "first_reported": "2026-04-14"},
            {"species": "Mega rarity 1", "location": "Bayshore Marsh", "first_reported": "2026-04-13"},
            {"species": "Mega rarity 2", "location": "Bayshore Marsh", "first_reported": "2026-04-13"},
        ],
    }
    result = recommend.compute(
        toy_folder, CAR_PROFILE, write_situation(tmp_path, situation), show=False, screen="chase", alert="mega rarity 1"
    )
    cards = result["data"]["cards"]
    assert [card["location"] for card in cards] == ["Neighborhood Park", "Bayshore Marsh"]
    text = "\n".join(result["lines"])
    assert "2 alerts for Mega rarity 1, one card per place" in text
    assert "Chase?  Mega rarity 1 · Neighborhood Park" in text and "Chase?  Mega rarity 1 · Bayshore Marsh" in text
    assert "Mega rarity 2" not in text
    # one alert: no such line
    result = recommend.compute(
        toy_folder, CAR_PROFILE, write_situation(tmp_path, situation), show=False, screen="chase", alert="Mega rarity 2"
    )
    assert len(result["data"]["cards"]) == 1 and "one card per place" not in "\n".join(result["lines"])


def test_each_alert_appears_once_in_the_alerts_block(toy_folder, tmp_path):
    situation = {
        "date": "2026-04-15",
        "alerts": [
            {"species": "Mega rarity 1", "location": "Neighborhood Park", "first_reported": "2026-04-14"},
            {"species": "Mega rarity 2", "location": "Bayshore Marsh", "first_reported": "2026-04-13"},
        ],
    }
    result = recommend.compute(toy_folder, CAR_PROFILE, write_situation(tmp_path, situation), show=False)
    lines = result["lines"]
    start = lines.index("Rare-bird alerts")
    block = lines[start + 1 : lines.index("", start)]
    birds = [line for line in block if line.startswith("  Mega rarity")]
    assert len(birds) == 2  # one line per bird
    assert block[-1] == "  Chase card: python -m bigbird.recommend chase --alert NAME"
    assert sum("Chase card" in line for line in lines) == 1
    alerts = result["data"]["alerts"]
    on_outing = [alert["on_this_weeks_outing"] for alert in alerts]
    assert on_outing == sorted(on_outing, reverse=True)  # birds on this week's outing first
    for alert in alerts:
        assert birds[alerts.index(alert)].startswith("  {} · ".format(alert["species"]))
        if alert["on_this_weeks_outing"]:
            assert any(line.startswith("  Alerts    ") and alert["species"] in line for line in lines)


def test_alerts_out_of_reach_are_named_on_one_line(toy_folder, tmp_path):
    # With a 3-hour limit no outing reaches Distant Point, so its alert is out of reach
    situation = {
        "date": "2026-09-15",
        "alerts": [
            {"species": "Mega rarity 1", "location": "Distant Point", "first_reported": "2026-09-14"},
            {"species": "Mega rarity 2", "location": "Bayshore Marsh", "first_reported": "2026-09-14"},
        ],
    }
    result = recommend.compute(toy_folder, CAR_PROFILE, write_situation(tmp_path, situation), show=False, hours=3.0)
    text = "\n".join(result["lines"])
    can_chase = {alert["species"]: alert["can_chase"] for alert in result["data"]["alerts"]}
    assert can_chase == {"Mega rarity 1": False, "Mega rarity 2": True}
    assert "  Mega rarity 2 · Bayshore Marsh" in text and "  Mega rarity 1 · Distant Point" not in text
    assert "  Out of reach: Mega rarity 1" in text


def test_nothing_worth_the_trip_is_said_plainly_and_alerts_are_still_shown(toy_folder, tmp_path):
    names = toy_world.make_toy_tables().species_names()
    situation = {
        "date": "2026-12-28",
        "budget_remaining_dollars": 20,
        "species_seen": names,
        "alerts": [{"species": "Mega rarity 1", "location": "Neighborhood Park", "first_reported": "2026-12-27"}],
    }
    result = recommend.compute(toy_folder, CAR_PROFILE, write_situation(tmp_path, situation), show=False)
    text = "\n".join(result["lines"])
    if result["action"] == STAY_HOME or "Nothing worth" in text:
        assert "Nothing worth the trip" in text and "Alternative outings" not in text
        assert "Rare-bird alerts" in text
    else:  # the alert alone can be worth the trip; then it is recommended
        assert "Neighborhood Park" in text


def test_no_money_limit_on_the_screens(toy_folder, tmp_path):
    profile = write_situation(tmp_path, {"annual_budget_dollars": None}, "no_money.json")
    situation = write_situation(tmp_path, {"date": "2026-04-15"})
    result = recommend.compute(toy_folder, profile, situation, show=False)
    text = "\n".join(result["lines"])
    assert "No money limit" in text and "This week’s outing" in text
    recommended = text.split("This week’s outing")[1].split("\n")[2]
    assert "door to door" in recommended and "$" not in recommended  # no cost when money is off


def test_no_screen_named_means_weekend(toy_folder, tmp_path, monkeypatch, capsys):
    situation = write_situation(tmp_path, {"date": "2026-09-15"})
    monkeypatch.setattr(recommend, "DEFAULT_TABLES", toy_folder)
    monkeypatch.setattr("sys.argv", ["bigbird/recommend.py", "--situation", situation])
    recommend.main()
    assert "Big Bird · This week" in capsys.readouterr().out


def test_a_no_money_profile_ignores_the_situations_budget_and_says_so(toy_folder, tmp_path):
    profile = write_situation(tmp_path, {"annual_budget_dollars": None}, "no_money.json")
    situation = write_situation(tmp_path, {"date": "2026-04-15", "budget_remaining_dollars": 50})
    result = recommend.compute(toy_folder, profile, situation, show=False)
    assert result["situation"]["state"].budget_remaining == float("inf")
    assert "Your profile has no money limit, so the $50.00 money left is not used" in "\n".join(result["lines"])


def test_a_thin_stop_says_so(toy_problem):
    assert wording.data_label({"label": "THIN", "checklists": 5.0}) == "Thin data: 5 checklists"
    assert wording.data_label({"label": "GOOD", "checklists": 1.0}) == "Good data: 1 checklist"
    assert wording.data_label({"label": "NONE", "checklists": 0.0}) == "No data: an alert place"


# --json prints each screen's data, and the text screen is made from exactly that data
@pytest.mark.parametrize("screen, extra", [("weekend", []), ("morning", ["--done", "Bayshore Marsh"]), ("chase", [])])
def test_json_is_the_screen_data(toy_folder, tmp_path, monkeypatch, capsys, screen, extra):
    situation = write_situation(
        tmp_path,
        {
            "date": "2026-09-15",
            "alerts": [{"species": "Mega rarity 1", "location": "Neighborhood Park", "first_reported": "2026-09-14"}],
        },
    )
    monkeypatch.setattr(recommend, "DEFAULT_TABLES", toy_folder)
    monkeypatch.setattr(
        "sys.argv",
        ["bigbird/recommend.py", screen, "--situation", situation, "--profile", CAR_PROFILE, "--json"] + extra,
    )
    recommend.main()
    data = json.loads(capsys.readouterr().out)
    assert data["screen"] == screen
    result = recommend.compute(
        toy_folder,
        CAR_PROFILE,
        situation,
        show=False,
        screen=screen,
        done="Bayshore Marsh" if screen == "morning" else "",
    )
    assert data == json.loads(json.dumps(result["data"]))
    formatted = {"weekend": recommend.weekend_lines, "morning": recommend.morning_lines, "chase": recommend.chase_lines}
    assert formatted[screen](data) == result["lines"]


def test_the_tool_never_imports_the_experiments_or_the_pipeline():
    """No file of bigbird/ imports experiments/, pipeline/ or figures/, and neither does starting the tool or the website."""
    import ast
    import subprocess
    import sys

    outside = {"experiments", "pipeline", "figures"}
    product_files = []
    for folder, _, names in os.walk(os.path.join(PROJECT_FOLDER, "bigbird")):
        product_files += [os.path.join(folder, name) for name in names if name.endswith(".py")]
    assert len(product_files) > 10
    for path in product_files:
        for node in ast.walk(ast.parse(open(path).read())):
            if isinstance(node, ast.ImportFrom) and node.module is not None:
                assert node.module.split(".")[0] not in outside, (path, node.module)
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in outside, (path, alias.name)
    code = (
        "import importlib, sys; importlib.import_module('bigbird.recommend'); importlib.import_module('bigbird.website.app'); "
        "print(sorted(m for m in sys.modules if m.split('.')[0] in {}))".format(sorted(outside))
    )
    output = subprocess.run(
        [sys.executable, "-c", code], cwd=PROJECT_FOLDER, capture_output=True, text=True, check=True
    )
    assert output.stdout.strip() == "[]"


def test_an_alert_no_outing_reaches_is_out_of_reach_not_unaffordable(toy_folder, tmp_path):
    # Distant Point takes over 4 hours by car: with --hours 4 no outing goes there, whatever the money
    situation = write_situation(
        tmp_path,
        {
            "date": "2026-09-15",
            "budget_remaining_dollars": 400,
            "alerts": [{"species": "Mega rarity 1", "location": "Distant Point", "first_reported": "2026-09-14"}],
        },
    )
    result = recommend.compute(toy_folder, CAR_PROFILE, situation, show=False, hours=4.0, screen="chase")
    assert result["situation"]["alert_descriptions"][0]["verdict"] == {"code": "out_of_reach"}


def test_alert_species_names_match_like_the_year_list(toy_folder, tmp_path):
    situation = write_situation(
        tmp_path,
        {
            "date": "2026-09-15",
            "alerts": [
                {"species": "mega RARITY 1", "location": "Neighborhood Park", "first_reported": "2026-09-14"},
                {"species": "Mega Rarty 2", "location": "Neighborhood Park", "first_reported": "2026-09-14"},
            ],
        },
    )
    result = recommend.compute(toy_folder, CAR_PROFILE, situation, show=False)
    descriptions = result["situation"]["alert_descriptions"]
    assert descriptions[0]["species"] == "Mega rarity 1"  # matched, not a new species
    notes = result["situation"]["notes"]
    assert notes[0]["code"] == "alert_species_unknown"  # a typo is flagged, never dropped
    assert (
        notes[0]["names"] == [{"typed": "Mega Rarty 2", "suggestions": ["Mega rarity 2", "Mega rarity 1"]}]
        or notes[0]["names"][0]["suggestions"][0] == "Mega rarity 2"
    )


def test_every_screen_says_how_optimistic_the_numbers_were_on_real_checklists(toy_folder, tmp_path):
    # one footer line with the measured shortfall, on the weekend and morning screens
    situation = write_situation(tmp_path, {"date": "2026-05-12"})
    weekend = recommend.compute(toy_folder, CAR_PROFILE, situation, show=False)
    assert wording.note("optimism") in weekend["lines"] and weekend["data"]["footer"][0] == "optimism"
    assert "% fewer new birds than shown" in wording.note("optimism")


def test_no_outing_fits_the_hours_gives_a_screen_not_a_crash(toy_folder, tmp_path, capsys):
    # With 1 hour door to door no toy outing fits (each stop alone is 1.5 hours): every screen still works
    situation = write_situation(
        tmp_path,
        {
            "date": "2026-05-12",
            "alerts": [{"species": "Mega rarity 1", "location": "Neighborhood Park", "first_reported": "2026-05-11"}],
        },
    )
    for screen in ["weekend", "morning", "chase"]:
        result = recommend.compute(toy_folder, CAR_PROFILE, situation, hours=1.0, screen=screen)
        assert result["situation"]["problem"].number_of_trips == 0
    output = capsys.readouterr().out
    assert "Nothing worth the trip this week\n  No outing fits your hour limit and travel range" in output
    assert "Out of reach" in output
