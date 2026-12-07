"""The website (bigbird/website/app.py) on the toy world, with Flask's test client.

Covers the first run, My Setup (saving, the demo birder, errors next to their fields, Import from eBird), this week's
outings, Today and its clock, Alerts, and that every page shows the --json numbers worded by bigbird/wording/ with no raw
outcome code. The real demo in a headless browser is tests/test_website_layout.py.
"""

import datetime
import io
import json
import math
import os
import re

import pytest

from bigbird import screens, wording
from bigbird.inputs import UserProfile
from bigbird.names import to_model
from bigbird.tests import toy_world
from bigbird.tests.conftest import PROJECT_FOLDER
from bigbird.website.app import create_app
from bigbird.website.my_setup import as_of, from_files, profile_and_situation, read_saved, write_saved
from bigbird.website.today_page import time_choices, today_clock

CAR_PROFILE = os.path.join(PROJECT_FOLDER, "bigbird", "tests", "profile_400.json")
NOW = datetime.datetime(2026, 9, 10, 9, 0)  # a Thursday, the first day of the planner week Sep 10-16
CODES = (
    wording.CHASE_VERDICT_CODES
    + wording.WARNING_CODES
    + wording.NOTE_CODES
    + wording.REASON_CODES
    + wording.NO_SECOND_OUTING_CODES
    + wording.MESSAGE_CODES
    + ["most_birds", "next_most_birds", "GOOD", "FAIR", "THIN"]
)
ALERTS = [
    {"species": "Mega rarity 1", "location": "Neighborhood Park", "first_reported": "2026-09-09"},
    {"species": "Mega rarity 2", "location": "Coastal Bluffs", "first_reported": "2026-09-08"},
    {
        "species": "Brand-new vagrant",
        "location_name": "Someone's yard",
        "latitude": 37.40,
        "longitude": -122.10,
        "first_reported": "2026-09-09",
    },
]
SITUATION = {"date": "2026-09-10", "species_seen": ["Common resident 1"], "alerts": ALERTS}


def toy_site(tmp_path, profile_changes=None, situation=None, saved=True, now=NOW):
    """A website on the toy world with its own saved setup from profile_400.json, or none (the first run).

    Returns:
        (test client, app).
    """
    folder = toy_world.save_toy_world(str(tmp_path / "toy"))
    with open(CAR_PROFILE) as f:
        profile = json.load(f)
    profile.update(profile_changes or {})
    profile_file, situation_file = str(tmp_path / "profile.json"), str(tmp_path / "situation.json")
    with open(profile_file, "w") as f:
        json.dump(profile, f)
    with open(situation_file, "w") as f:
        json.dump(situation if situation is not None else SITUATION, f)
    setup_file = str(tmp_path / "data" / "my_setup.json")
    if saved:
        write_saved(setup_file, from_files(profile_file, situation_file, now.date()))
    app = create_app(folder, setup_file, now=lambda: now, demo_files=(profile_file, situation_file))
    return app.test_client(), app


def plan_of(app):
    """The plan the site makes from its saved setup, as screens sees it: (situation_info, week_plan)."""
    today = app.config["NOW"]().date()
    saved = as_of(read_saved(app.config["SETUP"]), today)[0]
    profile_values, situation = profile_and_situation(saved, today)
    return screens.plan_with(app.config["TABLES"], UserProfile(profile_values), situation)


def page_text(response):
    """What a reader sees in <main>: tags removed, entities decoded, spaces collapsed."""
    body = response.get_data(as_text=True)
    main = body.split("<main>")[1].split("</main>")[0]
    main = re.sub(r"<script.*?</script>", " ", main, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", main)
    text = text.replace("&#39;", "'").replace("&amp;", "&").replace("&quot;", '"')
    return re.sub(r"\s+", " ", text)


def setup_form(**changes):
    """A My Setup form as the page sends it: car, 1 outing, 8 h, $400 left, one species."""
    form = {
        "travel_mode": "car",
        "outings_per_week": "1",
        "outing_hours_limit": "8.0",
        "hours_birding_per_visit": "1.5",
        "max_stops_per_outing": "3",
        "home_latitude": "37.43",
        "home_longitude": "-122.17",
        "money": "limit",
        "money_left": "400",
        "species_seen": ["Common resident 1"],
        "action": "save",
    }
    form.update(changes)
    return form


PROFILES = {
    "one outing, $400": {},
    "two outings, no money limit": {"outings_per_week": 2, "annual_budget_dollars": None},
    "one outing, no money limit": {"annual_budget_dollars": None},
}
URLS = [
    "/year?plan=1&open=now",
    "/next?plan=1",
    "/alerts?plan=1",
    "/alerts?plan=1&alert=Mega+rarity+1",
    "/alerts?plan=1&alert=Mega+rarity+2&day=2026-09-12",
    "/alerts?plan=1&edit=2",
    "/setup",
    "/setup?demo=1",
    "/about",
]


def test_the_first_run_shows_the_welcome_page_and_one_calm_state_everywhere(tmp_path):
    client, app = toy_site(tmp_path, saved=False)
    welcome = page_text(client.get("/"))
    assert "Set up Big Bird" in welcome and "Try it with the demo birder" in welcome
    body = client.get("/").get_data(as_text=True)
    for step, line, links in wording.welcome_steps():
        assert step in welcome and line in welcome
        for name, page_name in links:  # each step links to its page(s)
            assert '<a href="/{}">{}</a>'.format(name, page_name) in body
    for url in ["/year", "/next", "/alerts"]:
        response = client.get(url)
        assert response.status_code == 200
        assert page_text(response).strip().startswith(wording.setup_first()[0]), url  # never a demo or a broken page
    assert not os.path.exists(app.config["SETUP"])
    # the demo birder fills the form in, unsaved
    body = client.get("/setup?demo=1").get_data(as_text=True)
    assert wording.demo_loaded() in body and "keep-place dirty" in body and "Unsaved changes" in body
    assert wording.home_coordinates_hint() in body and wording.finding_location() in body
    assert wording.location_insecure() in body and 'id="use-location"' in body
    assert 'value="37.4275"' in body
    assert not os.path.exists(app.config["SETUP"])
    # the first save comes back to My Setup as every save does, with "Saved" by the button and a line naming Year
    response = client.post("/setup", data=setup_form())
    assert (
        response.status_code == 302
        and "/setup?note=setup" in response.headers["Location"]
        and "saved=1" in response.headers["Location"]
    )
    assert os.path.exists(app.config["SETUP"])
    shown = client.get(response.headers["Location"])
    assert "Your setup is saved. Year shows your plan." in page_text(shown) and "Saved" in page_text(shown)
    again = client.post("/setup", data=setup_form(outings_per_week="2"))
    assert again.headers["Location"] == response.headers["Location"]  # one place, the first save or a later one
    # "/" stays the home page; its one button is now the next thing to do, This Week
    home = client.get("/")
    body = home.get_data(as_text=True)
    assert home.status_code == 200 and "Try it with the demo birder" not in body
    assert (
        '<a class="btn" href="/year">Open Year</a>' in body
        and body.split("<main>")[1].split("</main>")[0].count('class="btn"') == 1
    )
    assert 'class="wordmark" href="/"' in body


def test_a_new_setup_needs_a_home(tmp_path):
    client, app = toy_site(tmp_path, saved=False)
    body = client.post("/setup", data=setup_form(home_latitude="", home_longitude="")).get_data(as_text=True)
    assert wording.form_error("home") in body and "Not saved" in body and not os.path.exists(app.config["SETUP"])


def test_a_new_setup_starts_with_a_money_limit_it_shows(tmp_path):
    """A new setup's money is a limit the birder sees and can change, never No limit by default."""
    client, app = toy_site(tmp_path, saved=False)
    body = client.get("/setup").get_data(as_text=True)
    assert '<input type="radio" name="money" value="limit" checked>' in body
    assert '<input type="radio" name="money" value="none" checked>' not in body
    assert 'id="money_left" inputmode="decimal" aria-label="Dollars left" value="8000"' in body
    # the form as it comes, saved, keeps that limit
    client.post("/setup", data=setup_form(money="limit", money_left="8000"))
    assert read_saved(app.config["SETUP"])["money_left"] == 8000.0


def test_my_setup_tips_for_trips_outings_and_hours(tmp_path):
    """Shortest trip, Default outings a week and Default hours per outing each have one short i, with trips or without."""
    assert (
        wording.info("shortest_trip")[1] == "A day’s drive with no night away is not a trip, so it is never ruled out."
    )
    assert (
        "Mark busy and free" not in wording.info("default_outings")[1]
        and "calendar below" not in wording.info("default_outings")[1]
    )
    assert (
        wording.info("default_hours")[1]
        == "The longest any outing from home may take, unless you change that outing on its card."
    )
    client, app = toy_site(tmp_path)
    html = client.get("/setup").get_data(as_text=True)
    assert html.count(wording.info("default_hours")[0]) == 1 and "Can one outing be longer or shorter?" not in html


def test_my_setup_saves_and_shows_back_the_same_values(tmp_path):
    client, app = toy_site(tmp_path)
    before = read_saved(app.config["SETUP"])
    form = setup_form(
        travel_mode="bike",
        outings_per_week="2",
        outing_hours_limit="6.5",
        money="limit",
        money_left="120",
        species_seen=["Common resident 1", "Marsh resident 2"],
    )
    response = client.post("/setup", data=form)
    assert response.status_code == 302 and "saved=1" in response.headers["Location"]
    after = read_saved(app.config["SETUP"])
    assert after["profile"]["travel_mode"] == "bike" and after["profile"]["outings_per_week"] == 2
    assert after["profile"]["outing_hours_limit"] == 6.5 and after["money_left"] == 120.0
    assert after["situation"]["species_seen"] == ["Common resident 1", "Marsh resident 2"]
    assert after["situation"]["alerts"] == before["situation"]["alerts"]  # kept: they live on Alerts
    response = client.get("/setup?saved=1")
    body, text = response.get_data(as_text=True), page_text(response)
    assert "Saved" in text and "Unsaved changes" not in text and "keep-place dirty" not in body
    assert 'value="bike" checked' in body and 'value="120"' in body and 'value="6.5" selected' in body
    assert "2 species" in text
    # no money limit
    client.post("/setup", data=setup_form(money="none", money_left=""))
    assert read_saved(app.config["SETUP"])["money_left"] is None
    # the planner gets one money number: the limit and what is left
    profile_values, situation = profile_and_situation(read_saved(app.config["SETUP"]), NOW.date())
    assert profile_values["annual_budget_dollars"] is None and "budget_remaining_dollars" not in situation
    assert situation["date"] == "2026-09-10"
    client.post("/setup", data=setup_form(money_left="$75"))
    profile_values, situation = profile_and_situation(read_saved(app.config["SETUP"]), NOW.date())
    assert profile_values["annual_budget_dollars"] == 75.0 and situation["budget_remaining_dollars"] == 75.0


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"money_left": "-5"}, wording.form_error("money")),
        ({"money_left": "lots"}, wording.form_error("money")),
        ({"home_latitude": "north"}, wording.form_error("home")),
        ({"home_latitude": "nan", "home_longitude": "0"}, wording.form_error("home")),
        ({"home_latitude": "91", "home_longitude": "0"}, wording.form_error("home")),
        ({"money_left": "inf"}, wording.form_error("money")),
    ],
)
def test_my_setup_refuses_a_bad_value_next_to_its_field(tmp_path, changes, message):
    client, app = toy_site(tmp_path)
    before = read_saved(app.config["SETUP"])
    response = client.post("/setup", data=setup_form(**changes))
    body = response.get_data(as_text=True)
    assert response.status_code == 200 and message in body and "Not saved" in body
    assert 'aria-invalid="true"' in body and "Unsaved changes" in body  # the edits stay on the page, unsaved
    assert read_saved(app.config["SETUP"]) == before


