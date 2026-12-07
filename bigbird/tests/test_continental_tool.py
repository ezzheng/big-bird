"""The continental tool (bigbird/continental/situation.py, screens.py, recommend.py) on the toy continent."""

import datetime
import json

import numpy
import pytest

from bigbird.continental import recommend, screens
from bigbird.continental.profile import load_big_year_profile
from bigbird.continental.situation import read_continental_situation
from bigbird.tests.toy_continent import save_toy_continent

PROFILE = {"annual_budget_dollars": 4000}
SPRING = {
    "date": "2026-04-10",
    "species_seen": ["Widespread 1", "WISP", "Bay resident 1"],
    "budget_remaining_dollars": 3500,
    "alerts": [
        {
            "species": "Mega vagrant",
            "hub": "gulf",
            "hotspot": "Toy Gulf spot 2",
            "first_reported": "2026-04-08",
            "last_reported": "2026-04-09",
        },
        {"species": "Mega vagrant", "latitude": 0.0, "longitude": 0.0, "first_reported": "2026-04-09"},
    ],
}
AT_THE_GULF = {
    "date": "2026-04-17",
    "location": "gulf",
    "away_since": "2026-04-16",
    "flown": True,
    "budget_remaining_dollars": 3000,
    "stay": {"hub": "gulf", "days_left": 2, "done": ["Toy Gulf spot 1"]},
}


@pytest.fixture(scope="module")
def toy(tmp_path_factory):
    return save_toy_continent(str(tmp_path_factory.mktemp("toy")))


def info_for(toy, situation, settings=PROFILE):
    return read_continental_situation(toy, load_big_year_profile(values=settings), situation)


@pytest.mark.parametrize(
    "bad",
    [
        {"species_seen": []},
        {"date": "2026-04-10", "location": "mars"},
        {"date": "2026-04-10", "alerts": [{"species": "Mega vagrant", "first_reported": "2026-04-01"}]},
        {"date": "2026-04-10", "colour": "blue"},
    ],
)
def test_mistakes_give_one_line(toy, bad):
    with pytest.raises(ValueError):
        info_for(toy, bad)


def test_the_situation(toy):
    info = info_for(toy, SPRING)
    state = info["state"]
    assert state.species_seen.sum() == 2  # "WISP" is not a code of any toy species
    assert info["unmatched_names"][0][0] == "WISP"
    assert state.budget_remaining == 3500 and state.location == info["problem"].home
    gulf_alert = info["alerts"][0]
    assert 0 < gulf_alert["chance_there_by_day"][0][1] < 1 and len(state.alerts) == 1
    assert info["alerts"][1]["out_of_hubs"]


def test_where_an_alert_is(toy):
    """Where an alerted bird is: a named hotspot, a point snapped to a hotspot within 1 km, a point away from every hotspot
    (chased from the base if a round trip fits a day), or only a hub (not planned).
    """
    gulf_spot = (29.57 + 0.03 * 3, -94.39 + 0.02 * 2)  # "Toy Gulf spot 3" (toy_continent.py)
    alerts = [
        {
            "species": "Mega vagrant",
            "latitude": gulf_spot[0] + 0.003,
            "longitude": gulf_spot[1],
            "first_reported": "2026-04-09",
        },
        {"species": "Mega vagrant", "latitude": 29.57 - 0.15, "longitude": -94.39, "first_reported": "2026-04-09"},
        {"species": "Mega vagrant", "latitude": 29.57 + 0.9, "longitude": -94.39, "first_reported": "2026-04-09"},
        {"species": "Mega vagrant", "hub": "gulf", "first_reported": "2026-04-09"},
    ]
    info = info_for(
        toy, {"date": "2026-04-10", "alerts": alerts}, {"annual_budget_dollars": 4000, "outing_hours_limit": 5}
    )
    snapped, near, far, unknown = info["alerts"]
    assert snapped["hotspot"] == 2 and snapped["point"] is None and snapped["where"] is None
    assert near["hotspot"] is None and near["point"] is not None and near["where"] is None  # 17 km: a day trip
    assert far["where"] == "out_of_reach_from_base"  # 100 km out: 6.7 hours by car, over a 5-hour day
    assert unknown["where"] == "where_unknown"
    assert len(info["state"].alerts) == 2
    verdicts = [card["verdict"] for card in screens.chase(info)["cards"]]
    assert verdicts[2:] == ["out_of_reach_from_base", "where_unknown"]


