"""Baseline planners for the regional experiments (report Sec. 4.2).

Every planner has a `name` and `choose_action(problem, state, rng)`, which returns the week's action: a list of up to
`problem.outings_per_week` trip numbers, `[]` for staying home. With two outings a week, each planner picks the second
outing the same way as the first, given the first.

    RandomPlanner            any affordable action, uniformly at random
    GreedyPlanner            the most expected new species this week
    PacedGreedyPlanner       greedy, but never spending faster than a weekly allowance
    RecedingHorizonPlanner   Big Bird's planner (`bigbird/planner.py`): replan the year, take this week's trips
    OraclePlanner            receding horizon told which alerted birds are truly present; not a real planner, it shows
                             what the hidden state costs
    RecedingHorizonWithCandidatesPlanner  receding horizon that also values a few forced first actions (a rollout)

MCTS is in `experiments/mcts.py`. `make_planner` turns a short name ("greedy", "horizon-1stop", ...) into a planner.
The website never imports this module.
"""

import math

import numpy

from bigbird.inputs import COST_TOLERANCE, NUMBER_OF_WEEKS, STAY_HOME
from bigbird.planner import State, best_greedy_plan, trips_in_week
from bigbird.screens import SHORT_OUTING_HOURS, THIN_BELOW
from experiments.simulator import feasible_actions


class RecedingHorizonPlanner:
    """Replan the rest of the year every week and take the plan's trips for this week.

    With alerts, the plan chases the birds currently alerted, weighted by the chance each is still there; it does not
    anticipate alerts that have not arrived. `use_alerts=False` ignores alerts entirely, and `single_stop_only=True`
    allows only one-stop trips, which measures what multi-stop outings add.
    """

    def __init__(self, use_alerts=True, single_stop_only=False):
        self.use_alerts = use_alerts
        self.single_stop_only = single_stop_only
        if use_alerts:
            self.name = "Receding horizon"
        else:
            self.name = "Receding horizon (ignores alerts)"
        if single_stop_only:
            self.name += " (one stop)"

    def choose_action(self, problem, state, rng):
        alert_forecasts = None if self.use_alerts else []
        allowed_trips = None
        if self.single_stop_only:
            allowed_trips = numpy.array([len(trip.hotspot_indices) == 1 for trip in problem.trips], dtype=bool)
        plan, _ = best_greedy_plan(problem, state, alert_forecasts, allowed_trips=allowed_trips)
        return trips_in_week(plan, state.week)


class RandomPlanner:
    """Pick a feasible action, staying home included, uniformly at random.

    With two outings a week, the second is drawn the same way among staying home and the affordable trips that pass the
    guard with the first.
    """

    name = "Random"

    def choose_action(self, problem, state, rng):
        actions = feasible_actions(problem, state)
        first = actions[rng.integers(len(actions))]
        if first == STAY_HOME:
            return []
        if problem.outings_per_week == 1:
            return [first]
        passes = problem.trips_passing_guard(problem.trips[first].hotspot_indices)
        budget_after = state.budget_remaining - problem.trip_costs[first]
        seconds = [STAY_HOME]
        for action in range(problem.number_of_trips):
            if passes[action] and problem.trip_costs[action] <= budget_after + COST_TOLERANCE:
                seconds.append(action)
        second = seconds[rng.integers(len(seconds))]
        return [first] if second == STAY_HOME else [first, second]


def best_trip_this_week(problem, state, spending_limit, usable=None):
    """The trip costing at most `spending_limit` with the most expected new species this week.

    Args:
        usable: optional boolean per trip; only trips marked True count.

    Returns:
        A trip number, or STAY_HOME if no trip is affordable or none is expected to find anything new.
    """
    expected_new_species = problem.expected_new_species_this_week(state)
    best_action = STAY_HOME
    best_value = 0.0
    for action in range(problem.number_of_trips):
        affordable = problem.trip_costs[action] <= spending_limit + COST_TOLERANCE
        if usable is not None and not usable[action]:
            continue
        if affordable and expected_new_species[action] > best_value:
            best_action = action
            best_value = expected_new_species[action]
    return best_action


