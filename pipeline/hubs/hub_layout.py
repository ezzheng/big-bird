"""Where the hub bases go (Sec. 2.1, the 366 continental hubs), from the hotspot list hotspot_pass.py writes.

Usage:
    python -m pipeline.hubs.hub_layout hotspots.csv OUTDIR [--radius 100] [--target 0.97] [--cap 150]

Coverage is the share of usable 2016-2024 checklists (at well-named eBird hotspots) within --radius of some base.
The steps:

1. The PINNED hubs are kept exactly as they are in the 106-hub catalog (--catalog), with the FIXED_BASES.
2. No new bases in fly-only areas: every cell whose nearest pinned hub is fly_only and within --cap (ISLAND_KM for
   the Tortugas and Saint-Pierre) counts as covered, so those hotspots go to the pinned fly-only hub.
3. The fill is greedy maximum coverage: candidate bases are the busiest ~10 km cells, and each step adds the base
   that covers the most still-uncovered checklists within --radius, until --target is reached.
4. The refinement (weighted Lloyd) moves every unfixed base to where its hotspots are.
5. The distance step adds bases where they most shorten the drive to a base, while each saves at least
   DISTANCE_MIN_GAIN checklist-km, and the layout is refined again.
6. The site check makes sure each famous site has a base of its region within SITE_KM; a site without one gets a
   fixed base and everything runs again.

Writes OUTDIR/layout.json (each base's coordinates, the checklists and hotspots it gets when every hotspot goes
to its nearest base within --cap, the checklists within --radius, and its most common states and counties;
make_catalog.py reads it), OUTDIR/layout_results.json (summary numbers) and OUTDIR/layout_chosen.npz. The npz
holds every hotspot's coordinates, so keep OUTDIR out of git.
"""

import argparse
import csv
import json
import math
import os
import sys
from collections import defaultdict

import numpy

