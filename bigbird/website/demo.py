"""The demo with trips: the site at one moment of a made-up birder's year, the same every time.

Usage:
    python -m bigbird.website.demo --moment january | trip-week | on-trip | seattle [--port 8001] [--check]

The demo birder lives on the Stanford campus, inside the Bay Area tables, and is set up in
bigbird/demo/demo_setup_trips.json: trips by car or plane, $8,000 for the year, at most 5 trips of at most 7 days. Each
run copies the template to a scratch setup, data/demo/<moment>_setup.json, so nothing clicked in one demo is kept for
the next, and data/my_setup.json is never touched. Each moment starts with its own year list: the species found before
its plan day in a year simulated once on a fixed seed, saved in the template's "demo_year_lists".

The year plan takes a minute or two, so it is made before the site opens, once per moment, and kept in
data/demo/plans/<moment>.json while its inputs (the setup, the plan day, the year model's tables) stay the same. A
moment has two days: ``plan_day``, when the year plan is made, and ``day``, the day the site pretends it is. They differ
only for "on-trip": its plan is made the morning of the trip week, and the site opens during the trip, when that plan is
held as it is (year_page.trip_under_way). The days were picked from the plans this template gives on the
aba_2016_2025 year model; a new year model can move the trips, and --check says what each moment shows.
"""

import argparse
import datetime
import json
import os
import shutil

from bigbird.situation import DEFAULT_TABLES
from bigbird.website import year_page, year_plan
from bigbird.website.app import DEFAULT_PORT, create_app, serve
from bigbird.website.common import home_of
from bigbird.website.my_setup import read_saved, write_saved

TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "demo", "demo_setup_trips.json")
# The same birder with a home in downtown Seattle (a public plaza), outside the regional tables: the area near home comes
# from the year model's hub tables, with estimated drives. Nothing booked and nothing seen yet.
SEATTLE_TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "demo", "demo_setup_seattle.json")
SCRATCH = os.path.join("data", "demo")
PLAN_HOUR = datetime.time(8, 0)  # a demo plan is "made" at 08:00 on its plan day (Updated on the Year page)
# Raised when the website saves more in a plan (2: the trips' chances by week), so an older kept demo plan is made again.
PLAN_FORMAT = 2

# The template's birder booked every trip of the january plan (trips.kept), so the three moments show the same trips:
# trip-week is the day before the first trip (Fri Apr 30) and on-trip is its day 3 (Mon May 3).
MOMENTS = {
    "january": {
        "plan_day": "2027-01-05",
        "day": "2027-01-05",
        "show": "Year: the year planned in early January, with its trips",
    },
    "trip-week": {
        "plan_day": "2027-04-30",
        "day": "2027-04-30",
        "show": "Year's row of this week and Next: a week with a trip in it",
    },
    "on-trip": {"plan_day": "2027-04-30", "day": "2027-05-03", "show": "Next on a trip: a day during the trip"},
    "seattle": {
        "plan_day": "2027-01-05",
        "day": "2027-01-05",
        "template": SEATTLE_TEMPLATE,
        "show": "Year for a home in the Seattle area (an area chosen by data, drives estimated)",
    },
}


def scratch_setup(moment, folder=SCRATCH):
    return os.path.join(folder, "{}_setup.json".format(moment))


def plan_cache(moment, folder=SCRATCH):
    return os.path.join(folder, "plans", "{}.json".format(moment))


def tables_stamp(model_folder):
    """A stamp of the year model's tables for the cache: when its build settings last changed."""
    path = os.path.join(model_folder, "build_settings.json")
    return os.path.getmtime(path) if os.path.exists(path) else None


