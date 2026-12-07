"""The car rules (bigbird/continental/planner.py CarState, hubs.py choices), by hand on the toy continent.

A flight leaves the own car where it is and the way home goes by it, so the car is never left away. A rental runs from
landing to the next flight out, stops when the birder is back at the own car, and is never driven home; with no car (a
bike birder who flew) there is no car leg and no rental. With price tables, a rental is priced at its pickup airport in
its pickup season (rental.csv) and a hub's own outings cost their fixed cost and their gas. The tool's situation says
where the own car is and since when the birder rents one.
"""

import datetime
import os

import numpy
import pytest

from bigbird.continental.hubs import ANY_CAR, NO_CAR, OWN_CAR, RENTAL
from bigbird.continental.model import ContinentalModel
from bigbird.continental.planner import CarState, ContinentalProblem, Stay, state_on_january_1
from bigbird.continental.prices import KM_PER_MILE
from bigbird.continental.profile import load_big_year_profile
from bigbird.continental.situation import read_continental_situation
from bigbird.continental.stay import HubLocal
from bigbird.inputs import TRAVEL_MODES
from bigbird.tests.toy_continent import save_toy_continent

YEAR = 2026
FREE_NIGHTS = {"annual_budget_dollars": 20000, "lodging_per_night": 0, "food_per_day": 0}  # travelling on is free


@pytest.fixture(scope="module")
def toy(tmp_path_factory):
    return save_toy_continent(str(tmp_path_factory.mktemp("toy_car")))


def problem_for(toy, **settings):
    profile = load_big_year_profile(values=settings)
    return ContinentalProblem(ContinentalModel(toy, profile), profile, YEAR)


def number(problem, hub_id):
    return problem.model.hub_number(hub_id)


def legs_of(route):
    return [(leg["from"], leg["to"], leg["mode"]) for leg in route.legs]


def prices_folder(tmp, rental="", gas=""):
    folder = os.path.join(str(tmp), "prices")
    os.makedirs(folder, exist_ok=True)
    if rental:
        with open(os.path.join(folder, "rental.csv"), "w") as f:
            f.write("airport,season,dollars_per_day,source,as_of\n" + rental)
    if gas:
        with open(os.path.join(folder, "gas.csv"), "w") as f:
            f.write("region,dollars_per_gallon,source,as_of\n" + gas)
    return folder


# The car's place


def test_a_flight_leaves_the_car_and_the_way_home_fetches_it(toy):
    problem = problem_for(toy, **FREE_NIGHTS)
    home, pass_, island = problem.home, number(problem, "pass"), number(problem, "island")
    route = problem.evaluate({10: Stay(pass_, 1, 0), 11: Stay(island, 1, 0)}, state_on_january_1(problem))
    assert route.feasible
    # driven to Pass, flown on to the Island (the car stays at Pass), flown back to Pass and driven home
    assert legs_of(route) == [
        (home, pass_, "car"),
        (pass_, island, "plane"),
        (island, pass_, "plane"),
        (pass_, home, "car"),
    ]
    assert [stay["car"] for stay in route.stays] == [OWN_CAR, RENTAL]
    landing, leaving = route.legs[1]["dates"][-1], route.legs[2]["dates"][0]
    assert route.rental_days == leaving - landing  # the rental: on the Island only
    corridor = sum(
        float(problem.corridor_money[hub][problem.week_of_date(date)])
        for leg in route.legs
        for hub, date in zip(leg["corridor"], leg["dates"])
        if hub >= 0
    )
    expected = (
        sum(leg["money"] for leg in route.legs)
        + corridor
        + route.rental_days * problem.rental_per_day
        + problem.package_money[pass_][10, 0, 0]
        + problem.package_money[island][11, 0, 0]
    )
    assert route.money == pytest.approx(expected)


def test_the_rental_stops_when_the_birder_is_back_at_the_car(toy):
    problem = problem_for(toy, **FREE_NIGHTS)
    home, pass_, island = problem.home, number(problem, "pass"), number(problem, "island")
    route = problem.evaluate(
        {10: Stay(pass_, 1, 0), 11: Stay(island, 1, 0), 12: Stay(pass_, 1, 0)}, state_on_january_1(problem)
    )
    assert route.feasible
    assert legs_of(route) == [
        (home, pass_, "car"),
        (pass_, island, "plane"),
        (island, pass_, "plane"),
        (pass_, home, "car"),
    ]
    assert [stay["car"] for stay in route.stays] == [OWN_CAR, RENTAL, OWN_CAR]  # back at Pass with the own car
    assert route.rental_days == route.legs[2]["dates"][0] - route.legs[1]["dates"][-1]


