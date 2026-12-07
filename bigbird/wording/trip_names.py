"""A trip's short name, from the regions it visits.

Each region is a well-known birding region where one fits ("South Texas", "Southeast Arizona", "Kauai") and otherwise
its state or province ("Indiana"), so a trip reads "South Texas, with a stop in Indiana" rather than every place joined.
The trip's page keeps the full list of places. A trip's places are its hubs' display names. The website tells this
module the hubs once it loads them (`know_hubs`), so the wording never reads a file. A place it does not know keeps its
own short name, up to a comma or " and ".
"""

HUBS = {}  # a hub's display name: (its id, its region code, latitude, longitude), filled by know_hubs

# The home state's trips are named by their own place ("Eastern Sierra", "Monterey Bay"), never by the state itself. The
# website sets it on each request (know_home) to the state of the hub nearest the saved home; California until then.
HOME_REGIONS = {"US-CA"}


def know_home(home):
    """Set the home state to the region of the hub nearest `home` (latitude, longitude). Needs know_hubs first."""
    if not HUBS or home is None or None in home:
        return
    latitude, longitude = float(home[0]), float(home[1])
    nearest = min(HUBS.values(), key=lambda hub: (hub[2] - latitude) ** 2 + ((hub[3] - longitude) * 0.75) ** 2)
    HOME_REGIONS.clear()
    HOME_REGIONS.add(nearest[1])


# Hubs whose own name is the well-known region (a short form, before any comma)
OWN_NAME = {
    "ca-eastern-sierra": "Eastern Sierra",
    "ca-monterey": "Monterey Bay",
    "tx-big-bend": "Big Bend",
    "tx-big-bend-np": "Big Bend",
    "fl-key-west": "Florida Keys",
    "fl-dry-tortugas": "Dry Tortugas",
    "fl-everglades": "Everglades",
    "tx-upper-coast": "Upper Texas Coast",
    "az-grand-canyon": "Grand Canyon",
    "hi-kauai": "Kauai",
    "hi-maui": "Maui",
    "hi-oahu": "Oahu",
    "hi-hawaii": "Hawaii Island",
    "hi-kona": "Hawaii Island",
}


def know_hubs(hubs):
    """Remember the website's hubs (bigbird.continental.hubs.Hub), so trips can be named by region."""
    for hub in hubs:
        HUBS[hub.name] = (hub.id, hub.region, float(hub.latitude), float(hub.longitude))


def place_region(place):
    """Return the region a trip's place is named by."""
    from bigbird.wording.setup import REGION_NAMES

    found = HUBS.get(place)
    if found is None:
        return place.split(",")[0].split(" and ")[0].strip()
    hub_id, region, latitude, longitude = found
    if hub_id in OWN_NAME:
        return OWN_NAME[hub_id]
    if region == "US-TX" and latitude < 28.5:
        return "South Texas"
    if region == "US-AZ" and latitude < 32.5 and longitude > -111.5:
        return "Southeast Arizona"
    if region == "US-FL" and latitude < 26.8:
        return "South Florida"
    if region in HOME_REGIONS:
        return place.split(",")[0].split(" and ")[0].split(" (")[0].strip()
    return REGION_NAMES.get(region, place.split(",")[0].strip())


def trip_name(places):
    """Name a trip by its regions.

    One region is the name ("South Texas"). With more, the region with the most of the trip's places (first in trip
    order on a tie) comes first, "with a stop in" the next one ("South Texas, with a stop in Indiana"). A third region
    is left out of the name; the trip's page lists every place.
    """
    regions = []
    for place in places:
        regions.append(place_region(place))
    if not regions:
        return "trip"
    order = list(dict.fromkeys(regions))
    main = max(order, key=lambda region: (regions.count(region), -order.index(region)))
    others = [region for region in order if region != main]
    return main if not others else "{}, with a stop in {}".format(main, others[0])
