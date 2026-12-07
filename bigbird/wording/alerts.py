"""The Alerts page's words (/alerts, bigbird/website/alerts_page.py): the rare birds reported.

The list's headline and lines, the dismissed list, the reported and travel cells of a chase card, and the add or
change form. A home chase card's verdict is an outcome template (outcomes.py), shared with the terminal.
"""

from bigbird.wording.values import and_list, day, duration, hotspot_text, money, pct, week_range, weekday


def day_or_today(value, today):
    """A day, or "Today" when it is today (both ISO dates)."""
    return "Today" if value == today else day(value)


def alerts_headline(count, trip=False):
    if trip:  # one of them is near a trip that starts within the card's days (alerts_page.alert_scope "coming")
        return "alert near you or your trip" if count == 1 else "alerts near you or your trip"
    return "alert near you" if count == 1 else "alerts near you"


def near_coming_trip(alerts):
    """Whether any of these alerts is near the trip that starts soon."""
    return any((alert.get("trip") or {}).get("kind") == "coming" for alert in alerts)


def alerts_line(alerts):
    """The line under the alerts headline: how many are on this week's outings, and what to do."""
    trip = [alert for alert in alerts if (alert.get("trip") or {}).get("kind") == "coming"]
    if trip:
        home = [alert for alert in alerts if alert not in trip]
        return " ".join([coming_trip_line(trip)] + ([home_alerts_line(home)] if home else []))
    return home_alerts_line(alerts)


def coming_trip_line(alerts):
    """The line for the alerts near the trip that starts soon: whether its planned outings stop there."""
    on = [alert for alert in alerts if alert["trip"]["goes"]]
    if len(alerts) == 1:
        if on:
            return "Your trip’s outing on {} stops there.".format(day(on[0]["trip"]["day"]))
        return "Your trip’s outings do not go there. Choose it to see which day comes closest."
    if not on:
        return "Your trip’s outings go to none of the {} near it.".format(len(alerts))
    return "Your trip’s outings go to {} of the {} near it.".format(len(on), len(alerts))


def home_alerts_line(alerts):
    count = len(alerts)
    on = len([alert for alert in alerts if alert["on_this_weeks_outing"]])
    if on == 0:
        if count == 1:
            return "It is not on this week’s outings. Choose it to see if a chase is worth it."
        if count == 2:
            return "Neither is on this week’s outings. Choose one to see if a chase is worth it."
        return "None is on this week’s outings. Choose one to see if a chase is worth it."
    if on == count:
        return (
            "It is on this week’s outings."
            if count == 1
            else ("Both are on this week’s outings." if count == 2 else "All are on this week’s outings.")
        )
    return "{} {} on this week’s outings.".format(on, "is" if on == 1 else "are")


def trip_alert_lists(places):
    """What the add form's lists hold on a trip: the regions of the trip's places (hub names), not the home area."""
    from bigbird.wording.trip_names import place_region

    regions = list(dict.fromkeys(place_region(place) for place in places))
    return "On this trip, the species and hotspots of {}.".format(and_list(regions))


def coming_trip_alert_lists(places, first):
    """The add form's line the days before a trip, naming the trip's regions and first day."""
    from bigbird.wording.trip_names import place_region

    regions = list(dict.fromkeys(place_region(place) for place in places))
    return "Also the species and hotspots of {}, for your trip from {}.".format(and_list(regions), day(first))


def home_hotspots_heading():
    """The add form's heading for the home hotspots the days before a trip."""
    return "Near home"


def coming_trip_hotspots_heading(places):
    from bigbird.wording.next import trip_short_name

    return "Your {} trip".format(trip_short_name(places))


def no_alerts():
    """The empty list. It says the birder adds alerts, since "No alerts reported" would suggest Big Bird checks."""
    return "No alerts added", (
        "Big Bird does not fetch reports. When you hear of a rare bird, add it here and the plan will weigh " "a chase."
    )


def alerts_list_note():
    """The list's order.

    bigbird/screens/week.py puts the birds on this week's outings first and keeps the rest in the order they were added
    (alerts_page.change_alerts appends a new or restored alert).
    """
    return "Birds on this week’s outings first, then the rest in the order you added them."


def dismissed_line(species):
    """The line after a dismissal. Dismissed alerts stay in a list the plan never sees, until restored or deleted."""
    return "Dismissed {}. It is under Dismissed alerts, where you can restore or delete it.".format(species)


