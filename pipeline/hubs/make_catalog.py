"""The hub catalog from the layout hub_layout.py writes (Sec. 2.1, the 366 continental hubs).

Usage:
    python -m pipeline.hubs.make_catalog data/hubs_private/layout data/hubs_private/hotspots.csv \
        --ourairports data/raw/ourairports/airports.csv --geonames data/raw/geonames \
        [--report data/hubs_private/catalog_report.json]

Writes bigbird/continental/aba_hubs.json, prices/hub_places.csv and prices/hub_places_oconus.csv, and
data/flights/hub_airports.csv (the 94 airports of the 106-hub catalog and the new ones). It reads the 106-hub catalog,
its two places files and its airports from frozen copies in catalog_106/, never the files it writes, so a rerun
gives the same catalog.

The steps:

1. Merge: new bases (layout.json, after the PINNED hubs of hub_layout.py) closer than MERGE_KM to a pinned hub are
   dropped; new bases closer than MERGE_KM to each other become one, at their checklist-weighted centroid.
2. Snap: each new base moves to the checklist-weighted centroid of the hotspots within SNAP_KM, or to the nearest
   hotspot if none lies within LAND_KM of that point, so no base sits in the water. Steps 1-2 repeat until nothing
   merges.
3. Reuse: a new base within REUSE_KM of an unpinned hub of the 106 takes that hub's id and name (nearest pairs
   first, one to one). Everything else is the new base's.
4. Name the others: id <st>-<county-slug> (with a suffix if two give the same), name "<City>, <ST>" when a city of
   CITY_NAME_POPULATION or more is within CITY_NAME_KM, else "<County> County, <ST>"; a US city of METRO_POPULATION
   or more within METRO_KM makes it "<City> (<local name>), <ST>". Canadian hubs are named after
   the biggest town near the base (census divisions are often generic, "Division No. 11"). NAME_FIXES holds the hand
   fixes. A base the site check fixed at a new site (hub_layout.py NEW_SITES) takes that site's id and name. A base's
   state and county are those of the hotspots within SNAP_KM of it.
5. Road access: the planner drives to every hub that is not fly_only, so a new base off the road network is
   fly_only (road_access, and the hand decisions in ROAD_DECISIONS).
6. Airport: the nearest OurAirports airport with scheduled service of type large or medium (any type for a fly-only
   hub); pinned hubs keep theirs. AIRPORT_FIXES: where the nearest is across water or has no airline service.
7. Places (lodging): a lower-48 hub's row of hub_places.csv (state, county, the county's biggest town in GeoNames);
   an AK, HI, Canada or PM hub's row of hub_places_oconus.csv: its town's DTMO locality if DTMO lists it
   (OCONUS_TOWNS), else that of the nearest old hub with one within OCONUS_NEAR_KM, else the area's [OTHER].

The --report file holds base coordinates and county names but no hotspot names or coordinates.
"""

import argparse
import csv
import json
import os
import re
import sys
import unicodedata
import zipfile
from collections import defaultdict

import numpy

from pipeline.hubs.hub_layout import EARTH_KM, NEW_SITES, OLD_CATALOG, PINNED, SITE_CHECK, nearest, read_hotspots, unit