HERE = os.path.dirname(os.path.abspath(__file__))
OLD_CATALOG = os.path.join(HERE, "catalog_106", "aba_hubs.json")  # the 106 hand-placed hubs, a frozen copy
EARTH_KM = 6371.0088
# The pinned hubs, kept exactly (id, coordinates, airport, flags and price rows); make_catalog.py reads this list.
# ca-bay-area is not pinned: the base nearest its old place keeps its id (make_catalog.py KEEP_IDS).
PINNED = [
    # fly-only or with an access cost (16)
    "ak-nome",
    "ak-gambell",
    "ak-st-paul",
    "ak-utqiagvik",
    "ak-adak",
    "ak-unalaska",
    "ak-juneau",
    "hi-oahu",
    "hi-kauai",
    "hi-maui",
    "hi-hawaii",
    "hi-kona",
    "mb-churchill",
    "nl-st-johns",
    "pm-saint-pierre",
    "fl-dry-tortugas",
    # the Alaska road hubs (5): the fill alone leaves interior Alaska mostly uncovered
    "ak-anchorage",
    "ak-kenai",
    "ak-homer",
    "ak-fairbanks",
    "ak-denali",
]
# The fly-only area of a pinned fly-only hub is every cell within --cap of it, but these are small islands next to
# road country (the Keys, the Burin Peninsula), so their area is ISLAND_KM.
ISLAND_KM = {"fl-dry-tortugas": 30.0, "pm-saint-pierre": 30.0}
# The site check: famous birding sites that must each have a base within SITE_KM after the refinement, at their
# coordinates in the 106-hub catalog. A site without one gets a fixed base there and the refinement runs again;
# make_catalog.py then gives a base within REUSE_KM the old hub's id and name. fl-key-west is also the Dry Tortugas'
# boat gateway (make_catalog.py EXTRA_FIELDS).
SITE_CHECK = [
    "on-point-pelee",
    "nj-cape-may",
    "oh-magee-marsh",
    "mi-whitefish-point",
    "tx-big-bend",
    "tx-rio-grande",
    "tx-brownsville",
    "al-dauphin-island",
    "az-southeast",
    "la-cameron",
    "fl-key-west",
    "fl-everglades",
    "qc-tadoussac",
    "or-malheur",
    "ca-salton-sea",
    "nd-prairie-potholes",
    "ne-platte",
    "mi-grayling",  # Kirtland's Warbler (the Huron NF tour hotspots were 70-95 km from a base)
    "ny-adirondacks",  # boreal specialties (its hotspots went to vt-chittenden across Lake Champlain)
    "mt-glacier",  # White-tailed Ptarmigan at Logan Pass (the nearest base was ab-waterton, ~100 km)
    "nv-ruby-mountains",
]  # Himalayan Snowcock (ABA code 2), recorded only here: the nearest base was id-jerome, 196 km
SITE_KM = 40.0
# Where a site is checked when the old catalog's coordinates are not the site (mt-glacier's were Kalispell, 71 km from
# Logan Pass) or the site is new: id -> (latitude, longitude, why).
SITE_POINTS = {
    "mt-glacier": (48.50, -113.99, "West Glacier, by Apgar at the park's west entrance (Logan Pass is about 35 km on)"),
    "nv-ruby-mountains": (40.56, -115.38, "the Island Lake trailhead at the top of Lamoille Canyon"),
}
# Sites not in the 106-hub catalog: id -> (region, name), checked at their SITE_POINTS point; make_catalog.py gives
# the base fixed there this id and name. They hold ABA code-1/2 species recorded only at hotspots outside every hub.
NEW_SITES = {"nv-ruby-mountains": ("US-NV", "Ruby Mountains (Elko), NV")}
# Fixed bases across water. Hotspots go to the nearest base in a straight line, over water too; where that sends a
# shore's hotspots across a strait or a lake, a base is fixed on that shore: name -> (latitude, longitude, why).
FIXED_BASES = {
    "Victoria, BC": (
        48.45,
        -123.37,
        "Vancouver Island's south end; else its hotspots go to a base in the strait "
        "with the Olympic Peninsula's (reached by boat from bc-vancouver)",
    ),
    "Port Angeles, WA": (48.11, -123.43, "the Olympic Peninsula's north shore to Neah Bay; else it goes to Victoria"),
    "San Juan Islands, WA": (
        48.53,
        -123.00,
        "else they go to Victoria, in Canada across Haro Strait (reached by boat " "from Anacortes); at Friday Harbor",
    ),
    "Skagit Flats and Anacortes, WA": (
        48.42,
        -122.45,
        "the mainland shore across from the San Juans; else it goes to the " "San Juan base across Rosario Strait",
    ),
    "Riverhead, NY": (40.92, -72.66, "eastern Long Island; else it goes to New Haven across Long Island Sound"),
    "New Haven, CT": (
        41.29,
        -72.80,
        "Connecticut's shore; else it goes to the Riverhead base across Long Island Sound",
    ),
    "Sandusky Bay, OH": (
        41.42,
        -82.55,
        "Ohio's Lake Erie shore from Lorain to Port Clinton; else it goes to Point Pelee " "across the lake",
    ),
    "Buffalo and Niagara, NY": (42.93, -78.90, "else Buffalo and the Niagara River go to Toronto across Lake Ontario"),
    "Tadoussac, QC": (
        48.14,
        -69.72,
        "the old hub's place on the north shore; else the base is on the south shore across "
        "the St. Lawrence (25 km of water, a ferry)",
    ),
    "Lewes, DE": (38.78, -75.15, "Cape Henlopen and Prime Hook; else they go to Cape May across Delaware Bay"),
    "Bombay Hook, DE": (39.20, -75.55, "Bombay Hook and Little Creek; else they go to Cape May across Delaware Bay"),
    "Burlington, VT": (
        44.47,
        -73.21,
        "Lake Champlain's Vermont shore; else it goes to the Adirondack base across the lake",
    ),
    "Sturgeon Bay, WI": (
        44.83,
        -87.38,
        "Door County and Marinette; else they go to Benzie County, MI across Lake Michigan",
    ),
    "Long Point, ON": (
        42.62,
        -80.45,
        "Long Point Bird Observatory; else the point goes to Chautauqua, NY across Lake Erie",
    ),
}
# The distance step. The coverage fill stops at --target within --radius, so a dense area next to another base never
# gets its own (Baltimore, 50 km from the DC base). After a refinement, bases are added one at a time, each the
# candidate cell that most reduces the sum of checklists x km to the nearest base (at most --cap), while that reduction
# is at least DISTANCE_MIN_GAIN (about 40,000 checklists each brought 50 km closer), up to DISTANCE_MAX_BASES.
DISTANCE_MIN_GAIN = 2_000_000
DISTANCE_MAX_BASES = 120
# The refinement (weighted Lloyd): every base that is not fixed moves to the checklist-weighted centroid of the
# hotspots it gets, REFINE_ITERATIONS times or until no base moves REFINE_TOL_KM. The greedy fill often puts a base
# between two cities; every day of a stay is an outing from the base, so the base belongs where its birding is.
REFINE_ITERATIONS = 15
REFINE_TOL_KM = 1.0
MARKS = [0.80, 0.90, 0.95, 0.97, 0.98, 0.99]


