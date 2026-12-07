"""The simulated world for the regional experiments (report Sec. 5.1).

Two ideas keep the comparison between planners fair and precise.

The planning model and the world are separate. A planner decides with the planning problem (tables built from
2016-2024), but what it sees is decided by the world problem (tables built from 2025, the held-out year). By default
the two are the same.

Every planner faces common random numbers. Before simulated year i starts, one random number is drawn for every (week,
hotspot, species), so two planners that visit hotspot h in week w detect the same species there, whichever outing took
them. With alerts, the year's rarities (arrivals, stays, reports) are also drawn in advance, since none of it depends on
the birder. A difference between planners then reflects their decisions, not their luck, and each planner's own
randomness uses a separate generator so it cannot change the world.

The module also has the parts of the model the website never needs: the generative model `step`, the rare birds'
arrivals, stays and reports with the weekly belief update (report Sec. 2, Eq. 1), and the alignment of two tables
folders on the same hotspots and species.
"""

import math
import multiprocessing
import os
import time

import numpy

from bigbird.alerts import ALERTS_FILE_NAME, Alert, AlertModel, rare_species_names_in_folder
from bigbird.inputs import COST_TOLERANCE, NUMBER_OF_WEEKS, STAY_HOME, Tables, load_tables, read_json, remove_species
from bigbird.planner import BigYearProblem, State, trips_of_action


def initial_state(problem):
    """The state on January 1: week 0, the full budget, nothing seen."""
    return State(0, problem.total_budget, numpy.zeros(problem.number_of_species, dtype=bool))


def number_of_species_seen(state):
    return int(state.species_seen.sum())


def is_terminal(problem, state):
    return state.week >= NUMBER_OF_WEEKS


def feasible_actions(problem, state):
    """Staying home and every affordable single trip."""
    actions = [STAY_HOME]
    for action in range(problem.number_of_trips):
        if problem.can_afford(state, action):
            actions.append(action)
    return actions


def feasible_week_actions(problem, state):
    """Every action of a week as a list of trips.

    That is `[]`, every affordable trip, and with two outings a week every affordable pair that passes the guard, lower
    trip number first. Used by the exact solver of the tests (`tests/exact_solver.py`) on tiny problems.
    """
    actions = [[]]
    for first in range(problem.number_of_trips):
        if problem.can_afford(state, first):
            actions.append([first])
    if problem.outings_per_week > 1:
        for first in range(problem.number_of_trips):
            passes = problem.trips_passing_guard(problem.trips[first].hotspot_indices)
            for second in range(first + 1, problem.number_of_trips):
                cost = problem.trip_costs[first] + problem.trip_costs[second]
                if passes[second] and cost <= state.budget_remaining + COST_TOLERANCE:
                    actions.append([first, second])
    return actions


def week_detection_probabilities(problem, week, trips):
    """The chance that a week's trips find each table species, 1 - prod over trips of (1 - q)."""
    if len(trips) == 1:
        return problem.trip_probabilities_by_week[week, trips[0]]
    probability_missed = numpy.ones(problem.number_of_table_species)
    for trip in trips:
        probability_missed = probability_missed * (1 - problem.trip_probabilities_by_week[week, trip].astype(float))
    return 1 - probability_missed


def step(problem, state, action, rng):
    """The generative model: sample the next state and the reward of taking `action` in `state`.

    Args:
        action: one trip, STAY_HOME, or a week's list of trips (see `trips_of_action` in `bigbird/planner.py`).
        rng: a numpy random generator.
    """
    trips = trips_of_action(action)
    if len(trips) == 0:
        next_state, reward = step_with_detections(problem, state, action, None)
    else:
        random_numbers = rng.random(problem.number_of_species)  # one per species (alert-only species: never found here)
        detected = numpy.zeros(problem.number_of_species, dtype=bool)
        detected[: problem.number_of_table_species] = random_numbers[
            : problem.number_of_table_species
        ] < week_detection_probabilities(problem, state.week, trips)
        next_state, reward = step_with_detections(problem, state, action, detected)
    if problem.alert_model is None:
        return next_state, reward
    return sample_alert_outcomes(problem, state, action, next_state, reward, rng)


