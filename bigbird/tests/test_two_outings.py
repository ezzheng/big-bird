"""More than one outing a week: the profile setting, the guard between a week's outings, the situation's trip_dates and
done_this_week, and the screens.

The plan's value with two outings a week is checked against a slow, obvious greedy plan in test_planners.py.
"""

import datetime
import json
import math
import os

import numpy
import pytest

from bigbird import recommend, screens
from bigbird.inputs import NUMBER_OF_WEEKS, Tables, load_profile
from bigbird.planner import BigYearProblem, State, best_greedy_plan
from bigbird.tests import toy_world
from bigbird.tests.conftest import PROJECT_FOLDER


def write_profile(tmp_path, outings_per_week, budget=None):
    """A profile file like profile.json (car, no money limit) or, with a budget, profile_400.json."""
    with open(os.path.join(PROJECT_FOLDER, "bigbird", "demo", "profile.json")) as f:
        values = json.load(f)
    values["outings_per_week"] = outings_per_week
    values["annual_budget_dollars"] = budget
    filename = str(tmp_path / "profile_{}_{}.json".format(outings_per_week, budget))
    with open(filename, "w") as f:
        json.dump(values, f)
    return filename


def write_situation(tmp_path, situation):
    filename = str(tmp_path / "situation.json")
    with open(filename, "w") as f:
        json.dump(situation, f)
    return filename


@pytest.fixture
def toy_folder(tmp_path):
    return toy_world.save_toy_world(str(tmp_path / "toy"))


def test_outings_per_week_is_1_to_3(tmp_path):
    assert (
        load_profile(os.path.join(PROJECT_FOLDER, "bigbird", "demo", "profile.json")).outings_per_week == 1
    )  # missing = 1
    assert load_profile(write_profile(tmp_path, 2)).outings_per_week == 2
    assert load_profile(write_profile(tmp_path, 3)).outings_per_week == 3
    for bad in [4, 0, True, "2", 1.5]:
        with pytest.raises(ValueError) as error:
            load_profile(write_profile(tmp_path, bad))
        assert "outings_per_week must be 1 to 3" in str(error.value) and "\n" not in str(error.value)


def guard_tables():
    """Marsh, its eBird child Marsh--North 2 km away, Pond 0.5 km from the marsh and Hill 5 km away.

    Every species is easy everywhere, so the plan wants two outings a week.
    """
    places = [
        ("Marsh", 37.4500, -122.1500),
        ("Marsh--North", 37.4680, -122.1500),
        ("Pond", 37.4545, -122.1500),
        ("Hill", 37.4950, -122.1500),
    ]
    hotspots = []
    for index in range(len(places)):
        name, latitude, longitude = places[index]
        hotspots.append(
            {
                "locality_id": "G{}".format(index),
                "name": name,
                "county": "TEST",
                "latitude": latitude,
                "longitude": longitude,
                "number_of_checklists": 100,
            }
        )
    species = [{"common_name": "Species {}".format(s), "scientific_name": ""} for s in range(20)]
    probabilities = numpy.full((len(places), NUMBER_OF_WEEKS, len(species)), 0.3)
    return Tables(probabilities, numpy.full((len(places), NUMBER_OF_WEEKS), 100.0), hotspots, species, {})


def test_the_guard_keeps_a_weeks_outings_apart(car_profile):
    car_profile.outings_per_week = 2
    car_profile.max_stops_per_outing = 1
    problem = BigYearProblem(guard_tables(), car_profile)
    names = [trip.name for trip in problem.trips]
    assert names == ["Marsh", "Marsh--North", "Pond", "Hill"]
    marsh, child, pond, hill = 0, 1, 2, 3
    # with the Marsh in the week: not the Marsh again, not its child, not the Pond (0.5 km); the Hill is fine
    assert list(problem.trips_passing_guard([marsh])) == [False, False, False, True]
    assert list(problem.trips_passing_guard([child])) == [False, False, True, True]  # the Pond is 1.5 km from the child
    assert list(problem.trips_passing_guard([pond, hill])) == [False, True, False, False]
    plan, value = best_greedy_plan(problem, State(20, math.inf, numpy.zeros(20, dtype=bool)))
    for trips in plan.values():
        if len(trips) == 2:
            assert problem.trips_passing_guard(problem.trips[trips[0]].hotspot_indices)[trips[1]]
    assert max(len(trips) for trips in plan.values()) == 2