def unit(lat, lon):
    phi, lam = numpy.radians(lat), numpy.radians(lon)
    return numpy.stack([numpy.cos(phi) * numpy.cos(lam), numpy.cos(phi) * numpy.sin(lam), numpy.sin(phi)], axis=-1)


def cos_of(km):
    return math.cos(km / EARTH_KM)


def within(points, bases, km, chunk=20000):
    """Whether each point (unit vectors) is within km of any base."""
    out = numpy.zeros(len(points), dtype=bool)
    if len(bases) == 0:
        return out
    limit = cos_of(km)
    for start in range(0, len(points), chunk):
        out[start : start + chunk] = (points[start : start + chunk] @ bases.T >= limit).any(axis=1)
    return out


def nearest(points, bases, chunk=20000):
    """Each point's nearest base and the km to it."""
    hub = numpy.empty(len(points), dtype=int)
    dot = numpy.empty(len(points))
    for start in range(0, len(points), chunk):
        d = points[start : start + chunk] @ bases.T
        hub[start : start + chunk] = d.argmax(axis=1)
        dot[start : start + chunk] = d.max(axis=1)
    return hub, numpy.arccos(numpy.clip(dot, -1, 1)) * EARTH_KM


def first_within(points, bases, km, chunk=20000):
    """Each point's lowest base number within km (len(bases) if none), for the coverage of every prefix of bases."""
    out = numpy.full(len(points), len(bases), dtype=int)
    limit = cos_of(km)
    for start in range(0, len(points), chunk):
        close = points[start : start + chunk] @ bases.T >= limit
        out[start : start + chunk] = numpy.where(close.any(axis=1), close.argmax(axis=1), len(bases))
    return out


def cells_of(lat, lon, w, cell_km=10.0):
    """Weighted centroids of a ~cell_km grid: (latitudes, longitudes, weights, the cell of each point)."""
    row = numpy.floor(lat / (cell_km / 111.0)).astype(int)
    col = numpy.floor(lon * numpy.cos(numpy.radians(lat)) / (cell_km / 111.0)).astype(int)
    key = row.astype(numpy.int64) * 1_000_000 + col
    uniq, inverse = numpy.unique(key, return_inverse=True)
    W = numpy.bincount(inverse, weights=w)
    clat = numpy.bincount(inverse, weights=w * lat) / W
    clon = numpy.bincount(inverse, weights=w * lon) / W
    return clat, clon, W, inverse


def greedy_fill(cell_xyz, cell_w, covered, km, candidates=4000, max_hubs=800):
    """Greedy maximum coverage: the cells picked as bases, in order, and the checklists each newly covered."""
    order = numpy.argsort(-cell_w * ~covered, kind="stable")[:candidates]
    order = order[cell_w[order] * ~covered[order] > 0]
    limit = cos_of(km)
    reach_f = numpy.zeros((len(order), len(cell_w)), dtype=numpy.float32)
    for start in range(0, len(order), 500):
        reach_f[start : start + 500] = cell_xyz[order[start : start + 500]] @ cell_xyz.T >= limit
    uncovered_w = (cell_w * ~covered).astype(numpy.float32)
    picks, gains = [], []
    for _ in range(max_hubs):
        gain = reach_f @ uncovered_w
        best = int(gain.argmax())
        if gain[best] <= 0:
            break
        picks.append(order[best])
        gains.append(float(gain[best]))
        uncovered_w[reach_f[best] > 0] = 0
    return picks, gains


