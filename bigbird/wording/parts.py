"""The website's words shared by several pages.

Form values, the pickers, the season strip, an outing card's travel and data lines (templates/parts.html), the map,
the unsaved-changes guard, form errors, the i explanations, and the waiting pages (planning, a new home's road times,
a problem).
"""

from bigbird.wording.values import DOT, about_birds, duration, money, pct, sentence


def plain_number(number):
    """A number for a form field: 30.0 -> "30", 12.5 -> "12.50", None -> ""."""
    if number is None:
        return ""
    number = float(number)
    if number != number or abs(number) == float("inf"):  # "nan" and "inf" are not dollars
        return ""
    if number == int(number):
        return str(int(number))
    return "{:.2f}".format(number)


def km(distance):
    """A straight-line distance for a picker: "Under 1 km", "12 km"."""
    return "Under 1 km" if distance < 0.5 else "{:.0f} km".format(distance)


def hours_options(choices):
    """Hours for a select: [(8.0, "8 h"), (8.5, "8 h 30 min"), ...]."""
    return [(hours, duration(hours)) for hours in choices]


def filter_hint(source):
    """The filter box's hint."""
    return "Filter by name or 4-letter code" if source in ("species", "year_list") else "Filter by any part of the name"


def no_match(source):
    """The line when a picker's filter matches nothing. The page fills in "{query}", and suggestions follow."""
    noun = "species" if source in ("species", "year_list") else "hotspot"
    return "No {} matches “{{query}}”.".format(noun)


def did_you_mean():
    return "Did you mean"


def strip_label(chance):
    """The season strip for a screen reader."""
    return "Chance by week, January to December: {} this week".format(pct(chance, False))


def no_targets():
    """The line for an outing without a target at 15% or more."""
    return "No target at 15% or more."


def travel_line(outing):
    """The travel fact of an outing: "1 h 40 min by car, 1 h 30 min at each stop"."""
    return "{} by {}, {} at each stop".format(
        duration(outing["driving_hours"]), outing["travel_mode"], duration(outing["hours_per_stop"])
    )


def travel_label_of(outing):
    """The travel label in an outing's More: "Travel (estimated)" when a leg has no road time, else "Travel".

    An estimated leg is 1.3 times the straight line. It is a label, not a caution, since there is nothing to act on.
    """
    return "Travel (estimated)" if outing["estimated"] else "Travel"


def checklists_label():
    return "eBird checklists at each stop"


def checklists_line(stops):
    """The checklists of each stop in the 3-week window, in stop order: "130 · 477 · 160"."""
    return DOT.join("{:.0f}".format(stop["checklists"]) for stop in stops)


def data_note(stops):
    """A note on the stops with little data, or None when every stop has good data."""
    notes = []
    for number, stop in enumerate(stops):
        if stop["label"] == "FAIR":
            notes.append("Stop {} has fair data.".format(number + 1))
        elif stop["label"] == "THIN":
            notes.append("Stop {} has thin data, so its chances lean on the region’s.".format(number + 1))
        elif stop["label"] == "NONE":
            notes.append("Stop {} is an alert’s place, with no checklists of its own.".format(number + 1))
    return " ".join(notes) if notes else None


def map_offline():
    """The map's reserved box without a map."""
    return "Map unavailable offline."


def google_maps_link():
    """The link that opens an outing's round trip in Google Maps."""
    return "Open in Google Maps"


def no_alerts_side():
    return "No alerts added this week."


def add_alert():
    return "Add an alert"


def today_updated_note():
    """This week's card for today once today has been updated on Next. The two pages show different plans on purpose."""
    return "You updated the plan shown below on [Next](today). This plan may be out of date."


def change_in_setup():
    """The strip at the top of this week: where its settings come from."""
    return "Change in My Setup"


def money_fact(money_left):
    """The year's money, on Year's header and My Setup alike: "$8,000 for the year", "No limit for the year".

    What the booked trips cost is part of what the plan costs (plan_money_fact).
    """
    return "No limit for the year" if money_left is None else "{} for the year".format(money(money_left))


def booked_sentence(booked):
    """How much of the plan's cost is booked, after the plan's total: " You’ve booked $6,892 of it so far."

    booked is what the booked trips cost (the trip pages' own numbers), or None with none booked.
    """
    return " You’ve booked {} of it so far.".format(money(booked)) if booked else ""


def plan_money_fact(planned, booked=None):  # Year's "Plan costs"
    return money(planned) + booked_sentence(booked)


def plan_money_sentence(planned, booked=None):
    return "This plan spends about {} in all.".format(money(planned)) + booked_sentence(booked)


def unsaved_changes():
    """The unsaved-changes bar."""
    return "Unsaved changes"


def discard():
    return "Discard"


# Every control names what it acts on: a bare "Save", "Add" or "Import" leaves the reader to work out which form, list
# or file it means.
def save_changes():  # the unsaved-changes bar: the page's changes
    return "Save changes"