HERE = os.path.dirname(os.path.abspath(__file__))
OLD_PLACES = os.path.join(HERE, "catalog_106", "hub_places.csv")
OLD_OCONUS = os.path.join(HERE, "catalog_106", "hub_places_oconus.csv")
OLD_AIRPORTS = os.path.join(HERE, "catalog_106", "hub_airports.csv")
CATALOG_OUT = os.path.join("bigbird", "continental", "aba_hubs.json")
PRICES_OUT = os.path.join("bigbird", "continental", "prices")
AIRPORTS_OUT = os.path.join("data", "flights", "hub_airports.csv")
RADIUS_KM = 150  # the catalog's radius_km: a hotspot belongs to its nearest base within this
MERGE_KM = 25.0
SNAP_KM = 10.0
LAND_KM = 2.0
REUSE_KM = 45.0  # every old hub 30-45 km from a new base is the same area (a suburb base); the next are 50+ km
CITY_NAME_KM = 15.0
CITY_NAME_POPULATION = 50000
TOWN_KM = 30.0  # a Canadian hub's town: the biggest within this, else the nearest
OCONUS_NEAR_KM = 100.0
NAME_FIX_KM = 30.0  # a NAME_FIXES entry applies to a base this close to the base it was written for
LARGE_EXTRA_KM = 40.0  # step 6: a large airport this much farther than the nearest is taken instead
# OurAirports' code -> the code the fares and rentals use: Palm Beach International is DJT in OurAirports (its new
# name), PBI in the DB1B tickets of 2024 Q3 - 2025 Q2 and the rental survey.
IATA_ALIASES = {"DJT": "PBI"}
# Ids a base keeps although no rule gives them: the base nearest the old hub of that id (of its region) takes it, if
# the reuse rule did not. ca-bay-area is the regional tool's hub.
KEEP_IDS = ["ca-bay-area"]
METRO_KM = 40.0  # step 4: a city of METRO_POPULATION or more within this names the hub, "<City> (<local>), ST"
METRO_POPULATION = 300000
LODGING_CITY_KM = 40.0  # step 7b
# The extra fields of a hub: the island is reached by boat from its gateway hub.
EXTRA_FIELDS = {"fl-dry-tortugas": {"boat_from": "fl-key-west", "boat_hours": 2.25}}
# Boat islands by rule (step 5). Every new base on Vancouver Island is reached by the car ferry from the Vancouver hub
# (BC Ferries, about 1 h 40 sailing; boat_hours 3 with the terminals); the fare is the hub's access cost
# (prices/access_costs.csv).
VANCOUVER_ISLAND = (
    "Capital",
    "Cowichan Valley",
    "Nanaimo",
    "Alberni-Clayoquot",
    "Comox-Strathcona",
    "Mount Waddington",
)
# The San Juan Islands are reached by Washington State Ferries from Anacortes (1 h 05 sailing to Friday Harbor);
# boat_hours 3 counts the sailing, the terminal wait and the drive from the gateway's base to the terminal.
# (region, counties, the mainland terminal (latitude, longitude), boat_hours); the gateway is the road hub whose base
# is nearest the terminal.
BOAT_RULES = [
    ("CA-BC", VANCOUVER_ISLAND, (49.01, -123.13), 3.0),  # Tsawwassen
    ("US-WA", ("San Juan",), (48.50, -122.68), 3.0),  # Anacortes
]
# GeoNames admin1 codes of the provinces and territories
PROVINCES = {
    "01": "AB",
    "02": "BC",
    "03": "MB",
    "04": "NB",
    "05": "NL",
    "07": "NS",
    "08": "ON",
    "09": "PE",
    "10": "QC",
    "11": "SK",
    "12": "YT",
    "13": "NT",
    "14": "NU",
}
COUNTY_WORDS = {"US-LA": "Parish"}
# Hand fixes of the rules' ids and names: the rules' id -> (id, name, latitude, longitude). They give a birding area's
# own name where the county or town says little or misleads; the screens show these names. A fix applies only to a
# base within NAME_FIX_KM of its coordinates; a base that moved keeps the rules' name, and the report lists it under
# name_fixes_not_applied.
NAME_FIXES = {
    "ak-kodiak-island": ("ak-kodiak", "Kodiak Island, AK", 57.79, -152.42),
    "az-cochise": ("az-chiricahuas", "Portal and the Chiricahuas, AZ", 32.0, -109.34),
    "az-coconino": ("az-grand-canyon", "Grand Canyon and Marble Canyon, AZ", 36.3, -111.87),
    "az-maricopa": ("az-maricopa", "North Phoenix and Lake Pleasant, AZ", 33.87, -112.29),
    "az-pima": ("az-organ-pipe", "Ajo and Organ Pipe, AZ", 32.39, -112.85),
    "ca-humboldt": ("ca-humboldt", "Humboldt Bay and the North Coast", 41.3, -124.06),
    "ca-kern": ("ca-kern-river", "Kern River Valley, CA", 35.53, -118.22),
    "ca-orange": ("ca-orange", "Orange County, CA", 33.5, -117.7),
    "ca-san-luis-obispo": ("ca-san-luis-obispo", "San Luis Obispo, CA", 35.27, -120.69),
    "ca-ventura": ("ca-thousand-oaks", "Thousand Oaks and Los Angeles, CA", 34.25, -118.8),
    "co-la-plata": ("co-durango", "Durango, CO", 37.28, -107.88),
    "ct-new-haven": ("ct-new-haven", "New Haven County, CT", 41.28, -72.72),
    "fl-duval": ("fl-jacksonville", "Jacksonville and St. Augustine, FL", 30.09, -81.5),
    "mn-clay": ("mn-fargo-moorhead", "Fargo-Moorhead, MN", 46.86, -96.46),
    "mn-sherburne": ("mn-sherburne", "Sherburne NWR, MN", 45.47, -93.74),
    "ny-ulster": ("ny-catskills", "Kingston and the Catskills, NY", 41.96, -74.17),
    "or-deschutes": ("or-bend", "Bend and Sunriver, OR", 44.07, -121.33),
    "or-jackson": ("or-rogue-valley", "Medford and Ashland, OR", 42.15, -122.63),
    "or-lane": ("or-eugene", "Eugene and the Central Coast, OR", 43.99, -123.66),
    "sc-pickens": ("sc-clemson", "Clemson and Greenville, SC", 34.64, -82.82),
    "tx-bandera": ("tx-lost-maples", "Lost Maples and Utopia, TX", 29.81, -99.58),
    "tx-brewster": ("tx-big-bend-np", "Big Bend National Park, TX", 29.15, -103.55),
    "tx-dallas": ("tx-dallas", "Dallas, TX", 32.96, -96.95),
    "tx-randall": ("tx-palo-duro", "Palo Duro Canyon and Amarillo, TX", 34.97, -101.67),
    "tx-zapata": ("tx-zapata", "Zapata and Falcon Lake, TX", 26.89, -99.27),
    "ut-washington": ("ut-zion", "Zion and St. George, UT", 37.44, -113.2),
    "wa-clallam": ("wa-olympic-peninsula", "Olympic Peninsula (Port Angeles and Sequim), WA", 48.08, -123.2),
    "wa-kittitas": ("wa-columbia-basin", "Columbia Basin and Yakima, WA", 46.91, -119.98),
    "wa-kittitas-2": ("wa-ellensburg", "Ellensburg and Cle Elum, WA", 47.2, -120.97),
    "wa-okanogan": ("wa-methow", "Methow Valley (Winthrop), WA", 48.48, -120.21),
    "wa-spokane": ("wa-spokane", "Spokane, WA", 47.7, -117.42),
    "wa-thurston": ("wa-puget-sound", "Puget Sound (Olympia), WA", 47.04, -122.92),
    "wi-dane": ("wi-madison", "Madison, WI", 43.07, -89.42),
    "wy-fremont": ("wy-lander", "Lander, WY", 42.7, -108.94),
    "wy-johnson": ("wy-buffalo", "Buffalo and the Bighorns, WY", 44.36, -106.68),
    "nm-dona-ana": ("nm-las-cruces", "Las Cruces, NM", 32.34, -106.59),
    "nm-eddy": ("nm-carlsbad", "Carlsbad, NM", 32.57, -104.39),
    "md-baltimore": ("md-baltimore", "Baltimore, MD", 39.23, -76.44),
    "mi-grand-traverse": ("mi-traverse-city", "Traverse City, MI", 44.68, -85.67),
    "bc-creston": ("bc-creston", "Creston Valley, BC", 49.13, -116.58),
    "ns-yarmouth": ("ns-yarmouth", "Yarmouth and Cape Sable Island, NS", 43.65, -65.81),
    "on-greater-sudbury": ("on-sudbury", "Sudbury, ON", 46.44, -81.07),
    "on-hamilton": ("on-hamilton", "Hamilton and Toronto, ON", 43.21, -79.62),
    "on-owen-sound": ("on-owen-sound", "Owen Sound and the Bruce, ON", 44.8, -81.22),
    # for bases placed by hub_layout.py's refinement
    "nc-dare": ("nc-outer-banks", "Outer Banks, NC", 35.75, -75.78),
    "wy-park": ("wy-yellowstone", "Yellowstone, WY", 44.71, -110.49),
    "nm-socorro": ("nm-bosque-del-apache", "Bosque del Apache (Socorro), NM", 33.63, -107.0),
    "nl-northern-peninsula-st-anthony": (
        "nl-strait-of-belle-isle",
        "Strait of Belle Isle (Flower's Cove and Forteau), NL",
        51.32,
        -56.73,
    ),
    "ny-onondaga": ("ny-syracuse", "Syracuse, NY", 43.22, -76.12),
    "mi-macomb": ("mi-macomb", "Macomb County and Lake St. Clair, MI", 42.74, -82.99),
    "ny-suffolk": ("ny-long-island", "Eastern Long Island, NY", 40.92, -72.66),
    "ny-monroe": ("ny-rochester", "Rochester, NY", 43.3, -77.69),
    "oh-erie": ("oh-sandusky-bay", "Sandusky Bay and the Lake Erie Shore, OH", 41.42, -82.55),
    "de-sussex": ("de-lewes", "Lewes and Cape Henlopen, DE", 38.78, -75.15),
    "de-kent": ("de-bombay-hook", "Bombay Hook and Dover, DE", 39.2, -75.55),
    "mi-kent": ("mi-grand-rapids", "Grand Rapids, MI", 42.75, -85.65),
    "on-norfolk": ("on-long-point", "Long Point (Norfolk County), ON", 42.62, -80.45),
    "ny-albany": ("ny-albany", "Albany, NY", 42.81, -73.76),
    "ma-hampshire": ("ma-pioneer-valley", "Pioneer Valley (Springfield and Northampton), MA", 42.27, -72.55),
    "wa-pierce": ("wa-tacoma", "Tacoma and the South Sound, WA", 47.15, -122.62),
    "ny-suffolk-2": ("ny-nassau", "Western Long Island (Jones Beach), NY", 40.69, -73.38),
    "ny-westchester": ("ny-westchester", "Westchester County, NY", 41.11, -73.79),
    "ca-riverside": ("ca-coachella-valley", "Coachella Valley (Palm Springs), CA", 33.82, -116.56),
    "fl-lee": ("fl-lee", "Fort Myers and Naples, FL", 26.39, -81.86),
    # the Bay Area has three hubs, and this one's base is at Palo Alto, not San Jose (the metro rule's name)
    "ca-santa-clara": ("ca-santa-clara", "South Bay (Palo Alto), CA", 37.44, -122.11),
}
# Road access decided by hand: the hub's id -> (fly_only, why). Every new base the rules flag is in the report too.
ROAD_DECISIONS = {
    "ns-sydney": (False, "Cape Breton: the Canso Causeway"),
    "nl-strait-of-belle-isle": (
        True,
        "the tip of Newfoundland's Northern Peninsula with the Labrador Straits across the strait "
        "(St. Barbe - Blanc-Sablon ferry); the Labrador side's road runs round through Goose Bay",
    ),
}
# Airports with no regular airline service although OurAirports says "scheduled" (step 6 skips them): code -> why.
NO_AIRLINE = {
    "PDK": "DeKalb-Peachtree",
    "LUK": "Cincinnati Lunken",
    "BED": "Hanscom Field",
    "EWB": "New Bedford",
    "DOV": "Dover Air Force Base",
    "DSI": "Destin Executive",
    "UST": "Northeast Florida Regional (St. Augustine)",
    "LAL": "Lakeland",
    "CLD": "Palomar (few or no airline flights)",
    "OLM": "Olympia",
    "TKF": "Truckee",
    "MYL": "McCall",
    "LRU": "Las Cruces",
    "YRO": "Rockcliffe (a seaplane base)",
    "YMX": "Mirabel (no passenger flights since 2004)",
    "YGK": "Kingston",
    "YLK": "Barrie-Lake Simcoe",
    "YVV": "Wiarton",
    "YPQ": "Peterborough",
    "YQA": "Muskoka (seasonal flights only)",
    "YQI": "Yarmouth",
    "OCE": "Ocean City, MD",
    "MGC": "Michigan City",
}
# Airports by hand: the hub's id -> (IATA, why), where the nearest airport with airline service is across water, or
# the hub's metro has a main airport with the hand quotes. A hub that is not fly-only takes an airport of its own
# country.
AIRPORT_FIXES = {
    "ns-new-glasgow": ("YHZ", "the nearest, Charlottetown (YYG), is across the Northumberland Strait"),
    "ns-yarmouth": ("YHZ", "the nearest, Saint John (YSJ), is across the Bay of Fundy"),
    "wa-olympic-peninsula": ("SEA", "the nearest, Friday Harbor (FRD), is across the water"),
    "bc-vancouver": (
        "YVR",
        "Vancouver International has the hand quotes (8); the nearest, Abbotsford (YXX), few flights",
    ),
    "fl-orlando": ("MCO", "Orlando International; the nearest, Orlando Sanford (SFB), has Allegiant's network only"),
    "fl-brevard": ("MCO", "Orlando International; the nearest, Orlando Sanford (SFB), has Allegiant's network only"),
    "fl-tampa": ("TPA", "Tampa International; the nearest, St. Pete-Clearwater (PIE), has Allegiant's network only"),
    "ca-bay-area": (
        "SFO",
        "the Bay Area's main airport, the demo birder's home airport and a hand-quote calibration pair (BOS); "
        "the base (Richmond) is 26 km from Oakland, 33 from SFO",
    ),
}
# DTMO OCONUS localities by hand, where the town GeoNames gives is not the one DTMO lists: the hub's id -> location.
OCONUS_FIXES = {"on-ottawa": "OTTAWA", "ak-kodiak": "KODIAK"}
# DTMO OCONUS localities of the Canadian towns DTMO lists: the town GeoNames gives -> location.
OCONUS_TOWNS = {
    "Calgary": "CALGARY",
    "Edmonton": "EDMONTON",
    "Fredericton": "FREDERICTON",
    "Gander": "GANDER, NEWFOUNDLAND",
    "Happy Valley-Goose Bay": "GOOSE BAY",
    "Halifax": "HALIFAX",
    "Dartmouth": "DARTMOUTH",
    "Kelowna": "KELOWNA",
    "London": "LONDON, ONTARIO",
    "Moncton": "MONCTON",
    "Montréal": "MONTREAL",
    "Montreal": "MONTREAL",
    "Niagara Falls": "NIAGARA FALLS, ONTARIO",
    "Ottawa": "OTTAWA",
    "Québec": "QUEBEC",
    "Quebec": "QUEBEC",
    "Regina": "REGINA, SASKATCHEWAN",
    "Saskatoon": "SASKATOON, SASKATCHEWAN",
    "St. Catharines": "ST. CATHERINES, ONTARIO",
    "Toronto": "TORONTO",
    "Vancouver": "VANCOUVER",
    "Victoria": "VICTORIA",
    "Whitehorse": "WHITEHORSE, YUKON",
    "Winnipeg": "WINNIPEG",
    "Yellowknife": "YELLOWKNIFE",
    "Whistler": "WHISTLER, BC",
    "Richmond": "RICHMOND",
    "Charlottetown": "PRINCE EDWARD ISLAND",
    "Nanoose Bay": "NANOOSE BAY",
    "Sidney": "SIDNEY",
}


