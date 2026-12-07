"""Rare-bird alerts: the hidden part of the Big Year (report Sec. 2 and Sec. 3.3).

An alert says a rare species was reported at a hotspot on a date. Whether the bird is still there is hidden. Each bird
has a hidden stay type (short-stayer or long-stayer); every week (or night) it stays with its type's stay probability
and, once gone, never returns. While it is there other birders re-report it with probability r, so silence is evidence
it has left, and our birder finds it on a visit with probability d.

For each alert the planner keeps one number per stay type, belief[j] = P(present and of type j | reports so far), so
belief.sum() is the chance it is still there. Alerts are independent, so these small beliefs together are the exact
belief over the hidden state. belief_on_day is the belief update of Eq. 1 for the tool's day-level question; the
weekly update used by the simulator is experiments/simulator.py:update_belief.

Simplifications: every report is correct, our birder cannot find a rarity before it is reported, and all rarities are
equally easy to detect.
"""

import os

import numpy

from bigbird.inputs import NUMBER_OF_WEEKS, read_json

ALERTS_FILE_NAME = "alerts.json"  # lives in a tables folder, next to the probability tables


# Chance our birder finds a reported bird on a visit while it is there: d in Eq. 1, assumed (Sec. 2), because eBird
# records show who found a bird, not who looked and missed it.
ASSUMED_DETECTION_PROBABILITY = 0.7


def assumed_alert_behavior():
    """The alert numbers used when they cannot be measured: the toy world in the tests, or too few rare birds.

    On real data pipeline/build_tables.py measures the stay types and report probability from how long rare birds
    went on being reported (Sec. 3.3); the detection probability is always assumed.
    """
    return {
        "detection_probability": ASSUMED_DETECTION_PROBABILITY,  # chance we find the bird on a visit, if it is there
        "report_probability": 0.8,  # chance other birders re-report it in a week, if it is there
        "stay_types": [
            # 70% of rarities leave quickly, 30% settle in for a long stay
            {"name": "short stay", "fraction": 0.7, "weekly_stay_probability": 0.25},
            {"name": "long stay", "fraction": 0.3, "weekly_stay_probability": 0.90},
        ],
    }


def rare_species_names_in_folder(folder):
    """The species a tables folder's alerts.json calls rare (empty if it has none).

    Rare species are found only through alerts, so they are taken out of the detection table before planning
    (inputs.remove_species).
    """
    filename = os.path.join(folder, ALERTS_FILE_NAME)
    if not os.path.exists(filename):
        return []
    names = []
    for rare_species in read_json(filename)["rare_species"]:
        names.append(rare_species["common_name"])
    return names


