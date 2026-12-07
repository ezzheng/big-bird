"""The price tables (bigbird/continental/prices.py) and what they change, worked out by hand on the toy continent.

The loader (ticket-weighted fares, a fare the other way round, monthly lodging averaged, a region's fuel price or the
country's, access costs, a clear error for a bad file); flights (the table's fare plus the drives between each base and
its airport, the distance formula where the table has no fare, no flight between two hubs at one airport); fuel by
region and miles per gallon; price_scale; lodging and access costs in the exact evaluation; nothing different without a
"prices" setting; and the real default tables, which cover every airport of the catalog.
"""

import json
import os
import shutil

import numpy
import pytest

from bigbird.continental.hubs import CONTINENTAL_MODES, DEFAULT_CATALOG, ContinentalLegs, load_hub_catalog
from bigbird.continental.model import ContinentalModel
from bigbird.continental.planner import ContinentalProblem, Stay, state_on_january_1
from bigbird.continental.prices import (
    BASELINE_GAS_PRICE,
    BASELINE_MPG,
    DEFAULT_PRICES_FOLDER,
    KM_PER_MILE,
    Prices,
    fuel_dollars_per_km,
    load_prices,
)
from bigbird.continental.profile import load_big_year_profile
from bigbird.inputs import ROAD_DISTANCE_FACTOR, TRAVEL_MODES, distance_km
from bigbird.tests.toy_continent import save_toy_continent

YEAR = 2026
CAR_PER_KM = TRAVEL_MODES["car"]["cost_per_km"]

# the toy hubs' airports are their ids' first three letters; two are placed away from their bases on purpose
AIRPORTS = {
    "BAY": (37.62, -122.38),
    "PAS": (36.30, -119.40),
    "DES": (32.12, -110.94),
    "GUL": (29.98, -95.34),
    "NOR": (46.84, -92.19),
    "ISL": (21.32, -157.92),
}


def write(folder, name, text):
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, name), "w") as f:
        f.write(text)


def prices_folder(tmp, airports=AIRPORTS, fares="", lodging="", gas="", access=""):
    folder = os.path.join(str(tmp), "prices")
    if airports:
        write(
            folder,
            "airports.json",
            json.dumps({code: {"latitude": lat, "longitude": lon} for code, (lat, lon) in airports.items()}),
        )
    if fares:
        write(folder, "airfares.csv", "origin,destination,quarter,fare_dollars,tickets,source\n" + fares)
    if lodging:
        write(folder, "lodging.csv", "hub_id,month,lodging_dollars,meals_dollars,source\n" + lodging)
    if gas:
        write(folder, "gas.csv", "region,dollars_per_gallon,source,as_of\n" + gas)
    if access:
        write(folder, "access_costs.csv", "hub_id,dollars,note\n" + access)
    os.makedirs(folder, exist_ok=True)
    return folder


@pytest.fixture(scope="module")
def toy(tmp_path_factory):
    return save_toy_continent(str(tmp_path_factory.mktemp("toy_prices")))


def hubs_of(toy):
    return load_hub_catalog(os.path.join(toy, "hubs.json"))


def legs_for(toy, folder=None, **settings):
    settings.setdefault("modes", ["plane"])
    settings.setdefault("local_mode", "car")
    profile = load_big_year_profile(values=dict(settings, **({"prices": folder} if folder else {})))
    return ContinentalLegs(hubs_of(toy), profile, None, load_prices(profile.prices)), profile


def problem_for(toy, folder=None, **settings):
    settings.setdefault("local_mode", "car")
    profile = load_big_year_profile(values=dict(settings, **({"prices": folder} if folder else {})))
    return ContinentalProblem(ContinentalModel(toy, profile), profile, YEAR)


# The loader


