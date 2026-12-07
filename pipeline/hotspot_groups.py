"""Which places a hub's tables cover: hotspots merged into stops, and the stops a hub keeps.

A hub's tables have one row per stop, and a stop may pool several eBird hotspots that are one place to a birder.
Two stops merge when their species' detection rates differ no more than chance would make them, so a city park
system can become one stop while a shore and a forest trail a kilometre apart stay two (merge_similar). A hub
then keeps its busiest stops (select_coverage) and adds back the stops that alone give some species
(rescue_species). build_hub_tables.compact_stops runs the three steps; this supports the tables of Sec. 3.1.
"""

import heapq
import math

import numpy

from pipeline.suggest_hubs import km_from


def _xlogx_over(x, y):
    """x log(x / y), 0 where x is 0"""
    out = numpy.zeros_like(x, dtype=float)
    positive = x > 0
    out[positive] = x[positive] * numpy.log(x[positive] / y[positive])
    return out


def pooling_z(found_a, n_a, found_b, n_b, minimum=5):
    """How many standard deviations two places' detection rates differ beyond chance.

    Uses the G statistic of "the same rate at both places" over the species with at least `minimum` detections and
    non-detections pooled. If the rates were the same, G would be about df (the number of such species) give or
    take sqrt(2 df).

    Args:
        found_a, found_b: detections of each species at the two places, all weeks.
        n_a, n_b: the two places' checklists.

    Returns:
        (G - df) / sqrt(2 df): about 0 for places that are alike, above 1.6 for ones that differ at the 5% level.
        Places with too little data to tell apart get -10 (alike).
    """
    found_a, found_b = numpy.asarray(found_a, dtype=float), numpy.asarray(found_b, dtype=float)
    pooled_found, pooled_n = found_a + found_b, float(n_a + n_b)
    use = (pooled_found >= minimum) & (pooled_n - pooled_found >= minimum)
    if not use.any():
        return -10.0
    p = pooled_found[use] / pooled_n
    fa, fb = found_a[use], found_b[use]
    g = 2.0 * (
        _xlogx_over(fa, n_a * p).sum()
        + _xlogx_over(n_a - fa, n_a * (1 - p)).sum()
        + _xlogx_over(fb, n_b * p).sum()
        + _xlogx_over(n_b - fb, n_b * (1 - p)).sum()
    )
    df = float(use.sum())
    return (g - df) / math.sqrt(2.0 * df)