def distance_fill(cell_xyz, cell_w, bases_xyz, cap_km, n, exclude, min_gain=0.0, candidates=4000, chunk=400):
    """The distance step's picks: (cell numbers, the reduction of checklists x km each brought), in order.

    exclude marks the cells that neither count nor take a base (the fly-only areas).
    """
    order = numpy.argsort(-cell_w * ~exclude, kind="stable")[:candidates]
    order = order[~exclude[order]]
    weight = (cell_w * ~exclude).astype(numpy.float32)
    current = numpy.minimum(nearest(cell_xyz, bases_xyz)[1], cap_km).astype(numpy.float32)
    cell32 = cell_xyz.astype(numpy.float32)
    picks, gains = [], []
    for _ in range(n):
        best, best_gain, best_km = None, 0.0, None
        for start in range(0, len(order), chunk):
            dot = cell32[order[start : start + chunk]] @ cell32.T
            km = numpy.arccos(numpy.clip(dot, -1, 1)) * numpy.float32(EARTH_KM)
            gain = (numpy.maximum(current[None, :] - km, 0) * weight[None, :]).sum(axis=1)
            j = int(gain.argmax())
            if gain[j] > best_gain:
                best, best_gain, best_km = int(order[start + j]), float(gain[j]), km[j]
        if best is None or best_gain < min_gain:
            break
        picks.append(best)
        gains.append(best_gain)
        current = numpy.minimum(current, best_km)
    return picks, gains


def kmeans_fixed(xyz, weights, fixed_xyz, k_free, iterations=40, seed=0, start=None, cap_km=None, tol_km=None):
    """Spherical weighted k-means in which the fixed centres never move.

    Args:
        start: the free centres to begin from (None: a k-means++ start).
        cap_km: a point farther than this from every centre belongs to none.
        tol_km: stop once no centre moves this much.

    Returns:
        The centres and the number of iterations run.
    """
    fixed_xyz = numpy.asarray(fixed_xyz).reshape(-1, 3)
    if start is None:
        rng = numpy.random.default_rng(seed)
        centres = [c for c in fixed_xyz]
        d_best = numpy.full(len(xyz), -2.0) if not centres else (xyz @ numpy.array(centres).T).max(axis=1)
        for _ in range(k_free):  # k-means++ start: far from the centres so far
            far = numpy.clip(1 - d_best, 0, None) * weights
            pick = rng.choice(len(xyz), p=far / far.sum())
            centres.append(xyz[pick])
            d_best = numpy.maximum(d_best, xyz @ xyz[pick])
        centres = numpy.array(centres)
    else:
        centres = numpy.concatenate([fixed_xyz, numpy.asarray(start).reshape(-1, 3)])
    n_fixed = len(fixed_xyz)
    done = 0
    for done in range(1, iterations + 1):  # noqa: B007 (returned below)
        hub, dist = nearest(xyz, centres)
        keep = dist <= cap_km if cap_km is not None else numpy.ones(len(xyz), dtype=bool)
        v = numpy.stack(
            [numpy.bincount(hub[keep], weights=xyz[keep, k] * weights[keep], minlength=len(centres)) for k in range(3)],
            axis=1,
        )
        norm = numpy.linalg.norm(v, axis=1)
        free = numpy.arange(len(centres)) >= n_fixed
        move = free & (norm > 0)
        new = centres.copy()
        new[move] = v[move] / norm[move, None]
        moved = numpy.arccos(numpy.clip((new * centres).sum(axis=1), -1, 1)) * EARTH_KM
        centres = new
        if tol_km is not None and moved.max() < tol_km:
            break
    return centres, done


def distance_numbers(xyz, w, bases_xyz, cap_km):
    """The checklist-weighted median km from a hotspot to its base (within cap_km), and shares within 30-100 km."""
    hub, dist = nearest(xyz, bases_xyz)
    inside = dist <= cap_km
    order = numpy.argsort(dist[inside], kind="stable")
    cumulative = numpy.cumsum(w[inside][order])
    median = dist[inside][order][numpy.searchsorted(cumulative, cumulative[-1] / 2)]
    out = {"median_km_to_base": round(float(median), 1)}
    for km in (30, 50, 100):
        out["share_within_{}km".format(km)] = round(float(w[dist <= km].sum() / w.sum()), 4)
    out["share_within_cap"] = round(float(w[inside].sum() / w.sum()), 4)
    return out


def site_distances(xyz, states, w, bases_xyz, site_xyz, site_regions):
    """Each site's km to the nearest base of its region (a base's region: the state of most checklists within 10 km)."""
    hub, dist = nearest(xyz, bases_xyz)
    close = dist <= 10.0
    weight = defaultdict(float)
    for i in numpy.flatnonzero(close):
        weight[(int(hub[i]), "PM" if states[i].startswith("PM") else states[i])] += w[i]
    best = {}
    for (j, state), value in weight.items():
        if value > best.get(j, ("", -1))[1]:
            best[j] = (state, value)
    out = []
    for k, region in enumerate(site_regions):
        own = [j for j in range(len(bases_xyz)) if best.get(j, ("", 0))[0] == region]
        if not own:
            out.append(numpy.inf)
            continue
        d = numpy.arccos(numpy.clip(bases_xyz[own] @ site_xyz[k], -1, 1)) * EARTH_KM
        out.append(float(d.min()))
    return numpy.array(out)