def test_the_loader_reads_every_table(tmp_path):
    folder = prices_folder(
        tmp_path,
        fares="BAY,DES,1,200,10,x\nBAY,DES,2,300,30,x\nDES,GUL,,150,0,y\n",
        lodging="desert,1,100,60,g\ndesert,2,140,60,g\ndesert,,999,0,g\nbay,,120,65,g\n",
        gas="US,3.90,e,2026\nTOY-X,4.50,e,2026\nTOY,5.00,e,2026\n",
        access="island,750,ferry\n",
    )
    prices = Prices.load(folder)
    assert prices.fare("BAY", "DES") == pytest.approx((200 * 10 + 300 * 30) / 40)  # weighted by tickets
    assert prices.fare("DES", "BAY") == pytest.approx(275)  # the other way round
    assert prices.fare("GUL", "DES") == pytest.approx(150) and prices.fare("BAY", "NOR") is None
    assert prices.fare(None, "BAY") is None and prices.fare("bay", "des") == pytest.approx(275)
    assert prices.lodging("desert") == pytest.approx(((100 + 140 + 999) / 3, (60 + 60 + 0) / 3))  # the mean of the rows
    assert prices.lodging("bay") == (120, 65) and prices.lodging("gulf") is None
    assert prices.gas_price("TOY") == 5.00 and prices.gas_price("US-CA") == 3.90 and prices.gas_price(None) is None
    assert prices.gas_price("TOY-X") == 4.50
    assert prices.access_cost("island") == 750 and prices.access_cost("bay") is None
    assert prices.airport("des") == AIRPORTS["DES"] and prices.has_airports()
    assert set(prices.describe()["sources"]) == {
        "airports.json",
        "airfares.csv",
        "lodging.csv",
        "gas.csv",
        "access_costs.csv",
    }


def test_a_bad_table_names_the_file(tmp_path):
    folder = prices_folder(tmp_path, fares="BAY,DES,1,-5,10,x\n")
    with pytest.raises(ValueError, match="airfares.csv"):
        Prices.load(folder)
    with pytest.raises(ValueError, match="does not exist"):
        Prices.load(str(tmp_path / "nowhere"))
    assert load_prices(None) is None


# Flights


def test_a_flight_is_the_fare_plus_the_drives_to_and_from_the_airports(toy, tmp_path):
    folder = prices_folder(tmp_path, fares="BAY,DES,,260,100,x\n")
    legs, profile = legs_for(toy, folder)
    hubs = hubs_of(toy)
    bay, desert, pass_ = [next(n for n, h in enumerate(hubs) if h.id == i) for i in ("bay", "desert", "pass")]
    base = {h.id: h for h in hubs}

    def transfer(hub_id, code):
        h = base[hub_id]
        return ROAD_DISTANCE_FACTOR * distance_km(h.latitude, h.longitude, *AIRPORTS[code])

    car = CONTINENTAL_MODES["car"]
    plane = CONTINENTAL_MODES["plane"]
    gas = fuel_dollars_per_km(BASELINE_GAS_PRICE, BASELINE_MPG)  # the drives cost their gas only ("TOY" has no price)
    # from the hub that holds the home (airport BAY) to the desert: the table's 260, and the two drives
    km = distance_km(*AIRPORTS["BAY"], *AIRPORTS["DES"])
    expected_money = 260 + gas * (transfer("desert", "DES") + legs.transfer_km[legs.home])
    expected_hours = (
        plane["overhead_hours"]
        + km / plane["speed_kmh"]
        + (transfer("desert", "DES") + legs.transfer_km[legs.home]) / car["intercity_speed_kmh"]
    )
    assert legs.money[legs.home, desert] == pytest.approx(expected_money)
    assert legs.hours[legs.home, desert] == pytest.approx(expected_hours)
    assert legs.km[legs.home, desert] == pytest.approx(km)
    assert legs.transfer_km[desert] == pytest.approx(transfer("desert", "DES"))
    # no fare in the table for home -> pass: the formula from the airports' distance (not the bases')
    km_pass = distance_km(*AIRPORTS["BAY"], *AIRPORTS["PAS"])
    expected_formula = (
        plane["base_fare"]
        + plane["fare_per_km"] * km_pass
        + gas * (transfer("pass", "PAS") + legs.transfer_km[legs.home])
    )
    assert legs.money[legs.home, pass_] == pytest.approx(expected_formula)
    assert legs.mode_name(legs.home, desert) == "plane"


