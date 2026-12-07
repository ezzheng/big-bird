"""Rare birds over the ABA area: the continental version of `bigbird/alerts.py` (report Sec. 2 and 3.3).

Each rare bird has a hidden stay type, stays each week with its type's probability, is re-reported by other birders
while it stays, and is found on a visit with the detection probability. Arrivals are per (species, hub), so a species
can be regular in one hub and an alert-only vagrant in another, and they follow a season (`arrival_week_weights`).
Species marked `alert_only` (ABA Code 3-5 rarities) are in no hub table and are found only through alerts.

`alerts.json` in a continental model folder holds `detection_probability`, `report_probability`,
`daily_report_probability` (optional), `stay_types` (`name`, `fraction`, `weekly_stay_probability`,
`nightly_stay_probability`) and `rare_species` (`common_name`, `alert_only`, `arrivals_per_year` by hub id,
`arrival_week_weights`).
"""

import numpy

from bigbird.alerts import StayTypes
from bigbird.inputs import NUMBER_OF_WEEKS


class ContinentalAlert:
    """One alert as the continental planner sees it.

    Args:
        species: model species number.
        hub: hub number.
        hotspot: the hotspot's row in the hub's tables, or None for a bird away from the hub's hotspots (any stay in
            the hub may try for it once).
        belief: P(present this week and of each stay type).
        point: (latitude, longitude) of a bird away from every hotspot, else None.
    """

    def __init__(self, event_id, species, hub, hotspot, belief, point=None):
        self.event_id = event_id
        self.species = species
        self.hub = hub
        self.hotspot = hotspot
        self.point = point
        self.belief = numpy.asarray(belief, dtype=float)
        self.probability_present = float(self.belief.sum())


class ContinentalRarities(StayTypes):
    def __init__(self, values, model):
        self.read_stay_types(values, "alerts.json: ")
        # A rare species in no hub table is added to the end of the model's species list.
        hub_number = {hub.id: number for number, hub in enumerate(model.hubs)}
        self.species = []  # model species number of each rare species
        self.alert_only = []
        rows = []
        for rare in values["rare_species"]:
            name = rare["common_name"]
            if name not in model.species_names:
                model.species_names.append(name)
            self.species.append(model.species_names.index(name))
            self.alert_only.append(bool(rare.get("alert_only", False)))
            per_hub = numpy.zeros(len(model.hubs))
            for hub_id, rate in rare.get("arrivals_per_year", {}).items():
                if hub_id in hub_number:
                    per_hub[hub_number[hub_id]] = float(rate)
            week_weights = numpy.array(rare.get("arrival_week_weights", [1.0] * NUMBER_OF_WEEKS), dtype=float)
            if len(week_weights) != NUMBER_OF_WEEKS or week_weights.min() < 0 or week_weights.sum() <= 0:
                raise ValueError(
                    "alerts.json: arrival_week_weights of {} must be {} non-negative numbers".format(
                        name, NUMBER_OF_WEEKS
                    )
                )
            rows.append(week_weights[:, None] / week_weights.sum() * per_hub[None, :])
        # arrivals[week, rare species, hub] = expected arrivals
        self.arrivals = (
            numpy.array(rows).transpose(1, 0, 2) if rows else numpy.zeros((NUMBER_OF_WEEKS, 0, len(model.hubs)))
        )

    def first_week_belief(self):
        """The belief in the week the bird is first reported: present, of unknown type."""
        return self.stay_type_fractions.copy()

    def next_week_belief(self, belief, reported, missed):
        """Next week's belief from this week's, by exact Bayes (Eq. 1 in weekly steps).

        P(present, type j | what was seen) is proportional to belief[j] x P(seen | present); the bird is gone with the
        rest of the mass, times P(seen | gone). Then each type stays one more week with its probability.

        Args:
            reported: other birders reported the bird this week.
            missed: the birder visited its place and did not find it.
        """
        belief = numpy.asarray(belief, dtype=float)
        if reported:
            present = belief.copy()
            gone = 0.0
        else:
            present = belief * (1 - self.report_probability)
            gone = 1 - belief.sum()
        if missed:
            present = present * (1 - self.detection_probability)
        total = present.sum() + gone
        if total <= 0:
            return numpy.zeros(len(belief))
        return present / total * self.weekly_stay_probabilities