def best_second_trip(problem, state, first, spending_limit):
    """The best second outing this week, given the first.

    The trip must pass the guard with `first` and cost at most `spending_limit` (the money left after the first). Its
    value is the expected new species the first would miss, the sum over unseen species of q2 (1 - q1), since the
    first's outcome is not known yet. Alerted birds at hotspots the first does not visit add P(present) x d, as on the
    first outing; an alerted species also on the first outing is not discounted, a small overcount in a baseline.

    Returns:
        A trip number, or STAY_HOME if no trip adds anything.
    """
    number = problem.number_of_table_species
    chance_missing = (~state.species_seen[:number]).astype(float) * (
        1 - problem.trip_probabilities_by_week[state.week, first].astype(float)
    )
    gains = (problem.trip_probabilities_by_week[state.week] @ chance_missing.astype(numpy.float32)).astype(float)
    if len(state.alerts) > 0:
        first_hotspots = problem.trips[first].hotspot_indices
        alerts_left = tuple(alert for alert in state.alerts if alert.hotspot not in first_hotspots)
        with_alerts = problem.expected_new_species_this_week(
            State(state.week, state.budget_remaining, state.species_seen, alerts_left)
        )
        without_alerts = problem.expected_new_species_this_week(
            State(state.week, state.budget_remaining, state.species_seen)
        )
        gains = gains + (with_alerts - without_alerts)
    passes = problem.trips_passing_guard(problem.trips[first].hotspot_indices)
    best_action = STAY_HOME
    best_value = 0.0
    for action in range(problem.number_of_trips):
        affordable = problem.trip_costs[action] <= spending_limit + COST_TOLERANCE
        if passes[action] and affordable and gains[action] > best_value:
            best_action = action
            best_value = gains[action]
    return best_action


def greedy_week(problem, state, spending_limit):
    """The best trip this week, then with two outings a week the best second trip, within `spending_limit` in all."""
    first = best_trip_this_week(problem, state, spending_limit)
    if first == STAY_HOME:
        return []
    if problem.outings_per_week == 1:
        return [first]
    second = best_second_trip(problem, state, first, spending_limit - problem.trip_costs[first])
    return [first] if second == STAY_HOME else [first, second]


class GreedyPlanner:
    """Maximize expected new species this week, ignoring the future.

    Some new species are almost always expected, so greedy takes a trip every week until the money runs out.
    """

    name = "Greedy"

    def choose_action(self, problem, state, rng):
        return greedy_week(problem, state, state.budget_remaining)


class PacedGreedyPlanner:
    """Greedy within a weekly allowance.

    By the end of week w at most (w + 1) / 52 of the budget may be spent. Unspent allowance carries over, so the planner
    can save for an expensive trip, but it is still short-sighted about where and when to go.
    """

    name = "Paced greedy"

    def choose_action(self, problem, state, rng):
        if not problem.has_money_limit:
            return greedy_week(problem, state, math.inf)  # nothing to pace
        allowed_spending_so_far = problem.total_budget * (state.week + 1) / NUMBER_OF_WEEKS
        already_spent = problem.total_budget - state.budget_remaining
        allowance = min(allowed_spending_so_far - already_spent, state.budget_remaining)
        return greedy_week(problem, state, allowance)


class OraclePlanner(RecedingHorizonPlanner):
    """Receding horizon told which alerted birds are truly present this week.

    The simulator (`experiments/simulator.py`) replaces each alert's belief with the truth before asking this planner.
    No real birder knows that, so the gap to the ordinary receding horizon planner is what the hidden state costs.
    """

    sees_true_presence = True  # the simulator and the replay look for this

    def __init__(self):
        self.use_alerts = True
        self.single_stop_only = False
        self.name = "Oracle (knows presence)"


# Receding horizon with candidates: a rollout, one step of policy improvement (Kochenderfer, Wheeler & Wray,
# "Algorithms for Decision Making", 2022, ch. 9). Receding horizon takes the first trip of one greedy plan, but a plan
# forced to start with another trip and greedy after it can be worth more. This rule values a few candidate first
# actions by their forced-start greedy plan and takes the best. Receding horizon's own action is a candidate, so the
# choice is never worth more than NEAR_TIE_SPECIES less than it.
#
# The candidates: receding horizon's action, staying home, this week's trip with the most expected new species and with
# the most per dollar, the best short outing (at most SHORT_OUTING_HOURS door to door), the best bike outing, and the
# chase outings for every alerted bird.
CHASE_OUTINGS_TRIED = 3
# Plans whose values by Dec 31 differ by less than this are "about the same". Assumed: the "still there" chances are off
# by about 0.05 and the tables describe an average checklist, so half a species is a judgment call.
NEAR_TIE_SPECIES = 0.5


def best_trips_visiting(problem, state, hotspot, expected_this_week, how_many, per_dollar=False):
    """The `how_many` affordable trips through `hotspot` with the most expected new species (or per dollar)."""
    trips = []
    for trip_number in problem.trips_visiting_hotspot.get(hotspot, []):
        if problem.can_afford(state, trip_number):
            trips.append(trip_number)
    if per_dollar:
        trips.sort(
            key=lambda trip_number: -expected_this_week[trip_number]
            / max(problem.trip_costs[trip_number], COST_TOLERANCE)
        )
    else:
        trips.sort(key=lambda trip_number: -expected_this_week[trip_number])
    return trips[:how_many]


