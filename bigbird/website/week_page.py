"""The /week address.

This week is shown as its row on the Year page (year.html), with each outing card's own controls in
bigbird/website/changes.py. /week opens that row, and still accepts an older "Change this week" form.
"""

from flask import redirect, render_template, request, url_for

from bigbird.inputs import MOST_OUTINGS_A_WEEK
from bigbird.situation import check_situation_with_tables, iso_day, last_day_of_week, year_and_week
from bigbird.website.common import saved_today, today_of
from bigbird.website.home_areas import tables_of
from bigbird.website.my_setup import (
    migrated,
    normalized_done,
    profile_and_situation,
    user_profile,
    week_start,
    write_saved,
)


def register(app):
    # The address opens this week's row on Year; a "Change this week" form posted here returns there, saved or refused.
    @app.route("/week", methods=["GET", "POST"])
    def week():
        saved = saved_today(app)
        if saved is None:
            return render_template("setup_first.html", page="year")
        if request.method == "POST":
            # No #fragment, so the page stays where the birder was (forms.js keeps the place).
            saved, error = change_week(app, saved, request.form)
            if error is None:
                write_saved(app.config["SETUP"], saved)
                return redirect(url_for("year", open="now", saved="1"))
            return redirect(url_for("year", open="now", week_error=error["code"], left=error.get("left", "")))
        return redirect(
            url_for("year", open="now", **{key: value for key, value in request.args.items() if key != "open"})
        )


def change_week(app, saved, form):
    """Applies an older "Change this week" form to the saved setup.

    Busy and free days are now set in My Setup's calendar, and an outing's hours and Done on its card. This keeps a form
    from an older page or a script working: the days chosen hold this week's outings (my_setup.migrated marks the rest),
    each day's hours are that outing's own, and "Yes" with places ticked is one outing done.

    Returns:
        (saved, error), where error is None or {"code", ...} when the change is refused, for example more days than the
        week has outings left.
    """
    saved = dict(saved)
    situation = dict(saved["situation"])
    usual = saved["profile"].get("outing_hours_limit", 8.0)
    days = sorted(form.getlist("day"))
    done = form.getlist("done") if form.get("done_any") == "yes" else []
    done_before = normalized_done(situation.get("done_this_week", []))
    done_outings = (
        done_before
        if sorted(done) == sorted(name for outing in done_before for name in outing)
        else ([done] if done else [])
    )
    left = MOST_OUTINGS_A_WEEK - len(done_outings)
    if len(days) > max(left, 0):
        return saved, {"code": "days_left", "left": max(left, 0)}
    if any(day < today_of(app).isoformat() for day in days):
        return saved, {"code": "past_day"}
    for key in ["trip_date", "trip_dates", "trip_hours", "done_this_week", "outings_this_week"]:
        situation.pop(key, None)
    if len(days) > 0:
        situation["trip_dates"] = days
        situation["outings_this_week"] = len(done_outings) + len(days)
        hours = []
        for day in days:
            try:
                hours.append(min(float(form.get("hours_" + day, usual)), usual))
            except ValueError:
                hours.append(usual)
        if any(limit != usual for limit in hours):
            situation["trip_hours"] = hours
    if len(done_outings) > 0:
        situation["done_this_week"] = done_outings
    saved["situation"] = situation
    if len(days) > 0:
        # The days chosen replace this week's calendar marks from today on.
        today = today_of(app)
        year, week = year_and_week(today.isoformat())
        week_days = set(iso_day(day) for day in range(today.toordinal(), last_day_of_week(year, week) + 1))
        calendar = dict(saved.get("calendar") or {})
        saved["calendar"] = {
            key: [day for day in calendar.get(key, []) if day not in week_days] for key in ["busy", "free"]
        }
        saved["week_start"] = week_start(today)
        saved = migrated(saved)
    profile_values, checked = profile_and_situation(saved, today_of(app))
    try:
        check_situation_with_tables(tables_of(app, saved), user_profile(profile_values), checked)
    except ValueError as error:
        return saved, {"code": "not_saved", "message": str(error)}
    return saved, None