def sample_alert_outcomes(problem, state, action, next_state, reward, rng):
    """Sample the alert part of the transition, as a planner imagining the future would.

    Whether each alerted bird is present is sampled from its belief, then whether it is detected and re-reported and
    which new rarities are reported, and finally every belief gets its update. This is the transition of the
    belief-state MDP.
    """
    alert_model = problem.alert_model
    hotspots_visited = hotspots_on_trip(problem, action)
    species_seen = next_state.species_seen
    was_reported = []
    was_missed = []
    for alert in state.alerts:
        is_present = rng.random() < alert.probability_present
        missed = False
        if alert.hotspot in hotspots_visited and not species_seen[alert.species]:
            if is_present and rng.random() < alert_model.detection_probability:
                species_seen = species_seen.copy()
                species_seen[alert.species] = True
                reward += 1
            else:
                missed = True
        was_reported.append(is_present and rng.random() < alert_model.report_probability)
        was_missed.append(missed)

    new_reports = []
    for species, hotspot in sample_new_reports(alert_model, state.week, rng):
        new_reports.append((None, species, hotspot))
    alerts = next_alerts(alert_model, state.alerts, species_seen, was_reported, was_missed, new_reports)
    return State(next_state.week, next_state.budget_remaining, species_seen, alerts), reward


def hotspots_on_trip(problem, action):
    """The set of hotspots an action visits: every stop of every trip of the week."""
    hotspots = set()
    for trip in trips_of_action(action):
        hotspots |= set(problem.trips[trip].hotspot_indices)
    return hotspots


def step_with_detections(problem, state, action, detected):
    """The transition for the table species, with the detections supplied by the caller.

    `step` flips one coin per species with the trip's probability; the simulated world flips one per species at each
    stop instead, for common random numbers. Alerts are left to the caller. A week's trips are paid one after another,
    and each must be affordable with what is left.

    Args:
        action: one trip, STAY_HOME, or a week's list of trips.
        detected: boolean per species for all of the week's trips together; None for staying home.
    """
    trips = trips_of_action(action)
    if len(trips) == 0:
        return State(state.week + 1, state.budget_remaining, state.species_seen, state.alerts), 0
    if len(trips) > problem.outings_per_week:
        raise ValueError(
            "{} trips in one week, but outings_per_week is {}".format(len(trips), problem.outings_per_week)
        )
    budget_remaining = state.budget_remaining
    for trip in trips:
        if problem.trip_costs[trip] > budget_remaining + COST_TOLERANCE:
            raise ValueError(
                "trip '{}' costs ${:.2f} but only ${:.2f} is left".format(
                    problem.trips[trip].name, problem.trip_costs[trip], budget_remaining
                )
            )
        budget_remaining = budget_remaining - problem.trip_costs[trip]

    new_species = detected & ~state.species_seen
    next_state = State(
        state.week + 1,
        budget_remaining,
        state.species_seen | detected,
        state.alerts,
    )
    return next_state, int(new_species.sum())


# The rare birds' side of the alert model; `bigbird/alerts.py` has the belief the planner uses.


def number_of_stay_types(alert_model):
    return len(alert_model.stay_type_names)


def first_belief(alert_model):
    """The belief about a bird whose first report was just read.

    It was present last week, so its stay type follows the overall fractions, and it is present this week if it stayed
    one more week.
    """
    return alert_model.stay_type_fractions * alert_model.weekly_stay_probabilities


def update_belief(alert_model, belief, was_reported, visited_and_missed):
    """Update one alert's belief from this week to next week (report Sec. 2, Eq. 1).

    A report means the bird was present, so "gone" gets probability 0. Silence is more likely if the bird is gone: if it
    is present, the chance of silence is (1 - report probability), times (1 - detection probability) if the birder
    looked and missed. Each stay type is then multiplied by its weekly stay probability for next week.

    Args:
        was_reported: whether other birders reported the bird this week.
        visited_and_missed: whether the birder visited its hotspot this week without detecting it.
    """
    if was_reported:
        total = belief.sum()
        if total > 0:
            present_this_week = belief / total
        else:
            present_this_week = alert_model.stay_type_fractions  # we had written it off; start over
    else:
        chance_of_silence_if_present = 1 - alert_model.report_probability
        if visited_and_missed:
            chance_of_silence_if_present *= 1 - alert_model.detection_probability
        present_and_silent = belief * chance_of_silence_if_present
        gone = 1 - belief.sum()
        total = present_and_silent.sum() + gone
        if total > 0:
            present_this_week = present_and_silent / total
        else:
            present_this_week = numpy.zeros(len(belief))
    return present_this_week * alert_model.weekly_stay_probabilities


