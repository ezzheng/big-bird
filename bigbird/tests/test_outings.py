"""Multi-stop outings (bigbird/outings.py) and how the model and the simulation use them (report Sec. 3.2).

Most checks compare with an independent calculation written with plain loops: every order of the stops, every subset of
hotspots, every outcome at every stop.
"""

import itertools
import os
import pickle
import types

import numpy
import pytest

from bigbird.inputs import TravelMatrix, distance_km, home_location_id, load_profile, save_travel_matrix
from bigbird.outings import (
    GUARD_KM,
    OUTING_LIST_PREFIX,
    OutingSetup,
    anchor_hotspots,
    build_trips_cached,
    fastest_order,
    greedy_stop_sets,
    guard_allows,
    legs_with_start,
    outing_by_mode,
    outing_list_file_name,
    outing_list_fingerprint,
    tour_with_one_more_stop,
)
from bigbird.planner import BigYearProblem
from bigbird.tests import travel_fixture
from bigbird.tests.conftest import PROJECT_FOLDER, make_random_tables

CAR_PROFILE = os.path.join(PROJECT_FOLDER, "bigbird", "tests", "profile_400.json")


BIKE_PROFILE = os.path.join(PROJECT_FOLDER, "bigbird", "tests", "profile_bike.json")


STANFORD = (37.4275, -122.1697)


# a car profile without road times, so every leg is the straight-line estimate the brute force below can compute
def straight_line_profile():
    profile = load_profile(CAR_PROFILE)
    profile.travel_folder = os.path.join(PROJECT_FOLDER, "bigbird", "tests", "no_road_times_here")
    return profile


# tables with hotspots at the given (name, latitude, longitude) and random probabilities
def tables_at(places, number_of_species=6, seed=0):
    tables = make_random_tables(len(places), number_of_species, seed)
    for index in range(len(places)):
        name, latitude, longitude = places[index]
        tables.hotspots[index].update(
            {"locality_id": "P{}".format(index), "name": name, "latitude": latitude, "longitude": longitude}
        )
    return tables


# the outing's chance of finding a species, in the model and in the simulated world


def test_outing_probability_matches_every_outcome_at_every_stop(toy_problem, toy_tables):
    # Brute force: a species is found on the outing if it is found at one stop or more. Add up
    # the chance of every combination of found / not found at the stops.
    three_stop = [a for a in range(toy_problem.number_of_trips) if len(toy_problem.trips[a].hotspot_indices) == 3]
    assert len(three_stop) > 0
    week = 10
    for action in three_stop[:3]:
        stops = toy_problem.trips[action].hotspot_indices
        for species in range(0, toy_tables.number_of_species(), 7):
            chance_found = 0.0
            for outcome in itertools.product([True, False], repeat=len(stops)):
                chance = 1.0
                for stop, found in zip(stops, outcome):
                    p = toy_tables.probabilities[stop, week, species]
                    chance *= p if found else 1 - p
                if any(outcome):
                    chance_found += chance
            assert toy_problem.trip_probabilities_by_week[week, action, species] == pytest.approx(
                chance_found, abs=1e-6
            )


def test_a_problem_sent_to_a_worker_rebuilds_the_same_trip_table(toy_problem):
    copied = pickle.loads(pickle.dumps(toy_problem))
    assert numpy.array_equal(copied.trip_probabilities_by_week, toy_problem.trip_probabilities_by_week)
    # and the table itself was not sent
    assert len(pickle.dumps(toy_problem)) < toy_problem.trip_probabilities_by_week.nbytes


# tours: the fastest order, by brute force


