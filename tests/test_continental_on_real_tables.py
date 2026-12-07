"""The continental planner on real eBird tables of Hawaii, Arizona, Alaska and California.

Skipped unless the model folder exists (data/continental/aba_2016_2025, else hi_az_ak_ca, or the folder in
BIGBIRD_REAL_MODEL). It checks that every hub of the four states has sane tables; that the tables show what any birder
knows about five species (names as in the October 2026 taxonomy); that the continental Bay Area hub agrees with the Bay
Area tables where they share hotspots and species; that real plans keep every rule (from home the nearby California
hubs are driven and the islands flown, a weekend birder keeps to driving range and weekends); each stay's legs; and the
season screen. The species checks use thresholds far from where the birds are (30% of a summer's checklists against
1% in winter), so a failure means the tables are wrong.
"""

import datetime
import difflib
import json
import os
import time

import numpy
import pytest

from bigbird.continental.hubs import OWN_CAR, load_hub_catalog
from bigbird.continental.model import ContinentalModel, has_tables, hub_folder
from bigbird.continental.planner import COST_CATEGORIES, ContinentalProblem, state_on_january_1
from bigbird.continental.profile import AWAY, BIRD, load_big_year_profile
from bigbird.inputs import load_tables
from bigbird.situation import DEFAULT_TABLES
from bigbird.tests.conftest import PROJECT_FOLDER

MODEL = os.environ.get("BIGBIRD_REAL_MODEL") or next(  # the tool's tables, else the earlier four-state ones
    (
        folder
        for folder in [
            os.path.join(PROJECT_FOLDER, "data", "continental", name) for name in ("aba_2016_2025", "hi_az_ak_ca")
        ]
        if os.path.isdir(folder)
    ),
    os.path.join(PROJECT_FOLDER, "data", "continental", "aba_2016_2025"),
)
# the Bay Area builder's tables: BIGBIRD_BAY_AREA_TABLES, else the tool's (2016-2025), else the shared ones (2016-2024)
BAY_AREA_TABLES = os.environ.get("BIGBIRD_BAY_AREA_TABLES") or next(
    (
        folder
        for folder in [
            os.path.join(PROJECT_FOLDER, DEFAULT_TABLES),
            os.path.join(PROJECT_FOLDER, "data_share", "bay_area_2016_2024"),
        ]
        if os.path.isdir(folder)
    ),
    os.path.join(PROJECT_FOLDER, DEFAULT_TABLES),
)
DEMO_PROFILE = os.path.join(PROJECT_FOLDER, "bigbird", "continental", "demo", "profile.json")
STATES = ("US-HI", "US-AZ", "US-AK", "US-CA")
HUBS = [hub.id for hub in load_hub_catalog() if hub.region in STATES]
YEAR = 2026
SUMMER = list(range(18, 36))  # about May 7 - Sep 9
WINTER = list(range(0, 9)) + list(range(46, 52))  # about Nov 19 - Mar 4
pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        not os.path.isdir(MODEL),
        reason="needs the continental tables in {} (built from the eBird Basic Dataset; README.md, Data)".format(
            os.path.relpath(MODEL, PROJECT_FOLDER)
        ),
    ),
]


@pytest.fixture(scope="module")
def tables():
    return {hub_id: load_tables(hub_folder(MODEL, hub_id)) for hub_id in HUBS if has_tables(MODEL, hub_id)}


def weekly_chance(tables, hub_id, name):
    """A species' chance at a hub each week: the best hotspot's, or 0 if the hub's tables do not have it.

    A name in no hub's tables fails with the names spelled nearest to it and those sharing a word with it, as eBird
    splits and renames species (the Arizona trogon is Coppery-tailed Trogon since the 2025 taxonomy).
    """
    names = tables[hub_id].species_names()
    if name not in names:
        everywhere = sorted(set(n for t in tables.values() for n in t.species_names()))
        if name not in everywhere:
            words = [word for word in name.replace("-", " ").split() if len(word) >= 5]
            sharing = [n for n in everywhere if any(word in n for word in words)][:8]
            pytest.fail(
                "'{}' is in no hub's tables; spelled nearest: {}; sharing a word: {}".format(
                    name, difflib.get_close_matches(name, everywhere, 5), sharing
                )
            )
        return numpy.zeros(52)
    return tables[hub_id].probabilities[:, :, names.index(name)].max(axis=0)


