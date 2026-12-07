"""Tables for the day planner near a home in an area without regional tables of its own.

The folder has the format the day planner reads (inputs.load_tables, situation.read_situation) and is made from the
continental model's hub tables for the area's hubs (bigbird/website/home_areas.py, areas with "how": "hubs"). The week's
outings near such a home are then planned by the same planner, screens and words as the Bay Area's, which keeps its
own regional tables. The detection probabilities are those of report Sec. 3.1, read through
continental.model.hub_planning_tables.

build_area_tables writes:

- hotspots: the AREA_HOTSPOTS busiest hotspots (by training checklists) over the area's hubs, about as many as the Bay
  Area tables, so the outing list takes about as long to build.
- chances: each hub's planning tables without its rare and alert-only species, with the selection discount of thin
  hotspot-weeks, for a visit of VISIT_HOURS.
- species: every species of the area's hubs in eBird's order (by genus, as in bigbird/website/families.csv), so the
  pickers keep families together. Names are the regional planner's (names.to_regional).
- alerts.json: the rare-bird model (Sec. 3.3) with the continental model's stay types and report rates, the area's
  rare species with their arrivals summed over its hubs, and arrivals spread over the hotspots by their checklists.
- metadata.json: what the folder was made from, so a rebuilt continental model rebuilds it (ensure_area_tables).

The folder goes under the website's areas folder (data/areas/<area id>/, never committed because it holds hotspot
names). Road times come from the estimated drive (bigbird/estimated_travel.py), one matrix per home in
<area folder>/travel/<home id>/.
"""

import datetime
import json
import os
import shutil
import threading
from types import SimpleNamespace

import numpy

from bigbird.continental.model import alert_only_species, excluded_ids, has_tables, hub_folder, hub_planning_tables
from bigbird.estimated_travel import write_home_matrix
from bigbird.inputs import NUMBER_OF_WEEKS, Tables, home_location_id, read_csv_rows, read_json, save_tables, write_json
from bigbird.names import to_regional

AREA_HOTSPOTS = 320  # hotspots kept in an area's tables (the Bay Area tables have 313)
VISIT_HOURS = 1.5  # the visit length the chances are for: the website's default hours at each stop
AREA_TABLES_VERSION = 1  # raise when what the area tables hold changes, so saved ones are made again
HOMES_KEPT = 20  # homes' estimated matrices kept in an area's travel folder; the oldest are dropped
FAMILIES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "website", "families.csv")
_lock = threading.Lock()


def excluded_list():
    """The file of hotspots a birder can't use (website.year_plan.EXCLUDED_HOTSPOTS), or None when there is none.

    Their chances are 0 near home as on trips (model.hub_planning_tables).
    """
    from bigbird.website.year_plan import EXCLUDED_HOTSPOTS  # imported here so the library does not load the website

    return EXCLUDED_HOTSPOTS if os.path.exists(EXCLUDED_HOTSPOTS) else None


def sources_signature(continental_folder, hub_ids):
    """A cheap signature of what the area's tables are made from: the source files' sizes and times of change."""
    signature = [AREA_TABLES_VERSION, AREA_HOTSPOTS, VISIT_HOURS, ["families.csv", os.path.getsize(FAMILIES_FILE)]]
    excluded = excluded_list()
    if excluded is not None:
        signature.append(["excluded", os.path.getsize(excluded), os.path.getmtime(excluded)])
    filename = os.path.join(continental_folder, "alerts.json")
    if os.path.exists(filename):
        signature.append(["alerts.json", os.path.getsize(filename), os.path.getmtime(filename)])
    for hub_id in hub_ids:
        for name in [
            "detection_probabilities.npy",
            "hotspots.csv",
            "species.csv",
            "rare_species.json",
            "checklist_counts.npy",
        ]:
            filename = os.path.join(hub_folder(continental_folder, hub_id), name)
            if os.path.exists(filename):
                signature.append([hub_id, name, os.path.getsize(filename), os.path.getmtime(filename)])
    return json.loads(json.dumps(signature))


