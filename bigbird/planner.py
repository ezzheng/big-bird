"""The regional planner: the Big Year as an MDP, planned by greedy plans and a receding horizon (Sec. 2, 4.1).

The state is the week, the dollars left, the species on the year list and the alerts with their beliefs (alerts.py),
which makes it a belief-state MDP. An action is a week's outings (outings.py), up to outings_per_week of them, or staying
home. On outing a in week w species s is found independently with probability q[w, a, s] = 1 - prod_h (1 - p[h, w, s]),
and the reward is the number of new species, undiscounted over the 52 weeks.

For a fixed plan the expected number of new species is exact (Eq. 2), so no sampling is needed. best_greedy_plan
builds a plan for the rest of the year by adding the (week, outing) with the best marginal gain (Eq. 4), ranked once by
gain and once by gain per dollar, and keeps the better plan. The tool takes this week's outings from it and plans again
next week. The generative model that samples what happens is experiments/simulator.py:step, and the baselines are in
experiments/baselines.py; the tool imports neither.
"""

import heapq
import math

import numpy

from bigbird.alerts import AlertForecast
from bigbird.inputs import COST_TOLERANCE, MOST_OUTINGS_A_WEEK, NUMBER_OF_WEEKS, STAY_HOME
from bigbird.outings import HOURS_TOLERANCE, build_trips, guard_allows


class State:
    """A state of the Big Year. States are never changed; step() builds a new one.

    Attributes:
        week: 0 is the first week of January, 52 means the year is over.
        budget_remaining: dollars left (math.inf with no money limit).
        species_seen: bool per species, True if on the year list.
        alerts: tuple of alerts.Alert the planner has read; empty without an alert model.
        outings_done_this_week, hotspots_done_this_week: outings already taken this week and their hotspots (the
            tool's done_this_week). They count toward the week's outings, and the week's other outings must pass
            the guard with them. Always 0 and () in simulated years.
        hours_limits: the hour limit of each of this week's outings still to come, when the birder made a day
            shorter than outing_hours_limit; else None. Later weeks keep the usual limit.
        outings_this_week: this week's number of outings, done ones included, when the birder chose it for this week
            only; None means the profile's outings_per_week.
    """

    def __init__(
        self,
        week,
        budget_remaining,
        species_seen,
        alerts=(),
        outings_done_this_week=0,
        hotspots_done_this_week=(),
        hours_limits=None,
        outings_this_week=None,
    ):
        self.week = week
        self.budget_remaining = budget_remaining
        self.species_seen = species_seen
        self.alerts = alerts
        self.outings_done_this_week = outings_done_this_week
        self.hotspots_done_this_week = hotspots_done_this_week
        self.hours_limits = hours_limits
        self.outings_this_week = outings_this_week