def test_import_from_ebird_adds_this_years_species_and_names_the_rest(tmp_path):
    client, app = toy_site(tmp_path)
    csv_text = (
        "Submission ID,Common Name,Date\nS1,Marsh resident 2,2026-03-01\nS2,Common resident 1,2026-04-01\n"
        "S3,Not a bird,2026-05-01\nS4,Marsh resident 3,2025-05-01\n"
    )
    form = setup_form(action="import")
    form["ebird_file"] = (io.BytesIO(csv_text.encode("utf-8")), "MyEBirdData.csv")
    body = client.post("/setup", data=form, content_type="multipart/form-data").get_data(as_text=True)
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))
    assert "Added 1 species from your eBird file (2 this year in all)." in text
    # the checklist offers the year model's whole ABA list, so a name it lacks is not "of this region"
    assert "Not species Big Bird plans with: “Not a bird”. Press Save my setup to keep them." in text
    assert 'value="Marsh resident 2" checked' in body and 'value="Marsh resident 3" checked' not in body
    assert read_saved(app.config["SETUP"])["situation"]["species_seen"] == ["Common resident 1"]  # not saved yet


def test_a_saved_name_big_bird_does_not_plan_with_can_be_unticked(tmp_path):
    # a name on the saved year list that no species of the checklist matches: My Setup says so and offers it ticked
    client, app = toy_site(tmp_path)
    client.post("/setup", data=setup_form(species_seen=["Common resident 1", "Not a real bird"]))
    body = client.get("/setup").get_data(as_text=True)
    assert "Not species Big Bird plans with: “Not a real bird”. Untick it to remove it." in body
    assert '<input type="checkbox" name="species_seen" value="Not a real bird" checked>' in body
    client.post("/setup", data=setup_form(species_seen=["Common resident 1"]))
    assert read_saved(app.config["SETUP"])["situation"]["species_seen"] == ["Common resident 1"]
    assert "Not species Big Bird plans with" not in client.get("/setup").get_data(as_text=True)


def test_a_new_week_drops_the_old_weeks_settings_and_today_rolls_over(tmp_path):
    client, app = toy_site(tmp_path, {"outings_per_week": 2, "annual_budget_dollars": None})
    saved = read_saved(app.config["SETUP"])
    saved["outings"]["hours"] = {"2026-09-12": 5.0}
    saved["today"] = {
        "date": "2026-09-10",
        "at": "Bayshore Marsh",
        "done": [],
        "seen": ["Marsh resident 2"],
        "leaving": None,
        "home_by": None,
    }
    # the next day, same week: the birds seen join the year list, the hotspots become an outing done
    next_day, changed = as_of(saved, datetime.date(2026, 9, 11))
    assert changed and next_day["today"] is None
    assert "Marsh resident 2" in next_day["situation"]["species_seen"]
    assert next_day["outings"]["done"] == {"2026-09-10": ["Bayshore Marsh"]} and next_day["outings"]["hours"] == {
        "2026-09-12": 5.0
    }
    # a new planner week (Sep 17-23): the past week's hours go; its Done stays a month as the record of outings taken (a trip
    # begun that week plans around it), and the new week counts only its own days
    next_week, changed = as_of(next_day, datetime.date(2026, 9, 17))
    assert (
        changed
        and next_week["outings"]["done"] == {"2026-09-10": ["Bayshore Marsh"]}
        and next_week["outings"]["hours"] == {}
    )
    assert "done_this_week" not in profile_and_situation(next_week, datetime.date(2026, 9, 17))[1]
    assert as_of(next_week, datetime.date(2026, 10, 15))[0]["outings"]["done"] == {}
    assert "done_this_week" not in next_week["situation"]
    assert next_week["week_start"] == "2026-09-17" and "Marsh resident 2" in next_week["situation"]["species_seen"]
    assert as_of(next_week, datetime.date(2026, 9, 18)) == (next_week, False)


@pytest.mark.parametrize("name", sorted(PROFILES))
def test_every_page_renders_without_a_raw_code(tmp_path, name):
    client, app = toy_site(tmp_path, PROFILES[name])
    for url in URLS:
        response = client.get(url)
        assert response.status_code == 200, url
        text = page_text(response)
        for code in CODES:
            assert re.search(r"\b{}\b".format(re.escape(code)), text) is None, (url, code)
        assert "None" not in text.split() and "nan" not in text.split() and "situation.json" not in text, url
        # the planner's words (hub, package, a stay; bigbird/wording/vocabulary.py) never reach a page
        assert wording.internal_words(wording.visible_text(response.get_data(as_text=True))) == [], url
    assert client.get("/").status_code == 200