def test_a_rarity_gets_a_second_morning(toy):
    from bigbird.continental.rarities import ContinentalAlert
    from bigbird.continental.stay import HubLocal, plan_days

    info = info_for(toy, {"date": "2026-04-10"})
    model, problem = info["model"], info["problem"]
    gulf = model.hub_number("gulf")
    local = HubLocal(model, gulf, problem.profile)
    mega = model.species_names.index("Mega vagrant")
    alert = ContinentalAlert(None, mega, gulf, 0, numpy.array([0.0, 0.9]))
    seen = numpy.ones(model.number_of_species(), dtype=bool)
    seen[mega] = False  # only the rarity is left to find here
    days = plan_days(local, 15, 3, seen, numpy.ones(model.number_of_species()), alerts=[alert], detection=0.7)
    assert len(days) >= 2 and all("Toy Gulf spot 1" in day["stops"] for day in days)
    assert days[1]["chase_only"] and days[1]["stops"] == ["Toy Gulf spot 1"]
    assert days[1]["expected_new_species"] == pytest.approx(0.9 * 0.7 * (1 - 0.9 * 0.7))  # tries again if missed


def test_the_season_screen(toy):
    data = screens.season(info_for(toy, SPRING))
    assert data["feasible"] and data["money_planned"] <= 3500 + 1e-6
    assert sum(stay["expected_new_species"] for stay in data["stays"]) == pytest.approx(
        data["expected_by_dec31"], rel=1e-6
    )
    assert [stay["week"] for stay in data["stays"]] == sorted(stay["week"] for stay in data["stays"])
    assert {alert["code"] for alert in data["alerts"]} <= {"in_plan", "not_in_plan", "out_of_hubs", "on_list"}
    json.dumps(data, default=float)


def test_today_at_a_hub_keeps_clear_of_what_was_done(toy):
    data = screens.today(info_for(toy, AT_THE_GULF))
    assert data["done"] == ["Toy Gulf spot 1"]
    assert 1 <= len(data["days"]) <= 2
    for day in data["days"]:
        assert "Toy Gulf spot 1" not in day["stops"]
    stops = [stop for day in data["days"] for stop in day["stops"]]
    assert len(stops) == len(set(stops))  # no hotspot twice in a stay


def test_the_chase_cards(toy):
    data = screens.chase(info_for(toy, SPRING), "Mega vagrant")
    verdicts = [card["verdict"] for card in data["cards"]]
    assert "out_of_hubs" in verdicts
    for card in data["cards"]:
        assert card["verdict"] in screens.CHASE_VERDICTS
        if "gain_by_dec31" in card:
            assert (card["verdict"] == "worth_it") == (card["gain_by_dec31"] > screens.CHASE_MARGIN)


def test_the_terminal(toy, tmp_path, capsys):
    situation = str(tmp_path / "situation.json")
    profile = str(tmp_path / "profile.json")
    json.dump(SPRING, open(situation, "w"))
    json.dump(PROFILE, open(profile, "w"))
    for screen in ["season", "chase"]:
        assert recommend.main([screen, "--model", toy, "--profile", profile, "--situation", situation]) == 0
    assert recommend.main(["season", "--model", toy, "--profile", profile, "--situation", situation, "--json"]) == 0
    printed = capsys.readouterr().out
    assert "Big Year" in printed and "Chase?" in printed and '"screen": "season"' in printed
    json.dump({"date": "2026-04-10", "colour": 1}, open(situation, "w"))
    assert recommend.main(["season", "--model", toy, "--situation", situation]) == 1


def test_daily_outings_keep_to_their_money(toy):
    """The days planned again in a hub never spend more than the money they are given."""
    from bigbird.continental.stay import HubLocal, plan_days

    info = info_for(toy, {"date": "2026-04-10"})
    model, problem = info["model"], info["problem"]
    local = HubLocal(model, model.hub_number("gulf"), problem.profile)
    seen = numpy.zeros(model.number_of_species(), dtype=bool)
    weights = numpy.ones(model.number_of_species())
    free = plan_days(local, 15, 3, seen, weights)
    costs = sorted(local.problem.trip_costs)
    for money in [0.0, costs[0], costs[0] + costs[1], sum(day["money"] for day in free) - 0.01]:
        days = plan_days(local, 15, 3, seen, weights, money_left=money)
        assert sum(day["money"] for day in days) <= money + 1e-9
    assert plan_days(local, 15, 3, seen, weights, money_left=0.0) == []


