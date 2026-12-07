"""Alerts scoped to now (bigbird/website/alerts_page.py alert_scope), on the toy continent with the toy plan.

On a day of a trip under way the hero counts the alerts near this trip and the rest go under one fold, open at ?all=1;
a row the trip's outings go to says so; the chase card of an alert near the trip gives the trip's closest day. At home
with trips the rest are "N more in the ABA Area". With "Home area only" nothing changes (test_regional_pages.py holds that
page byte for byte). An alert saved outside the scope says where it went.
"""

import datetime
import os
import re

from bigbird import wording
from bigbird.tests.test_trip_page import planned_site
from bigbird.tests.test_website import ALERTS, page_text, toy_site
from bigbird.tests.test_year_with_trips import continent  # noqa: F401 (the module's fixture)
from bigbird.website.my_setup import read_saved, write_saved
from bigbird.website.year_page import year_timeline


def trip_and_outing(app):
    """The toy plan's first trip and an outing after its first day, when the trip is under way: (row, outing)."""
    season = read_saved(app.config["SETUP"])["year_plan"]["season"]
    row = [row for row in year_timeline(season) if row["kind"] == "trip"][0]
    outing = next(
        outing
        for stay in row["stay_data"]
        for outing in stay["outings"]
        if outing["date"] > row["first"] and outing.get("places")
    )
    return row, outing


def with_alerts(app, alerts, day):
    """Save these alerts in the setup and set the site's clock to 7 am that day."""
    saved = read_saved(app.config["SETUP"])
    saved["situation"] = dict(saved["situation"], alerts=alerts)
    write_saved(app.config["SETUP"], saved)
    app.config["NOW"] = lambda: datetime.datetime.combine(datetime.date.fromisoformat(day), datetime.time(7, 0))


def dated(alerts, day):
    before = (datetime.date.fromisoformat(day) - datetime.timedelta(days=1)).isoformat()
    return [dict(alert, first_reported=before, last_reported=before) for alert in alerts]


def trip_alerts(row, outing):
    """Two alerts in the trip's area: one at a stop of a later outing, one about 20 km from every stop."""
    stop = outing["places"][0]
    hub_spot = row["stay_data"][0]["outings"][0]["places"][-1]
    return [
        {
            "species": "Trip rarity A",
            "location_name": "Trip pier",
            "latitude": stop["latitude"],
            "longitude": stop["longitude"],
            "first_reported": outing["date"],
        },
        {
            "species": "Trip rarity B",
            "location_name": "Trip ranch",
            "latitude": hub_spot["latitude"] - 0.18,
            "longitude": hub_spot["longitude"] - 0.18,
            "first_reported": outing["date"],
        },
    ]


