"""The simulator's alerts (experiments/simulator.py, report Sec. 2 and 3.3): belief updates, plan values, planners."""

import numpy
import pytest

from bigbird.alerts import Alert, AlertForecast, AlertModel
from bigbird.inputs import COST_TOLERANCE, NUMBER_OF_WEEKS, STAY_HOME
from bigbird.planner import BigYearProblem, State, best_greedy_plan, build_greedy_plan, trips_of_action
from bigbird.tests import toy_world
from bigbird.tests.conftest import make_random_tables
from experiments.baselines import PLANNER_NAMES_WITH_ALERTS, RecedingHorizonPlanner, make_planner
from experiments.simulator import (
    World,
    feasible_week_actions,
    first_belief,
    initial_state,
    is_terminal,
    next_alerts,
    number_of_stay_types,
    run_experiment,
    sample_year,
    simulate_big_year,
    step,
    update_belief,
)


@pytest.fixture
def alert_settings():
    return toy_world.make_toy_alert_settings()


@pytest.fixture
def alert_model(alert_settings, toy_tables):
    return AlertModel(alert_settings, toy_tables)


@pytest.fixture
def alert_problem(toy_tables, car_profile, alert_model):
    return BigYearProblem(toy_tables, car_profile, alert_model)


# the same alert model with no new rarities ever arriving, so a fixed plan's value can be checked exactly
@pytest.fixture
def problem_without_arrivals(toy_tables, car_profile, alert_settings):
    for rare_species in alert_settings["rare_species"]:
        rare_species["arrivals_per_year"] = 0.0
    return BigYearProblem(toy_tables, car_profile, AlertModel(alert_settings, toy_tables))


def state_with_alerts(problem, budget=400.0):
    """A state in week 20 with three alerts, two of them for the same species at different hotspots."""
    model = problem.alert_model
    first_rare_species = model.rare_species_indices[0]
    second_rare_species = model.rare_species_indices[1]
    alerts = (
        Alert(None, first_rare_species, 1, first_belief(model)),
        Alert(None, first_rare_species, 3, numpy.array([0.05, 0.60])),
        Alert(None, second_rare_species, 4, numpy.array([0.30, 0.10])),
    )
    species_seen = numpy.zeros(problem.number_of_species, dtype=bool)
    species_seen[:100] = True  # most common birds are already on the list
    return State(20, budget, species_seen, alerts)


def test_first_belief(alert_model):
    # short stay: 0.7 * 0.25, long stay: 0.3 * 0.9
    assert first_belief(alert_model) == pytest.approx([0.175, 0.27])


def test_belief_update_by_hand(alert_model):
    belief = numpy.array([0.2, 0.3])  # P(present) = 0.5

    # Re-reported: certainly present, types in proportion 0.2 : 0.3, then one more week of staying
    assert update_belief(alert_model, belief, True, False) == pytest.approx([0.4 * 0.25, 0.6 * 0.9])

    # Silence: present-and-silent has weight 0.5 * 0.2 = 0.1, gone has weight 0.5
    expected_present = numpy.array([0.2, 0.3]) * 0.2 / 0.6
    assert update_belief(alert_model, belief, False, False) == pytest.approx(expected_present * [0.25, 0.9])

    # Silence and we looked and missed: present weight 0.5 * 0.2 * 0.3 = 0.03, gone 0.5
    expected_present = numpy.array([0.2, 0.3]) * 0.2 * 0.3 / 0.53
    assert update_belief(alert_model, belief, False, True) == pytest.approx(expected_present * [0.25, 0.9])


def test_a_re_report_makes_a_long_stay_more_likely(alert_model):
    belief = first_belief(alert_model)
    share_long_before = belief[1] / belief.sum()
    belief = update_belief(alert_model, belief, True, False)
    assert belief[1] / belief.sum() > share_long_before
    assert belief.sum() > first_belief(alert_model).sum()  # and so the bird is more likely to still be there


