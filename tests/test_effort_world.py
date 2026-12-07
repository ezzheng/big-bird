"""The simulated world's chances are adjusted for the plan's visit length too (experiments/continental_simulator.py).

Here rather than in bigbird/tests because it imports experiments/.
"""

import numpy

from bigbird.continental.model import ContinentalModel, build_packages, hub_planning_tables
from bigbird.continental.profile import load_big_year_profile
from bigbird.tests.test_effort import with_effort
from bigbird.tests.toy_continent import save_toy_continent
from experiments import continental_simulator as simulator


def test_the_simulated_world_uses_the_visit_length(tmp_path):
    folder = save_toy_continent(str(tmp_path), build=False)
    with_effort(folder, "gulf")
    profile = load_big_year_profile(values={"visit_time": "fixed", "hours_birding_per_visit": 0.25})
    raw = hub_planning_tables(folder, "gulf")
    expected = 1 - (1 - raw.probabilities) ** 0.5  # 15 minutes of a 60-minute table
    build_packages(folder, profile)
    model = ContinentalModel(folder, profile)
    world = simulator.ContinentalWorld(model, 3)
    probabilities, species = world.hub_world(model.hub_number("gulf"))
    names = raw.species_names()
    columns = [names.index(model.species_names[s]) for s in species]
    assert numpy.allclose(probabilities, expected[:, :, columns], atol=1e-6)
