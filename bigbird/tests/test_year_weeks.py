"""Year's week rows (bigbird/website/year_rows.py) on small made-up plans; the pages themselves are in test_website.py."""

import datetime

import numpy
import pytest

from bigbird import wording
from bigbird.website.year_rows import first_weeks, home_week_chances, trips_changed, trips_scaled, week_rows
from bigbird.wording import trip_names


# trips are named by region only for hubs the website has registered (a global): a website test run first must not
# change these rows' names
@pytest.fixture(autouse=True)
def no_known_hubs(monkeypatch):
    monkeypatch.setattr(trip_names, "HUBS", {})


class Problem:
    """A regional problem with two species and one outing (trip 0) that finds species 0 with 0.5 and species 1 with 0.2."""

    def __init__(self):
        self.number_of_table_species = 2
        self.species_names = ["Wood Duck", "Varied Thrush"]
        self.trip_probabilities_by_week = numpy.zeros((53, 1, 2))
        self.trip_probabilities_by_week[:, 0, :] = [0.5, 0.2]
        self.trips = [type("Trip", (), {"hotspot_indices": [0]})()]
        self.hotspot_names = ["Shoreline Lake"]


class State:
    week = 0


def trip(first, last, places, number=1, legs=()):
    return {
        "kind": "trip",
        "number": number,
        "first": first,
        "last": last,
        "stays": [{"hub": p, "dates": [first]} for p in places],
        "legs": list(legs),
        "new": 0.0,
    }


def rows_for(timeline, week_chances, plan_weeks=(0, 1, 2, 3, 4, 5, 6, 7)):
    problem = Problem()
    plan = {week: [0] for week in plan_weeks}
    # the planner's weeks start on Jan 1 (week 0: Jan 1-7)
    rest = [
        {
            "week": {"first": datetime.date.fromordinal(datetime.date(2027, 1, 1).toordinal() + 7 * week).isoformat()},
            "outings": [["Shoreline Lake"]],
        }
        for week in plan_weeks
        if week > 0
    ]
    this_week = [{"stops": ["Shoreline Lake"], "places": [], "day": "2027-01-06", "expected_new_species": None}]
    return week_rows(datetime.date(2027, 1, 5), set(), problem, State(), plan, this_week, rest, timeline, week_chances)


def test_a_trip_crossing_into_the_next_week_is_in_both_rows_and_counts_its_days_in_each():
    # a 7-day trip Tue Jan 19 - Mon Jan 25: days 1-3 in week 2 (Jan 15-21), days 4-7 in week 3 (Jan 22-28)
    timeline = [trip("2027-01-19", "2027-01-25", ["Brownsville and South Padre Island"])]
    rows = rows_for(timeline, {"2": {"Green Jay": 0.6}, "3": {"Green Jay": 0.5, "Altamira Oriole": 0.4}})
    by_week = {row["week"]: row for row in rows}
    first = [item for item in by_week[2]["items"] if item["kind"] == "trip"][0]
    second = [item for item in by_week[3]["items"] if item["kind"] == "trip"][0]
    assert (first["from_day"], first["to_day"], first["days"]) == (1, 3, 7)
    assert (second["from_day"], second["to_day"]) == (4, 7)
    assert wording.week_what(by_week[3]["items"]).startswith(
        "Brownsville trip (4 of 7 days)"
    )  # the trip named by its first place
    # a bird counts once: Green Jay's week-3 share is only what week 2 missed
    assert abs(first["new"] - 0.6) < 1e-9
    assert abs(second["new"] - (0.4 * 0.5 + 0.4)) < 1e-9


def test_the_weeks_add_up_to_each_bird_once():
    rows = rows_for([], {})
    total = sum(row["new"] for row in rows)
    weeks = len([row for row in rows if row["items"]])
    assert abs(total - ((1 - 0.5**weeks) + (1 - 0.8**weeks))) < 1e-9