def belief_from_report_history(alert_model, first_report_week, last_report_week, current_week, missed_weeks=()):
    """The weekly belief about an alert, replayed from its report weeks.

    Reports from week a are read before deciding in week a + 1, as in the simulation, so even a bird reported last week
    has to stay one more week to be found. Up to the last report the bird was certainly present, so each of those weeks
    counts as a week with a report; every later week is a week of silence. For example, with 70% short stays (stay
    probability 0.25) and 30% long stays (0.9), a bird reported in week 10 only has 0.7 x 0.25 + 0.3 x 0.9 = 0.445
    chance of being there in week 11.

    Args:
        first_report_week: the week the bird was first reported.
        last_report_week: the week of the most recent report.
        current_week: the week being decided; it must come after the last report.
        missed_weeks: weeks in which the birder visited its hotspot and did not find it.

    Returns:
        The belief for current_week: P(present this week and of stay type j).
    """
    if not first_report_week <= last_report_week < current_week:
        raise ValueError("expected first report <= last report < current week")
    belief = alert_model.stay_type_fractions  # present in the week of the first report
    for week in range(first_report_week, current_week):
        was_reported = week <= last_report_week
        belief = update_belief(alert_model, belief, was_reported, week in missed_weeks)
    return belief


def sample_new_reports(alert_model, week, rng):
    """Sample the rarities first reported in one week.

    The number of arrivals of each rare species is Poisson. Returns a list of (species index, hotspot index).
    """
    new_reports = []
    number_of_arrivals = rng.poisson(alert_model.arrivals_per_week[week])
    for rare_species_number in numpy.nonzero(number_of_arrivals)[0]:
        for _ in range(number_of_arrivals[rare_species_number]):
            hotspot = int(rng.choice(len(alert_model.hotspot_probabilities), p=alert_model.hotspot_probabilities))
            new_reports.append((alert_model.rare_species_indices[rare_species_number], hotspot))
    return new_reports


def sample_year(alert_model, rng):
    """Sample a whole year of rarities.

    Nothing here depends on the birder, so the year is drawn in advance and every planner faces the same rarities.
    """
    events = []
    for week in range(NUMBER_OF_WEEKS):
        for species, hotspot in sample_new_reports(alert_model, week, rng):
            stay_type = int(rng.choice(number_of_stay_types(alert_model), p=alert_model.stay_type_fractions))
            last_week_present = week
            report_weeks = {week}
            next_week = week + 1
            while next_week < NUMBER_OF_WEEKS and rng.random() < alert_model.weekly_stay_probabilities[stay_type]:
                last_week_present = next_week
                if rng.random() < alert_model.report_probability:
                    report_weeks.add(next_week)
                next_week += 1
            detection_numbers = rng.random(NUMBER_OF_WEEKS)
            events.append(
                AlertEvent(species, hotspot, week, stay_type, last_week_present, report_weeks, detection_numbers)
            )
    return events


FORGET_ALERT_BELOW = 0.001  # alerts less likely than this to still be present are dropped


def load_alert_model(folder, tables):
    filename = os.path.join(folder, ALERTS_FILE_NAME)
    if not os.path.exists(filename):
        raise ValueError("{} not found; this tables folder has no alert model".format(filename))
    return AlertModel(read_json(filename), tables)


class AlertEvent:
    """One rarity in the simulated world, the truth that planners never see.

    Attributes:
        species, hotspot: which rare species, and where.
        first_report_week: the week other birders first reported it.
        stay_type: its hidden stay type.
        last_week_present: the last week it is at the hotspot.
        report_weeks: the weeks in which other birders report it.
        detection_numbers: one random number per week; the birder detects the bird on a visit in week w if
            detection_numbers[w] < detection_probability, the same luck for every planner.
    """

    def __init__(
        self, species, hotspot, first_report_week, stay_type, last_week_present, report_weeks, detection_numbers
    ):
        self.species = species
        self.hotspot = hotspot
        self.first_report_week = first_report_week
        self.stay_type = stay_type
        self.last_week_present = last_week_present
        self.report_weeks = report_weeks
        self.detection_numbers = detection_numbers

    def can_be_found(self, week):
        """Whether the birder can find the bird in `week`: after its first report, while it is still there."""
        return self.first_report_week < week <= self.last_week_present