def test_the_week_page_shows_the_json_numbers(tmp_path):
    client, app = toy_site(tmp_path, PROFILES["two outings, no money limit"])
    text = page_text(client.get("/year?plan=1&open=now"))
    data = screens.weekend(*plan_of(app))
    assert data["kind"] == "outing" and len(data["outings"]) == 2
    assert abs(data["expected_this_week"] - sum(outing["expected_new_species"] for outing in data["outings"])) < 1e-9
    # this week's row of Year gives the week's number (the row's label, the phone's short label, then the number), and
    # Year's one number
    assert "Home · 2 outings Home {}".format(wording.about_birds(data["expected_this_week"])) in text
    assert "{} new birds expected by Dec 31".format(wording.headline_number(data["expected_by_dec31"])) in text
    assert "Today Thu Sep 10" in text
    for outing in data["outings"]:
        assert wording.day(outing["day"]) in text
        assert "New birds {}".format(wording.about_birds(outing["expected_new_species"])) in text
        assert "{} door to door".format(wording.duration(outing["hours"])) in text
        for target in outing["targets"]:
            assert "{} {}".format(target["species"], wording.pct(target["chance"])) in text
    # the alerts and where the plan has them are on Alerts
    listed = page_text(client.get("/alerts?plan=1"))
    for alert in data["alerts"]:
        assert wording.alert_in_plan(alert["verdict"]) in listed
    # each later week is a row of Year with its new birds, labelled by the planner's whole week; with this week they add up
    # to Year's one number
    year = text
    for week in data["rest_of_year"]:
        assert wording.week_label(week["week"]["first"], week["week"]["last"]) in year
    total = data["expected_this_week"] + sum(week["expected_new_species"] for week in data["rest_of_year"])
    assert abs(total - data["expected_by_dec31"]) < 0.05 * max(1.0, data["expected_by_dec31"])
    # one footer for Year with trips and with Home area only: when the plan is made again, true of both
    assert wording.year_plan_note() in year and "<dt>Where</dt>" not in year  # the mode is My Setup's, not a Year fact
    assert "About Big Bird" not in client.get("/year?open=now").get_data(
        as_text=True
    )  # About is a tab, not a footer link


def test_year_says_why_its_weeks_start_on_the_weekday_of_jan_1(tmp_path):
    # Year's weeks are the planner's, from Jan 1 (a Thursday in 2026), while My Setup's calendar runs Monday to Sunday, so one
    # line above the weeks says why
    client, _ = toy_site(tmp_path)
    body = client.get("/year?plan=1").get_data(as_text=True)
    assert '<p class="note">The year’s weeks start on Jan 1, so in 2026 they run Thursday to Wednesday.</p>' in body


def test_the_chase_card_shows_the_json_verdict_and_days(tmp_path):
    client, app = toy_site(tmp_path)
    info, plan = plan_of(app)
    for day in [None, "2026-09-12"]:
        data = screens.chase(info, plan, "Mega rarity 2", day)
        url = "/alerts?plan=1&alert=Mega+rarity+2" + ("" if day is None else "&day=" + day)
        text = page_text(client.get(url))
        card = data["cards"][0]
        headline, line = wording.chase_verdict(card["verdict"])
        assert headline in text and line in text
        for entry in card["success_by_day"][:7]:
            assert "{} {}".format(wording.pct(entry["chance"]), wording.weekday(entry["date"])) in text
        assert wording.how_rare(card["birds_per_year"]) in text and wording.reported_span(card) in text
    # a report away from a hotspot: the list shows the place as reported, the card the hotspot used
    text = page_text(client.get("/alerts?plan=1&alert=Brand-new+vagrant"))
    card = screens.chase(info, plan, "Brand-new vagrant")["cards"][0]
    assert "Someone's yard" in text
    if card.get("near") is not None:
        assert wording.near_line(card["near"]) in text


def test_one_bird_on_one_day_has_one_chance_everywhere(tmp_path):
    client, app = toy_site(tmp_path, PROFILES["two outings, no money limit"])
    info, plan = plan_of(app)
    data = screens.weekend(info, plan)
    checked = 0
    for outing in data["outings"] + data["also_good"]:
        for here in outing["alerts_here"]:
            card = screens.chase(info, plan, here["species"])["cards"][0]
            by_day = dict((entry["date"], entry["chance"]) for entry in card["success_by_day"])
            assert abs(here["chance"] - by_day[outing["day"]]) < 1e-12
            listed = [alert for alert in data["alerts"] if alert["species"] == here["species"]][0]
            if listed["day"] == outing["day"]:
                assert abs(listed["chance"] - here["chance"]) < 1e-12
            checked += 1
    assert checked > 0


def test_be_home_by_shortens_todays_outing_before_the_first_stop(tmp_path):
    """Today is planned again with the hours from Leaving at to Be home by, which are not saved as the week's hours."""
    import re

    client, app = toy_site(
        tmp_path, profile_changes={"annual_budget_dollars": None}
    )  # (on $400 no shorter one is worth it)
    text = page_text(client.get("/next?plan=1"))
    planned = re.search(r"Home at (\d+(?::\d+)? [ap]m)", text).group(1)
    hours = to_model(screens.weekend(*plan_of(app)))["outings"][0]["hours"]
    assert hours > 2.5
    home_by = datetime.datetime(2026, 9, 10, 9, 0) + datetime.timedelta(hours=math.floor((hours - 1) * 4) / 4)
    updated = client.post("/next", data={"leaving": "09:00", "home_by": home_by.strftime("%H:%M")})
    text = page_text(client.get(updated.headers["Location"]))
    # "Update today" says what it did and which limit holds
    assert "Today’s outing now fits 9 am to {}.".format(wording.clock(home_by)) in text
    text = page_text(client.get("/next?plan=1"))
    shown = re.search(r"Home at (\d+(?::\d+)? [ap]m)", text).group(1)
    when = datetime.datetime.strptime(
        shown.replace(" ", "").upper().replace("AM", " AM").replace("PM", " PM"),
        "%I:%M %p" if ":" in shown else "%I %p",
    )
    assert shown != planned and when.time() <= home_by.time()
    assert not (read_saved(app.config["SETUP"]).get("outings") or {}).get("hours")  # nothing saved but Today's times
    assert wording.home_by_too_short() not in text
    # no "Most hours for this outing"; times more than 10 h apart: the line says the longest outing holds
    assert "Most hours" not in text
    updated = client.post("/next", data={"leaving": "09:00", "home_by": "20:00"})
    text = page_text(client.get(updated.headers["Location"]))
    assert "Today’s outing now fits 9 am to 8 pm. It lasts at most 10 h, the longest outing Big Bird plans." in text


def test_year_and_alerts_show_the_outing_next_fits_to_the_clock(tmp_path):
    """After Today's times change, Year's card and the chase card show Next's outing."""
    client, app = toy_site(tmp_path, profile_changes={"annual_budget_dollars": None})
    planned = to_model(screens.weekend(*plan_of(app)))["outings"][0]
    assert planned["stops"] == ["Neighborhood Park", "Distant Point"]  # the week's outing, about 8 h
    client.post("/next", data={"leaving": "09:00", "home_by": "11:00"})
    assert (
        "Someone's yard" in page_text(client.get("/next?plan=1")).split("Can’t make it?")[0]
    )  # fitted: one stop, home by 11
    year = page_text(client.get("/year?plan=1&open=now"))
    card = year.split("This week’s outing · Today")[1].split("Can’t make it?")[0]
    assert "Someone's yard" in card and "Distant Point" not in card
    chase = page_text(client.get("/alerts?plan=1&alert=Brand-new vagrant"))
    assert "This week’s outing goes there." in chase and "Someone's yard" in chase
    listed = page_text(client.get("/alerts?plan=1"))
    assert "1 is on this week’s outings" in listed and "Mega rarity 1 Neighborhood Park Wed Sep 9 Planned" in listed


def test_the_alert_list_says_its_order_and_keeps_it(tmp_path):
    """The bird on this week's outing comes first, then the rest in the order they were added; a new alert goes last."""
    client, app = toy_site(tmp_path, situation=dict(SITUATION, alerts=ALERTS[::-1]))
    html = client.get("/alerts?plan=1").get_data(as_text=True)
    assert wording.alerts_list_note() in html and "About says why" not in html and "come first" not in html
    names = re.findall(r'<span class="cn"[^>]*>([^<]+)</span></span><span class="a-place">', html)
    assert names == ["Mega rarity 1", "Brand-new vagrant", "Mega rarity 2"], names
    client.post(
        "/alerts",
        data={
            "species": "Mega rarity 3",
            "where": "hotspot",
            "location": "Coastal Bluffs",
            "first_reported": "2026-09-09",
            "last_reported": "2026-09-09",
        },
    )
    html = client.get("/alerts?plan=1").get_data(as_text=True)
    names = re.findall(r'<span class="cn"[^>]*>([^<]+)</span></span><span class="a-place">', html)
    assert names == ["Mega rarity 1", "Brand-new vagrant", "Mega rarity 2", "Mega rarity 3"], names