def test_on_a_trip_the_alerts_near_it_come_first_and_the_rest_fold(tmp_path, continent):
    client, app = planned_site(tmp_path, continent)
    row, outing = trip_and_outing(app)
    home = [alert for alert in ALERTS]
    with_alerts(app, dated(trip_alerts(row, outing) + home, outing["date"]), outing["date"])
    page = client.get("/alerts?plan=1")
    text, html = page_text(page), page.get_data(as_text=True)
    assert "2 " + wording.trip_alerts_headline(2) in text
    assert wording.rest_heading(3, True) in text  # the rest counted under one fold
    assert '<details class="more rest-alerts" id="rest-alerts">' in html  # closed until asked for
    assert (
        wording.alert_trip_cell({"kind": "this", "day": outing["date"], "goes": True}) in text
    )  # this trip's outing goes there
    assert "Near this trip" in text
    assert wording.trip_alerts_line([{"trip": {"goes": True}}, {"trip": {"goes": False}}]) in text
    # the near rows come before the fold, the home ones inside it
    fold = html.split('id="rest-alerts"')[1]
    assert (
        "Trip rarity A" not in fold
        and "Neighborhood Park" in fold
        and "Neighborhood Park" not in html.split('id="rest-alerts"')[0]
    )
    # ?all=1 is the fold open (a place in the address, so Back works); its rows keep it in their links
    opened = client.get("/alerts?plan=1&all=1").get_data(as_text=True)
    assert '<details class="more rest-alerts" id="rest-alerts" open>' in opened
    assert "alert=Trip+rarity+A&amp;all=1" in opened or "all=1&amp;alert=Trip+rarity+A" in opened
    # a home alert chosen opens the fold too
    assert '<details class="more rest-alerts" id="rest-alerts" open>' in client.get(
        "/alerts?plan=1&alert=Brand-new+vagrant"
    ).get_data(as_text=True)
    # the chase card of the alert at a stop: go on that outing's day; the one 20 km away: the closest day
    card = page_text(client.get("/alerts?plan=1&alert=Trip+rarity+A"))
    assert wording.day(outing["date"]) in card and "Go on" in card
    assert wording.chase_verdict({"code": "out_of_reach"})[0] not in card
    card = page_text(client.get("/alerts?plan=1&alert=Trip+rarity+B"))
    assert wording.trip_chase_verdict({"day": outing["date"], "goes": False, "km": 1.0})[0] in card
    # the toy's made-up species are not the year model's, so the trip's days cannot weigh them: the card says so
    assert "Big Bird cannot weigh a detour for this alert" in card and "Look for it" not in card
    # the add form on a trip offers the trip's species and hotspots, said in a line; a trip hotspot is saved as a place
    # with its point
    from bigbird.website.alerts_page import trip_hubs, trip_lists, trip_now

    html = client.get("/alerts?plan=1&add=1").get_data(as_text=True)
    lists = trip_lists(app, trip_now(app, read_saved(app.config["SETUP"])))
    assert "On this trip, the species and hotspots of" in html
    trip_hotspot = lists["hotspots"][0][0]
    assert 'name="location" value="{}"'.format(trip_hotspot) in html and 'value="Neighborhood Park"' not in html
    trip_species = [name for family, names in lists["families"] for name in names]
    assert trip_species and all('value="{}"'.format(name) in html for name in trip_species[:5])
    hub_ids = {hub.id for hub in trip_hubs(app, trip_now(app, read_saved(app.config["SETUP"])))}
    assert hub_ids and "bay" not in hub_ids
    client.post(
        "/alerts",
        data={
            "species": trip_species[0],
            "where": "hotspot",
            "location": trip_hotspot,
            "first_reported": outing["date"],
            "last_reported": outing["date"],
            "action": "save",
        },
    )
    added = read_saved(app.config["SETUP"])["situation"]["alerts"][-1]
    assert added["location_name"] == trip_hotspot and "location" not in added
    assert (added["latitude"], added["longitude"]) == lists["points"][trip_hotspot]


def test_an_alert_saved_outside_the_trip_says_where_it_went(tmp_path, continent):
    client, app = planned_site(tmp_path, continent)
    row, outing = trip_and_outing(app)
    with_alerts(app, dated(trip_alerts(row, outing), outing["date"]), outing["date"])
    form = {
        "species": "Brand-new vagrant",
        "where": "place",
        "location_name": "Home yard",
        "latitude": "37.44",
        "longitude": "-122.16",
        "first_reported": outing["date"],
        "last_reported": outing["date"],
        "missed_on": "",
    }
    response = client.post("/alerts", data=form)
    assert response.status_code == 302 and "saved=1" in response.headers["Location"]
    page = client.get(response.headers["Location"] + "&plan=1")
    text = page_text(page)
    assert wording.saved_elsewhere_line(1, True) in text and wording.alert_saved_line() not in text
    assert '<details class="more rest-alerts" id="rest-alerts" open>' in page.get_data(as_text=True)
    # saved near the trip: the card's own line, no "not near"
    form.update(
        {
            "species": "Trip rarity C",
            "latitude": str(outing["places"][0]["latitude"]),
            "longitude": str(outing["places"][0]["longitude"]),
            "location_name": "Trip jetty",
        }
    )
    text = page_text(client.get(client.post("/alerts", data=form).headers["Location"] + "&plan=1"))
    assert wording.alert_saved_line() in text and "It is not near this trip" not in text


