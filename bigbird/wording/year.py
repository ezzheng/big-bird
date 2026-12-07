"""The Year page's words (/year, bigbird/website/year_page.py), the year level.

The year list by Dec 31, the year plan's status while the continental planner works in the background
(bigbird/website/year_plan.py), and each week's row: its dates, what it holds, its new birds, and its trips' blocks.
"""

import datetime

from bigbird.wording.values import (
    about,
    and_list,
    as_date,
    date_range,
    day,
    money,
    plural,
    row_birds,
    weekday,
)


def updated_at(made):
    """When the year plan was made: "Mon May 3, 8:12 am"."""
    moment = datetime.datetime.fromisoformat(made)
    return "{}, {}".format(day(moment.date().isoformat()), clock_time(moment))


def planned_before_trip(made):
    """Year's "Planned" while a trip is under way.

    The year plan is held while the birder is away (year_page.trip_under_way), and the trip's days are planned again
    each day on Next, so the header says the plan was made before this trip.
    """
    return "{}, before this trip".format(updated_at(made))


def clock_time(moment):
    hour = moment.hour % 12 or 12
    return "{}:{:02d} {}".format(hour, moment.minute, "am" if moment.hour < 12 else "pm")


def year_plan_status(status, has_plan, away=None, seconds=None):
    """The year plan's status line.

    Args:
        status: "running" while a plan is made, "too_long" when the time guard dropped it, or "trip_under_way" while
            away (the trip's row) is under way, when the plan stays as it is until the birder is home.
        seconds: the last plan's measured time (year_plan.plan_seconds); FIRST_PLAN_SECONDS when None.
    """
    if status == "trip_under_way":
        from bigbird.wording.next import trip_short_name

        return "You’re on your {} trip until {}. Big Bird plans the rest of your year again when you’re home.".format(
            trip_short_name([stay["hub"] for stay in away["stays"]]), day(away["last"])
        )
    if status == "too_long":
        return "This plan is taking too long. Big Bird kept your last plan."
    from bigbird.wording.parts import plan_time

    if seconds is None:
        from bigbird.website.year_plan import FIRST_PLAN_SECONDS

        seconds = FIRST_PLAN_SECONDS
    return "Planning your year. It takes about {} to work out, and the page updates by itself.".format(
        plan_time(seconds)
    )


def year_plan_first():
    """The line under the status while the first plan is made. Its time is in the status."""
    return "Your year plan with trips is on its way."


def trip_title(number):
    return "Trip {}".format(number)


def year_plan_note(away=None):
    """The note under Year's rows, with trips and with Home area only alike.

    On a trip (away is the trip under way) the plan waits until the birder is home. The year plan is made again whenever
    the setup or the date changes (year_plan.inputs_key holds the date). The home-area plan is made from the saved setup
    and today's date each time a page opens (common.plan_or_wait), so the sentence is true of it too.
    """
    if away is not None:
        return "Recalculated when you’re home."
    return "Recalculated when you edit your setup, and the first time you open Big Bird each day."


def money_planned(dollars):
    return "{} planned for the rest of the year.".format(money(dollars))


# Year's rows (bigbird/website/year_rows.py) are each their dates, what they are and their new birds. What a row is
# joins its parts with middle dots ("Home · 2 outings", "Kauai · fly · 6 days"), since the parts are one phrase.
MIDDLE_DOT = " · "


def year_row_dates(spans):
    """A row's dates, its spans of free days: "Apr 19–23", or "Apr 18–20, Apr 24" when a trip splits the week."""
    return ", ".join(date_range(first, last) for first, last in spans)


def year_row_what(row):
    if row["kind"] == "home":
        return MIDDLE_DOT.join(["Home", plural(row["count"], "outing") if row["count"] else "no outing"])
    from bigbird.wording.trip_names import trip_name

    how = {("car",): "drive", ("plane",): "fly"}.get(tuple(row["modes"]), "drive and fly")
    return MIDDLE_DOT.join([trip_name([stay["hub"] for stay in row["trip"]["stays"]]), how, plural(row["days"], "day")])


def year_past_heading(past):
    """The heading of the past trips, folded: "Earlier this year: 2 trips". Its More lists them."""
    return "Earlier this year: {}".format(plural(len(past), "trip"))


def year_past_row(entry):
    if entry["skipped"]:
        return "{}: not taken".format(trip_name_of(entry["places"]))
    return "{}{}{}".format(trip_name_of(entry["places"]), MIDDLE_DOT, "flew" if entry["how"] == "flew" else "drove")


def show_all(count):
    """The link to the rest of a long list, after its first few."""
    return "Show all {}".format(count)