# The belief filter (Eq. 1) against brute force: of many simulated birds whose history matches what the planner saw,
# the fraction still present must match the belief. A history lists (re-reported, visited and missed) for each week
# after the first report.
@pytest.mark.parametrize(
    "history",
    [
        [(False, False)],
        [(True, False), (False, True)],
        [(True, True), (True, False), (False, False)],
    ],
)
def test_belief_matches_simulated_frequencies(alert_model, history):
    belief = first_belief(alert_model)
    for was_reported, visited_and_missed in history:
        belief = update_belief(alert_model, belief, was_reported, visited_and_missed)

    rng = numpy.random.default_rng(0)
    number_of_birds = 200000
    stay_types = rng.choice(number_of_stay_types(alert_model), size=number_of_birds, p=alert_model.stay_type_fractions)
    matching = 0
    matching_and_present = numpy.zeros(number_of_stay_types(alert_model))
    for stay_type in stay_types:
        stay_probability = alert_model.weekly_stay_probabilities[stay_type]
        present = True
        matches = True
        for was_reported, visited_and_missed in history:
            present = present and rng.random() < stay_probability
            reported = present and rng.random() < alert_model.report_probability
            detected = present and visited_and_missed and rng.random() < alert_model.detection_probability
            if reported != was_reported or detected:
                matches = False
                break
        if not matches:
            continue
        matching += 1
        # the belief is about the week AFTER the history
        if present and rng.random() < stay_probability:
            matching_and_present[stay_type] += 1

    assert matching > 2000
    assert matching_and_present / matching == pytest.approx(belief, abs=0.03)


def test_sampled_years_have_the_right_number_of_alerts(alert_model):
    rng = numpy.random.default_rng(1)
    number_of_events = 0
    weeks_stayed = []
    for _ in range(300):
        events = sample_year(alert_model, rng)
        number_of_events += len(events)
        for event in events:
            assert event.first_report_week in event.report_weeks
            assert event.first_report_week <= event.last_week_present < NUMBER_OF_WEEKS
            assert not event.can_be_found(event.first_report_week)
            if event.first_report_week < 30:  # far enough from December that the year end does not matter
                weeks_stayed.append(event.last_week_present - event.first_report_week)
    # 16 * 2.0 + 8 * 0.25 = 34 alerts per year
    assert number_of_events / 300 == pytest.approx(34.0, abs=1.0)
    # Mean extra weeks stayed: 0.7 * (0.25 / 0.75) + 0.3 * (0.9 / 0.1) = 2.93
    assert numpy.mean(weeks_stayed) == pytest.approx(0.7 * 0.25 / 0.75 + 0.3 * 0.9 / 0.1, abs=0.2)


def test_next_alerts_drops_seen_species_and_adds_new_reports(alert_problem):
    model = alert_problem.alert_model
    state = state_with_alerts(alert_problem)
    species_seen = state.species_seen.copy()
    species_seen[model.rare_species_indices[1]] = True  # the third alert's species was just found
    new_species = model.rare_species_indices[5]
    alerts = next_alerts(
        model,
        state.alerts,
        species_seen,
        [True, False, False],
        [False, True, False],
        [(7, new_species, 2), (8, model.rare_species_indices[1], 2)],
    )
    assert [alert.species for alert in alerts] == [model.rare_species_indices[0]] * 2 + [new_species]
    assert alerts[2].event_id == 7
    assert alerts[2].belief == pytest.approx(first_belief(model))


def plan_value_by_enumeration(problem, state, plan):
    """A fixed plan's value computed independently of build_greedy_plan's formula.

    Each alerted bird's possible futures, its stay type and the last week it is present, are enumerated directly.
    """
    model = problem.alert_model
    probability_missing = (~state.species_seen[: problem.number_of_table_species]).astype(float)
    number_unseen = probability_missing.sum()
    for week, trips in plan.items():
        for trip in trips:
            probability_missing = probability_missing * (1 - problem.trip_probabilities_by_week[week, trip])
    value = number_unseen - probability_missing.sum()

    probability_species_missed = {}
    for alert in state.alerts:
        if state.species_seen[alert.species]:
            continue
        visit_weeks = [
            week
            for week, trips in plan.items()
            for trip in trips
            if alert.hotspot in problem.trips[trip].hotspot_indices
        ]
        probability_found = 0.0
        for stay_type in range(number_of_stay_types(model)):
            stay = model.weekly_stay_probabilities[stay_type]
            # the bird is present from this week through `last_week` (inclusive), then leaves
            for last_week in range(state.week, NUMBER_OF_WEEKS):
                weeks_stayed = last_week - state.week
                probability_of_this_future = alert.belief[stay_type] * stay**weeks_stayed
                if last_week < NUMBER_OF_WEEKS - 1:
                    probability_of_this_future *= 1 - stay
                number_of_tries = sum(1 for week in visit_weeks if week <= last_week)
                probability_found += probability_of_this_future * (
                    1 - (1 - model.detection_probability) ** number_of_tries
                )
        probability_species_missed[alert.species] = probability_species_missed.get(alert.species, 1.0) * (
            1 - probability_found
        )
    for missed in probability_species_missed.values():
        value += 1 - missed
    return value


