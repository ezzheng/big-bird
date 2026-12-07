"""The continental planner (bigbird/continental/) on the toy continent (toy_continent.py).

The profile and its dates, the hub catalog and the legs (modes, fly-only and en-route hubs), the packages (chances only
grow with more days), the exact evaluation (money worked out by hand), and the planner (limits kept, the best of every
plan on small cases, alerts). Report Sec. 2.1 and 4.1.
"""

import datetime
import itertools
import json
import math
import os
import shutil

import numpy
import pytest

from bigbird.continental.hubs import OWN_CAR, assign_points_to_hubs, load_hub_catalog
from bigbird.continental.model import ContinentalModel, alert_only_species, hub_planning_tables
from bigbird.continental.planner import ContinentalProblem, ContinentalState, Stay, state_on_january_1, week_stays
from bigbird.continental.profile import load_big_year_profile
from bigbird.continental.rarities import ContinentalAlert
from bigbird.continental.recommend import mode_text
from bigbird.continental.screens import leg_data
from bigbird.inputs import NUMBER_OF_WEEKS
from bigbird.outings import guard_allows
from bigbird.tests.toy_continent import save_toy_continent

YEAR = 2026


@pytest.fixture(scope="module")
def toy_folder(tmp_path_factory):
    return save_toy_continent(str(tmp_path_factory.mktemp("toy_continent")))


@pytest.fixture(scope="module")
def toy_model(toy_folder):
    return ContinentalModel(toy_folder, "car")


def problem_with(model, **settings):
    """The problem for a profile, with the model loaded for its day settings, as the tool does."""
    profile = load_big_year_profile(values=settings)
    return ContinentalProblem(ContinentalModel(model.folder, profile), profile, YEAR)


def hub(model, hub_id):
    return model.hub_number(hub_id)


# The profile


def test_profile_rejects_unknown_settings_and_bad_modes():
    with pytest.raises(ValueError):
        load_big_year_profile(values={"annual_budget": 100})  # misspelled
    with pytest.raises(ValueError):
        load_big_year_profile(values={"modes": ["rocket"]})
    with pytest.raises(ValueError):
        load_big_year_profile(values={"modes": ["bike"], "local_mode": "car"})  # no car to drive locally


def test_dates_available():
    profile = load_big_year_profile(
        values={
            "available_weekdays": ["sat", "sun"],
            "available_ranges": [["2026-05-04", "2026-05-08"]],
            "unavailable_ranges": [["2026-01-03", "2026-01-03"]],
        }
    )
    assert profile.is_available(datetime.date(2026, 1, 4))  # a Sunday
    assert not profile.is_available(datetime.date(2026, 1, 3))  # a Saturday, but unavailable
    assert not profile.is_available(datetime.date(2026, 1, 5))  # a Monday
    assert profile.is_available(datetime.date(2026, 5, 6))  # a Wednesday in the range
    days = profile.days_available_by_week(YEAR)
    assert len(days) == NUMBER_OF_WEEKS and max(days) <= 7
    assert days[0] == 1  # Jan 1-7, 2026: Sat 3 (unavailable), Sun 4


# Hubs and legs


def test_the_aba_catalog():
    hubs = load_hub_catalog()
    assert 330 <= len(hubs) <= 400  # the report's catalog has 366
    regions = set(hub.region.split("-")[0] for hub in hubs)
    assert {"US", "CA", "PM"} <= regions  # the ABA Area: US, Canada, St. Pierre et Miquelon
    assert any(hub.region == "US-HI" for hub in hubs) and any(hub.region == "US-AK" for hub in hubs)
    assert all(hub.fly_only for hub in hubs if hub.region == "US-HI")
    # Stanford is in the South Bay hub (ca-santa-clara, base in Palo Alto), downtown San Francisco in the Bay Area hub; a
    # point in the Pacific is in none
    numbers = assign_points_to_hubs(hubs, [37.4275, 37.7793, 30.0], [-122.1697, -122.4193, -140.0])
    assert hubs[numbers[0]].id == "ca-santa-clara" and hubs[numbers[1]].id == "ca-bay-area" and numbers[2] == -1


