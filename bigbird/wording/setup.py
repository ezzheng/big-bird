"""My Setup's words (/setup, bigbird/website/setup_page.py): what lasts all year.

The intro, each section's purpose, "Home area only" or "Home area and trips" with the regions trips may go to, the
home's location messages, the hints for outings, hours and costs, and the eBird import's messages.
"""

from bigbird.wording.parts import save_setup
from bigbird.wording.values import and_list, duration, money, plural, typed


def setup_intro(first_run):
    """My Setup's opening line, before the first save only. Once saved, the sections say what they hold."""
    return "Your home, travel, money and year list. About 3 minutes." if first_run else None


def demo_loaded():
    return "The demo birder is filled in. Nothing is saved until you press Save."


def not_saved(count):
    return "Not saved. {} a fix, marked below.".format(plural(count, "field needs", "fields need"))


def section_purpose(key):
    purposes = {
        "home": "Where every outing starts and ends.",
        "outings": "Your outings from home: how many a usual week has, how long, and how you get around.",
        "money": "For gas and tolls. The plan spends it where it finds the most new birds.",
        "year_list": "The birds you have seen this year. Tick them as you would in eBird.",
        "where": "Your home area, or your home area and trips away.",
    }
    if key == "money_trips":
        return "For gas, flights, rental cars, hotels and food. The plan spends it where it finds the most new birds."
    return purposes[key]


# The names of the states and provinces trips may go to, under Where you bird
REGION_NAMES = {
    "CA-AB": "Alberta",
    "CA-BC": "British Columbia",
    "CA-MB": "Manitoba",
    "CA-NB": "New Brunswick",
    "CA-NL": "Newfoundland and Labrador",
    "CA-NS": "Nova Scotia",
    "CA-ON": "Ontario",
    "CA-QC": "Quebec",
    "CA-SK": "Saskatchewan",
    "CA-YT": "Yukon",
    "PM": "Saint Pierre and Miquelon",
    "US-AK": "Alaska",
    "US-AL": "Alabama",
    "US-AR": "Arkansas",
    "US-AZ": "Arizona",
    "US-CA": "California",
    "US-CO": "Colorado",
    "US-CT": "Connecticut",
    "US-DC": "District of Columbia",
    "US-DE": "Delaware",
    "US-FL": "Florida",
    "US-GA": "Georgia",
    "US-HI": "Hawaii",
    "US-IA": "Iowa",
    "US-ID": "Idaho",
    "US-IL": "Illinois",
    "US-IN": "Indiana",
    "US-KS": "Kansas",
    "US-KY": "Kentucky",
    "US-LA": "Louisiana",
    "US-MA": "Massachusetts",
    "US-MD": "Maryland",
    "US-ME": "Maine",
    "US-MI": "Michigan",
    "US-MN": "Minnesota",
    "US-MO": "Missouri",
    "US-MS": "Mississippi",
    "US-MT": "Montana",
    "US-NC": "North Carolina",
    "US-ND": "North Dakota",
    "US-NE": "Nebraska",
    "US-NH": "New Hampshire",
    "US-NJ": "New Jersey",
    "US-NM": "New Mexico",
    "US-NV": "Nevada",
    "US-NY": "New York",
    "US-OH": "Ohio",
    "US-OK": "Oklahoma",
    "US-OR": "Oregon",
    "US-PA": "Pennsylvania",
    "US-RI": "Rhode Island",
    "US-SC": "South Carolina",
    "US-SD": "South Dakota",
    "US-TN": "Tennessee",
    "US-TX": "Texas",
    "US-UT": "Utah",
    "US-VA": "Virginia",
    "US-VT": "Vermont",
    "US-WA": "Washington",
    "US-WI": "Wisconsin",
    "US-WY": "Wyoming",
}


def region_name(code):
    return REGION_NAMES.get(code, code)


def where_hint(seconds=None):
    from bigbird.wording.parts import plan_time

    return "Changing this plans your year again. With trips, that takes about {}.".format(plan_time(seconds))


def trips_later(reason):
    """Why trips are not offered, beside the greyed-out choice.

    reason is "outside" (the home is outside every supported area) or "no_model" (no year model on this computer).
    """
    if reason == "outside":
        return (
            "Trips start from a home in a supported home area, listed in the i beside Home. Move your home into one and "
            "save, and trips can be chosen."
        )
    return "Trips need Big Bird’s year model, which is not on this computer."


def trips_from_any_area():
    """The line beside "Home area and trips" before any home is set."""
    return "Trips start from a home in any supported home area, listed in the i beside Home."


def trip_length_options(choices):
    """The trip length choices, "No limit" first."""
    return [("", "No limit")] + [(n, plural(n, "day", "days")) for n in choices]


def trips_options(choices):
    return [("", "No limit")] + [(n, plural(n, "trip", "trips")) for n in choices]