def to_lat_lon(points):
    return numpy.degrees(numpy.arcsin(numpy.clip(points[:, 2], -1, 1))), numpy.degrees(
        numpy.arctan2(points[:, 1], points[:, 0])
    )


def read_hotspots(filename):
    """The hotspots of hotspots.csv with a good name: a dict of lat, lon, w, state, county, name, locality_id."""
    with open(filename, encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r["bad_name"] == "0"]
    return {
        "lat": numpy.array([float(r["latitude"]) for r in rows]),
        "lon": numpy.array([float(r["longitude"]) for r in rows]),
        "w": numpy.array([float(r["checklists"]) for r in rows]),
        "state": [r.get("state", "") for r in rows],
        "county": [r["county"] for r in rows],
        "name": [r["name"] for r in rows],
        "locality_id": [r["locality_id"] for r in rows],
    }


def top_labels(labels, w, members, n=3):
    """The most common labels by checklists over the points in members: [(value, share), ...]."""
    counts = defaultdict(float)
    for i in numpy.flatnonzero(members):
        counts[labels[i]] += w[i]
    total = sum(counts.values()) or 1.0
    return [
        (value, round(count / total, 3)) for value, count in sorted(counts.items(), key=lambda x: (-x[1], x[0]))[:n]
    ]


def pinned_hubs(catalog=OLD_CATALOG, ids=PINNED):
    """The catalog entries of the pinned hubs (or other ids), in that order."""
    with open(catalog, encoding="utf-8") as f:
        by_id = {hub["id"]: hub for hub in json.load(f)["hubs"]}
    missing = [hub_id for hub_id in ids if hub_id not in by_id]
    if missing:
        raise SystemExit("hubs not in {}: {}".format(catalog, ", ".join(missing)))
    return [by_id[hub_id] for hub_id in ids]


def site_entries(catalog=OLD_CATALOG):
    """The sites of the site check in SITE_CHECK order, each at its SITE_POINTS point if it has one."""
    old = {h["id"]: h for h in pinned_hubs(catalog, [hub_id for hub_id in SITE_CHECK if hub_id not in NEW_SITES])}
    sites = []
    for hub_id in SITE_CHECK:
        h = (
            dict(old[hub_id])
            if hub_id in old
            else {"id": hub_id, "region": NEW_SITES[hub_id][0], "name": NEW_SITES[hub_id][1]}
        )
        if hub_id in SITE_POINTS:
            h["latitude"], h["longitude"] = SITE_POINTS[hub_id][:2]
        sites.append(h)
    return sites


