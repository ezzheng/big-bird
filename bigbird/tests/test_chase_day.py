"""The chase card for any day (chase --day).

The "success by day" row against Bayes' rule worked out by hand, the verdict's three cases, and the --day mistakes.
"""

import json
import os

import pytest

from bigbird import recommend, screens, wording
from bigbird.inputs import day_number
from bigbird.planner import State, best_greedy_plan
from bigbird.situation import iso_day
from bigbird.tests import toy_world
from bigbird.tests.conftest import PROJECT_FOLDER

NO_MONEY_LIMIT = os.path.join(PROJECT_FOLDER, "bigbird", "demo", "profile.json")
WITH_400 = os.path.join(PROJECT_FOLDER, "bigbird", "tests", "profile_400.json")
TODAY = "2026-09-10"  # a Thursday


@pytest.fixture
def toy_folder(tmp_path):
    return toy_world.save_toy_world(str(tmp_path / "toy"))


def write_situation(tmp_path, situation):
    filename = str(tmp_path / "situation.json")
    with open(filename, "w") as f:
        json.dump(situation, f)
    return filename


# The toy world's nightly model, which bigbird/alerts.py makes from the weekly numbers: stay types 70% short (0.25 a
# week) and 30% long (0.9 a week); a night's stay q = weekly^(1/7); a day's report chance r with 1 - (1 - r)^7 = 0.8;
# finding a bird that is there d = 0.7.
FRACTIONS = [0.7, 0.3]
NIGHTLY = [0.25 ** (1 / 7), 0.9 ** (1 / 7)]
DAILY_REPORT = 1 - 0.2 ** (1 / 7)
DETECTION = 0.7


def card_for(toy_folder, tmp_path, alert, profile=NO_MONEY_LIMIT, day=None):
    alert = dict(alert)
    alert.update({"species": "Mega rarity 1", "location": "Coastal Bluffs"})
    result = recommend.compute(
        toy_folder,
        profile,
        write_situation(tmp_path, {"date": TODAY, "alerts": [alert]}),
        show=False,
        screen="chase",
        day=day,
    )
    return result, result["data"]["cards"][0]


# The "success by day" row, against Bayes' rule by hand


def test_success_by_day_reported_today(toy_folder, tmp_path):
    # Found today (first = last report = today): today it is there (70% = d). k nights later it is
    # still there if it stayed k more nights: sum over types of fraction x q^k (nothing to update:
    # a bird reported only on its first day says nothing about its type).
    result, card = card_for(toy_folder, tmp_path, {"first_reported": TODAY})
    row = card["success_by_day"]
    assert [wording.weekday(entry["date"]) for entry in row] == ["Thu", "Fri", "Sat", "Sun", "Mon", "Tue", "Wed"]
    assert row[0]["date"] == TODAY
    for k in range(7):
        there = 1.0 if k == 0 else sum(FRACTIONS[j] * NIGHTLY[j] ** k for j in range(2))
        assert row[k]["chance"] == pytest.approx(DETECTION * there)
    assert any(line.startswith("  Chance by day") and "Thu 70%" in line for line in result["lines"])


def test_success_by_day_reported_yesterday(toy_folder, tmp_path):
    # Found yesterday only, nothing since: k nights from today it needs k + 1 more nights
    result, card = card_for(toy_folder, tmp_path, {"first_reported": "2026-09-09"})
    for k in range(7):
        there = sum(FRACTIONS[j] * NIGHTLY[j] ** (k + 1) for j in range(2))
        assert card["success_by_day"][k]["chance"] == pytest.approx(DETECTION * there)