def km_between(lat1, lon1, lat2, lon2):
    return float(numpy.arccos(numpy.clip(unit(lat1, lon1) @ unit(lat2, lon2), -1, 1)) * EARTH_KM)


def km_to_all(lat, lon, lats, lons):
    return numpy.arccos(numpy.clip(unit(numpy.asarray(lats), numpy.asarray(lons)) @ unit(lat, lon), -1, 1)) * EARTH_KM


def slug(text):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"\b(county|parish|borough|census area|municipality|city and borough)\b", "", text)
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def read_csv(filename):
    with open(filename, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(filename, header, rows):
    with open(filename, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def top(values, w, indices):
    """The most common value, by checklists, among the hotspots at the given indices."""
    counts = defaultdict(float)
    for i in indices:
        counts[values[i]] += w[i]
    return max(sorted(counts), key=lambda value: counts[value]) if counts else ""


def read_towns(folder):
    """The GeoNames towns of the ABA Area: a list of dicts, and {(state, county slug): biggest town}."""
    counties = {}
    with open(os.path.join(folder, "admin2Codes.txt"), encoding="utf-8") as f:
        for line in f:
            code, name = line.split("\t")[:2]
            counties[code] = name
    towns = []
    with zipfile.ZipFile(os.path.join(folder, "cities5000.zip")) as archive:
        with archive.open("cities5000.txt") as f:
            for line in f.read().decode("utf-8").splitlines():
                p = line.split("\t")
                if p[8] not in ("US", "CA", "PM") or p[6] != "P" or p[7] in ("PPLX", "PPLH", "PPLQ", "PPLW", "PPLCH"):
                    continue
                state = p[10] if p[8] == "US" else PROVINCES.get(p[10], "") if p[8] == "CA" else ""
                county = counties.get("{}.{}.{}".format(p[8], p[10], p[11]), "")
                towns.append(
                    {
                        "name": p[1],
                        "lat": float(p[4]),
                        "lon": float(p[5]),
                        "population": int(p[14] or 0),
                        "country": p[8],
                        "state": state,
                        "county": county,
                    }
                )
    biggest = {}
    for town in towns:
        if town["country"] == "US" and town["county"]:
            key = (town["state"], slug(town["county"]))
            if key not in biggest or town["population"] > biggest[key]["population"]:
                biggest[key] = town
    return towns, biggest


def read_airports(filename):
    """OurAirports' airports with scheduled service: a list of dicts (iata, name, lat, lon, type)."""
    out = []
    for row in read_csv(filename):
        if (
            row["iso_country"] in ("US", "CA", "PM")
            and row["scheduled_service"] == "yes"
            and row["iata_code"].strip()
            and row["type"] in ("large_airport", "medium_airport", "small_airport")
        ):
            code = IATA_ALIASES.get(row["iata_code"].strip(), row["iata_code"].strip())
            out.append(
                {
                    "iata": code,
                    "name": row["name"],
                    "lat": float(row["latitude_deg"]),
                    "lon": float(row["longitude_deg"]),
                    "type": row["type"],
                    "country": row["iso_country"],
                }
            )
    return out


def merge_and_snap(new, pinned, spots, log):
    """Steps 1-2: merges and snaps the new bases (dicts of lat, lon, weight, fixed, from: the layout's base numbers)."""
    lat, lon, w = spots["lat"], spots["lon"], spots["w"]
    xyz = unit(lat, lon)
    bases = [dict(b) for b in new]
    for _ in range(10):
        changed = False
        kept = []
        for base in bases:  # into a pinned hub
            close = [(km_between(base["lat"], base["lon"], h["latitude"], h["longitude"]), h["id"]) for h in pinned]
            km, hub_id = min(close)
            if km < MERGE_KM:
                log["merged_into_pinned"].append({"layout_bases": base["from"], "pinned": hub_id, "km": round(km, 1)})
                changed = True
            else:
                kept.append(base)
        bases = kept
        parent = list(range(len(bases)))  # with each other (single linkage)

        def root(i):  # called only in this round, so it sees this round's parent
            while parent[i] != i:  # noqa: B023
                i = parent[i]  # noqa: B023
            return i

        for i in range(len(bases)):
            for j in range(i + 1, len(bases)):
                if bases[i]["fixed"] and bases[j]["fixed"]:  # two fixed bases (hub_layout.py) stay two
                    continue
                if km_between(bases[i]["lat"], bases[i]["lon"], bases[j]["lat"], bases[j]["lon"]) < MERGE_KM:
                    parent[root(j)] = root(i)
        groups = defaultdict(list)
        for i in range(len(bases)):
            groups[root(i)].append(bases[i])
        merged = []
        for key in sorted(groups):
            group = groups[key]
            if len(group) == 1:
                merged.append(group[0])
                continue
            weight = sum(b["weight"] for b in group)
            fixed = [b for b in group if b["fixed"]]
            if fixed:  # a fixed base (hub_layout.py) keeps its place
                at = (fixed[0]["lat"], fixed[0]["lon"])
            else:
                v = sum(unit(b["lat"], b["lon"]) * b["weight"] for b in group)
                v = v / numpy.linalg.norm(v)
                at = (float(numpy.degrees(numpy.arcsin(v[2]))), float(numpy.degrees(numpy.arctan2(v[1], v[0]))))
            merged.append(
                {
                    "lat": at[0],
                    "lon": at[1],
                    "weight": weight,
                    "from": sorted(n for b in group for n in b["from"]),
                    "fixed": fixed[0]["fixed"] if fixed else None,
                }
            )
            log["merged_new"].append({"layout_bases": merged[-1]["from"]})
            changed = True
        bases = merged
        for base in bases:  # snap
            if base["fixed"]:
                continue
            km = numpy.arccos(numpy.clip(xyz @ unit(base["lat"], base["lon"]), -1, 1)) * EARTH_KM
            near = km <= SNAP_KM
            if near.any():
                v = (xyz[near] * w[near, None]).sum(axis=0)
                v = v / numpy.linalg.norm(v)
                new_lat, new_lon = (
                    float(numpy.degrees(numpy.arcsin(v[2]))),
                    float(numpy.degrees(numpy.arctan2(v[1], v[0]))),
                )
            else:
                new_lat, new_lon = base["lat"], base["lon"]
            km_new = numpy.arccos(numpy.clip(xyz @ unit(new_lat, new_lon), -1, 1)) * EARTH_KM
            if km_new.min() > LAND_KM:
                closest = int(km_new.argmin())
                new_lat, new_lon = float(lat[closest]), float(lon[closest])
                log["moved_to_a_hotspot"].append(
                    {"layout_bases": base["from"], "km_to_nearest_hotspot": round(float(km_new.min()), 1)}
                )
            base["lat"], base["lon"] = round(new_lat, 2), round(new_lon, 2)
        if not changed:
            break
    return bases


def reuse(bases, old_unpinned, regions):
    """Step 3: {new base index: (old hub, km)}, nearest pairs first, one to one.

    Only an old hub of the base's own region counts: the Lewes base is 26 km from Cape May, across Delaware Bay.
    """
    pairs = []
    for i, base in enumerate(bases):
        for hub in old_unpinned:
            km = km_between(base["lat"], base["lon"], hub["latitude"], hub["longitude"])
            if km <= REUSE_KM and hub["region"] == regions[i]:
                pairs.append((km, i, hub["id"]))
    taken, used, out = set(), set(), {}
    by_id = {hub["id"]: hub for hub in old_unpinned}
    for km, i, hub_id in sorted(pairs):
        if i in taken or hub_id in used:
            continue
        taken.add(i)
        used.add(hub_id)
        out[i] = (by_id[hub_id], km)
    return out


def town_near(towns, lat, lon, state, km=TOWN_KM, fallback=True):
    """The biggest town within km of a point in its state; with fallback, else the nearest within 100 km, or None."""
    local = [t for t in towns if t["state"] == state]
    if not local:
        return None
    d = km_to_all(lat, lon, [t["lat"] for t in local], [t["lon"] for t in local])
    close = [(t["population"], t["name"], t) for t, k in zip(local, d) if k <= km]
    if close:
        return max(close, key=lambda x: (x[0], x[1]))[2]
    i = int(d.argmin())
    return local[i] if fallback and d[i] <= 100 else None


def saint(text):
    return re.sub(r"\bSAINT\b", "ST.", text.upper())


def metro_near(towns, lat, lon):
    """The biggest US city of METRO_POPULATION or more within METRO_KM, in any state, or None."""
    big = [t for t in towns if t["country"] == "US" and t["population"] >= METRO_POPULATION]
    d = km_to_all(lat, lon, [t["lat"] for t in big], [t["lon"] for t in big])
    close = [(t["population"], t["name"], t) for t, k in zip(big, d) if k <= METRO_KM]
    return max(close, key=lambda x: (x[0], x[1]))[2] if close else None


def road_access(region, lat, lon, county):
    """Step 5's rules: (True, why) for a base off the road network, else None."""
    if region in ("US-AK", "US-HI", "CA-NU"):
        return True, "{}: off the road network".format(region)
    if region == "CA-NT" and lat > 62.5:
        return True, "north of the Northwest Territories' road network"
    if region == "CA-NL" and lon > -59.5 and lat < 51.7 and not (lat > 51.3 and lon < -56.5):
        return True, "the island of Newfoundland (ferry only)"
    if region == "CA-BC" and county in VANCOUVER_ISLAND:
        return True, "Vancouver Island (the car ferry from bc-vancouver, BOAT_RULES)"
    if region == "US-WA" and county == "San Juan":
        return True, "the San Juan Islands (the car ferry from Anacortes, BOAT_RULES)"
    if region == "CA-BC" and county == "North Coast Regional District" and lon < -131.0:
        return True, "Haida Gwaii (ferry only)"
    if region == "US-MA" and county in ("Nantucket", "Dukes"):
        return True, "Nantucket / Martha's Vineyard (ferry only)"
    if region == "CA-QC" and county == "Les Îles-de-la-Madeleine":
        return True, "the Magdalen Islands (ferry only)"
    if region == "CA-QC" and county == "Minganie" and lat > 49.0 and lon > -64.6 and lon < -61.6:
        return True, "Anticosti (ferry only)"
    return None


def main(arguments=None):
    numpy.seterr(divide="ignore", over="ignore", invalid="ignore")  # Accelerate's spurious matmul warnings
    parser = argparse.ArgumentParser(description="aba_hubs.json from the hub layout")
    parser.add_argument("layout", help="the folder hub_layout.py wrote (layout.json)")
    parser.add_argument("hotspots", help="hotspots.csv of hotspot_pass.py")
    parser.add_argument("--ourairports", required=True, help="OurAirports airports.csv")
    parser.add_argument("--geonames", required=True, help="folder with GeoNames cities5000.zip and admin2Codes.txt")
    parser.add_argument(
        "--dtmo", help="DTMO CONUS per diem file (conus2027a.xls): step 7's lodging city (LODGING_CITY_KM)"
    )
    parser.add_argument("--report", help="JSON to write the report to (keep it out of git: base coordinates, counties)")
    args = parser.parse_args(arguments)

    with open(os.path.join(args.layout, "layout.json"), encoding="utf-8") as f:
        layout = json.load(f)
    with open(OLD_CATALOG, encoding="utf-8") as f:
        old = json.load(f)
    old_by_id = {hub["id"]: hub for hub in old["hubs"]}
    pinned = [old_by_id[hub_id] for hub_id in PINNED]
    old_unpinned = [hub for hub in old["hubs"] if hub["id"] not in PINNED]
    spots = read_hotspots(args.hotspots)
    lat, lon, w = spots["lat"], spots["lon"], spots["w"]
    xyz = unit(lat, lon)
    towns, biggest_town = read_towns(args.geonames)
    airports = read_airports(args.ourairports)
    old_places = {row["hub_id"]: row for row in read_csv(OLD_PLACES)}
    old_oconus = {row["hub_id"]: row for row in read_csv(OLD_OCONUS)}
    log = defaultdict(list)

    new = [
        {
            "lat": b["latitude"],
            "lon": b["longitude"],
            "weight": max(b["checklists"], 1),
            "from": [b["number"]],
            "fixed": b.get("fixed") or b.get("site"),
        }
        for b in layout["bases"]
        if b["pinned"] is None
    ]
    bases = merge_and_snap(new, pinned, spots, log)
    regions = []  # each base's region: its hotspots' within SNAP_KM
    for base in bases:
        km = numpy.arccos(numpy.clip(xyz @ unit(base["lat"], base["lon"]), -1, 1)) * EARTH_KM
        near = numpy.flatnonzero(km <= SNAP_KM)
        state = top(spots["state"], w, near if len(near) else [int(km.argmin())])
        regions.append("PM" if state.startswith("PM") else state)
    reused = reuse(bases, old_unpinned, regions)
    for i, base in enumerate(bases):
        if base["fixed"] in NEW_SITES:  # a new site's base takes the site's id and name (below), no old hub's
            reused.pop(i, None)
    for hub_id in KEEP_IDS:
        if hub_id not in {hub["id"] for hub, km in reused.values()}:
            hub = old_by_id[hub_id]
            i = min(
                (i for i in range(len(bases)) if regions[i] == hub["region"]),
                key=lambda i: km_between(bases[i]["lat"], bases[i]["lon"], hub["latitude"], hub["longitude"]),
            )
            km = km_between(bases[i]["lat"], bases[i]["lon"], hub["latitude"], hub["longitude"])
            log["kept_ids"].append(
                {"id": hub_id, "replaces": reused[i][0]["id"] if i in reused else None, "km": round(km, 1)}
            )
            reused[i] = (hub, km)

    hubs, places, oconus, new_airports = [], {}, {}, {}
    for hub in pinned:  # kept exactly
        entry = dict(hub)
        entry.update(EXTRA_FIELDS.get(hub["id"], {}))
        hubs.append(entry)
        if hub["id"] in old_places:
            places[hub["id"]] = old_places[hub["id"]]
        if hub["id"] in old_oconus:
            oconus[hub["id"]] = old_oconus[hub["id"]]
    taken = {hub["id"] for hub in hubs} | {hub["id"] for hub, km in reused.values()}
    rule_ids = set(taken)
    airport_lats = [a["lat"] for a in airports]
    airport_lons = [a["lon"] for a in airports]
    for i, base in enumerate(bases):
        km = numpy.arccos(numpy.clip(xyz @ unit(base["lat"], base["lon"]), -1, 1)) * EARTH_KM
        near = numpy.flatnonzero(km <= SNAP_KM)
        if len(near) == 0:
            near = [int(km.argmin())]
        state = top(spots["state"], w, near)
        region = "PM" if state.startswith("PM") else state
        st = region.split("-")[1] if "-" in region else region
        county = top(
            spots["county"], w, [i for i in near if spots["state"][i] == state]
        )  # the county of the state's hotspots
        record = {
            "layout_bases": base["from"],
            "latitude": base["lat"],
            "longitude": base["lon"],
            "region": region,
            "county": county,
        }
        # 3-4. the id and name: a reused hub's (step 3), else the rules' (a suffix if two bases give the same) and the
        # hand fixes; everything else (region, road access, airport, places) comes from the new base either way
        town = None
        if i in reused:
            hub, reuse_km = reused[i]
            hub_id, name = hub["id"], hub["name"]
            if region.startswith("CA-") or region == "PM":
                town = town_near(towns, base["lat"], base["lon"], st)
            record.update({"kind": "reused", "moved_km": round(reuse_km, 1)})
        else:
            # 4. a new hub's id and name: the rules' id (a suffix if two bases give the same), then the hand fixes
            if region.startswith("CA-") or region == "PM":
                town = town_near(towns, base["lat"], base["lon"], st)
                place = town["name"] if town else county
                generated = "{}-{}".format(st.lower(), slug(place))
                name = "{}, {}".format(place, st)
            else:
                town = town_near(towns, base["lat"], base["lon"], st, km=CITY_NAME_KM, fallback=False)
                generated = "{}-{}".format(st.lower(), slug(county))
                if re.search(r"(County|Parish|Borough|Census Area|Municipality)$", county):
                    county_name = county
                else:
                    county_name = "{} {}".format(county, COUNTY_WORDS.get(region, "County"))
                local = town["name"] if town and town["population"] >= CITY_NAME_POPULATION else None
                metro = metro_near(towns, base["lat"], base["lon"])
                if metro and metro["name"] != local and slug(metro["county"]).startswith(slug(county)):
                    name = "{}, {}".format(metro["name"], st)  # the metro's own county: Milwaukee, WI
                elif metro and metro["name"] != local:
                    name = "{} ({}), {}".format(metro["name"], local or county_name, st)
                elif local:
                    name = "{}, {}".format(local, st)
                else:
                    name = "{}, {}".format(county_name, st)
            rule_id, suffix = generated, 2
            while rule_id in rule_ids:
                log["id_collisions"].append(rule_id)
                rule_id = "{}-{}".format(generated, suffix)
                suffix += 1
            rule_ids.add(rule_id)
            hub_id = rule_id
            if base["fixed"] in NEW_SITES:  # the site check's new site (hub_layout.py NEW_SITES)
                hub_id, name = base["fixed"], NEW_SITES[base["fixed"]][1]
            elif rule_id in NAME_FIXES:
                fix_id, fix_name, fix_lat, fix_lon = NAME_FIXES[rule_id]
                fix_km = km_between(base["lat"], base["lon"], fix_lat, fix_lon)
                if fix_km <= NAME_FIX_KM:
                    hub_id, name = fix_id, fix_name
                else:
                    log["name_fixes_not_applied"].append(
                        {"rule_id": rule_id, "fix": fix_id, "km": round(fix_km, 1), "name": name}
                    )
            if hub_id in taken:
                raise SystemExit("hub id {} (from {}) is taken: fix NAME_FIXES".format(hub_id, rule_id))
            taken.add(hub_id)
        # 5. road access
        decision = ROAD_DECISIONS.get(hub_id) or road_access(region, base["lat"], base["lon"], county)
        fly_only = bool(decision and decision[0])
        if decision:
            log["road_access"].append({"id": hub_id, "fly_only": fly_only, "why": decision[1], "county": county})
        # 6. the airport
        d = km_to_all(base["lat"], base["lon"], airport_lats, airport_lons)
        order = numpy.argsort(d, kind="stable")
        country = "US" if region.startswith("US-") else "CA" if region.startswith("CA-") else region
        choice = next(
            int(j)
            for j in order
            if fly_only
            or (
                airports[int(j)]["type"] != "small_airport"
                and airports[int(j)]["iata"] not in NO_AIRLINE
                and airports[int(j)]["country"] == country
            )
        )
        if not fly_only:  # a large airport of the same country at most LARGE_EXTRA_KM farther (BOS, not BED)
            larger = [
                int(j)
                for j in order
                if airports[int(j)]["type"] == "large_airport"
                and airports[int(j)]["iata"] not in NO_AIRLINE
                and airports[int(j)]["country"] == country
                and d[int(j)] <= d[choice] + LARGE_EXTRA_KM
            ]
            if larger and larger[0] != choice:
                log["airport_large"].append(
                    {"id": hub_id, "nearest": airports[choice]["iata"], "chosen": airports[larger[0]]["iata"]}
                )
                choice = larger[0]
        if (
            hub_id in SITE_CHECK and hub_id in old_by_id and hub_id not in AIRPORT_FIXES
        ):  # a famous site keeps its pinned hub's airport
            site_airport = (old_by_id[hub_id]["airport"], "the site's hand-chosen airport while it was pinned")
            if airports[choice]["iata"] != site_airport[0]:
                log["airport_fixes"].append(
                    {
                        "id": hub_id,
                        "nearest": airports[choice]["iata"],
                        "chosen": site_airport[0],
                        "why": site_airport[1],
                    }
                )
                choice = next(j for j, a in enumerate(airports) if a["iata"] == site_airport[0])
        if hub_id in AIRPORT_FIXES:
            code, why = AIRPORT_FIXES[hub_id]
            log["airport_fixes"].append({"id": hub_id, "nearest": airports[choice]["iata"], "chosen": code, "why": why})
            choice = next(j for j, a in enumerate(airports) if a["iata"] == code)
        airport = airports[choice]
        new_airports[airport["iata"]] = airport
        record.update(
            {
                "kind": record.get("kind", "new"),
                "id": hub_id,
                "name": name,
                "rule_id": hub_id if i in reused else rule_id,
                "fly_only": fly_only,
                "airport": airport["iata"],
                "airport_km": round(float(d[choice]), 1),
                "airport_type": airport["type"],
                "town": town["name"] if town else None,
            }
        )
        hubs.append(
            {
                "id": hub_id,
                "name": name,
                "latitude": base["lat"],
                "longitude": base["lon"],
                "airport": airport["iata"],
                "region": region,
                "fly_only": fly_only,
                "access_cost_dollars": 0,
            }
        )
        hubs[-1].update(EXTRA_FIELDS.get(hub_id, {}))
        for rule_region, counties, terminal, boat_hours in BOAT_RULES:
            if region == rule_region and county in counties:
                hubs[-1].update({"boat_from": terminal, "boat_hours": boat_hours})  # the gateway is found below
        # 7. lodging places
        if region.startswith("US-") and region not in ("US-AK", "US-HI"):
            city = biggest_town.get((st, slug(county)))
            places[hub_id] = {"hub_id": hub_id, "state": st, "city": city["name"] if city else "", "county": county}
        else:
            area = {"US-AK": "ALASKA", "US-HI": "HAWAII"}.get(region, "CANADA")
            location, note = None, ""
            if hub_id in OCONUS_FIXES:
                location, note = OCONUS_FIXES[hub_id], "the town's own locality (by hand)"
            elif town and town["name"] in OCONUS_TOWNS and area == "CANADA":
                location, note = OCONUS_TOWNS[town["name"]], "the town's own locality"
            else:
                near_old = [
                    (km_between(base["lat"], base["lon"], old_by_id[h]["latitude"], old_by_id[h]["longitude"]), h)
                    for h in old_oconus
                    if old_oconus[h]["area"] == area
                ]
                if near_old and min(near_old)[0] <= OCONUS_NEAR_KM:
                    km_old, h = min(near_old)
                    location, note = old_oconus[h]["location"], "as {} ({:.0f} km)".format(h, km_old)
                else:
                    location, note = "[OTHER]", "not listed; the area's [OTHER] rate"
            oconus[hub_id] = {"hub_id": hub_id, "area": area, "location": location, "note": note}
        log["hubs"].append(record)

    # 7b. The lodging city: a lower-48 hub whose row gets the standard CONUS rate sleeps in the nearest town within
    # LODGING_CITY_KM of its base that DTMO lists above the standard rate (a metro base a county away from the city)
    if args.dtmo:
        from pipeline.build_prices import STATE_NAMES, dtmo_counties, dtmo_rows_of_place, is_standard, read_dtmo

        conus = read_dtmo(args.dtmo)
        us_towns = [t for t in towns if t["country"] == "US" and t["state"] in STATE_NAMES]
        for h in hubs:
            if h["id"] in PINNED or h["id"] not in places:
                continue
            rows, name = dtmo_rows_of_place(conus, places[h["id"]])
            if rows and not is_standard(rows):
                continue
            d = km_to_all(h["latitude"], h["longitude"], [t["lat"] for t in us_towns], [t["lon"] for t in us_towns])
            for j in numpy.argsort(d, kind="stable"):
                if d[j] > LODGING_CITY_KM:
                    break
                t = us_towns[int(j)]
                county = re.sub(
                    r"^City of (.+)$", r"\1 City", re.sub(r" (County|Parish)$", "", t["county"])
                )  # VA cities
                candidate = {"hub_id": h["id"], "state": t["state"], "city": t["name"], "county": county}
                rows, name = dtmo_rows_of_place(conus, candidate)
                # the DTMO locality must be in the town's own county (DTMO's Centerville, SC is in Charleston County)
                if (
                    rows
                    and not is_standard(rows)
                    and saint(rows[0]["county"]) in [saint(c) for c in dtmo_counties(county)]
                ):
                    log["lodging_city"].append(
                        {
                            "id": h["id"],
                            "from": places[h["id"]]["city"] or places[h["id"]]["county"],
                            "to": "{}, {}".format(t["name"], t["state"]),
                            "km": round(float(d[j]), 1),
                            "dtmo": name,
                        }
                    )
                    places[h["id"]] = candidate
                    break
            else:
                log["lodging_standard"].append(h["id"])
            if h["id"] not in [x["id"] for x in log["lodging_city"]] and h["id"] not in log["lodging_standard"]:
                log["lodging_standard"].append(h["id"])

    # the BOAT_RULES islands' gateway: the road hub nearest the terminal
    for h in hubs:
        if isinstance(h.get("boat_from"), tuple):
            terminal = h["boat_from"]
            roads = [
                (km_between(terminal[0], terminal[1], g["latitude"], g["longitude"]), g["id"])
                for g in hubs
                if not g["fly_only"] and not g.get("boat_from")
            ]
            h["boat_from"] = min(roads)[1]
            log["boat_gateways"].append(
                {"id": h["id"], "gateway": h["boat_from"], "km_terminal_to_base": round(min(roads)[0], 1)}
            )
    # every boat island's gateway is a hub that is not itself reached by boat (fl-key-west for the Tortugas is the
    # base the site check keeps there)
    by_id = {h["id"]: h for h in hubs}
    for h in hubs:
        if h.get("boat_from") and (h["boat_from"] not in by_id or by_id[h["boat_from"]].get("boat_from")):
            raise SystemExit(
                "{}: its boat gateway {} is not a hub (or is itself reached by boat)".format(h["id"], h["boat_from"])
            )
    # the catalog, by region then id
    hubs.sort(key=lambda h: (h["region"] or "", h["id"]))
    about = (
        "The ABA Area hubs (made by pipeline/hubs/make_catalog.py). A hotspot belongs to the "
        "nearest hub base within radius_km. Bases were placed by greedy maximum coverage at 100 km; the pinned hubs "
        "(pipeline/hubs/hub_layout.py PINNED) are kept as they were. fly_only: no road access (islands, bush Alaska). "
        "access_cost_dollars: an extra cost per visit, ASSUMED placeholders used only without price tables "
        "(prices/access_costs.csv replaces them). boat_from / boat_hours: the hub is reached by boat from that hub (C.54)."
    )
    with open(CATALOG_OUT, "w", encoding="utf-8") as f:
        json.dump({"_about": about, "radius_km": RADIUS_KM, "hubs": hubs}, f, indent=1, ensure_ascii=False)
        f.write("\n")
    ids = [h["id"] for h in hubs]
    write_csv(
        os.path.join(PRICES_OUT, "hub_places.csv"),
        ["hub_id", "state", "city", "county"],
        [[places[i]["hub_id"], places[i]["state"], places[i]["city"], places[i]["county"]] for i in ids if i in places],
    )
    write_csv(
        os.path.join(PRICES_OUT, "hub_places_oconus.csv"),
        ["hub_id", "area", "location", "note"],
        [
            [oconus[i]["hub_id"], oconus[i]["area"], oconus[i]["location"], oconus[i]["note"]]
            for i in ids
            if i in oconus
        ],
    )
    airport_rows = {row["iata"]: row for row in read_csv(OLD_AIRPORTS)}
    added = []
    for code in sorted({h["airport"] for h in hubs}):
        if code not in airport_rows:
            a = new_airports[code]
            airport_rows[code] = {"iata": code, "latitude": a["lat"], "longitude": a["lon"], "name": a["name"]}
            added.append(code)
    write_csv(
        AIRPORTS_OUT,
        ["iata", "latitude", "longitude", "name"],
        [[r["iata"], r["latitude"], r["longitude"], r["name"]] for code, r in sorted(airport_rows.items())],
    )

    # each pinned hub under the new catalog: its checklists and the nearest other base
    bases_xyz = unit(numpy.array([h["latitude"] for h in hubs]), numpy.array([h["longitude"] for h in hubs]))
    hub_of, km_of = nearest(xyz, bases_xyz)
    inside = km_of <= RADIUS_KM
    sizes = numpy.bincount(hub_of[inside], weights=w[inside], minlength=len(hubs))
    pinned_table = []
    kinds = {r["id"]: r["kind"] for r in log["hubs"]}
    for number, hub in enumerate(hubs):
        if hub["id"] not in PINNED:
            continue
        others = [
            (km_between(hub["latitude"], hub["longitude"], h["latitude"], h["longitude"]), h["id"])
            for h in hubs
            if h["id"] not in PINNED
        ]
        km, other = min(others)
        pinned_table.append(
            {
                "id": hub["id"],
                "checklists": int(sizes[number]),
                "hotspots": int((inside & (hub_of == number)).sum()),
                "nearest_unpinned": other,
                "nearest_unpinned_kind": kinds.get(other),
                "km": round(km, 1),
            }
        )
    removed = sorted(hub["id"] for hub in old_unpinned if hub["id"] not in ids)
    report = {
        "hubs": len(hubs),
        "pinned": len(pinned),
        "reused": len(reused),
        "new": len(bases) - len(reused),
        "removed": removed,
        "airports_added": added,
        "share_within_cap": float(w[inside].sum() / w.sum()),
        "share_within_100km": float(w[km_of <= 100].sum() / w.sum()),
        "checklists_per_hub": {
            str(p): int(v)
            for p, v in zip((0, 10, 25, 50, 75, 90, 100), numpy.percentile(sizes, [0, 10, 25, 50, 75, 90, 100]))
        },
        "pinned_table": pinned_table,
        **{key: value for key, value in log.items()},
    }
    report["hub_sizes"] = {hub["id"]: int(sizes[n]) for n, hub in enumerate(hubs)}
    print(
        "{} hubs: {} pinned, {} reused, {} new; {} old hubs removed; {} id collisions{}".format(
            len(hubs),
            len(pinned),
            len(reused),
            len(bases) - len(reused),
            len(removed),
            len(log["id_collisions"]),
            (" (" + ", ".join(log["id_collisions"]) + ")") if log["id_collisions"] else "",
        )
    )
    print(
        "merged into a pinned hub: {}; new bases merged: {}; moved to a hotspot (no hotspot within {:.0f} km): {}".format(
            len(log["merged_into_pinned"]), len(log["merged_new"]), LAND_KM, len(log["moved_to_a_hotspot"])
        )
    )
    print(
        "usable checklists within {} km of a base: {:.2%}; within 100 km: {:.2%}".format(
            RADIUS_KM, report["share_within_cap"], report["share_within_100km"]
        )
    )
    print(
        "fly-only new hubs: {}; airports added to {}: {}".format(
            sum(1 for r in log["hubs"] if r.get("fly_only")), AIRPORTS_OUT, " ".join(added) or "none"
        )
    )
    print("removed: {}".format(", ".join(removed)))
    absent = [hub_id for hub_id in NEW_SITES if hub_id not in ids]
    if absent:
        print(
            "NEW_SITES with no hub (a base of their region within the site check's km already): {}".format(
                ", ".join(absent)
            )
        )
    unused = sorted(set(NAME_FIXES) - rule_ids)
    if unused:
        print("NAME_FIXES for no base of this layout: {}".format(", ".join(unused)))
    stale = (
        [k for k in AIRPORT_FIXES if k not in ids]
        + [k for k in ROAD_DECISIONS if k not in ids]
        + [k for k in OCONUS_FIXES if k not in ids]
    )
    if stale:
        print("AIRPORT_FIXES, ROAD_DECISIONS or OCONUS_FIXES for no hub: {}".format(", ".join(stale)))
    if args.report:
        with open(args.report, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=1, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
