"""The home areas Big Bird plans outings near: one list, which every page that names them reads.

Each area has its name as a birder says it, its main city (the centre), its hubs (the year planner's home area) and how
Big Bird plans its day near home:

- "tables": the Bay Area, with its own regional tables (bigbird/situation.py DEFAULT_TABLES) and real road times. A home
  is inside when its hub holds a share of the tables' hotspots (year_plan.home_area).
- "hubs": an area chosen by data. A home is inside when the area's main city is within INSIDE_HOURS of estimated
  driving. Its day near home is planned from tables made of the continental model's hub tables (bigbird/area_tables.py),
  with estimated drives as road times (bigbird/estimated_travel.py). Without a year model holding the area's hub
  tables, a home there counts as outside.

A home outside every area gets no outings near home, and the pages say so.
"""

from bigbird.estimated_travel import DRIVE_DETOUR, DRIVE_SPEED_KMH

AREAS = [
    {
        "id": "bay-area",
        "name": "the Bay Area",
        "how": "tables",
        "centre": (37.85, -122.37),
        "hubs": ["ca-bay-area", "ca-santa-clara", "ca-santa-cruz", "ca-marin"],
    },
    # The areas chosen by data: the top hubs by 2016-2024 checklists, grouped with the hubs within 90 estimated
    # minutes, at most one area per state or province.
    {
        "id": "new-york",
        "name": "the New York City area",
        "how": "hubs",
        "centre": (40.73, -73.98),
        "hubs": ["ny-new-york-city", "nj-somerset", "ny-westchester", "ny-nassau"],
    },
    {
        "id": "boston",
        "name": "Greater Boston",
        "how": "hubs",
        "centre": (42.37, -71.13),
        "hubs": ["ma-boston", "ma-essex", "ma-worcester", "ma-bristol"],
    },
    {
        "id": "twin-cities",
        "name": "the Twin Cities",
        "how": "hubs",
        "centre": (44.88, -93.25),
        "hubs": ["mn-minneapolis"],
    },
    {
        "id": "montreal",
        "name": "Greater Montreal",
        "how": "hubs",
        "centre": (45.53, -73.76),
        "hubs": ["qc-montreal", "qc-saint-jean-sur-richelieu"],
    },
    {
        "id": "seattle",
        "name": "the Seattle area",
        "how": "hubs",
        "centre": (47.68, -122.31),
        "hubs": ["wa-seattle", "wa-tacoma"],
    },
    {
        "id": "vancouver",
        "name": "Greater Vancouver",
        "how": "hubs",
        "centre": (49.26, -123.15),
        "hubs": ["bc-vancouver"],
    },
    {
        "id": "washington",
        "name": "the Washington, DC area",
        "how": "hubs",
        "centre": (39.01, -77.04),
        "hubs": ["dc-district-of-columbia", "va-fairfax", "md-baltimore", "va-loudoun"],
    },
]

# Areas named as coming, not yet planned near home (none now). Each has the same keys as AREAS.
COMING = []

# The estimated drive is straight-line km x DRIVE_DETOUR / DRIVE_SPEED_KMH (bigbird/estimated_travel.py), fitted on half
# of the Bay Area's real road times and checked on the other half: median error 10.5 min, 90th percentile 27.6 min.
INSIDE_HOURS = 1.5  # a home is in a "hubs" area when its main city is within 90 estimated minutes
AREAS_FOLDER = "data/areas"  # where the "hubs" areas' tables are made (never committed: they name hotspots)
# The year model's folder and the areas' folder, set by create_app. Kept here, not in the app, because
# my_setup.profile_and_situation needs a home's travel folder without an app.
FOLDERS = {"continental": None, "areas": AREAS_FOLDER}


def area_names():
    return [area["name"] for area in AREAS]


def coming_names():
    return [area["name"] for area in COMING]


def straight_km(a, b):
    import math

    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371.0088 * math.asin(math.sqrt(h))


def estimated_drive_hours(a, b):
    return straight_km(a, b) * DRIVE_DETOUR / DRIVE_SPEED_KMH


def nearest_area(home):
    """The supported area nearest a home: (area, straight km to its main city, estimated hours by car)."""
    area = min(AREAS, key=lambda a: straight_km(home, a["centre"]))
    return area, straight_km(home, area["centre"]), estimated_drive_hours(home, area["centre"])


def coming_area_of(home):
    """The coming area a home is in (its main city within INSIDE_HOURS), or None."""
    inside = [a for a in COMING if estimated_drive_hours(home, a["centre"]) <= INSIDE_HOURS]
    return min(inside, key=lambda a: straight_km(home, a["centre"])) if inside else None


def hubs_area_of(home):
    """The nearest "hubs" area whose main city is within INSIDE_HOURS of a home, or None.

    Also None without a year model holding that area's hub tables, so a site without one treats the home as outside.
    """
    import os

    from bigbird.continental.model import has_tables

    if home is None or None in home or not FOLDERS["continental"]:
        return None
    inside = [a for a in AREAS if a["how"] == "hubs" and estimated_drive_hours(home, a["centre"]) <= INSIDE_HOURS]
    inside = [
        a
        for a in inside
        if os.path.exists(os.path.join(FOLDERS["continental"], "hubs.json"))
        and any(has_tables(FOLDERS["continental"], hub_id) for hub_id in a["hubs"])
    ]
    return min(inside, key=lambda a: straight_km(home, a["centre"])) if inside else None


def travel_folder_of(home):
    """The travel folder (estimated road times) of a home in a "hubs" area, or None for a home anywhere else."""
    import os

    from bigbird.area_tables import home_travel_folder

    area = hubs_area_of(home)
    if area is None:
        return None
    return home_travel_folder(os.path.join(FOLDERS["areas"], area["id"]), home)


def tables_of(app, saved):
    """The tables folder the day near home is planned from for the saved setup (or None).

    A "hubs" area's folder, made now when missing with this home's estimated road times, else the app's regional tables.
    """
    from bigbird.area_tables import ensure_area_tables, ensure_home_travel
    from bigbird.website.common import home_of

    home = home_of(saved) if saved is not None else None
    area = hubs_area_of(home)
    if area is None:
        return app.config["TABLES"]
    folder = ensure_area_tables(FOLDERS["continental"], area, FOLDERS["areas"])
    ensure_home_travel(folder, home)
    return folder


def home_outside(app, saved):
    """Whether the saved home is outside every supported area. A home not set yet is not outside."""
    from bigbird.website.common import home_of
    from bigbird.website.year_plan import trips_offer

    home = home_of(saved)
    if home is None or None in home:
        return False
    return trips_offer(app, home)["reason"] == "outside"
