"""A trip outing's stops with few checklists that week (bigbird/continental/screens.py thin_stops) and the card's line."""

import csv
import os

import numpy

from bigbird import wording
from bigbird.continental import screens
from bigbird.tests.test_year_with_trips import continent, site  # noqa: F401 (fixtures)


def toy_hub(folder, own):
    """A hub folder with hotspots A, B, C and own-week checklists own[hotspot][week], saved as 3-week sums."""
    hub = os.path.join(folder, "hubs", "toy-hub")
    os.makedirs(hub)
    with open(os.path.join(hub, "hotspots.csv"), "w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["name", "latitude", "longitude"])
        for name in ("A", "B", "C"):
            writer.writerow([name, 0.0, 0.0])
    own = numpy.array(own, dtype=float)
    pooled = own + numpy.roll(own, 1, axis=1) + numpy.roll(own, -1, axis=1)
    numpy.save(os.path.join(hub, "checklist_counts.npy"), pooled)


def test_a_stop_with_fewer_than_5_checklists_that_week_is_marked(tmp_path):
    own = numpy.zeros((3, 52))
    own[0, :] = 20  # A: well birded every week
    own[1, :] = 20
    own[1, 10] = 4  # B: only 4 of its own in week 10 (its neighbours' weeks have 20 each)
    own[2, 10] = 5  # C: exactly 5 in week 10, none in other weeks
    toy_hub(str(tmp_path), own)
    screens.OWN_WEEK.clear()
    assert screens.thin_stops(str(tmp_path), "toy-hub", 10, ["A", "B", "C"]) == [2]
    assert screens.thin_stops(str(tmp_path), "toy-hub", 11, ["C", "A", "B"]) == [1]
    assert screens.thin_stops(str(tmp_path), "toy-hub", 10, []) == []
    assert screens.thin_stops(str(tmp_path), "toy-hub", 10, ["not a hotspot here"]) == []


def test_tables_without_counts_mark_nothing(tmp_path):
    os.makedirs(os.path.join(str(tmp_path), "hubs", "bare"))
    screens.OWN_WEEK.clear()
    assert screens.thin_stops(str(tmp_path), "bare", 3, ["A"]) == []


def test_the_outing_card_says_which_stops_and_has_an_i(tmp_path, continent):
    client, app = site(tmp_path, continent)
    day = {
        "number": 2,
        "date": "2027-05-02",
        "arrival": False,
        "outing": {
            "new": 12.0,
            "hours": 6.0,
            "place": "Toy Hub",
            "stops": ["A", "B", "C"],
            "thin": [2, 3],
            "places": [],
            "base": None,
            "targets": [],
            "targets_more": 0,
            "replanned": False,
        },
    }
    with app.test_request_context("/trip/1"):
        from flask import render_template_string

        card = render_template_string('{% import "parts.html" as p with context %}{{ p.trip_outing(day) }}', day=day)
    assert "Few checklists at stops 2.2 and 2.3 this week. The forecast leans on nearby places." in card
    assert wording.info("thin_stops")[0] in card
    day["outing"]["thin"] = []
    with app.test_request_context("/trip/1"):
        from flask import render_template_string

        card = render_template_string('{% import "parts.html" as p with context %}{{ p.trip_outing(day) }}', day=day)
    assert "Few checklists" not in card


def test_the_line_names_one_stop_or_several():
    assert (
        wording.thin_stops_line([3], 1) == "Few checklists at stop 1.3 this week. The forecast leans on nearby places."
    )
    assert wording.thin_stops_line([1, 2], None).startswith("Few checklists at stops 1 and 2 this week.")
