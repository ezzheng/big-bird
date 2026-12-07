"""The words for what changes where.

The controls each card and page carries for its one thing (an outing's hours, "Rest this day", a trip's "I've booked
this" and "Skip this trip"), My Setup's calendar, and the one line after every change that says what happened and where
it shows (bigbird/website/changes.py). Every control names what it acts on ("this outing", "this trip", "this day").
One action has one label everywhere, and two actions never share one.
"""

import datetime

from bigbird.wording.values import and_list, date_range, day, duration, plural, stops_text, week_range

# An outing's card


def outing_hours_label():
    return "Most hours for this outing"  # a limit: the outing planned may be shorter


def save_outing_hours():
    return "Save hours"


def close_change():
    return "Close"


def didnt_do_outing():
    """The control for a trip's outing before today that the birder didn't do.

    A day before today that is not ticked counts as birded as planned, so this lets the birder say it wasn't.
    """
    return "I didn’t do this outing"


def did_after_all():
    return "I did this outing after all"


def rest_this_day():
    """The control that makes a trip day a rest day where the birder sleeps, with nothing planned elsewhere.

    It has its own label, since skipping near home moves the outing to another day instead. A rest day lives only on the
    trip's day card, can be set before the trip starts, and needs no calendar state (the calendar is about days at
    home).
    """
    return "Rest this day"


def outing_calendar_line(day=None):
    """The line under a home outing's card, which has no buttons.

    A planned outing counts as done once its day has passed, and a day the birder can't go is marked busy in My Setup's
    calendar, the one place days are set.
    """
    return "Can’t make it? [Mark the day busy in your calendar](setup#calendar), and Big Bird plans the week again."


# The line under a trip outing's controls: one sentence a button, in the buttons' order. Keys are "not_done" (a day
# before today) and "rest" (Rest this day).
OUTING_CONTROL_SENTENCES = {
    "not_done": "I didn’t do this outing counts the day as not birded.",
    "rest": "Rest keeps you where you sleep that night, with no outing.",
}


def outing_controls_hint(keys):
    return " ".join(OUTING_CONTROL_SENTENCES[key] for key in keys if key in OUTING_CONTROL_SENTENCES)


def outing_gone_line(kind, date, stops=()):
    """The line in place of an outing no longer planned: done, a rest day, not done (on a trip) or skipped."""
    if kind == "done":
        return "Done: your outing on {}{}.".format(day(date), " to " + stops_text(stops) if stops else "")
    if kind == "rest":
        return "{}: a rest day you chose, with no outing. You still sleep where the trip planned that night.".format(
            day(date)
        )
    if kind == "not_done":
        return "You didn’t do the outing on {}. Big Bird counts that day as not birded.".format(day(date))
    return "You skipped the outing on {}.".format(day(date))


def outing_back(kind):
    return "Bring back this outing"


# A trip's page


def trip_controls_label():
    return "This trip"


def booked_button():
    return "I’ve booked this"


def skip_this_trip():
    return "Skip this trip"


def skip_booked_question():
    """The question a booked trip's skip asks once, on its page."""
    return "You booked this trip. Skip it anyway?"


def skip_booked_hint():  # what happens to what was booked
    return "Big Bird cancels nothing: your flights and rooms stay booked until you cancel them yourself."


def skip_it():
    return "Skip it"


def keep_it():
    return "Keep it"


def booked_tip():
    """The i of "I've booked this". skip_trip_tip is the i of "Skip this trip"."""
    return (
        "What does ticking this do?",
        "Tick once you’ve paid for this trip. Big Bird then keeps its dates and places every "
        "time it plans your year, even if your setup changes. Untick to let Big Bird change or drop it again.",
    )


def skip_trip_tip():
    return (
        "What does skipping do?",
        "Big Bird plans outings near home for those weeks instead of this trip, then plans the "
        "rest of your year again.",
    )


# My Setup's calendar


def calendar_purpose():
    return "Which days you are busy or want an extra outing, all year. Every week and trip follows it."


def calendar_label():
    return "Your calendar"


def calendar_mark_label():
    return "Availability"  # the i says what each mark means


def calendar_state(state):
    return {"busy": "Busy", "free": "Extra outing", "usual": "As usual"}[state]


def calendar_trip_short(trip=None):
    """The word under the date of a planned trip's day in the calendar: "Trip 2", from the trip's mark."""
    return "Trip {}".format(trip["mark"]) if trip and trip.get("mark") else "Trip"


def calendar_short(state):
    return {"busy": "Busy", "free": "Extra", "usual": ""}[state]  # "Extra outing" does not fit a day's box


