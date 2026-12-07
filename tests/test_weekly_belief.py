"""Tests for the weekly belief about a rare bird (Eq. 1; experiments/simulator.py first_belief, update_belief,
belief_from_report_history)."""

import pytest

from bigbird.alerts import AlertModel
from bigbird.tests import toy_world
from experiments.simulator import belief_from_report_history, first_belief, update_belief


@pytest.fixture
def alert_model(toy_tables):
    return AlertModel(toy_world.make_toy_alert_settings(), toy_tables)


def test_belief_from_report_history_matches_the_weekly_updates(alert_model):
    # Reported in week 10 only: the belief in week 11 is the usual first belief
    assert belief_from_report_history(alert_model, 10, 10, 11) == pytest.approx(first_belief(alert_model))
    # Reported in weeks 10 and 12, silent in week 13, we missed it in week 13: same as the
    # updates done one by one (week 11 counts as reported, since the bird was certainly there)
    belief = first_belief(alert_model)  # week 11
    belief = update_belief(alert_model, belief, True, False)  # week 11 -> 12
    belief = update_belief(alert_model, belief, True, False)  # week 12 -> 13
    belief = update_belief(alert_model, belief, False, True)  # week 13 -> 14
    assert belief_from_report_history(alert_model, 10, 12, 14, {13}) == pytest.approx(belief)


def test_a_bird_reported_for_weeks_is_more_likely_to_stay(alert_model):
    # Reported last week either way, but the bird seen for 5 weeks is probably a long-stayer
    still_there_new = belief_from_report_history(alert_model, 20, 20, 21).sum()
    still_there_old = belief_from_report_history(alert_model, 16, 20, 21).sum()
    assert still_there_new < still_there_old < 1.0


def test_silence_makes_a_bird_less_likely_to_be_there(alert_model):
    probabilities = [belief_from_report_history(alert_model, 10, 10, week).sum() for week in range(11, 16)]
    assert all(later < earlier for earlier, later in zip(probabilities, probabilities[1:]))
    with pytest.raises(ValueError):
        belief_from_report_history(alert_model, 10, 12, 11)  # last report after "now"
    with pytest.raises(ValueError):
        belief_from_report_history(alert_model, 10, 11, 11)  # reports must be read before deciding
