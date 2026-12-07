"""The demo with trips (bigbird/website/demo.py) and the site's --setup option, on the toy world and continent.

A moment's setup is a fresh copy of the template with its year plan already in it, made once and then reused, so the
site opens on a plan it will not make again. Nothing touches data/my_setup.json.
"""

import datetime
import hashlib
import json
import os

import pytest

from bigbird.tests import toy_world
from bigbird.tests.toy_continent import save_toy_continent
from bigbird.website import demo, year_plan
from bigbird.website.app import create_app
from bigbird.website.my_setup import MY_SETUP_FILE, read_saved

PROJECT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture(scope="module")
def worlds(tmp_path_factory):
    folder = tmp_path_factory.mktemp("demo")
    return toy_world.save_toy_world(str(folder / "toy")), save_toy_continent(str(folder / "continent"))


def test_the_demo_template_is_the_demo_birder_with_trips_and_no_personal_data():
    with open(demo.TEMPLATE) as f:
        template = json.load(f)
    with open(os.path.join(PROJECT, "bigbird", "demo", "profile.json")) as f:
        birder = json.load(f)
    assert (template["profile"]["home_latitude"], template["profile"]["home_longitude"]) == (
        birder["home_latitude"],
        birder["home_longitude"],
    )  # the committed demo birder's home, no one else's
    assert template["where_you_bird"] == "trips" and set(template["trips"]["modes"]) == {"car", "plane"}
    assert template["situation"]["species_seen"] == [] and template["trip_log"] == [] and template["expenses"] == []
    assert template["year_plan"] is None and template["today"] is None
    for moment in demo.MOMENTS.values():
        assert moment["plan_day"] <= moment["day"]


def test_the_second_template_is_a_public_home_in_the_seattle_area():
    """The "seattle" moment's template: the demo birder at a downtown plaza, nothing booked or seen, no plan."""
    from bigbird.website import home_areas

    with open(demo.SEATTLE_TEMPLATE) as f:
        seattle = json.load(f)
    with open(demo.TEMPLATE) as f:
        first = json.load(f)
    home = (seattle["profile"]["home_latitude"], seattle["profile"]["home_longitude"])
    assert home == (47.6112, -122.3371)
    area = next(area for area in home_areas.AREAS + home_areas.COMING if area["id"] == "seattle")
    assert home_areas.estimated_drive_hours(home, area["centre"]) <= home_areas.INSIDE_HOURS
    assert {key: value for key, value in seattle["profile"].items() if not key.startswith("home_")} == {
        key: value for key, value in first["profile"].items() if not key.startswith("home_")
    }
    assert seattle["trips"] == {key: value for key, value in first["trips"].items() if key not in ("kept", "skipped")}
    assert (
        seattle["situation"] == {"species_seen": [], "alerts": []}
        and seattle["trip_log"] == []
        and seattle["expenses"] == []
    )
    assert seattle["year_plan"] is None and seattle["today"] is None and "demo_year_lists" not in seattle
    assert demo.MOMENTS["seattle"]["template"] == demo.SEATTLE_TEMPLATE


def test_a_moment_opens_on_its_plan_made_once(tmp_path, worlds):
    tables, continent = worlds
    my_setup = os.path.join(PROJECT, MY_SETUP_FILE)
    before = hashlib.sha256(open(my_setup, "rb").read()).hexdigest() if os.path.exists(my_setup) else None
    with open(demo.TEMPLATE, "rb") as f:
        template = f.read()
    folder = str(tmp_path / "scratch")
    setup, made = demo.prepare(
        "january", folder=folder, model_folder=continent, tables_folder=tables, log=lambda text: None
    )
    assert made and setup == demo.scratch_setup("january", folder)
    saved = read_saved(setup)
    assert saved["year_plan"]["made"].startswith(demo.MOMENTS["january"]["plan_day"])
    # the site on the moment's day computes the same inputs key, so it shows this plan and does not plan again
    day = datetime.date.fromisoformat(demo.MOMENTS["january"]["day"])
    app = create_app(
        tables, setup, now=lambda: datetime.datetime.combine(day, datetime.time(10, 0)), continental=continent
    )
    offer = year_plan.trips_offer(app, (saved["profile"]["home_latitude"], saved["profile"]["home_longitude"]))
    values, situation = year_plan.continental_inputs(saved, day, offer["area"])
    assert year_plan.inputs_key(values, situation, year_plan.kept_stays(saved, day)) == saved["year_plan"]["inputs"]
    assert values["selection_discount"] is True  # the demo's plans are the site's, with the selection discount
    body = app.test_client().get("/year?plan=1").get_data(as_text=True)
    assert (
        "new birds expected by Dec 31" in body
        and app.config["YEAR_PLANNER"].status(saved["year_plan"]["inputs"]) == "idle"
    )
    # a second run starts again from the template and reuses the plan
    with open(setup, "w") as f:
        f.write("{}")
    setup, made = demo.prepare(
        "january", folder=folder, model_folder=continent, tables_folder=tables, log=lambda text: None
    )
    assert not made and read_saved(setup)["year_plan"] == saved["year_plan"]
    # an older plan format is made again
    cache = demo.plan_cache("january", folder)
    kept = json.load(open(cache))
    kept["format"] = demo.PLAN_FORMAT - 1
    json.dump(kept, open(cache, "w"))
    assert demo.prepare("january", folder=folder, model_folder=continent, tables_folder=tables, log=lambda text: None)[
        1
    ]
    with open(demo.TEMPLATE, "rb") as f:
        assert f.read() == template
    if before is not None:
        assert hashlib.sha256(open(my_setup, "rb").read()).hexdigest() == before


def test_the_site_takes_a_setup_file(monkeypatch):
    from bigbird.website import app as app_module

    calls = []
    monkeypatch.setattr(app_module, "serve", lambda *arguments: calls.append(arguments))
    app_module.main(["--setup", "data/demo/january_setup.json", "--date", "2027-01-05", "--port", "8009"])
    app_module.main([])
    assert calls == [
        ("data/demo/january_setup.json", datetime.date(2027, 1, 5), 8009, False),
        (MY_SETUP_FILE, None, app_module.DEFAULT_PORT, False),
    ]