def test_success_by_day_after_silent_days(toy_folder, tmp_path):
    # First reported Sep 5, last Sep 7, silent Sep 8 and 9 (f, l, o = Sep 5, 7, 9). For each type j:
    #   stayed until l:           s_j = fraction_j x q_j^(l - f) = fraction_j x q_j^2
    #   the silent days, if it stayed: c = r (the report on day l, not its first day) x (1 - r)^2
    #   Z = sum over j of s_j x [(1 - q_j) (left on day l) + q_j^(o + 1 - l) x c (still there after o)]
    #   P(there on day t) = sum over j of s_j x q_j^(t - l) x c / Z
    result, card = card_for(toy_folder, tmp_path, {"first_reported": "2026-09-05", "last_reported": "2026-09-07"})
    c = DAILY_REPORT * (1 - DAILY_REPORT) ** 2
    stayed = [FRACTIONS[j] * NIGHTLY[j] ** 2 for j in range(2)]
    total = sum(stayed[j] * ((1 - NIGHTLY[j]) + NIGHTLY[j] ** 3 * c) for j in range(2))
    for k in range(7):
        nights_after_last = 3 + k  # today is 3 days after Sep 7
        there = sum(stayed[j] * NIGHTLY[j] ** nights_after_last * c for j in range(2)) / total
        assert card["success_by_day"][k]["chance"] == pytest.approx(DETECTION * there)
    # silence makes it fall fast: under half of the 70% of a bird reported today
    assert card["success_by_day"][0]["chance"] < 0.5 * DETECTION


# --day: which day, and the mistakes


def test_chase_day_names_and_dates():
    today = day_number(TODAY)
    assert screens.chase_day("Thu", today) == today  # today's weekday is today
    assert screens.chase_day("friday", today) == today + 1
    assert screens.chase_day("Wed", today) == today + 6
    assert screens.chase_day("Mon", today) == today + 4
    assert screens.chase_day("2026-09-17", today) == today + 7  # 7 days ahead is allowed


@pytest.mark.parametrize(
    "day, message",
    [
        ("2026-09-09", "is in the past"),
        ("2026-09-18", "more than 7 days after the situation's date"),
        ("Funday", "--day must be a weekday (Mon, Tue, ..., Sun) or a date like"),
        ("09/12/2026", "--day must be a weekday"),
        ("Th", "--day must be a weekday"),
    ],
)
def test_chase_day_mistakes_give_one_line(toy_folder, tmp_path, monkeypatch, day, message):
    situation = write_situation(
        tmp_path,
        {
            "date": TODAY,
            "alerts": [{"species": "Mega rarity 1", "location": "Coastal Bluffs", "first_reported": TODAY}],
        },
    )
    monkeypatch.setattr(recommend, "DEFAULT_TABLES", toy_folder)
    monkeypatch.setattr("sys.argv", ["bigbird/recommend.py", "chase", "--situation", situation, "--day", day])
    with pytest.raises(SystemExit) as stop:
        recommend.main()
    assert message in str(stop.value) and "\n" not in str(stop.value)


# The verdict for the chosen day: cases a, b, c


def row_of(chances):
    """Success chances for the 7 days from today, set by hand, for the verdict logic alone."""
    today = day_number(TODAY)
    return [{"date": iso_day(today + k), "chance": chances[k]} for k in range(len(chances))]


def test_case_a_the_bird_is_on_this_weeks_outing(toy_folder, tmp_path):
    result = recommend.compute(toy_folder, NO_MONEY_LIMIT, write_situation(tmp_path, {"date": TODAY}), show=False)
    problem, state = result["situation"]["problem"], result["situation"]["state"]
    today = day_number(TODAY)
    row = row_of([0.70, 0.62, 0.56, 0.50, 0.47, 0.43, 0.40])  # shown as 70 60 55 50 45 45 40
    planned = {"chase_trip": result["action"], "planned": True, "planned_day": today + 3, "verdict": ""}
    # Thu 70% against Sun 50% with the plan: 20 points better, go Thursday
    case, verdict = screens.chase_on_day(problem, state, result, planned, row, today, None)
    assert case == "a" and verdict["code"] == "go_on_day"
    assert wording.chase_verdict(verdict) == (
        "Go on Thu Sep 10",
        "Chance 70%, against 50% on Sun Sep 13, your planned day",
    )
    # Sat 55% against Sun 50%: only 5 points (rounded to 5% as shown), go with the plan
    case, verdict = screens.chase_on_day(problem, state, result, planned, row, today + 2, None)
    assert case == "a" and wording.chase_verdict(verdict) == (
        "Go with your plan on Sun Sep 13",
        "Chance 50%. Sat Sep 12 is 55%, too close to change the day.",
    )
    # Fri 62% (shown 60%) against Sun 50%: exactly 10 points as shown, go Friday
    case, verdict = screens.chase_on_day(problem, state, result, planned, row, today + 1, None)
    assert wording.chase_verdict(verdict)[0] == "Go on Fri Sep 11"
    # the outing's own day, or a later one: the plan
    assert wording.chase_verdict(screens.chase_on_day(problem, state, result, planned, row, today + 3, None)[1]) == (
        "Go with your plan on Sun Sep 13",
        "Chance 50%",
    )
    assert (
        wording.chase_verdict(screens.chase_on_day(problem, state, result, planned, row, today + 5, None)[1])[0]
        == "Go with your plan on Sun Sep 13"
    )


