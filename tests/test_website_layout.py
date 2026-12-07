"""The website on the real demo, in a headless browser: every page shows the --json numbers, one bird on one day has one
chance everywhere, and nothing jumps.

The layout tests run in headless Chrome and, when Playwright's WebKit is installed, in WebKit (a stand-in for Safari), at
1280 px and 390 px, with classic 15 px scrollbars (an overlay scrollbar takes no room, so the shift it causes could not be
seen), starting from the middle of the page. They open and close every expandable part, type into every picker's filter
box, flip the theme, and do what loads a page or a part of one, and fail if anything outside the changed part moves by
more than 1 px.
"""

import os
import re
import subprocess
import sys
import tempfile
import time

import pytest

from bigbird import screens, wording
from bigbird.inputs import UserProfile
from bigbird.situation import DEFAULT_TABLES
from bigbird.tests.conftest import PROJECT_FOLDER
from bigbird.website.app import create_app
from bigbird.website.my_setup import from_files, profile_and_situation, write_saved
from tests.browser import (
    AT_RAVENSWOOD,
    NOW,
    TWO_OUTINGS,
    classic_scrollbars,
    start_browser,
    start_demo_moment,
    start_website,
)

TABLES = os.path.join(PROJECT_FOLDER, DEFAULT_TABLES)
SITUATIONS = os.path.join(PROJECT_FOLDER, "data", "situations")
HAVE_DATA = os.path.exists(TABLES) and os.path.exists(SITUATIONS)
pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        not HAVE_DATA,
        reason="needs data/tables/bay_area_2016_2025 (built from the eBird Basic Dataset; README.md, Data) and data/situations/ (the demo situation files, which are not shared)",
    ),
]
DEMOS = [
    ("experiments/profiles/stanford_car_two_outings.json", "real_2025_11_10.json"),
    ("bigbird/demo/profile.json", "real_2025_11_10.json"),
    ("experiments/profiles/stanford_car_budget.json", "real_2025_11_10_budget.json"),
]


def page_text(body):
    main = re.sub(r"<script.*?</script>", " ", body.split("<main>")[1].split("</main>")[0], flags=re.S)
    text = re.sub(r"<[^>]+>", " ", main).replace("&#39;", "'").replace("&amp;", "&")
    return re.sub(r"\s+", " ", text)


def demo_site(tmp_path, profile, situation):
    """A test client on a copy of a demo, and the plan it makes: (client, situation_info, week_plan)."""
    saved = from_files(os.path.join(PROJECT_FOLDER, profile), os.path.join(SITUATIONS, situation), NOW.date())
    setup_file = str(tmp_path / "my_setup.json")
    write_saved(setup_file, saved)
    client = create_app(TABLES, setup_file, now=lambda: NOW).test_client()
    profile_values, situation_values = profile_and_situation(saved, NOW.date())
    return (client,) + screens.plan_with(TABLES, UserProfile(profile_values), situation_values)


@pytest.mark.parametrize("profile, situation", DEMOS)
def test_every_page_shows_the_json_numbers_on_the_demo(tmp_path, profile, situation):
    client, info, plan = demo_site(tmp_path, profile, situation)
    data = screens.weekend(info, plan)
    week = page_text(client.get("/year?plan=1&open=now").get_data(as_text=True))  # this week's row of Year
    if data["kind"] == "outing":
        assert wording.about_birds(data["expected_this_week"]) in week
    else:
        assert wording.no_outing(data)[0] in week
    listed = page_text(client.get("/alerts?plan=1").get_data(as_text=True))  # the alerts and their verdicts: Alerts
    for alert in data["alerts"]:
        assert alert["species"] in listed and wording.alert_in_plan(alert["verdict"]) in listed
    for url in ["/next?plan=1", "/alerts?plan=1", "/setup", "/about"]:
        assert client.get(url).status_code == 200, url
    for alert in data["alerts"]:
        card = screens.chase(info, plan, alert["species"], None)["cards"][0]
        text = page_text(
            client.get("/alerts?plan=1&alert=" + alert["species"].replace(" ", "+")).get_data(as_text=True)
        )
        assert wording.chase_verdict(card["verdict"])[0] in text


@pytest.mark.parametrize("profile, situation", DEMOS)
def test_one_bird_one_day_one_chance_on_the_demo(tmp_path, profile, situation):
    client, info, plan = demo_site(tmp_path, profile, situation)
    data = screens.weekend(info, plan)
    week = page_text(client.get("/year?plan=1&open=now").get_data(as_text=True))
    for outing in data["outings"] + data["also_good"]:
        for here in outing["alerts_here"]:
            card = screens.chase(info, plan, here["species"])["cards"][0]
            by_day = dict((entry["date"], entry["chance"]) for entry in card["success_by_day"])
            assert abs(here["chance"] - by_day[outing["day"]]) < 1e-12
            listed = [alert for alert in data["alerts"] if alert["species"] == here["species"]]
            if listed and listed[0]["day"] == outing["day"]:
                assert abs(listed[0]["chance"] - here["chance"]) < 1e-12
            shown_as_card = outing in data["outings"] or (
                data["kind"] == "stay home" and outing is data["also_good"][0]
            )
            if shown_as_card:
                assert "{} {}".format(here["species"], wording.pct(here["chance"], False)) in week


# The watched parts of a page as {name: [x, y, width, height]} (None when not on the page), and the scroll position.
# `summary` is the summary of the part being opened, or a picker's filter box.
MEASURE = """(summary) => {
  function box(element) { if (!element) return null; var r = element.getBoundingClientRect();
    return [r.x + window.scrollX, r.y + window.scrollY, r.width, r.height].map(function (v) { return Math.round(v * 10) / 10; }); }
  var details = summary && summary.tagName === "SUMMARY" ? summary.parentElement : null;
  var above = details ? details.previousElementSibling : null;
  var picker = summary && summary.tagName === "INPUT" ? summary.closest(".picker") : null;
  return {band: box(document.querySelector(".band")), tabs: box(document.querySelector("nav")), main: [box(document.querySelector("main"))[0], 0, box(document.querySelector("main"))[2], 0],
          map: box(document.querySelector("#map")), side: box(document.querySelector(".col-side")),
          summary: box(summary), above: box(above), picker: box(picker),
          after: box(picker ? picker.nextElementSibling || picker.parentElement.nextElementSibling : null),
          scroll: [window.scrollX, window.scrollY], opened: details ? box(details)[3] : 0};
}"""