def test_alerts_never_suggest_a_swap_that_does_not_fit_be_home_by(tmp_path):
    """The plan puts the alerted bird's outing on a later day because it does not fit today, and the card says so."""
    client, app = toy_site(tmp_path, PROFILES["two outings, no money limit"])
    assert "Go on Thu Sep 10 Outing 1 goes there." in page_text(client.get("/alerts?plan=1&alert=Mega rarity 1"))
    client.post("/next", data={"leaving": "09:00", "home_by": "12:00"})
    text = page_text(client.get("/alerts?plan=1&alert=Mega rarity 1"))
    assert "Swap days" not in text
    assert (
        "Go with your plan on Wed Sep 16 Chance 30%. Thu Sep 10 is 60%, but outing 2 is longer than the hours you have "
        "that day." in text
    )


def test_when_no_shorter_outing_is_worth_it_the_card_says_it_ends_after_be_home_by(tmp_path):
    """The toy birder on $400 saves the money rather than take a shorter outing, so the planned outing stays."""
    client, app = toy_site(tmp_path)
    before = page_text(client.get("/next?plan=1"))
    client.post("/next", data={"leaving": "09:00", "home_by": "12:00"})
    text = page_text(client.get("/next?plan=1"))
    assert wording.home_by_too_short() in text
    assert re.search(r"Home at [^ ]+ [ap]m", text).group(0) == re.search(r"Home at [^ ]+ [ap]m", before).group(0)


def test_today_saves_where_you_are_and_shows_the_options_with_home_at_times(tmp_path):
    client, app = toy_site(tmp_path)
    text = page_text(client.get("/next?plan=1"))
    assert wording.update_heading() in text and "Leaving at 9 am" in text  # the computer's clock, 9:00
    response = client.post(
        "/next",
        data={
            "at": "Bayshore Marsh",
            "seen": ["Marsh resident 2"],
            "leaving": "09:30",
            "home_by": "15:45",
            "action": "replan",
        },
    )
    assert response.status_code == 302
    today = read_saved(app.config["SETUP"])["today"]
    assert today == {
        "date": "2026-09-10",
        "at": "Bayshore Marsh",
        "at_point": None,
        "done": [],
        "seen": ["Marsh resident 2"],
        "leaving": "09:30",
        "home_by": "15:45",
    }
    text = page_text(client.get("/next?plan=1"))
    info, plan = plan_of(app)
    data = screens.morning(info, plan, "Bayshore Marsh", "Marsh resident 2", 6.25)
    body = client.get("/next?plan=1").get_data(as_text=True)
    assert '<option value="09:30" selected>9:30 am</option>' in body.split('name="leaving"')[1].split("</select>")[0]
    assert '<option value="15:45" selected>3:45 pm</option>' in body.split('name="home_by"')[1].split("</select>")[0]
    best = data["options"][0]
    assert "New birds {}".format(wording.about(best["expected_new_species"])) in text
    leaving = datetime.datetime(2026, 9, 10, 9, 30)
    assert "Home at {}".format(wording.clock(leaving + datetime.timedelta(hours=best["hours_until_home"]))) in text
    assert "Head home now" in text and "About 0 new birds" in text
    assert "Home at {}".format(wording.clock(leaving + datetime.timedelta(hours=data["straight_home_hours"]))) in text
    assert wording.update_heading() in text
    # clearing today's inputs
    client.post("/next", data={"action": "clear"})
    assert read_saved(app.config["SETUP"])["today"] is None


def test_moving_the_outing_off_today_drops_todays_route(tmp_path):
    """With the outing moved to another day, Today draws no route; the saved inputs apply again when it comes back."""
    client, app = toy_site(tmp_path)
    client.post(
        "/next",
        data={
            "at": "Bayshore Marsh",
            "seen": ["Marsh resident 2"],
            "leaving": "09:30",
            "home_by": "15:45",
            "action": "replan",
        },
    )
    text = page_text(client.get("/next?plan=1"))
    assert "Next from" in text and "Bayshore Marsh" in text
    assert "This plan may be out of date." in page_text(client.get("/year?plan=1&open=now"))
    # the same day saved again keeps the day-of card
    client.post("/week", data={"done_any": "no", "day": ["2026-09-10"], "action": "save"})
    assert "Next from" in page_text(client.get("/next?plan=1"))
    # the outing moves to Saturday
    client.post("/week", data={"done_any": "no", "day": ["2026-09-12"], "action": "save"})
    response = client.get("/next?plan=1")
    text, body = page_text(response), response.get_data(as_text=True)
    weekly = screens.weekend(*plan_of(app))
    assert all(outing["day"] != weekly["date"] for outing in weekly["outings"])
    coming = [outing for outing in weekly["outings"] if outing["day"] > weekly["date"]][0]
    days = (datetime.date.fromisoformat(coming["day"]) - datetime.date.fromisoformat(weekly["date"])).days
    assert " · ".join(wording.kind_outing(days)) in text and wording.day(coming["day"]) in text  # the kind tag
    assert "Next from" not in text and "Other options" not in text and "Head home now" not in text
    map_json = body.split('drawMap("map", ', 1)[1].split(", {", 1)[0]
    assert '"start"' not in map_json
    today = read_saved(app.config["SETUP"])["today"]
    assert today["at"] == "Bayshore Marsh" and today["seen"] == ["Marsh resident 2"]
    assert "This plan may be out of date." not in page_text(client.get("/year?plan=1&open=now"))
    # the outing returns to today: the saved inputs draw the route again
    client.post("/week", data={"done_any": "no", "day": ["2026-09-10"], "action": "save"})
    text = page_text(client.get("/next?plan=1"))
    assert "Next from" in text and "Bayshore Marsh" in text
    assert "This plan may be out of date." in page_text(client.get("/year?plan=1&open=now"))


def test_the_forms_that_change_the_plan_are_form_rows(tmp_path):
    """The forms that change the plan, on Next and Alerts, are form rows; a disclosure that only shows more is a link."""
    import html

    client, app = toy_site(tmp_path)
    client.post("/next", data={"at": "Bayshore Marsh", "leaving": "09:00", "home_by": "17:00", "action": "replan"})
    pages = {
        "/next?plan=1": wording.update_values(datetime.time(9, 0), datetime.time(17, 0), "Bayshore Marsh", 0),
        "/alerts": wording.add_alert_values(),
    }
    for url, values in pages.items():
        body = client.get(url).get_data(as_text=True)
        rows = re.findall(r'<details class="change"[^>]*>(.*?)</summary>', body, re.S)
        assert len(rows) == 1 and 'class="sum-chevron"' in rows[0]
        assert '<span class="sum-values">{}</span>'.format(html.escape(values, quote=False)) in rows[0], url
        for more in re.findall(r'<details class="more"[^>]*>(.*?)</summary>', body, re.S):
            assert "sum-title" not in more  # showing more stays a blue link