def test_alerts_follow_the_trip_as_planned_again(tmp_path, continent):
    """An alert follows the trip's outings as planned again, not the year plan's.

    Today's outing planned again to a stop the year plan does not go to: an alert there is on this trip's outing and one at
    the year plan's stop is not. Once that outing is done, no day is left to go.
    """
    from bigbird.inputs import distance_km

    client, app = planned_site(tmp_path, continent)
    row, outing = trip_and_outing(app)
    today = outing["date"]
    moved = dict(outing["places"][0], latitude=outing["places"][0]["latitude"] + 0.05)
    assert (
        min(
            distance_km(moved["latitude"], moved["longitude"], place["latitude"], place["longitude"])
            for place in outing["places"]
        )
        > 2
    )
    stay = next(stay for stay in row["stay_data"] if outing in stay["outings"])
    card = {
        "date": today,
        "number": None,
        "travel": [],
        "arrival": False,
        "outing": dict(
            outing, place=stay["hub_name"], stops=["Moved stop"], places=[moved], replanned=True, targets=[]
        ),
    }
    with_alerts(
        app,
        dated(
            [
                {
                    "species": "Trip rarity A",
                    "location_name": "Trip pier",
                    "latitude": moved["latitude"],
                    "longitude": moved["longitude"],
                    "first_reported": today,
                },
                {
                    "species": "Trip rarity B",
                    "location_name": "Trip jetty",
                    "latitude": outing["places"][0]["latitude"],
                    "longitude": outing["places"][0]["longitude"],
                    "first_reported": today,
                },
            ],
            today,
        ),
        today,
    )
    saved = read_saved(app.config["SETUP"])
    saved["trip_replan"] = {"first": row["first"], "made": today, "days": [card]}
    write_saved(app.config["SETUP"], saved)
    html = client.get("/alerts?plan=1").get_data(as_text=True)
    goes = wording.alert_trip_cell({"kind": "this", "day": today, "goes": True})
    rows = html.split('class="alert-entry"')
    assert goes in next(row for row in rows if "Trip rarity A" in row)
    assert goes not in next(row for row in rows if "Trip rarity B" in row)
    # today's outing ticked Done: neither is on an outing still to go
    saved = read_saved(app.config["SETUP"])
    saved["outings"] = dict(saved.get("outings") or {}, done={today: ["Moved stop"]})
    write_saved(app.config["SETUP"], saved)
    text = page_text(client.get("/alerts?plan=1"))
    assert goes not in text
    # no outing left near them (the toy trip has none left at its place): not filed near this trip, and their rows say so
    assert wording.trip_alerts_line([{"trip": {"goes": False}}] * 2) in text or (
        wording.rest_heading(2, True) in text
        and text.count(wording.alert_trip_cell({"kind": "this", "goes": False, "left": False})) == 2
    )


def test_the_add_form_before_a_trip_offers_its_places(tmp_path, continent):
    """The day before a trip, the add form offers its species and hotspots.

    A trip starting within the chase card's days adds its species and hotspots (under their own heading), and a trip hotspot
    is saved as a place with its point.
    """
    from bigbird.situation import DAYS_AHEAD
    from bigbird.website.alerts_page import trip_center, trip_coming, trip_lists

    client, app = planned_site(tmp_path, continent)
    saved = read_saved(app.config["SETUP"])
    made = saved["year_plan"]["made"][:10]
    row = next(
        row for row in year_timeline(saved["year_plan"]["season"]) if row["kind"] == "trip" and row["first"] > made
    )
    eve = (datetime.date.fromisoformat(row["first"]) - datetime.timedelta(days=1)).isoformat()
    app.config["NOW"] = lambda: datetime.datetime.combine(datetime.date.fromisoformat(eve), datetime.time(7, 0))
    assert trip_coming(app, read_saved(app.config["SETUP"]))["first"] == row["first"]
    lists = trip_lists(app, row, trip_center(app, row))
    html = client.get("/alerts?plan=1&add=1").get_data(as_text=True)
    places = list(dict.fromkeys(stay["hub"] for stay in row["stays"]))
    assert wording.coming_trip_alert_lists(places, row["first"]) in html.replace("&#39;", "'")
    assert "<h4>{}</h4>".format(wording.home_hotspots_heading()) in html
    assert "<h4>{}</h4>".format(wording.coming_trip_hotspots_heading(places)) in html
    trip_hotspot = lists["hotspots"][0][0]
    assert 'name="location" value="{}"'.format(trip_hotspot) in html and 'value="Neighborhood Park"' in html
    trip_species = [name for family, names in lists["families"] for name in names]
    assert all('value="{}"'.format(name) in html for name in trip_species[:5])
    client.post(
        "/alerts",
        data={
            "species": trip_species[0],
            "where": "hotspot",
            "location": trip_hotspot,
            "first_reported": eve,
            "last_reported": eve,
            "action": "save",
        },
    )
    added = read_saved(app.config["SETUP"])["situation"]["alerts"][-1]
    assert (
        added["location_name"] == trip_hotspot
        and (added["latitude"], added["longitude"]) == lists["points"][trip_hotspot]
    )
    # a trip further off than the chase card's days: the home area's lists alone
    far = datetime.date.fromisoformat(row["first"]) - datetime.timedelta(days=DAYS_AHEAD + 1)
    app.config["NOW"] = lambda: datetime.datetime.combine(far, datetime.time(7, 0))
    if trip_coming(app, read_saved(app.config["SETUP"])) is None:
        assert wording.home_hotspots_heading() not in client.get("/alerts?plan=1&add=1").get_data(as_text=True)


