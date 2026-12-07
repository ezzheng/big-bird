"""Homes outside the Bay Area, on the toy continent (bigbird/tests/toy_continent.py) with a toy area round North.

Covers the estimated drive as a road-time matrix (bigbird/estimated_travel.py), an area's tables made from the
continental model's hub tables (bigbird/area_tables.py), and a home in an area chosen by data on the website
(bigbird/website/home_areas.py): its week near home planned from those tables, its year with that area's hubs as home.
"""

import json
import os
import re

import numpy
import pytest

from bigbird import estimated_travel, wording
from bigbird.area_tables import (
    build_area_tables,
    ensure_area_tables,
    ensure_home_travel,
    home_travel_folder,
    taxonomic_order,
)
from bigbird.inputs import distance_km, home_location_id, load_tables, load_travel_matrix, read_json
from bigbird.screens.plan import footer_notes
from bigbird.tests.test_website import page_text, setup_form
from bigbird.tests.test_year_with_trips import site
from bigbird.tests.toy_continent import save_toy_continent
from bigbird.website import home_areas, year_plan
from bigbird.website.my_setup import read_saved, write_saved

NORTH = (46.79, -92.10)  # the toy North hub's base
HOME = (46.80, -92.08)  # a home a couple of km from it
TOY_AREA = {"id": "toy-north", "name": "the Toy North", "how": "hubs", "centre": NORTH, "hubs": ["north"]}


@pytest.fixture(scope="module")
def continent(tmp_path_factory):
    return save_toy_continent(str(tmp_path_factory.mktemp("continent") / "toy"))


# the toy area among the supported ones, and the folders put back after the test
@pytest.fixture
def toy_area(monkeypatch):
    monkeypatch.setattr(home_areas, "AREAS", home_areas.AREAS + [TOY_AREA])
    monkeypatch.setattr(home_areas, "FOLDERS", dict(home_areas.FOLDERS))
    return TOY_AREA


def test_the_estimated_drive_is_written_as_a_road_time_matrix(tmp_path):
    """Straight-line km x 1.3372 at 68.17 km/h, both ways, written as a road-time download, marked estimated."""
    ids, latitudes, longitudes = ["A", "B", "C"], [47.60, 47.70, 47.25], [-122.33, -122.30, -122.44]
    matrix = estimated_travel.estimated_matrix(ids, latitudes, longitudes)
    km = distance_km(47.60, -122.33, 47.70, -122.30)
    assert matrix.kilometers[0, 1] == pytest.approx(km * 1.3372, rel=1e-3)
    assert matrix.seconds[0, 1] == pytest.approx(km * 1.3372 / 68.17 * 3600, rel=1e-3)
    assert numpy.allclose(matrix.seconds, matrix.seconds.T) and numpy.all(numpy.diag(matrix.seconds) == 0)
    hotspots = [{"locality_id": i, "latitude": a, "longitude": b} for i, a, b in zip(ids, latitudes, longitudes)]
    folder = estimated_travel.write_home_matrix(str(tmp_path / "travel"), hotspots, (47.61, -122.32))
    read = load_travel_matrix(folder, "driving-car")
    assert read.location_ids == ids + [home_location_id(47.61, -122.32)]
    assert estimated_travel.is_estimate(folder) and not estimated_travel.is_estimate(str(tmp_path / "nothing"))
    when = os.path.getmtime(os.path.join(folder, "driving-car.npz"))
    estimated_travel.write_home_matrix(folder, hotspots, (47.61, -122.32))
    assert os.path.getmtime(os.path.join(folder, "driving-car.npz")) == when


