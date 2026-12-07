"""The effort adjustment (bigbird/continental/model.py for_visits), worked by hand on the toy continent.

A table built with it gives the chance on one checklist of the hotspot's reference_minutes, and a visit of d minutes
finds a species with 1 - (1 - p)^((d / reference_minutes)^gamma). Here the toy hotspots get 60 minutes and gamma 0.5.
The simulated world's side is in tests/test_effort_world.py.
"""

import numpy
import pytest

from bigbird.continental.model import (
    effort_gammas,
    for_visits,
    hub_folder,
    hub_planning_tables,
    visit_exponents,
    with_exponents,
)
from bigbird.continental.profile import load_big_year_profile
from bigbird.inputs import Tables, load_tables, save_tables
from bigbird.tests.toy_continent import save_toy_continent


def with_effort(folder, hub_id, minutes=60.0, gamma=0.5):
    """The hub's tables as if built with the effort adjustment, every hotspot's checklists `minutes` long."""
    tables = load_tables(hub_folder(folder, hub_id))
    hotspots = [dict(hotspot, reference_minutes=minutes) for hotspot in tables.hotspots]
    save_tables(
        Tables(
            tables.probabilities,
            tables.checklist_counts,
            hotspots,
            tables.species,
            dict(tables.metadata, effort_gamma=gamma),
        ),
        hub_folder(folder, hub_id),
    )


def test_the_chance_goes_with_the_square_root_of_the_visit_over_the_reference():
    tables = Tables(
        numpy.full((2, 52, 1), 0.75),
        numpy.ones((2, 52)),
        [
            {
                "locality_id": "A",
                "name": "A",
                "county": "",
                "latitude": 0.0,
                "longitude": 0.0,
                "number_of_checklists": 1,
                "reference_minutes": 60.0,
                "visit_hours": 0.25,
            },
            {
                "locality_id": "B",
                "name": "B",
                "county": "",
                "latitude": 0.0,
                "longitude": 1.0,
                "number_of_checklists": 1,
                "reference_minutes": 60.0,
                "visit_hours": 4.0,
            },
        ],
        [{"common_name": "Bird", "scientific_name": ""}],
        {"effort_gamma": 0.5},
    )
    exponents = visit_exponents(tables, [0.25, 4.0])
    assert exponents == pytest.approx([0.5, 2.0])  # (15 / 60)^0.5, (240 / 60)^0.5
    adjusted = with_exponents(tables.probabilities, exponents)
    assert adjusted[0, 0, 0] == pytest.approx(1 - 0.25**0.5)  # 0.5: a quarter of the time, not a quarter of the chance
    assert adjusted[1, 0, 0] == pytest.approx(1 - 0.25**2)  # 0.9375
    profile = load_big_year_profile()  # visit_time "per_hotspot": each hotspot's visit_hours
    assert for_visits(tables, profile).probabilities[:, 0, 0] == pytest.approx([0.5, 0.9375])
    fixed = load_big_year_profile(values={"visit_time": "fixed", "hours_birding_per_visit": 1.0})
    assert for_visits(tables, fixed).probabilities[:, 0, 0] == pytest.approx(
        [0.75, 0.75]
    )  # 60 minutes: the table itself
    plain = Tables(tables.probabilities, tables.checklist_counts, tables.hotspots, tables.species, {})
    assert for_visits(plain, profile) is plain  # tables built without it are used as they are


def test_a_thin_hotspot_has_its_own_gamma():
    counts = numpy.zeros((2, 52))
    counts[0, :] = 3 * 30 / 52  # 30 training checklists (each counted in 3 weeks' windows)
    counts[1, :] = 3 * 300 / 52  # 300
    hotspots = [
        {
            "locality_id": name,
            "name": name,
            "county": "",
            "latitude": 0.0,
            "longitude": float(number),
            "number_of_checklists": 1,
            "reference_minutes": 60.0,
            "visit_hours": 4.0,
        }
        for number, name in enumerate("AB")
    ]
    tables = Tables(
        numpy.full((2, 52, 1), 0.75),
        counts,
        hotspots,
        [{"common_name": "Bird", "scientific_name": ""}],
        {"effort_gamma": 0.5, "effort_gamma_thin": 0.3, "effort_thin_below": 50},
    )
    assert effort_gammas(tables) == pytest.approx([0.3, 0.5])
    assert visit_exponents(tables, [4.0, 4.0]) == pytest.approx([4.0**0.3, 2.0])
    assert visit_exponents(tables, [4.0, 4.0], gammas=[0.5, 0.5]) == pytest.approx(
        [2.0, 2.0]
    )  # the world: the plan's gammas


def test_planning_uses_the_visit_length(tmp_path):
    folder = save_toy_continent(str(tmp_path), build=False)
    with_effort(folder, "gulf")
    profile = load_big_year_profile(values={"visit_time": "fixed", "hours_birding_per_visit": 0.25})
    raw = hub_planning_tables(folder, "gulf")
    planning = hub_planning_tables(folder, "gulf", profile=profile)
    expected = 1 - (1 - raw.probabilities) ** 0.5  # 15 minutes of a 60-minute table
    assert numpy.allclose(planning.probabilities, expected, atol=1e-6)
    assert numpy.allclose(
        hub_planning_tables(folder, "bay", profile=profile).probabilities,
        hub_planning_tables(folder, "bay").probabilities,
    )  # bay has no effort adjustment