def chase_outings(problem, state, hotspot, expected_this_week, base_action):
    """The outings tried for chasing a bird at `hotspot`.

    These are the CHASE_OUTINGS_TRIED trips through it with the most expected new species this week, the
    CHASE_OUTINGS_TRIED with the most per dollar, and the base action if it goes there. Only a few are tried because one
    hotspot can be on a hundred trips and each candidate needs a plan for the rest of the year.
    """
    trips = best_trips_visiting(problem, state, hotspot, expected_this_week, CHASE_OUTINGS_TRIED)
    for trip_number in best_trips_visiting(problem, state, hotspot, expected_this_week, CHASE_OUTINGS_TRIED, True):
        if trip_number not in trips:
            trips.append(trip_number)
    if base_action != STAY_HOME and base_action not in trips and hotspot in problem.trips[base_action].hotspot_indices:
        trips.append(base_action)
    return trips


def hotspots_to_chase(problem, state):
    """Hotspots of alerted birds whose species is unseen and that some trip visits."""
    hotspots = []
    for alert in state.alerts:
        if not state.species_seen[alert.species] and alert.hotspot in problem.trips_visiting_hotspot:
            if alert.hotspot not in hotspots:
                hotspots.append(alert.hotspot)
    return hotspots


def candidate_first_actions(problem, state, base_action, chase_hotspots):
    """The candidate first actions, base action first.

    Returns:
        (candidates, chase_trips), where chase_trips[hotspot] lists the chase outings for that hotspot.
    """
    expected_this_week = problem.expected_new_species_this_week(state)
    candidates = [base_action, STAY_HOME]
    for per_dollar in [False, True]:
        for trip_number in best_trips_visiting_any(problem, state, expected_this_week, per_dollar):
            if trip_number not in candidates:
                candidates.append(trip_number)
    short = problem.trip_hours <= SHORT_OUTING_HOURS
    bike = numpy.array([trip.travel_mode == "bike" for trip in problem.trips], dtype=bool)
    for allowed in [short, bike]:
        for trip_number in best_trips_visiting_any(problem, state, expected_this_week, False, allowed):
            if trip_number not in candidates:
                candidates.append(trip_number)
    chase_trips = {}
    for hotspot in chase_hotspots:
        chase_trips[hotspot] = chase_outings(problem, state, hotspot, expected_this_week, base_action)
        for trip_number in chase_trips[hotspot]:
            if trip_number not in candidates:
                candidates.append(trip_number)
    return candidates, chase_trips


def best_trips_visiting_any(problem, state, expected_this_week, per_dollar, allowed=None):
    """This week's affordable trip with the most expected new species (or per dollar), as a list of at most one trip.

    Args:
        allowed: optional boolean per trip; only trips marked True count.
    """
    best_trip = None
    best_score = 0.0
    for trip_number in range(problem.number_of_trips):
        if not problem.can_afford(state, trip_number) or (allowed is not None and not allowed[trip_number]):
            continue
        score = expected_this_week[trip_number]
        if per_dollar:
            score = score / max(problem.trip_costs[trip_number], COST_TOLERANCE)
        if score > best_score:
            best_trip, best_score = trip_number, score
    return [] if best_trip is None else [best_trip]


def values_of_first_actions(problem, state, candidates):
    """{action: expected new species by Dec 31 of the best greedy plan that starts with that action}."""
    values = {}
    for action in candidates:
        if action not in values:
            values[action] = best_greedy_plan(problem, state, first_action=action)[1]
    return values


def number_of_thin_stops(problem, state, action):
    """How many of a trip's stops have fewer than THIN_BELOW checklists in this week's pooled window.

    Such a stop's chances are mostly the nearby average (the Beta prior of `pipeline/build_tables.py`).
    """
    return sum(
        1 for stop in problem.trips[action].hotspot_indices if problem.checklist_counts[stop, state.week] < THIN_BELOW
    )


def best_first_action(problem, state, values, candidates):
    """The chosen first action among the valued candidates.

    If staying home is worth the most, stay home. Otherwise, among the outings within NEAR_TIE_SPECIES of the best, take
    the one with the fewest thin stops, then the least driving, then the highest value. Staying home never wins a near
    tie: with no stops and no driving it would win every one.
    """
    best_overall = candidates[0]
    for action in candidates:
        if values[action] > values[best_overall]:
            best_overall = action
    if best_overall == STAY_HOME:
        return STAY_HOME
    visit = problem.profile.hours_birding_per_visit

    def tie_break(action):
        trip = problem.trips[action]
        driving_hours = trip.hours - visit * len(trip.hotspot_indices)
        return (number_of_thin_stops(problem, state, action), round(driving_hours, 6), -values[action])

    near = [
        action
        for action in candidates
        if action != STAY_HOME and values[action] >= values[best_overall] - NEAR_TIE_SPECIES
    ]
    return min(near, key=tie_break)


