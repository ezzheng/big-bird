"""The demo's moments (bigbird/website/demo.py) on the real tables: what a birder reads on them is true.

Each runs on a copy of its prepared setup, never data/my_setup.json.
"""

import datetime
import os
import tempfile

import pytest

from bigbird import wording
from bigbird.situation import DEFAULT_TABLES
from bigbird.tests.conftest import PROJECT_FOLDER
from bigbird.website import demo
from bigbird.website.app import create_app
from bigbird.website.my_setup import read_saved
from bigbird.website.year_plan import DEFAULT_CONTINENTAL
from tests.browser import start_demo_moment
from tests.test_website_layout import page_text

HAVE_DATA = os.path.exists(os.path.join(PROJECT_FOLDER, DEFAULT_TABLES)) and os.path.isdir(
    os.path.join(PROJECT_FOLDER, DEFAULT_CONTINENTAL)
)
pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        not HAVE_DATA,
        reason="needs data/tables/bay_area_2016_2025 and data/continental/aba_2016_2025 (built from the eBird Basic Dataset; README.md, Data)",
    ),
]


def moment_client(moment):
    folder = tempfile.mkdtemp()
    setup, _ = demo.prepare(moment, folder=folder, log=lambda text: None)
    day = datetime.date.fromisoformat(demo.MOMENTS[moment]["day"])
    app = create_app(
        DEFAULT_TABLES,
        setup,
        now=lambda: datetime.datetime.combine(day, datetime.time(9, 0)),
        continental=DEFAULT_CONTINENTAL,
    )
    return app.test_client(), read_saved(setup)


# On May 3 the plan made on Apr 30 is held, as a plan made during a trip would move the trip the birder is on. Year says
# when it was planned, that the rest of the year is planned again at home, and the footer says the same.
def test_year_on_a_trip_says_its_plan_is_held_until_home():
    client, saved = moment_client("on-trip")
    text = page_text(client.get("/year").get_data(as_text=True))
    assert "Planned " + wording.planned_before_trip(saved["year_plan"]["made"]) in text and "Updated " not in text
    assert saved["year_plan"]["made"].startswith(demo.MOMENTS["on-trip"]["plan_day"])
    assert "Big Bird plans the rest of your year again when you’re home." in text
    assert wording.year_plan_note(away={}) in text and wording.year_plan_note() not in text


# For a home outside every supported area (here Denver), Year and Next say so, naming the areas from
# bigbird/website/home_areas.py, and never blame the hour limit
def test_a_home_outside_every_area_is_told_why():
    import shutil

    from bigbird.website import home_areas
    from bigbird.website.my_setup import write_saved

    folder = tempfile.mkdtemp()
    setup = os.path.join(folder, "denver.json")
    shutil.copyfile(demo.TEMPLATE, setup)
    saved = read_saved(setup)
    saved["profile"]["home_latitude"], saved["profile"]["home_longitude"] = (
        39.74,
        -104.99,
    )  # downtown Denver, a city centre
    write_saved(setup, saved)
    app = create_app(
        DEFAULT_TABLES, setup, now=lambda: datetime.datetime(2027, 1, 5, 9), continental=DEFAULT_CONTINENTAL
    )
    client = app.test_client()
    line = wording.home_outside_line(home_areas.area_names(), home_areas.coming_names()).split(" [")[
        0
    ]  # the sentences before its link
    for url in ["/year?plan=1", "/next?plan=1"]:
        text = page_text(client.get(url).get_data(as_text=True))
        assert line in text, url
        assert "hour limit" not in text, url
    for name in home_areas.area_names():
        assert name in wording.home_outside_line(home_areas.area_names())
    # a Bay Area home (the demo template's own) gets no such line; Home area only, so no year plan is made here
    bay = os.path.join(folder, "bay.json")
    shutil.copyfile(demo.TEMPLATE, bay)
    saved = read_saved(bay)
    saved["where_you_bird"] = "home"
    write_saved(bay, saved)
    app = create_app(DEFAULT_TABLES, bay, now=lambda: datetime.datetime(2027, 1, 5, 9), continental=DEFAULT_CONTINENTAL)
    assert "so far. Your home is outside" not in app.test_client().get("/year?plan=1").get_data(as_text=True)