def test_legs_choose_a_mode(toy_model):
    island, gulf, desert = hub(toy_model, "island"), hub(toy_model, "gulf"), hub(toy_model, "desert")
    unlimited = problem_with(toy_model)
    assert unlimited.legs.mode_name(unlimited.home, island) == "plane"  # fly only
    assert unlimited.legs.mode_name(unlimited.home, gulf) == "plane"  # fewest days
    by_car = problem_with(toy_model, modes=["car"])
    assert not by_car.legs.reachable[by_car.home, island]
    assert by_car.legs.days[by_car.home, gulf] > by_car.legs.days[by_car.home, desert] >= 1
    assert not by_car.plannable[island]
    by_bike = problem_with(toy_model, modes=["bike"], local_mode="bike")
    assert by_bike.legs.days[by_bike.home, desert] > 7  # spans weeks


def test_en_route_hubs(toy_model):
    by_car = problem_with(toy_model, modes=["car"])
    assert by_car.legs.corridor(by_car.home, hub(toy_model, "desert")) == [hub(toy_model, "pass")]
    by_plane = problem_with(toy_model, modes=["plane", "car"])
    if by_plane.legs.mode_name(by_plane.home, hub(toy_model, "desert")) == "plane":
        assert by_plane.legs.corridor(by_plane.home, hub(toy_model, "desert")) == []  # no stops when flying


# Packages


def test_packages_grow_with_days_and_keep_the_guard(toy_folder, toy_model):
    for number in toy_model.planned_hubs():
        packages = toy_model.packages[number]
        assert packages.cumulative.min() >= 0 and packages.cumulative.max() <= 1 + 1e-6
        assert numpy.all(numpy.diff(packages.cumulative, axis=2) >= -1e-6)  # more days never find less
        assert numpy.all(numpy.diff(packages.money, axis=2) >= -1e-9)
        tables = hub_planning_tables(toy_folder, toy_model.hubs[number].id, alert_only_species(toy_folder))
        allowed = guard_allows(tables)
        names = [h["name"] for h in tables.hotspots]
        for week in [0, 20, 47]:
            for package in range(packages.cumulative.shape[1]):
                stops = []
                for day in range(7):
                    if packages.stops(week, package, day) is not None:
                        stops.extend(names.index(name) for name in packages.stops(week, package, day))
                assert len(stops) == len(set(stops))  # no hotspot twice in a stay
                assert all(allowed[a, b] for a in stops for b in stops if a != b)


def test_rare_species_are_only_alerts(toy_folder, toy_model):
    assert "Mega vagrant" in toy_model.species_names  # added by the alert model
    bay = toy_model.packages[hub(toy_model, "bay")]
    bay_species = [toy_model.species_names[i] for i in bay.species_index]
    assert "Gulf stray" not in bay_species  # rare in the Bay hub
    gulf_species = [toy_model.species_names[i] for i in toy_model.packages[hub(toy_model, "gulf")].species_index]
    assert "Gulf stray" in gulf_species  # regular at the Gulf


# The exact evaluation


def test_one_flight_priced_by_hand(toy_model):
    problem = problem_with(toy_model, modes=["plane", "car"], annual_budget_dollars=10000)
    desert = hub(toy_model, "desert")
    state = state_on_january_1(problem)
    week = 20
    packages = problem.model.packages[desert]
    days = int(packages.outings[week, 0])  # as many days as the package has outings (no idle day)
    route = problem.evaluate({week: Stay(desert, days, 0)}, state)
    assert route.feasible
    legs = problem.legs
    assert legs.mode_name(problem.home, desert) == "plane" and legs.days[problem.home, desert] == 1
    # fly the day before the stay, its days, fly home the day after: away from the first flight to the return
    fares = legs.money[problem.home, desert] + legs.money[desert, problem.home]
    nights = days + 1
    rental = days + 1  # from landing (the first travel day) until home
    outings = packages.money[week, 0, days - 1]
    profile = problem.profile
    expected = (
        fares
        + nights * (profile.lodging_per_night + profile.food_per_day)
        + rental * profile.rental_car_per_day
        + outings
    )
    assert route.money == pytest.approx(expected)
    assert route.nights_away == nights
    # the value: every hub species was unseen, so it is the sum of the package's chances for those days
    assert route.value == pytest.approx(float(packages.cumulative[week, 0, days - 1].sum()), rel=1e-5)
    from bigbird.continental.planner import DAY_TIEBREAK, EARLIER_PREFERENCE

    assert profile.objective == "max_species" and profile.min_new_species_per_day == 0
    assert route.objective == pytest.approx(route.value - DAY_TIEBREAK * (days + 2) - EARLIER_PREFERENCE * week)