def test_today_from_a_place_away_from_every_hotspot(tmp_path):
    """A point within 1 km of a hotspot is that hotspot; farther, every option starts at the point.

    The first leg is the straight-line estimate (1.3 x great-circle km at the mode's speed), the rest road times. A point
    that is not numbers is not saved and the page says why.
    """
    import itertools

    from bigbird.inputs import TRAVEL_MODES, distance_km
    from bigbird.outings import OutingSetup

    client, app = toy_site(tmp_path)
    info, plan = plan_of(app)
    assert screens.morning(info, plan, "", "", 8.0, at_point=(37.4595, -122.1065))["at"] == "Bayshore Marsh"  # ~70 m
    point = (37.38, -122.05)  # over 4 km from every toy hotspot and alert place
    data = screens.morning(info, plan, "", "", 8.0, at_point=point)
    assert data["at"] is None and data["at_place"] == {"name": None, "latitude": 37.38, "longitude": -122.05}
    profile = info["problem"].profile
    speed = TRAVEL_MODES[profile.travel_mode]["speed_kmh"]
    hotspots = info["tables"].hotspots
    legs = OutingSetup(info["tables"], profile).legs
    names = [hotspot["name"] for hotspot in hotspots]

    def from_point(stop):
        return 1.3 * distance_km(point[0], point[1], hotspots[stop]["latitude"], hotspots[stop]["longitude"]) / speed

    assert data["straight_home_hours"] == pytest.approx(
        1.3 * distance_km(point[0], point[1], profile.home_latitude, profile.home_longitude) / speed
    )
    assert len(data["options"]) > 0
    for option in data["options"]:
        stops = [names.index(name) for name in option["stops"]]
        fastest = None
        for order in itertools.permutations(stops):
            hours = from_point(order[0]) + sum(legs.hours[order[k], order[k + 1]] for k in range(len(order) - 1))
            hours += legs.hours[order[-1], legs.home]
            fastest = hours if fastest is None else min(fastest, hours)
        assert option["hours_until_home"] == pytest.approx(fastest + profile.hours_birding_per_visit * len(stops))
    # the form
    client.post(
        "/next",
        data={
            "at_where": "place",
            "at_latitude": "37.38",
            "at_longitude": "-122.05",
            "leaving": "09:00",
            "home_by": "17:00",
            "action": "replan",
        },
    )
    today = read_saved(app.config["SETUP"])["today"]
    assert today["at"] is None and today["at_point"] == [37.38, -122.05]
    marked = client.get("/next?plan=1")
    assert wording.from_marked_place() in page_text(marked)
    assert wording.info("estimated")[1] in marked.get_data(as_text=True)
    for bad in ("north", "91", "nan"):
        response = client.post(
            "/next",
            data={
                "at_where": "place",
                "at_latitude": bad,
                "at_longitude": "-122.10",
                "leaving": "09:00",
                "home_by": "17:00",
                "action": "replan",
            },
        )
        assert "error=at_point" in response.headers["Location"]
        assert read_saved(app.config["SETUP"])["today"]["at_point"] == [37.38, -122.05]  # unchanged
    assert wording.form_error("at_point") in page_text(client.get("/next?plan=1&error=at_point"))


def test_today_marks_the_alerts_on_the_route(tmp_path):
    """Each option's alerted birds are the alerts at its stops, with the chase card's chance; a bird seen today leaves."""
    client, app = toy_site(tmp_path, PROFILES["one outing, no money limit"])
    client.post("/next", data={"at": "Bayshore Marsh", "leaving": "09:00", "home_by": "17:00", "action": "replan"})
    info, plan = plan_of(app)
    data = screens.morning(info, plan, "Bayshore Marsh", "", 8.0)
    at_hotspot = dict((alert["species"], alert["location"]) for alert in ALERTS if "location" in alert)
    reached = 0
    for option in data["options"]:
        found = set(alert["species"] for alert in option["alerts_here"])
        assert set(name for name in found if name in at_hotspot) == set(
            name for name, where in at_hotspot.items() if where in option["stops"]
        )
        for alert in option["alerts_here"]:
            by_day = dict(
                (entry["date"], entry["chance"])
                for entry in screens.chase(info, plan, alert["species"])["cards"][0]["success_by_day"]
            )
            assert abs(alert["chance"] - by_day["2026-09-10"]) < 1e-12
            reached += 1
    assert reached > 0  # the toy day reaches an alert
    text = page_text(client.get("/next?plan=1"))
    best = data["options"][0]["alerts_here"]
    for alert in best:
        assert wording.on_route(alert["chance"]) in text
    assert wording.today_map_caption(True) in text  # the map's caption names the pin
    every_alert = screens.weekend(info, plan)["alerts"]
    body = client.get("/next?plan=1").get_data(as_text=True)
    if len(best) < len(every_alert):  # the rest are folded under one line
        assert wording.not_on_route() in text
        folded = body.split('id="off-route"')[1].split("</details>")[0]
        assert wording.off_route_heading(len(every_alert) - len(best), len(best) > 0) in folded
        for alert in best:
            assert ">{}<".format(alert["species"]) not in folded
    if best:
        seen = data["options"][0]["alerts_here"][0]["species"]
        again = screens.morning(info, plan, "Bayshore Marsh", seen, 8.0)
        assert all(alert["species"] != seen for option in again["options"] for alert in option["alerts_here"])


def test_today_card_is_the_answer(tmp_path):
    """Today's card has the kind tag, its facts row and the note that birds seen today join the year list tomorrow."""
    client, app = toy_site(tmp_path)
    body = client.get("/next?plan=1").get_data(as_text=True)
    text = page_text(client.get("/next?plan=1"))
    kind = wording.kind_outing(0)  # the kind tag, in place of the purpose line
    assert "<b>{}</b> · {}".format(*kind) in body
    assert 'class="context"' not in body
    assert "This week’s outing" not in text and "today-times" not in body  # no date or times line
    weekly = screens.weekend(*plan_of(app))
    assert "Today Thu Sep 10 This week {}".format(wording.week_range(weekly["week_dates"])) in text  # the facts row
    assert ">Update today</button>" in body and "Re-plan</button>" not in body
    assert "join your year list in My Setup tomorrow" in text  # My Setup a link (a page name in a sentence)


def test_the_stop_numbers_match_the_map(tmp_path):
    """Two outings are numbered 1.1, 1.2, ..., 2.1 on Year's row of this week and 1, 2, ... on Today, as their map pins."""
    import html

    from bigbird.website.today_page import today_map

    client, app = toy_site(tmp_path, PROFILES["two outings, no money limit"])
    data = screens.weekend(*plan_of(app))
    assert len(data["outings"]) == 2
    body = client.get("/year?plan=1&open=now").get_data(as_text=True)
    on_cards = re.findall(r'data-stop="([^"]+)"', body)
    row_map = json.loads(html.unescape(re.search(r'week-row now[^>]*data-map="([^"]+)"', body).group(1)))
    on_map = [stop["label"] for stops in row_map["outings"] for stop in stops]
    assert on_cards == on_map and on_map[0] == "{}.1".format(data["outings"][0]["number"])
    client.post("/next", data={"at": "Bayshore Marsh", "leaving": "09:00", "home_by": "17:00", "action": "replan"})
    info, plan = plan_of(app)
    morning = screens.morning(info, plan, "Bayshore Marsh", "", 8.0)
    body = client.get("/next?plan=1").get_data(as_text=True)
    assert re.findall(r'data-stop="([^"]+)"', body) == [
        stop["label"] for stop in today_map(morning, data)["outings"][0]
    ]


def test_the_google_maps_link_is_the_round_trip(tmp_path):
    """Each outing card's Google Maps link goes from the start through the stops in order and back home, by car or bike."""
    from urllib.parse import parse_qs, urlparse

    from bigbird.website.common import google_maps_url

    home, first, second = (
        {"latitude": 37.43, "longitude": -122.17},
        {"latitude": 37.46, "longitude": -122.11},
        {"latitude": 37.5, "longitude": -122.2},
    )
    link = urlparse(google_maps_url(home, [first, second], home, "car"))
    asked = parse_qs(link.query)
    assert link.netloc == "www.google.com" and link.path == "/maps/dir/"
    assert asked == {
        "api": ["1"],
        "origin": ["37.43,-122.17"],
        "destination": ["37.43,-122.17"],
        "travelmode": ["driving"],
        "waypoints": ["37.46,-122.11|37.5,-122.2"],
    }
    assert parse_qs(urlparse(google_maps_url(first, [], home, "bike")).query)["travelmode"] == ["bicycling"]
    client, app = toy_site(tmp_path)
    data = screens.weekend(*plan_of(app))
    body = client.get("/year?plan=1&open=now").get_data(as_text=True)
    for outing in data["outings"]:
        expected = google_maps_url(data["home"], outing["places"], data["home"], data["travel_mode"]).replace(
            "&", "&amp;"
        )
        assert 'href="{}"'.format(expected) in body
    assert body.count(wording.google_maps_link()) == len(data["outings"])
    assert wording.google_maps_link() in page_text(client.get("/next?plan=1"))