def choose_layout(spots, pinned, sites, radius_km, target, cap_km):
    """The chosen layout (see the module docstring): (summary, bases, arrays for layout_chosen.npz)."""
    lat, lon, w = spots["lat"], spots["lon"], spots["w"]
    xyz = unit(lat, lon)
    total = w.sum()
    clat, clon, cw, cell = cells_of(lat, lon, w)
    cxyz = unit(clat, clon)
    pinned_xyz = unit(numpy.array([h["latitude"] for h in pinned]), numpy.array([h["longitude"] for h in pinned]))
    fly_only = numpy.array([bool(h.get("fly_only")) for h in pinned])
    area_km = numpy.array([ISLAND_KM.get(h["id"], cap_km) for h in pinned])
    # the fly-only areas: cells (and hotspots) whose nearest pinned hub is fly-only and within the cap (ISLAND_KM)
    near_cell, km_cell = nearest(cxyz, pinned_xyz)
    fly_cells = fly_only[near_cell] & (km_cell <= area_km[near_cell])
    near_spot, km_spot = nearest(xyz, pinned_xyz)
    fly_spots = fly_only[near_spot] & (km_spot <= area_km[near_spot])
    site_xyz = unit(numpy.array([h["latitude"] for h in sites]), numpy.array([h["longitude"] for h in sites]))
    extra = list(FIXED_BASES)
    extra_lat = numpy.array([FIXED_BASES[name][0] for name in extra])
    extra_lon = numpy.array([FIXED_BASES[name][1] for name in extra])
    extra_xyz = unit(extra_lat, extra_lon).reshape(-1, 3)

    # The fill from the fixed bases (pinned, FIXED_BASES, the sites added so far) to the target
    def fill(fixed_xyz):
        n = len(fixed_xyz)
        picks, gains = greedy_fill(cxyz, cw, within(cxyz, fixed_xyz, radius_km) | fly_cells, radius_km)
        bases_xyz = numpy.concatenate([fixed_xyz, cxyz[picks] if picks else numpy.zeros((0, 3))])
        # exact coverage of every prefix, on the hotspots: within the radius of a base, or in a fly-only area
        first = first_within(xyz, bases_xyz, radius_km)
        first = numpy.where(fly_spots, numpy.minimum(first, n - 1), first)
        by_count = numpy.bincount(first, weights=w, minlength=len(bases_xyz) + 1)[: len(bases_xyz)]
        share = numpy.cumsum(by_count) / total  # share[k]: the first k + 1 bases
        enough = numpy.flatnonzero(share[n - 1 :] >= target)
        if len(enough) == 0:
            raise SystemExit("the fill stops at {:.1%}, under the target {:.0%}".format(share[-1], target))
        marks = []
        for mark in MARKS:
            reached = numpy.flatnonzero(share[n - 1 :] >= mark)
            marks.append(
                {
                    "share": mark,
                    "new_hubs": int(reached[0]) if len(reached) else None,
                    "total_hubs": int(reached[0]) + n if len(reached) else None,
                }
            )
        return bases_xyz[n : n + int(enough[0])], gains, marks, float(share[n - 1])

    # the fill, the refinement, then the site check: a site with no base within SITE_KM gets a fixed base at its
    # coordinates, and the fill and the refinement run again with it, until every site has one
    pinned_start_share = None
    added, rounds = [], []

    def refine(fixed_xyz, free_xyz):
        return kmeans_fixed(
            xyz,
            w,
            fixed_xyz,
            len(free_xyz),
            iterations=REFINE_ITERATIONS,
            start=free_xyz,
            cap_km=cap_km,
            tol_km=REFINE_TOL_KM,
        )

    while True:
        fixed_xyz = numpy.concatenate([pinned_xyz, extra_xyz, site_xyz[added]])
        coverage_xyz, gains, marks, start_share = fill(fixed_xyz)
        if pinned_start_share is None:
            pinned_start_share = float(w[within(xyz, pinned_xyz, radius_km) | fly_spots].sum() / total)
        # the distance step, on the refined coverage bases (on the greedy ones, between two cities, its best picks are the
        # metro centres the refinement moves bases to anyway), while each pick saves DISTANCE_MIN_GAIN; then refine again
        first, _ = refine(fixed_xyz, coverage_xyz)
        coverage_refined = first[len(fixed_xyz) :]
        picks, distance_gains = distance_fill(
            cxyz, cw, first, cap_km, DISTANCE_MAX_BASES, fly_cells, min_gain=DISTANCE_MIN_GAIN
        )
        n_distance = len(picks)
        fill_xyz = numpy.concatenate([coverage_refined, cxyz[picks]]) if picks else coverage_refined
        refined, iterations = refine(fixed_xyz, fill_xyz)
        n_coverage = len(coverage_xyz)
        gains = list(gains[:n_coverage]) + distance_gains
        before = distance_numbers(xyz, w, numpy.concatenate([fixed_xyz, coverage_xyz]), cap_km)
        # a site's base is the nearest one in the site's own state or province (Cape May's is not the Lewes base)
        site_km = site_distances(xyz, spots["state"], w, refined, site_xyz, [h["region"] for h in sites])
        missing = [k for k in range(len(sites)) if site_km[k] > SITE_KM and k not in added]
        rounds.append(
            {
                "coverage_fill": n_coverage,
                "distance_step": n_distance,
                "distance_gains_checklist_km": [round(g) for g in distance_gains],
                "iterations": iterations,
                "sites_without_a_base": [sites[k]["id"] for k in missing],
            }
        )
        if not missing:
            break
        added += missing
    n_extra = len(pinned) + len(extra)
    n_fixed = n_extra + len(added)
    start_xyz = numpy.concatenate([coverage_xyz, cxyz[picks[:n_distance]]]) if n_distance else coverage_xyz
    moved = numpy.arccos(numpy.clip((refined[n_fixed:] * start_xyz).sum(axis=1), -1, 1)) * EARTH_KM
    after = distance_numbers(xyz, w, refined, cap_km)
    n_bases = len(refined)
    bases_lat, bases_lon = to_lat_lon(refined)
    bases_lat[: len(pinned)] = [h["latitude"] for h in pinned]  # exactly, not through the unit vectors
    bases_lon[: len(pinned)] = [h["longitude"] for h in pinned]
    bases_lat[len(pinned) : n_extra], bases_lon[len(pinned) : n_extra] = extra_lat, extra_lon
    bases_lat[n_extra:n_fixed] = [sites[k]["latitude"] for k in added]
    bases_lon[n_extra:n_fixed] = [sites[k]["longitude"] for k in added]
    hub, dist = nearest(xyz, refined)
    inside = dist <= cap_km
    in_radius = dist <= radius_km
    bases = []
    for j in range(n_bases):
        members = inside & (hub == j)
        fill = j - n_fixed
        entry = {
            "number": j,
            "pinned": PINNED[j] if j < len(pinned) else None,
            "fixed": extra[j - len(pinned)] if len(pinned) <= j < n_extra else None,
            "site": sites[added[j - n_extra]]["id"] if n_extra <= j < n_fixed else None,
            "latitude": round(float(bases_lat[j]), 4),
            "longitude": round(float(bases_lon[j]), 4),
            "step": ("coverage" if fill < n_coverage else "distance") if fill >= 0 else None,
            "fill_gain": round(gains[fill]) if fill >= 0 else None,
            "refinement_moved_km": round(float(moved[fill]), 1) if fill >= 0 else None,
            "checklists": int(w[members].sum()),
            "hotspots": int(members.sum()),
            "checklists_within_radius": int(w[members & in_radius].sum()),
            "states": top_labels(spots["state"], w, members),
            "counties": top_labels(["{}|{}".format(s, c) for s, c in zip(spots["state"], spots["county"])], w, members),
        }
        bases.append(entry)
    site_check = [
        {"id": h["id"], "km_to_nearest_base": round(float(site_km[k]), 1), "base_added": k in added}
        for k, h in enumerate(sites)
    ]
    summary = {
        "hotspots": len(w),
        "checklists": int(total),
        "cells": len(cw),
        "radius_km": radius_km,
        "cap_km": cap_km,
        "target": target,
        "pinned": len(pinned),
        "fill": n_coverage,
        "distance_step": n_distance,
        "distance_min_gain_checklist_km": DISTANCE_MIN_GAIN,
        "distance_last_gain_checklist_km": round(distance_gains[-1]) if distance_gains else None,
        "fixed_bases": len(extra),
        "site_bases_added": len(added),
        "new": n_bases - len(pinned),
        "hubs": n_bases,
        "fly_only_area_checklists": int(w[fly_spots].sum()),
        "share_within_radius": float(w[in_radius].sum() / total),
        "share_within_radius_or_fly_only_area": float(w[in_radius | fly_spots].sum() / total),
        "share_within_cap": float(w[inside].sum() / total),
        "pinned_start_share": pinned_start_share,
        "fixed_start_share": start_share,
        "marks": marks,
        "refinement": {
            "iterations_cap": REFINE_ITERATIONS,
            "tolerance_km": REFINE_TOL_KM,
            "rounds": rounds,
            "greedy": before,
            "refined": after,
            "moved_km_median": round(float(numpy.median(moved)), 1),
            "moved_km_p90": round(float(numpy.percentile(moved, 90)), 1),
        },
        "site_km": SITE_KM,
        "site_check": site_check,
    }
    return (
        summary,
        bases,
        {
            "lat": lat,
            "lon": lon,
            "w": w,
            "hub": hub,
            "inside": inside,
            "bases_lat": bases_lat,
            "bases_lon": bases_lon,
            "pinned": len(pinned),
        },
    )