def test_every_week_is_its_own_row_and_the_later_ones_wait_behind_one_control():
    """The next 8 weeks, then the rest behind one control, open at once when the address asks for a later week."""
    timeline = [trip("2027-02-12", "2027-02-14", ["Kauai"])]
    rows = rows_for(timeline, {"6": {"Iiwi": 0.9}}, plan_weeks=range(0, 12))
    shown, rest, rest_open = first_weeks(rows)
    assert [row["week"] for row in shown] == list(range(0, 8))
    assert [row["week"] for row in rest] == list(range(8, len(rows)))
    assert not rest_open and first_weeks(rows, opened="w20")[2] and not first_weeks(rows, opened="w3")[2]
    # a short year shows every week (a control that hides one or two rows saves nothing)
    assert first_weeks(rows[-10:]) == (rows[-10:], [], False)


def test_what_changed_since_last_time_names_a_moved_trip():
    before = [["2027-05-01", "2027-05-07", ["Brownsville and South Padre Island"]]]
    now = [["2027-05-08", "2027-05-14", ["Brownsville and South Padre Island"]]]
    changes = trips_changed(before, now)
    assert changes == [
        {
            "kind": "moved",
            "places": ["Brownsville and South Padre Island"],
            "first": "2027-05-08",
            "last": "2027-05-14",
            "was_first": "2027-05-01",
            "was_last": "2027-05-07",
        }
    ]
    line = wording.since_line({"date": "2027-04-27", "changes": changes})
    assert line == "Since Tue: the {} trip moved to May 8–14.".format(
        wording.trip_name(["Brownsville and South Padre Island"])
    )
    assert trips_changed(before, before) == []


def test_what_changed_puts_each_trips_dates_with_it_and_counts_the_rest():
    def change(kind, first, last, place):
        return {"kind": kind, "places": [place], "first": first, "last": last}

    changes = [
        change("dropped", "2027-01-05", "2027-08-05", "Toy Gulf"),
        change("new", "2027-04-17", "2027-04-29", "Toy Hills"),
        change("dropped", "2027-08-06", "2027-08-12", "Toy Bay"),
        change("dropped", "2027-08-13", "2027-12-30", "Toy Ridge"),
    ]
    assert wording.since_line({"date": "2027-01-04", "changes": changes}, "2027-01-05") == (
        "Since Mon: the Toy Gulf trip was dropped, a Toy Hills trip was added for Apr 17–29, the Toy Bay trip was dropped and "
        "1 more trip changed."
    )
    assert (
        wording.since_line({"date": "2027-01-05", "changes": changes[1:2]}, "2027-01-05")
        == "Since earlier today: a Toy Hills trip was added for Apr 17–29."
    )


def test_a_trip_un_booked_and_booked_again_never_moved(tmp_path):
    """A plan made from an earlier setup is never kept as what was seen."""
    from bigbird.tests.test_website import toy_site
    from bigbird.website.my_setup import read_saved, write_saved
    from bigbird.website.year_page import seen_since

    client, app = toy_site(tmp_path)
    today = datetime.date(2026, 9, 10)

    def plan(first, last, fresh):
        return {
            "season": {"stays": []},
            "fresh": fresh,
            "timeline": [
                {"kind": "trip", "first": first, "last": last, "legs": [], "stays": [{"hub": "Toy Ridge"}]},
                {
                    "kind": "trip",
                    "first": "2026-11-02",
                    "last": "2026-11-04",
                    "legs": [],
                    "stays": [{"hub": "Toy Gulf"}],
                },
            ],
        }

    def booked(on):
        saved = read_saved(app.config["SETUP"])
        saved["trips"] = dict(saved.get("trips") or {}, booked=[{"first": "2026-10-08"}] if on else [])
        write_saved(app.config["SETUP"], saved)
        return read_saved(app.config["SETUP"])

    assert seen_since(app, booked(True), plan("2026-10-08", "2026-10-12", True), today) is None  # seen, booked
    assert seen_since(app, booked(False), plan("2026-10-08", "2026-10-12", False), today) is None  # un-booked: planning
    # booked again: the un-booked setup's plan (the trip moved) finishes while the booked one is planned
    assert seen_since(app, booked(True), plan("2026-10-15", "2026-10-19", False), today) is None
    assert seen_since(app, read_saved(app.config["SETUP"]), plan("2026-10-08", "2026-10-12", True), today) is None
    # a plan that changed on its own (the same setup, a new plan) still says so
    since = seen_since(app, read_saved(app.config["SETUP"]), plan("2026-10-22", "2026-10-26", True), today)
    assert since["changes"][0]["kind"] == "moved" and since["changes"][0]["first"] == "2026-10-22"
    # a trip seen that has ended since is not dropped
    saved = read_saved(app.config["SETUP"])
    saved["year_seen"]["since"], saved["year_seen"]["date"] = None, "2026-09-01"
    saved["year_seen"]["trips"].insert(0, ["2026-09-02", "2026-09-05", ["Toy Bay"]])
    write_saved(app.config["SETUP"], saved)
    assert seen_since(app, read_saved(app.config["SETUP"]), plan("2026-10-22", "2026-10-26", True), today) is None