def test_the_info_buttons(tmp_path):
    """Each page has its i buttons, each with its own words."""
    client, app = toy_site(tmp_path, situation={"date": "2026-09-10", "species_seen": ["Common resident 1"]})
    estimated_name, estimated_text = wording.info("estimated")
    week = None
    # an outing's own controls are on its card (no i); Getting there (Drive/Fly) has one only with trips (not on this toy
    # site). Sep 10 has no outing here, so Next says what comes next (its form, and the hotspot i, are on an outing day:
    # test_moving_the_outing_off_today_drops_todays_route)
    for path, keys in [
        ("/year?plan=1&open=now", ["year_total"]),
        ("/next?plan=1", []),
        ("/alerts?plan=1", ["hotspot"]),
        ("/setup", ["where_you_bird", "home_areas", "default_outings", "default_hours", "availability"]),
        ("/year?plan=1", ["year_total"]),
    ]:
        body = client.get(path).get_data(as_text=True)
        extra = body.count('aria-label="{}"'.format(estimated_name))
        if path == "/setup":  # the money's i, what an outing costs, made from the page's own costs
            extra += 1
            assert 'aria-label="What does an outing cost?"' in body and "By car, " in body
        assert body.count('class="info-btn"') == len(keys) + extra, path
        for key in keys:
            name, text = wording.info(key)
            assert 'aria-label="{}"'.format(name) in body and text in body, (path, key)
        if path.startswith("/year"):
            week = body
    assert week is not None and 'aria-label="{}"'.format(estimated_name) in week and estimated_text in week
    assert wording.road_times_waiting() not in week


def test_a_new_home_plans_before_its_road_times_arrive(tmp_path, monkeypatch):
    """The road-time fetch does not hold up the reply; while it runs, the i on Travel says the times are on the way."""
    from bigbird.website import common, setup_page

    asked = []
    monkeypatch.setattr(
        setup_page, "begin_home_road_times", lambda folder, latitude, longitude: asked.append((latitude, longitude))
    )
    client, app = toy_site(tmp_path)
    same = client.post("/setup", data=setup_form())  # 37.43, -122.17, the square already saved
    assert same.status_code == 302 and asked == []
    response = client.post("/setup", data=setup_form(home_latitude="37.5", home_longitude="-122.2"))
    assert response.status_code == 302
    assert asked == [(37.5, -122.2)]
    assert read_saved(app.config["SETUP"])["profile"]["home_latitude"] == 37.5
    monkeypatch.setattr(common, "road_time_state", lambda folder, latitude, longitude: "working")
    body = client.get("/year?plan=1&open=now").get_data(as_text=True)
    assert wording.info("estimated_waiting")[1] in body
    assert 'data-road-times="working" hidden' in body


def test_this_week_says_when_today_was_updated(tmp_path):
    client, app = toy_site(tmp_path)
    note = wording.today_updated_note().split("[")[0]
    assert note not in page_text(client.get("/year?plan=1&open=now"))
    client.post("/next", data={"at": "Bayshore Marsh", "leaving": "09:00", "home_by": "17:00", "action": "replan"})
    text = page_text(client.get("/year?plan=1&open=now"))
    assert note in text
    body = client.get("/year?plan=1&open=now").get_data(as_text=True)
    # one link, not one per value (an outing card's hint links the calendar, below the summary)
    assert wording.change_in_setup() in body and "/setup#" not in body.replace("/setup#calendar", "")
    assert wording.note("optimism") not in text  # the caveat is on About instead
    assert "34% fewer new birds" in page_text(client.get("/about"))
    about = page_text(client.get("/about"))
    assert (
        "Limitations" in about and "Desertas Petrel" in about and "its card judges the chase" in about
    )  # its own part
    assert about.index("How the numbers work") < about.index("Limitations")


def test_the_clock_late_in_the_evening(tmp_path):
    late = datetime.datetime(2026, 9, 10, 23, 50)
    client, app = toy_site(tmp_path, now=late)
    info, plan = plan_of(app)
    clock = today_clock(late, {}, info, screens.weekend(info, plan))
    assert clock["late"] and (clock["leaving"].hour, clock["leaving"].minute) == (23, 45)
    assert time_choices(late) == [("23:45", "11:45 pm")]
    assert time_choices(datetime.datetime(2026, 9, 10, 9, 5))[0] == ("09:15", "9:15 am")
    assert wording.no_time_left()[0] in page_text(client.get("/next?plan=1"))


def test_add_change_dismiss_restore_and_delete_a_rare_bird(tmp_path):
    client, app = toy_site(tmp_path, situation={"date": "2026-09-10", "species_seen": ["Common resident 1"]})
    text = page_text(client.get("/alerts?plan=1"))
    assert wording.no_alerts()[0] in text and wording.add_alert() in text
    # add one at a hotspot
    response = client.post(
        "/alerts",
        data={
            "species": "Mega rarity 1",
            "where": "hotspot",
            "location": "Neighborhood Park",
            "first_reported": "2026-09-08",
            "last_reported": "2026-09-09",
            "action": "save",
        },
    )
    assert response.status_code == 302 and "alert=Mega+rarity+1" in response.headers["Location"]
    alerts = read_saved(app.config["SETUP"])["situation"]["alerts"]
    assert alerts == [
        {
            "species": "Mega rarity 1",
            "location": "Neighborhood Park",
            "first_reported": "2026-09-08",
            "last_reported": "2026-09-09",
        }
    ]
    text = page_text(client.get("/alerts?plan=1&alert=Mega+rarity+1"))
    assert "1 alert near you" in text and "Tue Sep 8 to Wed Sep 9" in text
    # change it: a place away from a hotspot, looked and missed it today
    client.post(
        "/alerts",
        data={
            "index": "0",
            "species": "Mega rarity 1",
            "where": "place",
            "location_name": "Levee gate",
            "latitude": "37.4641",
            "longitude": "-122.1061",
            "first_reported": "2026-09-08",
            "last_reported": "2026-09-09",
            "missed_on": "2026-09-10",
            "action": "save",
        },
    )
    alerts = read_saved(app.config["SETUP"])["situation"]["alerts"]
    assert alerts == [
        {
            "species": "Mega rarity 1",
            "location_name": "Levee gate",
            "latitude": 37.4641,
            "longitude": -122.1061,
            "first_reported": "2026-09-08",
            "last_reported": "2026-09-09",
            "missed_on": ["2026-09-10"],
        }
    ]
    # mistakes are named next to the form, nothing saved
    for form, code in [
        ({"where": "hotspot", "location": "Neighborhood Park"}, "alert_species"),
        ({"species": "Mega rarity 2", "where": "hotspot"}, "alert_hotspot"),
        ({"species": "Mega rarity 2", "where": "place", "latitude": "north"}, "alert_point"),
        ({"species": "Mega rarity 2", "where": "place", "latitude": "91", "longitude": "0"}, "alert_point"),
    ]:
        form.update({"first_reported": "2026-09-09", "last_reported": "2026-09-09", "action": "save"})
        response = client.post("/alerts", data=form)
        assert response.status_code == 200 and wording.form_error(code) in page_text(response)
    response = client.post(
        "/alerts",
        data={
            "species": "Mega rarity 2",
            "where": "hotspot",
            "location": "Coastal Bluffs",
            "first_reported": "2026-09-09",
            "last_reported": "2026-09-08",
            "action": "save",
        },
    )
    assert wording.form_error("alert_dates") in page_text(response)
    assert len(read_saved(app.config["SETUP"])["situation"]["alerts"]) == 1
    # dismiss it: it leaves the situation (the planner never sees it) for the dismissed list, unchanged
    kept = read_saved(app.config["SETUP"])["situation"]["alerts"][0]
    response = client.post("/alerts", data={"index": "0", "species": "Mega rarity 1", "action": "dismiss"})
    saved = read_saved(app.config["SETUP"])
    assert response.status_code == 302 and saved["situation"]["alerts"] == [] and saved["dismissed_alerts"] == [kept]
    client.post("/alerts", data={"index": "0", "species": "Not this bird", "action": "delete"})
    assert read_saved(app.config["SETUP"])["dismissed_alerts"] == [kept]  # the species did not match
    text = page_text(client.get(response.headers["Location"] + "&plan=1"))
    assert wording.dismissed_line("Mega rarity 1") in text and wording.dismissed_heading(1) in text
    assert "Mega rarity 1 Levee gate" in text  # the dismissed row: its place, as reported
    assert wording.no_alerts()[0] in text  # the plan has no alert now
    assert len(plan_of(app)[0]["alert_descriptions"]) == 0
    # restore it: back in the situation, its chase card shown
    response = client.post("/alerts", data={"index": "0", "species": "Mega rarity 1", "action": "restore"})
    saved = read_saved(app.config["SETUP"])
    assert saved["situation"]["alerts"] == [kept] and saved["dismissed_alerts"] == []
    assert "alert=Mega+rarity+1" in response.headers["Location"]
    # dismiss it again, then delete it for good
    client.post("/alerts", data={"index": "0", "species": "Mega rarity 1", "action": "dismiss"})
    response = client.post("/alerts", data={"index": "0", "species": "Mega rarity 1", "action": "delete"})
    saved = read_saved(app.config["SETUP"])
    assert saved["situation"]["alerts"] == [] and saved["dismissed_alerts"] == []
    text = page_text(client.get(response.headers["Location"] + "&plan=1"))
    assert wording.deleted_line("Mega rarity 1") in text and "Dismissed alerts" not in text