def test_a_week_without_the_days_is_infeasible(toy_model):
    problem = problem_with(toy_model, available_weekdays=["sat", "sun"])
    state = state_on_january_1(problem)
    route = problem.evaluate({10: Stay(hub(toy_model, "desert"), 3, 0)}, state)
    assert not route.feasible and ("not_available", 10) in route.reasons


def test_stays_use_only_available_dates(toy_model):
    problem = problem_with(toy_model, available_weekdays=["sat", "sun"], annual_budget_dollars=3000)
    plan, route = problem.plan_season(state_on_january_1(problem))
    assert route.feasible and len(plan) > 0
    for stay in route.stays:
        for date in stay["dates"]:
            assert datetime.date.fromordinal(date).weekday() in [5, 6]
    for leg in route.legs:
        for date in leg["dates"]:
            assert datetime.date.fromordinal(date).weekday() in [5, 6]


def test_a_bike_leg_spans_weeks(toy_model):
    problem = problem_with(toy_model, modes=["bike"], local_mode="bike")
    desert = hub(toy_model, "desert")
    state = state_on_january_1(problem)
    route = problem.evaluate({20: Stay(desert, 1, 0)}, state)
    assert route.feasible
    days = int(problem.legs.days[problem.home, desert])
    assert len(route.legs[0]["dates"]) == days and days > 7
    assert route.legs[0]["dates"][-1] < route.stays[0]["dates"][0]  # travel ends before the stay
    assert any(kind == "corridor" for week, kind, h, p, d in route.visits)  # birding on the way


# The planner


@pytest.mark.parametrize(
    "settings",
    [
        {"annual_budget_dollars": 2500},
        {"annual_budget_dollars": None, "max_days_away": 20},
        {"annual_budget_dollars": 6000, "available_weekdays": ["fri", "sat", "sun"]},
    ],
)
def test_the_plan_keeps_every_limit(toy_model, settings):
    problem = problem_with(toy_model, **settings)
    plan, route = problem.plan_season(state_on_january_1(problem))
    assert route.feasible and len(plan) > 0
    if settings.get("annual_budget_dollars") is not None:
        assert route.money <= settings["annual_budget_dollars"] + 1e-6
    if settings.get("max_days_away") is not None:
        assert route.nights_away <= settings["max_days_away"]


def test_the_plan_follows_the_seasons(toy_model):
    problem = problem_with(toy_model, annual_budget_dollars=8000)
    plan, route = problem.plan_season(state_on_january_1(problem))
    weeks_at = {}
    for week, value in plan.items():
        for stay in week_stays(value):  # a week may hold several stays
            weeks_at.setdefault(toy_model.hubs[stay.hub].id, []).append(week)
    assert any(14 <= week <= 19 for week in weeks_at.get("gulf", []))  # spring migrants
    assert any(18 <= week <= 35 for week in weeks_at.get("desert", []))  # summer specialties
    assert any(week <= 9 or week >= 46 for week in weeks_at.get("north", []))  # winter specialties


def test_a_fixed_stay_is_kept(toy_model):
    problem = problem_with(toy_model, annual_budget_dollars=3000)
    fixed = {5: Stay(hub(toy_model, "north"), 1, 0)}
    plan, route = problem.plan_season(state_on_january_1(problem), fixed=fixed)
    assert plan[5] == fixed[5] and route.feasible