def test_fastest_order_and_one_more_stop_match_every_order():
    rng = numpy.random.default_rng(0)
    size = 7  # 6 hotspots and home (index 6)
    legs = types.SimpleNamespace(home=6, hours=rng.random((size, size)), km=rng.random((size, size)) * 50)
    for stops in [[2], [0, 4], [1, 3, 5]]:
        # by hand: add up the legs of every order
        best = None
        for order in itertools.permutations(stops):
            places = [6] + list(order) + [6]
            hours = sum(legs.hours[places[i], places[i + 1]] for i in range(len(places) - 1))
            km = sum(legs.km[places[i], places[i + 1]] for i in range(len(places) - 1))
            if best is None or hours < best[1]:
                best = (list(order), hours, km)
        order, hours, km = fastest_order(legs, stops)
        assert order == best[0] and hours == pytest.approx(best[1]) and km == pytest.approx(best[2])
    # one more stop, for every candidate at once
    stops = [0, 4]
    hours_with, km_with = tour_with_one_more_stop(legs, legs.hours, stops)
    for candidate in [1, 2, 3, 5]:
        order, hours, km = fastest_order(legs, stops + [candidate])
        assert hours_with[candidate] == pytest.approx(hours) and km_with[candidate] == pytest.approx(km)


def test_an_outing_priced_by_hand_with_road_times(toy_tables, tmp_path):
    profile = load_profile(CAR_PROFILE)
    profile.travel_folder = travel_fixture.write_travel_fixture(str(tmp_path / "travel"))
    setup = OutingSetup(toy_tables, profile)
    trip, problem = outing_by_mode(toy_tables, profile, setup.legs, [0, 1])
    # home -> Neighborhood Park -> Bayshore Marsh -> home: 300 + 600 + 1080 = 1980 s
    # home -> Bayshore Marsh -> Neighborhood Park -> home: 900 + 660 + 360 = 1920 s (faster)
    assert trip.hotspot_indices == [1, 0]
    assert trip.name == "Bayshore Marsh -> Neighborhood Park"
    assert trip.hours == pytest.approx(1920 / 3600 + 2 * 1.5)
    assert trip.money_cost == pytest.approx(10 + 0.4 * (9 + 6.5 + 2.5))
    assert not trip.estimated
    # A leg without a road time (Neighborhood Park -> Mountain Preserve) makes the outing "estimated"
    trip, problem = outing_by_mode(toy_tables, profile, setup.legs, [0, 2])
    assert trip.estimated


# the guard: no two stops of an outing under 1 km apart, or a parent hotspot and its child


def test_the_guard_refuses_parent_and_child_and_stops_under_one_km():
    places = [
        ("MLK Jr. Regional Shoreline", 37.7318068, -122.2070861),  # real coordinates
        ("MLK Jr. Regional Shoreline--Arrowhead Marsh", 37.7421628, -122.2112274),  # its child, 1.2 km away
        ("Big Park--East Pond", 37.5000, -122.3000),
        ("Big Park--West Pond", 37.5000, -122.3170),  # sibling, 1.5 km west
        ("Little Lake", 37.5045, -122.3000),  # 0.5 km from East Pond
    ]
    tables = tables_at(places)
    assert distance_km(*places[0][1:], *places[1][1:]) > GUARD_KM  # only the name rule catches MLK
    allowed = guard_allows(tables)
    assert not allowed[0, 1] and not allowed[1, 0]  # parent and child
    assert allowed[2, 3] and allowed[3, 2]  # siblings far enough apart
    assert not allowed[2, 4] and not allowed[4, 2]  # under 1 km
    assert allowed[0, 2] and allowed[3, 4]
    assert not allowed.diagonal().any()
    # and no outing on the list breaks the guard
    profile = straight_line_profile()
    problem = BigYearProblem(tables, profile)
    for trip in problem.trips:
        for a, b in itertools.combinations(trip.hotspot_indices, 2):
            assert allowed[a, b]