def test_case_a_end_to_end(toy_folder, tmp_path):
    # the alert is at a stop of this week's planned outing, which goes on Wed Sep 16 (trip_date):
    # a bird reported today is far better today (70%) than in 6 nights
    plain = recommend.compute(
        toy_folder, NO_MONEY_LIMIT, write_situation(tmp_path, {"date": TODAY, "trip_date": "2026-09-16"}), show=False
    )
    problem = plain["situation"]["problem"]
    stop = problem.hotspot_names[problem.trips[plain["action"]].hotspot_indices[0]]
    situation = {
        "date": TODAY,
        "trip_date": "2026-09-16",
        "alerts": [{"species": "Mega rarity 1", "location": stop, "first_reported": TODAY}],
    }
    result = recommend.compute(
        toy_folder, NO_MONEY_LIMIT, write_situation(tmp_path, situation), show=False, screen="chase", day="Thu"
    )
    card = result["data"]["cards"][0]
    assert result["situation"]["alert_descriptions"][0]["planned"]
    assert card["case"] == "a" and card["verdict"]["code"] == "go_on_day" and card["verdict"]["chosen_day"] == TODAY
    assert "[Thu 70%]" in "\n".join(result["lines"]) and "  Go on Thu Sep 10" in result["lines"]
    assert result["data"]["chosen_day"] == TODAY
    # the week's outing does not change because of a chase card
    assert result["action"] == plain["action"]


def test_case_b_an_extra_trip_with_a_money_limit(toy_folder, tmp_path):
    # Distant Point is too dear for this week's plan at $400 in September: the card judges an extra trip
    result, card = card_for(toy_folder, tmp_path, {"first_reported": TODAY}, profile=WITH_400, day="Sat")
    problem, state = result["situation"]["problem"], result["situation"]["state"]
    description = result["situation"]["alert_descriptions"][0]
    assert not description["planned"] and card["case"] == "b"
    trip = description["chase_trip"]
    # independently: the bird's success Saturday + the trip's regular species beyond this week's
    # outings (from the tables) - what the plan loses with the trip's cost taken from the budget
    success = card["success_by_day"][2]["chance"]
    tables = toy_world.make_toy_tables()
    week_stops = [stop for outing in result["outings"] for stop in problem.trips[outing].hotspot_indices]
    regular = 0.0
    for species in range(tables.number_of_species()):
        if state.species_seen[species]:
            continue
        missed_trip, missed_week = 1.0, 1.0
        for stop in problem.trips[trip].hotspot_indices:
            missed_trip *= 1 - tables.probabilities[stop, state.week, species]
        for stop in week_stops:
            missed_week *= 1 - tables.probabilities[stop, state.week, species]
        regular += (1 - missed_trip) * missed_week
    poorer = State(state.week, state.budget_remaining - problem.trip_costs[trip], state.species_seen, state.alerts)
    loss = result["expected_new_species"] - best_greedy_plan(problem, poorer)[1]
    gain = success + regular - loss
    verdict = card["verdict"]
    assert verdict["code"] == ("extra_trip" if gain > 0.5 else "no_extra_trip")
    assert verdict["gain"] == pytest.approx(gain) and verdict["others_expected"] == pytest.approx(regular)
    assert verdict["loss"] == pytest.approx(loss) and verdict["bird_expected"] == pytest.approx(success)
    headline, line = wording.chase_verdict(verdict)
    assert headline == ("Worth" if gain > 0.5 else "Not worth") + " an extra trip on Sat Sep 12"
    assert line.startswith(
        "{} new birds by Dec 31: the trip finds {:.2f} + {:.1f}".format(wording.signed(gain, 1), success, regular)
    )