def test_this_weeks_number_of_outings_caps_this_week_only(car_profile):
    """State.outings_this_week caps the current week; later weeks keep outings_per_week, and the guard holds."""
    car_profile.max_stops_per_outing = 1
    seen = numpy.zeros(20, dtype=bool)
    for default, this_week in [(1, 2), (2, 1)]:
        car_profile.outings_per_week = default
        problem = BigYearProblem(guard_tables(), car_profile)
        plan, value = best_greedy_plan(problem, State(20, math.inf, seen, outings_this_week=this_week))
        assert len(plan.get(20, [])) == this_week
        assert all(len(trips) <= default for week, trips in plan.items() if week > 20)
        if this_week == 2:
            first, second = plan[20]
            assert problem.trips_passing_guard(problem.trips[first].hotspot_indices)[second]
        # the same number as the default changes nothing: the plan is the one without the setting
        same = best_greedy_plan(problem, State(20, math.inf, seen, outings_this_week=default))
        assert same == best_greedy_plan(problem, State(20, math.inf, seen))


# Thu Sep 10, 2026 is the first day of planner week 36 (Sep 10-16), so the default second day is Wed Sep 16
SEPTEMBER = "2026-09-10"


def test_two_outings_on_the_weekly_screen(toy_folder, tmp_path):
    profile = write_profile(tmp_path, 2)
    result = recommend.compute(toy_folder, profile, write_situation(tmp_path, {"date": SEPTEMBER}), show=False)
    data, lines = result["data"], result["lines"]
    problem, state = result["situation"]["problem"], result["situation"]["state"]
    assert len(result["outings"]) == 2 and result["action"] == result["outings"][0]
    assert [outing["day"] for outing in data["outings"]] == ["2026-09-10", "2026-09-16"]
    assert [outing["day_default"] for outing in data["outings"]] == [False, True]
    assert "Outing 1 Thu Sep 10 · Outing 2 Wed Sep 16 (default: the last day of the week)" in lines
    assert "Outing 2 · Wed Sep 16" in lines
    assert sum(1 for line in lines if "expected by Dec 31 with this plan" in line) == 1
    # Outing 2's numbers are given outing 1: an unseen species counts with
    # (1 - product over outing 2's stops of (1 - p)) x product over outing 1's stops of (1 - p)
    first = problem.trips[result["outings"][0]].hotspot_indices
    second = problem.trips[result["outings"][1]].hotspot_indices
    assert not set(first) & set(second)
    tables = toy_world.make_toy_tables()
    expected = 0.0
    for species in range(tables.number_of_species()):
        missed_second, missed_first = 1.0, 1.0
        for stop in second:
            missed_second *= 1 - tables.probabilities[stop, state.week, species]
        for stop in first:
            missed_first *= 1 - tables.probabilities[stop, state.week, species]
        expected += (1 - missed_second) * missed_first
    assert data["outings"][1]["expected_new_species"] == pytest.approx(expected, rel=1e-5)
    assert any("beyond outing 1" in line for line in lines)
    # the rest of the year lists both outings of a week (the second on its own line)
    later = [week for week in sorted(result["plan"]) if week > state.week and len(result["plan"][week]) == 2]
    assert len(later) > 0 and len(data["rest_of_year"][0]["outings"]) == 2
    # --json carries both outings
    assert len(json.loads(json.dumps(data))["outings"]) == 2


