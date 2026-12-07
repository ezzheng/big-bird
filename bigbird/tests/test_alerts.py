"""Rare-bird alerts: the alert model, the belief update (report Sec. 2, Eq. 1) and alerts in the planner."""

import numpy
import pytest

import bigbird.alerts as alerts_module
from bigbird.alerts import Alert, AlertModel
from bigbird.planner import BigYearProblem, State, best_greedy_plan, trips_in_week
from bigbird.tests import toy_world


@pytest.fixture
def alert_settings():
    return toy_world.make_toy_alert_settings()


@pytest.fixture
def alert_model(alert_settings, toy_tables):
    return AlertModel(alert_settings, toy_tables)


@pytest.fixture
def alert_problem(toy_tables, car_profile, alert_model):
    return BigYearProblem(toy_tables, car_profile, alert_model)


# The alert model and the belief update


def test_rare_species_are_added_after_the_table_species(alert_problem, toy_tables):
    assert alert_problem.number_of_species == toy_tables.number_of_species() + 24
    assert alert_problem.species_names[-1] == "Mega rarity 8"
    # Rare species can only be found through alerts, never by ordinary birding
    rare = alert_problem.alert_model.rare_species_indices
    assert alert_problem.hotspot_probabilities_by_week[:, :, rare].max() == 0
    # (and the trip table only covers the table species)
    assert alert_problem.trip_probabilities_by_week.shape[2] == toy_tables.number_of_species()


def test_a_rare_species_already_in_the_tables_keeps_its_place(toy_tables, car_profile, alert_settings):
    alert_settings["rare_species"] = [{"common_name": "Point specialty 1", "arrivals_per_year": 1.0}]
    model = AlertModel(alert_settings, toy_tables)
    problem = BigYearProblem(toy_tables, car_profile, model)
    assert model.species_names_added == []
    assert problem.number_of_species == toy_tables.number_of_species()
    # Its ordinary detection rate is switched off so the same bird is not counted twice
    assert problem.trip_probabilities_by_week[:, :, model.rare_species_indices[0]].max() == 0


def test_forecast_of_presence(alert_model):
    belief = numpy.array([0.2, 0.3])
    forecast = alert_model.probability_present_in_coming_weeks(belief, 3)
    assert forecast == pytest.approx([0.5, 0.2 * 0.25 + 0.3 * 0.9, 0.2 * 0.25**2 + 0.3 * 0.9**2])


def test_a_likely_alert_changes_the_plan(alert_problem):
    # Late in the year with little money: without the alert the planner stays home this week, but a
    # bird that is certainly present at the cheapest hotspot is worth a trip.
    model = alert_problem.alert_model
    species_seen = numpy.ones(alert_problem.number_of_species, dtype=bool)
    species_seen[model.rare_species_indices] = False
    state = State(50, 12.0, species_seen)
    assert trips_in_week(best_greedy_plan(alert_problem, state)[0], state.week) == []

    alert = Alert(None, model.rare_species_indices[0], 0, numpy.array([0.0, 1.0]))
    state = State(50, 12.0, species_seen, (alert,))
    neighborhood_park = alert_problem.trips_visiting_hotspot[0][0]
    assert trips_in_week(best_greedy_plan(alert_problem, state)[0], state.week) == [neighborhood_park]
    assert trips_in_week(best_greedy_plan(alert_problem, state, alert_forecasts=[])[0], state.week) == []


# The nightly "still there on trip day" belief of the tool (belief_on_day)


def brute_force_still_there(
    fractions, q, r, d, first, report_days, last_observed, target, missed_days, longest_stay=3000
):
    """P(still there on day target | the reports), summed over every stay type and stay length.

    Written straight from the model, without belief_on_day's shortcuts. A bird of type j is found on day first and stays
    K more days with chance fraction_j * q_j^K * (1 - q_j). It is reported on its first and last day, and on each day in
    between with chance r. A visit that misses a bird that is there has chance 1 - d.
    """
    still_there = 0.0
    total = 0.0
    for j in range(len(fractions)):
        for stay in range(longest_stay):
            last_day = first + stay
            probability = fractions[j] * q[j] ** stay * (1 - q[j])
            for day in range(first, last_observed + 1):
                reported = day in report_days
                if day == first or day == last_day:
                    probability *= 1.0 if reported else 0.0
                elif day < last_day:
                    probability *= r if reported else 1 - r
                else:
                    probability *= 0.0 if reported else 1.0  # gone: nobody reports it
                if day in missed_days and day <= last_day:
                    probability *= 1 - d
            total += probability
            if last_day >= target:
                still_there += probability
    return still_there / total