@pytest.mark.parametrize("rank_by_species_per_dollar", [True, False])
def test_plan_value_matches_enumeration(alert_problem, rank_by_species_per_dollar):
    state = state_with_alerts(alert_problem)
    plan, value = build_greedy_plan(alert_problem, state, rank_by_species_per_dollar)
    assert len(plan) > 3
    assert value == pytest.approx(plan_value_by_enumeration(alert_problem, state, plan))


# The slow, obvious greedy tries every (week, trip) and keeps the one that raises the enumerated value most; the lazy,
# heap-based version must make the same plan. A random world, as the toy world has many exact ties.
@pytest.mark.parametrize("rank_by_species_per_dollar", [True, False])
def test_lazy_greedy_plan_with_alerts_matches_naive_greedy_plan(
    car_profile, alert_settings, rank_by_species_per_dollar
):
    tables = make_random_tables(4, 30, seed=3)
    alert_settings["hotspot_weights"] = {"R0": 1.0, "R1": 1.0, "R2": 1.0, "R3": 1.0}
    problem = BigYearProblem(tables, car_profile, AlertModel(alert_settings, tables))
    state = state_with_alerts(problem, budget=150.0)
    state.species_seen[:] = numpy.random.default_rng(0).random(problem.number_of_species) < 0.3
    state.species_seen[problem.alert_model.rare_species_indices] = False
    lazy_plan, _ = build_greedy_plan(problem, state, rank_by_species_per_dollar)

    plan = {}
    budget_left = state.budget_remaining
    while True:
        value_now = plan_value_by_enumeration(problem, state, plan)
        best = None
        best_score = 1e-12
        for week in range(state.week, NUMBER_OF_WEEKS):
            if week in plan:
                continue
            for trip in range(problem.number_of_trips):
                cost = problem.trip_costs[trip]
                if cost > budget_left + COST_TOLERANCE:
                    continue
                gain = plan_value_by_enumeration(problem, state, {**plan, week: [trip]}) - value_now
                score = gain / cost if rank_by_species_per_dollar else gain
                if score > best_score:
                    best, best_score = (week, trip), score
        if best is None:
            break
        plan[best[0]] = [best[1]]
        budget_left -= problem.trip_costs[best[1]]
    assert len(plan) > 3
    assert lazy_plan == plan


def test_plan_value_matches_simulation(problem_without_arrivals):
    # Follow one fixed plan many times through the generative model; the average number of new
    # species must match the plan's exact expected value.
    problem = problem_without_arrivals
    start = state_with_alerts(problem)
    plan, value = best_greedy_plan(problem, start)
    rng = numpy.random.default_rng(0)
    totals = []
    for _ in range(3000):
        state = start
        total = 0
        while not is_terminal(problem, state):
            state, reward = step(problem, state, plan.get(state.week, STAY_HOME), rng)
            total += reward
        totals.append(total)
    standard_error = numpy.std(totals) / numpy.sqrt(len(totals))
    assert abs(numpy.mean(totals) - value) < 4 * standard_error


def test_forced_first_action(alert_problem):
    state = state_with_alerts(alert_problem)
    plan, value = best_greedy_plan(alert_problem, state, first_action=STAY_HOME)
    assert state.week not in plan
    assert value == pytest.approx(plan_value_by_enumeration(alert_problem, state, plan))

    plan, value = best_greedy_plan(alert_problem, state, first_action=3)
    assert plan[state.week] == [3]
    assert value == pytest.approx(plan_value_by_enumeration(alert_problem, state, plan))
    total_cost = sum(alert_problem.trip_costs[trip] for trips in plan.values() for trip in trips)
    assert total_cost <= state.budget_remaining + COST_TOLERANCE


def test_a_future_alert_cannot_be_chased_before_it_is_reported(alert_problem):
    # A forecast that is zero until week offset 5: visits before that are worth nothing
    model = alert_problem.alert_model
    species_seen = numpy.ones(alert_problem.number_of_species, dtype=bool)
    species_seen[model.rare_species_indices[0]] = False
    state = State(30, 400.0, species_seen)
    probability_present = numpy.zeros(NUMBER_OF_WEEKS - 30)
    probability_present[5:] = model.probability_present_in_coming_weeks(first_belief(model), NUMBER_OF_WEEKS - 35)
    forecast = AlertForecast(model.rare_species_indices[0], 1, probability_present)
    plan, value = build_greedy_plan(alert_problem, state, True, [forecast])
    assert min(plan) == 35
    assert 0 < value < 1