def show_fewer():
    return "Show fewer"


def year_week_outing(number, count):
    """An outing's label in an opened home week."""
    return "Outing {}".format(number) if count > 1 else "Outing"


def year_week_none(reason=None):
    """Why a home week has no outing, from the reason the planner holds (year_rows.no_outing_reason)."""
    reasons = {
        "busy": "every day of it is busy in your [calendar](calendar)",
        "money": "the money left is spent on earlier outings by then",
        "saves": "Big Bird keeps the money for weeks where outings find more new birds",
        "nothing": "no outing near home finds enough new birds to be worth it",
    }
    if reason in reasons:
        return "No outing planned this week: {}.".format(reasons[reason])
    return "No outing planned this week."


def week_label(first, last):
    """A week's label (year_rows.week_rows): "Mon Jan 4 – Sun Jan 10", a spaced en dash between two whole dates."""
    return "{} {} {}".format(day(first), EN_DASH, day(last))


EN_DASH = "\u2013"


def year_weeks_line(today):
    """Why Year's weeks start on Jan 1's weekday, or None in a year whose Jan 1 is a Monday.

    The planner's weeks are 7 days from Jan 1 (situation.first_day_of_week), while My Setup's calendar runs Monday to
    Sunday. today is an ISO date or a date.
    """
    first = datetime.date(as_date(today).year, 1, 1)
    if first.weekday() == 0:
        return None
    return "The year’s weeks start on Jan 1, so in {} they run {} to {}.".format(
        first.year, first.strftime("%A"), (first + datetime.timedelta(days=6)).strftime("%A")
    )


def week_row_birds(number, items):
    """A week row's new birds: "About 7 new birds", or with a trip "About 152 new birds this week".

    A week with a trip says the number is the week's (its trip days and outings near home together), so it is not read
    as the trip's own number, which the trip's block and page give.
    """
    if not any(item["kind"] in ("trip", "outing") for item in items):
        return ""  # a week with no outing: its line below says why
    text = row_birds(number)
    return text + " this week" if any(item["kind"] == "trip" for item in items) else text


def week_what(items, short=False, done=0):
    """What a week holds: "Home · 2 outings, 1 done", "Eastern Sierra trip (3 of 5 days) · 1 outing near home".

    short is the phone's label: "Home", "No outing", or each trip's name. done counts this week's outings near home
    already done.
    """
    trips = [item for item in items if item["kind"] == "trip"]
    outings = [item for item in items if item["kind"] == "outing"]
    if not trips:
        if short:
            return "Home" if outings or done else "No outing"
        return MIDDLE_DOT.join(["Home", outings_done(len(outings), done) if outings or done else "no outing"])
    if short:  # each trip's name, so a week with the end of one trip and the start of the next names both
        return MIDDLE_DOT.join(dict.fromkeys(trip_whole_name(trip) for trip in trips))
    parts = [trip_in_week_short(trip) for trip in trips]
    if outings or done:
        parts.append(outings_done(len(outings), done, " near home"))
    return MIDDLE_DOT.join(parts)


def outings_done(planned, done, where=""):
    """A week's outings near home and those done among them: "1 outing", "1 outing done", "2 outings, 1 done"."""
    if not done:
        return plural(planned, "outing") + where
    if not planned:
        return plural(done, "outing") + where + " done"
    return "{}{}, {} done".format(plural(planned + done, "outing"), where, done)


def trip_in_week_short(item):
    """A trip's part of a week on a closed row: "Eastern Sierra trip (3 of 5 days)", or "Eastern Sierra trip (5 days)".

    The places and which days are inside the row, in the trip's box (trip_in_week).
    """
    here = item["to_day"] - item["from_day"] + 1
    if here == item["days"]:
        return "{} trip ({})".format(trip_whole_name(item), plural(item["days"], "day"))
    return "{} trip ({} of {} days)".format(trip_whole_name(item), here, item["days"])


def trip_in_week(item):
    """A trip's part of a week: the trip's name, its days, then the week's own regions.

    "Southern California trip, days 7–13 of 13: Los Angeles, Upper Texas Coast". The regions are left out when they are
    the name's own ("Brownsville trip, days 4–7 of 7"). A trip all in the week is "South Texas, 7 days".
    """
    name = trip_whole_name(item)
    if item["from_day"] == 1 and item["to_day"] == item["days"]:
        return "{}, {}".format(name, plural(item["days"], "day"))
    if item["from_day"] == item["to_day"]:
        part = "{} trip, day {} of {}".format(name, item["from_day"], item["days"])
    else:
        part = "{} trip, days {}{}{} of {}".format(name, item["from_day"], EN_DASH, item["to_day"], item["days"])
    here = trip_regions(item["places"])
    if here == trip_regions(trip_whole_places(item))[:2] or not here:
        return part
    return "{}: {}".format(part, ", ".join(here))