def test_this_weeks_own_number_of_outings_on_the_weekly_screen(toy_folder, tmp_path):
    """A default of 1 with 2 chosen gives two outings now and one a week later; a default of 2 with 1, one now, two later."""
    for default, this_week in [(1, 2), (2, 1)]:
        profile = write_profile(tmp_path, default)
        situation = {"date": SEPTEMBER, "outings_this_week": this_week}
        result = recommend.compute(toy_folder, profile, write_situation(tmp_path, situation), show=False)
        data, state = result["data"], result["situation"]["state"]
        assert len(data["outings"]) == this_week and data["outings_this_week"] == this_week
        assert data["outings_per_week"] == default
        assert [outing["day"] for outing in data["outings"]] == ["2026-09-10", "2026-09-16"][:this_week]
        later = [trips for week, trips in result["plan"].items() if week > state.week]
        assert len(later) > 0 and all(len(trips) <= default for trips in later)
        assert all(len(week["outings"]) <= default for week in data["rest_of_year"])
        if default == 2:
            assert any(len(trips) == 2 for trips in later)  # later weeks still have their two outings
    with pytest.raises(ValueError) as error:
        recommend.compute(
            toy_folder,
            write_profile(tmp_path, 1),
            write_situation(tmp_path, {"date": SEPTEMBER, "outings_this_week": 4}),
            show=False,
        )
    assert '"outings_this_week" must be 1 to 3' in str(error.value)


def test_an_outing_that_reaches_an_alerted_bird_goes_on_the_earlier_day(toy_problem_two_outings):
    problem = toy_problem_two_outings
    seen = numpy.zeros(problem.number_of_species, dtype=bool)
    marsh, park = 1, 0
    state = State(30, math.inf, seen, (screens_alert(problem, marsh),))
    assert screens.outings_in_day_order(problem, state, [park, marsh]) == [marsh, park]
    assert screens.outings_in_day_order(problem, state, [marsh, park]) == [marsh, park]
    assert screens.outings_in_day_order(problem, State(30, math.inf, seen), [park, marsh]) == [park, marsh]


# an alerted bird at a hotspot: any rare species of the toy problem, with half a chance it is there
def screens_alert(problem, hotspot):
    from bigbird.alerts import Alert

    return Alert(None, problem.number_of_species - 1, hotspot, numpy.array([0.25, 0.25]))


def test_done_this_week(toy_folder, tmp_path):
    two = write_profile(tmp_path, 2)
    situation = {"date": SEPTEMBER, "done_this_week": ["bayshore marsh"]}
    result = recommend.compute(toy_folder, two, write_situation(tmp_path, situation), show=False)
    state, problem, data = result["situation"]["state"], result["situation"]["problem"], result["data"]
    assert (state.outings_done_this_week, state.hotspots_done_this_week) == (1, (1,))
    assert len(result["outings"]) <= 1 and data["outings"][0]["number"] == 2
    assert 1 not in problem.trips[result["action"]].hotspot_indices  # not the marsh again this week
    assert "Done this week: Bayshore Marsh" in result["lines"]
    assert data["outings"][0]["day"] == "2026-09-16"  # the date's outing is done: the default day
    # both outings done (a list of lists, one per outing): nothing more this week
    situation["done_this_week"] = [["Bayshore Marsh"], ["Neighborhood Park", "Mountain Preserve"]]
    result = recommend.compute(toy_folder, two, write_situation(tmp_path, situation), show=False)
    assert result["data"]["kind"] == "done" and result["outings"] == []
    assert "This week’s outings are done" in result["lines"]
    # one outing a week: one done fills the week
    one = write_profile(tmp_path, 1)
    situation["done_this_week"] = ["Bayshore Marsh"]
    result = recommend.compute(toy_folder, one, write_situation(tmp_path, situation), show=False)
    assert result["data"]["kind"] == "done" and result["action"] == -1


@pytest.mark.parametrize(
    "situation, message",
    [
        ({"done_this_week": ["Nowhere Marsh"]}, "not a hotspot in the tables"),
        ({"done_this_week": "Bayshore Marsh"}, "must be a list of hotspot names"),
        ({"done_this_week": [["Bayshore Marsh"], ["Distant Point"], ["Coastal Bluffs"]]}, "this week allows 2"),
        ({"trip_dates": "2026-09-12"}, '"trip_dates" must be a list'),
        ({"trip_dates": ["2026-09-12", "2026-09-13", "2026-09-14"]}, "but only 2 outings left"),
        (
            {"trip_dates": ["2026-09-12"], "done_this_week": [["Bayshore Marsh"], ["Distant Point"]]},
            "but only 0 outings left",
        ),
        (
            {"trip_dates": ["2026-09-17"]},
            "trip_dates must be within this week, Thu Sep 10 to Wed Sep 16, not 2026-09-17",
        ),
        ({"trip_dates": ["2026-09-09"]}, "trip_dates must be within this week, Thu Sep 10 to Wed Sep 16"),
        ({"trip_dates": ["Sat"]}, "must be a date like"),
        ({"trip_date": "2026-09-12", "trip_dates": ["2026-09-13"]}, "not both"),
    ],
)
def test_situation_mistakes_with_two_outings_give_one_line(toy_folder, tmp_path, monkeypatch, situation, message):
    situation = dict(situation)
    situation["date"] = SEPTEMBER
    monkeypatch.setattr(recommend, "DEFAULT_TABLES", toy_folder)
    monkeypatch.setattr(
        "sys.argv",
        [
            "bigbird/recommend.py",
            "weekend",
            "--situation",
            write_situation(tmp_path, situation),
            "--profile",
            write_profile(tmp_path, 2),
        ],
    )
    with pytest.raises(SystemExit) as stop:
        recommend.main()
    assert message in str(stop.value) and "\n" not in str(stop.value)