def test_every_line_names_a_trip_by_its_one_name():
    """Every line names a trip by trip_names.trip_name."""
    from bigbird.tests.test_next_page import know_some_hubs

    know_some_hubs()
    arizona = ["Portal and the Chiricahuas, AZ", "Kauai"]
    texas = ["Brownsville and South Padre Island", "Evansville, IN"]
    name = wording.trip_name(arizona)
    assert name == "Southeast Arizona, with a stop in Kauai"
    dropped = {"kind": "dropped", "places": arizona, "first": "2027-05-13", "last": "2027-05-19"}
    assert wording.since_line(
        {"date": "2027-01-05", "changes": [dropped]}
    ) == "Since Tue: the {} trip was dropped.".format(name)
    assert wording.suggestion_heading({"changes": [dropped]}) == "Drop the {} trip".format(name)
    item = {"kind": "trip", "places": texas, "from_day": 1, "to_day": 6, "days": 7}
    assert wording.week_what([item], True) == wording.trip_name(texas) == "South Texas, with a stop in Indiana"
    booked = wording.booked_text({"places": texas, "first": "2027-05-01", "last": "2027-05-07"})
    assert wording.calendar_refused(booked).startswith("You’ve booked your South Texas, with a stop in Indiana trip, ")


def test_the_week_label_and_the_phones_short_label():
    assert wording.week_label("2027-01-01", "2027-01-07") == "Fri Jan 1 – Thu Jan 7"
    item = {"kind": "trip", "places": ["Brownsville and South Padre Island"], "from_day": 5, "to_day": 7, "days": 7}
    assert wording.week_what([item], short=True) == "Brownsville"
    assert wording.week_what([{"kind": "outing"}], short=True) == "Home"


def test_a_trip_week_is_labelled_as_part_of_the_one_trip():
    """A trip's week carries the trip's one name, with the week's own stays as places, on every label."""
    from bigbird.tests.test_next_page import know_some_hubs

    know_some_hubs()
    stays = [
        "Eastern Sierra and Mono Lake",
        "Stanislaus County, CA",
        "Brownsville and South Padre Island",
        "Evansville, IN",
    ]
    whole = trip("2027-04-17", "2027-04-29", stays)
    name = wording.trip_name(stays)
    assert name == "Eastern Sierra, with a stop in Stanislaus County"
    week_two = {
        "kind": "trip",
        "trip": whole,
        "places": stays[1:3],
        "from_day": 7,
        "to_day": 13,
        "days": 13,
        "first": "2027-04-23",
        "last": "2027-04-29",
    }
    label = "Eastern Sierra, with a stop in Stanislaus County trip, days 7–13 of 13: Stanislaus County, South Texas"
    # the closed row says the trip's name and how many of its days fall in the week; the box inside says which
    assert wording.week_what([week_two]) == "Eastern Sierra, with a stop in Stanislaus County trip (7 of 13 days)"
    assert wording.trip_block_heading(week_two) == label
    assert wording.week_what([week_two], short=True) == name
    week_one = dict(week_two, places=stays[:2], from_day=1, to_day=6)  # the week's places are the name's: said once
    assert wording.week_what([week_one]) == "Eastern Sierra, with a stop in Stanislaus County trip (6 of 13 days)"
    assert (
        wording.trip_block_heading(week_one) == "Eastern Sierra, with a stop in Stanislaus County trip, days 1–6 of 13"
    )
    one_day = dict(week_two, places=stays[3:], from_day=13, to_day=13)
    assert wording.week_what([one_day]) == "Eastern Sierra, with a stop in Stanislaus County trip (1 of 13 days)"
    assert (
        wording.trip_block_heading(one_day)
        == "Eastern Sierra, with a stop in Stanislaus County trip, day 13 of 13: Indiana"
    )
    whole_week = dict(week_two, from_day=1, to_day=13)
    assert (
        wording.week_what([whole_week, {"kind": "outing"}])
        == "Eastern Sierra, with a stop in Stanislaus County trip (13 days) · 1 outing near home"
    )
    # the block's whole-trip line lists every place of the trip, the name's two and the rest
    assert wording.trip_block_dates(week_two).endswith(
        "The whole trip is Apr 17–29: Eastern Sierra, Stanislaus County, South Texas and Indiana."
    )