def next_alerts(alert_model, alerts, species_seen, was_reported, was_missed, new_reports):
    """The planner's alerts for next week.

    An alert disappears once its species is on the year list or the bird is almost certainly gone.

    Args:
        alerts: this week's alerts, a tuple of Alert.
        species_seen: the year list after this week's birding.
        was_reported: for each alert, whether the bird was re-reported this week.
        was_missed: for each alert, whether the birder visited its hotspot this week and missed the bird.
        new_reports: (event_id, species, hotspot) for each bird first reported this week.
    """
    updated_alerts = []
    for index in range(len(alerts)):
        alert = alerts[index]
        if species_seen[alert.species]:
            continue
        belief = update_belief(alert_model, alert.belief, was_reported[index], was_missed[index])
        if belief.sum() < FORGET_ALERT_BELOW:
            continue
        updated_alerts.append(Alert(alert.event_id, alert.species, alert.hotspot, belief))

    for event_id, species, hotspot in new_reports:
        if species_seen[species]:
            continue
        updated_alerts.append(Alert(event_id, species, hotspot, first_belief(alert_model)))
    return tuple(updated_alerts)


def align_tables(planning_tables, world_tables):
    """Make the planning tables and the world tables describe the same hotspots and species, in the same order.

    The world tables are reordered to match the planning hotspots; every planning hotspot must be in the world tables
    (build them with `--hotspots-from`). Both get the union of the species lists, and a species missing from one gets
    probability 0 there: a rarity that only showed up in 2025 is not expected by the planner but still counts if seen.

    Returns:
        (aligned planning tables, aligned world tables).
    """
    world_hotspot_position = {}
    for index in range(world_tables.number_of_hotspots()):
        world_hotspot_position[world_tables.hotspots[index]["locality_id"]] = index
    hotspot_order = []
    for locality_id in planning_tables.locality_ids():
        if locality_id not in world_hotspot_position:
            raise ValueError(
                "hotspot {} is in the planning tables but not the world tables; "
                "rebuild the world tables with --hotspots-from".format(locality_id)
            )
        hotspot_order.append(world_hotspot_position[locality_id])

    # Union of species: planning species first (in their order), then any world-only species
    all_species = list(planning_tables.species)
    known_names = set(planning_tables.species_names())
    for species in world_tables.species:
        if species["common_name"] not in known_names:
            all_species.append(species)
            known_names.add(species["common_name"])

    planning_rows = list(range(planning_tables.number_of_hotspots()))
    aligned_planning = Tables(
        rearrange_probabilities(planning_tables, planning_rows, all_species),
        planning_tables.checklist_counts,
        planning_tables.hotspots,
        all_species,
        planning_tables.metadata,
    )
    aligned_world = Tables(
        rearrange_probabilities(world_tables, hotspot_order, all_species),
        world_tables.checklist_counts[hotspot_order],
        [world_tables.hotspots[row] for row in hotspot_order],
        all_species,
        world_tables.metadata,
    )
    return aligned_planning, aligned_world


def rearrange_probabilities(tables, hotspot_rows, species_list):
    """The probability table with the given hotspot rows, in that order, and species; missing species get 0."""
    position_of_name = {}
    for index in range(tables.number_of_species()):
        position_of_name[tables.species[index]["common_name"]] = index

    rearranged = numpy.zeros((len(hotspot_rows), NUMBER_OF_WEEKS, len(species_list)))
    for new_index in range(len(species_list)):
        old_index = position_of_name.get(species_list[new_index]["common_name"])
        if old_index is not None:
            rearranged[:, :, new_index] = tables.probabilities[hotspot_rows, :, old_index]
    return rearranged