def test_two_hubs_at_one_airport_have_no_flight_between_them(toy, tmp_path):
    folder_toy = str(tmp_path / "toy_copy")
    shutil.copytree(toy, folder_toy)
    catalog = json.load(open(os.path.join(folder_toy, "hubs.json")))
    for hub in catalog["hubs"]:
        if hub["id"] == "pass":
            hub["airport"] = "BAY"  # now "bay" and "pass" share an airport
    json.dump(catalog, open(os.path.join(folder_toy, "hubs.json"), "w"))
    folder = prices_folder(tmp_path)
    hubs = load_hub_catalog(os.path.join(folder_toy, "hubs.json"))
    bay, pass_ = [next(n for n, h in enumerate(hubs) if h.id == i) for i in ("bay", "pass")]
    profile = load_big_year_profile(values={"modes": ["plane"], "local_mode": "car", "prices": folder})
    priced = ContinentalLegs(hubs, profile, None, load_prices(folder))
    assert not priced.reachable[bay, pass_] and not priced.reachable[pass_, bay]  # no flight, and no car allowed
    unpriced = ContinentalLegs(
        hubs, load_big_year_profile(values={"modes": ["plane"], "local_mode": "car"}), None, None
    )
    assert unpriced.reachable[bay, pass_]  # the old model: a flight of 200 km
    with_car = ContinentalLegs(
        hubs, load_big_year_profile(values={"modes": ["car", "plane"], "prices": folder}), None, load_prices(folder)
    )
    assert with_car.reachable[bay, pass_] and with_car.mode_name(bay, pass_) == "car"


def test_the_home_airport_is_the_profiles_or_its_hubs(toy, tmp_path):
    folder = prices_folder(tmp_path, fares="DES,GUL,,100,10,x\nNOR,GUL,,500,10,x\n")
    hubs = hubs_of(toy)
    gulf = next(n for n, h in enumerate(hubs) if h.id == "gulf")
    from_hub, _ = legs_for(toy, folder)
    assert from_hub.airport_codes[from_hub.home] == "BAY"  # the home is in the bay hub
    chosen, _ = legs_for(toy, folder, home_airport="nor")
    assert chosen.airport_codes[chosen.home] == "NOR"
    assert (
        chosen.money[chosen.home, gulf] > 500 and from_hub.money[from_hub.home, gulf] != chosen.money[chosen.home, gulf]
    )


# Fuel


def test_fuel_is_priced_by_region_and_efficiency(toy, tmp_path):
    hubs = hubs_of(toy)
    bay, desert = [next(n for n, h in enumerate(hubs) if h.id == i) for i in ("bay", "desert")]
    old, _ = legs_for(toy, None, modes=["car"])
    km = old.km[bay, desert]
    assert old.money[bay, desert] == pytest.approx(CAR_PER_KM * km)  # without prices: the all-in cost per km
    # with prices a car costs its gas only: no fuel table, the baseline price at 28 mpg
    no_gas, _ = legs_for(toy, prices_folder(tmp_path / "a"), modes=["car"])
    assert no_gas.money[bay, desert] == pytest.approx(fuel_dollars_per_km(BASELINE_GAS_PRICE, BASELINE_MPG) * km)
    assert no_gas.money[bay, desert] < old.money[bay, desert]
    dear, _ = legs_for(toy, prices_folder(tmp_path / "b", gas="TOY,5.40,x,y\n"), modes=["car"])
    assert dear.money[bay, desert] == pytest.approx(5.40 / (28 * KM_PER_MILE) * km)
    efficient, _ = legs_for(toy, prices_folder(tmp_path / "c", gas="TOY,5.40,x,y\n"), modes=["car"], vehicle_mpg=56)
    assert efficient.money[bay, desert] == pytest.approx(dear.money[bay, desert] / 2)
    cheap, _ = legs_for(toy, prices_folder(tmp_path / "d", gas="TOY,3.00,x,y\n"), modes=["car"])
    assert cheap.money[bay, desert] < no_gas.money[bay, desert]


# price_scale


