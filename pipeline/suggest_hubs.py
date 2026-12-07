"""Suggests new hubs from the hotspots that belong to no hub.

Usage:
    python -m pipeline.suggest_hubs data/continental/aba_2016_2024 [--radius 120] [--top 25] [--min-checklists 2000]

build_hub_tables.py writes uncovered_hotspots.csv: every hotspot with at least 20 usable checklists that is farther
than its radius from every hub base. This finds where birders go that the catalog misses. It repeatedly takes the
busiest uncovered hotspots as candidate centres, scores each by the checklists within --radius km, keeps the best,
moves it to the checklist-weighted centre of those hotspots, and removes them. It stops when the best cluster has
fewer than --min-checklists checklists, or after --top clusters.

The output is a list of catalog entries (JSON) with the airport and region left empty, for a person to fill in and
to judge whether the place is somewhere a Big Year goes. Checklist counts measure where eBirders go, not where the
birds are: a rare-bird hotspot with few checklists (an island, a pelagic port) will not appear here and should be
added by hand.
"""

import argparse
import csv
import json
import math
import os
import re
import sys

import numpy

EARTH_KM = 6371.0088


def km_from(latitude, longitude, latitudes, longitudes):
    """Great-circle km from one point to many (haversine)."""
    phi_1, phi_2 = math.radians(latitude), numpy.radians(latitudes)
    d_phi = phi_2 - phi_1
    d_lambda = numpy.radians(longitudes - longitude)
    a = numpy.sin(d_phi / 2) ** 2 + math.cos(phi_1) * numpy.cos(phi_2) * numpy.sin(d_lambda / 2) ** 2
    return 2 * EARTH_KM * numpy.arcsin(numpy.sqrt(numpy.clip(a, 0, 1)))


def centre_of(latitudes, longitudes, weights):
    """The weighted centre of points on the sphere, by vectors so the date line is no problem."""
    phi, lam = numpy.radians(latitudes), numpy.radians(longitudes)
    x = (weights * numpy.cos(phi) * numpy.cos(lam)).sum()
    y = (weights * numpy.cos(phi) * numpy.sin(lam)).sum()
    z = (weights * numpy.sin(phi)).sum()
    return math.degrees(math.atan2(z, math.hypot(x, y))), math.degrees(math.atan2(y, x))


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "hub"


def suggest(spots, radius_km=120.0, top=25, min_checklists=2000, candidates=500):
    """The suggested hubs; spots are dicts with latitude, longitude, checklists, name, county, locality_id."""
    if not spots:
        return []
    latitudes = numpy.array([float(spot["latitude"]) for spot in spots])
    longitudes = numpy.array([float(spot["longitude"]) for spot in spots])
    weights = numpy.array([float(spot["checklists"]) for spot in spots])
    remaining = numpy.ones(len(spots), dtype=bool)
    suggestions = []
    while len(suggestions) < top and remaining.any():
        left = numpy.nonzero(remaining)[0]
        busiest = left[numpy.argsort(-weights[left], kind="stable")][:candidates]
        best_total, best = -1.0, None
        for candidate in busiest:
            near = km_from(latitudes[candidate], longitudes[candidate], latitudes[left], longitudes[left]) <= radius_km
            total = weights[left][near].sum()
            if total > best_total:
                best_total, best = total, candidate
        if best_total < min_checklists:
            break
        # settle on the weighted centre of the cluster, then take everything within the radius of that centre
        near = km_from(latitudes[best], longitudes[best], latitudes[left], longitudes[left]) <= radius_km
        members = left[near]
        centre = centre_of(latitudes[members], longitudes[members], weights[members])
        members = left[km_from(centre[0], centre[1], latitudes[left], longitudes[left]) <= radius_km]
        centre = centre_of(latitudes[members], longitudes[members], weights[members])
        order = members[numpy.argsort(-weights[members], kind="stable")]
        top_spots = [spots[index] for index in order[:5]]
        busiest_spot = top_spots[0]
        suggestions.append(
            {
                "id": "suggested-" + slug(busiest_spot["name"]),
                "name": busiest_spot["name"] + " area",
                "latitude": round(centre[0], 2),
                "longitude": round(centre[1], 2),
                "airport": None,
                "region": None,
                "fly_only": False,
                "access_cost_dollars": 0,
                "_checklists": int(weights[members].sum()),
                "_hotspots": int(len(members)),
                "_busiest": [spot["name"] for spot in top_spots],
            }
        )
        remaining[members] = False
    return suggestions


def read_uncovered(path):
    if os.path.isdir(path):
        path = os.path.join(path, "uncovered_hotspots.csv")
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def main(arguments=None):
    parser = argparse.ArgumentParser(description="Suggest hubs for the hotspots that belong to no hub")
    parser.add_argument("source", help="a model folder (with uncovered_hotspots.csv) or that CSV")
    parser.add_argument(
        "--radius", type=float, default=120.0, help="km, as the catalog's radius_km (default: %(default)s)"
    )
    parser.add_argument("--top", type=int, default=25)
    parser.add_argument("--min-checklists", type=int, default=2000)
    parser.add_argument("--out", help="write the suggestions here as JSON (default: print them)")
    args = parser.parse_args(arguments)
    spots = read_uncovered(args.source)
    suggestions = suggest(spots, args.radius, args.top, args.min_checklists)
    print("{} uncovered hotspots; {} suggested hubs".format(len(spots), len(suggestions)))
    for number, hub in enumerate(suggestions, 1):
        print(
            "{:2d}. {:44s} {:7.2f} {:8.2f}  {:7,d} checklists  {:4d} hotspots   e.g. {}".format(
                number,
                hub["name"][:44],
                hub["latitude"],
                hub["longitude"],
                hub["_checklists"],
                hub["_hotspots"],
                "; ".join(hub["_busiest"][:3]),
            )
        )
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(suggestions, f, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