class StayTypes:
    """Stay types, report and detection probabilities read from an alerts.json, and the beliefs they give.

    Shared by AlertModel below and bigbird/continental/rarities.py:ContinentalRarities, which differ only in where
    rare birds arrive. A tables folder without nightly numbers gets the ones that reproduce its weekly numbers:
    staying 7 nights with probability q^7 and at least one report in a week with probability 1 - (1 - daily)^7.
    The nightly numbers serve only the tool's trip-day question; the planners and the simulator take weekly steps.
    """

    def read_stay_types(self, values, where=""):
        """Read and check the numbers; ``where`` prefixes the error messages."""
        self.detection_probability = float(values["detection_probability"])
        self.report_probability = float(values["report_probability"])
        for probability in [self.detection_probability, self.report_probability]:
            if probability < 0 or probability > 1:
                raise ValueError(where + "detection_probability and report_probability must be between 0 and 1")
        stay_types = values["stay_types"]
        self.stay_type_names = [stay_type["name"] for stay_type in stay_types]
        self.stay_type_fractions = numpy.array([float(stay_type["fraction"]) for stay_type in stay_types])
        self.weekly_stay_probabilities = numpy.array(
            [float(stay_type["weekly_stay_probability"]) for stay_type in stay_types]
        )
        if abs(self.stay_type_fractions.sum() - 1) > 1e-6:
            raise ValueError(where + "the stay type fractions must add up to 1")
        if self.weekly_stay_probabilities.min() < 0 or self.weekly_stay_probabilities.max() > 1:
            raise ValueError(where + "weekly_stay_probability must be between 0 and 1")
        self.nightly_stay_probabilities = numpy.array(
            [
                float(stay_type["nightly_stay_probability"])
                if "nightly_stay_probability" in stay_type
                else float(stay_type["weekly_stay_probability"]) ** (1 / 7)
                for stay_type in stay_types
            ]
        )
        if "daily_report_probability" in values:
            self.daily_report_probability = float(values["daily_report_probability"])
        else:
            self.daily_report_probability = 1 - (1 - self.report_probability) ** (1 / 7)

    def probability_present_in_coming_weeks(self, belief, number_of_weeks):
        """The chance the bird is present in this week (entry 0) and each coming week, if nothing new is learned."""
        probability_present = numpy.zeros(number_of_weeks)
        belief_in_week = numpy.asarray(belief)
        for weeks_ahead in range(number_of_weeks):
            probability_present[weeks_ahead] = belief_in_week.sum()
            belief_in_week = belief_in_week * self.weekly_stay_probabilities
        return probability_present

    def belief_on_trip_day(self, first_report_day, last_report_day, trip_day, last_observed_day, missed_days=()):
        """belief_on_day with this model's nightly numbers."""
        return belief_on_day(
            self.stay_type_fractions,
            self.nightly_stay_probabilities,
            self.daily_report_probability,
            self.detection_probability,
            first_report_day,
            last_report_day,
            trip_day,
            last_observed_day,
            missed_days,
        )


class AlertModel(StayTypes):
    """The regional alert model: how often rarities arrive, where, how long they stay, how they are reported.

    Args:
        values: the content of an alerts.json: detection_probability, report_probability, stay_types (list of
            {"name", "fraction", "weekly_stay_probability"}), hotspot_weights ({eBird locality id: weight}),
            rare_species (list of {"common_name", "arrivals_per_year"}) and optionally arrival_week_weights
            (52 numbers spreading the arrivals over the year; even by default).
        tables: the probability tables the model is used with, for the hotspot and species numbering.
    """

    def __init__(self, values, tables):
        self.values = values
        self.read_stay_types(values)

        # Where arrivals happen: one probability per hotspot (in the tables' hotspot order)
        weights = []
        for locality_id in tables.locality_ids():
            weights.append(float(values["hotspot_weights"].get(locality_id, 0.0)))
        weights = numpy.array(weights)
        if weights.min() < 0 or weights.sum() <= 0:
            raise ValueError(
                "hotspot_weights must be non-negative and give at least one of our hotspots a positive weight"
            )
        self.hotspot_probabilities = weights / weights.sum()

        # Rare species. One that is not in the tables is added to the end of the species list;
        # BigYearProblem (planner.py) uses species_names_added to make room for it.
        table_species_names = tables.species_names()
        self.rare_species_names = []
        self.rare_species_indices = []  # index of each rare species in the problem's species list
        self.species_names_added = []
        arrivals_per_year = []
        for rare_species in values["rare_species"]:
            name = rare_species["common_name"]
            if name in table_species_names:
                species_index = table_species_names.index(name)
            else:
                species_index = len(table_species_names) + len(self.species_names_added)
                self.species_names_added.append(name)
            self.rare_species_names.append(name)
            self.rare_species_indices.append(species_index)
            arrivals_per_year.append(float(rare_species["arrivals_per_year"]))
        arrivals_per_year = numpy.array(arrivals_per_year)

        # arrivals_per_week[w, k] = expected number of arrivals of rare species k in week w
        week_weights = values.get("arrival_week_weights")
        if week_weights is None:
            week_weights = numpy.full(NUMBER_OF_WEEKS, 1.0 / NUMBER_OF_WEEKS)
        else:
            week_weights = numpy.array(week_weights, dtype=float)
            if len(week_weights) != NUMBER_OF_WEEKS or week_weights.min() < 0 or week_weights.sum() <= 0:
                raise ValueError("arrival_week_weights must be {} non-negative numbers".format(NUMBER_OF_WEEKS))
            week_weights = week_weights / week_weights.sum()
        self.arrivals_per_week = numpy.zeros((NUMBER_OF_WEEKS, len(arrivals_per_year)))
        for week in range(NUMBER_OF_WEEKS):
            self.arrivals_per_week[week] = week_weights[week] * arrivals_per_year


