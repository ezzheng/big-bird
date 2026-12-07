"""Today's words: Next on a home outing day (bigbird/website/today_page.py), the day level.

The outing or why there is none, where you are and what you have seen (the update form), the stops on and off the
route, and the day-of options with when you would be home.
"""

from bigbird.wording.values import DOT, clock, day, duration, hotspot_text, money, pct, plural, week_range


def today_map_caption(shows_where_you_are):
    """Today's map caption: one route, and the pin once the birder has said where they are."""
    pin = " Pin: where you are." if shows_where_you_are else ""
    return "Numbers are the stops in order. H is your home.{} Choose a stop to find it on the map.".format(pin)


def next_outing_day(weekly):
    """The next outing day after today as a sentence, or None when there is none this year."""
    later = sorted(outing["day"] for outing in weekly["outings"] if outing["day"] > weekly["date"])
    if len(later) > 0:
        return "Your next planned outing is {}.".format(day(later[0]))
    if weekly["rest_of_year"]:
        return "Your next planned outing is in the week of {}.".format(week_range(weekly["rest_of_year"][0]["week"]))
    return None


def no_outing_today():
    return "No outing planned today", "This week’s outings are on other days."


def no_time_left():
    return (
        "No time left today",
        "Your Be home by time is not after your Leaving at time. Choose a later Be home by to plan the rest of today.",
    )


def home_by_too_short():
    """The line when the outing ends after Be home by and no shorter one is worth it (today_page.fitted_to_clock)."""
    return "This outing gets you home after your Be home by time. No shorter outing is worth it today."


def plan_changed_note(hours, home_by):
    """Why today's stops are not the planned ones (warning rest_no_longer_fits), under "Next from" on Today's card.

    The planned outing is the one in this week's row on Year. "day‑of" uses a non-breaking hyphen (U+2011).
    """
    return (
        "The rest of your planned outing on [Year](week) would take {} from here, "
        "so you would be home after your chosen time ({}). "
        "This new plan aligns with your day\u2011of preferences as input on this page."
    ).format(duration(hours), clock(home_by))


def on_route(chance):
    """Whether an alert is on the route shown, with its chance today."""
    return "On this route, {}".format(pct(chance, False))


def not_on_route():
    return "Not on this route"


def update_heading():
    """The update form's title: a heading before there is an answer, the panel's summary after."""
    return "Update today"


def update_values(leaving, home_by, at_name, seen_count):
    """The line under a closed form's title, so the birder need not open it.

    "Leaving 11:15 am · Home by 7:15 pm · At Presidio · 3 species seen".
    """
    parts = [
        "Leaving {}".format(clock(leaving)),
        "Home by {}".format(clock(home_by)),
        "At {}".format(hotspot_text(at_name)) if at_name else "At {}".format(marked_place()),
    ]
    if seen_count > 0:
        parts.append("{} seen".format(plural(seen_count, "species", "species")))
    return DOT.join(parts)


def done_today_hint():
    """What "done earlier" does to the plan (screens.today.morning): a done stop is never an option."""
    return "Big Bird won’t send you back there today."


def seen_today_tip():  # seen today's i, as on a trip day: a species seen today is not a target
    return (
        "What happens to the birds I tick?",
        "They come off today’s targets, and join your year list in My Setup tomorrow. " "No need to add them again.",
    )


def at_hint():
    return "The hotspot you’re at, nearest first. A click on a hotspot’s dot on the map chooses it too."


def at_point_hint():
    """The hint for "Somewhere else". The functions below give its name and the travel line in the card's More."""
    return (
        "Click the map where you are, or type your latitude and longitude. Within 1 km of a hotspot, "
        "Big Bird plans from that hotspot."
    )


def marked_place():
    return "the place you marked"


def travel_estimated_label():
    return "Travel (estimated)"


def from_marked_place():
    return "From the place you marked, estimated from the distance."


def off_route_heading(count, some_on_route):
    """Alerts not on the route, folded under one line: "4 more not on this route", or "3 alerts, none on this route"."""
    if some_on_route:
        return "{} more not on this route".format(count)
    return "{}, none on this route".format(plural(count, "alert"))


def seen_first_heading(outing_today):
    return "Today’s targets" if outing_today else "This week’s targets"


def head_home_line(data):
    """Why the answer is "head home"."""
    if data["head_home_rate"] is not None:
        return "The best option adds {} new birds an hour, under the {} an hour that makes a stop worth it.".format(
            "{:.2f}".format(data["head_home_rate"]), data["head_home_below"]
        )
    return "No stop fits in the time left."


def birds_per_hour(rate):
    return "{:.1f} new birds".format(rate)


def extra_time(hours):
    return "{} more than going straight home".format(duration(hours))


def saved_for_line(saved_for):
    return "Your plan visits {} in the week of {}. Going today means that visit finds fewer new birds.".format(
        hotspot_text(saved_for["stop"]), week_range(saved_for["week"])
    )


def rest_of_plan_label():
    return "The rest of your planned outing"


def option_line(option, home_at):
    """An option's line: "Home at 3:40 pm · $12 more", and whether it is the rest of the planned outing."""
    parts = ["Home at {}".format(clock(home_at))]
    if option["added_money"] is not None:
        parts.append(
            "{} more".format(money(option["added_money"])) if option["added_money"] >= 0.5 else "No extra cost"
        )
    if option["rest_of_plan"]:
        parts.append(rest_of_plan_label())
    return DOT.join(parts)


def head_home_now_line(home_at):
    return "Home at {}{}No extra cost".format(clock(home_at), DOT)