def picker_names(html):
    """The pickers' names as forms.js reads them: {data-source: [data-name of each item]}."""
    import html as markup
    import re

    pickers = {}
    for part in html.split('<div class="picker')[1:]:
        source = re.search(r'data-source="([^"]*)"', part).group(1)
        body = part.split('<p class="pick-none"')[0]
        pickers[source] = [
            markup.unescape(name) for name in re.findall(r'<label class="pick" data-name="([^"]*)"', body)
        ]
    return pickers


def test_the_add_forms_filters_search_the_trips_names_they_show(tmp_path, continent):
    """Each picker's filter searches the names it shows: /find finds a trip species and a trip hotspot."""
    from bigbird.website.alerts_page import trip_center, trip_lists

    client, app = planned_site(tmp_path, continent)
    saved = read_saved(app.config["SETUP"])
    made = saved["year_plan"]["made"][:10]
    row = next(
        row for row in year_timeline(saved["year_plan"]["season"]) if row["kind"] == "trip" and row["first"] > made
    )
    eve = (datetime.date.fromisoformat(row["first"]) - datetime.timedelta(days=1)).isoformat()
    app.config["NOW"] = lambda: datetime.datetime.combine(datetime.date.fromisoformat(eve), datetime.time(7, 0))
    lists = trip_lists(app, row, trip_center(app, row))
    pickers = picker_names(client.get("/alerts?plan=1&add=1").get_data(as_text=True))
    trip_hotspot = lists["hotspots"][0][0]
    trip_species = next(name for family, names in lists["families"] for name in names)
    assert trip_hotspot in pickers["hotspots"] and trip_species in pickers["species"]
    found = client.post("/find", json={"list": "hotspots", "q": trip_hotspot, "names": pickers["hotspots"]}).get_json()
    assert trip_hotspot in found["names"] and set(found["names"]) <= set(pickers["hotspots"])
    found = client.post("/find", json={"list": "species", "q": trip_species, "names": pickers["species"]}).get_json()
    assert trip_species in found["names"] and set(found["names"]) <= set(pickers["species"])
    assert (
        client.post("/find", json={"list": "hotspots", "q": "zzqx", "names": pickers["hotspots"]}).get_json()["names"]
        == []
    )
    # the page's script sends each picker's own names (forms.js reads them from its items' data-name)
    with open(
        os.path.join(os.path.dirname(os.path.dirname(__file__)), "website", "static", "forms.js"), encoding="utf-8"
    ) as f:
        script = f.read()
    assert "item.dataset.name" in script and "names: shownNames" in script


def test_at_home_with_trips_the_rest_are_in_the_aba_area(tmp_path, continent):
    client, app = planned_site(tmp_path, continent)
    far = {
        "species": "Mega rarity 3",
        "location_name": "Far marsh",
        "latitude": 46.79,
        "longitude": -92.10,
        "first_reported": "2026-09-09",
    }
    saved = read_saved(app.config["SETUP"])
    saved["situation"] = dict(saved["situation"], alerts=ALERTS + [far])
    write_saved(app.config["SETUP"], saved)
    page = client.get("/alerts?plan=1")
    text = page_text(page)
    assert "3 " + wording.alerts_headline(3) in text and wording.rest_heading(1, False) in text
    assert "elsewhere" not in text and wording.trip_alerts_headline(3) not in text