def test_case_c_no_money_limit_gives_no_verdict(toy_folder, tmp_path):
    result, card = card_for(toy_folder, tmp_path, {"first_reported": TODAY}, day="Sun")
    description = result["situation"]["alert_descriptions"][0]
    if description["planned"]:
        pytest.skip("the toy plan goes to Coastal Bluffs this week")
    trip = result["situation"]["problem"].trips[description["chase_trip"]]
    assert card["case"] == "c"
    assert card["verdict"] == {
        "code": "your_time",
        "chosen_day": "2026-09-13",
        "chance_chosen": card["success_by_day"][3]["chance"],
        "trip_hours": trip.hours,
        "birds_per_year": card["birds_per_year"],
        "comes_back": card["comes_back"],
    }
    assert wording.chase_verdict(card["verdict"])[0] == "Worth it if you have {} on Sun Sep 13".format(
        wording.duration(trip.hours)
    )


def test_without_day_a_bird_off_the_plan_keeps_the_plans_verdict(toy_folder, tmp_path):
    result, card = card_for(toy_folder, tmp_path, {"first_reported": TODAY})
    assert not result["situation"]["alert_descriptions"][0]["planned"]
    assert card["case"] is None and card["verdict"] == result["situation"]["alert_descriptions"][0]["verdict"]
    assert result["data"]["chosen_day"] is None and card["judged_day"] is None and len(card["success_by_day"]) == 7


def test_the_best_day_this_week_by_hand():
    """Without a day, a bird on this week's plan is judged on its best remaining day this week.

    The highest chance as shown (rounded to 5%), on a tie the planned day, else the earliest; days after the week's last
    day do not count.
    """

    def row(chances):
        return [{"date": iso_day(1000 + number), "chance": chance} for number, chance in enumerate(chances)]

    assert screens.best_day_this_week(row([0.70, 0.30, 0.30, 0.25]), 1003, 1001) == 1000  # today is best
    assert (
        screens.best_day_this_week(row([0.30, 0.52, 0.48, 0.25]), 1003, 1002) == 1002
    )  # 50% = 50% shown: the plan's day
    assert (
        screens.best_day_this_week(row([0.30, 0.50, 0.50, 0.25]), 1003, 1003) == 1001
    )  # a tie, not the plan's: the earliest
    assert screens.best_day_this_week(row([0.30, 0.30, 0.30, 0.95]), 1002, 1001) == 1001  # day 1003 is next week


def test_without_day_a_planned_bird_opens_on_its_best_day(toy_folder, tmp_path):
    # the bird is at a stop of this week's outing on Wed Sep 16; reported today, it is far better today
    plain = recommend.compute(
        toy_folder, NO_MONEY_LIMIT, write_situation(tmp_path, {"date": TODAY, "trip_date": "2026-09-16"}), show=False
    )
    problem = plain["situation"]["problem"]
    stop = problem.hotspot_names[problem.trips[plain["action"]].hotspot_indices[0]]
    situation = write_situation(
        tmp_path,
        {
            "date": TODAY,
            "trip_date": "2026-09-16",
            "alerts": [{"species": "Mega rarity 1", "location": stop, "first_reported": TODAY}],
        },
    )
    default = recommend.compute(toy_folder, NO_MONEY_LIMIT, situation, show=False, screen="chase")["data"]
    chosen = recommend.compute(toy_folder, NO_MONEY_LIMIT, situation, show=False, screen="chase", day="Thu")["data"]
    card = default["cards"][0]
    assert default["chosen_day"] is None and card["judged_day"] == TODAY
    assert card["verdict"] == chosen["cards"][0]["verdict"] and card["verdict"]["code"] == "go_on_day"
    assert wording.chase_verdict(card["verdict"])[0] == "Go on Thu Sep 10"
    # when the plan's own day is the best (the outing is today), the card keeps the plan's verdict, "Go on <day>"
    late = write_situation(
        tmp_path,
        {
            "date": TODAY,
            "trip_date": "2026-09-10",
            "alerts": [{"species": "Mega rarity 1", "location": stop, "first_reported": TODAY}],
        },
    )
    card = recommend.compute(toy_folder, NO_MONEY_LIMIT, late, show=False, screen="chase")["data"]["cards"][0]
    assert card["judged_day"] == TODAY and card["verdict"]["code"] == "on_plan" and card["case"] is None