def hub_weekly_chance(tables, hub_id, name):
    """A species' chance at a hub each week, over its hotspots weighted by their checklists.

    This is the hub's season, which one small hotspot where the bird winters cannot decide.
    """
    weekly_chance(tables, hub_id, name)  # the same failure for a name in no hub's tables
    table = tables[hub_id]
    names = table.species_names()
    if name not in names:
        return numpy.zeros(52)
    n = table.checklist_counts
    return (table.probabilities[:, :, names.index(name)] * n).sum(axis=0) / numpy.maximum(n.sum(axis=0), 1)


def test_every_hub_of_the_four_states_has_sane_tables(tables):
    missing = [hub_id for hub_id in HUBS if hub_id not in tables]
    assert not missing, "hubs without tables: {} (see coverage.json)".format(missing)
    for hub_id, table in tables.items():
        assert table.number_of_hotspots() >= 1 and table.number_of_species() >= 50, hub_id
        assert (
            numpy.isfinite(table.probabilities).all()
            and 0 <= table.probabilities.min() <= table.probabilities.max() <= 1
        )
        assert (table.checklist_counts >= 0).all()
        hours = [hotspot["visit_hours"] for hotspot in table.hotspots if hotspot.get("visit_hours") is not None]
        assert all(0.25 - 1e-9 <= h <= 6 + 1e-9 for h in hours), hub_id  # 15 minutes to 6 hours
    print(
        "hubs {}, hotspots {}, species per hub {} to {}".format(
            len(tables),
            sum(t.number_of_hotspots() for t in tables.values()),
            min(t.number_of_species() for t in tables.values()),
            max(t.number_of_species() for t in tables.values()),
        )
    )


def test_coppery_tailed_trogon_is_a_summer_bird_of_southeast_arizona(tables):
    southeast = weekly_chance(tables, "az-southeast", "Coppery-tailed Trogon")
    hub = hub_weekly_chance(tables, "az-southeast", "Coppery-tailed Trogon")
    assert southeast[SUMMER].max() >= 0.2  # its breeding canyons
    assert hub[WINTER].max() <= hub[SUMMER].max() / 3  # the season, over the hub (a few winter at low canyons)
    assert weekly_chance(tables, "az-phoenix", "Coppery-tailed Trogon").max() < southeast.max()  # Phoenix
    print(
        "Coppery-tailed Trogon, Southeast Arizona: best hotspot summer {:.2f}, winter {:.2f}; the hub summer {:.3f}, winter {:.3f}".format(
            southeast[SUMMER].max(), southeast[WINTER].max(), hub[SUMMER].max(), hub[WINTER].max()
        )
    )


def test_hawaiian_goose_is_on_the_islands_only(tables):
    islands = [weekly_chance(tables, hub_id, "Hawaiian Goose").max() for hub_id in tables if hub_id.startswith("hi-")]
    elsewhere = {
        hub_id: weekly_chance(tables, hub_id, "Hawaiian Goose").max()
        for hub_id in tables
        if not hub_id.startswith("hi-")
    }
    assert max(islands) >= 0.3
    assert max(elsewhere.values()) <= 0.01, {
        hub: round(chance, 3) for hub, chance in elsewhere.items() if chance > 0.01
    }


