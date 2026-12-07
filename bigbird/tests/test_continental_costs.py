"""What a plan costs, by category and trip, and the birder's expenses (planner.py, situation.py, screens).

Every dollar of a plan is in one category (COST_CATEGORIES) and one trip, or the stays at home, and they add up. A
trip's flights are its fares, its drives and outings its gas, its rental days its rental. An expenses file sets the
money left and, for each category with estimates, a factor (spent over estimated) on that category's prices; rows
without an estimate and "other" only lower the money left; mistakes give one line. The footer says what each cost is
based on.
"""

import json
import os
import random

import pytest

from bigbird.continental import recommend
from bigbird.continental.model import ContinentalModel
from bigbird.continental.planner import COST_CATEGORIES, ContinentalProblem, Stay, state_on_january_1
from bigbird.continental.profile import load_big_year_profile
from bigbird.continental.situation import read_continental_situation
from bigbird.tests.toy_continent import save_toy_continent

YEAR = 2026


@pytest.fixture(scope="module")
def toy(tmp_path_factory):
    return save_toy_continent(str(tmp_path_factory.mktemp("toy_costs")))


def problem_for(toy, **settings):
    profile = load_big_year_profile(values=settings)
    return ContinentalProblem(ContinentalModel(toy, profile), profile, YEAR)


def write(folder, name, text):
    os.makedirs(str(folder), exist_ok=True)
    path = os.path.join(str(folder), name)
    with open(path, "w") as f:
        f.write(text)
    return path


@pytest.mark.parametrize(
    "settings",
    [
        {"annual_budget_dollars": 20000},
        {"modes": ["plane"], "annual_budget_dollars": 20000},
        {"modes": ["bike", "plane"], "local_mode": "bike"},
    ],
)
def test_every_dollar_is_in_one_category_and_one_trip(toy, settings):
    problem = problem_for(toy, **settings)
    state = state_on_january_1(problem)
    hubs = [h for h in range(problem.number_of_hubs) if problem.model.packages[h] is not None]
    rng = random.Random(3)
    for _trial in range(60):
        plan = {week: Stay(rng.choice(hubs), 1, 0) for week in sorted(rng.sample(range(52), rng.randint(1, 6)))}
        route = problem.evaluate(plan, state)
        assert sum(route.money_by_category.values()) == pytest.approx(route.money)
        in_trips = sum(sum(trip["money"].values()) for trip in route.trips) + sum(route.at_home.values())
        assert in_trips == pytest.approx(route.money)
        assert sum(trip["nights"] for trip in route.trips) == route.nights_away


def test_a_trips_money_by_hand(toy):
    problem = problem_for(toy, annual_budget_dollars=20000, lodging_per_night=0, food_per_day=0)
    pass_, island = problem.model.hub_number("pass"), problem.model.hub_number("island")
    route = problem.evaluate({10: Stay(pass_, 1, 0), 11: Stay(island, 1, 0)}, state_on_january_1(problem))
    assert len(route.trips) == 1 and route.trips[0]["hubs"] == [pass_, island]
    money = route.trips[0]["money"]
    flights = sum(leg["money"] for leg in route.legs if leg["mode"] == "plane")
    drives = sum(leg["money"] for leg in route.legs if leg["mode"] == "car")
    corridor = sum(
        float(problem.corridor_money[hub][problem.week_of_date(date)])
        for leg in route.legs
        for hub, date in zip(leg["corridor"], leg["dates"])
        if hub >= 0
    )
    outings = problem.package_money[pass_][10, 0, 0] + problem.package_money[island][11, 0, 0]
    assert money["fares"] == pytest.approx(flights)
    assert money["gas"] == pytest.approx(drives + corridor + outings)
    assert money["rental"] == pytest.approx(route.rental_days * problem.rental_per_day) and money["lodging"] == 0


def test_expenses_set_the_money_left_and_the_price_factors(toy, tmp_path):
    expenses = write(
        tmp_path,
        "expenses.csv",
        "date,category,dollars,estimated_dollars,note\n"
        "2026-03-10,fares,550,500,there and back\n2026-03-20,fares,330,300,\n"
        '2026-03-11,rental,180,200,\n2026-03-12,lodging,"$1,000",,a week of motels\n'
        "2026-03-12,other,40,,a strap\n\n",
    )
    profile = load_big_year_profile(values={"annual_budget_dollars": 8000})
    info = read_continental_situation(
        toy, profile, {"date": "2026-04-01", "species_seen": [], "expenses_file": expenses}
    )
    problem, state = info["problem"], info["state"]
    assert info["expenses"]["spent"] == pytest.approx(550 + 330 + 180 + 1000 + 40)
    assert state.budget_remaining == pytest.approx(8000 - 2100)
    assert problem.cost_factors["fares"] == pytest.approx(880 / 800) and problem.cost_factors[
        "rental"
    ] == pytest.approx(0.9)
    assert problem.cost_factors["lodging"] == 1.0 and problem.cost_factors["gas"] == 1.0  # no estimates: no factor
    plain = read_continental_situation(toy, profile, {"date": "2026-04-01", "species_seen": []})["problem"]
    plane = problem.legs.modes.index("plane")
    flights = (plain.legs.mode == plane) & (problem.legs.mode == plane)
    assert problem.legs.money[flights] == pytest.approx(1.1 * plain.legs.money[flights])
    assert problem.rental_per_day == pytest.approx(0.9 * plain.rental_per_day)
    assert problem.away_per_night == pytest.approx(plain.away_per_night)


