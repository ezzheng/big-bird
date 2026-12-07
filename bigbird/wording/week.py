"""This week's words: Year's row of this week, the stay-home week's card, and the map caption Next uses."""


# When nothing is worth the trip
def patch_birding(alerts_in_range):
    if alerts_in_range:
        return "Patch birding close to home, or a chase, may still be worth it."
    return "Patch birding close to home may still be worth it."


def go_anyway_label():
    return "If you go anyway"


def map_caption(number_of_routes, outings):
    if number_of_routes > 1:
        return "Solid line: outing {}. Dashed line: outing {}. H is your home. Choose a stop to find it on the map.".format(
            outings[0]["number"], outings[1]["number"]
        )
    return "Numbers are the stops in order. H is your home. Choose a stop to find it on the map."