def moved(before, after):
    """The parts that moved by more than 1 px between two measurements.

    A part below the opened one may move straight down by exactly the opened part's change in height. Nothing may move
    sideways, resize, or move otherwise.
    """
    changes = []
    growth = after["opened"] - before["opened"]
    for name in before:
        if name == "opened":
            continue
        if (before[name] is None) != (after[name] is None):
            changes.append(name)
            continue
        if before[name] is None:
            continue
        expected = list(before[name])
        if (
            name not in ["scroll", "summary", "above", "band", "tabs", "main"]
            and before["summary"] is not None
            and before[name][1] > before["summary"][1]
        ):
            expected[1] += growth
        if any(abs(a - b) > 1 for a, b in zip(expected, after[name])):
            changes.append("{} {} -> {}".format(name, before[name], after[name]))
    return changes


ENGINES = ["chrome", "webkit"]
DEVICES = {}  # Playwright's emulated devices, filled by the fixture


def hold_off_idle_sleep():
    """Keep macOS from idle sleep while a browser runs; caffeinate -i -w ends with this test process.

    With the display off and nothing holding off idle sleep, WebKit has refused clicks for 30 s ("<html> intercepts pointer
    events"), as if it hit-tested at an old scroll position.
    """
    if sys.platform != "darwin":
        return None
    try:
        return subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
    except OSError:
        return None


@pytest.fixture(scope="module", params=ENGINES)
def browser_and_sites(request):
    awake = hold_off_idle_sleep()
    try:
        playwright, browser = start_browser(request.param)
    except Exception as error:  # no Playwright, no Chrome, or WebKit not installed on this computer
        pytest.skip("no headless {}: {}".format(request.param, error))
    folder = tempfile.mkdtemp()
    files = (os.path.join(PROJECT_FOLDER, TWO_OUTINGS[0]), os.path.join(PROJECT_FOLDER, TWO_OUTINGS[1]))
    demo, demo_server = start_website(files, folder)
    at, at_server = start_website(files, folder, today=AT_RAVENSWOOD)
    DEVICES.update(playwright.devices)
    yield browser, {"demo": demo, "at": at}
    demo_server.shutdown()
    at_server.shutdown()
    browser.close()
    playwright.stop()
    if awake is not None:
        awake.terminate()


@pytest.mark.parametrize("width", [1280, 390])
@pytest.mark.parametrize(
    "site, path",
    [
        ("demo", "/year?plan=1&open=now"),
        ("demo", "/next?plan=1"),
        ("at", "/next?plan=1"),
        ("demo", "/setup"),
        ("demo", "/alerts?plan=1&alert=Rusty+Blackbird"),
    ],
)
def test_opening_closing_and_filtering_move_nothing_else(browser_and_sites, width, site, path):
    browser, sites = browser_and_sites
    if (browser.browser_type.name, site, path, width) == ("webkit", "demo", "/year?plan=1&open=now", 1280):
        pytest.skip("Year reloads itself while the trips preview is worked out (README, Future work)")
    page = open_in_the_middle(browser, sites[site] + path, width)
    problems = layout_problems(page)
    page.close()
    assert problems == [], "\n".join(problems)


@pytest.fixture(scope="module")
def trip_sites():
    """{"on-trip": address, "trip-week": address}: the demo with trips on a day of its first trip and the day before it."""
    folder = tempfile.mkdtemp()
    found, servers = {}, []
    for moment in ["on-trip", "trip-week"]:
        address, _, server = start_demo_moment(moment, folder)
        found[moment] = address
        servers.append(server)
    yield found
    for server in servers:
        server.shutdown()


TRIP_PAGES = [("on-trip", "/next"), ("trip-week", "/trip/1")]


@pytest.mark.parametrize("width", [1280, 390])
def test_a_booked_day_marked_busy_names_the_trip_it_unbooks(browser_and_sites, trip_sites, width):
    """Before anything is saved, the line under the calendar names the trip Save unbooks; As usual again takes it away."""
    browser, _ = browser_and_sites
    page = browser.new_page(viewport={"width": width, "height": 900})
    page.goto(trip_sites["trip-week"] + "/setup", wait_until="networkidle", timeout=120000)
    day = page.locator(".cal-day[data-booked]:not([disabled])").first
    trip = day.get_attribute("data-booked")
    line = page.locator('.cal-unbook[data-trip="{}"]'.format(trip))
    while not day.is_visible():
        page.locator(".cal-next").click()
    assert not line.is_visible() and page.locator('input[name="calendar_unbook"]').input_value() == ""
    day.click()  # Busy, the first mark
    assert day.get_attribute("data-state") == "busy" and line.is_visible()
    assert line.inner_text().startswith("Saving unbooks your ") and line.inner_text().endswith(
        ", and plans the year again."
    )
    assert page.locator('input[name="calendar_unbook"]').input_value() == trip
    time.sleep(0.8)  # in view, above the unsaved-changes bar (a phone too)
    assert page.evaluate(
        "document.querySelector('.cal-unbook:not([hidden])').getBoundingClientRect().bottom <= "
        "document.querySelector('.save-bar').getBoundingClientRect().top"
    )
    page.locator('input[name="calendar_mark"][value="usual"]').check()
    day.click()  # As usual again: the line goes, the trip stays booked
    assert not line.is_visible() and page.locator('input[name="calendar_unbook"]').input_value() == ""
    assert re.search(r"Trip \d+$", day.inner_text())  # its trip's mark again (back-to-back trips read apart)
    page.close()


# each folded day, each flight line, every More and the update form; the sticky map included
@pytest.mark.parametrize("width", [1280, 390])
@pytest.mark.parametrize("site, path", TRIP_PAGES)
def test_the_trip_pages_move_nothing_else(browser_and_sites, trip_sites, width, site, path):
    browser, _ = browser_and_sites
    page = open_in_the_middle(browser, trip_sites[site] + path, width)
    problems = layout_problems(page)
    page.close()
    assert problems == [], "\n".join(problems)


# On a laptop the trip map is square at its column's width (or shorter, capped by the window), never as tall as the page,
# and opening the last More leaves it where it is on the screen. On a phone it is 260 px tall, above the days.
MAP_BOX = "() => { var r = document.querySelector('#map').getBoundingClientRect(); return [r.top, r.width, r.height, innerHeight]; }"