def trip_whole_places(item):
    """The whole trip's places (its stays' hubs), or the item's own when it carries no trip."""
    trip = item.get("trip")
    if trip and trip.get("stays"):
        return [stay["hub"] for stay in trip["stays"]]
    return item["places"]


def trip_whole_name(item):
    return trip_name_of(trip_whole_places(item))


def trip_regions(places):
    """Every region of the places, in order, none twice. A trip's name keeps at most two."""
    from bigbird.wording.trip_names import place_region

    return list(dict.fromkeys(place_region(place) for place in places))


def trip_block_kicker(item):
    return "Trip"


def booked_mark():
    """A booked trip's mark on Year's rows and trip blocks, shown after a check."""
    return "Booked"


def trip_block_heading(item):
    return trip_in_week(item)


def trip_block_dates(item):
    """The trip block's dates in this week, then the whole trip's and its places."""
    trip = item["trip"]
    whole = date_range(trip["first"], max([trip["last"]] + [d for leg in trip["legs"] for d in leg["dates"]]))
    here = date_range(item["first"], item["last"])
    if item["from_day"] == 1 and item["to_day"] == item["days"]:
        return "{}. {}.".format(whole, trip_block_places(trip))
    return "{} this week. The whole trip is {}: {}.".format(here, whole, trip_block_places(trip))


def trip_block_places(trip):
    """Every region of the whole trip; its name keeps only two."""
    return and_list(trip_regions([stay["hub"] for stay in trip["stays"]]))


def trip_name_of(places):
    """A trip's name, the same on every page (bigbird/wording/trip_names.py)."""
    from bigbird.wording.trip_names import trip_name

    return trip_name(places)


def trip_block_birds(item):
    """A trip block's new birds: the trip's own number, then how many of them the week's row counts.

    The trip's number is the one its page, its PDF and Next show. The row counts a bird once in the year, so a trip's
    bird that an earlier week may find counts there: "About 4 new birds on the trip. About 2 of them count in this
    week’s number: the others may be found earlier in the year." Part of a trip: "About 140 new birds on the whole trip.
    None of them count in this week’s number.".
    """
    whole = row_birds(item["trip"]["new"])
    here = item["new"]
    counted = (
        "None of them count"
        if here < 0.05
        else "Under 1 of them counts"
        if here < 0.95
        else "{} of them count{}".format(about(here), "s" if about(here).endswith(" 1") else "")
        if row_birds(here) != whole
        else "All of them count"
    )
    if row_birds(here) != whole and here > item["trip"]["new"]:
        # the week's count above the trip's own (on a trip under way the two come from different plans)
        return "{} on the {}trip. This week’s number counts {} on its days.".format(
            whole, "" if item["from_day"] == 1 and item["to_day"] == item["days"] else "whole ", row_birds(here, False)
        )
    if item["from_day"] == 1 and item["to_day"] == item["days"]:
        if row_birds(here) == whole:
            return whole
        return "{} on the trip. {} in this week’s number: the others may be found earlier in the year.".format(
            whole, counted
        )
    return "{} on the whole trip. {} in this week’s number.".format(whole, counted)


def open_the_trip():
    return "Open the trip \u2192"


def week_outing_kicker(number, count):
    return "Outing {}".format(number) if count > 1 else "Outing"


def week_map_label(first, last):
    return "Map of the outings of {}".format(week_label(first, last))


def week_map_caption(items):
    if any(item["kind"] == "trip" for item in items):
        return "H is your home. 1.1, 1.2, … are the stops of each outing near home. A, B, … are the trip’s places, in order."
    return "Home and each outing’s stops."


def show_rest_of_year():
    """The control that shows the later weeks of a long year (year_rows.first_weeks). Open, it says Show fewer."""
    return "Show the rest of the year"


