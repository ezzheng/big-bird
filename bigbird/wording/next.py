"""Next's words (bigbird/website/next_page.py): what comes next, how far away it is, and what comes after it.

On a trip, also the Done ticks, "Plan the rest of this trip again" and "I didn't go on this trip".
"""

from bigbird.wording.values import date_range, day


def how_far(days):
    """How far away a day is: "today", "tomorrow", "in 3 days", and from 14 days "in 2 weeks"."""
    if days <= 0:
        return "today"
    if days == 1:
        return "tomorrow"
    if days < 14:
        return "in {} days".format(days)
    return "in {} weeks".format(days // 7)


def next_heading(coming, days):
    """The headline of what comes next and the line under it, as (headline, line)."""
    if coming is None:
        return (
            "Nothing more planned this year",
            "[Year](year) shows the plan, and [My Setup](setup) what it is made from.",
        )
    if coming["kind"] == "outing":
        return "Next outing {}".format(how_far(days)), day(coming["date"])
    if coming["kind"] == "trip":
        return "Next trip {}".format(how_far(days)), date_range(coming["row"]["first"], coming["row"]["last"])
    return "Next outing {}".format(how_far(days)), "In the week of {}".format(
        date_range(coming["row"]["first"], coming["row"]["last"])
    )


# On a day with no outing, a quiet way to plan one anyway: a button and its hint
def plan_today_button():
    return "Plan an outing today"


def plan_today_hint():
    return "Marks today as an extra outing in your [calendar](calendar): one more outing this week, planned today."


def done_today_line():
    """In place of "Plan an outing today" when today's outing is done: the planner holds one outing a day."""
    return "You did today’s outing. Big Bird plans one outing a day, so your next outing is on another day."


def plan_today_error(code):
    if code == "plan_today_done_today":
        return done_today_line()
    if code == "plan_today_days_left":
        return "This week already has 3 outings, the most Big Bird plans in a week. Skip one of them on its card first."
    return "Today is a day of a trip you’ve booked, so no outing at home can go on it."


def after_that_label():
    return "Then"


def after_that_line(row, today, link=None):
    """Year's next row, as the end of a sentence that starts with after_that_label.

    "Then your South Texas trip starts tomorrow, May 1–7", "Then 1 outing near home, Thu Sep 17 – Wed Sep 23". The dates
    are Year's: a week row's own, else the row's spans.

    Args:
        row: a row from next_page.after_that.
        today: a datetime.date.
        link: Year's address for the row, or None for plain text. Only the trip's name, or the outings near home, is
            linked.
    """

    def linked(text):
        return "[{}]({})".format(text, link) if link else text

    from bigbird.wording.values import plural
    from bigbird.wording.year import week_label, year_row_dates

    week = row.get("week")
    if week and any(item["kind"] == "trip" for item in week["items"]):
        # a week with a trip in it, in words: "your <trip> trip" for each trip that starts, then the outings. A trip the
        # birder is already on (it began before the week) is left out.
        from bigbird.wording.values import and_list
        from bigbird.wording.year import trip_whole_name

        trips = [item for item in week["items"] if item["kind"] == "trip"]
        starting = [
            "your {} trip".format(linked(trip_whole_name(item))) for item in trips if item.get("from_day", 1) == 1
        ]
        outings = [item for item in week["items"] if item["kind"] == "outing"]
        parts = starting + (
            [
                (plural(len(outings), "outing") + " near home")
                if starting
                else linked(plural(len(outings), "outing") + " near home")
            ]
            if outings
            else []
        )
        if not parts:
            parts = ["the rest of your {} trip".format(linked(trip_whole_name(trips[0])))]
        return "{}, {}".format(and_list(parts), week_label(week["first"], week["last"]))
    dates = week_label(week["first"], week["last"]) if week else year_row_dates(row["spans"])
    if row["kind"] != "trip":
        return "{}, {}".format(linked(plural(row["count"], "outing") + " near home"), dates)
    import datetime

    name = trip_short_name([stay["hub"] for stay in row["trip"]["stays"]])
    days = (datetime.date.fromisoformat(row["first"]) - today).days
    if 0 < days < 14:
        return "your {} trip starts {}, {}".format(linked(name), how_far(days), dates)
    return "your {} trip, {}".format(linked(name), dates)


def open_in_year():
    return "Open in Year"


# On a trip: each outing card's Done tick, and a done card folded to one line
def done_tick():  # a done trip day's mark, not a button
    return "Done"


def done_line(number, date):
    return "Outing {}, {}".format(number, day(date))


# Plan the rest of this trip again: the flights, the dates and where the birder sleeps stay as planned
def update_trip_heading():
    return "Plan the rest of this trip again"


def update_trip_hint():
    return (
        "Big Bird plans every day left on this trip again. It counts the earlier days and the outings you ticked Done as "
        "birded, and uses the birds you have seen and the times you give for today. Your flights, your dates and where you "
        "sleep do not change, so nothing needs rebooking."
    )


def arrival_day_hint(place):
    """The update form's hint on a day of travel that arrives at a place. The trip does not know the flight's times."""
    return (
        "Arriving in {} today with time to bird? Say when you can leave and when you will be back, and Big Bird plans an "
        "outing there today, and plans the rest of this trip again. Your flights, your dates and where you sleep do not change."
    ).format(place)


def leaving_day_hint(place):
    """The update form's hint on the way home day. The trip does not know when the flight or drive home leaves."""
    return (
        "Going home today with time to bird in {} first? Say when you can leave and when you must be back, and Big Bird plans "
        "an outing there before you go. Your way home does not change."
    ).format(place)


# I didn't go on this trip: the button, what it does, and the line after
def skip_trip_button():
    return "I didn’t go on this trip"


def skip_trip_hint():
    return "Big Bird plans the rest of your year again from home, without this trip."


def skipped_note():
    return "Big Bird is planning the rest of your year again, without that trip."


def trip_short_name(places):
    """A trip's short name (bigbird/wording/trip_names.py), the same on every page.

    Next and the trip page open with a kind tag saying what the page is, as (bold part, rest): "Today · an outing near
    home", "Day 3 of 7 · your South Texas trip".
    """
    from bigbird.wording.trip_names import trip_name

    return trip_name(places or [])


def kind_outing(days=0):
    return how_far(days).capitalize(), "an outing near home"


def kind_trip_day(day_number, days, places):
    return "Day {} of {}".format(day_number, days), "your {} trip".format(trip_short_name(places))


def kind_trip(first, last, today, places):
    """The kind tag of a trip not begun (how far away; from 14 days, its first day too) or over (when it ended)."""
    import datetime

    first, last = datetime.date.fromisoformat(first), datetime.date.fromisoformat(last)
    name = "your {} trip".format(trip_short_name(places))
    if today > last:
        return "Ended {}".format(day(last)), name
    days = (first - today).days
    if days >= 14:
        return "{}, {}".format(day(first), how_far(days)), name
    return how_far(days).capitalize(), name


def kind_printed(printed, places):
    """The kind tag on the trip's PDF: "Printed Thu Apr 22 · your South Texas trip", the only place it says when."""
    return "Printed {}".format(printed), "your {} trip".format(trip_short_name(places))


def trip_day_summary(today, first, last, new_today, new_rest):
    """A trip day's summary as (label, value) pairs: today, the trip's dates, and the new birds today and after."""
    from bigbird.wording.values import about

    pairs = [("Today", day(today)), ("This trip", date_range(first, last))]
    pairs.append(("New birds today", about(new_today) if new_today is not None else "No outing"))
    pairs.append(("Rest of this trip", about(new_rest) + " new birds"))
    return pairs


# The trip's days on a trip day: every day but today folded to one line
def trip_days_heading():
    return "Every day of this trip"


def today_row_note():
    return "Today’s plan is above"


def flight_line(leg):
    from bigbird.wording.trip import flight_route

    return "Flight {}".format(flight_route(leg))


def rest_day_row():
    """A rest day's line in "Every day of this trip": a later day the birder rested ("Rest this day")."""
    return "Rest day"


def not_done_row():  # a trip day before today the birder didn't do
    return "Not done"


def no_outing_today_trip():
    return "No outing planned today."


def arrival_kicker():
    return "Arrival day"


def leaving_kicker():
    """The way home day's kicker: the trip's last day, as its dates (home to home) say."""
    return "Last day"


def update_today_button():
    return "Update today"


def update_trip_button():
    return "Plan the rest of this trip again"