def test_two_places_for_one_species_keep_their_own_cards(tmp_path):
    alerts = [
        {"species": "Mega rarity 1", "location": "Neighborhood Park", "first_reported": "2026-09-09"},
        {"species": "Mega rarity 1", "location": "Bayshore Marsh", "first_reported": "2026-09-08"},
    ]
    client, app = toy_site(tmp_path, situation={"date": "2026-09-10", "alerts": alerts})
    html = client.get("/alerts?plan=1&alert=Mega+rarity+1").get_data(as_text=True)
    assert 'name="index" value="0"' in html and 'name="index" value="1"' in html
    client.post("/alerts", data={"index": "0", "species": "Mega rarity 1", "action": "dismiss"})
    saved = read_saved(app.config["SETUP"])
    assert saved["situation"]["alerts"] == [alerts[1]]
    assert saved["dismissed_alerts"] == [alerts[0]]


def test_a_saved_clock_that_is_not_a_time_still_opens_today(tmp_path):
    client, app = toy_site(tmp_path)
    saved = read_saved(app.config["SETUP"])
    saved["today"] = {
        "date": "2026-09-10",
        "at": None,
        "at_point": None,
        "done": [],
        "seen": [],
        "leaving": "noon",
        "home_by": "later",
    }
    write_saved(app.config["SETUP"], saved)
    assert client.get("/next?plan=1").status_code == 200


def test_the_pickers_search_forgives_typos_and_word_order(tmp_path):
    client, app = toy_site(tmp_path)
    assert client.get("/find?list=hotspots&q=marsh+bayshor").get_json()["names"] == ["Bayshore Marsh"]
    assert client.get("/find?list=hotspots&q=BAYSHORE").get_json()["names"] == ["Bayshore Marsh"]
    assert client.get("/find?list=hotspots&q=Baysohre").get_json()["names"] == ["Bayshore Marsh"]  # two letters swapped
    found = client.get("/find?list=species&q=resident+marsh").get_json()["names"]
    assert len(found) > 0 and all("Marsh resident" in name for name in found)
    missing = client.get("/find?list=hotspots&q=Bayshire+Marsch+Lagoon").get_json()
    assert missing["names"] == [] and "Bayshore Marsh" in missing["suggestions"]


def test_the_first_plan_shows_planning_your_week_and_a_broken_setup_names_the_problem(tmp_path):
    client, app = toy_site(tmp_path)
    for name in os.listdir(app.config["TABLES"]):  # no saved outing list yet: the first plan
        if name.startswith("outing_list_cache_"):
            os.remove(os.path.join(app.config["TABLES"], name))
    response = client.get("/year?open=now")
    body = response.get_data(as_text=True)
    assert "Planning your week" in body and 'http-equiv="refresh"' in body and "plan=1" in body
    assert "new birds expected by Dec 31" in page_text(client.get("/year?plan=1&open=now"))
    assert "Planning your week" not in page_text(client.get("/year?open=now"))  # the list is saved now
    saved = read_saved(app.config["SETUP"])
    saved["situation"]["species_seen"] = "Mallard"  # not a list: the product's own check names it
    write_saved(app.config["SETUP"], saved)
    response = client.get("/year?open=now")
    text = page_text(response)
    assert response.status_code == 400 and wording.problem_heading() in text and "Fix it in My Setup" in text
    assert "situation.json" not in text and "profile.json" not in text


def test_the_stylesheet_uses_only_the_four_type_sizes():
    with open(os.path.join(PROJECT_FOLDER, "bigbird", "website", "static", "style.css"), encoding="utf-8") as f:
        css = f.read()
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    sizes = re.findall(r"font-size:\s*([^;}]+)", css)
    assert len(sizes) > 5 and set(size.strip() for size in sizes) <= {
        "var(--small)",
        "var(--body)",
        "var(--head)",
        "var(--big)",
    }
    for shorthand in re.findall(r"(?<![-\w])font:\s*([^;}]+)", css):
        assert shorthand.strip() == "inherit" or re.search(
            r"var\(--(small|body|head|big|mark|lead)\)", shorthand
        ), shorthand
    defined = dict(re.findall(r"--(small|body|head|big|mark|lead):\s*(\d+px)", css))
    assert defined == {"small": "14px", "body": "17px", "head": "22px", "big": "44px", "mark": "26px", "lead": "19px"}
    assert css.count("var(--mark)") == 1 and ".wordmark { font: 800 var(--mark)" in css  # the wordmark only
    assert css.count("var(--lead)") == 1 and ".lead-in { font: 400 var(--lead)" in css  # Today's opening line only
    assert "transition: all" not in css and "box-shadow: 0" not in css and "gradient" not in css


def test_the_current_week_has_the_green_bar_and_no_gray_box():
    """This week on Year, or today's line on a trip page, is marked by the green bar alone; gray only on hover."""
    with open(os.path.join(PROJECT_FOLDER, "bigbird", "website", "static", "style.css"), encoding="utf-8") as f:
        css = re.sub(r"/\*.*?\*/", "", f.read(), flags=re.S)
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", css)
    tinted = [selector.strip() for selector, body in rules if "var(--tint)" in body and "background" in body]
    assert not [selector for selector in tinted if ".now" in selector], tinted
    assert re.search(r"\.now > summary\.year-row \{ box-shadow: inset 3px 0 0 var\(--bar\)", css)
    assert re.search(
        r"@media \(hover: hover\) \{ a\.year-row:hover, summary\.year-row:hover \{ background: var\(--tint\); \} \}",
        css,
    )


def test_an_info_tip_lets_clicks_through_and_escape_shuts_it():
    """A tip shown by hover or focus lets the pointer through, an open one closes on the next tap, and Escape shuts it."""
    static = os.path.join(PROJECT_FOLDER, "bigbird", "website", "static")
    with open(os.path.join(static, "style.css"), encoding="utf-8") as f:
        css = re.sub(r"/\*.*?\*/", "", f.read(), flags=re.S)
    with open(os.path.join(static, "forms.js"), encoding="utf-8") as f:
        script = f.read()
    assert ".info-tip { pointer-events: none; }" in css and ".info.open .info-tip { pointer-events: auto;" in css
    assert ".info.shut .info-tip { display: none !important; }" in css
    assert 'info.classList.add("shut")' in script and 'closest(".info-tip")' in script
    # it opens above its button when below it would lie over a control and above covers fewer
    assert ".info.above .info-tip { top: auto; bottom: calc(100% + 4px); }" in css
    assert 'info.classList.add("above")' in script and "controlsUnder(info, up) >= below" in script


def test_the_home_map_follows_typed_coordinates():
    """The pin follows the coordinate fields after a pause, and a point off the view brings the view to it."""
    with open(os.path.join(PROJECT_FOLDER, "bigbird", "website", "static", "map.js"), encoding="utf-8") as f:
        script = f.read()
    assert 'field.addEventListener("input", typed)' in script
    assert "if (!map.getBounds().contains(lonLat(at))) map.jumpTo(" in script


def test_pages_and_scripts_are_gzipped_when_accepted(tmp_path):
    """Text answers are gzipped for a browser that accepts it; without the header, or for a small answer, nothing changes."""
    import gzip

    client, app = toy_site(tmp_path)
    for path in ["/year?plan=1&open=now", "/static/style.css", "/static/forms.js"]:
        plain = client.get(path)
        zipped = client.get(path, headers={"Accept-Encoding": "gzip, deflate, br"})
        assert "Content-Encoding" not in plain.headers and zipped.headers["Content-Encoding"] == "gzip", path
        assert gzip.decompress(zipped.data) == plain.data and len(zipped.data) < len(plain.data) / 2, path
    small = client.get("/find?list=species&q=zzzz", headers={"Accept-Encoding": "gzip"})
    assert "Content-Encoding" not in small.headers