def deleted_line(species):
    return "Deleted {}.".format(species)


def dismissed_heading(count):
    return "Dismissed alerts ({})".format(count)


def dismissed_note():
    return "The plan ignores these. Restore one to plan with it again."


def alert_saved_line():
    return "Saved. The plan now weighs this bird."


def on_list_line():
    return "Already on your year list, so Big Bird does not plan for it."


def reported_cell(alert, today):
    """The reported cell of the alerts list, the last report: "Today", "Sun Nov 9"."""
    return day_or_today(alert["last_reported"], today)


def reported_span(card):
    """When a rare bird was reported, on its card: "Today only", "Only Sun Nov 9", "Sun Nov 2 to today"."""
    first, last, today = card["first_reported"], card["last_reported"], card["today"]
    if first == last:
        return "Today only" if last == today else "Only {}".format(day(last))
    return "{} to {}".format(day(first), "today" if last == today else day(last))


def near_line(near):
    """A report away from a hotspot: the hotspot within 1 km it is planned with."""
    return "Near {} (the hotspot we plan with)".format(hotspot_text(near))


def travel_label(travel):
    return "This week’s outing" if travel["planned"] else "Outing to chase it"


def chase_travel_line(travel):
    text = "{} door to door".format(duration(travel["hours"]))
    if travel["money"] is not None:
        text += ", {}".format(money(travel["money"]))
    text += ". {} each way by {}".format(duration(travel["one_way_hours"]), travel["mode"])
    if travel["estimated"]:
        text += " (estimated)"
    return text + "."


def week_later(chance):
    return "Chance {}".format(pct(chance, False))


def place_default():
    return "Reported place"


def point_hint():
    return (
        "Click the map where the bird was, or type its latitude and longitude. Within 1 km of a hotspot, "
        "it is planned with that hotspot."
    )


def add_alert_values():
    """What the add form is for."""
    return "A rare bird you heard about that is not listed here"


def change_this_alert():
    """The chase card's controls each name what they act on, never a bare "Change"."""
    return "Change this alert"


def dismiss_this_alert():
    return "Dismiss this alert"


def change_alert_heading(species):
    """The alert form's title when it changes one: "Change Least Bittern"."""
    return "Change {}".format(species)


def trip_alerts_headline(count):
    """The headline of alerts scoped to a trip.

    On a trip the page leads with the alerts near the trip, at home with those near home, and the rest are counted under
    one link. The hero names the scope, since a scope the birder did not choose goes unnoticed otherwise.
    """
    return "alert near this trip" if count == 1 else "alerts near this trip"


def no_alerts_near(on_trip):
    if on_trip:
        return (
            "No alerts near this trip",
            "When you hear of a rare bird near this trip, add it here to see which day of the trip comes closest.",
        )
    return "No alerts near you", "When you hear of a rare bird near home, add it here and the plan will weigh a chase."


def trip_alerts_line(alerts):
    """The line under "N alerts near this trip": how many this trip's outings already go to (a stop within 1 km)."""
    count = len(alerts)
    on = len([alert for alert in alerts if (alert.get("trip") or {}).get("goes")])
    if on == 0:
        if count == 1:
            return "This trip’s outings do not go there. Choose it to see which day comes closest."
        return "This trip’s outings go to none of them. Choose one to see which day comes closest."
    if on == count:
        return "This trip’s outing goes there." if count == 1 else "This trip’s outings go to all of them."
    return "This trip’s outings go to {} of them.".format(on)


def rest_heading(count, on_trip):
    """The fold with the rest: "4 more elsewhere in the ABA Area" on a trip, "4 more in the ABA Area" at home."""
    return "{} more {}in the ABA Area".format(count, "elsewhere " if on_trip else "")


def trip_list_note():
    """The list's order on a trip (alerts_page.alert_scope)."""
    return "Birds on this trip’s outings first, then the rest in the order you added them."


def alert_trip_cell(trip):
    """The "In your plan" cell of a row in a trip's area.

    "This trip, Tue" when an outing of the trip under way goes there, "Near this trip", or "Your Portal trip, May 13–19"
    when a later trip goes to its area. Trips are named as Next and the trip page name them, never numbered.
    """
    from bigbird.wording.next import trip_short_name

    if trip["kind"] == "this":
        if trip["goes"]:
            return "This trip, {}".format(weekday(trip["day"]))
        return "No outing left near it" if trip.get("left") is False else "Near this trip"
    if trip["kind"] == "coming":
        return "Your trip, {}".format(weekday(trip["day"])) if trip["goes"] else "Near your trip"
    return "Your {} trip, {}".format(
        trip_short_name(trip.get("places") or []), week_range({"first": trip["first"], "last": trip["last"]})
    )