def test_greedy_insertion_adds_the_stop_with_most_new_species_per_added_hour():
    rng = numpy.random.default_rng(5)
    places = [
        ("Spot {}".format(i), STANFORD[0] + 0.3 * rng.random() - 0.15, STANFORD[1] + 0.3 * rng.random() - 0.15)
        for i in range(8)
    ]
    tables = tables_at(places, number_of_species=20, seed=5)
    profile = straight_line_profile()
    setup = OutingSetup(tables, profile)
    legs = setup.legs
    week = 12
    p = tables.probabilities[:, week, :]
    unseen = numpy.ones(20)
    stop_sets = greedy_stop_sets(profile, legs, setup.allowed, setup.can_be_a_stop, p, unseen)
    for anchor in range(8):
        # by hand: the second stop with the best (new species added) / (hours added)
        hours_alone = fastest_order(legs, [anchor])[1] + 1.5
        best, best_score = None, -1.0
        for candidate in range(8):
            if candidate == anchor or not setup.allowed[anchor, candidate]:
                continue
            hours = fastest_order(legs, [anchor, candidate])[1] + 3.0
            if hours > profile.outing_hours_limit:
                continue
            added_species = sum((1 - p[anchor, s]) * p[candidate, s] for s in range(20))
            score = added_species / (hours - hours_alone)
            if score > best_score:
                best, best_score = candidate, score
        from_anchor = [stops for stops in stop_sets if stops[0] == anchor]
        if best is None:
            assert from_anchor == []
        else:
            assert from_anchor[0] == [anchor, best]
            for stops in from_anchor[1:]:
                assert stops[:2] == [anchor, best] and len(stops) == 3


def test_outings_grow_only_from_the_anchors_worth_most_alone():
    """With n anchors only the n hotspots worth most alone start an outing; any hotspot can still join one."""
    rng = numpy.random.default_rng(6)
    places = [
        ("Spot {}".format(i), STANFORD[0] + 0.3 * rng.random() - 0.15, STANFORD[1] + 0.3 * rng.random() - 0.15)
        for i in range(10)
    ]
    tables = tables_at(places, number_of_species=20, seed=6)
    profile = straight_line_profile()
    setup = OutingSetup(tables, profile)
    p = tables.probabilities[:, 20, :]
    unseen = (rng.random(20) < 0.7).astype(float)
    every = greedy_stop_sets(profile, setup.legs, setup.allowed, setup.can_be_a_stop, p, unseen)
    reachable = int(setup.can_be_a_stop.sum())
    assert (
        greedy_stop_sets(profile, setup.legs, setup.allowed, setup.can_be_a_stop, p, unseen, anchors=reachable) == every
    )
    alone = p @ unseen
    best = sorted(numpy.nonzero(setup.can_be_a_stop)[0], key=lambda i: -alone[i])[:4]
    some = greedy_stop_sets(profile, setup.legs, setup.allowed, setup.can_be_a_stop, p, unseen, anchors=4)
    assert {stops[0] for stops in some} <= set(int(i) for i in best)
    assert some == [stops for stops in every if stops[0] in best]
    assert list(anchor_hotspots(setup.can_be_a_stop, p, unseen, 4)) == sorted(int(i) for i in best)
    assert getattr(profile, "outing_anchors", None) is None  # the Bay Area tool grows from every hotspot


def test_only_the_three_most_recently_used_outing_lists_are_kept(toy_tables, tmp_path):
    folder = str(tmp_path)
    open(os.path.join(folder, "detection_probabilities.npy"), "w").close()  # another file: never touched
    profile = straight_line_profile()

    def saved_lists():
        return sorted(name for name in os.listdir(folder) if name.startswith(OUTING_LIST_PREFIX))

    # one saved list per hour limit (each is a different fingerprint); each written file gets its own
    # clear modified time, 10 s after the one before, so "most recently used" is never a tie
    file_of_hours = {}
    clock = 1_000_000_000
    for hours in [5.0, 6.0, 7.0, 8.0]:
        profile.outing_hours_limit = hours
        build_trips_cached(toy_tables, profile, folder)
        file_of_hours[hours] = outing_list_file_name(outing_list_fingerprint(toy_tables, profile))
        assert file_of_hours[hours] in saved_lists()
        clock += 10
        os.utime(os.path.join(folder, file_of_hours[hours]), (clock, clock))
    # the 4th write deleted the oldest (5 h); 3 are left
    assert saved_lists() == sorted([file_of_hours[6.0], file_of_hours[7.0], file_of_hours[8.0]])
    # reading the 6 h list marks it as used now, so the next write deletes 7 h instead (the oldest used)
    profile.outing_hours_limit = 6.0
    build_trips_cached(toy_tables, profile, folder)
    profile.outing_hours_limit = 9.0
    build_trips_cached(toy_tables, profile, folder)
    file_of_hours[9.0] = outing_list_file_name(outing_list_fingerprint(toy_tables, profile))
    assert saved_lists() == sorted([file_of_hours[6.0], file_of_hours[8.0], file_of_hours[9.0]])
    assert os.path.exists(os.path.join(folder, "detection_probabilities.npy"))