def test_price_scale_multiplies_every_travel_price(toy, tmp_path):
    folder = prices_folder(
        tmp_path,
        fares="BAY,DES,,260,100,x\n",
        gas="TOY,5.00,x,y\n",
        access="island,500,ferry\n",
        lodging="desert,,150,70,g\n",
    )
    hubs = hubs_of(toy)
    desert = next(n for n, h in enumerate(hubs) if h.id == "desert")
    for modes in (["plane"], ["car"]):
        one, _ = legs_for(toy, folder, modes=modes)
        dearer, _ = legs_for(toy, folder, modes=modes, price_scale=1.25)
        finite = numpy.isfinite(one.money)
        assert numpy.allclose(dearer.money[finite], 1.25 * one.money[finite])
        assert (dearer.days == one.days).all()  # prices, not times
    plain = problem_for(toy, folder)
    scaled = problem_for(toy, folder, price_scale=0.8)
    assert scaled.away_per_night == pytest.approx(0.8 * plain.away_per_night)
    assert scaled.rental_per_day == pytest.approx(0.8 * plain.rental_per_day)
    island = scaled.hubs.index(next(h for h in scaled.hubs if h.id == "island"))
    assert plain.access_costs[island] == 500 and scaled.access_costs[island] == pytest.approx(400)
    assert scaled.night_extra[desert] == pytest.approx(0.8 * (150 + 70) - 0.8 * (90 + 35))


# A plan's money


def stay_cost(problem, hub_id, days=1, week=10):  # the toy hubs have one outing a week: a longer stay would be idle
    hub = next(n for n, h in enumerate(problem.hubs) if h.id == hub_id)
    state = state_on_january_1(problem)
    route = problem.evaluate({week: Stay(hub, days, 0)}, state)
    return route, hub


def test_lodging_and_access_enter_the_exact_evaluation(toy, tmp_path):
    folder = prices_folder(tmp_path, airports=None, lodging="desert,,150,70,g\n", access="island,750,ferry\n")
    plain = problem_for(toy, prices_folder(tmp_path / "bare", airports=None))  # price tables, none for lodging
    priced = problem_for(toy, folder)
    plain_route, desert = stay_cost(plain, "desert")
    priced_route, _ = stay_cost(priced, "desert")
    assert plain_route.feasible and priced_route.feasible
    stay_days = len(priced_route.stays[0]["dates"])
    assert stay_days == 1
    assert priced_route.money - plain_route.money == pytest.approx(stay_days * ((150 + 70) - (90 + 35)))
    # a stay at the hub the home is in is "at home": no lodging, so the table's price for it is not charged
    folder_home = prices_folder(tmp_path / "home", airports=None, lodging="bay,,300,100,g\n")
    home_plain, _ = stay_cost(plain, "bay")
    home_priced, _ = stay_cost(problem_for(toy, folder_home), "bay")
    assert home_priced.money == pytest.approx(home_plain.money)
    # access: the table replaces the catalog's number (0 for the toy island), once, on arriving
    plain_island, _ = stay_cost(plain, "island")
    priced_island, _ = stay_cost(priced, "island")
    assert priced_island.money - plain_island.money == pytest.approx(750)
    # the styles multiply the tables' lodging and meals
    styled = problem_for(toy, folder, lodging_style=0.5, food_style=2.0)
    styled_route, _ = stay_cost(styled, "desert")
    assert styled_route.money - plain_route.money == pytest.approx(stay_days * ((150 * 0.5 + 70 * 2.0) - (90 + 35)))


def test_the_greedy_scoring_charges_what_the_exact_evaluation_does(toy, tmp_path):
    """a stay the planner adds is within its budget in the exact evaluation, with dear lodging and a tight budget"""
    folder = prices_folder(
        tmp_path,
        airports=None,
        lodging="desert,,400,100,g\ngulf,,400,100,g\nnorth,,400,100,g\n",
        access="island,900,ferry\n",
    )
    problem = problem_for(toy, folder, annual_budget_dollars=6000, max_days_away=40)
    plan, route = problem.plan_season(state_on_january_1(problem))
    again = problem.evaluate(plan, state_on_january_1(problem))
    assert (
        route.feasible and again.feasible and again.money == pytest.approx(route.money) and route.money <= 6000 + 1e-6
    )
    cheap = problem_for(toy, None, annual_budget_dollars=6000, max_days_away=40)
    cheap_plan, cheap_route = cheap.plan_season(state_on_january_1(cheap))
    assert route.value <= cheap_route.value + 1e-6  # dearer nights find no more species


# Nothing changes without a "prices" setting