def saved_elsewhere_line(count, on_trip):
    """Where an alert saved outside the scope went, so it never seems to vanish."""
    if on_trip:
        return "Saved. It is not near this trip, so it is under {} more elsewhere.".format(count)
    return "Saved. It is not near you, so it is under {} more in the ABA Area.".format(count)


def trip_chase_verdict(trip):
    """The chase card's verdict for an alert near the trip under way, as (headline, line).

    The verdict comes from the trip's own outings, since the regional card plans from home. The rest of the trip is
    planned again with the alerts (trip_day.trip_alerts), so the verdict is that plan's: the day it goes for the bird,
    or that it weighed the bird and its days find more elsewhere.

    Args:
        trip: {"day", "goes", "km", "chance", "weighed", "left", "planned", "rest_near", "kind"}, or {"day": None}.
    """
    if trip.get("kind") == "coming":
        return coming_trip_verdict(trip)
    rest = trip.get("rest_near")
    rest_line = (
        ""
        if not rest
        else (
            " {} is a rest day where you sleep {} from it, so you could go for it yourself that day.".format(
                day(rest["day"]), kilometres(rest["km"])
            )
        )
    )
    if trip["day"] is None:
        return "Skip it on this trip", "No outing of this trip is left to reach it.{}".format(rest_line)
    chance = "" if trip.get("chance") is None else " Chance {} that day.".format(pct(trip["chance"], False))
    closest = "The closest is the outing on {}, its nearest stop {} away.".format(
        day(trip["day"]), kilometres(trip["km"] or 0)
    )
    # no outing left near it: saying the trip's days find more elsewhere would mislead for a bird far from every outing
    if not trip.get("planned") and not trip["goes"] and trip.get("left") is False:
        return "No outing left near it", "This trip has no outing left near where it was seen.{}".format(rest_line)
    if trip.get("planned"):
        return (
            "Look for it on {}".format(day(trip["planned"])),
            "Big Bird planned the rest of this trip with this bird, and the outing that day goes for it.{}".format(
                chance
            ),
        )
    if trip["goes"]:
        return "Go on {}".format(day(trip["day"])), "This trip’s outing that day stops there.{}".format(chance)
    if trip.get("weighed"):
        return (
            "Not in this trip’s plan",
            "Big Bird weighed it when it planned the rest of this trip, and going for it finds fewer new birds than "
            "this trip’s days do elsewhere. {}".format(closest),
        )
    # an alert the trip's days cannot weigh (no point, at a home-area hotspot): say what the card knows, and that it
    # cannot judge a detour
    return (
        "Not on this trip’s outings",
        "{} Big Bird cannot weigh a detour for this alert, so it cannot say whether one is worth it.{}".format(
            closest, chance
        ),
    )


def coming_trip_verdict(trip):
    """The chase card's verdict for an alert near a trip that starts within the card's days.

    The trip's planned outings judge it. Its days are planned again with the alerts only once it is under way
    (trip_day.trip_alerts), and the card says so rather than weigh a detour it has not planned.
    """
    chance = "" if trip.get("chance") is None else " Chance {} that day.".format(pct(trip["chance"], False))
    if trip["day"] is None:
        return "Not on your trip’s outings", "No outing of your trip is planned near it."
    if trip["goes"]:
        return "Look for it on {}".format(day(trip["day"])), "Your trip’s outing that day stops there.{}".format(chance)
    return (
        "Not on your trip’s outings",
        "The closest is the outing on {}, its nearest stop {} away. Big Bird weighs it against your trip’s days once the "
        "trip begins.{}".format(day(trip["day"]), kilometres(trip["km"] or 0), chance),
    )


def kilometres(km):
    return "{} km".format(int(round(km)) if km >= 1 else 1)


def trip_fact(trip):
    """The trip in the hero: its dates and its places in order.

    "May 1–7: Brownsville and South Padre Island, then Hidalgo County, TX". Places are joined with "then", since a
    place's own name can hold commas and "and".
    """
    return "{}: {}".format(week_range({"first": trip["first"], "last": trip["last"]}), ", then ".join(trip["places"]))