@pytest.mark.parametrize("budget", [900, 2500, None])
def test_the_plan_against_every_plan(toy_model, budget):
    """The planner's objective against the best of every plan of the last three weeks, weekends only.

    21 choices a week, 9,261 plans, open loop. The regional planner's exact solver is tests/exact_solver.py.
    """
    problem = problem_with(toy_model, annual_budget_dollars=budget, available_weekdays=["sat", "sun"])
    state = ContinentalState(
        49,
        budget if budget is not None else math.inf,
        math.inf,
        problem.home,
        numpy.zeros(problem.number_of_species, dtype=bool),
    )
    choices = [None] + [
        Stay(h, d, p) for h in toy_model.planned_hubs() if problem.plannable[h] for d in [1, 2] for p in range(2)
    ]
    best = -math.inf
    for combination in itertools.product(choices, repeat=3):
        plan = {49 + i: stay for i, stay in enumerate(combination) if stay is not None}
        route = problem.evaluate(plan, state)
        if route.feasible:
            best = max(best, route.objective)
    plan, route = problem.plan_season(state)
    assert route.feasible
    print("budget {}: planner {:.2f}, best {:.2f}".format(budget, route.objective, best))
    assert route.objective >= best - 1e-6 - 0.05 * abs(best)


def test_an_alerted_bird_is_chased_now(toy_model):
    # (0.665 expected birds for 3 days: worth it at 0.1 a day, not at the "efficient" mode's 0.25)
    problem = problem_with(toy_model, annual_budget_dollars=1500, min_new_species_per_day=0.1)
    gulf = hub(toy_model, "gulf")
    mega = toy_model.species_names.index("Mega vagrant")
    alert = ContinentalAlert(None, mega, gulf, None, numpy.array([0.0, 0.95]))  # a long-stayer, there now
    seen = numpy.ones(problem.number_of_species, dtype=bool)
    seen[mega] = False  # every regular bird is on the list: only the alert is left
    state = ContinentalState(30, 1500, math.inf, problem.home, seen, (alert,))
    plan, route = problem.plan_season(state)
    assert list(plan) == [30] and plan[30].hub == gulf  # now, before it leaves; nothing else
    without = problem.evaluate(plan, ContinentalState(30, 1500, math.inf, problem.home, seen))
    assert problem_with(toy_model, annual_budget_dollars=1500, objective="efficient").plan_season(state)[0] == {}
    assert route.value - without.value == pytest.approx(0.95 * problem.detection_probability, abs=1e-6)


def test_an_alert_for_a_regular_species_is_not_counted_twice(toy_model):
    problem = problem_with(toy_model)
    gulf, bay = hub(toy_model, "gulf"), hub(toy_model, "bay")
    stray = toy_model.species_names.index("Gulf stray")
    alert = ContinentalAlert(None, stray, bay, None, numpy.array([0.5, 0.5]))
    state = ContinentalState(
        20, math.inf, math.inf, problem.home, numpy.zeros(problem.number_of_species, dtype=bool), (alert,)
    )
    route = problem.evaluate({20: Stay(bay, 1, 0), 22: Stay(gulf, 2, 0)}, state)
    assert 0 <= route.missing[stray] <= 1
    regular = 1 - route.missing_table[stray]
    assert 1 - route.missing[stray] == pytest.approx(1 - (1 - regular) * (1 - problem.detection_probability))


def test_future_missed_is_a_chance(toy_model):
    problem = problem_with(toy_model, annual_budget_dollars=3000)
    state = state_on_january_1(problem)
    plan, route = problem.plan_season(state)
    missed = problem.future_missed(state, plan)
    assert missed.min() >= 0 and missed.max() <= 1
    assert missed.min() < 1  # the plan finds something later


@pytest.mark.parametrize("budget", [2500, None])
def test_the_plan_against_every_plan_with_two_hubs_a_week(toy_model, budget):
    """The planner against the best of every plan of the last two weeks with several hubs a week.

    Each week has no stay, one 1-day stay, or two 1-day stays at two hubs in either order; a toy hub has one outing a week,
    so a longer stay only idles.
    """
    problem = problem_with(toy_model, annual_budget_dollars=budget)
    state = ContinentalState(
        50,
        budget if budget is not None else math.inf,
        math.inf,
        problem.home,
        numpy.zeros(problem.number_of_species, dtype=bool),
    )
    hubs = [h for h in toy_model.planned_hubs() if problem.plannable[h]]
    choices = (
        [None] + [Stay(h, 1, 0) for h in hubs] + [(Stay(a, 1, 0), Stay(b, 1, 0)) for a in hubs for b in hubs if a != b]
    )
    best, best_plan = -math.inf, None
    for combination in itertools.product(choices, repeat=2):
        plan = {50 + i: value for i, value in enumerate(combination) if value is not None}
        route = problem.evaluate(plan, state)
        if route.feasible and route.objective > best:
            best, best_plan = route.objective, plan
    assert any(isinstance(value, tuple) for value in best_plan.values())  # the best plan has two hubs in a week
    plan, route = problem.plan_season(state)
    assert route.feasible
    print("budget {}: planner {:.2f}, best {:.2f}".format(budget, route.objective, best))
    assert route.objective >= best - 1e-6 - 0.05 * abs(best)