def test_a_busy_port_gives_one_plain_line(capsys, monkeypatch):
    import socket
    import sys

    from bigbird.website import app as website

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    monkeypatch.setattr(sys, "argv", ["website", "--port", str(port)])
    try:
        website.main()
    finally:
        listener.close()
    printed = capsys.readouterr().out.strip().splitlines()
    assert printed == [
        "Port {} is already in use. Start Big Bird on another one: python -m bigbird.website --port {}".format(
            port, port + 1
        )
    ]


def test_only_phone_opens_the_site_to_the_home_network(capsys, monkeypatch):
    """The site listens on 127.0.0.1, and on the home network only with --phone, over https.

    A phone browser shares its location only over https. Flask's run is replaced, so nothing is served.
    """
    import sys

    from flask import Flask

    from bigbird.website import app as website

    hosts = []
    monkeypatch.setattr(
        Flask, "run", lambda self, host, port, debug, ssl_context=None: hosts.append((host, ssl_context))
    )
    monkeypatch.setattr(website, "home_network_address", lambda: "192.168.1.23")
    monkeypatch.setattr(website, "phone_certificate", lambda address, folder: ("cert.pem", "key.pem"))
    monkeypatch.setattr(sys, "argv", ["website", "--port", "8765"])
    website.main()
    assert hosts == [("127.0.0.1", None)] and "this computer only" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["website", "--port", "8765", "--phone"])
    website.main()
    printed = capsys.readouterr().out.strip().splitlines()
    assert hosts[-1] == ("192.168.1.23", ("cert.pem", "key.pem"))
    assert printed == [
        "Big Bird is running at https://192.168.1.23:8765. Open that on a phone on the same Wi-Fi. "
        "The first time, continue past the certificate warning. Stop it with Ctrl+C.",
        "Anyone on this Wi-Fi can open it while it runs.",
    ]
    monkeypatch.setattr(website, "home_network_address", lambda: None)
    website.main()
    assert "No home network found" in capsys.readouterr().out and len(hosts) == 2


def test_the_phone_certificate_names_this_computer(tmp_path):
    """The phone certificate names this computer's address, and is reused for the same address."""
    import subprocess

    from bigbird.website.app import phone_certificate

    cert, key = phone_certificate("192.168.1.23", str(tmp_path))
    assert phone_certificate("192.168.1.23", str(tmp_path)) == (cert, key)
    # -text, not -ext subjectAltName: macOS's LibreSSL openssl has no -ext
    text = subprocess.run(["openssl", "x509", "-in", cert, "-noout", "-text"], capture_output=True, text=True).stdout
    assert "192.168.1.23" in text and "127.0.0.1" in text
    cert_again, _ = phone_certificate("10.0.0.8", str(tmp_path))
    text = subprocess.run(
        ["openssl", "x509", "-in", cert_again, "-noout", "-text"], capture_output=True, text=True
    ).stdout
    assert "10.0.0.8" in text and "192.168.1.23" not in text


def test_two_days_chosen_and_a_default_of_1_still_plan(tmp_path):
    """Two days chosen, then the default lowered to 1: the week keeps its two outings and still plans."""
    client, app = toy_site(tmp_path, {"outings_per_week": 1, "annual_budget_dollars": None})
    saved = read_saved(app.config["SETUP"])
    saved["situation"]["trip_dates"] = ["2026-09-12", "2026-09-15"]  # no outings_this_week saved
    write_saved(app.config["SETUP"], saved)
    response = client.get("/year?plan=1&open=now")
    assert response.status_code == 200 and wording.problem_heading() not in page_text(response)
    data = screens.weekend(*plan_of(app))
    assert data["outings_this_week"] == 2 and [outing["day"] for outing in data["outings"]] == [
        "2026-09-12",
        "2026-09-15",
    ]


def test_a_regular_species_alert_is_noted_on_its_card_only(tmp_path):
    situation = dict(SITUATION)
    situation["alerts"] = ALERTS + [
        {"species": "Marsh resident 2", "location": "Bayshore Marsh", "first_reported": "2026-09-09"}
    ]
    client, app = toy_site(tmp_path, situation=situation)
    note = wording.warning({"code": "alert_species_in_tables", "species": "Marsh resident 2"})
    assert note == "Marsh resident 2 is a regular here. Big Bird uses this report’s chance for it, not its usual one."
    for path in ["/year?plan=1&open=now", "/next?plan=1", "/alerts?plan=1&alert=Mega+rarity+1"]:
        assert note not in page_text(client.get(path)), path
    assert note in page_text(client.get("/alerts?plan=1&alert=Marsh+resident+2"))


def test_an_alert_for_a_bird_on_the_year_list_says_only_that(tmp_path):
    """The planner ignores such an alert, so its card says only that, and the species picker tags the bird."""
    situation = dict(SITUATION)
    situation["species_seen"] = list(SITUATION.get("species_seen", [])) + ["Marsh resident 2"]
    situation["alerts"] = ALERTS + [
        {"species": "Marsh resident 2", "location": "Bayshore Marsh", "first_reported": "2026-09-09"}
    ]
    client, app = toy_site(tmp_path, situation=situation)
    card = page_text(client.get("/alerts?plan=1&alert=Marsh+resident+2"))
    assert wording.on_list_line() in card
    assert wording.warning({"code": "alert_species_in_tables", "species": "Marsh resident 2"}) not in card
    assert all(alert["species"] != "Marsh resident 2" for alert in screens.weekend(*plan_of(app))["alerts"])
    body = client.get("/alerts?plan=1").get_data(as_text=True)
    row = body.split('data-name="Marsh resident 2"')[1].split("</label>")[0]
    assert '<span class="dist">{}</span>'.format(wording.on_list_tag()) in row
    in_picker = set(re.findall(r'<label class="pick" data-name="([^"]+)"><input type="radio" name="species"', body))
    assert body.count('<span class="dist">{}</span>'.format(wording.on_list_tag())) == len(
        in_picker & set(situation["species_seen"])
    )


def test_every_page_has_the_logo_and_its_icons(tmp_path):
    """Every page links the favicon, the home-screen icon and the manifest, and shows the logo at a fixed size."""
    import json

    client, app = toy_site(tmp_path)
    for path in ["/", "/year?plan=1&open=now", "/next?plan=1", "/alerts?plan=1", "/setup", "/about"]:
        body = client.get(path).get_data(as_text=True)
        for href in [
            "/static/logo/favicon.ico",
            "/static/logo/favicon.svg",
            "/static/logo/apple-touch-icon.png",
            "/static/site.webmanifest",
        ]:
            assert 'href="{}"'.format(href) in body, (path, href)
        assert (
            '<a class="wordmark" href="/"><img src="/static/logo/logo-white.svg" width="40" height="40" alt="">Big Bird</a>'
            in body
        ), path
    for href in [
        "/static/logo/favicon.ico",
        "/static/logo/favicon.svg",
        "/static/logo/apple-touch-icon.png",
        "/static/logo/logo-white.svg",
        "/favicon.ico",
    ]:
        assert client.get(href).status_code == 200, href
    manifest = json.loads(client.get("/static/site.webmanifest").get_data(as_text=True))
    assert manifest["name"] == "Big Bird"
    for icon in manifest["icons"]:
        assert client.get("/static/" + icon["src"]).status_code == 200, icon


def test_a_new_home_without_a_routing_key_says_the_road_times_could_not_be_fetched(tmp_path, monkeypatch):
    """Without a routing key the fetch never starts, the plan uses the estimate, and the pages say so once."""
    from bigbird import road_times

    monkeypatch.setattr(road_times, "ors_api_key", lambda: "")
    monkeypatch.setattr(road_times, "_fetch_queued_homes", lambda: pytest.fail("no fetch without a key"))
    monkeypatch.setattr(road_times, "_job", dict(road_times._job))  # the fetch state, put back after the test
    monkeypatch.setattr(
        road_times, "home_is_ready", lambda folder, home_id: False
    )  # not this computer's saved road times
    client, app = toy_site(tmp_path)
    assert client.post("/setup", data=setup_form(home_latitude="37.5", home_longitude="-122.2")).status_code == 302
    for path in ["/year?plan=1&open=now", "/next", "/setup"]:
        response = client.get(path)
        assert response.status_code == 200, path
    body = page_text(client.get("/year?plan=1&open=now"))
    assert wording.road_times_failed() in body and wording.road_times_waiting() not in body