def test_yellow_billed_magpie_is_in_california_only(tables):
    california = {
        hub_id: weekly_chance(tables, hub_id, "Yellow-billed Magpie").max()
        for hub_id in tables
        if hub_id.startswith("ca-")
    }
    elsewhere = [
        weekly_chance(tables, hub_id, "Yellow-billed Magpie").max() for hub_id in tables if not hub_id.startswith("ca-")
    ]
    assert max(california.values()) >= 0.3, california
    assert max(elsewhere) <= 0.01


def test_bar_tailed_godwit_is_at_nome_in_summer_only(tables):
    nome = weekly_chance(tables, "ak-nome", "Bar-tailed Godwit")
    assert nome[SUMMER].max() >= 0.3 and nome[WINTER].max() <= 0.02


def test_california_scrub_jay_is_in_the_bay_area_all_year(tables):
    bay = weekly_chance(tables, "ca-bay-area", "California Scrub-Jay")
    assert bay.min() >= 0.3, "lowest week {:.2f}".format(bay.min())


# Where the continental Bay Area hub and the Bay Area tables have the same hotspot and species, their chances over the year
# should agree. They are made by different code (other minimums, another prior) and maybe from another EBD release, so
# not exactly; a low correlation would mean one of them counts differently.
@pytest.mark.skipif(
    not os.path.isdir(BAY_AREA_TABLES),
    reason="needs the Bay Area tables in {}".format(os.path.relpath(BAY_AREA_TABLES, PROJECT_FOLDER)),
)
def test_the_bay_area_hub_agrees_with_the_bay_area_tables(tables):
    hub, bay = tables["ca-bay-area"], load_tables(BAY_AREA_TABLES)
    hub_rows = {locality: row for row, locality in enumerate(hub.locality_ids())}
    bay_rows = {locality: row for row, locality in enumerate(bay.locality_ids())}
    shared_hotspots = sorted(set(hub_rows) & set(bay_rows))
    hub_species = {name: column for column, name in enumerate(hub.species_names())}
    bay_species = {name: column for column, name in enumerate(bay.species_names())}
    shared_species = sorted(set(hub_species) & set(bay_species))
    assert len(shared_hotspots) >= 20 and len(shared_species) >= 200, (len(shared_hotspots), len(shared_species))
    a = hub.probabilities[[hub_rows[h] for h in shared_hotspots]][:, :, [hub_species[s] for s in shared_species]].mean(
        axis=1
    )
    b = bay.probabilities[[bay_rows[h] for h in shared_hotspots]][:, :, [bay_species[s] for s in shared_species]].mean(
        axis=1
    )
    keep = (a > 0.005) | (b > 0.005)  # the pairs either says the bird is there
    correlation = float(numpy.corrcoef(a[keep], b[keep])[0, 1])
    median_difference = float(numpy.median(numpy.abs(a[keep] - b[keep])))
    print(
        "shared hotspots {}, species {}; correlation {:.3f}; median |difference| {:.4f}".format(
            len(shared_hotspots), len(shared_species), correlation, median_difference
        )
    )
    assert correlation >= 0.85 and median_difference <= 0.03


@pytest.fixture(scope="module")
def demo():
    profile = load_big_year_profile(DEMO_PROFILE)
    problem = ContinentalProblem(ContinentalModel(MODEL, profile), profile, YEAR, os.path.join(MODEL, "hub_travel"))
    state = state_on_january_1(problem)
    start = time.time()
    plan, route = problem.plan_season(state)
    print(
        "the demo birder's year: {:.1f} species, ${:,.0f}, {} trips, planned in {:.0f} s".format(
            route.value, route.money, len(route.trips), time.time() - start
        )
    )
    return problem, state, plan, route