def test_a_boat_island_and_its_gateway_in_one_trip(toy_folder, tmp_path):
    """An island reached by boat from its gateway: a car-only birder drives to the Gulf and takes the boat.

    The toy Island is given "boat_from": "gulf", and the birder comes home by the boat and the car.
    """
    folder = str(tmp_path / "boat_toy")
    shutil.copytree(toy_folder, folder)
    catalog = json.load(open(os.path.join(folder, "hubs.json")))
    for entry in catalog["hubs"]:
        if entry["id"] == "island":
            entry.update({"boat_from": "gulf", "boat_hours": 2.25})
    json.dump(catalog, open(os.path.join(folder, "hubs.json"), "w"))
    profile = load_big_year_profile(values={"modes": ["car"], "annual_budget_dollars": 20000})
    model = ContinentalModel(folder, profile)
    problem = ContinentalProblem(model, profile, YEAR)
    gulf, island, home = hub(model, "gulf"), hub(model, "island"), problem.home
    legs = problem.legs
    assert legs.mode_name(gulf, island) == "boat" and legs.money[gulf, island] == 0 and legs.hours[gulf, island] == 2.25
    assert legs.mode_name(home, island) == "car" and legs.boat_leg(home, island) == gulf  # the drive, then the boat
    assert problem.plannable[island]
    route = problem.evaluate({20: (Stay(gulf, 1, 0), Stay(island, 1, 0))}, state_on_january_1(problem))
    assert route.feasible, route.reasons
    assert [(leg["from"], leg["to"], leg["mode"]) for leg in route.legs] == [
        (home, gulf, "car"),
        (gulf, island, "boat"),
        (island, home, "car"),
    ]
    assert len(route.trips) == 1 and route.trips[0]["hubs"] == [gulf, island]  # one trip, the car waits at the Gulf
    assert route.legs[1]["money"] == 0 and route.legs[2]["money"] == pytest.approx(route.legs[0]["money"])
    assert route.stays[1]["car"] == OWN_CAR and route.rental_days == 0
    # the island alone: the same drive and the boat both ways
    alone = problem.evaluate({20: Stay(island, 1, 0)}, state_on_january_1(problem))
    assert alone.feasible and [leg["mode"] for leg in alone.legs] == ["car", "car"]
    shown = [leg_data(problem, leg) for leg in route.legs]  # what the screens show
    assert [leg["boat_via"] for leg in shown] == [None, None, "Toy Gulf"]
    assert [mode_text(leg) for leg in shown] == ["car", "boat", "car and the boat (via Toy Gulf)"]


def test_a_week_of_several_hubs_is_one_trip(toy_model):
    problem = problem_with(toy_model, annual_budget_dollars=20000, lodging_per_night=0, food_per_day=0)
    gulf, desert = hub(toy_model, "gulf"), hub(toy_model, "desert")
    route = problem.evaluate({20: (Stay(gulf, 1, 0), Stay(desert, 1, 0))}, state_on_january_1(problem))
    assert route.feasible and [stay["stay"].hub for stay in route.stays] == [gulf, desert]
    assert route.stays[0]["dates"][0] < route.stays[1]["dates"][0]  # in order, in the same week
    assert all(problem.week_of_date(stay["dates"][0]) == 20 for stay in route.stays)
    assert [(leg["from"], leg["to"]) for leg in route.legs] == [
        (problem.home, gulf),
        (gulf, desert),
        (desert, problem.home),
    ]
    assert len(route.trips) == 1 and route.trips[0]["hubs"] == [gulf, desert]  # one trip, not two
    twice = problem.evaluate({20: (Stay(gulf, 1, 0), Stay(gulf, 1, 0))}, state_on_january_1(problem))
    assert not twice.feasible and ("hub_twice_in_a_week", 20) in twice.reasons