def test_without_prices_the_legs_and_nights_use_the_profiles_formulas(toy):
    legs, profile = legs_for(toy, None, modes=["car", "plane"])
    assert profile.prices is None and legs.prices is None
    hubs = hubs_of(toy)
    plane = CONTINENTAL_MODES["plane"]
    desert = next(n for n, h in enumerate(hubs) if h.id == "desert")
    km = distance_km(profile.home_latitude, profile.home_longitude, hubs[desert].latitude, hubs[desert].longitude)
    only_plane, _ = legs_for(toy, None, modes=["plane"])
    assert only_plane.money[only_plane.home, desert] == pytest.approx(plane["base_fare"] + plane["fare_per_km"] * km)
    assert not hasattr(only_plane, "transfer_km")
    plain = problem_for(toy)
    assert plain.prices is None and plain.night_extra.sum() == 0
    assert plain.away_per_night == plain.profile.lodging_per_night + plain.profile.food_per_day


# The real default tables


def test_the_default_tables_cover_the_catalog():
    prices = Prices.load(DEFAULT_PRICES_FOLDER)
    hubs = load_hub_catalog(DEFAULT_CATALOG)
    airports = set(hub.airport for hub in hubs)
    assert airports <= set(prices.airports), sorted(airports - set(prices.airports))
    for hub in hubs:  # a typing mistake would put an airport far from its hub
        km = distance_km(hub.latitude, hub.longitude, *prices.airport(hub.airport))
        assert km < 350, (hub.id, hub.airport, km)  # the farthest: Big Bend National Park from Midland (MAF), 336 km
    assert prices.gas_price("US-CA") > prices.gas_price("US-TX")
    assert all(prices.gas_price(hub.region) is not None for hub in hubs)  # every hub's region has its own price
    assert all(prices.fare(a.airport, b.airport) is not None for a in hubs for b in hubs if a.airport != b.airport)
    assert prices.rental("ANC", 7, "US") > 2 * prices.rental("ANC", 1, "US")  # Anchorage: dear in summer only
    assert prices.rental("JAC", 7, "US") == prices.rental("US", 7)  # not in the surveys: the US mean


def test_the_catalogs_legs_build_with_the_default_tables():
    hubs = load_hub_catalog(DEFAULT_CATALOG)
    plain = ContinentalLegs(hubs, load_big_year_profile(values={"modes": ["plane"]}), None, None)
    profile = load_big_year_profile(values={"modes": ["plane"], "prices": "default", "home_airport": "SFO"})
    priced = ContinentalLegs(hubs, profile, None, load_prices("default"))
    number = {hub.id: n for n, hub in enumerate(hubs)}
    assert priced.airport_codes[priced.home] == "SFO"
    for a, b in [("ak-anchorage", "ak-kenai"), ("az-phoenix", "az-organ-pipe")]:
        assert not priced.reachable[number[a], number[b]] and plain.reachable[number[a], number[b]]  # one airport
    # Key West and the Dry Tortugas share an airport too, but the boat goes between them
    key_west, tortugas = number["fl-key-west"], number["fl-dry-tortugas"]
    assert priced.mode_name(key_west, tortugas) == "boat" and plain.mode_name(key_west, tortugas) == "boat"
    # Seward is far from Anchorage's airport: the drive is counted (and a flight from home to Seward costs more than to Anchorage)
    assert priced.transfer_km[number["ak-kenai"]] > 100 and priced.transfer_km[number["ak-anchorage"]] < 30
    assert priced.hours[priced.home, number["ak-kenai"]] > priced.hours[priced.home, number["ak-anchorage"]] + 1.5
    others = [n for hub_id, n in number.items() if hub_id != "ca-bay-area"]  # the home's own hub shares its airport
    assert numpy.isfinite(priced.money[priced.home][others]).all() and (priced.money[priced.home][others] > 0).all()
    assert not priced.reachable[priced.home, number["ca-bay-area"]]
    assert priced.transfer_km[number["ab-canmore"]] > 100  # Canmore from Calgary's airport