def test_the_demo_birders_year_keeps_every_rule_and_adds_up(demo):
    problem, state, plan, route = demo
    assert route.feasible and route.money <= problem.profile.annual_budget_dollars + 1e-6
    assert sum(route.money_by_category.values()) == pytest.approx(route.money)
    assert sum(sum(t["money"].values()) for t in route.trips) + sum(route.at_home.values()) == pytest.approx(
        route.money
    )
    assert set(route.money_by_category) == set(COST_CATEGORIES)
    for stay in route.stays:
        assert problem.model.packages[stay["stay"].hub] is not None
        assert all(problem.profile.day_kind(datetime.date.fromordinal(d)) == BIRD for d in stay["dates"])
    for leg in route.legs:
        assert all(problem.profile.day_kind(datetime.date.fromordinal(d)) in (BIRD, AWAY) for d in leg["dates"])
    at_home = [stay for stay in route.stays if stay["location"] == problem.home]
    assert at_home, "no stay at home: the Bay Area hub is where the demo birder lives"
    print(
        "stays at home {}, trips {}, by category {}".format(
            len(at_home), len(route.trips), {c: round(v) for c, v in route.money_by_category.items()}
        )
    )


# The legs before each stay, found by its place in the route, arrive at the stay. The demo year has short drives with no
# day of their own (Palo Alto to San Joaquin is 1.6 h), which a filter by dates would put in the wrong place.
def test_each_stays_legs_before_end_at_its_place(demo):
    problem, state, plan, route = demo
    previous = 0
    for stay in route.stays:
        arriving = route.legs[previous : stay["legs_before"]]
        if stay["arrived"]:
            assert arriving and arriving[-1]["to"] == stay["location"], stay
        else:
            assert not arriving, stay
        previous = stay["legs_before"]
    print("legs of no day of their own in the demo year: {}".format(sum(1 for leg in route.legs if not leg["dates"])))


def test_from_home_the_nearby_hubs_are_driven_and_the_islands_flown(demo):
    problem = demo[0]
    choice, home = problem.legs.choices[OWN_CAR], problem.home
    number = {hub.id: n for n, hub in enumerate(problem.hubs)}
    for hub_id in ("ca-monterey", "ca-sacramento"):
        assert choice.mode_name(home, number[hub_id]) == "car", hub_id
    for hub_id in ("hi-oahu", "ak-anchorage"):
        assert choice.mode_name(home, number[hub_id]) == "plane", hub_id


def test_a_weekend_birder_with_a_car_keeps_to_driving_range_and_weekends():
    profile = load_big_year_profile(
        values={
            "modes": ["car"],
            "local_mode": "car",
            "available_weekdays": ["sat", "sun"],
            "annual_budget_dollars": 3000,
            "prices": "default",
        }
    )
    problem = ContinentalProblem(ContinentalModel(MODEL, profile), profile, YEAR, os.path.join(MODEL, "hub_travel"))
    plan, route = problem.plan_season(state_on_january_1(problem))
    assert route.feasible and route.money <= 3000 + 1e-6 and route.stays
    regions = {problem.hubs[stay["stay"].hub].region for stay in route.stays}
    assert not regions & {"US-AK", "US-HI"}, regions  # no road to the islands, no weekend reaches Alaska
    assert not any(problem.hubs[stay["stay"].hub].fly_only for stay in route.stays)
    for leg in route.legs:
        assert leg["mode"] == "car"
        assert all(datetime.date.fromordinal(d).weekday() >= 5 for d in leg["dates"])
    print(
        "weekend birder by car: {:.1f} species, ${:,.0f}, hubs {}".format(
            route.value, route.money, sorted({problem.hubs[s["stay"].hub].id for s in route.stays})
        )
    )


def test_the_season_screen_runs_on_the_real_model(tmp_path, capsys):
    from bigbird.continental import recommend

    situation = str(tmp_path / "situation.json")
    json.dump({"date": "2026-01-01", "species_seen": [], "location": "home"}, open(situation, "w"))
    assert recommend.main(["season", "--model", MODEL, "--profile", DEMO_PROFILE, "--situation", situation]) == 0
    printed = capsys.readouterr().out
    assert "Trips (" in printed and "government lodging ceilings" in printed