def test_home_area_only_has_no_scope(tmp_path):
    far = {
        "species": "Mega rarity 3",
        "location_name": "Far marsh",
        "latitude": 46.79,
        "longitude": -92.10,
        "first_reported": "2026-09-09",
    }
    client, app = toy_site(
        tmp_path, situation={"date": "2026-09-10", "species_seen": ["Common resident 1"], "alerts": ALERTS + [far]}
    )
    page = client.get("/alerts?plan=1")
    text, html = page_text(page), page.get_data(as_text=True)
    assert "4 " + wording.alerts_headline(4) in text  # every alert, as before
    assert "in the ABA Area" not in text and "rest-alerts" not in html and "all=1" not in html
    assert client.get("/alerts?plan=1&all=1").get_data(as_text=True) == html  # the address's ?all=1 changes nothing


def test_the_scope_words_follow_the_guide():
    """No semicolon, "!", em dash or straight apostrophe; headlines and cells without a full stop; no internal words."""
    this = {"kind": "this", "day": "2027-05-04", "goes": True}
    trip = {"first": "2027-05-01", "last": "2027-05-07", "places": ["Brownsville and South Padre Island"]}
    headlines = [
        "1 " + wording.trip_alerts_headline(1),
        "3 " + wording.trip_alerts_headline(3),  # after the hero number
        wording.no_alerts_near(True)[0],
        wording.no_alerts_near(False)[0],
        wording.rest_heading(4, True),
        wording.rest_heading(1, False),
        wording.alert_trip_cell(this),
        wording.alert_trip_cell(dict(this, goes=False)),
        wording.alert_trip_cell(
            {
                "kind": "later",
                "number": 3,
                "first": "2027-05-12",
                "last": "2027-05-18",
                "places": ["Portal and the Chiricahuas, AZ", "Kauai"],
            }
        ),
        wording.trip_fact(trip),
    ]
    # a later trip is named, never numbered: trips have no number anywhere else
    later = wording.alert_trip_cell(
        {
            "kind": "later",
            "number": 3,
            "first": "2027-05-12",
            "last": "2027-05-18",
            "places": ["Portal and the Chiricahuas, AZ", "Kauai"],
        }
    )
    from bigbird.tests.test_next_page import know_some_hubs

    know_some_hubs()
    later = wording.alert_trip_cell(
        {
            "kind": "later",
            "number": 3,
            "first": "2027-05-12",
            "last": "2027-05-18",
            "places": ["Portal and the Chiricahuas, AZ", "Kauai"],
        }
    )
    assert later.startswith("Your Southeast Arizona, with a stop in Kauai trip, ") and "Trip 3" not in later
    verdicts = [
        wording.trip_chase_verdict({"day": None}),
        wording.trip_chase_verdict({"day": "2027-05-04", "goes": True, "km": 0.2, "chance": 0.45}),
        wording.trip_chase_verdict({"day": "2027-05-04", "goes": False, "km": 23.4, "chance": None}),
        wording.trip_chase_verdict(
            {
                "day": "2027-05-04",
                "goes": True,
                "km": 0.0,
                "chance": 0.45,
                "weighed": True,
                "left": True,
                "planned": "2027-05-04",
            }
        ),
        wording.trip_chase_verdict(
            {"day": "2027-05-04", "goes": False, "km": 6.0, "weighed": True, "left": True, "planned": None}
        ),
        wording.trip_chase_verdict(
            {"day": "2027-05-04", "goes": False, "km": 30.0, "weighed": True, "left": False, "planned": None}
        ),
    ]
    headlines += [verdict[0] for verdict in verdicts]
    sentences = [
        wording.no_alerts_near(True)[1],
        wording.no_alerts_near(False)[1],
        wording.trip_list_note(),
        wording.saved_elsewhere_line(4, True),
        wording.saved_elsewhere_line(1, False),
    ]
    sentences += [verdict[1] for verdict in verdicts]
    sentences += [
        wording.trip_alerts_line([{"trip": {"goes": goes}} for goes in pattern])
        for pattern in [[True], [False], [True, False], [False, False], [True, True]]
    ]
    for text in headlines + sentences:
        assert ";" not in text and "!" not in text and wording.EM_DASH not in text and "'" not in text, text
        assert text[0] == text[0].upper(), text
        for word in ["stay", "hub", "package"]:
            assert word not in text.lower(), text
    for text in headlines:
        assert not text.endswith("."), text
    for text in sentences:
        assert text.endswith("."), text
    assert wording.saved_elsewhere_line(4, True) == "Saved. It is not near this trip, so it is under 4 more elsewhere."
    assert wording.rest_heading(4, True) == "4 more elsewhere in the ABA Area"