class BigYearProblem:
    """The regional problem: the detection tables, the birder's outings and budget, and optionally alerts.

    Args:
        tables: the probability tables (inputs.py).
        profile: the birder's profile.
        alert_model: an alerts.AlertModel, or None for the fully observed problem.
        for_planning: False for a problem that only plays the world (experiments/simulator.py); it never builds
            trip_probabilities_by_week.
        outing_list: (trips, unreachable) already built (outings.build_trips_cached, or the planning problem's
            list so the simulated world has the same outings), or None to build it here.
    """

    def __init__(self, tables, profile, alert_model=None, for_planning=True, outing_list=None):
        self.profile = profile
        self.alert_model = alert_model
        # With no money limit (annual_budget_dollars null) every trip is affordable.
        self.has_money_limit = profile.annual_budget_dollars is not None
        self.total_budget = profile.annual_budget_dollars if self.has_money_limit else math.inf

        # Rare species that are not in the tables are added to the end of the species list
        self.species_names = tables.species_names()
        if alert_model is not None:
            self.species_names = self.species_names + alert_model.species_names_added
        self.number_of_species = len(self.species_names)
        number_of_table_species = tables.number_of_species()
        self.number_of_table_species = number_of_table_species  # they come first in species_names

        if outing_list is None:
            outing_list = build_trips(tables, profile)
        self.trips, self.unreachable_hotspots = outing_list
        self.number_of_trips = len(self.trips)
        self.trip_costs = numpy.array([trip.money_cost for trip in self.trips])
        self.trip_km = numpy.array([trip.road_km for trip in self.trips])
        self.trip_hours = numpy.array([trip.hours for trip in self.trips])

        # trip_passes_guard_with_hotspot[h, a]: every stop of trip a may share a week with hotspot h, by the same rule
        # as two stops of one outing. Two visits to one place in a week mostly find the same birds, so the
        # independence formula would count them twice. Built for every profile, since the birder may choose two
        # outings for one week.
        self.outings_per_week = profile.outings_per_week
        allowed = guard_allows(tables)
        self.trip_passes_guard_with_hotspot = numpy.ones(
            (tables.number_of_hotspots(), self.number_of_trips), dtype=bool
        )
        for action in range(self.number_of_trips):
            for stop in self.trips[action].hotspot_indices:
                self.trip_passes_guard_with_hotspot[:, action] &= allowed[:, stop]

        # For the tool's screens: hotspot names and how many checklists each estimate rests on.
        self.hotspot_names = [hotspot["name"] for hotspot in tables.hotspots]
        self.hotspot_locality_ids = [
            hotspot["locality_id"] for hotspot in tables.hotspots
        ]  # the replay matches by these
        self.checklist_counts = tables.checklist_counts

        # hotspot_probabilities_by_week[w, h, s]: the chance one visit to h in week w finds s, with zero columns for
        # the rare species. Rare species are found only through alerts, so a rate they have in the tables is zeroed
        # rather than counted twice. float32 halves the memory.
        self.hotspot_probabilities_by_week = numpy.zeros(
            (NUMBER_OF_WEEKS, tables.number_of_hotspots(), self.number_of_species), dtype=numpy.float32
        )
        self.hotspot_probabilities_by_week[:, :, :number_of_table_species] = tables.probabilities.transpose(1, 0, 2)
        if alert_model is not None:
            self.hotspot_probabilities_by_week[:, :, alert_model.rare_species_indices] = 0.0

        self.for_planning = for_planning
        self.trip_probabilities_by_week = None
        if for_planning:
            self.trip_probabilities_by_week = self.make_trip_probabilities()

        # Set from the continental year plan (screens/plan.py:plan_with). species_weights (one per table species) is the chance the
        # year's trips miss each species, the f_s weighting of App. B: a bird the trips will probably find is worth
        # less at home. week_outings_cap ({planner week: most outings}) keeps outings off a trip's days.
        self.species_weights = None
        self.week_outings_cap = {}
        # Free days the birder marked in later weeks: {planner week: outings beyond outings_per_week}, up to
        # MOST_OUTINGS_A_WEEK in all. This week's are in state.outings_this_week.
        self.week_outings_more = {}

        # Which trips visit each hotspot (an alert at a hotspot can be chased with any of them)
        self.trips_visiting_hotspot = {}
        for action in range(self.number_of_trips):
            for hotspot_index in self.trips[action].hotspot_indices:
                if hotspot_index not in self.trips_visiting_hotspot:
                    self.trips_visiting_hotspot[hotspot_index] = []
                self.trips_visiting_hotspot[hotspot_index].append(action)

    def make_trip_probabilities(self):
        """trip_probabilities_by_week[w, a, s] = 1 - prod over the trip's stops h of (1 - p[h, w, s]).

        Only for the table species: the rare species after them are found only through alerts. Stored week first and
        as float32, which with thousands of outings keeps the table small enough for 8 worker processes.
        """
        number = self.number_of_table_species
        trip_probabilities = numpy.zeros((NUMBER_OF_WEEKS, self.number_of_trips, number), dtype=numpy.float32)
        for action in range(self.number_of_trips):
            probability_missed = numpy.ones((NUMBER_OF_WEEKS, number), dtype=numpy.float32)
            for hotspot_index in self.trips[action].hotspot_indices:
                probability_missed *= 1 - self.hotspot_probabilities_by_week[:, hotspot_index, :number]
            trip_probabilities[:, action, :] = 1 - probability_missed
        return trip_probabilities

    # Pickled for worker processes (experiments/simulator.py) without the trip table, which each worker rebuilds in a
    # second or two instead of copying it.
    def __getstate__(self):
        values = dict(self.__dict__)
        values["trip_probabilities_by_week"] = None
        return values

    def __setstate__(self, values):
        self.__dict__.update(values)
        if self.for_planning:
            self.trip_probabilities_by_week = self.make_trip_probabilities()

    def can_afford(self, state, action):
        return self.trip_costs[action] <= state.budget_remaining + COST_TOLERANCE

    def trips_passing_guard(self, hotspots):
        """Bool per trip: may it join a week that already has these hotspots."""
        passes = numpy.ones(self.number_of_trips, dtype=bool)
        for hotspot in hotspots:
            passes &= self.trip_passes_guard_with_hotspot[hotspot]
        return passes

    def outings_allowed(self, state, week_offset=0):
        """How many outings the week week_offset after the state's may have, those done included."""
        allowed = self.outings_per_week
        if week_offset == 0 and state.outings_this_week is not None:
            allowed = state.outings_this_week
        elif week_offset > 0:
            allowed = min(allowed + self.week_outings_more.get(state.week + week_offset, 0), MOST_OUTINGS_A_WEEK)
        cap = self.week_outings_cap.get(state.week + week_offset)
        return allowed if cap is None else min(allowed, cap)

    def expected_new_species_this_week(self, state):
        """Expected new species from each trip this week: sum over unseen s of q[w, a, s], plus alerted birds.

        An alerted bird at a hotspot on the trip adds P(still present) * d.
        """
        not_seen_yet = (~state.species_seen[: self.number_of_table_species]).astype(numpy.float32)  # like the table
        expected_new_species = (self.trip_probabilities_by_week[state.week] @ not_seen_yet).astype(float)
        if len(state.alerts) == 0:
            return expected_new_species

        # probability_missed[(trip, species)]: the chance the trip finds none of that species' alerted birds
        probability_missed = {}
        for alert in state.alerts:
            if state.species_seen[alert.species]:
                continue
            chance_found = alert.probability_present * self.alert_model.detection_probability
            for action in self.trips_visiting_hotspot.get(alert.hotspot, []):
                key = (action, alert.species)
                probability_missed[key] = probability_missed.get(key, 1.0) * (1 - chance_found)
        for (action, _species), missed in probability_missed.items():
            expected_new_species[action] += 1 - missed
        return expected_new_species

    def alert_forecasts(self, state):
        """An AlertForecast for each alerted bird that could still be chased."""
        forecasts = []
        weeks_left = NUMBER_OF_WEEKS - state.week
        for alert in state.alerts:
            if state.species_seen[alert.species] or alert.hotspot not in self.trips_visiting_hotspot:
                continue
            probability_present = self.alert_model.probability_present_in_coming_weeks(alert.belief, weeks_left)
            forecasts.append(AlertForecast(alert.species, alert.hotspot, probability_present))
        return forecasts

    def action_name(self, action):
        trips = trips_of_action(action)
        if len(trips) == 0:
            return "Stay home"
        return " + ".join(self.trips[trip].name for trip in trips)