def load_problems(tables_folder, world_tables_folder, profile, use_alerts):
    """Build the planning problem and the world problem from tables folders.

    Args:
        tables_folder: the tables the planners plan with.
        world_tables_folder: the tables that decide what is seen; None means the same tables.
        profile: a UserProfile.
        use_alerts: also load the alert model (alerts.json in tables_folder), for planning and for the world.

    Returns:
        (planning_problem, world_problem).
    """
    # Species the planning folder calls rare are found only through alerts, so they leave the detection table in both
    # the planner's model and the world, even if the world's own year would class them differently. Without alerts they
    # are not part of the simulated year.
    rare_species_names = rare_species_names_in_folder(tables_folder)
    planning_tables = remove_species(load_tables(tables_folder), rare_species_names)
    if world_tables_folder is None:
        world_tables = planning_tables
    else:
        world_tables = remove_species(load_tables(world_tables_folder), rare_species_names)
        planning_tables, world_tables = align_tables(planning_tables, world_tables)

    planning_alert_model = None
    world_alert_model = None
    if use_alerts:
        planning_alert_model = load_alert_model(tables_folder, planning_tables)
        world_alert_model = load_alert_model(tables_folder, world_tables)
    planning_problem = BigYearProblem(planning_tables, profile, planning_alert_model)
    # The world uses the planner's outing list, built from the planning tables.
    world_problem = BigYearProblem(
        world_tables,
        profile,
        world_alert_model,
        for_planning=False,
        outing_list=(planning_problem.trips, planning_problem.unreachable_hotspots),
    )
    return planning_problem, world_problem


class World:
    """One realization of the world: which species would be detected on a visit to each hotspot in each week, and, with
    alerts, the year's rarities.

    Args:
        belief_model: the alert model that updates the planner's beliefs; by default the world's own.
    """

    def __init__(self, world_problem, seed, belief_model=None):
        self.problem = world_problem
        rng = numpy.random.default_rng(seed)
        self.random_numbers = rng.random(
            (NUMBER_OF_WEEKS, len(world_problem.hotspot_probabilities_by_week[0]), world_problem.number_of_species)
        )

        self.alert_events = []
        self.belief_model = belief_model
        if world_problem.alert_model is not None:
            alert_rng = numpy.random.default_rng([seed, 2])  # separate from the random numbers above
            self.alert_events = sample_year(world_problem.alert_model, alert_rng)
            if self.belief_model is None:
                self.belief_model = world_problem.alert_model

    def detections(self, week, action):
        """The species the birder detects on `action` (one trip or a week's list) in `week`.

        Species s is detected at stop h if random_numbers[week, h, s] < p[h, week, s], and on the outing if at any stop,
        so the chance of missing it is the product over stops of (1 - p), the model's q. Two outings in a week are
        simulated together as planned at the start of the week; the guard keeps them at different hotspots, so no number
        is used twice.
        """
        detected = numpy.zeros(self.problem.number_of_species, dtype=bool)
        for trip in trips_of_action(action):
            for hotspot in self.problem.trips[trip].hotspot_indices:
                detected |= (
                    self.random_numbers[week, hotspot] < self.problem.hotspot_probabilities_by_week[week, hotspot]
                )
        return detected

    def step(self, state, action):
        """What actually happens when the birder takes `action` in `state`."""
        if len(trips_of_action(action)) == 0:
            next_state, reward = step_with_detections(self.problem, state, action, None)
        else:
            next_state, reward = step_with_detections(self.problem, state, action, self.detections(state.week, action))
        if self.problem.alert_model is None:
            return next_state, reward

        # Chasing: every rarity truly present at a visited hotspot can be detected
        week = state.week
        hotspots_visited = hotspots_on_trip(self.problem, action)
        species_seen = next_state.species_seen
        for event in self.alert_events:
            if event.hotspot in hotspots_visited and event.can_be_found(week) and not species_seen[event.species]:
                if event.detection_numbers[week] < self.problem.alert_model.detection_probability:
                    species_seen = species_seen.copy()
                    species_seen[event.species] = True
                    reward += 1

        # What the planner learns this week about the alerts it has
        events_reported = set()
        for event_id in range(len(self.alert_events)):
            if week in self.alert_events[event_id].report_weeks:
                events_reported.add(event_id)
        was_reported = []
        was_missed = []
        events_the_planner_has = set()
        for alert in state.alerts:
            events_the_planner_has.add(alert.event_id)
            was_reported.append(alert.event_id in events_reported)
            was_missed.append(alert.hotspot in hotspots_visited and not species_seen[alert.species])

        # A report of a bird the planner has no alert for is a new alert
        new_reports = []
        for event_id in sorted(events_reported):
            if event_id not in events_the_planner_has:
                event = self.alert_events[event_id]
                new_reports.append((event_id, event.species, event.hotspot))

        alerts = next_alerts(self.belief_model, state.alerts, species_seen, was_reported, was_missed, new_reports)
        return State(next_state.week, next_state.budget_remaining, species_seen, alerts), reward

    def state_with_true_presence(self, state):
        """The same state with every alert's belief replaced by the truth this week (for OraclePlanner).

        A bird that is present gets probability 1, split over the stay types as the planner believed; one that has left
        gets 0.
        """
        alerts = []
        for alert in state.alerts:
            event = self.alert_events[alert.event_id]
            if event.can_be_found(state.week) and alert.probability_present > 0:
                belief = alert.belief / alert.probability_present
            else:
                belief = numpy.zeros(len(alert.belief))
            alerts.append(Alert(alert.event_id, alert.species, alert.hotspot, belief))
        return State(state.week, state.budget_remaining, state.species_seen, tuple(alerts))

    def number_of_rare_species_seen(self, state):
        if self.problem.alert_model is None:
            return 0
        return int(state.species_seen[self.problem.alert_model.rare_species_indices].sum())