def test_back_to_base_by_shortens_only_todays_outing(toy):
    """ "Back to base by" shortens only today's outing; the stay's later days keep the full day."""
    from bigbird.continental.stay import HubLocal, plan_days

    info = info_for(toy, {"date": "2026-04-10"})
    model, problem = info["model"], info["problem"]
    local = HubLocal(model, model.hub_number("gulf"), problem.profile)
    seen = numpy.zeros(model.number_of_species(), dtype=bool)
    weights = numpy.ones(model.number_of_species())
    free = plan_days(local, 15, 3, seen, weights)
    shortest = float(min(local.problem.trip_hours))
    limit = (shortest + free[0]["hours"]) / 2
    assert shortest <= limit < free[0]["hours"], "the toy's best outing must be longer than its shortest"
    days = plan_days(local, 15, 3, seen, weights, first_day_hours=limit)
    capped = plan_days(local, 15, 3, seen, weights, max_hours=limit)  # every day that short
    assert days[0]["hours"] <= limit + 1e-9 and days[0]["stops"] == capped[0]["stops"]
    assert sum(day["expected_new_species"] for day in days) >= sum(day["expected_new_species"] for day in capped) - 1e-9
    assert plan_days(local, 15, 3, seen, weights, first_day_hours=None) == free


def test_today_at_a_hub_gives_the_year_by_dec31(toy):
    """The trip's Today gives the species by Dec 31, each bird counted once.

    Each is 1 - (1 - the stay's chance) x the later plan's miss, never more than the stay's and the plan's added.
    """
    from bigbird.continental import screens

    info = info_for(toy, AT_THE_GULF)
    data = screens.today(info)
    assert data["expected_by_dec31"] > 0 and data["year_list"] == int(info["state"].species_seen.sum())
    assert data["expected_by_dec31"] >= data["days"][0]["expected_new_species"] - 1e-6


def test_a_plan_made_on_a_stay_starts_after_it(toy):
    info = info_for(toy, AT_THE_GULF)  # on a stay at the Gulf, 2 days left from Apr 17
    state = info["state"]
    assert datetime.date.fromordinal(state.first_day) == datetime.date(2026, 4, 19)
    plan, route = info["problem"].plan_season(state)
    assert all(date >= state.first_day for stay in route.stays for date in stay["dates"])
    assert all(date >= state.first_day for leg in route.legs for date in leg["dates"])
    assert info["stay_reserve"] > 0 and state.budget_remaining == pytest.approx(3000 - info["stay_reserve"])
    assert route.money <= state.budget_remaining + 1e-6  # the stay's own days keep their money


def test_no_outing_on_a_day_with_a_flight(toy):
    """No outing on a day with a flight: the day flown in from home and a named flight out are travel only."""
    landed = dict(AT_THE_GULF, date="2026-04-16", stay={"hub": "gulf"})
    today = screens.today(info_for(toy, landed))
    assert today["message"] == "flying_today"
    assert all(day["date"] != "2026-04-16" for day in today["days"])
    leaving = dict(AT_THE_GULF, stay={"hub": "gulf", "flight_days": ["2026-04-19"]})
    info = info_for(toy, leaving)
    assert info["state"].first_day == datetime.date(2026, 4, 19).toordinal()  # the plan's leg may leave that day
    today = screens.today(info)
    assert today["message"] is None
    assert [day["date"] for day in today["days"]] == ["2026-04-17", "2026-04-18"][: len(today["days"])]
    assert len(today["days"]) >= 1
    # without a flight named, the days are days_left, or the rest of the week
    before = screens.today(info_for(toy, AT_THE_GULF))
    assert before["message"] is None and len(before["days"]) <= 2
    lines = recommend.today_lines(screens.today(info_for(toy, landed)))
    assert any("You fly today" in line for line in lines)