def calendar_earlier():
    return "Earlier month"


def calendar_later():
    return "Later month"


def calendar_noscript():
    return "Marking days needs scripts in this browser."


def month_name(first):
    return datetime.date.fromisoformat(first).strftime("%B")


def weekday_letters():
    """The weekdays over the calendar, Monday first, as (the letter shown, the name read aloud)."""
    return [
        ("M", "Monday"),
        ("T", "Tuesday"),
        ("W", "Wednesday"),
        ("T", "Thursday"),
        ("F", "Friday"),
        ("S", "Saturday"),
        ("S", "Sunday"),
    ]


def calendar_day_label(entry):
    text = "{}, {}".format(day(entry["day"]), calendar_state(entry["state"]).lower())
    if entry.get("trip"):
        text += ", " + calendar_trip_line(entry["trip"])
    return text


def calendar_trip_line(trip):
    """A planned trip under its month: "Kauai Apr 24–27, booked"."""
    from bigbird.wording.trip_names import trip_name

    text = "{} {}".format(trip_name(trip["places"]), date_range(trip["first"], trip["last"]))
    if trip.get("mark"):
        text = "{}: {}".format(calendar_trip_short(trip), text)
    return text + (", booked" if trip.get("booked") else ", planned")


def booked_text(trip):
    """A trip as "name|first|last" for a note, named by trip_names.trip_name as every page names it."""
    from bigbird.wording.trip_names import trip_name

    return "|".join([trip_name(trip["places"]), trip["first"], trip["last"]])


def calendar_unbooks(trip):
    """The line under the calendar naming the booked trip that a busy day will unbook on the next Save.

    trip is {"places", "first", "last"}.
    """
    from bigbird.wording.trip_names import trip_name

    return "Saving unbooks your {} trip, {}, and plans the year again.".format(
        trip_name(trip["places"]), date_range(trip["first"], trip["last"])
    )


def calendar_unbooked(text):
    """The same trip after saving, in My Setup's line after a save. text is booked_text's."""
    place, first, last = text.split("|")
    return "Your {} trip, {}, is unbooked.".format(place, date_range(first, last))


def calendar_refused(text):
    """The line when a busy day on a booked trip is refused. text is booked_text's: "Kauai|2027-04-24|2027-04-27"."""
    place, first, last = text.split("|")
    return "You’ve booked your {} trip, {}. Skip the trip first, or skip that day’s outing.".format(
        place, date_range(first, last)
    )


# The line after a change


def today_times_line(note):
    """The line after Next's "Update today": the times today's outing now fits, and which limit holds when they differ.

    note is today_page.today_times_note's, without "leaving" on a day with no outing or no time left.
    """
    from bigbird.wording.values import clock

    if note.get("leaving") is None:
        return "Today’s update is saved."
    times = "{} to {}".format(clock(note["leaving"]), clock(note["home_by"]))
    if note.get("somewhere"):
        return "Today’s update is saved. The next stops fit until {}.".format(clock(note["home_by"]))
    if note.get("too_long"):
        return "Your times are saved, {}.".format(times)
    if note["home_by"] - note["leaving"] > datetime.timedelta(hours=note["most"] + 1e-6):
        return "Today’s outing now fits {}. It lasts at most {}, the longest outing Big Bird plans.".format(
            times, duration(note["most"])
        )
    return "Today’s outing now fits {}.".format(times)