@pytest.mark.parametrize("site, path", TRIP_PAGES)
def test_the_trip_map_keeps_its_shape_and_place(browser_and_sites, trip_sites, site, path):
    browser, _ = browser_and_sites
    page = open_in_the_middle(browser, trip_sites[site] + path, 1280)
    top, width, height, window = page.evaluate(MAP_BOX)
    assert height <= width + 1 and height <= window - 300 + 1, (width, height, window)
    page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
    time.sleep(0.4)
    last = page.query_selector_all(".trip-days details:not(.maplibregl-ctrl-attrib) > summary")
    last = [summary for summary in last if summary.is_visible()][-1]
    before = page.evaluate(MAP_BOX)
    last.click()
    time.sleep(0.6)
    after = page.evaluate(MAP_BOX)
    page.close()
    assert abs(before[0] - after[0]) <= 1 and abs(before[2] - after[2]) <= 1, (before, after)
    phone = open_in_the_middle(browser, trip_sites[site] + path, 390)
    shape = phone.evaluate(
        "() => { var map = document.querySelector('#map').getBoundingClientRect(); "
        "var days = document.querySelector('.trip-days').getBoundingClientRect(); return [map.height, map.bottom <= days.top + 1]; }"
    )
    phone.close()
    assert abs(shape[0] - 340) <= 1 and shape[1], shape  # the size of the other pages' maps


# A browser keeps about 16 WebGL maps alive and blanks the oldest. With every week of Year opened, no map has lost its
# context, at most a screenful's maps are alive, and the week scrolled into view has every tile of its map loaded.
LIVE_MAPS = """() => Array.from(document.querySelectorAll('details.week-row[data-map] .map-box, details.week-row[data-map] [id^="map-"]'))
  .filter(box => box.bigbirdMap).map(box => { const c = box.querySelector('canvas');
    const g = c && (c.getContext('webgl2') || c.getContext('webgl'));
    return {id: box.id, lost: g ? g.isContextLost() : true, tiles: box.bigbirdMap.loaded() && box.bigbirdMap.areTilesLoaded()}; })"""


def test_an_opened_weeks_map_has_its_tiles(browser_and_sites, trip_sites):
    browser, _ = browser_and_sites
    page = browser.new_page(viewport={"width": 390, "height": 900})
    page.goto(trip_sites["trip-week"] + "/year", wait_until="networkidle", timeout=240000)
    page.evaluate("() => Array.from(document.querySelectorAll('details')).forEach(d => d.open = true)")
    rows = page.evaluate("() => Array.from(document.querySelectorAll('details.week-row[data-map]')).map(r => r.id)")
    assert len(rows) > 16
    for row in rows[::4] + rows[-1:]:  # down the year, as a reader scrolls
        page.evaluate("id => document.getElementById('map-' + id).scrollIntoView({block: 'center'})", row)
        time.sleep(0.5)
    live = page.evaluate(LIVE_MAPS)
    assert 1 <= len(live) <= 12 and not any(m["lost"] for m in live), live
    if page.evaluate("navigator.onLine"):
        deadline = time.time() + 30
        while time.time() < deadline and not all(m["tiles"] for m in page.evaluate(LIVE_MAPS)):
            time.sleep(1)
        shown = page.evaluate(LIVE_MAPS)
        assert ("map-" + rows[-1]) in [m["id"] for m in shown] and all(m["tiles"] for m in shown), shown
    page.close()


# Closing and opening this week's tall row, read from its middle, must not let the browser's scroll anchoring hold on to a
# part below the row and scroll by the row's change in height (place.js turns anchoring off while a part opens or closes).
THIS_WEEK_TOGGLE = """async () => {
  const sleep = ms => new Promise(done => setTimeout(done, ms));
  const row = document.querySelector('details.week-row.now');
  const summary = row.querySelector(':scope > summary');
  row.scrollIntoView({block: 'center'}); await sleep(400);
  const out = [];
  for (const step of ['close', 'open']) {
    const scroll = window.scrollY, top = summary.getBoundingClientRect().top;
    summary.click(); await sleep(800);
    out.push([step, Math.round(Math.abs(window.scrollY - scroll)), Math.round(Math.abs(summary.getBoundingClientRect().top - top)), row.open]);
  }
  return out;
}"""


@pytest.mark.parametrize("width", [1280, 390])
@pytest.mark.parametrize("site, path", [("trip-week", "/year?open=now"), ("demo", "/year?plan=1&open=now")])
def test_closing_this_weeks_row_keeps_its_summary_in_place(browser_and_sites, trip_sites, width, site, path):
    browser, sites = browser_and_sites
    address = (trip_sites[site] if site in trip_sites else sites[site]) + path
    page = browser.new_page(viewport={"width": width, "height": 900})
    classic_scrollbars(page)
    page.goto(address, wait_until="networkidle", timeout=240000)
    page.evaluate("document.fonts.ready")
    time.sleep(1.0)
    steps = page.evaluate(THIS_WEEK_TOGGLE)
    page.close()
    assert [step[3] for step in steps] == [False, True], steps
    assert [step for step in steps if step[1] > 1 or step[2] > 1] == [], steps


@pytest.mark.parametrize("width", [1280, 390])
def test_closing_the_last_part_keeps_the_view(browser_and_sites, trip_sites, width):
    """Closing Add an alert at the foot of Alerts, with no alerts, must not let the shorter page pull the view up."""
    browser, _ = browser_and_sites
    page = browser.new_page(viewport={"width": width, "height": 900})
    page.goto(trip_sites["trip-week"] + "/alerts", wait_until="networkidle", timeout=240000)
    opened = [s for s in page.query_selector_all("details[open] > summary") if s.is_visible()]
    assert opened, "Alerts opens Add an alert when there is no alert"
    page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
    time.sleep(0.4)
    summary = opened[-1]
    before = page.evaluate("[window.scrollY, 0]")
    where = summary.evaluate("s => s.getBoundingClientRect().top")
    summary.evaluate("s => s.click()")  # as the page sees a click; Playwright's own would scroll the summary into view
    time.sleep(0.8)
    after = page.evaluate("[window.scrollY, 0]")
    moved = summary.evaluate("s => s.getBoundingClientRect().top")
    page.close()
    assert abs(after[0] - before[0]) <= 1 and abs(moved - where) <= 1, (before, after, where, moved)