@pytest.mark.parametrize(
    "report_days, last_observed, target, missed_days",
    [
        ({0}, 0, 1, set()),  # found yesterday, trip today
        ({0}, 4, 5, set()),  # found 5 days ago, silent since
        ({0, 3, 5}, 8, 10, {7}),  # reported again, then silent; we missed it on day 7
        ({0, 1, 2, 12}, 12, 13, {1}),  # reported often; a miss while it was surely there
        ({0, 6}, 6, 20, set()),  # a trip two weeks ahead
    ],
)
def test_belief_on_day_matches_brute_force(report_days, last_observed, target, missed_days):
    fractions, q, r, d = [0.54, 0.46], [0.061, 0.937], 0.314, 0.7
    belief = alerts_module.belief_on_day(
        numpy.array(fractions), numpy.array(q), r, d, 0, max(report_days), target, last_observed, missed_days
    )
    expected = brute_force_still_there(fractions, q, r, d, 0, report_days, last_observed, target, missed_days)
    assert belief.sum() == pytest.approx(expected, rel=1e-9)


def test_belief_on_day_matches_simulated_birds():
    # Simulate many birds from the model and keep those whose reports look like ours: found on day
    # 0, reported on day 2, no report on days 3 and 4. How many were still there on day 6?
    rng = numpy.random.default_rng(1)
    fractions, q, r = numpy.array([0.54, 0.46]), numpy.array([0.061, 0.937]), 0.314
    number_of_birds = 2_000_000
    types = rng.choice(2, size=number_of_birds, p=fractions)
    stays = rng.geometric(1 - q[types]) - 1  # nights after day 0 (see the stay-fit tests)
    reported = rng.random((number_of_birds, 5)) < r  # days 0-4 inside a stay
    reported[:, 0] = True  # found on day 0
    for day in range(1, 5):
        reported[:, day] |= stays == day  # the last day is always reported
        reported[:, day] &= stays >= day  # nobody reports a bird that has left
    matches = reported[:, 2] & ~reported[:, 3] & ~reported[:, 4]
    simulated = (stays[matches] >= 6).mean()
    belief = alerts_module.belief_on_day(fractions, q, r, 0.7, 0, 2, 6, 4)
    assert belief.sum() == pytest.approx(simulated, abs=0.01)


def test_belief_on_day_continues_week_by_week_with_q_to_the_7th():
    # The planner forecasts later weeks by multiplying by the weekly stay probabilities. With
    # weekly = q^7 that is exactly the nightly model's answer a week later.
    fractions, q = numpy.array([0.54, 0.46]), numpy.array([0.061, 0.937])
    now = alerts_module.belief_on_day(fractions, q, 0.314, 0.7, 0, 3, 9, 8)
    week_later = alerts_module.belief_on_day(fractions, q, 0.314, 0.7, 0, 3, 16, 8)
    assert (now * q**7).sum() == pytest.approx(week_later.sum())
    with pytest.raises(ValueError):
        alerts_module.belief_on_day(fractions, q, 0.314, 0.7, 0, 3, 8, 8)  # the day must be after day 8


def test_nightly_numbers_default_to_the_weekly_ones(alert_model):
    # The toy world has only weekly numbers: 0.25 and 0.9 per week, re-reported 0.8 per week
    assert alert_model.nightly_stay_probabilities**7 == pytest.approx(alert_model.weekly_stay_probabilities)
    assert 1 - (1 - alert_model.daily_report_probability) ** 7 == pytest.approx(alert_model.report_probability)


def test_belief_on_the_day_of_the_last_report_is_certain_and_split_by_stay_type():
    # Reported on the very day we ask about: the bird is there; P(type j) ~ fraction_j * q_j^(nights since found)
    fractions, q = numpy.array([0.54, 0.46]), numpy.array([0.061, 0.937])
    belief = alerts_module.belief_on_day(fractions, q, 0.314, 0.7, 0, 3, 3, 3)
    weights = fractions * q**3
    assert belief.sum() == pytest.approx(1.0)
    assert belief == pytest.approx(weights / weights.sum())
    found_today = alerts_module.belief_on_day(fractions, q, 0.314, 0.7, 5, 5, 5, 5)
    assert found_today == pytest.approx(fractions)