def change_line(note, on_year=False, seconds=None):
    """What happened and where it shows, from the note a change comes back with (bigbird/website/changes.py).

    The change itself, then what else moved ("That week was planned again: its outing moved to Sun May 9."), then, with
    trips, that the year is planned again. Every page name in it is a link. seconds is how long the last plan took
    (year_plan.plan_seconds).
    """
    code = note.get("note")
    date = note.get("day")
    if code == "refused":
        return calendar_refused(note["trip"])
    if code == "stale":
        return stale_save_line()
    if code == "today_times":
        return today_times_line(note)
    if code == "rest_only":
        return (
            "{} is now a rest day on this trip. You’ll still sleep in {}. No outing is planned there that day.".format(
                day(date), note["place"]
            )
        )
    first = {
        "busy": "{} is now busy in your [calendar](calendar).",
        "free": "{} now has an extra outing in your [calendar](calendar): one more outing that week, on that day.",
        "usual": "{} follows your usual week again in your [calendar](calendar).",
        "skip": "The outing on {} is skipped. The day is still usual in your calendar.",
        "unskip": "The outing on {} is back.",
        "rest": "{} is now a rest day on this trip. Its flights and places are unchanged.",
        "unrest": "The outing on {} is back on this trip.",
        "done": "Your outing on {} is done.",
        "trip_replanned": "The rest of this trip is planned again with today’s update. Its flights and places are unchanged.",
        "trip_cleared": "Today’s update is cleared, and the rest of this trip is planned again without it.",
        "undone": "Your outing on {} is not done yet.",
        "planned_today": "An outing is planned today, {}. Today has an extra outing in your [calendar](calendar).",
        "not_done": "Your outing on {} counts as not done. The rest of this trip is planned again and may go back to its "
        "hotspots.",
    }
    if code == "hours":
        text = "The outing on {} is now {}.".format(day(date), duration(float(note["hours"])))
    elif code in ("calendar", "setup"):
        parts = []
        for key, word in [("busy", "busy"), ("free", "with an extra outing"), ("usual", "usual again")]:
            if int(note.get(key) or 0):
                parts.append("{} {}".format(plural(int(note[key]), "day", "days"), word))
        text = "In your [calendar](calendar): {}.".format(and_list(parts)) if parts else ""
        if code == "setup":
            # My Setup saved: every save comes back to My Setup. When the year is planned again, the replanning line is
            # the whole line, then the trip a busy day unbooked, if any.
            unbooked = (
                " ".join(calendar_unbooked(trip) for trip in note["unbooked"].split("~"))
                if note.get("unbooked")
                else ""
            )
            if note.get("year"):
                from bigbird.wording.parts import year_replanning_line

                return " ".join(part for part in [year_replanning_line(seconds, on_year), unbooked] if part)
            text = " ".join(part for part in ["Your setup is saved.", unbooked, text] if part)
            return text + ("" if on_year else " [Year](year) shows your plan.")
    elif code in ("booked", "unbooked"):
        when = "{} {}".format(note.get("trip"), date_range(date, note.get("last") or date))
        text = (
            "You’ve booked {}. Big Bird keeps its dates and places each time it plans your year again."
            if code == "booked"
            else "{} is no longer marked booked. A new plan may move it."
        ).format(when)
        if code == "unbooked":
            text = text[0].upper() + text[1:]
    elif code == "skip_trip":
        text = "You skipped {} {}. Big Bird plans those weeks at home.".format(
            note.get("trip"), date_range(date, note.get("last") or date)
        )
    elif code == "unskip_trip":
        text = "{} {} can be planned again.".format(note.get("trip"), date_range(date, note.get("last") or date))
    elif code in first:
        text = first[code].format(day(date))
        text = text[0].upper() + text[1:]
    else:
        return None
    if note.get("now") is not None and note.get("was") is not None:
        was = [d for d in note["was"].split(",") if d and d != "none"]
        now = [d for d in note["now"].split(",") if d and d != "none"]
        if code == "done":
            # the outing done is not one still to come, so only the week's other outings are compared
            was = [d for d in was if d != date]
            text += " " + (week_moved(was, now) if was or now else "No other outing is planned this week.")
        else:
            text += " " + week_moved(was, now)
    elif note.get("count") is not None:
        last = note.get("last") or date
        first_day = (datetime.date.fromisoformat(last) - datetime.timedelta(days=6)).isoformat()
        text += " That week, {}, now plans {}.".format(
            week_range({"first": max(first_day, date[:4] + "-01-01"), "last": last}),
            plural(int(note["count"]), "outing", "outings"),
        )
    if note.get("year"):
        from bigbird.wording.parts import year_replanning_line

        text = " ".join(part for part in [text, year_replanning_line(seconds, on_year)] if part)
    return text


def week_moved(was, now):
    """What else moved this week, from the home outings' days (ISO dates) before and after the change."""
    if was == now:
        if not now:
            return "This week still has no outing."
        return "Nothing else moved: this week’s {} still on {}.".format(
            "outing is" if len(now) == 1 else "outings are", and_list(day(d) for d in now)
        )
    if not now:
        return "This week has no other day at home for it, so it has no outing now."
    if len(now) == 1:
        return (
            "That week was planned again: its outing moved to {}.".format(day(now[0]))
            if len(was) == 1
            else "That week was planned again: its outing is on {}.".format(day(now[0]))
        )
    return "That week was planned again: its outings are on {}.".format(and_list(day(d) for d in now))


def stale_save_line():
    """The line when a save from a tab opened before the setup last changed is refused, with nothing saved."""
    return "This page is out of date: reload it to see your latest setup."