def home_area_line(inside, nearest, km=None, hours=None, coming=None, estimated=False):
    """The line under the home.

    Inside a supported area, it names the area, and says when its drive times are estimated. Outside every one, it says
    what Big Bird can't do from this home (year.home_outside_line); the areas themselves are in the i beside Home.
    """
    if inside:
        return "Your home is in {}.".format(nearest) + (
            " Drive times there are estimated from the distance." if estimated else ""
        )
    from bigbird.wording.year import home_outside_line

    return home_outside_line()


def trip_day_line(hours, stops):
    """The year plan's fixed trip day, not the outing settings: "Trip days: up to 10 h, up to 6 stops"."""
    return "Trip days: up to {}, up to {}".format(duration(hours), plural(stops, "stop"))


def trip_day_hint():
    return "Each day on a trip is planned this way. Your outings from home follow the settings below."


def trips_planned(planned):
    """The plan's own number of trips, under "Trips in the year, at most". What the limit counts is in its i."""
    return "Your plan has {}.".format(plural(planned, "trip", "trips"))


def money_label(where):
    # booked trips count against this money, and the name says so, the same on My Setup and Year
    return (
        "Money for the rest of the year, booked trips included"
        if where == "trips"
        else "Money left for gas and tolls this year"
    )


def money_under_booked(booked, on_year=False):
    """The line when the money is less than the booked trips cost, at My Setup's money field and on Year.

    On Year (on_year), "Enter" links to that field.
    """
    from bigbird.wording.values import money

    enter = "[Enter at least that](setup#money_left)" if on_year else "Enter at least that"
    return "Your booked trips already cost {}. {}, or [skip a trip](year) to free its money.".format(
        money(booked), enter
    )


def booked_split(booked, money_left):
    """Year's "Booked" fact: what the booked trips cost, the number alone so it fits one line."""
    from bigbird.wording.values import money

    return money(booked)


def left_for_new_trips(booked, money_left):
    """Year's "Left for new trips" fact beside Booked, the number alone (None with no limit)."""
    from bigbird.wording.values import money

    return None if money_left is None else money(max(0.0, money_left - booked))


def home_hint():
    return "Rounded to about 1 km before any map or road service sees it."


def finding_location():
    """The "Use my location" hint while the browser is asked; the functions below give the others.

    Browsers share a location only on https or on this computer's own address.
    """
    return "Finding your location…"


def location_set():
    return "Home set. Rounded to about 1 km before any map or road service sees it."


def location_denied():
    return "Big Bird could not use your location. Allow it in the browser, or click the map."


def location_unavailable():
    return "Your location is unavailable. Click the map instead."


def location_timeout():
    return "Your location took too long. Try again, or click the map."


def location_insecure():
    return "This page is not secure, so the browser will not share your location. Open the https address."


def home_coordinates_hint():
    """The hint under the latitude and longitude boxes, as the alert's place says "Click the map where the bird was"."""
    return "Click on the map where your home is."


def outings_hint():
    """The hint under the outing defaults: the planner's rule that a week's outings share no hotspot.

    A later week may go back to a hotspot, so the line says "a week's outings".
    """
    return "A week’s outings never visit the same hotspot twice."


def hours_hint():
    return "Door to door, travel included."


def near_home_travel_label():
    """The label of the travel mode near home. Trips have their own "Getting there"."""
    return "Getting around near home"


def cost_hint(modes):
    """What travel costs, from the travel modes (bigbird/inputs.py TRAVEL_MODES)."""
    parts = []
    for mode in ["car", "bike"]:
        cents = int(round(100 * modes[mode]["cost_per_km"]))
        parts.append(
            "By {}, {} an outing plus {} cents a km.".format(mode, money(modes[mode]["fixed_cost_per_trip"]), cents)
        )
    return " ".join(parts)


def cost_info(modes):
    """The i beside Money: what an outing from home costs."""
    return "What does an outing cost?", cost_hint(modes)


def import_hint():
    return "In eBird, choose My eBird, then Download my data. Big Bird adds the species you saw this year."


def import_message(message):
    """What an import from eBird did."""
    code = message["code"]
    if code == "import_none":
        return "Choose your eBird file first."
    if code == "import_failed":
        return "That file is not eBird’s “Download my data” CSV."
    text = "Added {} from your eBird file ({} this year in all).".format(
        plural(message["added"], "species", "species"), message["total"]
    )
    if message["unmatched"]:
        text += " Not species Big Bird plans with: {}.".format(and_list(typed(name) for name in message["unmatched"]))
    return text + " Press {} to keep them.".format(save_setup())


def unknown_names(names):
    """Saved year-list names that no species of the checklist matches: a hybrid, a "sp." or a name no table knows.

    The checklist offers the year model's whole ABA list. My Setup shows each such name ticked beside this line.
    """
    names = list(names)
    return "Not species Big Bird plans with: {}. Untick {} to remove {}.".format(
        and_list(typed(name) for name in names), *(["it", "it"] if len(names) == 1 else ["them", "them"])
    )