def test_trip_dates_set_the_days_in_order(toy_folder, tmp_path):
    situation = {"date": SEPTEMBER, "trip_dates": ["2026-09-13", "2026-09-11"]}
    result = recommend.compute(toy_folder, write_profile(tmp_path, 2), write_situation(tmp_path, situation), show=False)
    assert [outing["day"] for outing in result["data"]["outings"]] == ["2026-09-11", "2026-09-13"]
    assert result["data"]["trip_days"] == [
        {"day": "2026-09-11", "default": False},
        {"day": "2026-09-13", "default": False},
    ]
    # one date given: the other is the week's last day (a default)
    situation["trip_dates"] = ["2026-09-12"]
    result = recommend.compute(toy_folder, write_profile(tmp_path, 2), write_situation(tmp_path, situation), show=False)
    assert result["data"]["trip_days"] == [
        {"day": "2026-09-12", "default": False},
        {"day": "2026-09-16", "default": True},
    ]


def test_the_day_of_replan_keeps_the_other_outing(toy_folder, tmp_path):
    profile = write_profile(tmp_path, 2)
    situation_file = write_situation(tmp_path, {"date": SEPTEMBER})
    weekly = recommend.compute(toy_folder, profile, situation_file, show=False)
    problem = weekly["situation"]["problem"]
    today_stops = problem.trips[weekly["outings"][0]].hotspot_indices
    other_stops = problem.trips[weekly["outings"][1]].hotspot_indices
    result = recommend.compute(
        toy_folder,
        profile,
        situation_file,
        show=False,
        screen="morning",
        done=problem.hotspot_names[today_stops[0]],
        hours_left=8,
    )
    data = result["data"]
    assert data["planned_outing"] == [problem.hotspot_names[stop] for stop in today_stops]
    assert data["other_outing"] == {"day": "2026-09-16", "stops": [problem.hotspot_names[stop] for stop in other_stops]}
    assert any(
        line.startswith("Only today’s outing is re-planned. Outing on Wed Sep 16 stays as planned")
        for line in result["lines"]
    )
    for option in data["options"]:
        for name in option["stops"]:
            assert problem.hotspot_names.index(name) not in other_stops


def test_week_boundary_line(toy_folder, tmp_path):
    """The line appears when fewer days are left this week, today included, than outings_per_week + 2."""
    # planner week 36 of 2026 is Thu Sep 10 to Wed Sep 16
    from bigbird.situation import week_boundary_line

    line = {"week": 37, "last_day": "2026-09-16", "next_day": "2026-09-17"}
    assert week_boundary_line(datetime.date(2026, 9, 15), 36, 1) == line  # 2 days left < 3
    assert week_boundary_line(datetime.date(2026, 9, 14), 36, 1) is None  # 3 days left
    assert week_boundary_line(datetime.date(2026, 9, 14), 36, 2) == line  # 3 days left < 4
    assert week_boundary_line(datetime.date(2026, 9, 10), 36, 2) is None
    # the last week of the year runs to Dec 31 (week 52 is Dec 24-31 in 2026)
    assert week_boundary_line(datetime.date(2026, 12, 31), 51, 1) == {
        "week": 52,
        "last_day": "2026-12-31",
        "next_day": "2027-01-01",
    }
    # on the screens: the weekly screen and the chase card
    situation = write_situation(
        tmp_path,
        {
            "date": "2026-09-15",
            "alerts": [{"species": "Mega rarity 1", "location": "Coastal Bluffs", "first_reported": "2026-09-15"}],
        },
    )
    for screen in ["weekend", "chase"]:
        result = recommend.compute(toy_folder, write_profile(tmp_path, 1), situation, show=False, screen=screen)
        assert "This week ends Wed Sep 16. The days after it are in next week’s plan." in result["lines"]