def test_case_a_on_the_other_outings_day(toy_folder, tmp_path):
    """Case a when the better day holds this week's other outing: never "go on <day>".

    Swapping the two outings' days is suggested only if the other outing's alerted birds lose no more than this bird gains
    (each as shown, rounded to 5%). The toy plan has outings on Sat Sep 12 and Sun Sep 13, with chances set by hand.
    """
    with open(NO_MONEY_LIMIT) as f:
        values = json.load(f)
    values["outings_per_week"] = 2
    profile = str(tmp_path / "two.json")
    with open(profile, "w") as f:
        json.dump(values, f)
    situation = {"date": TODAY, "trip_dates": ["2026-09-12", "2026-09-13"]}
    result = recommend.compute(toy_folder, profile, write_situation(tmp_path, situation), show=False)
    problem, state = result["situation"]["problem"], result["situation"]["state"]
    saturday, sunday = day_number("2026-09-12"), day_number("2026-09-13")
    assert result["situation"]["trip_days"] == [saturday, sunday] and len(result["outings"]) == 2
    first_outing, second_outing = result["outings"]
    # this bird is on Sunday's outing (outing 2): 30% on Sunday, 70% on Saturday (+40 points)
    bird = {
        "species": "Bird X",
        "chase_trip": second_outing,
        "planned": True,
        "planned_day": sunday,
        "verdict": None,
        "hotspot": problem.trips[second_outing].hotspot_indices[0],
    }
    row = [
        {"date": iso_day(day), "chance": 0.70 if day == saturday else 0.30}
        for day in range(day_number(TODAY), day_number(TODAY) + 7)
    ]

    def other_bird(chance_saturday, chance_sunday):  # an alerted bird on Saturday's outing (outing 1)
        return {
            "species": "Bird Y",
            "hotspot": problem.trips[first_outing].hotspot_indices[0],
            "probability_there_by_day": [(saturday, chance_saturday), (sunday, chance_sunday)],
        }

    days = result["situation"]["trip_days"]
    # outing 1's bird: 65% on Saturday, 55% on Sunday (-10 points): the swap gains more, suggest it
    case, verdict = screens.chase_on_day(
        problem, state, result, bird, row, saturday, None, [bird, other_bird(0.93, 0.79)], days
    )
    assert case == "a" and verdict["code"] == "swap_days"
    assert wording.chase_verdict(verdict) == (
        "Swap days: Outing 2 on Sat Sep 12, Outing 1 on Sun Sep 13",
        "Bird X 30% \u2192 70%. Bird Y 65% \u2192 55%.",
    )
    assert abs(verdict["net_change"] - 0.30) < 1e-9  # +40 for Bird X, -10 for Bird Y (rounded to 5%, as shown)
    # outing 1's bird: 70% on Saturday, 15% on Sunday (-55 points): more than the 40 gained, keep the plan
    case, verdict = screens.chase_on_day(
        problem, state, result, bird, row, saturday, None, [bird, other_bird(1.0, 0.2)], days
    )
    assert verdict["code"] == "keep_plan" and verdict["reason"] == "swap_does_not_pay"
    assert wording.chase_verdict(verdict) == (
        "Go with your plan on Sun Sep 13",
        "Chance 30%. Swapping days would trade " "Bird X 30% \u2192 70% for Bird Y 70% \u2192 15%.",
    )
    # a tie: outing 1's bird loses exactly the 40 points gained (70% to 30%): keep the plan
    case, verdict = screens.chase_on_day(
        problem, state, result, bird, row, saturday, None, [bird, other_bird(1.0, 0.43)], days
    )
    assert verdict["code"] == "keep_plan" and abs(verdict["net_change"]) < 1e-9
    # with no alerted bird on outing 1, the swap costs nothing
    case, verdict = screens.chase_on_day(problem, state, result, bird, row, saturday, None, [bird], days)
    assert wording.chase_verdict(verdict)[1] == "Bird X 30% \u2192 70%."
    # a better day that holds no outing (Thursday) is still "go on <day>"
    row[0]["chance"] = 0.70
    assert (
        screens.chase_on_day(
            problem, state, result, bird, row, day_number(TODAY), None, [bird, other_bird(1.0, 0.2)], days
        )[1]["code"]
        == "go_on_day"
    )