def test_the_line_on_why_the_weeks_start_on_jan_1():
    # the planner's weeks start on Jan 1, so they run from its weekday; a year whose Jan 1 is a Monday needs no line
    assert (
        wording.year_weeks_line("2027-01-05")
        == "The year’s weeks start on Jan 1, so in 2027 they run Friday to Thursday."
    )
    assert (
        wording.year_weeks_line("2026-09-10")
        == "The year’s weeks start on Jan 1, so in 2026 they run Thursday to Wednesday."
    )
    assert wording.year_weeks_line("2029-03-01") is None


def test_the_phones_short_label_names_every_trip_in_the_week():
    # a week with the last day of one trip and the first of another names both
    texas = {"kind": "trip", "places": ["Brownsville and South Padre Island"], "from_day": 7, "to_day": 7, "days": 7}
    arizona = {"kind": "trip", "places": ["Southeast Arizona"], "from_day": 1, "to_day": 1, "days": 7}
    short = wording.week_what([texas, arizona, {"kind": "outing"}], short=True)
    assert short == "{} · {}".format(wording.trip_name(texas["places"]), wording.trip_name(arizona["places"]))
    assert wording.week_what([texas], short=True) == wording.trip_name(texas["places"])


def test_a_trips_weeks_count_its_own_number_and_still_add_up_to_the_dec_31_number():
    """A trip's chances are scaled once so that its weeks count the year plan's number for it, and the rows still add up."""
    problem, state = Problem(), State()
    plan = {week: [0] for week in range(0, 8)}
    home = home_week_chances(problem, state, plan)
    # a trip in weeks 2 and 3 that finds Wood Duck (also found at home) and Varied Thrush; its own number, counted by the year
    # plan against its own home stays, is 0.35, while counted against the outings near home its weeks would count about 0.50
    timeline = [dict(trip("2027-01-15", "2027-01-24", ["Kauai"]), new=0.35)]
    week_chances = {"2": {"Wood Duck": 0.9, "Varied Thrush": 0.6}, "3": {"Varied Thrush": 0.5}}
    trip_missing = {"Wood Duck": 0.1, "Varied Thrush": 0.2}
    plain = rows_for(timeline, week_chances)
    plain_share = sum(item["new"] for row in plain for item in row["items"] if item["kind"] == "trip")
    assert abs(plain_share - 0.35) > 0.1  # the two models of home disagree before scaling
    weeks, missing = trips_scaled(timeline, week_chances, trip_missing, home, set(), 0, 52, 2027, "2027-01-05")
    rows = rows_for(timeline, weeks)
    share = sum(item["new"] for row in rows for item in row["items"] if item["kind"] == "trip")
    assert abs(share - 0.35) < 0.01  # the weeks count the trip's own number
    # the rows still add up to the Dec 31 number made from the same scaled chances (home x trips, a bird once)
    from bigbird.website.year_page import combined_by_dec31

    home_year = {name: 1 - (1 - chance) ** 8 for name, chance in zip(problem.species_names, [0.5, 0.2])}
    assert abs(sum(row["new"] for row in rows) - combined_by_dec31(home_year, missing, set())) < 0.01
    # no trip, nothing scaled
    assert trips_scaled([], week_chances, trip_missing, home, set(), 0, 52, 2027, "2027-01-05") == (
        week_chances,
        trip_missing,
    )