def test_an_alert_on_a_trip_is_weighed_by_the_rest_of_the_trip(tmp_path, continent):
    """An alert added on a trip under way plans the rest of the trip again with it, so the card's verdict is the plan's.

    An alert at a stop of a day already planned is worth going for ("Look for it on"); dismissed, the trip is planned again
    without it.
    """
    from bigbird.website.alerts_page import trip_lists, trip_now

    client, app = planned_site(tmp_path, continent)
    row, outing = trip_and_outing(app)
    app.config["NOW"] = lambda: datetime.datetime.combine(
        datetime.date.fromisoformat(outing["date"]), datetime.time(7, 0)
    )
    client.get("/next")  # the rest of the trip planned on the day's first visit
    saved = read_saved(app.config["SETUP"])
    planned = [card for card in saved["trip_replan"]["days"] if card["date"] >= outing["date"] and card["outing"]]
    assert planned, "nothing planned from today on"
    card = planned[0]
    lists = trip_lists(app, trip_now(app, saved))
    stop = next(stop for stop in card["outing"]["stops"] if stop in lists["points"])
    seen = set(saved["situation"].get("species_seen", []))
    species = next(name for family, names in lists["families"] for name in names if name not in seen)
    response = client.post(
        "/alerts",
        data={
            "species": species,
            "where": "hotspot",
            "location": stop,
            "action": "save",
            "first_reported": outing["date"],
            "last_reported": outing["date"],
        },
    )
    assert response.status_code == 302
    saved = read_saved(app.config["SETUP"])
    assert [species, *lists["points"][stop]] in saved["trip_replan"]["alerts"]  # the plan weighed it
    going = [
        day
        for day in saved["trip_replan"]["days"]
        if day["date"] >= outing["date"]
        and day["outing"]
        and species in [alert["species"] for alert in day["outing"].get("alerts", [])]
    ]
    assert going and going[0]["date"] == card["date"]  # the day that stops there goes for it
    page = page_text(client.get("/alerts?plan=1&alert=" + species.replace(" ", "+")))
    assert (
        wording.trip_chase_verdict({"day": card["date"], "goes": True, "km": 0.0, "planned": card["date"]})[0] in page
    )
    assert "cannot weigh" not in page
    index = len(saved["situation"]["alerts"]) - 1
    client.post("/alerts", data={"action": "dismiss", "index": str(index), "species": species})
    saved = read_saved(app.config["SETUP"])
    assert not saved["trip_replan"].get("alerts")
    assert not any(day["outing"] and day["outing"].get("alerts") for day in saved["trip_replan"]["days"])


def test_an_alert_on_a_trip_that_starts_tomorrow_is_judged_by_its_outings(tmp_path, continent):
    """The day before a trip, an alert in its places is filed with the trip and judged by its planned outings."""
    client, app = planned_site(tmp_path, continent)
    saved = read_saved(app.config["SETUP"])
    made = saved["year_plan"]["made"][:10]
    row = next(
        row for row in year_timeline(saved["year_plan"]["season"]) if row["kind"] == "trip" and row["first"] > made
    )
    outing = next(
        outing for stay in row["stay_data"] for outing in stay["outings"] if outing["date"] and outing.get("places")
    )
    eve = (datetime.date.fromisoformat(row["first"]) - datetime.timedelta(days=1)).isoformat()
    stop = outing["places"][-1]
    with_alerts(
        app,
        [
            {
                "species": "Trip rarity A",
                "location_name": "Trip pier",
                "latitude": stop["latitude"],
                "longitude": stop["longitude"],
                "first_reported": eve,
                "last_reported": eve,
            }
        ],
        eve,
    )
    text = page_text(client.get("/alerts?plan=1&alert=Trip+rarity+A"))
    assert "1 " + wording.alerts_headline(1, True) in text
    assert wording.rest_heading(1, False) not in text  # filed with the trip, not under "1 more in the ABA Area"
    trip = {"kind": "coming", "day": outing["date"], "goes": True, "km": 0.0}
    assert wording.trip_chase_verdict(trip)[0] in text and wording.alert_trip_cell(trip) in text
    assert "Out of reach" not in text


