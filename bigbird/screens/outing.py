"""One outing's numbers, for every page that shows an outing.

The chance a set of stops finds each species this week (Eq. 2's per-species term, report Sec. 2.1), its expected new
birds and chance of at least one, the alerted birds it reaches, its named targets and how much data a stop has.
"""

import numpy

from bigbird.inputs import NUMBER_OF_WEEKS

TARGET_MIN_CHANCE = 0.15  # a species is a named target at 15% or more on the outing
TARGETS_SHOWN = 7  # at most 7 targets, to fit a phone screen

# A stop's data label: GOOD with GOOD_CHECKLISTS or more checklists in the 3-week window, FAIR down to THIN_BELOW,
# THIN under it. A thin stop's chances are mostly the prior, the nearby rate (Sec. 3.1).
GOOD_CHECKLISTS = 50
THIN_BELOW = 20


def regular_chances(problem, state, stops, earlier_stops=(), week=None):
    """The chance that a set of stops finds each regular species in a week.

    q_s = 1 - prod over the stops of (1 - p[h, w, s]). With earlier_stops (this week's earlier outing) it is the
    chance these stops find it and the earlier outing missed it, so a week's outings never count a bird twice.

    Args:
        week: the week; None for the state's.
    """
    if week is None:
        week = state.week
    number = problem.number_of_table_species
    chance_missed = numpy.ones(number)
    for stop in stops:
        chance_missed = chance_missed * (1 - problem.hotspot_probabilities_by_week[week, stop, :number].astype(float))
    chances = 1 - chance_missed
    for stop in earlier_stops:
        chances = chances * (1 - problem.hotspot_probabilities_by_week[week, stop, :number].astype(float))
    return chances


def stops_value(problem, state, stops, seen=None, earlier_stops=()):
    """Expected new species and the chance of at least one, for a set of stops in the state's week.

    A regular species is found with q_s (regular_chances); an alerted species with 1 - prod over its alerts there of
    (1 - P(present) x d), as in BigYearProblem.expected_new_species_this_week. The chances are independent, so the
    expected new species are their sum and P(at least one) = 1 - prod (1 - chance).

    Args:
        seen: True/False per species (the year list plus anything seen today); None for the state's.
        earlier_stops: this week's earlier outing; the chances are then "found here and missed there".

    Returns:
        (expected new species, chance of at least one).
    """
    if seen is None:
        seen = state.species_seen
    number = problem.number_of_table_species
    chances = list(regular_chances(problem, state, stops, earlier_stops)[~seen[:number]])
    earlier_alert_chances = alert_chances(problem, state, earlier_stops, seen)
    for species, chance in alert_chances(problem, state, stops, seen).items():
        chances.append(chance * (1 - earlier_alert_chances.get(species, 0.0)))
    chances = numpy.array(chances)
    return float(chances.sum()), float(1 - numpy.prod(1 - chances))


def alert_chances(problem, state, stops, seen):
    """{species: chance of finding it} for each alerted species not yet seen at these stops."""
    chance_missed = {}
    if problem.alert_model is None:
        return {}
    for alert in state.alerts:
        if seen[alert.species] or alert.hotspot not in stops:
            continue
        found = alert.probability_present * problem.alert_model.detection_probability
        chance_missed[alert.species] = chance_missed.get(alert.species, 1.0) * (1 - found)
    chances = {}
    for species, missed in chance_missed.items():
        chances[species] = 1 - missed
    return chances


def targets(problem, state, stops, seen=None, earlier_stops=(), shown=TARGETS_SHOWN):
    """An outing's named targets: [(species index, chance)], most likely first.

    Regular species not on the list with a chance of TARGET_MIN_CHANCE or more, at most shown (None for all).
    """
    if seen is None:
        seen = state.species_seen
    number = problem.number_of_table_species
    chances = regular_chances(problem, state, stops, earlier_stops)
    found = []
    for species in range(number):
        if not seen[species] and chances[species] >= TARGET_MIN_CHANCE - 1e-9:  # slack for the float32 table
            found.append((species, float(chances[species])))
    found.sort(key=lambda target: (-target[1], problem.species_names[target[0]]))
    return found if shown is None else found[:shown]


def targets_data(problem, state, stops, scientific_names, seen=None, earlier_stops=(), shown=TARGETS_SHOWN):
    """The targets as data, with the chance in each of the 52 weeks at the same stops (the website's season strip)."""
    found = targets(problem, state, stops, seen, earlier_stops, shown)
    by_week = None
    if len(found) > 0:
        by_week = numpy.array(
            [regular_chances(problem, state, stops, earlier_stops, week) for week in range(NUMBER_OF_WEEKS)]
        )  # [week, species]
    return [
        {
            "species": problem.species_names[species],
            "scientific_name": scientific_names.get(problem.species_names[species]),
            "chance": chance,
            "chance_by_week": [float(value) for value in by_week[:, species]],
        }
        for species, chance in found
    ]


def target_keys(problem, state, stops, scientific_names, seen=None, earlier_stops=(), strips=True):
    """Every target of an outing, as the screens show them.

    Returns {"targets": the first TARGETS_SHOWN, "more_targets": the other species at TARGET_MIN_CHANCE or more,
    "expected_below_targets": the summed chances of the species below it}. With any alerted bird these add up to
    stops_value's expected new species. With strips, each target has its chance in all 52 weeks.
    """
    if seen is None:
        seen = state.species_seen
    if strips:
        every = targets_data(problem, state, stops, scientific_names, seen, earlier_stops, shown=None)
    else:
        every = [
            {
                "species": problem.species_names[species],
                "scientific_name": scientific_names.get(problem.species_names[species]),
                "chance": chance,
            }
            for species, chance in targets(problem, state, stops, seen, earlier_stops, shown=None)
        ]
    number = problem.number_of_table_species
    chances = regular_chances(problem, state, stops, earlier_stops)
    below = 0.0
    for species in range(number):
        if not seen[species] and chances[species] < TARGET_MIN_CHANCE - 1e-9:
            below += float(chances[species])
    return {"targets": every[:TARGETS_SHOWN], "more_targets": every[TARGETS_SHOWN:], "expected_below_targets": below}


def data_label(number_of_checklists):
    """GOOD, FAIR or THIN, from a stop's checklists in the 3-week window (the table's count pools the weeks)."""
    if number_of_checklists >= GOOD_CHECKLISTS:
        return "GOOD"
    if number_of_checklists >= THIN_BELOW:
        return "FAIR"
    return "THIN"
