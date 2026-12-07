"""The trip page's words (/trip/N, bigbird/website/trip_page.py): one trip of the year plan, day by day, and its PDF
for the field. The rules are the ones in bigbird/wording/__init__.py.
"""

from bigbird.wording.values import DOT, and_list, day, duration, money, plural


def trip_line(number, places, modes):
    """Every place of the trip in order, each once, and how it travels.

    "Brownsville and South Padre Island, Hidalgo County, TX and Evansville, IN, by car and plane." The trip's page and
    its PDF are where the full list of places is shown.
    """
    seen = []
    for place in places:
        if place not in seen:
            seen.append(place)
    line = and_list(seen)
    if modes:
        line += ", by " + and_list(["plane" if mode == "plane" else "car" for mode in modes])
    return line + "."


def trip_starts(first, last, today):
    """When the trip starts, from today: "Today", "Tomorrow", "In 17 days", "Started Mon Dec 7", "Ended Thu Dec 10"."""
    if today < first:
        days = (first - today).days
        return "Tomorrow" if days == 1 else "In {}".format(plural(days, "day"))
    if today == first:
        return "Today"
    if today <= last:
        return "Started {}".format(day(first))
    return "Ended {}".format(day(last))


def trip_when(first, last, today, printed=False):
    """The trip page's "When" fact as (label, value), so the label never repeats the value.

    ("Starts", "In 17 days"), ("Under way", "Day 3 of 6") or ("Ended", "Thu Dec 10"). On the PDF a day counted from
    today would go stale, so it gives the day the sheet was made instead: ("Printed", "Fri Apr 23").
    """
    if printed:
        return "Printed", day(today)
    if today <= first:
        return "Starts", trip_starts(first, last, today)
    if today <= last:
        return "Under way", "Day {} of {}".format((today - first).days + 1, (last - first).days + 1)
    return "Ended", day(last)


def trip_nights(nights):
    if nights == 0:
        return "None, home the same night"
    return plural(nights, "night")


def trip_outings(count, hours, stops):
    """The trip's outings and the year plan's fixed trip day: "4 outings, each up to 10 h with up to 6 stops".

    "each" makes clear the hours are per outing, not for all of them together.
    """
    each = ", each" if count != 1 else ","  # "1 outing, up to 10 h"
    return "{}{} up to {} with up to {}".format(plural(count, "outing"), each, duration(hours), plural(stops, "stop"))


def travel_title(leg):
    """The title of a day of travel: "By plane to Brownsville and South Padre Island", "Home by car"."""
    mode = "plane" if leg["mode"] == "plane" else "car"
    if leg["to"] == "home":
        return "Home by {}".format(mode)
    return "By {} to {}".format(mode, leg["to"])


def travel_facts(legs):
    hours = sum(leg.get("hours") or 0.0 for leg in legs)
    cost = sum(leg.get("money") or 0.0 for leg in legs)
    parts = []
    if hours > 0:
        parts.append("{} door to door".format(duration(hours)))
    if cost > 0:
        parts.append(money(cost))
    return ", ".join(parts).capitalize() + "." if parts else ""


def flying_note(days):
    """The outings' hint that the days with a flight have no outing, or None when there are none."""
    if not days:
        return None
    return "You fly on {}, so {} no outing.".format(
        and_list([day(d) for d in days]), "that day has" if len(days) == 1 else "those days have"
    )


def outing_kicker(number):
    return "Outing {}".format(number)


def outing_new(new, number, since=1, replanned=False):
    """An outing's new birds: "About 57 new birds", then for later outings "beyond outing 1", "beyond outings 1 to 3".

    On a trip day the days from today are planned again and counted from today's outing (since, its number). They say so
    ("About 40 new birds beyond outing 2, planned again today"), so they are not read against the plan as made.
    """
    from bigbird.wording.values import about_birds

    text = about_birds(new)
    since = since or 1
    if number - since == 1:
        text += " beyond outing {}".format(since)
    elif number - since == 2:
        text += " beyond outings {} and {}".format(since, since + 1)
    elif number - since > 2:
        text += " beyond outings {} to {}".format(since, number - 1)
    return text + (", planned again today" if replanned else "")


def thin_stops_line(numbers, prefix=None):
    """The line under an outing's stops for those with few checklists that week (continental/screens.thin_stops).

    "Few checklists at stop 1.2 this week. The forecast leans on nearby places." prefix is the outing's number as the
    stops are numbered on the card (None: stops numbered 1, 2, …).
    """
    labels = ["{}.{}".format(prefix, number) if prefix else str(number) for number in numbers]
    which = "stop {}".format(labels[0]) if len(labels) == 1 else "stops {}".format(and_list(labels))
    return "Few checklists at {} this week. The forecast leans on nearby places.".format(which)