def merge_similar(spots, found, n, z_limit, max_km=10.0):
    """Merges neighbouring stops while they are alike.

    Starting from every spot alone, the two neighbouring stops (busiest hotspots within max_km) with the lowest
    pooling_z merge, again and again, while that is at most z_limit and every member lies within max_km / 2 of the
    merged stop's busiest hotspot.

    Args:
        spots: dicts with locality_id, name, county, latitude, longitude, number_of_checklists.
        found: found[i, s] is the detections of species s at spot i, all weeks.
        n: n[i] is spot i's checklists.

    Returns:
        Stops, busiest first: each the busiest member's dict with number_of_checklists summed, plus members
        (locality ids, busiest first) and member_names.
    """
    count = len(spots)
    if count == 0:
        return []
    found = numpy.asarray(found, dtype=float)
    n = numpy.asarray(n, dtype=float)
    latitudes = numpy.array([float(spot["latitude"]) for spot in spots])
    longitudes = numpy.array([float(spot["longitude"]) for spot in spots])
    members = {i: [i] for i in range(count)}
    group_found = {i: found[i].copy() for i in range(count)}
    group_n = {i: float(n[i]) for i in range(count)}
    seed = {i: i for i in range(count)}  # the busiest member
    version = {i: 0 for i in range(count)}
    neighbours = {i: set() for i in range(count)}
    heap = []
    for i in range(count):
        distance = km_from(latitudes[i], longitudes[i], latitudes, longitudes)
        for j in numpy.nonzero(distance <= max_km)[0]:
            j = int(j)
            if j > i:
                neighbours[i].add(j)
                neighbours[j].add(i)
                heapq.heappush(heap, (pooling_z(group_found[i], group_n[i], group_found[j], group_n[j]), i, j, 0, 0))
    while heap:
        z, a, b, version_a, version_b = heapq.heappop(heap)
        if z > z_limit:
            break
        if a not in members or b not in members or version[a] != version_a or version[b] != version_b:
            continue  # one of them has merged since; this entry is stale
        union = members[a] + members[b]
        busiest = max(union, key=lambda i: (n[i], -i))
        if (
            km_from(latitudes[busiest], longitudes[busiest], latitudes[union], longitudes[union]).max()
            > max_km / 2.0 + 1e-9
        ):
            continue  # too wide; these two stay apart
        members[a], group_found[a], group_n[a], seed[a] = (
            union,
            group_found[a] + group_found[b],
            group_n[a] + group_n[b],
            busiest,
        )
        version[a] += 1
        for other in neighbours[b]:
            neighbours[other].discard(b)
            if other != a:
                neighbours[other].add(a)
                neighbours[a].add(other)
        neighbours[a].discard(b)
        del members[b], group_found[b], group_n[b], seed[b], neighbours[b]
        for other in list(neighbours[a]):
            heapq.heappush(
                heap,
                (
                    pooling_z(group_found[a], group_n[a], group_found[other], group_n[other]),
                    a,
                    other,
                    version[a],
                    version[other],
                ),
            )
    stops = []
    for group in sorted(members, key=lambda g: (-group_n[g], spots[seed[g]]["locality_id"])):
        ordered = sorted(members[group], key=lambda i: (-n[i], spots[i]["locality_id"]))
        stop = dict(spots[seed[group]])
        stop["number_of_checklists"] = int(sum(spots[i]["number_of_checklists"] for i in ordered))
        stop["members"] = [spots[i]["locality_id"] for i in ordered]
        stop["member_names"] = [spots[i]["name"] for i in ordered]
        stops.append(stop)
    return stops


def select_coverage(stops, share):
    """The busiest stops that together hold at least `share` of a hub's checklists (at least one stop)."""
    ranked = sorted(stops, key=lambda stop: (-stop["number_of_checklists"], stop["locality_id"]))
    total = sum(stop["number_of_checklists"] for stop in ranked)
    kept, held = [], 0
    for stop in ranked:
        kept.append(stop)
        held += stop["number_of_checklists"]
        if held >= share * total:
            break
    return kept


def rescue_species(reach, kept, species=None):
    """Adds back dropped stops that alone give some species a real chance.

    A species is missing when some dropped stop reaches it and no kept stop does. Dropped stops are added one at a
    time, each the one that restores the most missing species, until none restores any. Ties go to the lower index,
    the busier stop when stops are ordered busiest first, as merge_similar returns them.

    Args:
        reach: reach[i, s] is True when stop i gives species s a real chance.
        kept: indices of the stops select_coverage kept.
        species: optional mask of the species that count.

    Returns:
        The indices of the stops added, in the order added.
    """
    reach = numpy.asarray(reach, dtype=bool)
    stops = reach.shape[0]
    wanted = numpy.ones(reach.shape[1], dtype=bool) if species is None else numpy.asarray(species, dtype=bool)
    have = reach[list(kept)].any(axis=0) if len(kept) else numpy.zeros(reach.shape[1], dtype=bool)
    missing = reach.any(axis=0) & ~have & wanted
    left = [i for i in range(stops) if i not in set(kept)]
    added = []
    while missing.any() and left:
        gains = [(int((reach[i] & missing).sum()), -i) for i in left]
        best = max(range(len(left)), key=lambda j: gains[j])
        if gains[best][0] == 0:
            break
        i = left.pop(best)
        added.append(i)
        missing &= ~reach[i]
    return added