def prepare(
    moment,
    folder=SCRATCH,
    model_folder=year_plan.DEFAULT_CONTINENTAL,
    template=None,
    planner=None,
    log=print,
    tables_folder=DEFAULT_TABLES,
):
    """Copy the moment's template to its scratch setup and save the plan day's year plan in it (cached or made now).

    Returns:
        (the scratch setup's path, whether the plan was made now).
    """
    settings = MOMENTS[moment]
    template = template or settings.get("template", TEMPLATE)
    os.makedirs(folder, exist_ok=True)
    setup = scratch_setup(moment, folder)
    shutil.copyfile(template, setup)
    plan_day = datetime.date.fromisoformat(settings["plan_day"])
    app = create_app(
        tables_folder,
        setup,
        now=lambda: datetime.datetime.combine(plan_day, PLAN_HOUR),
        continental=model_folder,
        year_planner=planner,
    )
    saved = read_saved(setup)
    # The moment's year list: the species found before the plan day in the simulated year saved in the template.
    with open(template) as f:
        lists = (json.load(f).get("demo_year_lists") or {}).get("lists") or {}
    if moment in lists:
        saved["situation"] = dict(saved["situation"], species_seen=list(lists[moment]))
        write_saved(setup, saved)
        saved = read_saved(setup)
    offer = year_plan.trips_offer(app, home_of(saved))
    if offer["reason"] is not None:
        raise SystemExit(
            "The demo needs the year model in {} (built from the eBird Basic Dataset; README.md, Data)".format(
                model_folder
            )
        )
    values, situation = year_plan.continental_inputs(saved, plan_day, offer["area"])
    kept = year_plan.kept_stays(saved, plan_day)
    key = year_plan.inputs_key(values, situation, kept)
    stamp = tables_stamp(model_folder)
    cache = plan_cache(moment, folder)
    made_now = False
    plan = None
    if os.path.exists(cache):
        with open(cache) as f:
            kept_plan = json.load(f)
        if (
            kept_plan.get("inputs") == key
            and kept_plan.get("tables") == stamp
            and kept_plan.get("format") == PLAN_FORMAT
        ):
            plan = kept_plan["plan"]
    if plan is None:
        log(
            "Planning the demo birder's year as of {} (a minute or two, once)...".format(
                plan_day.strftime("%a %b %-d, %Y")
            )
        )
        planner = planner or year_plan.YearPlanner(model_folder)
        season = planner.plan(values, situation, kept)
        if "error" in season:
            raise SystemExit("The year plan failed: {}".format(season["error"]))
        plan = {
            "made": year_plan.made_now(datetime.datetime.combine(plan_day, PLAN_HOUR)),
            "inputs": key,
            "season": season,
        }
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        with open(cache, "w") as f:
            json.dump({"inputs": key, "tables": stamp, "format": PLAN_FORMAT, "plan": plan}, f)
        made_now = True
    saved["year_plan"] = plan
    write_saved(setup, saved)
    return setup, made_now


def what_it_shows(moment, setup):
    """What a prepared moment shows, for --check and the tests.

    Returns:
        {"trips": [(number, first, last, modes)], "trip_this_week": the trip number in the day's week or None,
        "under_way": the trip under way on the day or None}.
    """
    from bigbird.inputs import year_and_week

    day = datetime.date.fromisoformat(MOMENTS[moment]["day"])
    season = read_saved(setup)["year_plan"]["season"]
    rows = [row for row in year_page.year_timeline(season) if row["kind"] == "trip"]
    _, week = year_and_week(day.isoformat())
    this_week = [
        row["number"]
        for row in rows
        if row["first"] and week in {year_and_week(text)[1] for text in (row["first"], row["last"])}
    ]
    away = year_page.trip_under_way(season, day, read_saved(setup)["year_plan"]["made"])
    return {
        "trips": [
            (row["number"], row["first"], row["last"], ", ".join(sorted({leg["mode"] for leg in row["legs"]})))
            for row in rows
        ],
        "trip_this_week": this_week[0] if this_week else None,
        "under_way": away["number"] if away else None,
    }


def main(arguments=None):
    parser = argparse.ArgumentParser(
        description="The Big Bird demo with trips, at one moment of the demo birder's year"
    )
    parser.add_argument(
        "--moment",
        choices=sorted(MOMENTS),
        required=True,
        help="; ".join("{}: {}".format(name, MOMENTS[name]["show"]) for name in MOMENTS),
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        "--check", action="store_true", help="prepare the moment and say what it shows, without starting the site"
    )
    arguments = parser.parse_args(arguments)
    moment = arguments.moment
    setup, _ = prepare(moment)
    day = datetime.date.fromisoformat(MOMENTS[moment]["day"])
    if arguments.check:
        print(json.dumps(what_it_shows(moment, setup), indent=1))
        return
    print(
        "The demo ({}), as of {}, from {} (a copy: nothing is kept).".format(
            MOMENTS[moment]["show"], day.strftime("%a %b %-d, %Y"), setup
        )
    )
    serve(setup, day, arguments.port)


if __name__ == "__main__":
    main()