def test_one_stop_profiles_have_one_trip_per_hotspot(toy_tables, car_profile, tmp_path):
    car_profile.max_stops_per_outing = 1
    problem = BigYearProblem(toy_tables, car_profile)
    assert all(len(trip.hotspot_indices) == 1 for trip in problem.trips)
    assert problem.number_of_trips == toy_tables.number_of_hotspots()
    for bad in [0, 4, "2"]:
        filename = str(tmp_path / "profile.json")
        with open(filename, "w") as f:
            f.write('{{"max_stops_per_outing": {}}}'.format('"2"' if bad == "2" else bad))
        with pytest.raises(ValueError):
            load_profile(filename)


# bike legs: road times when the matrix has them, the "estimated" straight line otherwise


def test_bike_legs_are_estimated_without_road_times_and_use_them_when_saved(tmp_path):
    places = [("West Marsh", 37.4590, -122.1060), ("East Hills", 37.5550, -122.0900)]
    tables = tables_at(places, number_of_species=10)
    profile = load_profile(BIKE_PROFILE)
    profile.travel_folder = str(tmp_path / "travel")  # no bike road times

    # Without road times every leg is the straight-line estimate, and the trips say so
    problem = BigYearProblem(tables, profile)
    assert len(problem.trips) > 0 and all(trip.estimated for trip in problem.trips)

    # With the bike road times saved (pipeline/fetch_travel_times.py), the same code offers both
    # hotspots and the outing with the road numbers
    home = home_location_id(*STANFORD)
    ids = ["P0", "P1", home]
    seconds = numpy.array([[0, 1800, 2400], [1800, 0, 3600], [2400, 3600, 0]], dtype=float)
    kilometers = numpy.array([[0, 8, 6], [8, 0, 15], [6, 15, 0]], dtype=float)
    save_travel_matrix(
        profile.travel_folder, "cycling-regular", TravelMatrix(ids, seconds, kilometers, {"source": "test"})
    )
    problem = BigYearProblem(tables, profile)
    trips = {trip.name: trip for trip in problem.trips}
    assert problem.unreachable_hotspots == []
    east = trips["East Hills"]
    assert not east.estimated
    assert east.hours == pytest.approx(2 * 3600 / 3600 + 1.5)  # 1 h there, 1 h back
    assert east.money_cost == pytest.approx(5 + 0.05 * 30)
    outing = [trip for trip in problem.trips if len(trip.hotspot_indices) == 2][0]
    # home -> West Marsh -> East Hills -> home = 2400 + 1800 + 3600 s (both orders are the same here)
    assert outing.hours == pytest.approx(7800 / 3600 + 3.0)
    assert outing.money_cost == pytest.approx(5 + 0.05 * (6 + 8 + 15))


def test_legs_with_start_adds_one_estimated_place(toy_tables, car_profile):
    """A start away from every hotspot is one more place, its legs 1.3 x the straight line at 50 km/h."""
    legs = OutingSetup(toy_tables, car_profile).legs
    extended, start = legs_with_start(legs, toy_tables, car_profile, 37.40, -122.10)
    assert start == legs.home + 1 and extended.home == legs.home
    assert numpy.array_equal(extended.hours[:start, :start], legs.hours)
    assert numpy.array_equal(extended.estimated[:start, :start], legs.estimated)
    places = [(hotspot["latitude"], hotspot["longitude"]) for hotspot in toy_tables.hotspots]
    places.append((car_profile.home_latitude, car_profile.home_longitude))
    for place, (latitude, longitude) in enumerate(places):
        road_km = 1.3 * distance_km(37.40, -122.10, latitude, longitude)
        assert extended.km[start, place] == pytest.approx(road_km) and extended.km[place, start] == pytest.approx(
            road_km
        )
        assert extended.hours[start, place] == pytest.approx(road_km / 50.0)
        assert extended.hours[place, start] == pytest.approx(road_km / 50.0)
        assert extended.estimated[start, place] and extended.estimated[place, start]
    assert extended.hours[start, start] == 0.0