def trips_of_action(action):
    """A week's action as a list of trips: STAY_HOME -> [], 7 -> [7], [7, 12] -> [7, 12]."""
    if isinstance(action, (list, tuple)):
        return list(action)
    if action == STAY_HOME:
        return []
    return [action]


# A plan is {week: [trips]}.
def trips_in_week(plan, week):
    return list(plan.get(week, []))


def hotspots_of_trips(problem, trips):
    hotspots = []
    for trip in trips:
        for hotspot in problem.trips[trip].hotspot_indices:
            hotspots.append(hotspot)
    return hotspots


class AlertsInPlan:
    """The chance a plan finds each alerted bird, kept up to date while build_greedy_plan adds trips.

    With P[t] the bird's forecast chance of being present in week t, a plan visiting its hotspot in weeks
    t_0 < t_1 < ... finds it with probability d * (P[t_0] + (1 - d) P[t_1] + (1 - d)^2 P[t_2] + ...); visits in weeks
    with P[t] = 0 do not count as misses. A rare species is found if any of its alerted birds is. This value is also
    submodular, so the greedy construction applies unchanged.
    """

    def __init__(self, problem, alert_forecasts):
        self.detection_probability = problem.alert_model.detection_probability
        self.forecasts = alert_forecasts
        self.planned_visit_weeks = []  # for each forecast: week offsets when the plan visits its hotspot
        self.probability_found = []  # for each forecast: P(the plan so far finds this bird)
        self.forecasts_at_trip = {}  # trip number -> forecasts whose hotspot that trip visits
        self.forecasts_of_species = {}  # species -> forecasts for that species
        for index in range(len(alert_forecasts)):
            forecast = alert_forecasts[index]
            self.planned_visit_weeks.append([])
            self.probability_found.append(0.0)
            for trip in problem.trips_visiting_hotspot.get(forecast.hotspot, []):
                if trip not in self.forecasts_at_trip:
                    self.forecasts_at_trip[trip] = []
                self.forecasts_at_trip[trip].append(index)
            if forecast.species not in self.forecasts_of_species:
                self.forecasts_of_species[forecast.species] = []
            self.forecasts_of_species[forecast.species].append(index)

    def probability_found_with_visits(self, index, visit_weeks):
        probability_present = self.forecasts[index].probability_present
        probability_found = 0.0
        chance_all_earlier_visits_missed = 1.0
        for week_offset in sorted(visit_weeks):
            if probability_present[week_offset] == 0:
                continue
            probability_found += (
                chance_all_earlier_visits_missed * probability_present[week_offset] * self.detection_probability
            )
            chance_all_earlier_visits_missed *= 1 - self.detection_probability
        return probability_found

    # P(found) for every alerted bird at the trip's hotspots if the trip were added in week_offset. Birds that cannot be
    # there that week are left out, since the visit changes nothing for them.
    def probabilities_found_after_adding(self, week_offset, trip):
        new_probabilities = {}
        for index in self.forecasts_at_trip.get(trip, []):
            if self.forecasts[index].probability_present[week_offset] == 0:
                continue
            new_probabilities[index] = self.probability_found_with_visits(
                index, self.planned_visit_weeks[index] + [week_offset]
            )
        return new_probabilities

    # Expected extra rare species if the trip were added in week_offset: P(missed before) - P(missed after) per species.
    def gain(self, week_offset, trip):
        new_probabilities = self.probabilities_found_after_adding(week_offset, trip)
        affected_species = set()
        for index in new_probabilities:
            affected_species.add(self.forecasts[index].species)

        total_gain = 0.0
        for species in affected_species:
            missed_before = 1.0
            missed_after = 1.0
            for index in self.forecasts_of_species[species]:
                missed_before *= 1 - self.probability_found[index]
                missed_after *= 1 - new_probabilities.get(index, self.probability_found[index])
            total_gain += missed_before - missed_after
        return total_gain

    # gain() for every trip (0 for trips visiting no alerted bird). Trips that visit the same alerted birds have the same
    # gain, so it is computed once for them.
    def gains_this_week(self, week_offset, number_of_trips):
        gains = numpy.zeros(number_of_trips)
        gain_of_group = {}
        for trip, indices in self.forecasts_at_trip.items():
            group = tuple(indices)
            if group not in gain_of_group:
                gain_of_group[group] = self.gain(week_offset, trip)
            gains[trip] = gain_of_group[group]
        return gains

    def add_visit(self, week_offset, trip):
        for index, probability_found in self.probabilities_found_after_adding(week_offset, trip).items():
            self.planned_visit_weeks[index].append(week_offset)
            self.probability_found[index] = probability_found

    # Gains for every (week, trip) if each alerted bird were the only one and never visited: never smaller than the true
    # gains, which is all the lazy heap in build_greedy_plan needs to start.
    def upper_bound_on_gains(self, number_of_weeks, number_of_trips):
        gains = numpy.zeros((number_of_weeks, number_of_trips))
        for trip, indices in self.forecasts_at_trip.items():
            for index in indices:
                gains[:, trip] += self.detection_probability * self.forecasts[index].probability_present
        return gains

    def expected_species_found(self):
        expected = 0.0
        for indices in self.forecasts_of_species.values():
            probability_missed = 1.0
            for index in indices:
                probability_missed *= 1 - self.probability_found[index]
            expected += 1 - probability_missed
        return expected