# An "i" inside a line of text has its circle's centre within 1 px of the middle of that text's capitals. An "i" that is a
# flex item beside a link or a choice is placed by align-items: center and is not measured here.
INFO_OFFSETS = """() => Array.from(document.querySelectorAll('.info')).map(info => {
  const host = info.parentElement; const style = getComputedStyle(host);
  if (style.display.includes('flex')) return null;
  const circle = info.querySelector('.info-btn span').getBoundingClientRect();
  if (!circle.height) return null;
  const mark = document.createElement('span'); mark.style.cssText = 'display:inline-block;width:0;height:0;vertical-align:baseline';
  info.before(mark); const baseline = mark.getBoundingClientRect().top; mark.remove();
  const ctx = document.createElement('canvas').getContext('2d'); ctx.font = style.fontWeight + ' ' + style.fontSize + ' ' + style.fontFamily;
  const cap = ctx.measureText('H').actualBoundingBoxAscent;
  return [host.tagName + ' ' + host.textContent.trim().slice(0, 30), circle.top + circle.height / 2 - (baseline - cap / 2)];
}).filter(Boolean)"""


@pytest.mark.parametrize("width", [1280, 390])
def test_the_info_icon_sits_on_the_middle_of_its_text(browser_and_sites, width):
    browser, sites = browser_and_sites
    found = []
    for path in ["/year?plan=1&open=now", "/setup"]:
        page = open_in_the_middle(browser, sites["demo"] + path, width)
        found += page.evaluate(INFO_OFFSETS)
        page.close()
    assert found, "no inline i icon on Year's row of this week or My Setup"
    assert [(where, round(offset, 1)) for where, offset in found if abs(offset) > 1.0] == []


# Emulated phones (touch, their screen, pixel ratio and user agent), portrait and landscape, and a 320 px phone. With
# every part open a page has no sideways scroll, no text under 14 px, every input at 16 px or more (Safari zooms in on a
# smaller one) and every control at least 44 x 44 px; opening and closing a part moves nothing else.
PHONES = [
    ("iPhone 13", "webkit", "portrait"),
    ("iPhone 13", "webkit", "landscape"),
    ("Pixel 7", "chromium", "portrait"),
    ("Pixel 7", "chromium", "landscape"),
    ("Pixel 7", "chromium", "320 px"),
]
CONTROLS = [
    "button",
    "a.btn",
    "summary",
    ".day-btn span",
    ".pick",
    "label.choice",
    "nav a",
    ".days a",
    ".maplibregl-ctrl-group button",
    "a.alert-row",
    ".step-links a",
    "footer > p > a",
]
PHONE_CHECKS = """(controls) => {
  var problems = [];
  if (document.documentElement.scrollWidth > document.documentElement.clientWidth + 1)
    problems.push('sideways scroll: ' + document.documentElement.scrollWidth + ' px wide');
  function shown(element) { var r = element.getBoundingClientRect(); var style = getComputedStyle(element);
    return r.width > 0 && r.height > 0 && style.visibility !== 'hidden' && !element.closest('[hidden]'); }
  var walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) { var parent = walker.currentNode.parentElement;
    if (walker.currentNode.textContent.trim() === '' || !parent || !shown(parent) || parent.closest('svg, script, style')) continue;
    var size = parseFloat(getComputedStyle(parent).fontSize);
    if (size < 14 - 0.01) problems.push('text at ' + size + ' px: ' + walker.currentNode.textContent.trim().slice(0, 30)); }
  document.querySelectorAll('input:not([type=checkbox]):not([type=radio]):not([type=hidden]), select, textarea').forEach(function (field) {
    var size = parseFloat(getComputedStyle(field).fontSize);
    if (size < 16) problems.push('a field at ' + size + ' px: ' + (field.name || field.className)); });
  controls.forEach(function (selector) { document.querySelectorAll(selector).forEach(function (element) {
    if (!shown(element)) return; var r = element.getBoundingClientRect();
    if (r.width < 44 - 0.5 || r.height < 44 - 0.5)
      problems.push(selector + ' ' + Math.round(r.width) + ' x ' + Math.round(r.height) + ': ' + element.textContent.trim().slice(0, 20)); }); });
  return Array.from(new Set(problems));
}"""


@pytest.mark.parametrize("device, engine, orientation", PHONES)
@pytest.mark.parametrize(
    "site, path",
    [
        ("demo", "/year?plan=1&open=now"),
        ("at", "/next?plan=1"),
        ("demo", "/next?plan=1"),
        ("demo", "/alerts?plan=1&alert=Rusty+Blackbird"),
        ("demo", "/setup"),
    ],
)
def test_on_phones(browser_and_sites, device, engine, orientation, site, path):
    browser, sites = browser_and_sites
    if browser.browser_type.name != engine:
        pytest.skip("{} runs in {}".format(device, engine))
    settings = dict(DEVICES[device])
    width, height = settings["viewport"]["width"], settings["viewport"]["height"]
    if orientation == "landscape":
        settings["viewport"] = {"width": height, "height": width}
    if orientation == "320 px":
        settings["viewport"] = {"width": 320, "height": 640}
    context = browser.new_context(**settings)
    page = context.new_page()
    page.goto(sites[site] + path, wait_until="networkidle", timeout=120000)
    page.evaluate("document.fonts.ready")
    time.sleep(1.0)
    problems = layout_problems(page)
    page.evaluate(
        "document.querySelectorAll('details:not(.maplibregl-ctrl-attrib)').forEach(function (part) { part.open = true; })"
    )
    time.sleep(0.6)
    problems += page.evaluate(PHONE_CHECKS, CONTROLS)
    context.close()
    assert problems == [], "\n".join(problems)