def check_problems_match(planning_problem, world_problem):
    """Check that the planning and world problems describe the same trips and species."""
    planning_trips = [trip.name for trip in planning_problem.trips]
    world_trips = [trip.name for trip in world_problem.trips]
    if planning_trips != world_trips:
        raise ValueError("the planning and world problems have different trips; align the tables first")
    if planning_problem.species_names != world_problem.species_names:
        raise ValueError("the planning and world problems have different species; align the tables first")
    if (planning_problem.alert_model is None) != (world_problem.alert_model is None):
        raise ValueError("the planning and world problems must both have an alert model, or neither")


def simulate_big_year(planning_problem, world, planner, planning_rng):
    """Simulate one Big Year: the planner decides with `planning_problem` and `world` answers."""
    state = initial_state(world.problem)
    actions = []
    species_by_week = []  # year list size at the end of each week
    budget_by_week = []  # dollars left at the end of each week
    planning_seconds = 0.0

    while not is_terminal(world.problem, state):
        state_shown_to_planner = state
        if getattr(planner, "sees_true_presence", False) and len(state.alerts) > 0:  # the oracle (baselines.py)
            state_shown_to_planner = world.state_with_true_presence(state)

        start_time = time.time()
        action = planner.choose_action(planning_problem, state_shown_to_planner, planning_rng)
        planning_seconds += time.time() - start_time

        state, reward = world.step(state, action)
        actions.append(action)
        species_by_week.append(number_of_species_seen(state))
        budget_by_week.append(state.budget_remaining)

    number_of_trips = 0  # outings (two in a week count as two)
    hours_travelled = 0.0
    money_spent = []
    for action in actions:
        for trip in trips_of_action(action):
            number_of_trips += 1
            hours_travelled += world.problem.trip_hours[trip]
            money_spent.append(world.problem.trip_costs[trip])

    return {
        "final_species": number_of_species_seen(state),
        "rare_species": world.number_of_rare_species_seen(state),
        "money_spent": float(sum(money_spent)),
        "number_of_trips": number_of_trips,
        "hours": hours_travelled,
        "seconds_per_decision": planning_seconds / NUMBER_OF_WEEKS,
        "actions": actions,
        "species_by_week": species_by_week,
        "budget_by_week": budget_by_week,
    }


def simulate_years(job):
    """Simulate a block of years (a range such as range(16, 24)) for every planner.

    Year i uses world seed seed + i and planner seed [seed + i, 1], so results do not depend on how years are split.

    Returns:
        {planner name: per-year results from simulate_big_year, in year order}.
    """
    planning_problem, world_problem, planners, years, seed = job
    results = {}
    for planner in planners:
        results[planner.name] = []
    for year in years:
        world = World(world_problem, seed + year, planning_problem.alert_model)
        for planner in planners:
            planning_rng = numpy.random.default_rng([seed + year, 1])  # the planner's own randomness
            results[planner.name].append(simulate_big_year(planning_problem, world, planner, planning_rng))
    return results