def main(arguments=None):
    # numpy 2.1 with Apple's Accelerate warns "divide by zero / overflow encountered in matmul" on these products
    # although the results are finite and exact (checked against einsum), so those warnings are silenced.
    numpy.seterr(divide="ignore", over="ignore", invalid="ignore")
    parser = argparse.ArgumentParser(description="Hub layout: pinned hubs plus a greedy maximum-coverage fill")
    parser.add_argument("hotspots")
    parser.add_argument("out")
    parser.add_argument("--radius", type=float, default=100.0, help="placement radius, km")
    parser.add_argument("--target", type=float, default=0.97, help="share of checklists to cover at the radius")
    parser.add_argument("--cap", type=float, default=150.0, help="the catalog's radius_km: a hotspot's farthest base")
    parser.add_argument("--catalog", default=OLD_CATALOG, help="where the pinned hubs are read from")
    args = parser.parse_args(arguments)
    os.makedirs(args.out, exist_ok=True)
    spots = read_hotspots(args.hotspots)
    pinned = pinned_hubs(args.catalog)
    sites = site_entries(args.catalog)
    print(
        "{:,} hotspots, {:,} checklists; {} pinned hubs ({} fly-only)".format(
            len(spots["w"]), int(spots["w"].sum()), len(pinned), sum(bool(h.get("fly_only")) for h in pinned)
        )
    )
    summary, bases, arrays = choose_layout(spots, pinned, sites, args.radius, args.target, args.cap)
    print(
        "pinned alone: {:.1%} (within {:.0f} km, or in a fly-only area within {:.0f} km)".format(
            summary["pinned_start_share"], args.radius, args.cap
        )
    )
    for mark in summary["marks"]:
        print("  {:.0%}: {} new hubs, {} in all".format(mark["share"], mark["new_hubs"], mark["total_hubs"]))
    refinement = summary["refinement"]
    for name in ("greedy", "refined"):
        d = refinement[name]
        print(
            "{:8s} median hotspot to base {:.1f} km; within 30 km {:.1%}, 50 km {:.1%}, 100 km {:.1%}, the cap {:.2%}".format(
                name,
                d["median_km_to_base"],
                d["share_within_30km"],
                d["share_within_50km"],
                d["share_within_100km"],
                d["share_within_cap"],
            )
        )
    print(
        "refinement: {}; bases moved a median {} km (90th percentile {} km)".format(
            "; ".join(
                "fill {} + distance {} (the last saving {:,} checklist-km), {} iterations, sites without a base: {}".format(
                    r["coverage_fill"],
                    r["distance_step"],
                    (r["distance_gains_checklist_km"] or [0])[-1],
                    r["iterations"],
                    ", ".join(r["sites_without_a_base"]) or "none",
                )
                for r in refinement["rounds"]
            ),
            refinement["moved_km_median"],
            refinement["moved_km_p90"],
        )
    )
    for b in bases:
        if b.get("step") == "distance":
            print(
                "  distance base {}: saves {:,} checklist-km; now at {:.2f}, {:.2f}, {}".format(
                    b["number"],
                    b["fill_gain"],
                    b["latitude"],
                    b["longitude"],
                    b["counties"][0][0] if b["counties"] else "",
                )
            )
    for row in summary["site_check"]:
        print(
            "  site {:22s} nearest base {:5.1f} km{}".format(
                row["id"], row["km_to_nearest_base"], " (base added)" if row["base_added"] else ""
            )
        )
    print(
        "chosen: {} hubs ({} pinned + {} new); within {:.0f} km {:.2%}, with the fly-only areas {:.2%}, within the {:.0f} km "
        "cap {:.2%}".format(
            summary["hubs"],
            summary["pinned"],
            summary["new"],
            args.radius,
            summary["share_within_radius"],
            summary["share_within_radius_or_fly_only_area"],
            args.cap,
            summary["share_within_cap"],
        )
    )
    sizes = numpy.array([b["checklists"] for b in bases])
    q = numpy.percentile(sizes, [0, 10, 25, 50, 75, 90, 100])
    summary["checklists_per_hub_percentiles_0_10_25_50_75_90_100"] = [int(v) for v in q]
    summary["hubs_under_2000"] = int((sizes < 2000).sum())
    print(
        "checklists per hub p0/p10/p25/p50/p75/p90/p100: {}; under 2,000: {}".format(
            " / ".join("{:,}".format(int(v)) for v in q), summary["hubs_under_2000"]
        )
    )
    with open(os.path.join(args.out, "layout.json"), "w", encoding="utf-8") as f:
        json.dump({"summary": summary, "bases": bases}, f, indent=1)
    numpy.savez(os.path.join(args.out, "layout_chosen.npz"), **arrays)
    with open(os.path.join(args.out, "layout_results.json"), "w", encoding="utf-8") as f:
        json.dump({"layout": summary}, f, indent=1)


if __name__ == "__main__":
    sys.exit(main())