def layout_problems(page):
    """What moves when every part opens and closes, every filter box is typed into, and the theme changes, as lines."""
    problems = []
    # every expandable part, opened and closed
    for summary in page.query_selector_all("details:not(.maplibregl-ctrl-attrib) > summary"):
        if not summary.is_visible():
            continue
        summary.evaluate("(summary) => summary.scrollIntoView({block: 'center'})")  # never under the sticky band
        time.sleep(0.3)
        before = page.evaluate(MEASURE, summary)
        summary.click()
        timing = page.evaluate(
            "(summary) => summary.parentElement.getAnimations().map(function (animation) { "
            "var t = animation.effect.getTiming(); return [t.duration, t.easing]; })",
            summary,
        )
        same = len(timing) == 1 and 180 <= timing[0][0] <= 360 and timing[0][1] == "cubic-bezier(0.2, 0, 0, 1)"
        if not same:  # one animation, the same everywhere (place.js): 180 ms, longer for a tall part
            problems.append(
                "{} opens with {}, not the one 180-360 ms decelerate animation".format(
                    summary.inner_text().strip(), timing
                )
            )
        time.sleep(0.6)  # the animation (at most 360 ms), and the map if it is drawn
        opened = page.evaluate(MEASURE, summary)
        summary.click()
        time.sleep(0.5)
        closed = page.evaluate(MEASURE, summary)
        for label, after in [("open", opened), ("closed again", closed)]:
            for change in moved(before, after):
                problems.append("{} {}: {}".format(summary.inner_text().strip(), label, change))
    # every picker's filter box (all parts open, so every picker is on the page), typed into and cleared
    page.evaluate(
        "document.querySelectorAll('details:not(.maplibregl-ctrl-attrib)').forEach(function (part) { part.open = true; })"
    )
    time.sleep(0.6)
    for box in page.query_selector_all(".pick-filter"):
        if not box.is_visible():
            continue
        box.scroll_into_view_if_needed()
        box.focus()
        time.sleep(0.2)
        before = page.evaluate(MEASURE, box)
        for typed in ["park", "zzzz", ""]:  # some match, none match, all again
            box.fill(typed)
            time.sleep(0.5)  # the 120 ms pause, and /find
            for change in moved(before, page.evaluate(MEASURE, box)):
                problems.append("filter {!r}: {}".format(typed, change))
    page.evaluate("document.activeElement && document.activeElement.blur()")  # the keyboard down again (a phone)
    # the theme switch changes colours only
    page.evaluate("window.scrollTo(0, 0)")
    time.sleep(0.3)
    before = page.evaluate(MEASURE, None)
    page.click(".theme")
    time.sleep(0.8)
    for change in moved(before, page.evaluate(MEASURE, None)):
        problems.append("theme switch: " + change)
    return problems


# On Next, the hotspot dots are hidden until a tap in "You are at". "Somewhere else" hides them, "At a hotspot" brings them
# back, and closing "Update today" hides them until "You are at" is used again.
DOTS = """() => { const map = document.getElementById('map').bigbirdMap;
  return map && map.getLayer('hotspots') ? map.getLayoutProperty('hotspots', 'visibility') || 'visible' : null; }"""


@pytest.mark.parametrize("site", ["demo", "at"])
def test_the_hotspot_dots_show_once_a_hotspot_is_being_chosen(browser_and_sites, site):
    browser, sites = browser_and_sites
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.goto(sites[site] + "/next?plan=1", wait_until="networkidle", timeout=120000)
    deadline = time.time() + 30
    while page.evaluate(DOTS) is None and time.time() < deadline:
        time.sleep(0.5)
    if page.evaluate(DOTS) is None:
        page.close()
        pytest.skip("the map did not load (offline?)")
    assert page.evaluate(DOTS) == "none"
    panel = page.locator("#today-change")
    if site == "at":
        panel.locator("> summary").click()
        time.sleep(0.6)
        assert page.evaluate(DOTS) == "none"  # "Update today" open, nothing chosen yet
    filter_box = page.locator(".where-hotspot .pick-filter")
    filter_box.scroll_into_view_if_needed()
    filter_box.click()
    assert page.evaluate(DOTS) == "visible"
    page.check('input[name="at_where"][value="place"]')
    assert page.evaluate(DOTS) == "none"
    page.check('input[name="at_where"][value="hotspot"]')
    assert page.evaluate(DOTS) == "visible"
    if site == "at":
        panel.locator("> summary").click()
        time.sleep(0.8)
        assert page.evaluate(DOTS) == "none"
        panel.locator("> summary").click()
        time.sleep(0.8)
        assert page.evaluate(DOTS) == "none"  # open again: hidden until "You are at" is used again
    page.close()