def taxonomic_order(names, scientific):
    """Names sorted by genus in eBird's order, given {name: scientific name}.

    A genus not in families.csv goes last; within a genus the names keep the order given.
    """
    rank = {row["genus"]: number for number, row in enumerate(read_csv_rows(FAMILIES_FILE))}

    def genus_rank(name):
        genus = (scientific.get(name) or "").split()[:1]
        return rank.get(genus[0], len(rank)) if genus else len(rank)

    return sorted(names, key=genus_rank)


def build_area_tables(continental_folder, area, folder, hotspot_limit=AREA_HOTSPOTS):
    """Makes an area's tables folder from the continental model folder and returns it; area is {"id", "hubs"}."""
    hub_ids = [hub_id for hub_id in area["hubs"] if has_tables(continental_folder, hub_id)]
    if not hub_ids:
        raise ValueError("no hub tables for {} in {}".format(area["id"], continental_folder))
    # the busiest hotspots over the area's hubs (each hotspot is in one hub; a repeated one is kept once)
    candidates = []
    for hub_id in hub_ids:
        for number, row in enumerate(
            read_csv_rows(os.path.join(hub_folder(continental_folder, hub_id), "hotspots.csv"))
        ):
            candidates.append((-float(row["number_of_checklists"]), row["locality_id"], hub_id, number))
    excluded = excluded_list()
    kept, seen = (
        [],
        set(excluded_ids(excluded) if excluded else ()),
    )  # a hotspot a birder can't use is never one of them
    for _checklists, locality_id, hub_id, row in sorted(candidates):
        if locality_id not in seen and len(kept) < hotspot_limit:
            seen.add(locality_id)
            kept.append((hub_id, row))
    # every species of the area's hubs, rare ones included (the pickers list them), in eBird's order
    species_rows = {}
    lists = []
    for hub_id in hub_ids:
        rows = read_csv_rows(os.path.join(hub_folder(continental_folder, hub_id), "species.csv"))
        lists.append([row["common_name"] for row in rows])
        for row in rows:
            species_rows.setdefault(row["common_name"], row["scientific_name"])
    names = taxonomic_order(list(dict.fromkeys(name for names in lists for name in names)), species_rows)
    column_of = {name: number for number, name in enumerate(names)}
    alert_only = alert_only_species(continental_folder)
    visits = SimpleNamespace(
        selection_discount=True, hours_birding_per_visit=VISIT_HOURS, excluded_hotspots=excluded_list()
    )
    probabilities = numpy.zeros((len(kept), NUMBER_OF_WEEKS, len(names)), dtype=numpy.float32)
    counts = numpy.zeros((len(kept), NUMBER_OF_WEEKS))
    hotspots = [None] * len(kept)
    planned = set()  # species with a chance at some hub of the area after its rare ones are taken out
    for hub_id in hub_ids:
        rows = [(place, row) for place, (hub, row) in enumerate(kept) if hub == hub_id]
        tables = hub_planning_tables(continental_folder, hub_id, alert_only, visits)
        planned.update(tables.species_names())
        if not rows:
            continue
        columns = numpy.array([column_of[name] for name in tables.species_names()], dtype=int)
        places = numpy.array([place for place, row in rows], dtype=int)
        table_rows = numpy.array([row for place, row in rows], dtype=int)
        block = numpy.asarray(tables.probabilities[table_rows], dtype=numpy.float32)  # (rows, weeks, hub species)
        probabilities[numpy.ix_(places, numpy.arange(NUMBER_OF_WEEKS), columns)] = block
        counts[places] = tables.checklist_counts[table_rows]
        for place, row in rows:
            hotspot = tables.hotspots[row]
            hotspots[place] = {
                key: hotspot[key]
                for key in ["locality_id", "name", "county", "latitude", "longitude", "number_of_checklists"]
            }
        del tables, block
    species = [{"common_name": to_regional(name), "scientific_name": species_rows[name]} for name in names]
    sources = sources_signature(continental_folder, hub_ids)
    metadata = {
        "source": "eBird Basic Dataset, through the continental model's hub tables (bigbird/area_tables.py)",
        "area": area["id"],
        "hubs": hub_ids,
        "continental_folder": os.path.abspath(continental_folder),
        "hotspots": "the {} busiest over the area's hubs".format(len(kept)),
        "chances": "hub planning tables: rare and alert-only species out, selection discount, a {} h visit".format(
            VISIT_HOURS
        ),
        "made_on": datetime.date.today().isoformat(),
        "sources": sources,
    }
    building = folder + ".building"
    shutil.rmtree(building, ignore_errors=True)
    save_tables(Tables(probabilities, counts, hotspots, species, metadata), building)
    alerts = area_alerts(
        continental_folder, hub_ids, hotspots, [name for name in names if name not in planned], alert_only
    )
    alerts["rare_species"] = to_regional(alerts["rare_species"])
    write_json(os.path.join(building, "alerts.json"), alerts)
    # the new folder replaces the old one whole (its outing lists and homes' matrices were made from the old tables)
    if os.path.exists(folder):
        shutil.rmtree(folder)
    os.replace(building, folder)
    return folder