def test_an_alert_where_no_outing_is_left_says_so(tmp_path, continent):
    """With no outing left near the alert, the card says so and the alert is not filed near this trip."""
    client, app = planned_site(tmp_path, continent)
    found = []
    for candidate in year_timeline(read_saved(app.config["SETUP"])["year_plan"]["season"]):
        if candidate["kind"] != "trip" or found:
            continue
        row = candidate
        dates = [
            (outing["date"], stay)
            for stay in row["stay_data"]
            for outing in stay["outings"]
            if outing["date"] and outing["date"] > row["first"] and outing.get("places")
        ]
        # a day whose place has no later outing, while the trip has outings later elsewhere
        found = [
            (date, stay)
            for date, stay in dates
            if not any(other > date and other_stay["hub"] == stay["hub"] for other, other_stay in dates)
            and any(other > date for other, _ in dates)
        ]
    assert found, "the toy plan has no trip whose place has a last outing day before others"
    day, stay = found[0]
    # the trip's days as planned, from that day on, today's outing ticked Done
    cards = [
        {
            "date": outing["date"],
            "number": None,
            "travel": [],
            "arrival": False,
            "outing": dict(outing, place=other["hub_name"], replanned=True, targets=[]),
        }
        for other in row["stay_data"]
        for outing in other["outings"]
        if outing["date"] and outing["date"] >= day and outing.get("places")
    ]
    saved = read_saved(app.config["SETUP"])
    saved["trip_replan"] = {"first": row["first"], "made": day, "days": sorted(cards, key=lambda card: card["date"])}
    card = next(card for card in cards if card["date"] == day)
    saved["outings"] = dict(saved.get("outings") or {}, done={day: list(card["outing"]["stops"])})
    write_saved(app.config["SETUP"], saved)
    spot = next(outing["places"][0] for outing in stay["outings"] if outing["date"] == day)  # a hotspot of the place
    with_alerts(
        app,
        [
            {
                "species": "Trip rarity B",
                "location_name": "Trip ranch",
                "latitude": spot["latitude"] + 0.05,
                "longitude": spot["longitude"],
                "first_reported": day,
                "last_reported": day,
            }
        ],
        day,
    )
    text = page_text(client.get("/alerts?plan=1&alert=Trip+rarity+B"))
    assert "No outing left near it" in text and "finds fewer new birds" not in text
    assert wording.rest_heading(1, True) in text  # not "Near this trip"


def test_a_trip_alert_has_no_home_rarity_note_and_is_on_the_trip_page(tmp_path, continent):
    """An alert judged with a trip has no home-rarity note, and the trip's page lists it."""
    from bigbird.inputs import load_tables
    from bigbird.situation import DAYS_AHEAD
    from bigbird.website.alerts_page import trip_center, trip_lists
    from bigbird.website.home_areas import tables_of

    client, app = planned_site(tmp_path, continent)
    saved = read_saved(app.config["SETUP"])
    made = saved["year_plan"]["made"][:10]
    row = next(
        row for row in year_timeline(saved["year_plan"]["season"]) if row["kind"] == "trip" and row["first"] > made
    )
    # the plan's own day (a later day would plan the year again): the trip starts within the chase card's days
    assert (datetime.date.fromisoformat(row["first"]) - datetime.date.fromisoformat(made)).days <= DAYS_AHEAD
    outing = next(
        outing for stay in row["stay_data"] for outing in stay["outings"] if outing["date"] and outing.get("places")
    )
    home = set(load_tables(tables_of(app, saved)).species_names())
    lists = trip_lists(app, row, trip_center(app, row))
    species = next((name for family, names in lists["families"] for name in names if name not in home), None)
    assert species, "the toy trip has no species the home area's tables lack"
    stop = outing["places"][-1]
    with_alerts(
        app,
        [
            {
                "species": species,
                "location_name": "Trip pier",
                "latitude": stop["latitude"],
                "longitude": stop["longitude"],
                "first_reported": made,
                "last_reported": made,
            }
        ],
        made,
    )
    line = wording.trip_alert_line(
        {
            "species": species,
            "place": "Trip pier",
            "verdict": wording.trip_chase_verdict({"kind": "coming", "day": outing["date"], "goes": True, "km": 0.0})[
                0
            ],
        }
    )
    note = wording.warning({"code": "alert_species_elsewhere", "species": species})
    assert note not in page_text(client.get("/year?plan=1"))  # (the week planned: the trip page reads its alerts)
    assert note not in page_text(client.get("/next?plan=1"))
    page = page_text(client.get("/trip/{}".format(row["number"])))
    assert wording.trip_alerts_heading() in page and line in page
    assert line in page_text(client.get("/trip/{}?print=1".format(row["number"])))  # the PDF's page
    # the same bird near home keeps the note: there it is the home area's rarity
    with_alerts(
        app,
        [{"species": species, "location": "Neighborhood Park", "first_reported": made, "last_reported": made}],
        made,
    )
    assert note in page_text(client.get("/year?plan=1"))