def test_reduced_motion_opens_at_once(browser_and_sites):
    browser, sites = browser_and_sites
    page = browser.new_page(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
    page.goto(sites["demo"] + "/year?plan=1&open=now", wait_until="networkidle", timeout=120000)
    for summary in page.query_selector_all("details:not(.maplibregl-ctrl-attrib) > summary"):
        if not summary.is_visible():
            continue
        summary.evaluate("(summary) => summary.scrollIntoView({block: 'center'})")
        was = page.evaluate("(summary) => summary.parentElement.open", summary)  # this week's row starts open
        summary.click()
        assert page.evaluate(
            "(summary) => [summary.parentElement.open, summary.parentElement.getAnimations().length]", summary
        ) == [not was, 0]
        summary.click()
        assert page.evaluate("(summary) => summary.parentElement.open", summary) is was
    page.close()


def open_in_the_middle(browser, address, width, height=900):
    """A page in a new tab with classic scrollbars, ready (fonts, the map), scrolled to the middle."""
    page = browser.new_page(viewport={"width": width, "height": height})
    classic_scrollbars(page)
    page.goto(address, wait_until="networkidle", timeout=120000)
    # a home-only Year fetches itself every 15 s until its trips preview is planned (30-70 s cold); wait for it
    if page.locator('.trips-preview[role="status"]').count():
        page.wait_for_selector('.trips-preview[role="status"]', state="detached", timeout=300000)
    page.evaluate("document.fonts.ready")
    time.sleep(1.0)
    page.evaluate("window.scrollTo(0, Math.round((document.documentElement.scrollHeight - innerHeight) / 2))")
    time.sleep(0.3)
    return page


# {selector: [x, y, width, height]} (None when missing), the scroll position, and the page's width beside the scrollbar.
# The band and the tab bar stay put on the screen, so they are measured in the window.
PLACES = """(selectors) => {
  var places = {scroll: [window.scrollX, window.scrollY], width: [document.documentElement.clientWidth]};
  selectors.forEach(function (selector) { var element = document.querySelector(selector);
    if (!element) { places[selector] = null; return; } var r = element.getBoundingClientRect();
    var fixed = selector === ".band" || selector === "nav";
    places[selector] = [r.x + (fixed ? 0 : window.scrollX), r.y + (fixed ? 0 : window.scrollY), r.width, r.height].map(function (v) { return Math.round(v * 10) / 10; }); });
  return places;
}"""


def places_changed(label, before, after):
    return [
        "{}: {} {} -> {}".format(label, name, before[name], after[name])
        for name in before
        if (before[name] is None) != (after[name] is None)
        or (before[name] is not None and any(abs(a - b) > 1 for a, b in zip(before[name], after[name])))
    ]


def open_settled(browser, address, width, selector):
    """Open a page in the middle again until the watched part reads the same twice.

    Year's preview of a year with trips (year_page.trips_preview) is planned on the first visit and shows from a later load;
    without this, the preview arriving with the reload after a save would be blamed on the save.
    """
    page = open_in_the_middle(browser, address, width)
    for _ in range(30):
        text = page.inner_text(selector)
        time.sleep(2.0)
        page.close()
        page = open_in_the_middle(browser, address, width)
        if page.inner_text(selector) == text:
            break
    return page


def do_and_settle(page, action):
    """Do something that loads a page or a part of one, and wait until it is drawn and the page has stopped scrolling."""
    action()
    time.sleep(0.3)
    page.wait_for_load_state("networkidle", timeout=120000)
    page.evaluate("document.fonts.ready")
    time.sleep(0.5)
    for _ in range(20):
        before = page.evaluate("window.scrollY")
        time.sleep(0.2)
        if page.evaluate("window.scrollY") == before:
            break


def choose_and_wait(page, selector):
    """Choose a bird or a day (a link place.js swaps in place) and wait until the card is in and scrolled into view."""
    address = page.locator(selector).get_attribute("href")
    page.click(selector)
    page.wait_for_function(
        """(address) => {
      var card = document.querySelector('.chase');
      return card && !card.hasAttribute('aria-busy') && document.querySelector('.chase .card') !== null &&
        location.pathname + location.search === address; }""",
        arg=address,
        timeout=60000,
    )
    for _ in range(40):  # a card brought into view scrolls smoothly: until it stops
        before = page.evaluate("window.scrollY")
        time.sleep(0.1)
        if page.evaluate("window.scrollY") == before:
            break


def test_choosing_a_bird_on_a_cold_start_stays_in_place(browser_and_sites):
    """While the week is planned the card's place says "Planning…" at its own height, then the card comes in place.

    The first answer is made "Planning your week" here, so the test does not depend on what is cached.
    """
    browser, sites = browser_and_sites
    page = open_in_the_middle(browser, sites["demo"] + "/alerts?plan=1&alert=Rusty+Blackbird", 1280)
    page.evaluate("window.marker = 'no page load'")
    answered = []

    def first_answer_is_planning(route):
        if "plan=1" in route.request.url or answered:
            time.sleep(0.8)  # the plan takes a moment: "Planning…" must show meanwhile
            route.continue_()
            return
        answered.append(route.request.url)
        route.fulfill(
            content_type="text/html",
            body='<!doctype html><html><head><meta http-equiv="refresh" '
            'content="0; url=/alerts?plan=1"></head><body><main><h1>Planning your week</h1></main></body></html>',
        )

    page.route("**/alerts?alert=*", first_answer_is_planning)
    page.locator("a.alert-row >> nth=0").evaluate(
        "(row) => row.scrollIntoView({block: 'center'})"
    )  # never under the band
    time.sleep(0.3)
    watched = [".band", ".alert-list", ".alerts-main"]
    before = page.evaluate(PLACES, watched)
    page.click("a.alert-row >> nth=0")
    page.wait_for_function(
        "document.querySelector('.chase[aria-busy]') && document.querySelector('.chase').innerText.includes('Planning')",
        timeout=10000,
    )
    page.wait_for_function(
        "!document.querySelector('.chase[aria-busy]') && document.querySelector('.chase .card') !== null", timeout=60000
    )
    assert answered and page.evaluate("window.marker") == "no page load"
    after = page.evaluate(PLACES, watched)
    for name in (".alert-list", ".alerts-main"):  # height includes the open card
        before[name] = before[name][:3]
        after[name] = after[name][:3]
    assert places_changed("cold start", before, after) == []
    assert "Bar-tailed+Godwit" in page.url or "Bar-tailed%20Godwit" in page.url
    page.close()


@pytest.mark.parametrize("width", [1280, 390])
def test_page_loads_keep_the_place(browser_and_sites, width):
    """Choosing a bird or a day, opening Add a rare bird, and saving keep everything outside the changed part within 1 px.

    A bird's card opens under its row, so the rows below move. On a phone the chosen row comes into view under the band.
    """
    browser, sites = browser_and_sites
    problems = []
    wide = width >= 1100
    # Alerts, no bird chosen, on a window taller than the page: opening "Add a rare bird" makes it scroll
    page = open_in_the_middle(browser, sites["demo"] + "/alerts?plan=1", width, height=1200 if wide else 900)
    watched = [".band", ".alert-list", "#add-alert > summary"]
    before = page.evaluate(PLACES, watched)
    page.click("#add-alert > summary")
    time.sleep(0.6)
    problems += places_changed("open Add a rare bird", before, page.evaluate(PLACES, watched))
    page.click("#add-alert > summary")
    time.sleep(0.6)
    # choosing a bird from the middle of the page, then another, then a day of its card
    for label, selector in [
        ("choose the first bird", "a.alert-row >> nth=0"),
        ("choose the last bird", "a.alert-row >> nth=-1"),
        ("choose a day", ".chase .days a >> nth=3"),
    ]:
        page.evaluate("window.scrollTo(0, Math.round((document.documentElement.scrollHeight - innerHeight) / 2))")
        page.locator(selector).evaluate("(link) => link.scrollIntoView({block: 'center'})")  # never under the band
        time.sleep(0.3)
        # a day replaces only the card under its row, so the card's top and the scroll stay
        watched = [".band", "nav"] + (["#add-alert"] if wide else [])
        before = page.evaluate(PLACES, watched)
        choose_and_wait(page, selector)
        after = page.evaluate(PLACES, watched)
        if label != "choose a day":  # the open card closes and the row is brought back, so the scroll may change
            before.pop("scroll")
            after.pop("scroll")
        problems += places_changed(label, before, after)
        if not wide and label != "choose a day":
            places = page.evaluate("""() => {
              var band = document.querySelector('.band').getBoundingClientRect().bottom;
              var row = document.querySelector('a.alert-row.selected').getBoundingClientRect();
              var card = document.querySelector('.chase').getBoundingClientRect();
              return [row.top - band, card.top - row.bottom];
            }""")
            if not -1 <= places[0] <= page.evaluate("innerHeight") / 2:
                problems.append("{}: the row is {} px below the band, not in the top half".format(label, places[0]))
            if not -1 <= places[1] <= 24:
                problems.append("{}: the card starts {} px below its row".format(label, places[1]))
    page.close()
    # an outing's own control: Save hours on this week's first card comes back to the same place, with its line
    page = open_settled(browser, sites["demo"] + "/year?plan=1&open=now", width, ".hero")
    if page.locator(".outing-hours-form").count():
        page.evaluate("document.querySelector('.outing-hours-form').scrollIntoView({block: 'center'})")
        time.sleep(0.3)
        watched = [".band", ".hero"]
        before = page.evaluate(PLACES, watched)
        do_and_settle(page, lambda: page.click(".outing-hours-form .hours-save"))
        after = page.evaluate(PLACES, watched)
        before.pop("scroll")
        after.pop("scroll")
        problems += places_changed("save an outing's hours", before, after)
        if not page.locator("p.changed").count():
            problems.append("save an outing's hours: no line saying what happened")
    page.close()
    # saving My setup from the middle of the page
    page = open_in_the_middle(browser, sites["demo"] + "/setup", width)
    page.evaluate("document.querySelector('.form-end .save-row').scrollIntoView({block: 'center'})")
    time.sleep(0.3)
    watched = [".band", ".form-end", "form.saving"]
    before = page.evaluate(PLACES, watched)
    do_and_settle(page, lambda: page.click(".form-end .save-row button"))
    problems += places_changed("save My setup", before, page.evaluate(PLACES, watched))
    page.close()
    assert problems == [], "\n".join(problems)


@pytest.mark.parametrize("width", [1280, 390])
def test_the_calendar_marks_days_in_place(browser_and_sites, width):
    """My setup's calendar (calendar.js): taps, drags and the keyboard mark days, Discard puts them back, and Earlier and
    Later change only the calendar. The page never loads and nothing above the calendar moves."""
    browser, sites = browser_and_sites
    page = browser.new_page(viewport={"width": width, "height": 900})
    page.goto(sites["demo"] + "/setup", wait_until="networkidle", timeout=120000)
    url = page.url
    page.evaluate("document.querySelector('#calendar').scrollIntoView({block: 'start'})")
    time.sleep(0.3)
    watched = [".band", "#calendar .cal-tools", "#calendar h2"]
    before = page.evaluate(PLACES, watched)
    days = page.locator(".cal-month.shown .cal-day:not([disabled])")
    assert page.locator(".cal-month.shown").count() == (2 if width >= 1024 else 1)

    def field(name):
        return page.locator('input[name="{}"]'.format(name)).input_value()

    first = days.nth(0).get_attribute("data-day")
    days.nth(0).click()
    assert field("calendar_busy") == first and days.nth(0).inner_text().endswith("Busy")
    assert page.locator(".save-bar").get_attribute("aria-hidden") == "false"
    days.nth(0).click()  # the same mark again: usual
    assert field("calendar_busy") == ""
    assert days.nth(0).get_attribute("aria-label").endswith(", as usual")  # the page's own words, not "usual"
    assert (
        page.locator('input[name="calendar_run"]').count() == 0 and page.locator(".cal-hint").count() == 0
    )  # no how-to text

    def middle(n):
        box = days.nth(n).bounding_box()
        return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

    page.mouse.move(*middle(2))
    page.mouse.down()
    page.mouse.move(*middle(6), steps=6)
    page.mouse.move(*middle(5), steps=3)  # back one day: the run follows the pointer
    page.mouse.up()
    assert len(field("calendar_busy").split(",")) == 4  # the run, both ends included
    days.nth(10).focus()
    page.keyboard.press("Enter")  # the keyboard marks one day
    assert days.nth(10).get_attribute("data-day") in field("calendar_busy").split(",")
    page.keyboard.press("Enter")
    assert len(field("calendar_busy").split(",")) == 4
    page.locator('input[name="calendar_mark"][value="free"]').check()
    days.nth(8).click()
    assert field("calendar_free") == days.nth(8).get_attribute("data-day")
    page.locator(".save-bar [data-discard]").click()
    time.sleep(0.3)
    assert field("calendar_busy") == "" and field("calendar_free") == "" and "Busy" not in days.nth(2).inner_text()
    assert not page.locator(".cal-prev").is_enabled()  # the first month: no Earlier (the year never wraps)
    assert (
        page.evaluate("getComputedStyle(document.querySelector('.cal-prev')).textDecorationLine") == "none"
    )  # gray, not a link
    while page.locator(".cal-next").is_enabled():
        page.locator(".cal-next").click()
    assert (
        page.locator(".cal-month.shown h3").last.inner_text() == "December"
        and not page.locator(".cal-next").is_enabled()
    )
    assert page.locator(".cal-prev").is_enabled() or width >= 1024 and page.locator(".cal-month").count() <= 2
    problems = places_changed("mark days and change month", before, page.evaluate(PLACES, watched))
    assert problems == [] and page.url == url, problems
    page.close()


def test_a_finger_drag_marks_days_and_scrolls_only_outside_the_grid(browser_and_sites):
    """On a phone a drag across the days marks the run without scrolling; touch-action: none is on the day cells only."""
    browser, sites = browser_and_sites
    if browser.browser_type.name != "chromium":
        pytest.skip("touches are sent through Chrome's own protocol")
    context = browser.new_context(
        viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, device_scale_factor=2
    )
    page = context.new_page()
    page.goto(sites["demo"] + "/setup", wait_until="networkidle", timeout=120000)
    page.evaluate("document.querySelector('#calendar .cal-months').scrollIntoView({block: 'center'})")
    time.sleep(0.3)
    cdp = context.new_cdp_session(page)
    days = page.locator(".cal-month.shown .cal-day:not([disabled])")

    def middle(n):
        box = days.nth(n).bounding_box()
        return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

    def finger(points):
        cdp.send(
            "Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": points[0][0], "y": points[0][1]}]}
        )
        for x, y in points[1:]:
            cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x, "y": y}]})
            time.sleep(0.03)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        time.sleep(0.4)

    def field(name):
        return page.locator('input[name="{}"]'.format(name)).input_value()

    top = page.evaluate("window.scrollY")
    (x0, y0), (x1, y1) = middle(1), middle(15)  # a drag down and across two weeks
    finger([(x0 + (x1 - x0) * k / 10, y0 + (y1 - y0) * k / 10) for k in range(11)])
    first, last = days.nth(1).get_attribute("data-day"), days.nth(15).get_attribute("data-day")
    marked = field("calendar_busy").split(",")
    assert marked[0] == first and marked[-1] == last and len(marked) == 15, marked
    assert page.evaluate("window.scrollY") == top  # the page did not scroll
    assert page.locator(".save-bar").get_attribute("aria-hidden") == "false"
    page.touchscreen.tap(*middle(20))  # a tap: one day
    time.sleep(0.3)
    assert len(field("calendar_busy").split(",")) == 16
    box = page.locator("#calendar .about h2").bounding_box()  # outside the grid: the page scrolls
    finger([(box["x"] + 20, box["y"] + 10 + 30 * k) for k in range(8)])
    time.sleep(0.5)
    assert page.evaluate("window.scrollY") < top
    context.close()