def belief_on_day(
    fractions,
    nightly_stay_probabilities,
    daily_report_probability,
    detection_probability,
    first_report_day,
    last_report_day,
    target_day,
    last_observed_day,
    missed_days=(),
):
    """The chance a reported bird is still there on a day, by stay type, from its report dates (Eq. 1, nightly).

    A bird of type j is reported on the day it is found, then stays K more nights with P(K >= n) = q_j^n. Its last day
    is reported, and each day strictly in between is reported with probability r. Given reports from day f to day l
    and none from l+1 to o, either its stay ended on day l, with weight fractions[j] * q_j^(l-f) * (1 - q_j), or it
    goes on past day o, with weight fractions[j] * q_j^(o+1-f) * c, where c is r (unless l = f) times (1 - r) per
    silent day times (1 - d) per visit that missed it. Bayes' rule over these two cases gives the belief on day t.
    "Still there" means "still being reported", as in the stay-length fit (Sec. 3.3).

    Args:
        fractions: the share of birds of each stay type.
        nightly_stay_probabilities: q_j for each type.
        daily_report_probability: r.
        detection_probability: d.
        first_report_day, last_report_day: f and l, as day numbers (inputs.day_number).
        target_day: t, after last_observed_day, or equal to last_report_day (then the bird is there and only its
            type is unknown).
        last_observed_day: o >= l, the last day whose reports we know.
        missed_days: days we visited and did not find it.

    Returns:
        belief[j] = P(still there on day t and of type j | the above).
    """
    f, l, o, t = first_report_day, last_report_day, last_observed_day, target_day  # noqa: E741 (the formula's names)
    if t == l and f <= l:
        # Reported on the very day we ask about: it is there. P(type j | reported from f to l) is
        # proportional to fractions[j] * q_j^(l-f) (the report chances are the same for every type).
        belief = numpy.array(fractions, dtype=float) * numpy.array(nightly_stay_probabilities, dtype=float) ** (l - f)
        if belief.sum() <= 0:
            return numpy.zeros(len(fractions))
        return belief / belief.sum()
    if not f <= l <= o < t:
        raise ValueError("expected first report <= last report <= last observed day < target day")
    r = daily_report_probability

    c = 1.0
    if l > f:
        c *= r
    c *= (1 - r) ** (o - l)
    for day in set(missed_days):
        if l < day <= o:
            c *= 1 - detection_probability

    belief = numpy.zeros(len(fractions))
    total = 0.0
    for j in range(len(fractions)):
        q = nightly_stay_probabilities[j]
        stayed_until_l = fractions[j] * q ** (l - f)
        ended_on_l = stayed_until_l * (1 - q)
        goes_on_past_o = stayed_until_l * q ** (o + 1 - l) * c
        total += ended_on_l + goes_on_past_o
        belief[j] = stayed_until_l * q ** (t - l) * c
    if total <= 0:
        return numpy.zeros(len(fractions))
    return belief / total


class Alert:
    """One alert in the planner's state: a rare species reported at a hotspot, and its belief by stay type.

    event_id names the simulated world's AlertEvent, or is None for an alert a planner only imagined. Alerts are
    never changed; experiments/simulator.py:next_alerts builds new ones.
    """

    def __init__(self, event_id, species, hotspot, belief):
        self.event_id = event_id
        self.species = species
        self.hotspot = hotspot
        self.belief = belief
        self.probability_present = float(belief.sum())


class AlertForecast:
    """One alerted bird's chance of being present in each remaining week (entry 0 is the current week)."""

    def __init__(self, species, hotspot, probability_present):
        self.species = species
        self.hotspot = hotspot
        self.probability_present = probability_present