def area_alerts(continental_folder, hub_ids, hotspots, rare_here, alert_only):
    """The area's rare-bird model, in the alerts.json format bigbird/alerts.py reads.

    Args:
        rare_here: the area's species with no chance at any of its hubs.
        alert_only: species rare everywhere.
    """
    continental = read_json(os.path.join(continental_folder, "alerts.json"))
    by_name = {rare["common_name"]: rare for rare in continental["rare_species"]}
    rare_species, weeks = [], numpy.zeros(NUMBER_OF_WEEKS)
    for name in list(rare_here) + [name for name in alert_only if name not in rare_here]:
        rare = by_name.get(name, {})
        arrivals = sum(float((rare.get("arrivals_per_year") or {}).get(hub_id, 0.0)) for hub_id in hub_ids)
        if arrivals <= 0 and name not in rare_here:
            continue  # an alert-only species never reported in the area
        rare_species.append({"common_name": name, "arrivals_per_year": round(arrivals, 4)})
        if arrivals > 0 and rare.get("arrival_week_weights"):
            shares = numpy.asarray(rare["arrival_week_weights"], dtype=float)
            weeks += arrivals * shares / max(shares.sum(), 1e-12)
    values = {
        key: continental[key]
        for key in ["detection_probability", "report_probability", "daily_report_probability", "stay_types"]
        if key in continental
    }
    values.update(
        {
            "measured_from_data": [
                "stay_types",
                "report_probability",
                "daily_report_probability (all hubs)",
                "arrivals_per_year (the area's hubs)",
            ],
            "assumed": ["detection_probability", "hotspot_weights (a hotspot's checklists)"],
            "rare_species": rare_species,
            "hotspot_weights": {hotspot["locality_id"]: float(hotspot["number_of_checklists"]) for hotspot in hotspots},
        }
    )
    if weeks.sum() > 0:
        values["arrival_week_weights"] = [round(float(share), 6) for share in weeks / weeks.sum()]
    return values


def ensure_area_tables(continental_folder, area, areas_folder):
    """The area's tables folder, built now when it is missing or was made from other hub tables."""
    folder = os.path.join(areas_folder, area["id"])
    with _lock:
        metadata_file = os.path.join(folder, "metadata.json")
        hub_ids = [hub_id for hub_id in area["hubs"] if has_tables(continental_folder, hub_id)]
        if os.path.exists(metadata_file) and os.path.exists(os.path.join(folder, "alerts.json")):
            if read_json(metadata_file).get("sources") == sources_signature(continental_folder, hub_ids):
                return folder
        os.makedirs(areas_folder, exist_ok=True)
        return build_area_tables(continental_folder, area, folder)


def home_travel_folder(area_tables_folder, home):
    """<area folder>/travel/<home id>, with the home rounded to about 1 km as for road times."""
    return os.path.join(area_tables_folder, "travel", home_location_id(home[0], home[1]).replace(":", "_"))


def ensure_home_travel(area_tables_folder, home):
    """Writes the home's estimated matrix when missing, drops the oldest homes beyond HOMES_KEPT, returns the folder."""
    folder = home_travel_folder(area_tables_folder, home)
    with _lock:
        hotspots = read_csv_rows(os.path.join(area_tables_folder, "hotspots.csv"))
        write_home_matrix(folder, hotspots, home)
        os.utime(folder)
        parent = os.path.dirname(folder)
        homes = sorted((os.path.join(parent, name) for name in os.listdir(parent)), key=os.path.getmtime, reverse=True)
        for old in homes[HOMES_KEPT:]:
            shutil.rmtree(old, ignore_errors=True)
    return folder