def test_a_trip_alerts_chance_is_never_below_the_trips_own_that_day():
    """A trip alert's chance is never below the trip's own chance for the bird that day at that stop."""
    from bigbird.website.alerts_page import own_chance_by_day, own_chances, trip_card

    outing = {
        "targets": [{"species": "Toy jay", "chance": 0.7}, {"species": "Toy wren", "chance": 0.2}],
        "alerts": [{"species": "Toy wren", "chance": 0.4}],
    }
    assert own_chances(outing) == {"Toy jay": 0.7, "Toy wren": 0.4}
    outings = [("2027-05-04", [], set(), own_chances(outing)), ("2027-05-05", [], set(), {})]
    assert own_chance_by_day(outings, "Toy jay") == {"2027-05-04": 0.7}
    card = {"success_by_day": [{"date": "2027-05-04", "chance": 0.25}]}
    trip = {"day": "2027-05-04", "goes": True, "km": 0.1, "own": own_chance_by_day(outings, "Toy jay")}
    assert trip_card(trip, dict(card))["chance"] == 0.7
    assert "Chance 70% that day." in wording.trip_chase_verdict(trip_card(trip, dict(card)))[1]
    assert trip_card(dict(trip, own={"2027-05-04": 0.1}), dict(card))["chance"] == 0.25  # the alert's own is larger
    assert trip_card(dict(trip, own={}), dict(card))["chance"] == 0.25
    # an outing that does not go there keeps the card's chance (the trip's own is for its own stops)
    assert trip_card(dict(trip, goes=False), dict(card))["chance"] == 0.25
    assert trip_card(dict(trip, kind="coming"), {"success_by_day": []})["chance"] == 0.7


# the same on the page: a bird the trip's outing that day already expects, alerted at its last stop the day before the trip
def test_an_alert_of_a_bird_the_trip_expects_shows_the_trips_chance(tmp_path, continent):
    from bigbird.website.alerts_page import coming_outings, own_chance_by_day
    from bigbird.wording.values import pct

    client, app = planned_site(tmp_path, continent)
    saved = read_saved(app.config["SETUP"])
    made = saved["year_plan"]["made"][:10]
    row = next(
        row for row in year_timeline(saved["year_plan"]["season"]) if row["kind"] == "trip" and row["first"] > made
    )
    eve = (datetime.date.fromisoformat(row["first"]) - datetime.timedelta(days=1)).isoformat()
    app.config["NOW"] = lambda: datetime.datetime.fromisoformat(eve + "T07:00")
    days = coming_outings(app, saved, row)
    date, places, _, chances = next(day for day in days if day[1] and day[3])
    species = max(chances, key=chances.get)
    stop = places[-1]
    with_alerts(
        app,
        [
            {
                "species": species,
                "location_name": "Trip pier",
                "latitude": stop["latitude"],
                "longitude": stop["longitude"],
                "first_reported": eve,
                "last_reported": eve,
            }
        ],
        eve,
    )
    text = page_text(client.get("/alerts?plan=1&alert=" + species.replace(" ", "+")))
    assert wording.trip_chase_verdict({"kind": "coming", "day": date, "goes": True, "km": 0.0})[0] in text
    found = [float(value) for value in re.findall(r"Chance (\d+)% that day", text)]
    assert own_chance_by_day(days, species)[date] == chances[species]
    own = float(pct(chances[species], False).strip("<>%"))  # as the page rounds it (pct shows at most 95%)
    assert found and all(value >= own for value in found), (found, own)