def test_merging_two_trips_into_one_week_frees_money_for_more_birds(toy_model):
    """Two one-hub trips in back-to-back weeks become one trip, and what that saves buys more birds."""
    problem = problem_with(toy_model, annual_budget_dollars=2200, modes=["plane"])
    gulf, desert = hub(toy_model, "gulf"), hub(toy_model, "desert")
    state = state_on_january_1(problem)
    plan = {15: Stay(gulf, 1, 0), 16: Stay(desert, 1, 0)}
    route = problem.evaluate(plan, state)
    assert route.feasible and len(route.trips) == 2, route.reasons
    merged, merged_route = problem.merge_trips(state, plan, route, problem.alert_forecasts(state))
    assert (
        merged_route.feasible and merged_route.objective > route.objective + 1.0 and merged_route.money <= 2200 + 1e-6
    )
    chains = [tuple(stay.hub for stay in week_stays(value)) for value in merged.values()]
    assert any(chain[:2] == (gulf, desert) for chain in chains)  # one trip: Gulf, then Desert
    # with no money limit, nothing is merged (there is nothing to save for)
    free = problem_with(toy_model, modes=["plane"])
    free_route = free.evaluate(plan, state_on_january_1(free))
    assert free.merge_trips(state_on_january_1(free), plan, free_route, [])[0] == plan


def test_point_to_hub_distances_are_the_all_pairs_numbers():
    # assign_points_to_hubs takes only the point-hub distances, for speed; they must be the all-pairs numbers exactly
    import numpy

    from bigbird.continental.hubs import assign_points_to_hubs, distance_km_points_to, load_hub_catalog
    from bigbird.inputs import distance_km_between_all

    hubs = load_hub_catalog()
    rng = numpy.random.default_rng(1)
    lat, lon = rng.uniform(15, 72, 300), rng.uniform(-180, -50, 300)
    hub_lat, hub_lon = [h.latitude for h in hubs], [h.longitude for h in hubs]
    full = distance_km_between_all(numpy.concatenate([hub_lat, lat]), numpy.concatenate([hub_lon, lon]))[
        len(hubs) :, : len(hubs)
    ]
    assert numpy.array_equal(distance_km_points_to(lat, lon, hub_lat, hub_lon), full)
    radius = numpy.array([h.radius_km for h in hubs])
    km = numpy.where(full <= radius[None, :], full, numpy.inf)
    nearest = numpy.argmin(km, axis=1)
    old = numpy.where(numpy.isfinite(km[numpy.arange(len(lat)), nearest]), nearest, -1)
    assert numpy.array_equal(assign_points_to_hubs(hubs, lat, lon), old)


@pytest.mark.parametrize("outings", [None, 1, 2])
def test_a_week_at_home_has_at_most_the_outings_a_week(toy_model, outings):
    """A week at home has at most the outings a week: evaluate refuses more and the planner never proposes more."""
    from bigbird.continental.profile import MOST_HOME_OUTINGS_A_WEEK

    problem = problem_with(toy_model, annual_budget_dollars=4000, home_outings_per_week=outings)
    limit = MOST_HOME_OUTINGS_A_WEEK if outings is None else outings
    assert problem.home_hub is not None and problem.home_outings_limit == limit
    state = state_on_january_1(problem)
    over = problem.evaluate({3: Stay(problem.home_hub, limit + 1, 0)}, state)
    assert not over.feasible and ("home_outings_over", 3) in over.reasons
    assert problem.evaluate(
        {3: Stay(problem.home_hub, 1, 0)}, state
    ).feasible  # (the toy's home has 1 outing a package)
    gain = problem.stay_gains(state, numpy.ones(problem.number_of_species))[0]
    assert numpy.all(numpy.isneginf(gain[problem.home_hub, :, limit:]))  # greedy and the ascent: never more
    assert numpy.isfinite(gain[problem.home_hub, :, 0]).any()
    plan, route = problem.plan_season(state)
    home_days = [stay["stay"].days for stay in route.stays if stay["location"] == problem.home]
    assert home_days and max(home_days) <= limit