@pytest.mark.parametrize("width", [1280, 390])
def test_the_unsaved_changes_bar(browser_and_sites, width):
    """An edit brings the bar in over the page (nothing moves); its Save saves the form and Discard puts it back."""
    browser, sites = browser_and_sites
    page = open_in_the_middle(browser, sites["demo"] + "/setup", width)
    bar = page.locator(".save-bar")
    assert not bar.is_visible()
    box = page.locator('.picker.wide .pick:visible input[type="checkbox"]').first
    box.scroll_into_view_if_needed()
    before = page.evaluate(PLACES, [".band", "nav", "form.saving", ".form-end"])
    ticked = box.is_checked()
    box.click()
    time.sleep(0.5)
    assert bar.is_visible() and "shown" in bar.get_attribute("class")
    after = page.evaluate(PLACES, [".band", "nav", "form.saving", ".form-end"])
    assert places_changed("the bar", before, after) == []
    # the bar never covers the end of the form: scrolled to the bottom, Save at the end is above the bar
    page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
    time.sleep(0.3)
    assert page.evaluate(
        "document.querySelector('.form-end .btn').getBoundingClientRect().bottom <= "
        "document.querySelector('.save-bar').getBoundingClientRect().top + 1"
    )
    # Discard: the box as it was, no bar
    page.click(".save-bar [data-discard]")
    time.sleep(0.5)
    assert box.is_checked() == ticked and not bar.is_visible()
    # Save from the bar
    box.click()
    time.sleep(0.4)
    do_and_settle(page, lambda: page.click(".save-bar [data-save]"))
    assert "saved=1" in page.url and page.locator(".form-end .save-state").inner_text().strip() == "Saved"
    assert not page.locator(".save-bar").is_visible()
    page.close()