# A home in the Seattle area plans outings near home and trips from it, with no "outside" line. My Setup names the area
# and says its drives are estimated; the year's home stays are at the area's hubs.
def test_the_seattle_moment_plans_near_home_and_trips():
    from bigbird.website import home_areas

    client, saved = moment_client("seattle")
    area = next(area for area in home_areas.AREAS if area["id"] == "seattle")
    year = page_text(client.get("/year?plan=1").get_data(as_text=True))  # ?plan=1 plans the week near home now
    assert "so far. Your home is outside" not in year and "new birds expected by Dec 31" in year
    season = saved["year_plan"]["season"]
    assert any(stay["at_home"] for stay in season["stays"]) and any(not stay["at_home"] for stay in season["stays"])
    assert all(stay["at_home"] == (stay["hub"] in area["hubs"]) for stay in season["stays"])
    setup = page_text(client.get("/setup").get_data(as_text=True))
    assert wording.home_area_line(True, "the Seattle area", estimated=True) in setup
    assert client.get("/next?plan=1").status_code == 200 and client.get("/alerts?plan=1").status_code == 200


# Before and during the trip, Next's Then line names the row Year shows, with Year's dates
@pytest.mark.parametrize("moment", ["trip-week", "on-trip"])
def test_after_that_has_years_dates(moment):
    import re
    from html import unescape

    client, _ = moment_client(moment)
    nxt = client.get("/next").get_data(as_text=True)
    found = re.search(r'<p class="after-that"><span class="label">[^<]*</span> (.*?)</p>', nxt)
    assert found, "Next has no Then line"
    line = found.group(1)
    # only the trip's name (or the outings near home) is the link
    links = re.findall(r'<a href="[^"#]*#([^"]+)">(.*?)</a>', line)
    assert len(links) >= 1 and all(
        " trip" not in name and "," not in name.replace(", with a stop in ", " ") for _, name in links
    ), links
    row, text = links[0][0], unescape(re.sub(r"<[^>]+>", "", line))
    # "your South Texas, with a stop in Indiana trip starts tomorrow, May 1–7", "1 outing near home, <Year's dates>", or a
    # week with a trip in it as Year has it, "<dates>: ..."
    if ": " in text:
        dates = text.split(": ")[0]
    else:
        dates = re.search(r"(?:near home|trip|today|tomorrow|days|weeks), (.+)$", text).group(1)
    year = client.get("/year").get_data(as_text=True)
    if row.startswith("t"):  # a trip: its own dates, as Year's week row lists the trip
        assert dates in unescape(year), (moment, row, dates)
        return
    shown = re.search(r'id="{}".*?<span class="row-dates">(.*?)</span>'.format(re.escape(row)), year, re.S)
    assert shown and unescape(shown.group(1)) == dates, (moment, row, dates, shown and shown.group(1))


# Chrome prints the trip-week moment's trip 1. The PDF's text has the trip's places, none of the planner's words, and
# keeps the wording rules: no semicolon, exclamation mark, em dash or straight apostrophe outside eBird's own names, and
# none of the forbidden words.
def test_the_trip_pdf_keeps_the_vocabulary_and_the_wording_rules():
    import io
    import re

    pypdf = pytest.importorskip("pypdf")
    from bigbird.tests.test_wording import FORBIDDEN_WORDS
    from bigbird.website.trip_page import chrome_pdf
    from bigbird.wording.vocabulary import internal_words

    address, copy, server = start_demo_moment("trip-week", tempfile.mkdtemp())
    try:
        pdf = chrome_pdf(address + "/trip/1?print=1")
    finally:
        server.shutdown()
    if pdf is None:
        pytest.skip("Chrome could not print here")
    text = " ".join(page.extract_text() for page in pypdf.PdfReader(io.BytesIO(pdf)).pages)
    text = re.sub(r"\s+", " ", text)
    saved = read_saved(copy)
    from bigbird.website.year_page import year_timeline

    trip = [row for row in year_timeline(saved["year_plan"]["season"]) if row["kind"] == "trip"][0]
    assert len(text) > 200, text
    assert internal_words(text) == [], internal_words(text)
    # eBird's own names may hold any mark ("TX48—Bahia Grande", "Couch's Kingbird"), so each numbered stop ("1.2 <name>" up
    # to the next stop, map link, outing, flight or the end) and each possessive in a species name are taken out first
    own = re.sub(r"\b\d+\.\d+ .*?(?= \d+\.\d+ | Open in Google Maps| Outing \d+ | Flight |$)", "STOP", text)
    own = re.sub(r"\b[A-Z][a-z]+'s\b", "SPECIES", own)
    own = re.sub(r"\bGreat (?=[A-Z])", "SPECIES ", own)  # Great Kiskadee, Great Egret: a species' name, not our word
    assert ";" not in own and "!" not in own and wording.EM_DASH not in own, own
    assert "'" not in own, [own[max(0, i - 30) : i + 30] for i in [m.start() for m in re.finditer("'", own)]]
    lower = own.lower()
    assert [word for word in FORBIDDEN_WORDS if word.strip() != "point" and word in lower] == []
    assert all(stay["hub_name"] in text for stay in trip["stay_data"]), [stay["hub_name"] for stay in trip["stay_data"]]