def save_setup():  # My Setup's own button
    return "Save my setup"


def add_alert_button():
    return "Add this alert"


def save_alert_button():  # an alert being changed
    return "Save this alert"


def import_file_button():  # My Setup's Import from eBird
    return "Import this file"


def todays_outing_on_next():
    """Year's link for today's outing to Next, where today is planned again from where the birder is."""
    return "Today’s outing on Next"


def below_targets_line(expected):
    """The last line of an outing card's More: what the species under 15% add."""
    return "Every other species is under 15%. Together they add {}.".format(about_birds(expected, start=False))


def on_list_tag():
    """The alert form picker's tag for a species already on the year list, whose alert is not planned."""
    return "On your list"


def form_error(error):
    """A one-line form error, from a code or {"code", ...}."""
    if isinstance(error, dict):
        code = error["code"]
    else:
        code = error
    messages = {
        "choose": "Choose one.",
        "home": "Choose your home on the map, or type its latitude and longitude.",
        "money": "Type the dollars left, like 120, or choose No limit.",
        "past_day": "A day that has passed cannot be an outing day.",
        "keep_no_day": "A kept trip needs one outing day at least. Tick a day, or untick Keep this trip.",
        "alert_species": "Choose the species.",
        "alert_point": "Click the map where the bird was, or type its latitude and longitude.",
        "alert_hotspot": "Choose the hotspot.",
        "at_point": "Not updated. Click the map where you are, or type your latitude and longitude.",
        "alert_dates": "The last report cannot be before the first.",
        "alert_missed": "A day you missed it must be after the last report.",
        "trip_regions": "Pick at least one state or province, or choose All of the ABA Area.",
        "trip_modes": "Choose Drive, Fly or both.",
        "trip_lengths": "The shortest trip can’t be longer than the longest.",
    }
    if code == "not_saved":
        return "Not saved. {}".format(sentence(error["message"]))
    return messages[code]


def info(key):
    """An i button as (its name for a screen reader, the explanation shown on hover or tap)."""
    texts = {
        "hotspot": (
            "What is a hotspot?",
            "A hotspot is a public birding place on eBird. Birders share their checklists from it, and "
            "Big Bird uses those checklists to estimate which birds you’re likely to see there.",
        ),
        "home_area": (
            "What is my home area?",
            "Anywhere you can bird and be back home the same night, within your hours per outing. Big Bird "
            "plans these outings from your home, with no hotel.",
        ),
        "trips": (
            "What do trips add?",
            "Trips are nights at a hotel, by car or plane. Big Bird adds travel, hotel and food to your money "
            "and plans each day’s outing from where you stay.",
        ),
        # beside the home; the text is areas_info
        "home_areas": ("Which home areas does Big Bird support?", ""),
        "where_you_bird": (
            "What is the difference?",
            "Home area: anywhere you can bird and be back home the same night, within your hours per "
            "outing, with no hotel. Trips add nights away by car or plane: Big Bird adds travel, hotel and "
            "food to your money and plans each day’s outing from where you stay.",
        ),
        # My Setup's "Getting there": what each way of travel means
        "getting_there": (
            "What do Drive and Fly mean?",
            "Drive: trips by car from home. Fly: trips by plane, with a rental car there. Big Bird plans "
            "only the ways you tick, and with both it takes the cheaper or quicker way for each trip.",
        ),
        "fixed_day": (
            "Does the year plan use these?",
            "Not when it places trips. It assumes 10 h outings of up to 6 stops, since changing that "
            "rebuilds Big Bird’s tables, about 30 minutes. Your hours still plan every outing at home.",
        ),
        # 8 simulated years per profile from a Bay Area home, receding horizon: the Jan 1 forecast was 614.5 against
        # 579.5 found, and 425.4 against 397.1. The number combines the home weeks (the birder's own hours and stops)
        # with the trips' fixed day (year_plan.TRIP_OUTING_HOURS, TRIP_STOPS).
        "year_total_trips": (
            "How sure is this?",
            "It is Big Bird’s best single guess, made with trip days of up to 10 h and 6 stops, and "
            "outings near home with the hours and stops in your setup. In 8 "
            "simulated years, the Jan 1 guess was about 35 species too high for a birder flying and "
            "driving on $30,000, and about 28 too high for a weekend birder on $8,000. Those years "
            "were planned before Big Bird lowered its chances at rarely birded spots, as it now does. On real 2025 "
            "checklists, trips planned this way found about 97% of what the forecast said.",
        ),
        # a trip outing's stop with fewer than 5 checklists of its own that week (continental/screens.thin_stops). In
        # the replay on real 2025 checklists the tables expected 1.13 times what birders found at such stops, against
        # 0.97 to 1.00 at well-birded stops.
        "thin_stops": (
            "Why does this matter?",
            "Birders have sent few eBird checklists from this place in this week of the year, so Big Bird "
            "estimates its birds from other weeks and nearby places. On real 2025 checklists, places like "
            "this found about 12% fewer birds than estimated.",
        ),
        "year_total": (
            "How sure is this?",
            "It is Big Bird’s best single guess. When we replayed its plans on real 2025 checklists, "
            "its outings found 13 to 34% fewer new birds than it expected, so expect fewer.",
        ),
        # My Setup's trip limits: what they count
        "longest_trip": (
            "How is a trip counted?",
            "Home to home, counting the days you leave and come back: a 10-day trip leaves on day 1 and is "
            "home on day 10.",
        ),
        "shortest_trip": (
            "Does a day’s drive count?",
            "A day’s drive with no night away is not a trip, so it is never ruled out.",
        ),
        "max_trips": (
            "Which trips count?",
            "The trips from today to Dec 31, and those you have already taken this year.",
        ),
        # My Setup's defaults: a usual week
        "default_outings": (
            "What is a usual week?",
            "The outings a week Big Bird plans when your calendar says nothing else. At most 3 a week: "
            "Big Bird’s numbers held on real 2025 eBird checklists for up to 3 outings a week, "
            "and a 4th found about 12% fewer of the birds still missing than expected.",
        ),
        # My Setup's calendar: the three marks in the buttons' order, one line each
        "availability": (
            "What do Busy, Extra outing and As usual mean?",
            "Busy: no outing and no trip that day.\nExtra outing: Big Bird plans one more outing that week, "
            "on that day.\nAs usual: the day follows your default outings a week.",
        ),
        # the profile's outing_hours_limit, the longest outing from home (bigbird/outings.py builds every outing within
        # it). Next's two times change today's outing only, and trip days have their own fixed day.
        "default_hours": (
            "What does this limit?",
            "The longest any outing from home may take, unless you change that outing on its card.",
        ),
        "two_outings": (
            "Why at most 3?",
            "We checked Big Bird’s numbers against birders’ real eBird checklists from 2025, and they held "
            "for up to 3 outings a week. A 4th outing found about 12% fewer of the birds still missing "
            "than Big Bird expects.",
        ),
        "trip_pdf": (
            "Why a PDF?",
            "Your phone can reach Big Bird only on your home Wi-Fi, so this saves the trip’s plan to read "
            "anywhere, even with no signal. Download it again if the trip changes.",
        ),
        "estimated": (
            "Why is this estimated?",
            "No saved road time for a leg, so this is 1.3 times the straight-line distance at your usual speed.",
        ),
    }
    if key == "home_areas":
        return texts[key][0], areas_info()
    if key == "estimated_waiting":
        name, reason = texts["estimated"]
        return name, reason + " " + road_times_waiting()
    return texts[key]