def build_greedy_plan(
    problem, state, rank_by_species_per_dollar, alert_forecasts=None, first_action=None, allowed_trips=None
):
    """Build a plan for the rest of the year greedily by marginal gain (Eq. 4), and its exact value (Eq. 2).

    The plan's value, E[new species] = sum_s [1 - prod over planned trips (1 - q[week, trip, s])], is submodular, so
    each step adds the (week, trip) with the best gain, or gain per dollar, until nothing affordable gains. Unlike the
    greedy baseline this looks at every remaining week at once. A second trip in a week is one more factor in the
    product; a week takes at most outings_per_week trips (those already done included), and they must pass the
    guard with each other.

    Lazy greedy (Leskovec et al. 2007): gains only shrink as the plan grows, so the heap keeps one entry per week with an
    upper bound on its best score and only the top week is rescored, all its trips at once. If its best still beats
    every other bound it is added, else the week goes back with its fresh score. This gives the same plan as rescoring
    everything. Ties go to the earlier week, then the lower trip number; the first scores come from the float32 trip
    table, so a near-tie can rarely go the other way.

    Args:
        rank_by_species_per_dollar: rank by gain per dollar instead of gain.
        alert_forecasts: the alerted birds to plan for; None means the state's alerts and [] none.
        first_action: if set, this week's action is fixed to this trip (or STAY_HOME) and only later weeks are planned.
        allowed_trips: None for every trip, or a bool per trip.

    Returns:
        (plan, expected_new_species): plan is {week: [trips in the order added]}, without weeks that have none.
    """
    first_week = state.week
    future_probabilities = problem.trip_probabilities_by_week[first_week:]  # (weeks left, trips, table species)
    # 1 = not seen yet, 0 = seen, for the species in the tables (rare ones count through alerts below)
    probability_missing = (~state.species_seen[: problem.number_of_table_species]).astype(float)
    number_unseen = probability_missing.sum()
    budget_left = state.budget_remaining
    plan = {}

    number_of_weeks_left = future_probabilities.shape[0]
    if number_of_weeks_left == 0 or problem.number_of_trips == 0:
        return plan, 0.0

    if alert_forecasts is None:
        alert_forecasts = problem.alert_forecasts(state)
    alerts_in_plan = None
    if len(alert_forecasts) > 0:
        alerts_in_plan = AlertsInPlan(problem, alert_forecasts)

    # Outings each week has so far, and which trips still pass the guard with each week's hotspots (only for weeks with
    # some, and room for more).
    outings_in_week = [0] * number_of_weeks_left
    outings_in_week[0] = state.outings_done_this_week
    guard_of_week = {}
    if problem.outings_allowed(state) > 1 and len(state.hotspots_done_this_week) > 0:
        guard_of_week[0] = problem.trips_passing_guard(state.hotspots_done_this_week)

    def add_trip(week_offset, trip):
        nonlocal budget_left, probability_missing
        if first_week + week_offset not in plan:
            plan[first_week + week_offset] = []
        plan[first_week + week_offset].append(trip)
        budget_left -= problem.trip_costs[trip]
        probability_missing = probability_missing * (1 - future_probabilities[week_offset, trip])
        if alerts_in_plan is not None:
            alerts_in_plan.add_visit(week_offset, trip)
        outings_in_week[week_offset] += 1
        if problem.outings_allowed(state, week_offset) > 1:
            passes = problem.trips_passing_guard(problem.trips[trip].hotspot_indices)
            if week_offset in guard_of_week:
                passes = passes & guard_of_week[week_offset]
            guard_of_week[week_offset] = passes

    # A fixed action for the current week goes into the plan before anything else
    if first_action is not None and first_action != STAY_HOME:
        add_trip(0, first_action)

    # Which trips still fit one of this week's outing days (state.hours_limits). Trips fit the days exactly when, both
    # sorted longest first, each trip fits the day in its place.
    def fits_this_week():
        limits = sorted(state.hours_limits, reverse=True)
        added = sorted([problem.trip_hours[trip] for trip in plan.get(first_week, [])], reverse=True)
        if len(added) >= len(limits):
            return numpy.zeros(problem.number_of_trips, dtype=bool)
        # one row per trip: the added trips' hours and the trip's own, sorted longest first
        together = numpy.column_stack(
            [numpy.full(problem.number_of_trips, hours) for hours in added] + [problem.trip_hours]
        )
        together = -numpy.sort(-together, axis=1)
        return numpy.all(together <= numpy.array(limits[: together.shape[1]]) + HOURS_TOLERANCE, axis=1)

    # Trips the plan may use at all, and the denominators of the scores
    may_use = numpy.ones(problem.number_of_trips, dtype=bool) if allowed_trips is None else allowed_trips.copy()
    if rank_by_species_per_dollar:
        score_divisor = numpy.maximum(problem.trip_costs, COST_TOLERANCE)
    else:
        score_divisor = numpy.ones(problem.number_of_trips)

    # Outings are ranked by each species' chance of still being missing times its weight f_s (App. B), if the year plan
    # set weights. The plan's value stays unweighted.
    weights = problem.species_weights

    def ranked_missing():
        return probability_missing if weights is None else probability_missing * weights

    # Fresh scores of every trip in one week, -inf for trips that cannot be added. The missing chances are cast to
    # float32 so numpy does not copy the whole table to float64.
    def fresh_scores(week_offset, gains=None):
        if gains is None:
            gains = (future_probabilities[week_offset] @ ranked_missing().astype(numpy.float32)).astype(float)
            if alerts_in_plan is not None:
                gains = gains + alerts_in_plan.gains_this_week(week_offset, problem.number_of_trips)
        usable = may_use & (gains > 0) & (problem.trip_costs <= budget_left + COST_TOLERANCE)
        if week_offset in guard_of_week:
            usable = usable & guard_of_week[week_offset]
        if week_offset == 0 and state.hours_limits is not None:
            usable = usable & fits_this_week()
        # later weeks keep the usual hours when this week has a longer day
        if week_offset > 0 and getattr(problem, "later_hours_limit", None) is not None:
            usable = usable & (problem.trip_hours <= problem.later_hours_limit + HOURS_TOLERANCE)
        return numpy.where(usable, gains / score_divisor, -numpy.inf)

    # Score every (week, trip) once and put each week in the heap with its best score (negated: heapq pops the smallest).
    all_gains = (future_probabilities @ ranked_missing().astype(numpy.float32)).astype(float)  # (weeks left, trips)
    if alerts_in_plan is not None:
        all_gains = all_gains + alerts_in_plan.upper_bound_on_gains(number_of_weeks_left, problem.number_of_trips)
    weeks = []
    for week_offset in range(number_of_weeks_left):
        if week_offset == 0 and first_action is not None:
            continue  # the current week's action is already decided
        if outings_in_week[week_offset] >= problem.outings_allowed(state, week_offset):
            continue  # this week's outings are all done
        best_score = fresh_scores(week_offset, all_gains[week_offset]).max()
        if best_score > -numpy.inf:
            weeks.append((-best_score, week_offset))
    heapq.heapify(weeks)

    while len(weeks) > 0:
        negative_old_score, week_offset = heapq.heappop(weeks)
        scores = fresh_scores(week_offset)
        trip = int(numpy.argmax(scores))  # ties: the lowest trip number
        if scores[trip] == -numpy.inf:
            continue  # nothing left to gain this week (or nothing affordable): drop the week
        if len(weeks) > 0 and scores[trip] < -weeks[0][0]:
            heapq.heappush(weeks, (-scores[trip], week_offset))
            continue

        add_trip(week_offset, trip)
        if outings_in_week[week_offset] < problem.outings_allowed(state, week_offset):
            heapq.heappush(weeks, (-scores[trip], week_offset))  # room for another outing this week

    expected_new_species = number_unseen - probability_missing.sum()
    if alerts_in_plan is not None:
        expected_new_species += alerts_in_plan.expected_species_found()
    return plan, expected_new_species


def best_greedy_plan(problem, state, alert_forecasts=None, first_action=None, allowed_trips=None):
    """The better of the two greedy plans, ranked by gain and by gain per dollar (Sec. 4.1).

    Taking the better of the two guards against the per-dollar ranking skipping one great but expensive trip. With no
    money limit only the plan ranked by gain is built; with one outing a week that is greedy on a partition matroid,
    guaranteed at least half the best plan's value (Fisher, Nemhauser & Wolsey 1978). With two outings a week the guard
    breaks that structure, and tests/test_optimality_gap.py measures the gap on the toy world instead.
    """
    if math.isinf(state.budget_remaining):
        return build_greedy_plan(problem, state, False, alert_forecasts, first_action, allowed_trips)
    plan_per_dollar, value_per_dollar = build_greedy_plan(
        problem, state, True, alert_forecasts, first_action, allowed_trips
    )
    plan_by_species, value_by_species = build_greedy_plan(
        problem, state, False, alert_forecasts, first_action, allowed_trips
    )
    if value_by_species > value_per_dollar:
        return plan_by_species, value_by_species
    return plan_per_dollar, value_per_dollar