def test_home_outings_per_week_is_checked():
    for bad in [0, 4, 2.5, True]:
        with pytest.raises(ValueError):
            load_big_year_profile(values={"home_outings_per_week": bad})


def test_the_home_area_counts_as_home_and_trip_regions_close_the_corridor(toy_model):
    """Home-area hubs count as home, and a trip-regions limit keeps stays and en-route birding inside it.

    Home-area hubs get day outings, no lodging, and one cap on outings over all of them together. With neither setting,
    plans are unchanged.
    """
    state_problem = problem_with(toy_model, annual_budget_dollars=4000)
    assert numpy.all(state_problem.corridor_allowed) and state_problem.home_area_hubs == [state_problem.home_hub]
    # the pass, a 2-day drive's first day from the bay, as part of the home area
    problem = problem_with(toy_model, annual_budget_dollars=4000, home_area_hubs=["pass"])
    pass_hub = hub(toy_model, "pass")
    assert problem.location_of_hub[pass_hub] == problem.home and pass_hub in problem.home_area_hubs
    state = state_on_january_1(problem)
    both = problem.evaluate({3: [Stay(problem.home_hub, 1, 0), Stay(pass_hub, problem.home_outings_limit, 0)]}, state)
    assert ("home_outings_over", 3) in both.reasons  # the cap is over the home area, not each hub
    one = problem.evaluate({3: Stay(pass_hub, 1, 0)}, state)
    assert (
        one.feasible and one.money_by_category["lodging"] == 0.0 and not one.trips
    )  # at home: no hotel night, no trip
    # trips only to a region no hub is in: only the home area is planned, and nothing is birded en route
    limited = problem_with(toy_model, annual_budget_dollars=4000, trip_regions=["XX"])
    assert list(numpy.flatnonzero(limited.hubs_allowed)) == [limited.home_hub]
    assert not limited.corridor_allowed[hub(toy_model, "pass")]
    state = state_on_january_1(limited)
    route = limited.evaluate({20: Stay(hub(toy_model, "desert"), 2, 0)}, state)
    assert ("hub_not_allowed", 20) in route.reasons
    gains = limited.stay_gains(state, numpy.ones(limited.number_of_species))
    outside = ~limited.corridor_allowed
    assert outside.sum() == limited.number_of_hubs - 1 and numpy.all(
        gains[3][outside] == 0
    )  # no corridor gain outside the limit
    plan, route = limited.plan_season(state)
    assert all(stay["location"] == limited.home for stay in route.stays)
    assert all(kind != "corridor" for week, kind, *rest in route.visits)
    with pytest.raises(ValueError):
        load_big_year_profile(values={"trip_regions": "US-CA"})


def test_a_cold_plan_is_not_improved_by_planning_again(toy_model):
    """A cold plan spends the money it can still use, so planning again from it gains nothing.

    The cold start's greedy is made to stop after one stay and its ascent does nothing; the plan must still end with the
    money spent, as a warm pass from it would leave it.
    """
    problem = problem_with(toy_model, modes=["plane", "car"], annual_budget_dollars=4000)
    state = state_on_january_1(problem)
    greedy = problem.greedy_plan

    def stops_early(state_, per_cost, forecasts, plan=None, fixed_weeks=(), day_price=None):
        full = greedy(state_, per_cost, forecasts, plan=plan, fixed_weeks=fixed_weeks, day_price=day_price)
        if plan:  # a refill or a warm start: as it is
            return full
        first = min(full) if full else None
        return {first: full[first]} if full else full

    problem.greedy_plan = stops_early
    improve = problem.improve_plan

    def no_ascent(state_, plan, forecasts, fixed_weeks=(), sweeps=2, day_price=None):
        if sweeps == 1:  # a refill's or a warm start's sweep: as it is
            return improve(state_, plan, forecasts, fixed_weeks=fixed_weeks, sweeps=sweeps, day_price=day_price)
        return plan, problem.evaluate(plan, state_, forecasts)

    problem.improve_plan = no_ascent
    plan, route = problem.plan_season(state)[:2]
    again = problem.plan_season(state, warm_start=plan)[1]
    assert route.feasible and again.objective <= route.objective + 1e-6
    assert route.money > 0.9 * 4000