def test_an_areas_tables_are_made_from_its_hubs(tmp_path, continent):
    """The busiest hotspots over the area's hubs; a species rare at one of its hubs is found there only by alert."""
    bay = build_area_tables(continent, {"id": "toy-bay", "hubs": ["bay"]}, str(tmp_path / "bay"), hotspot_limit=3)
    tables = load_tables(bay)
    assert tables.number_of_hotspots() == 3 and all(
        hotspot["locality_id"].startswith("BAY-") for hotspot in tables.hotspots
    )
    alerts = read_json(os.path.join(bay, "alerts.json"))
    rare = {species["common_name"]: species["arrivals_per_year"] for species in alerts["rare_species"]}
    assert rare == {"Gulf stray": 2.0}  # Mega vagrant never arrives at Bay
    assert "Gulf stray" in tables.species_names()  # in the pickers, with no chance of its own
    assert tables.probabilities[:, :, tables.species_names().index("Gulf stray")].max() == 0
    assert set(alerts["hotspot_weights"]) == set(tables.locality_ids())
    both = load_tables(build_area_tables(continent, {"id": "toy-two", "hubs": ["bay", "gulf"]}, str(tmp_path / "two")))
    assert both.number_of_hotspots() == 8
    gulf = [number for number, hotspot in enumerate(both.hotspots) if hotspot["locality_id"].startswith("GULF-")]
    stray = both.species_names().index("Gulf stray")
    assert both.probabilities[gulf, :, stray].max() > 0.4  # regular at Gulf (with the visit and the discount)
    assert "Gulf stray" not in [
        species["common_name"]
        for species in read_json(os.path.join(str(tmp_path / "two"), "alerts.json"))["rare_species"]
    ]
    # eBird's order by genus (bigbird/website/families.csv): a family stays together in the pickers
    order = taxonomic_order(
        ["Northern Cardinal", "Snow Goose", "Black-bellied Whistling-Duck", "Ruffed Grouse"],
        {
            "Northern Cardinal": "Cardinalis cardinalis",
            "Snow Goose": "Anser caerulescens",
            "Black-bellied Whistling-Duck": "Dendrocygna autumnalis",
            "Ruffed Grouse": "Bonasa umbellus",
        },
    )
    assert order == ["Black-bellied Whistling-Duck", "Snow Goose", "Ruffed Grouse", "Northern Cardinal"]


def test_an_areas_tables_are_made_once_and_each_home_gets_its_matrix(tmp_path, continent):
    """The tables are reused until the hub tables change, and each home gets one estimated matrix."""
    folder = ensure_area_tables(continent, TOY_AREA, str(tmp_path))
    when = os.path.getmtime(os.path.join(folder, "metadata.json"))
    assert ensure_area_tables(continent, TOY_AREA, str(tmp_path)) == folder
    assert os.path.getmtime(os.path.join(folder, "metadata.json")) == when
    travel = ensure_home_travel(folder, HOME)
    assert travel == home_travel_folder(folder, HOME) and estimated_travel.is_estimate(travel)
    assert load_travel_matrix(travel, "driving-car").location_ids[-1] == home_location_id(*HOME)
    metadata = read_json(os.path.join(folder, "metadata.json"))
    metadata["sources"] = ["older tables"]
    with open(os.path.join(folder, "metadata.json"), "w") as f:
        json.dump(metadata, f)
    ensure_area_tables(continent, TOY_AREA, str(tmp_path))
    assert read_json(os.path.join(folder, "metadata.json"))["sources"] != ["older tables"]
    assert not os.path.exists(travel)  # the old tables' homes went with them


def test_a_home_is_in_an_area_chosen_by_data_only_with_its_hub_tables(tmp_path, continent, toy_area):
    """A home within 90 estimated minutes of the area's main city, with a year model that holds its hub tables."""
    home_areas.FOLDERS.update(continental=continent, areas=str(tmp_path))
    assert home_areas.hubs_area_of(HOME)["id"] == "toy-north"
    assert home_areas.hubs_area_of((47.9, -92.1)) is None  # 2 h away by the estimate
    assert home_areas.hubs_area_of((37.43, -122.17)) is None  # the Bay Area is planned from its own tables
    assert home_areas.travel_folder_of(HOME).startswith(str(tmp_path))
    home_areas.FOLDERS.update(continental=None)
    assert home_areas.hubs_area_of(HOME) is None and home_areas.travel_folder_of(HOME) is None
    home_areas.FOLDERS.update(continental=str(tmp_path / "no model"))
    assert home_areas.hubs_area_of(HOME) is None