@pytest.mark.parametrize("short_name", PLANNER_NAMES_WITH_ALERTS)
def test_every_alert_planner_returns_a_feasible_action(alert_problem, short_name):
    planner = make_planner(short_name)
    rng = numpy.random.default_rng(0)
    for state in [
        initial_state(alert_problem),
        state_with_alerts(alert_problem),
        state_with_alerts(alert_problem, 15.0),
    ]:
        assert trips_of_action(planner.choose_action(alert_problem, state, rng)) in feasible_week_actions(
            alert_problem, state
        )


def test_planners_agree_when_no_alert_ever_arrives(problem_without_arrivals):
    # With no alerts, every version of the receding horizon planner must make the same decisions
    problem = problem_without_arrivals
    planners = [make_planner("horizon"), make_planner("horizon-no-alerts"), make_planner("oracle")]
    results = run_experiment(problem, problem, planners, number_of_years=2, show_progress=False)
    for planner in planners[1:]:
        for year in range(2):
            assert results[planner.name][year]["actions"] == results["Receding horizon"][year]["actions"]
            assert results[planner.name][year]["rare_species"] == 0


def test_every_planner_faces_the_same_rarities(alert_problem):
    first = World(alert_problem, 3)
    second = World(alert_problem, 3)
    assert len(first.alert_events) > 0
    assert len(first.alert_events) == len(second.alert_events)
    for event_id in range(len(first.alert_events)):
        assert first.alert_events[event_id].species == second.alert_events[event_id].species
        assert first.alert_events[event_id].report_weeks == second.alert_events[event_id].report_weeks
    assert (first.random_numbers == second.random_numbers).all()


def test_simulated_year_with_alerts(alert_problem):
    world = World(alert_problem, 5)
    result = simulate_big_year(alert_problem, world, RecedingHorizonPlanner(), numpy.random.default_rng(0))
    assert min(result["budget_by_week"]) >= -COST_TOLERANCE
    assert 0 <= result["rare_species"] <= 24
    assert result["final_species"] <= alert_problem.number_of_species


def test_alerts_reach_the_planner_one_week_after_the_report(alert_problem):
    world = World(alert_problem, 5)
    state = initial_state(alert_problem)
    while not is_terminal(alert_problem, state):
        week = state.week
        for alert in state.alerts:
            event = world.alert_events[alert.event_id]
            assert event.first_report_week < week  # never an alert about the future
            assert 0 < alert.probability_present <= 1
        state, _ = world.step(state, STAY_HOME)
        for event in world.alert_events:
            if event.first_report_week == week:
                assert event in [world.alert_events[alert.event_id] for alert in state.alerts]


def test_oracle_sees_the_truth(alert_problem):
    world = World(alert_problem, 5)
    state = initial_state(alert_problem)
    checked = 0
    while not is_terminal(alert_problem, state):
        revealed = world.state_with_true_presence(state)
        for alert in revealed.alerts:
            truly_present = world.alert_events[alert.event_id].can_be_found(state.week)
            assert alert.probability_present == pytest.approx(1.0 if truly_present else 0.0)
            checked += 1
        state, _ = world.step(state, STAY_HOME)
    assert checked > 10


@pytest.mark.parametrize("max_stops", [1, 3])
def test_more_workers_give_exactly_the_same_results(toy_tables, car_profile, alert_model, max_stops):
    # Each simulated year has its own seeds, so splitting the years over processes changes nothing.
    # With multi-stop outings (3) the problem is also rebuilt in each worker (BigYearProblem.__setstate__).
    car_profile.max_stops_per_outing = max_stops
    problem = BigYearProblem(toy_tables, car_profile, alert_model)
    planners = [make_planner("random"), make_planner("horizon"), make_planner("horizon-1stop")]
    one = run_experiment(problem, problem, planners, number_of_years=3, show_progress=False)
    three = run_experiment(problem, problem, planners, number_of_years=3, show_progress=False, workers=3)
    for planner in planners:
        for year in range(3):
            for key in ["final_species", "rare_species", "actions", "species_by_week", "budget_by_week"]:
                assert one[planner.name][year][key] == three[planner.name][year][key]