def saved_lists(folder):
    from bigbird.outings import OUTING_LIST_PREFIX

    return sorted(name for name in os.listdir(folder) if name.startswith(OUTING_LIST_PREFIX))


def test_saved_outing_list_gives_identical_screens(toy_folder, tmp_path):
    situation = write_situation(
        tmp_path,
        {
            "date": SEPTEMBER,
            "alerts": [
                {"species": "Mega rarity 1", "location": "Coastal Bluffs", "first_reported": SEPTEMBER},
                {
                    "species": "Vagrant",
                    "location_name": "A yard",
                    "latitude": 37.50,
                    "longitude": -122.30,
                    "first_reported": SEPTEMBER,
                },
            ],
        },
    )
    for profile in [write_profile(tmp_path, 1, 400), write_profile(tmp_path, 2)]:
        for screen, options in [
            ("weekend", {}),
            ("chase", {"day": "Sat"}),
            ("morning", {"done": "Bayshore Marsh", "hours_left": 5}),
        ]:
            fresh = recommend.compute(
                toy_folder, profile, situation, show=False, screen=screen, use_saved_outings=False, **options
            )
            assert saved_lists(toy_folder) == []
            first = recommend.compute(
                toy_folder, profile, situation, show=False, screen=screen, **options
            )  # builds, saves
            assert len(saved_lists(toy_folder)) == 1
            second = recommend.compute(toy_folder, profile, situation, show=False, screen=screen, **options)  # reads
            for result in [first, second]:
                assert result["lines"] == fresh["lines"]
                assert json.dumps(result["data"]) == json.dumps(fresh["data"])
            for name in saved_lists(toy_folder):
                os.remove(os.path.join(toy_folder, name))


def test_saved_outing_list_is_rebuilt_when_an_input_changes(toy_folder, tmp_path):
    situation = write_situation(tmp_path, {"date": SEPTEMBER})
    profile = write_profile(tmp_path, 1)
    recommend.compute(toy_folder, profile, situation, show=False)
    first_name = saved_lists(toy_folder)
    # a shorter hour limit: a different list, saved under a different name
    short = recommend.compute(toy_folder, profile, situation, show=False, hours=2.0)
    assert len(saved_lists(toy_folder)) == 2 and first_name[0] in saved_lists(toy_folder)
    assert (
        short["lines"]
        == recommend.compute(toy_folder, profile, situation, show=False, hours=2.0, use_saved_outings=False)["lines"]
    )
    # a damaged file is rebuilt
    with open(os.path.join(toy_folder, first_name[0]), "w") as f:
        f.write("{ not json")
    assert (
        recommend.compute(toy_folder, profile, situation, show=False)["lines"]
        == recommend.compute(toy_folder, profile, situation, show=False, use_saved_outings=False)["lines"]
    )


def test_switching_profiles_reuses_each_saved_list(toy_folder, tmp_path, monkeypatch):
    # car -> bike -> car: the list is built twice (once per profile), the second car screen reads it
    from bigbird import outings

    builds = []
    real_build_trips = outings.build_trips

    def counting_build_trips(tables, profile):
        builds.append(profile.travel_mode)
        return real_build_trips(tables, profile)

    monkeypatch.setattr(outings, "build_trips", counting_build_trips)
    situation = write_situation(tmp_path, {"date": SEPTEMBER})
    car = write_profile(tmp_path, 1)
    bike = os.path.join(PROJECT_FOLDER, "bigbird", "tests", "profile_bike.json")
    screens_seen = [
        recommend.compute(toy_folder, profile, situation, show=False)["lines"] for profile in [car, bike, car]
    ]
    assert builds == ["car", "bike"]
    assert len(saved_lists(toy_folder)) == 2
    assert screens_seen[0] == screens_seen[2]