def test_about_says_which_lines_are_the_bay_areas_for_a_home_elsewhere(tmp_path, continent, toy_area, monkeypatch):
    """For a home elsewhere, About says which measurements are the Bay Area's; for a Bay Area home it is unchanged."""
    from bigbird.website import setup_page

    monkeypatch.setattr(setup_page, "begin_home_road_times", lambda *arguments: None)
    client, app = site(tmp_path, continent)
    home_areas.FOLDERS.update(areas=str(tmp_path / "areas"))
    bay = page_text(client.get("/about"))
    assert "In the Bay Area it leaves out Spotted Owl." in bay and "a plan from the Bay Area expects about 695" in bay
    for internal in ["in development", "pass rule", "We have not tested three or more outings"]:
        assert internal not in bay
    assert "Big Bird plans up to 3 outings a week." in bay
    saved = read_saved(app.config["SETUP"])
    saved["situation"].pop("alerts", None)
    write_saved(app.config["SETUP"], saved)
    client.post(
        "/setup", data=setup_form(home_latitude=str(HOME[0]), home_longitude=str(HOME[1]), where_you_bird="home")
    )
    north = page_text(client.get("/about"))
    assert (
        "In the Bay Area, where we checked, it leaves out Spotted Owl. We have not checked the Toy North yet." in north
    )
    assert "a plan from the Bay Area, where we measured it, expects about 695" in north
    assert "In the Bay Area it leaves out Spotted Owl." not in north
    for elsewhere in [None, "the Toy North", ""]:
        for heading, paragraphs in wording.leaves_out_sections(elsewhere):
            assert 2 <= sum(len(re.findall(r"[.?](?:\s|$)", text)) for text in paragraphs) <= 4, heading


def test_a_home_in_an_area_chosen_by_data_is_planned_near_home_and_on_trips(tmp_path, continent, toy_area, monkeypatch):
    """My Setup says drives are estimated, the week uses the area's tables, and a stay at North is home, not a trip."""
    from bigbird.website import setup_page

    asked = []
    monkeypatch.setattr(setup_page, "begin_home_road_times", lambda *arguments: asked.append(arguments))
    client, app = site(tmp_path, continent)
    home_areas.FOLDERS.update(areas=str(tmp_path / "areas"))
    saved = read_saved(app.config["SETUP"])
    saved["situation"].pop("alerts", None)  # the toy setup's alerts are at Bay Area hotspots
    write_saved(app.config["SETUP"], saved)
    response = client.post(
        "/setup", data=setup_form(home_latitude=str(HOME[0]), home_longitude=str(HOME[1]), where_you_bird="home")
    )
    assert response.status_code == 302 and asked == []
    setup = page_text(client.get("/setup"))
    assert wording.home_area_line(True, "the Toy North", estimated=True) in setup
    assert "the Toy North" in setup  # named from the one list
    assert year_plan.trips_offer(app, HOME) == dict(year_plan.trips_offer(app, HOME), reason=None, area=["north"])
    year = page_text(client.get("/year?plan=1"))
    assert "Toy North spot" in year and "Toy Bay spot" not in year
    assert wording.home_outside_line(home_areas.area_names()) not in year
    assert os.path.exists(os.path.join(str(tmp_path / "areas"), "toy-north", "hotspots.csv"))
    saved = read_saved(app.config["SETUP"])
    from bigbird.website.common import plan_or_wait

    with app.test_request_context("/year?plan=1"):
        (info, plan), page = plan_or_wait(app, saved, "year")
    assert page is None and info["problem"].number_of_trips > 0
    assert all(trip.estimated for trip in info["problem"].trips)
    assert "road_times" not in footer_notes(info["problem"])  # no road-time service credited
    # trips: the year plan with the area's hubs as home
    client.post(
        "/setup",
        data=setup_form(
            home_latitude=str(HOME[0]),
            home_longitude=str(HOME[1]),
            where_you_bird="trips",
            trip_regions_mode="all",
            trip_modes=["car", "plane"],
        ),
    )
    client.get("/year?plan=1")
    app.config["YEAR_PLANNER"].wait(120)
    season = read_saved(app.config["SETUP"])["year_plan"]["season"]
    assert "stays" in season and "error" not in season
    for stay in season["stays"]:
        assert stay["at_home"] == (stay["hub"] == "north")