def test_the_dry_tortugas_are_reached_by_boat_from_key_west():
    """The Dry Tortugas are reached by boat from Key West: no fare and no gas (the ferry is the access cost), about 2.25 h.

    From anywhere else the leg is the leg to Key West plus the boat, never a flight and a drive over water.
    """
    hubs = load_hub_catalog(DEFAULT_CATALOG)
    number = {hub.id: n for n, hub in enumerate(hubs)}
    key_west, tortugas, everglades = number["fl-key-west"], number["fl-dry-tortugas"], number["fl-everglades"]
    for values in [
        {"modes": ["car", "plane"]},
        {"modes": ["plane"]},
        {"modes": ["car"]},
        {"modes": ["bike"], "local_mode": "bike"},
        {"modes": ["car", "plane"], "prices": "default"},
    ]:
        profile = load_big_year_profile(values=values)
        legs = ContinentalLegs(hubs, profile, None, load_prices(profile.prices))
        for a, b in [(key_west, tortugas), (tortugas, key_west)]:
            assert legs.reachable[a, b] and legs.mode_name(a, b) == "boat", values
            assert legs.hours[a, b] == pytest.approx(2.25) and legs.money[a, b] == 0.0 and not legs.ground[a, b]
            assert legs.boat_leg(a, b) is None
        for situation, choice in legs.choices.items():  # whatever the car
            assert choice.reachable[key_west, tortugas] and choice.money[key_west, tortugas] == 0.0, situation
        # from the Everglades: the leg to Key West, then the boat
        assert legs.mode_name(everglades, tortugas) == legs.mode_name(everglades, key_west)
        assert legs.money[everglades, tortugas] == pytest.approx(legs.money[everglades, key_west])
        assert legs.hours[everglades, tortugas] == pytest.approx(legs.hours[everglades, key_west] + 2.25)
        assert legs.boat_leg(everglades, tortugas) == key_west and legs.boat_leg(tortugas, legs.home) == key_west
        assert legs.money[legs.home, tortugas] == pytest.approx(legs.money[legs.home, key_west])
    priced = ContinentalLegs(
        hubs, load_big_year_profile(values={"modes": ["plane"], "prices": "default"}), None, load_prices("default")
    )
    assert priced.transfer_km[tortugas] == 0.0  # no drive over the water from EYW
    assert priced.mode_name(priced.home, tortugas) == "plane"  # fly to Key West, then the boat


def test_the_car_ferry_islands():
    """Vancouver Island and the San Juans are reached from their gateway by car ferry, the fare as the access cost.

    Two islands of one gateway go back through it (two sailings, an overstatement).
    """
    hubs = load_hub_catalog(DEFAULT_CATALOG)
    number = {hub.id: n for n, hub in enumerate(hubs)}
    vancouver, victoria, courtenay = number["bc-vancouver"], number["bc-victoria"], number["bc-courtenay"]
    assert hubs[victoria].boat_from == "bc-vancouver" and hubs[courtenay].boat_from == "bc-vancouver"
    assert hubs[number["wa-san-juan"]].boat_from == "wa-skagit"
    prices = load_prices("default")
    assert prices.access_cost("bc-victoria") > 100 and prices.access_cost("wa-san-juan") > 50
    legs = ContinentalLegs(hubs, load_big_year_profile(values={"modes": ["car"]}), None, None)
    assert legs.mode_name(vancouver, victoria) == "boat" and legs.hours[vancouver, victoria] == pytest.approx(3.0)
    assert legs.same_car_place(vancouver, victoria)  # the car comes on the ferry
    assert legs.mode_name(victoria, courtenay) == "boat"
    assert legs.hours[victoria, courtenay] == pytest.approx(6.0)  # back through Vancouver
    seattle = number["wa-seattle"]
    assert legs.boat_leg(seattle, victoria) == vancouver
    assert legs.hours[seattle, victoria] == pytest.approx(legs.hours[seattle, vancouver] + 3.0)


# What the screen says


def test_the_footer_says_estimates_when_price_tables_are_used(toy, tmp_path, capsys):
    from bigbird.continental import recommend

    situation = str(tmp_path / "situation.json")
    json.dump({"date": "2026-04-10", "species_seen": []}, open(situation, "w"))
    folder = prices_folder(tmp_path, airports=None, lodging="desert,,150,70,g\n")
    for setting, expected, absent in [
        ({}, "assumed rates", "estimates"),
        ({"prices": folder}, "estimates", "assumed rates"),
    ]:
        profile = str(tmp_path / "profile.json")
        json.dump(dict({"annual_budget_dollars": 4000}, **setting), open(profile, "w"))
        assert recommend.main(["season", "--model", toy, "--profile", profile, "--situation", situation]) == 0
        printed = capsys.readouterr().out
        assert expected in printed and absent not in printed
    assert recommend.main(["season", "--model", toy, "--profile", profile, "--situation", situation, "--json"]) == 0
    assert "estimated_costs" in json.loads(capsys.readouterr().out)["notes"]