def since_line(since, today=None):
    """What changed on its own since the birder last looked: "Since Tue: the Brownsville trip moved to May 8–14."

    A trip added says its dates with "for", so they are not read as another trip's. Past three changes it says how many
    more. Last looked at today, it says "Since earlier today". today is an ISO date or a date.
    """
    parts = []
    for change in since["changes"][:3]:
        place = trip_name_of(change["places"])  # the trip's name, as the rows name it
        if change["kind"] == "moved":
            parts.append("the {} trip moved to {}".format(place, date_range(change["first"], change["last"])))
        elif change["kind"] == "new":
            parts.append("a {} trip was added for {}".format(place, date_range(change["first"], change["last"])))
        else:
            parts.append("the {} trip was dropped".format(place))
    more = len(since["changes"]) - 3
    if more > 0:
        parts.append("{} more {} changed".format(more, "trip" if more == 1 else "trips"))
    if since.get("date") and today is not None and since["date"] == str(today):
        when = "earlier today"
    else:
        when = weekday(since["date"]) if since.get("date") else "your last visit"
    return "Since {}: {}.".format(when, and_list(parts))


def replanned_line(replanned):
    """The line for a plan made after the birder's own change: "Planned again with your changes at 8:12 am."

    replanned is {"made": ISO time, "busy": the busy days added (ISO), from today}.
    """
    moment = clock_time(datetime.datetime.fromisoformat(replanned["made"]))
    runs = []
    for text in sorted(replanned.get("busy") or []):
        if runs and datetime.date.fromisoformat(text) - datetime.date.fromisoformat(runs[-1][1]) == datetime.timedelta(
            days=1
        ):
            runs[-1][1] = text
        else:
            runs.append([text, text])
    if runs:
        days = and_list(date_range(first, last) if first != last else day(first) for first, last in runs)
        return "Planned again with your busy {}, {}, at {}.".format(
            "day" if len(replanned["busy"]) == 1 else "days", days, moment
        )
    return "Planned again with your changes at {}.".format(moment)


def suggestion_heading(suggestion):
    """The heading of a suggestion: a better plan the year found on its own, offered, never swapped in silently."""
    change = suggestion["changes"][0]
    place = trip_name_of(change["places"])
    if change["kind"] == "moved":
        return "Move the {} trip to {}".format(place, date_range(change["first"], change["last"]))
    if change["kind"] == "new":
        return "Add a {} trip, {}".format(place, date_range(change["first"], change["last"]))
    return "Drop the {} trip".format(place)


def suggestion_line(suggestion):
    others = len(suggestion["changes"]) - 1
    gain = (
        "About {:.0f} more new birds by Dec 31".format(suggestion["gain"])
        if suggestion["gain"] >= 1.5
        else "About 1 more new bird by Dec 31"
    )
    if others:
        return "{}, with {} more {}. Your other trips stay as they are.".format(
            gain, others, "change" if others == 1 else "changes"
        )
    return "{}. Your other trips stay as they are.".format(gain)


def use_new_plan():
    return "Use the new plan"


def keep_my_plan():
    return "Keep my plan"


def using_new_plan():
    return "You’re using the new plan."


def undo():
    return "Undo"


def trips_would_add(preview, home_only):
    """What trips would add, on a home-only birder's Year.

    "With trips, about 120 more new birds by Dec 31, for about $7,900. [Plan trips in My Setup](setup)." The trips
    plan's number counts the home area too, so the difference is what trips add.
    """
    more = preview["expected_by_dec31"] - home_only
    if more < 1 or preview.get("trips") == 0:  # a plan with no trip adds no bird by trips, whatever its own number says
        return "Trips would add few new birds this year with the money you have left."
    return "With trips, about {:.0f} more new birds by Dec 31, for about {}. [Plan trips in My Setup](setup).".format(
        more, money(preview["money_planned"])
    )


def trips_preview_working():
    """A status in trips_would_add's place while the preview is worked out, so the line does not pop in later."""
    return "Working out what trips would add…"


def no_trips_planned():
    """The line for a year plan with trips that holds none, since no trip beats the outings near home it replaces."""
    return (
        "No trips in your plan: with your money and trip choices, outings near home find more new birds than any trip "
        "would."
    )


def home_outside_line(names=None, coming=(), link=False):
    """The line for a home outside every supported area, the same on My Setup, Year and Next.

    It gives the real reason nothing is planned near home, in place of "no outing fits your hour limit", which would
    send the birder to the wrong setting. Trips stay off, and the line says so.

    Args:
        names: the areas' names; home_areas.area_names() when None.
        link: True on Year and Next, which link to My Setup.
    """
    from bigbird.wording.values import and_list

    if names is None:
        from bigbird.website.home_areas import area_names

        names = area_names()
    areas = and_list(names)
    text = (
        "Big Bird doesn’t plan near this home yet. Supported areas: {}. Trips stay off until your home is in one of "
        "them."
    ).format(areas)
    return text + (" [Change your home in My Setup](setup)." if link else "")


def home_outside_reason():
    return ("No outing near home", "Big Bird has no birding data near your home yet.")