@pytest.mark.parametrize(
    "rows, extra, message",
    [
        ("2026-03-10,flights,100,,\n", {}, "category"),
        ("03/10/2026,fares,100,,\n", {}, "date"),
        ("2025-03-10,fares,100,,\n", {}, "not in 2026"),
        ("2026-03-10,fares,-5,,\n", {}, "0 or more"),
        ("2026-03-10,fares,lots,,\n", {}, "numbers"),
        ("2026-03-10,lodging,$1,000,,\n", {}, "more fields"),
        ("2026-03-10,fares,100,,\n", {"budget_remaining_dollars": 50}, "not both"),
    ],
)
def test_bad_expenses_give_one_line(toy, tmp_path, rows, extra, message):
    expenses = write(tmp_path, "expenses.csv", "date,category,dollars,estimated_dollars,note\n" + rows)
    profile = load_big_year_profile(values={"annual_budget_dollars": 8000})
    with pytest.raises(ValueError, match=message):
        read_continental_situation(
            toy, profile, dict({"date": "2026-04-01", "species_seen": [], "expenses_file": expenses}, **extra)
        )


def test_the_screen_shows_the_trips_the_expenses_and_what_costs_are_based_on(toy, tmp_path, capsys):
    prices = os.path.join(str(tmp_path), "prices")
    write(prices, "rental.csv", "airport,season,dollars_per_day,source,as_of\nDES,summer,90,x,y\n")
    profile = write(tmp_path, "profile.json", json.dumps({"annual_budget_dollars": 6000, "prices": prices}))
    expenses = write(tmp_path, "expenses.csv", "date,category,dollars,estimated_dollars\n2026-03-10,fares,520,480\n")
    situation = write(
        tmp_path, "situation.json", json.dumps({"date": "2026-04-01", "species_seen": [], "expenses_file": expenses})
    )
    assert recommend.main(["season", "--model", toy, "--profile", profile, "--situation", situation]) == 0
    printed = capsys.readouterr().out
    assert "$5,480 left" in printed and "Spent so far $520 (1 row in your expenses file)" in printed
    assert "fares x1.08 (1 row)" in printed and "Trips (" in printed
    assert (
        "your profile's lodging and food" in printed and "rental-car surveys" in printed and "government" not in printed
    )
    assert recommend.main(["season", "--model", toy, "--profile", profile, "--situation", situation, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["cost_sources"] == {"fares": "formula", "lodging": "profile", "gas": "baseline", "rental": "table"}
    assert sum(trip["total"] for trip in data["trips"]) + sum(data["money_at_home"].values()) == pytest.approx(
        data["money_planned"]
    )
    assert set(data["money_by_category"]) == set(COST_CATEGORIES)


def test_a_stays_nights_are_priced_in_their_month(toy, tmp_path):
    prices = os.path.join(str(tmp_path), "prices")
    rows = "".join("desert,{},{},50,x\n".format(month, 300 if month in (6, 7, 8) else 100) for month in range(1, 13))
    write(prices, "lodging.csv", "hub_id,month,lodging_dollars,meals_dollars,source\n" + rows)
    problem = problem_for(toy, prices=prices, annual_budget_dollars=20000)
    desert = problem.model.hub_number("desert")
    state = state_on_january_1(problem)
    summer, winter = problem.evaluate({27: Stay(desert, 1, 0)}, state), problem.evaluate({3: Stay(desert, 1, 0)}, state)
    profile_night = problem.profile.lodging_per_night + problem.profile.food_per_day
    assert problem.night_extra_by_month[desert, 6] == pytest.approx(300 + 50 - profile_night)  # July
    assert problem.night_extra_by_month[desert, 0] == pytest.approx(100 + 50 - profile_night)  # January
    extra = lambda route: route.money_by_category["lodging"] - problem.away_per_night * route.nights_away
    assert extra(summer) == pytest.approx(300 + 50 - profile_night) and extra(winter) == pytest.approx(
        100 + 50 - profile_night
    )


def test_nights_waiting_between_stays_are_priced_where_the_birder_waits(toy, tmp_path):
    def problem_with_lodging(name, lodging):
        prices = os.path.join(str(tmp_path), name)
        write(prices, "lodging.csv", "hub_id,month,lodging_dollars,meals_dollars,source\n" + lodging)
        return problem_for(
            toy,
            prices=prices,
            annual_budget_dollars=20000,
            lodging_per_night=0,
            food_per_day=0,
            available_weekdays=["sat", "sun"],
            away_weekdays=["mon", "tue", "wed", "thu", "fri"],
        )

    cheap, dear = problem_with_lodging("cheap", "desert,,15,5,x\n"), problem_with_lodging("dear", "desert,,400,100,x\n")
    desert, gulf = cheap.model.hub_number("desert"), cheap.model.hub_number("gulf")
    plan = {20: Stay(desert, 1, 0), 21: Stay(gulf, 1, 0)}  # two Saturdays, the weekdays free to stay away
    route = cheap.evaluate(plan, state_on_january_1(cheap))
    assert [(leg["from"], leg["to"]) for leg in route.legs] == [
        (cheap.home, desert),
        (desert, gulf),
        (gulf, cheap.home),
    ]
    stay_day, leaving = route.stays[0]["dates"][0], route.legs[1]["dates"][0]
    waited = leaving - stay_day - 1  # the nights at Desert between its stay and the flight on
    assert waited == 5 and route.money_by_category["lodging"] == pytest.approx((1 + waited) * 20)
    # at $500 a night, waiting there costs more than going home and back: the route goes home in between
    route = dear.evaluate(plan, state_on_january_1(dear))
    assert (desert, dear.home) in [(leg["from"], leg["to"]) for leg in route.legs]
    assert route.money_by_category["lodging"] == pytest.approx(500)  # the stay's own night only