def plan_time(seconds=None):
    """How long a year plan takes to work out: "20 seconds", "a minute", "2 minutes".

    Every page gives this one figure, from the last plan's measured time (year_plan.plan_seconds), or the measured
    default (year_plan.PLAN_SECONDS) when seconds is None.
    """
    if seconds is None:
        from bigbird.website.year_plan import PLAN_SECONDS

        seconds = PLAN_SECONDS
    if seconds < 50:
        return "{} seconds".format(max(5, int(round(seconds / 5.0)) * 5))
    if seconds < 90:
        return "a minute"
    return "{} minutes".format(int(round(seconds / 60.0)))


def year_replanning_line(seconds=None, on_year=False):
    """The line after a change that plans the year again, with Year as a link. On Year itself it needs no link."""
    if on_year:
        return "Your year is being planned again. It takes about {} to work out.".format(plan_time(seconds))
    return "Open [Year](year) for the updated plan. It takes about {} to work out.".format(plan_time(seconds))


def setup_first():
    return "Set up Big Bird first", "Home, travel and your year list. About 3 minutes."


def planning_line():
    """The line while the week's outings are worked out (planning.html), which takes a few seconds."""
    return "Big Bird is working out your outings. This page updates by itself."


def areas_info():
    """The i beside Home: the supported areas (bigbird/website/home_areas.py), and where drive times are estimates.

    Only the Bay Area has its own tables and real road times. The other areas plan from the year model's hub tables,
    with drive times estimated from the distance.
    """
    from bigbird.website.home_areas import area_names
    from bigbird.wording.values import and_list

    text = "Big Bird supports these home areas: {}.".format(and_list(area_names()))
    if len(area_names()) > 1:
        text += " Outside the Bay Area, drive times are estimates and rougher."
    return text + " More home areas are in development."


def road_times_waiting():  # the second sentence of info("estimated_waiting")
    return "Road times for your home are on the way, and this page refreshes when they arrive."


def road_times_failed():
    return "Road times for your home could not be fetched, so this plan uses the estimate."


def planning_card():
    return "Planning…"


def planning_link():
    return "Not loading? Plan now"


def problem_heading():
    return "Big Bird cannot plan with your setup"