# The three rules value the same candidates and differ only in which one they take:
#   "tool"            best_first_action: near ties broken by thin stops and driving (horizon+candidates)
#   "best value"      the highest value, no tie-break (candidates-best)
#   "unless beaten"   receding horizon's own trip unless another is worth more than NEAR_TIE_SPECIES more
#                     (horizon-unless-beaten)
CANDIDATE_RULES = {
    "tool": "Receding horizon + candidates",
    "best value": "Candidates, best value",
    "unless beaten": "Receding horizon unless beaten by 0.5",
}

# Valuing the candidates takes most of a minute per decision. Two rules run on the same simulated year face the same
# states until their choices first differ, so the values of recent states are remembered, up to REMEMBERED_STATES.
REMEMBERED_STATES = 200
remembered_values = {}


def state_key(problem, state):
    """A key that is equal exactly when two states of the same problem are equal."""
    alerts = tuple((alert.event_id, alert.species, alert.hotspot, alert.belief.tobytes()) for alert in state.alerts)
    return (id(problem), state.week, float(state.budget_remaining), state.species_seen.tobytes(), alerts)


class RecedingHorizonWithCandidatesPlanner(RecedingHorizonPlanner):
    """Receding horizon that values a few candidate first actions and picks one by `rule` (one outing a week only)."""

    def __init__(self, rule="tool"):
        RecedingHorizonPlanner.__init__(self)
        self.rule = rule
        self.name = CANDIDATE_RULES[rule]

    def choose_action(self, problem, state, rng):
        key = state_key(problem, state)
        if key not in remembered_values:
            if len(remembered_values) >= REMEMBERED_STATES:
                remembered_values.clear()
            if problem.outings_per_week > 1:
                raise ValueError("the candidate rule is for one outing a week")
            base_action = one_outing(RecedingHorizonPlanner.choose_action(self, problem, state, rng))
            candidates, chase_trips = candidate_first_actions(
                problem, state, base_action, hotspots_to_chase(problem, state)
            )
            remembered_values[key] = (candidates, values_of_first_actions(problem, state, candidates))
        candidates, values = remembered_values[key]
        if self.rule == "tool":
            return best_first_action(problem, state, values, candidates)
        base_action = candidates[0]
        best = base_action
        for action in candidates:  # the highest value; ties go to the earlier candidate
            if values[action] > values[best]:
                best = action
        if self.rule == "best value":
            return best
        if values[best] > values[base_action] + NEAR_TIE_SPECIES:
            return best
        return base_action


def one_outing(week_trips):
    """A one-outing week's list of trips as one action: [7] -> 7, [] -> STAY_HOME."""
    if len(week_trips) > 1:
        raise ValueError("expected at most one outing, got {}".format(week_trips))
    return week_trips[0] if len(week_trips) == 1 else STAY_HOME


def make_planner(short_name):
    """The planner for a short name from the command line, e.g. `--planners greedy,horizon`."""
    if short_name == "mcts":
        from experiments.mcts import MonteCarloTreeSearchPlanner  # here, since experiments.mcts imports this module

        return MonteCarloTreeSearchPlanner()
    if short_name == "random":
        return RandomPlanner()
    if short_name == "greedy":
        return GreedyPlanner()
    if short_name == "paced":
        return PacedGreedyPlanner()
    if short_name == "horizon":
        return RecedingHorizonPlanner()
    if short_name == "horizon-no-alerts":
        return RecedingHorizonPlanner(use_alerts=False)
    if short_name == "horizon-1stop":
        return RecedingHorizonPlanner(single_stop_only=True)
    if short_name == "horizon+candidates":
        return RecedingHorizonWithCandidatesPlanner()
    if short_name == "candidates-best":
        return RecedingHorizonWithCandidatesPlanner("best value")
    if short_name == "horizon-unless-beaten":
        return RecedingHorizonWithCandidatesPlanner("unless beaten")
    if short_name == "oracle":
        return OraclePlanner()
    raise ValueError("unknown planner '{}'; choose from {}".format(short_name, ALL_PLANNER_NAMES))


# The planners compared by default without alerts, and with alerts.
PLANNER_NAMES_WITHOUT_ALERTS = ["random", "greedy", "paced", "horizon", "horizon-1stop"]
PLANNER_NAMES_WITH_ALERTS = ["random", "greedy", "paced", "horizon-no-alerts", "horizon", "horizon-1stop", "oracle"]
ALL_PLANNER_NAMES = [
    "mcts",
    "random",
    "greedy",
    "paced",
    "horizon",
    "horizon-no-alerts",
    "horizon-1stop",
    "horizon+candidates",
    "candidates-best",
    "horizon-unless-beaten",
    "oracle",
]