def run_experiment(planning_problem, world_problem, planners, number_of_years, seed=0, show_progress=True, workers=1):
    """Simulate `number_of_years` Big Years for every planner, with common random numbers.

    Args:
        workers: processes to use. With more than one, the years are cut into one block per worker; with one, into
            blocks of 10 so progress can be printed. Each year has its own seeds, so every value gives the same results.

    Returns:
        {planner name: per-year results from simulate_big_year}.
    """
    check_problems_match(planning_problem, world_problem)
    if workers > 1:
        years_per_job = math.ceil(number_of_years / workers)
    else:
        years_per_job = 10
    jobs = []
    for first_year in range(0, number_of_years, years_per_job):
        years = range(first_year, min(first_year + years_per_job, number_of_years))
        jobs.append((planning_problem, world_problem, planners, years, seed))

    results = {}
    for planner in planners:
        results[planner.name] = []
    start_time = time.time()
    years_done = 0
    pool = None
    if workers > 1:
        # Each process gets its own copy of the problems and planners, and pool.imap keeps the blocks in order. One BLAS
        # thread per process, since the processes already use every core; new processes read these when they start.
        for variable in ["OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"]:
            os.environ[variable] = "1"
        pool = multiprocessing.Pool(workers)
        finished_jobs = pool.imap(simulate_years, jobs)
    else:
        finished_jobs = map(simulate_years, jobs)
    for job, job_results in zip(jobs, finished_jobs):
        for name in results:
            results[name].extend(job_results[name])
        years_done += len(job[3])
        if show_progress:
            print(
                "  {} / {} years simulated ({:.0f} s so far)".format(
                    years_done, number_of_years, time.time() - start_time
                )
            )
    if pool is not None:
        pool.close()
        pool.join()
    return results


def summarize(planner_results):
    """Summary statistics for one planner.

    The standard error is std / sqrt(n); mean +/- 1.96 standard errors is an approximate 95% confidence interval.
    """
    final_species = numpy.array([year["final_species"] for year in planner_results], dtype=float)
    number_of_years = len(final_species)
    if number_of_years > 1:
        standard_deviation = final_species.std(ddof=1)
    else:
        standard_deviation = 0.0
    return {
        "mean_species": final_species.mean(),
        "mean_rare_species": numpy.mean([year["rare_species"] for year in planner_results]),
        "std_species": standard_deviation,
        "standard_error": standard_deviation / numpy.sqrt(number_of_years),
        "min_species": final_species.min(),
        "max_species": final_species.max(),
        "mean_trips": numpy.mean([year["number_of_trips"] for year in planner_results]),
        "mean_hours": numpy.mean([year["hours"] for year in planner_results]),
        "mean_money_spent": numpy.mean([year["money_spent"] for year in planner_results]),
        "seconds_per_decision": numpy.mean([year["seconds_per_decision"] for year in planner_results]),
    }


def paired_differences(results, reference_name):
    """Every planner's per-year difference from a reference planner.

    Year i has the same world for every planner, so the difference's standard error is much smaller than those of the
    two means; that is the benefit of common random numbers.

    Returns:
        {planner name: {"mean_difference", "standard_error", "fraction_better", "fraction_worse"}}.
    """
    reference = numpy.array([year["final_species"] for year in results[reference_name]], dtype=float)
    differences = {}
    for planner_name, planner_results in results.items():
        if planner_name == reference_name:
            continue
        species = numpy.array([year["final_species"] for year in planner_results], dtype=float)
        difference = species - reference
        if len(difference) > 1:
            standard_error = difference.std(ddof=1) / numpy.sqrt(len(difference))
        else:
            standard_error = 0.0
        differences[planner_name] = {
            "mean_difference": difference.mean(),
            "standard_error": standard_error,
            "fraction_better": float((difference > 0).mean()),
            "fraction_worse": float((difference < 0).mean()),
        }
    return differences
