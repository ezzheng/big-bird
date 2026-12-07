"""The regional pages stay byte for byte as saved in bigbird/tests/expected_pages/.

Year (with this week's row open), Next, Alerts (with a chase card), My Setup, About and the welcome page, on the toy
world with a fixed clock and a "Home area only" birder with no year plan. A deliberate change is made by writing the
pages again and reading the diff:
    BIGBIRD_WRITE_EXPECTED_PAGES=1 python -m pytest bigbird/tests/test_regional_pages.py
"""

import difflib
import json
import os
import tempfile

from bigbird.tests import toy_world
from bigbird.tests.conftest import PROJECT_FOLDER
from bigbird.tests.test_website import CAR_PROFILE, NOW, SITUATION
from bigbird.website.app import create_app
from bigbird.website.my_setup import from_files, write_saved

EXPECTED = os.path.join(PROJECT_FOLDER, "bigbird", "tests", "expected_pages")
PAGES = [
    ("welcome", "/"),
    ("year", "/year?plan=1"),
    ("year_week", "/year?plan=1&open=now"),
    ("next", "/next?plan=1"),
    ("alerts", "/alerts?plan=1"),
    ("alerts_card", "/alerts?plan=1&alert=Mega+rarity+1"),
    ("setup", "/setup"),
    ("about", "/about"),
]


# every page of a site as {name: html}
def render_pages(tables, setup, now, pages):
    setup_file = os.path.join(tempfile.mkdtemp(), "my_setup.json")
    write_saved(setup_file, setup)
    client = create_app(tables, setup_file, now=lambda: now).test_client()
    return {name: client.get(url).get_data(as_text=True) for name, url in pages}


def toy_pages(tmp_path):
    folder = toy_world.save_toy_world(str(tmp_path / "toy"))
    situation_file = str(tmp_path / "situation.json")
    with open(situation_file, "w") as f:
        json.dump(SITUATION, f)
    return render_pages(folder, from_files(CAR_PROFILE, situation_file, NOW.date()), NOW, PAGES)


def test_the_regional_pages_are_unchanged(tmp_path):
    pages = toy_pages(tmp_path)
    if os.environ.get("BIGBIRD_WRITE_EXPECTED_PAGES") == "1":
        os.makedirs(EXPECTED, exist_ok=True)
        for name, html in pages.items():
            with open(os.path.join(EXPECTED, name + ".html"), "w", encoding="utf-8") as f:
                f.write(html)
    differ = []
    for name, html in pages.items():
        with open(os.path.join(EXPECTED, name + ".html"), encoding="utf-8") as f:
            expected = f.read()
        if expected != html:
            differ.append(
                "".join(difflib.unified_diff(expected.splitlines(True), html.splitlines(True), name, name, n=0))[:3000]
            )
    assert not differ, "\n".join(differ)


# the four tabs, in this order, on every page whatever the setup; a trip page keeps Year underlined
TABS = ["Year", "Next", "Alerts", "My Setup"]


def test_the_tabs_never_change(tmp_path):
    import re

    from bigbird.website.app import PAGES as TAB_PAGES

    assert [title for name, title in TAB_PAGES] == TABS
    for name, html in toy_pages(tmp_path).items():
        nav = re.search(r'<nav aria-label="Main">(.*?)</nav>', html, re.S).group(1)
        assert re.findall(r">([^<]+)</a>", nav) == TABS, name
        current = re.findall(r'aria-current="page">([^<]+)</a>', nav)
        assert current == {
            "year": ["Year"],
            "year_week": ["Year"],
            "next": ["Next"],
            "alerts": ["Alerts"],
            "alerts_card": ["Alerts"],
            "setup": ["My Setup"],
        }.get(name, []), name