def test_a_cold_plan_finds_the_better_plan_its_two_greedy_starts_miss(toy_model, monkeypatch):
    """A plan from scratch tries more starting points than the two greedy rankings.

    On the toy continent at $6,000 by car and plane, the two rankings, improved, settle at a plan that making room for a
    dearer stay beats. The plan is the same every time it is made, and never worse than the two rankings alone.
    """
    import bigbird.continental.planner as planner_module

    settings = {"modes": ["plane", "car"], "annual_budget_dollars": 6000}
    problem = problem_with(toy_model, **settings)
    state = state_on_january_1(problem)
    plan, route = problem.plan_season(state)[:2]
    plan_again, route_again = problem.plan_season(state)[:2]
    assert plan_again == plan and route_again.objective == route.objective

    two_starts = problem_with(toy_model, **settings)  # the two greedy rankings only
    monkeypatch.setattr(planner_module, "EXTRA_RANKINGS", (), raising=False)
    monkeypatch.setattr(
        two_starts, "make_room", lambda state_, plan_, route_, forecasts, fixed=(): (plan_, route_), raising=False
    )
    before = two_starts.plan_season(state_on_january_1(two_starts))[1]
    assert route.feasible and route.money <= 6000 + 1e-6
    assert route.objective > before.objective + 0.1


def test_the_longest_trip_and_the_trips_in_the_year(toy_model):
    """The longest trip (home to home, both end days counted) and the trips in the year, with those already taken."""
    gulf, desert, bay = hub(toy_model, "gulf"), hub(toy_model, "desert"), hub(toy_model, "bay")
    plain = problem_with(toy_model, annual_budget_dollars=20000, lodging_per_night=0, food_per_day=0)
    plan = {15: Stay(gulf, 1, 0), 22: Stay(bay, 1, 0), 30: Stay(desert, 1, 0)}  # home between: two trips
    route = plain.evaluate(plan, state_on_january_1(plain))
    assert route.feasible and len(route.trips) == 2, route.reasons
    longest = max(trip["nights"] + 1 for trip in route.trips)
    short = problem_with(
        toy_model, annual_budget_dollars=20000, lodging_per_night=0, food_per_day=0, max_trip_days=longest - 1
    )
    assert ("trip_too_long", None) in short.evaluate(plan, state_on_january_1(short)).reasons
    exact = problem_with(
        toy_model, annual_budget_dollars=20000, lodging_per_night=0, food_per_day=0, max_trip_days=longest
    )
    assert exact.evaluate(plan, state_on_january_1(exact)).feasible
    one = problem_with(toy_model, annual_budget_dollars=20000, lodging_per_night=0, food_per_day=0, max_trips=1)
    state = state_on_january_1(one)
    assert ("too_many_trips", None) in one.evaluate(plan, state).reasons
    assert one.evaluate({15: Stay(gulf, 1, 0)}, state).feasible
    state.trips_taken = 1  # a trip already taken this year counts
    assert ("too_many_trips", None) in one.evaluate({15: Stay(gulf, 1, 0)}, state).reasons
    for settings in [{"max_trips": 1}, {"max_trip_days": 3}, {"max_trips": 0}]:
        problem = problem_with(toy_model, annual_budget_dollars=20000, **settings)
        planned_state = state_on_january_1(problem)
        planned, planned_route = problem.plan_season(planned_state)
        assert planned_route.feasible
        assert len(planned_route.trips) <= settings.get("max_trips", 99)
        assert all(trip["nights"] + 1 <= settings.get("max_trip_days", 999) for trip in planned_route.trips)
    free = problem_with(toy_model, annual_budget_dollars=20000)
    assert len(free.plan_season(state_on_january_1(free))[1].trips) >= 1  # the toy plans trips at all without limits


def test_the_trip_limits_are_checked():
    for key, bad in [
        ("max_trip_days", 0),
        ("max_trip_days", 2.5),
        ("max_trip_days", True),
        ("max_trips", -1),
        ("max_trips", "4"),
    ]:
        with pytest.raises(ValueError):
            load_big_year_profile(values={key: bad})