def test_a_rental_is_never_driven_home_and_no_car_means_no_car_leg(toy):
    problem = problem_for(toy, **FREE_NIGHTS)
    legs, home = problem.legs, problem.home
    roads = [a for a in range(home) if not problem.hubs[a].fly_only]
    for a in range(home):
        assert legs.choices[RENTAL].mode_name(a, home) != "car"
        assert all(legs.choices[NO_CAR].mode_name(a, b) != "car" for b in range(home + 1) if b != a)
    for a in roads:
        assert legs.choices[OWN_CAR].mode_name(a, home) == "car"  # the own car is driven home
    assert numpy.array_equal(legs.money, legs.choices[ANY_CAR].money)  # the legs' own arrays: no car rule


def test_a_bike_birder_never_rents(toy):
    problem = problem_for(toy, modes=["bike", "plane"], local_mode="bike", annual_budget_dollars=5000)
    desert = number(problem, "desert")
    route = problem.evaluate({20: Stay(desert, 1, 0)}, state_on_january_1(problem))
    assert route.feasible and any(leg["mode"] == "plane" for leg in route.legs) and route.rental_days == 0


# Prices


def test_a_rental_is_priced_at_its_pickup_airport_in_its_season(toy, tmp_path):
    folder = prices_folder(tmp_path / "rent", rental="DES,summer,100,x,y\nDES,winter,30,x,y\nTOY,summer,70,x,y\n")
    priced = problem_for(toy, prices=folder, annual_budget_dollars=20000)
    desert, gulf = number(priced, "desert"), number(priced, "gulf")
    on = lambda month: datetime.date(YEAR, month, 15).toordinal()
    assert priced.rental_price(desert, on(7)) == 100 and priced.rental_price(desert, on(1)) == 30
    assert priced.rental_price(desert, on(4)) == priced.rental_per_day  # no spring row: the profile's number
    assert priced.rental_price(gulf, on(7)) == 70  # not listed: its country's (the toy's is TOY)
    # the same summer trip with and without the rental table: the rental's days at $100 instead of $55
    bare = problem_for(toy, prices=prices_folder(tmp_path / "bare"), annual_budget_dollars=20000)
    plan = {27: Stay(desert, 1, 0)}
    with_table, without = (
        priced.evaluate(plan, state_on_january_1(priced)),
        bare.evaluate(plan, state_on_january_1(bare)),
    )
    assert legs_of(with_table) == legs_of(without) and with_table.rental_days == without.rental_days > 0
    assert with_table.money - without.money == pytest.approx(with_table.rental_days * (100 - bare.rental_per_day))


def test_with_prices_a_hubs_outings_cost_their_gas(toy, tmp_path):
    plain = problem_for(toy)
    priced = problem_for(toy, prices=prices_folder(tmp_path / "gas", gas="TOY,4.00,x,y\n"))
    desert = number(priced, "desert")
    packages = priced.model.packages[desert]
    per_km = 4.00 / (28 * KM_PER_MILE)
    fixed = TRAVEL_MODES["car"]["fixed_cost_per_trip"]
    outings = numpy.cumsum(packages.trip_of_day >= 0, axis=2)
    assert numpy.allclose(priced.package_money[desert], outings * fixed + per_km * packages.km)
    assert plain.package_money[desert] is plain.model.packages[desert].money  # without prices: as saved
    assert numpy.allclose(packages.money, outings * fixed + TRAVEL_MODES["car"]["cost_per_km"] * packages.km)
    # the days planned inside the hub price their outings the same way
    local = HubLocal(priced.model, desert, priced.profile).problem
    assert numpy.allclose(local.trip_costs, fixed + per_km * local.trip_km)


# The tool's situation


def test_the_situation_says_where_the_car_is(toy):
    profile = load_big_year_profile(values={"annual_budget_dollars": 4000})
    situation = {
        "date": "2026-04-17",
        "location": "gulf",
        "away_since": "2026-04-16",
        "flown": True,
        "car_at": "pass",
        "budget_remaining_dollars": 3000,
    }
    info = read_continental_situation(toy, profile, situation)
    problem, state = info["problem"], info["state"]
    pass_, gulf = number(problem, "pass"), number(problem, "gulf")
    assert state.car_at == pass_ and state.rental_since == datetime.date(2026, 4, 16).toordinal()
    assert CarState.of(problem, state).situation(gulf) == RENTAL
    route = problem.evaluate({}, state)  # nothing planned: home, by the car at Pass
    assert [(leg["from"], leg["to"]) for leg in route.legs] == [(gulf, pass_), (pass_, problem.home)]
    assert route.legs[-1]["mode"] == "car" and route.feasible
    # without car_at, after a flight the car is at home; with no flight, it is with the birder
    flown = read_continental_situation(toy, profile, dict(situation, car_at="home"))["state"]
    assert CarState.of(problem, flown).car_at == problem.home
    driven = dict(situation, flown=False)
    del driven["car_at"]
    assert CarState.of(problem, read_continental_situation(toy, profile, driven)["state"]).car_at == gulf
    with pytest.raises(ValueError):
        read_continental_situation(toy, profile, dict(situation, car_at="mars"))
