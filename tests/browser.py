"""Helpers for the browser tests: the website on a free port, a headless browser, classic scrollbars.

Needs Playwright (`python -m playwright install chromium webkit`); Google Chrome is used when it is installed.
"""

import datetime
import json
import os
import shutil
import threading

from werkzeug.serving import make_server

from bigbird.situation import DEFAULT_TABLES
from bigbird.website import demo
from bigbird.website.app import create_app
from bigbird.website.my_setup import from_files, write_saved
from bigbird.website.year_plan import DEFAULT_CONTINENTAL

NOW = datetime.datetime(2025, 11, 10, 11, 10)  # the demo morning, 11:10 am
TWO_OUTINGS = ("experiments/profiles/stanford_car_two_outings.json", "data/situations/real_2025_11_10.json")
AT_RAVENSWOOD = {
    "date": "2025-11-10",
    "at": "Don Edwards NWR--Ravenswood Salt Pond SF2",
    "done": [],
    "seen": ["Northern Harrier", "Northern Pintail", "Hermit Thrush"],
    "leaving": None,
    "home_by": "15:45",
}

# A styled ::-webkit-scrollbar is never an overlay scrollbar, in Chrome or WebKit. Without one, a scrollbar that appears
# takes no room and the shift it causes cannot be seen.
CLASSIC_SCROLLBARS = (
    "::-webkit-scrollbar { width: 15px; height: 15px; background: #DDDDDD; } "
    "::-webkit-scrollbar-thumb { background: #888888; }"
)


def start_website(files, folder, now=NOW, today=None, changes=None):
    """Serve the website in a thread on a free port, with its own saved setup.

    Args:
        files: (profile file, situation file), or None for the first run.
        folder: where the saved setup is written.
        now: the website's fixed clock.
        today: Today's saved inputs, or None.
        changes: keys of the situation to replace.

    Returns:
        (address, server); server.shutdown() stops it.
    """
    setup_file = os.path.join(folder, "my_setup_{}.json".format(len(os.listdir(folder))))
    if files is not None:
        saved = from_files(files[0], files[1], now.date())
        saved["situation"].update(changes or {})
        saved["today"] = today
        write_saved(setup_file, saved)
    app = create_app(DEFAULT_TABLES, setup_file, now=lambda: now, continental="data/continental/aba_2016_2025")
    server = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return "http://127.0.0.1:{}".format(server.server_port), server


def start_demo_moment(moment, folder):
    """Serve one moment of the demo with trips (bigbird/website/demo.py) on a copy of its prepared setup.

    The copy goes into folder, so data/my_setup.json is never read or written. The clock is 9 am on the moment's day.

    Returns:
        (address, the setup copy, server).
    """
    setup, _ = demo.prepare(moment)
    copy = os.path.join(folder, "{}_setup.json".format(moment))
    shutil.copyfile(setup, copy)
    day = datetime.date.fromisoformat(demo.MOMENTS[moment]["day"])
    app = create_app(
        DEFAULT_TABLES,
        copy,
        now=lambda: datetime.datetime.combine(day, datetime.time(9, 0)),
        continental=DEFAULT_CONTINENTAL,
    )
    server = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return "http://127.0.0.1:{}".format(server.server_port), copy, server


def start_browser(engine="chrome"):
    """Start headless Chrome (or Chromium if Chrome is not installed) or WebKit, with its scrollbars kept.

    Returns:
        (playwright, browser).
    """
    from playwright.sync_api import Error, sync_playwright  # only the browser tests need Playwright

    playwright = sync_playwright().start()
    if engine == "webkit":
        return playwright, playwright.webkit.launch()
    try:
        browser = playwright.chromium.launch(channel="chrome", ignore_default_args=["--hide-scrollbars"])
    except Error:
        browser = playwright.chromium.launch(ignore_default_args=["--hide-scrollbars"])
    return playwright, browser


def classic_scrollbars(page):
    """Give every page this tab loads classic, always-visible 15 px scrollbars, as on a computer with a mouse.

    The style goes in as soon as <head> exists, before any of the page's scripts run: WebKit makes its scrollbar once,
    when the page first scrolls, so a style added later would not change it.
    """
    page.add_init_script(
        "new MutationObserver(function (changes, observer) { if (!document.head) return; observer.disconnect(); "
        "var style = document.createElement('style'); style.textContent = " + json.dumps(CLASSIC_SCROLLBARS) + "; "
        "document.head.appendChild(style); }).observe(document, {childList: true, subtree: true});"
    )