def test_discard_returns_the_home_to_the_saved_place(browser_and_sites):
    """After three map taps, Discard puts both home fields and the pin back to the place the page loaded with."""
    browser, sites = browser_and_sites
    page = browser.new_page(viewport={"width": 390, "height": 800})
    page.goto(sites["demo"] + "/setup", wait_until="load", timeout=120000)
    original = page.evaluate("""() => [document.getElementById('home_latitude').value,
                                        document.getElementById('home_longitude').value]""")
    page.evaluate("""() => {
      var lat = document.getElementById('home_latitude'), lon = document.getElementById('home_longitude');
      [['37.11', '-122.11'], ['37.22', '-122.22'], ['37.33', '-122.33']].forEach(function (pair) {
        lat.value = pair[0]; lon.value = pair[1];
        lat.dispatchEvent(new Event('change', {bubbles: true}));
      });
    }""")
    assert page.evaluate("() => document.getElementById('home_latitude').value") == "37.33"
    assert page.locator(".save-bar").is_visible()
    page.click(".save-bar [data-discard]")
    time.sleep(0.3)
    assert (
        page.evaluate("""() => [document.getElementById('home_latitude').value,
                                    document.getElementById('home_longitude').value]""")
        == original
    )
    assert not page.locator(".save-bar").is_visible()
    pin = page.evaluate("""() => { var pin = document.querySelector('#home-map .pin');
                                    return pin ? pin.dataset.at : null; }""")
    if pin is not None:
        assert pin == original[0] + "," + original[1]
    page.close()


def test_an_edit_undone_takes_the_unsaved_bar_away(browser_and_sites):
    browser, sites = browser_and_sites
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.goto(sites["demo"] + "/setup", wait_until="load", timeout=120000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    bar, state = page.locator(".save-bar"), page.locator(".form-end .save-state")
    page.click('input[name="travel_mode"][value="bike"]')
    time.sleep(0.4)
    assert bar.is_visible() and state.inner_text().strip() == "Unsaved changes"
    page.click('input[name="travel_mode"][value="car"]')
    time.sleep(0.4)
    assert not bar.is_visible() and state.inner_text().strip() == ""
    box = page.locator('.picker.wide .pick input[type="checkbox"]').first
    box.click()
    time.sleep(0.4)
    assert bar.is_visible()
    box.click()
    time.sleep(0.4)
    assert not bar.is_visible() and errors == []
    page.close()


def test_unsaved_changes_show_and_ask_before_leaving(browser_and_sites):
    """A fresh page leaves quietly; after an edit, leaving asks first. Typing in a filter box is not an edit."""
    browser, sites = browser_and_sites
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.goto(sites["demo"] + "/setup", wait_until="networkidle", timeout=120000)
    state = page.locator(".save-state")
    assert state.inner_text().strip() == ""
    page.fill(".picker .pick-filter", "thrush")
    time.sleep(0.5)
    assert state.inner_text().strip() == ""  # filtering is not an edit
    asked = []
    page.on("dialog", lambda dialog: (asked.append(dialog.type), dialog.dismiss()))
    page.locator('.pick:visible input[type="checkbox"]').first.check()
    assert state.inner_text().strip() == "Unsaved changes"
    page.click("nav a[href='/next']")  # leaving by a tab: the browser asks first
    time.sleep(1.0)
    assert asked == ["beforeunload"] and "/setup" in page.url  # dismissed: still on My setup
    page.close()
