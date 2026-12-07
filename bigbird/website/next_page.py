"""The Next tab: what the birder does next, by the calendar.

On a day of a trip it shows the trip's own page, with a Done tick on each outing card, "Plan the rest of this trip
again" and "I didn't go on this trip". On a home outing day it shows today's outing with every day-of control
(today_page.py). On any other day it shows the next outing or trip, how far away it is, and a way to plan an outing
today anyway. Each ends with "After that", the next row of Year. This module holds the pieces; the route is in
today_page.py.
"""

import datetime

from bigbird.website.year_rows import trip_log_entry


def next_up(weekly, rows, today, away=()):
    """What comes next after today.

    Args:
        weekly: screens.weekend's data for this week.
        rows: Year's rows (year_rows).
        today: today's date.
        away: the days (ISO) on a trip.

    Returns:
        {"kind", "date", "row"} or None when nothing more is planned this year. "kind" is "outing" (a later day this
        week, with the card's data under "outing"), "trip", or "week" (a later home week with an outing); "date" is the
        ISO day it starts.
    """
    text = today.isoformat()
    found = []
    now_row = next((row for row in rows if row["kind"] == "home" and row["now"]), None)
    for outing in weekly["outings"]:
        if str(outing["day"]) > text and str(outing["day"]) not in away:
            found.append({"kind": "outing", "date": str(outing["day"]), "outing": outing, "row": now_row})
            break
    for row in rows:
        # a trip that leaves today and is not under way (the plan made today suggests it) is still what comes next
        if row["first"] < text or (row["first"] == text and row["kind"] != "trip"):
            continue
        if row["kind"] == "trip":
            found.append({"kind": "trip", "date": row["first"], "row": row})
            break
        if row["kind"] == "home" and row["count"] and not row["now"]:
            found.append({"kind": "week", "date": row["first"], "row": row})
            break
    return min(found, key=lambda item: (item["date"], item["kind"] != "trip")) if found else None


def after_that(rows, current_id=None, today=None, weeks=None):
    """Year's row after the one with id current_id (or after today's), or None at the year's end.

    Home weeks with no outing are skipped. A home row comes back with its full Fri-Thu week from ``weeks``
    (year_and_rows' "weeks") as "week", so Next names it with the same dates as Year; a trip keeps its own dates.
    """
    if current_id is not None:
        ids = [row["id"] for row in rows]
        later = rows[ids.index(current_id) + 1 :] if current_id in ids else []
    else:
        later = [row for row in rows if row["first"] > today.isoformat() and not row["now"]]
    after = next((row for row in later if row["kind"] == "trip" or row["count"]), None)
    week = next((week for week in weeks or [] if after and after["kind"] != "trip" and week["id"] == after["id"]), None)
    return dict(after, week=week) if week else after


def days_until(day, today):
    """Days from today to an ISO day: 0 today, 1 tomorrow, ..."""
    return (datetime.date.fromisoformat(day) - today).days


def plan_today(app, saved):
    """Plan an outing today by making today a free day in the calendar, which adds one outing this week.

    Returns:
        (saved, None), or (saved, {"code": ...}) when it can't: "done_today" (today's outing is already done),
        "days_left" (this week has the most outings a week) or "refused" (the calendar refused the change).
    """
    from bigbird.inputs import MOST_OUTINGS_A_WEEK
    from bigbird.website.changes import calendar_change
    from bigbird.website.common import today_of
    from bigbird.website.my_setup import profile_and_situation

    today = today_of(app)
    # The planner holds one outing a day, so a day whose outing is done takes no other; the new outing would go elsewhere.
    if done_today(saved, today):
        return saved, {"code": "done_today"}
    _, situation = profile_and_situation(saved, today)
    if situation.get("outings_this_week", int(saved["profile"].get("outings_per_week", 1))) >= MOST_OUTINGS_A_WEEK:
        return saved, {"code": "days_left"}
    changed, refused = calendar_change(saved, {today.isoformat(): "free"})
    if refused is not None:
        return saved, {"code": "refused"}
    # A skipped day is never an outing day (my_setup.profile_and_situation), so today stops being skipped.
    outings = dict(changed.get("outings") or {})
    if today.isoformat() in outings.get("skipped", []):
        outings["skipped"] = [day for day in outings["skipped"] if day != today.isoformat()]
        changed = dict(changed, outings=outings)
    return changed, None


def done_today(saved, today):
    """Whether today's outing near home is ticked done (its stops saved by today's date, my_setup.with_done)."""
    return bool(((saved.get("outings") or {}).get("done") or {}).get(today.isoformat()))


def outing_done(outing, done):
    """Whether every stop of an outing card is among the trip's stops already done."""
    return bool(outing and outing["stops"]) and set(outing["stops"]) <= set(done)


def skip_trip(saved, row, today):
    """Record "I didn't go on this trip".

    The trip goes into the trip log as skipped, so it never counts toward "Trips in the year" and
    year_page.trip_under_way no longer holds the year plan for it; Year then plans again from home. Today's trip inputs
    are cleared. ``row`` is the trip's row of Year's timeline.
    """
    saved = dict(saved)
    log = [
        entry for entry in saved.get("trip_log", []) if entry.get("started") != row["first"] or not entry.get("skipped")
    ]
    log.append(dict(trip_log_entry(row, row["last"]), skipped=True, skipped_on=today.isoformat()))
    saved["trip_log"] = log
    saved["trip_today"] = None
    return saved