# In each demo moment, the trip's new birds on its page and its print view are the number Year gives the trip, and any
# other count on Year is labelled
@pytest.mark.parametrize("moment", ["january", "trip-week", "on-trip"])
def test_one_number_per_trip(moment):
    import re

    client, _ = moment_client(moment)
    pages = {
        path: page_text(client.get(path).get_data(as_text=True)) for path in ["/trip/1", "/trip/1?print=1", "/year"]
    }
    found = re.search(r"New birds (About [\d.]+)", pages["/trip/1"])
    if moment == "on-trip":  # on the trip its page is Next's day view: the trip's rest is labelled
        assert "Rest of this trip About" in pages["/trip/1"]
        return
    number = found.group(1)
    assert "New birds {}".format(number) in pages["/trip/1?print=1"]
    year = pages["/year"]
    whole = [m.group(1) for m in re.finditer(r"(About [\d.]+) new birds on the whole trip", year)]
    first_trip = year.split("The whole trip is May 1–7")[1][:300] if "The whole trip is May 1–7" in year else ""
    assert "{} new birds on the whole trip".format(number) in first_trip, (number, first_trip)
    assert all(
        re.search(
            r"{} new birds on the whole trip\. (About [\d.]+|Under 1|None|All) of them counts? in this week’s number\.".format(
                w
            ),
            year,
        )
        for w in whole
    )
    # a week row with a trip labels its number as the week's, so it is not read as the trip's
    html = client.get("/year").get_data(as_text=True)
    rows = re.findall(
        r'class="what-long">[^<]*trip \((?:\d+ of )?\d+ days\)[^<]*</span>.*?<span class="row-new">([^<]*)</span>', html
    )
    assert rows and all(re.search(r" new birds? this week$", text) for text in rows), rows


# A trip day's first visit plans the rest of the trip at the hotspot level once and saves it. A reload reads it, and
# planning the rest of the trip again with nothing new gives the same numbers. The first visit's planning time is kept
# in app.config["TRIP_DAY_SECONDS"].
def test_a_trip_day_has_one_model():
    import re

    folder = tempfile.mkdtemp()
    setup, _ = demo.prepare("on-trip", folder=folder, log=lambda text: None)
    day = datetime.date.fromisoformat(demo.MOMENTS["on-trip"]["day"])
    app = create_app(
        DEFAULT_TABLES,
        setup,
        now=lambda: datetime.datetime.combine(day, datetime.time(9, 0)),
        continental=DEFAULT_CONTINENTAL,
    )
    client = app.test_client()

    def numbers():
        text = page_text(client.get("/next").get_data(as_text=True))
        return re.search(r"New birds today (About [\d.]+|No outing) Rest of this trip (About [\d.]+)", text).groups()

    first = numbers()
    assert read_saved(setup)["trip_replan"]["made"] == day.isoformat()
    seconds = app.config.get("TRIP_DAY_SECONDS")
    assert seconds is not None and seconds < 60, seconds
    print("trip day planned in {:.1f} s".format(seconds))
    assert numbers() == first  # a reload: the saved plan
    client.post("/next", data={"action": "replan"})
    assert numbers() == first, (first, numbers())  # an update with nothing new: the same plan