def more_targets(count):
    return "{} more at 15% or more.".format(plural(count, "species", "species"))


def trip_gone():
    return "This trip is not in your plan any more. The year plan changed since you opened it."


def trip_waiting():
    return "Your year plan is on its way. Reload in a minute."


def pdf_link():
    return "Download PDF for the field"


def trip_map_note(modes=("car",)):
    """The trip map's caption: what the pins and the two kinds of line are (flights dashed, drives solid)."""
    lines = {"plane": "Dashed lines: flights.", "car": "Solid lines: drives."}
    said = " ".join(lines[mode] for mode in ("plane", "car") if mode in modes)
    return (
        (
            "H is your home. 1, 2, … are where you sleep for each outing, and a pin marked 1 · 2 · 3 is one place you sleep "
            "for outings 1 to 3. {} Lines join the places in order, not the roads."
        )
        .format(said)
        .replace("  ", " ")
    )


def trip_day_map_note():
    """The caption of a trip day's map on Next: today's stops and where the birder sleeps."""
    return "Numbers are today’s stops in order. S is where you sleep. Choose a stop to find it on the map."


def trip_day_map_label():
    return "Map: where you sleep and today’s stops"


def sleep_pin_title(place):
    return "Where you sleep: {}".format(place)


def pdf_fallback():
    return "Big Bird could not make the file on this computer. Use your browser’s Print, then Save as PDF."


def back_to_year():
    return "‹ Year"


def continues_next_week(first_day_after):
    """The line when a trip shown whole in a week goes on past the week's last day."""
    return "Continues next week, {}".format(day(first_day_after))


def trip_year_line(now, was=None):
    """The year line under a trip day's outing card: species on the year list by Dec 31.

    now counts Today's update and this trip's rest days. was is the same number without them, or None when neither was
    made.
    """
    count = int(round(now))
    if was is None:
        return "With this plan, about {} species on your year list by Dec 31.".format(count)
    return "With your changes to this trip, about {} species on your year list by Dec 31 (was {}).".format(
        count, int(round(was))
    )


def trip_update_values(leaving, back_by, seen_count, done_count):
    """The summary of a trip day's "Update today": "3 species seen · 2 hotspots done".

    The times are left out: the form under it says them, and beside a shorter outing they read as the outing's own.
    """
    parts = []
    if seen_count > 0:
        parts.append("{} seen".format(plural(seen_count, "species", "species")))
    if done_count > 0:
        parts.append("{} done".format(plural(done_count, "hotspot")))
    return DOT.join(parts)


def back_by_hint(place, leaving=False):
    """The hint for Back by. leaving is true on the way home day, when the outing is before going home."""
    if leaving:
        return "Back by is when you need to be back in {}, in time to go home. Today’s outing fits between the two times.".format(
            place
        )
    return (
        "Back by is when you need to be back where you sleep, in {}. Today’s outing fits between the two times.".format(
            place
        )
    )


def today_done_update_hint():
    """The update form's hint once today's outing is ticked done, when no times are asked."""
    return "Today’s outing is done, so Big Bird plans only the days after today."


def trip_seen_tip():
    """Seen today's i on a trip day."""
    return (
        "What happens to the birds I tick?",
        "Big Bird plans the rest of this trip without them, and they join your year " "list tomorrow.",
    )


def trip_done_hint():
    return "Hotspots you have birded today. Today’s outing leaves them out, and so do the later days of this trip."


def flight_kicker():
    """A flight card's kicker. The card also has the airports (flight_route) and Find flights.

    It says find, not book: Big Bird knows the planner's estimate, not the day's fares and times.
    """
    return "Flight"


def drive_kicker():  # a drive of its own day, in the flight card's box
    return "Drive"


def flight_route(leg):
    def end(code, place):
        return code or ("Home" if place == "home" else place)

    return "{} → {}".format(end(leg.get("from_airport"), leg["from"]), end(leg.get("to_airport"), leg["to"]))


def find_flights():
    return "Find flights"


def trip_alerts_heading():
    """The heading of the alerts judged with this trip, on its page and its PDF.

    Each line comes from trip_alert_line ("Crimson-collared Grosbeak at <a trip hotspot>. Look for it on Tue May 4.").
    """
    return "Alerts on this trip"


def trip_alert_line(alert):
    from bigbird.wording.values import hotspot

    return "{} at {}. {}.".format(alert["species"], hotspot(alert["place"])[0], alert["verdict"])


def printed_done_line():
    """The line above an outing's card on the PDF once it is ticked Done."""
    return "Done. You ticked this outing done."
