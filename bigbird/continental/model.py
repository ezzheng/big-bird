"""The continental model: what a stay of k days at a hub in a week finds (report Sec. 2.1, the year level).

A continental model folder is made by `pipeline/build_hub_tables.py`, then `build_packages` below:

    hubs.json                   the hub catalog (the `aba_hubs.json` format)
    alerts.json                 the continental rare-bird model (rarities.py), optional
    hub_travel/                 saved road times between the hub bases and homes, optional (hubs.py)
    hubs/<hub id>/              one regional tables folder per hub, in the format `bigbird/inputs.py` reads, plus
        rare_species.json       the species rare in this hub, found only through alerts here
        travel/                 saved road times between the hub's hotspots and its base, optional
        packages_<key>.npz/.json  the hub's packages for one set of day settings
    model_<key>.json            the species list over all hubs and which hubs have packages

<key> is the local mode and a hash of the day settings (`package_key`). Packages are built the first time a profile
with those settings is used, saved, rebuilt when a hub's tables change, and the PACKAGE_SETS_KEPT most recently used
sets are kept.

Planning every outing of every hub at once does not fit in memory, so the continental planner sees each (hub, week)
through a few packages: an ordered list of up to 7 daily outings, chosen greedily with the regional planner's outing
list (`bigbird/outings.py`) and Eq. 2, with no hotspot (or parent and child, or two within 1 km) used twice. A package's
first k outings are a k-day stay:

    Q[week, package, k-1, s] = 1 - prod over its first k outings of (1 - q[week, outing, s])

The packages are "all" (every species weighted 1), "specialties" (each species weighted by 1 / the number of hubs where
it is present that week) and "short" (outings that leave room for a short drive the same day). The continental planner
picks the package with the most expected new species for the birder's list; the regional planner then replans each day
of the stay from what was seen (stay.py). A corridor outing per (hub, week) is the best single outing of at most
CORRIDOR_HOURS, for a day on the road.
"""

import csv
import functools
import glob
import hashlib
import json
import os
from types import SimpleNamespace

import numpy

from bigbird.continental.hubs import SHORT_LEG_HOURS, load_hub_catalog
from bigbird.continental.prices import local_car_dollars_per_km
from bigbird.continental.profile import DEFAULT_BIG_YEAR_PROFILE, BigYearProfile
from bigbird.continental.rarities import ContinentalRarities
from bigbird.inputs import NUMBER_OF_WEEKS, Tables, load_tables, read_json, remove_species, write_json
from bigbird.outings import visit_hours_by_hotspot
from bigbird.planner import BigYearProblem

MOST_DAYS_A_WEEK = 7
# "short" takes only outings of at most outing_hours_limit - SHORT_LEG_HOURS, for the days a stay begins or ends with a
# short drive (planner.py SHORT_PACKAGE).
PACKAGE_WEIGHTINGS = ["all", "specialties", "short"]
PRESENT = 0.05  # a species is present at a hub in a week if some hotspot finds it 5% of the time (a design choice)
CORRIDOR_HOURS = 4.0  # a day on the road leaves time for an outing of at most 4 hours (assumed)
HUBS_FOLDER = "hubs"


def hub_folder(model_folder, hub_id):
    return os.path.join(model_folder, HUBS_FOLDER, hub_id)


def has_tables(model_folder, hub_id):
    return os.path.exists(os.path.join(hub_folder(model_folder, hub_id), "detection_probabilities.npy"))


def alert_only_species(model_folder):
    """The species found only through alerts everywhere (alerts.json's "alert_only", the ABA Code 3-5 rarities)."""
    filename = os.path.join(model_folder, "alerts.json")
    if not os.path.exists(filename):
        return []
    return [rare["common_name"] for rare in read_json(filename)["rare_species"] if rare.get("alert_only", False)]


def hub_rare_species(model_folder, hub_id):
    """The names of the species rare in one hub (its rare_species.json)."""
    filename = os.path.join(hub_folder(model_folder, hub_id), "rare_species.json")
    return read_json(filename) if os.path.exists(filename) else []


@functools.lru_cache(maxsize=4)
def model_species(model_folder):
    """Every species name the year model knows: every hub's species and the rarities of alerts.json.

    A name here is an ABA Area species even where a home area's tables lack it, so a bird seen far from home stays on
    the year list.
    """
    names = set(model_scientific_names(model_folder))
    filename = os.path.join(model_folder, "alerts.json")
    if os.path.exists(filename):
        names.update(rare["common_name"] for rare in read_json(filename).get("rare_species", []))
    return frozenset(names)


@functools.lru_cache(maxsize=4)
def model_scientific_names(model_folder):
    """{common name: scientific name} over every hub's species."""
    names = {}
    for filename in sorted(glob.glob(os.path.join(model_folder, HUBS_FOLDER, "*", "species.csv"))):
        with open(filename, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                names.setdefault(row["common_name"], row.get("scientific_name") or "")
    return names


# The effort adjustment (report Sec. 3.1). Tables built with it (metadata effort_gamma, each hotspot's
# reference_minutes) give the chance on a checklist of reference_minutes, and a visit of d minutes finds a species with
#     1 - (1 - p)^((d / reference_minutes)^gamma)
# With gamma = 0.5 a visit twice as long counts as about 1.4 visits. Tables without the adjustment are used as they are.
def effort_gammas(tables):
    """The effort exponent gamma per hotspot, or None for tables without the adjustment.

    gamma is the metadata's effort_gamma, or effort_gamma_thin at a hotspot with fewer than effort_thin_below training
    checklists. checklist_counts.npy counts the 3 weeks round each week, so a hotspot's row sums to 3 x its checklists.
    """
    gamma = tables.metadata.get("effort_gamma")
    if not gamma or not tables.hotspots or not all("reference_minutes" in hotspot for hotspot in tables.hotspots):
        return None
    gammas = numpy.full(len(tables.hotspots), float(gamma))
    thin = tables.metadata.get("effort_gamma_thin")
    if thin is not None:
        checklists = numpy.asarray(tables.checklist_counts, dtype=float).sum(axis=1) / 3.0
        gammas[checklists < float(tables.metadata.get("effort_thin_below", 50)) - 1e-6] = float(thin)
    return gammas


def visit_exponents(tables, visit_hours, gammas=None):
    """The exponent per hotspot for visits of visit_hours, or None for tables without the adjustment.

    Args:
        gammas: the gamma per hotspot to use; the simulated world passes the planning tables', so a hotspot is treated
            alike in both.
    """
    own = effort_gammas(tables)
    if own is None:  # tables without the adjustment: as they are, whatever gammas says
        return None
    gammas = own if gammas is None else numpy.asarray(gammas, dtype=float)
    reference = numpy.array([float(hotspot["reference_minutes"]) for hotspot in tables.hotspots])
    return (60.0 * numpy.asarray(visit_hours, dtype=float) / numpy.maximum(reference, 1.0)) ** gammas


def with_exponents(probabilities, exponents):
    """1 - (1 - p)^exponent, one exponent per hotspot (the first axis), in probabilities' dtype."""
    exponents = numpy.asarray(exponents, dtype=float).reshape((-1,) + (1,) * (numpy.ndim(probabilities) - 1))
    return (1.0 - (1.0 - numpy.asarray(probabilities, dtype=float)) ** exponents).astype(
        numpy.asarray(probabilities).dtype
    )


def for_visits(tables, profile):
    """The tables with each hotspot's chances for a visit as long as the profile spends there."""
    exponents = visit_exponents(tables, visit_hours_by_hotspot(tables, profile))
    if exponents is None:
        return tables
    return Tables(
        with_exponents(tables.probabilities, exponents),
        tables.checklist_counts,
        tables.hotspots,
        tables.species,
        dict(tables.metadata, effort_applied=True),
    )


# The selection discount, for a profile with selection_discount on. A hotspot-week with no checklist of its own in the
# training years, or 1 to 4, has its chances scaled down: the tables are right on average there, but the planner picks
# the highest guesses, and among thin cells those are mostly overestimates. The factors were fitted on 2024 checklists
# with 2016-2023 training so that the chosen stops found as many species as expected in each bin. Only planning uses
# them; the tables, the simulated world and the ceiling are unchanged.
SELECTION_DISCOUNT = {
    "bins": [["0", 0, 1, 0.8493], ["1-4", 1, 5, 0.9769]],
    "source": "fitted on 2024 held-out checklists, 2016-2023 training",
}


def own_week_checklists(pooled):
    """Each hotspot-week's own checklists from checklist_counts.npy's cyclic 3-week sums.

    A cyclic 3-week sum over 52 weeks is invertible (its eigenvalues 1 + 2 cos(2 pi k / 52) are never 0), so the
    own-week counts come back exactly.

    Args:
        pooled: (hotspots, 52) checklists of the 3 weeks round each week.

    Returns:
        (hotspots, 52) whole numbers.
    """
    pooled = numpy.asarray(pooled, dtype=float)
    weeks = pooled.shape[1]
    window = numpy.zeros((weeks, weeks))
    for week in range(weeks):
        for offset in (-1, 0, 1):
            window[week, (week + offset) % weeks] = 1.0
    own = numpy.linalg.solve(window, pooled.T).T
    if own.size and (numpy.abs(own - numpy.round(own)).max() > 1e-3 or own.min() < -1e-3):
        raise ValueError("checklist_counts.npy is not a 3-week sum of whole checklists")
    return numpy.round(own)


def selection_discounted(probabilities, pooled_counts, discount=SELECTION_DISCOUNT):
    """probabilities[hotspot, week, species] times the factor of the bin the hotspot-week's own checklists fall in."""
    own = own_week_checklists(pooled_counts)
    factors = numpy.ones(own.shape)
    for _, low, high, factor in discount["bins"]:
        factors[(own >= low) & (own < high)] = factor
    probabilities = numpy.asarray(probabilities)
    out = probabilities * factors[:, :, None].astype(probabilities.dtype)  # one copy (a big hub's table is ~400 MB)
    return numpy.clip(out, 0.0, 1.0, out=out)


def well_birded_only(probabilities, pooled_counts, minimum):
    """The chances with 0 at every hotspot-week with fewer than minimum checklists of its own (planning only).

    Such cells borrow their chances from other weeks and nearby hotspots, and a planner choosing the highest guesses
    chooses the borrowed ones. This keeps it to places whose forecast rests on their own checklists.
    """
    own = own_week_checklists(pooled_counts)
    probabilities = numpy.asarray(probabilities)
    keep = (own >= minimum).astype(probabilities.dtype)
    return probabilities * keep[:, :, None]


@functools.lru_cache(maxsize=4)
def excluded_ids(path):
    """The locality ids of a profile's excluded_hotspots list, the hotspots a birder can't use."""
    with open(path, encoding="utf-8") as f:
        return frozenset(entry["locality_id"] for entry in json.load(f)["hotspots"])


def without_hotspots(probabilities, hotspots, excluded):
    """The chances with 0 at the excluded hotspots in every week, so no outing stops there (planning only)."""
    probabilities = numpy.asarray(probabilities)
    keep = numpy.array([hotspot.get("locality_id") not in excluded for hotspot in hotspots], dtype=probabilities.dtype)
    return probabilities * keep[:, None, None] if len(hotspots) else probabilities


def discount_of(profile):
    """SELECTION_DISCOUNT, with the 1-4 bin's factor replaced when the profile gives selection_discount_one_to_four."""
    factor = getattr(profile, "selection_discount_one_to_four", None)
    if factor is None:
        return SELECTION_DISCOUNT
    bins = [
        [name, low, high, float(factor) if name == "1-4" else value]
        for name, low, high, value in SELECTION_DISCOUNT["bins"]
    ]
    return {"bins": bins, "source": SELECTION_DISCOUNT["source"] + "; 1-4 stops refit at the planner's own stops"}


def hub_planning_tables(model_folder, hub_id, alert_only=(), profile=None):
    """One hub's tables for planning, without the species found there only through alerts (report Sec. 3.1).

    With a profile, the chances are for its visits and its planning options (selection discount, excluded hotspots,
    well-birded minimum) apply. Without one (the simulated world) they are the tables' own.
    """
    tables = load_tables(hub_folder(model_folder, hub_id))
    tables = remove_species(tables, list(hub_rare_species(model_folder, hub_id)) + list(alert_only))
    if profile is None:
        return tables
    if getattr(profile, "selection_discount", False):
        discount = discount_of(profile)
        tables = Tables(
            selection_discounted(tables.probabilities, tables.checklist_counts, discount),
            tables.checklist_counts,
            tables.hotspots,
            tables.species,
            dict(tables.metadata, selection_discount=discount["source"]),
        )
    if getattr(profile, "excluded_hotspots", None) is not None:
        tables = Tables(
            without_hotspots(tables.probabilities, tables.hotspots, excluded_ids(profile.excluded_hotspots)),
            tables.checklist_counts,
            tables.hotspots,
            tables.species,
            dict(tables.metadata, excluded_hotspots=True),
        )
    minimum = getattr(profile, "well_birded_min_checklists", None)
    if minimum is not None:
        tables = Tables(
            well_birded_only(tables.probabilities, tables.checklist_counts, minimum),
            tables.checklist_counts,
            tables.hotspots,
            tables.species,
            dict(tables.metadata, well_birded_min_checklists=minimum),
        )
    return for_visits(tables, profile)


def hub_local_profile(model_folder, hub, profile, prices=None):
    """The regional profile of a hub: the Big Year profile's day settings, from the hub's base.

    With price tables and a car, an outing's car costs its gas at the hub's price; without, the all-in cost per km of
    `bigbird/inputs.py`. Packages are built without prices; the continental planner prices them again from their km.
    """
    per_km = None
    if prices is not None and profile.local_mode == "car":
        per_km = local_car_dollars_per_km(prices, hub.region, profile.vehicle_mpg)
    return profile.local_profile(
        hub.latitude, hub.longitude, os.path.join(hub_folder(model_folder, hub.id), "travel"), car_cost_per_km=per_km
    )


def merged_species(tables_of_hub):
    """The species of all hubs in order of first appearance, as (names, {name: scientific name})."""
    names = []
    scientific = {}
    for tables in tables_of_hub.values():
        for species in tables.species:
            if species["common_name"] not in scientific:
                names.append(species["common_name"])
                scientific[species["common_name"]] = species["scientific_name"]
    return names, scientific


def choose_package(problem, trip_probabilities, weights, allowed_trips=None):
    """Choose one package greedily: up to MOST_DAYS_A_WEEK outings, each with the largest weighted gain (Eq. 4).

    Each outing must pass the guard with every earlier day's stops.

    Args:
        trip_probabilities: [trip, species] for the week.
        weights: [species].
        allowed_trips: True/False per trip, or None for all.

    Returns:
        The trip numbers, fewer than 7 if nothing more passes the guard or adds anything.
    """
    missing = numpy.ones(trip_probabilities.shape[1])
    passes = numpy.ones(problem.number_of_trips, dtype=bool) if allowed_trips is None else allowed_trips.copy()
    chosen = []
    for _day in range(MOST_DAYS_A_WEEK):
        gains = trip_probabilities @ (weights * missing).astype(numpy.float32)
        gains = numpy.where(passes, gains, -numpy.inf)
        best = int(numpy.argmax(gains))
        if not numpy.isfinite(gains[best]) or gains[best] <= 1e-12:
            break
        chosen.append(best)
        missing = missing * (1 - trip_probabilities[best].astype(float))
        passes = passes & problem.trips_passing_guard(problem.trips[best].hotspot_indices)
    return chosen


def outings_without_dead_stops(problem, week, profile):
    """True per outing unless it stops at a hotspot with no chance of any species that week.

    Such a stop adds nothing but would otherwise ride along on an outing that scores the same without it. Returns None
    unless the profile sets drop_dead_stops.
    """
    if not getattr(profile, "drop_dead_stops", False):
        return None
    if getattr(problem, "stop_matrix", None) is None:
        longest = max((len(trip.hotspot_indices) for trip in problem.trips), default=0)
        stops = numpy.full((problem.number_of_trips, max(longest, 1)), -1, dtype=int)
        for number, trip in enumerate(problem.trips):
            stops[number, : len(trip.hotspot_indices)] = trip.hotspot_indices
        problem.stop_matrix = stops
    dead = numpy.append(problem.hotspot_probabilities_by_week[week].max(axis=1) <= 0, False)  # [-1]: no stop
    return ~dead[problem.stop_matrix].any(axis=1)


def both(first, second):
    if first is None:
        return second
    return first if second is None else first & second


# The profile settings packages depend on.
PACKAGE_SETTINGS = ["local_mode", "outing_hours_limit", "hours_birding_per_visit", "stops_limit", "visit_time"]
PACKAGES_VERSION = 6  # raise when what packages mean changes, so saved ones are rebuilt
# Saved package sets kept, most recently used first. Enough for every planning variant one model folder serves at once,
# so no run deletes a set another still reads. A set is about 0.3 GB.
PACKAGE_SETS_KEPT = 6


def package_settings(profile):
    return {key: getattr(profile, key) for key in PACKAGE_SETTINGS}


def package_key(profile):
    """The key of a profile's package set. The planning options enter it only when on, so plain sets keep their key."""
    settings = package_settings(profile)
    if getattr(profile, "selection_discount", False):
        settings = dict(settings, selection_discount=discount_of(profile)["bins"])
    if getattr(profile, "excluded_hotspots", None) is not None:  # the list's content, not its path
        settings = dict(settings, excluded_hotspots=sorted(excluded_ids(profile.excluded_hotspots)))
    if getattr(profile, "well_birded_min_checklists", None) is not None:
        settings = dict(settings, well_birded_min_checklists=profile.well_birded_min_checklists)
    if getattr(profile, "drop_dead_stops", False):
        settings = dict(settings, drop_dead_stops=True)
    settings = json.dumps([PACKAGES_VERSION, settings], sort_keys=True)
    return "{}_{}".format(profile.local_mode, hashlib.sha256(settings.encode("utf-8")).hexdigest()[:12])


def tables_signature(model_folder, hubs):
    """What the packages were built from: the size and modification time of each table, travel file and alerts.json."""
    signature = []
    for name in ["hubs.json", "alerts.json"]:
        filename = os.path.join(model_folder, name)
        if os.path.exists(filename):
            signature.append([name, os.path.getsize(filename), os.path.getmtime(filename)])
    for hub in hubs:
        folder = hub_folder(model_folder, hub.id)
        if not os.path.isdir(folder):
            continue
        files = ["detection_probabilities.npy", "hotspots.csv", "species.csv", "rare_species.json"]
        travel = os.path.join(folder, "travel")
        if os.path.isdir(travel):
            files += [os.path.join("travel", name) for name in sorted(os.listdir(travel))]
        for name in files:
            filename = os.path.join(folder, name)
            if os.path.exists(filename):
                signature.append([hub.id, name, os.path.getsize(filename), os.path.getmtime(filename)])
    return signature


def delete_old_package_sets(model_folder, hubs):
    """Delete saved package sets beyond the PACKAGE_SETS_KEPT most recently used (by model_<key>.json's time)."""
    summaries = sorted(glob.glob(os.path.join(model_folder, "model_*.json")), key=os.path.getmtime, reverse=True)
    for summary in summaries[PACKAGE_SETS_KEPT:]:
        key = os.path.basename(summary)[len("model_") : -len(".json")]
        for hub in hubs:
            for extension in [".npz", ".json"]:
                filename = os.path.join(hub_folder(model_folder, hub.id), "packages_{}{}".format(key, extension))
                if os.path.exists(filename):
                    os.remove(filename)
        os.remove(summary)


def build_packages(
    model_folder, profile=None, hub_ids=None, weightings=PACKAGE_WEIGHTINGS, corridor_hours=CORRIDOR_HOURS, log=None
):
    """Build every hub's packages for a profile's day settings, and model_<key>.json.

    Args:
        profile: a BigYearProfile; only its day settings matter.
        hub_ids: only these hubs; None for every hub with tables.

    Returns:
        The ids of the hubs that got packages.
    """
    if profile is None:
        profile = BigYearProfile(dict(DEFAULT_BIG_YEAR_PROFILE))
    key = package_key(profile)
    hubs = load_hub_catalog(os.path.join(model_folder, "hubs.json"))
    alert_only = alert_only_species(model_folder)
    tables_of_hub = {}
    for hub in hubs:
        if (hub_ids is None or hub.id in hub_ids) and has_tables(model_folder, hub.id):
            tables_of_hub[hub.id] = hub_planning_tables(model_folder, hub.id, alert_only, profile)
    species_names, scientific = merged_species(tables_of_hub)
    index_of = {name: index for index, name in enumerate(species_names)}

    # How many hubs each species is present at each week, for the "specialties" weights.
    hubs_present = numpy.zeros((NUMBER_OF_WEEKS, len(species_names)))
    for tables in tables_of_hub.values():
        columns = [index_of[name] for name in tables.species_names()]
        hubs_present[:, columns] += tables.probabilities.max(axis=0) >= PRESENT

    built = []
    for hub in hubs:
        if hub.id not in tables_of_hub:
            continue
        tables = tables_of_hub[hub.id]
        problem = BigYearProblem(tables, hub_local_profile(model_folder, hub, profile))
        if problem.number_of_trips == 0:
            if log:
                log("{}: no outing fits the hours from the base; no packages".format(hub.id))
            continue
        columns = numpy.array([index_of[name] for name in tables.species_names()], dtype=int)
        number_of_species = len(columns)
        cumulative = numpy.zeros(
            (NUMBER_OF_WEEKS, len(weightings), MOST_DAYS_A_WEEK, number_of_species), dtype=numpy.float32
        )
        money = numpy.zeros((NUMBER_OF_WEEKS, len(weightings), MOST_DAYS_A_WEEK))
        km = numpy.zeros((NUMBER_OF_WEEKS, len(weightings), MOST_DAYS_A_WEEK))
        trip_of_day = numpy.full((NUMBER_OF_WEEKS, len(weightings), MOST_DAYS_A_WEEK), -1, dtype=int)
        corridor = numpy.zeros((NUMBER_OF_WEEKS, number_of_species), dtype=numpy.float32)
        corridor_money = numpy.zeros(NUMBER_OF_WEEKS)
        corridor_km = numpy.zeros(NUMBER_OF_WEEKS)
        corridor_trip = numpy.full(NUMBER_OF_WEEKS, -1, dtype=int)
        short = problem.trip_hours <= corridor_hours + 1e-9
        beside_a_drive = problem.trip_hours <= profile.outing_hours_limit - SHORT_LEG_HOURS + 1e-9
        for week in range(NUMBER_OF_WEEKS):
            q = problem.trip_probabilities_by_week[week]  # [trip, species]
            clean = outings_without_dead_stops(problem, week, profile)
            for number, weighting in enumerate(weightings):
                allowed = None
                if weighting == "all":
                    weights = numpy.ones(number_of_species)
                elif weighting == "specialties":
                    weights = 1.0 / numpy.maximum(hubs_present[week, columns], 1.0)
                elif weighting == "short":
                    weights, allowed = numpy.ones(number_of_species), beside_a_drive
                else:
                    raise ValueError("unknown package weighting '{}'".format(weighting))
                chosen = choose_package(problem, q, weights, both(allowed, clean))
                missing = numpy.ones(number_of_species)
                spent, driven = 0.0, 0.0
                for day in range(MOST_DAYS_A_WEEK):
                    if day < len(chosen):
                        missing = missing * (1 - q[chosen[day]].astype(float))
                        spent += problem.trip_costs[chosen[day]]
                        driven += problem.trip_km[chosen[day]]
                        trip_of_day[week, number, day] = chosen[day]
                    cumulative[week, number, day] = 1 - missing  # more days than outings add nothing
                    money[week, number, day] = spent
                    km[week, number, day] = driven
            short_now = both(short, clean)
            if short_now.any():
                gains = numpy.where(short_now, q.sum(axis=1), -numpy.inf)
                best = int(numpy.argmax(gains))
                corridor[week] = q[best]
                corridor_money[week] = problem.trip_costs[best]
                corridor_km[week] = problem.trip_km[best]
                corridor_trip[week] = best
        trips_used = sorted(
            set(int(t) for t in trip_of_day.flatten() if t >= 0) | set(int(t) for t in corridor_trip if t >= 0)
        )
        folder = hub_folder(model_folder, hub.id)
        numpy.savez_compressed(
            os.path.join(folder, "packages_{}.npz".format(key)),
            cumulative=cumulative,
            money=money,
            km=km,
            trip_of_day=trip_of_day,
            corridor=corridor,
            corridor_money=corridor_money,
            corridor_km=corridor_km,
            corridor_trip=corridor_trip,
            species_index=columns,
        )
        write_json(
            os.path.join(folder, "packages_{}.json".format(key)),
            {
                "weightings": list(weightings),
                "corridor_hours": corridor_hours,
                "settings": package_settings(profile),
                "trips": {
                    str(trip): {
                        "stops": [problem.hotspot_names[stop] for stop in problem.trips[trip].hotspot_indices],
                        "hours": float(problem.trip_hours[trip]),
                        "money": float(problem.trip_costs[trip]),
                    }
                    for trip in trips_used
                },
            },
        )
        built.append(hub.id)
        if log:
            log(
                "{}: {} hotspots, {} outings, {} species".format(
                    hub.id, tables.number_of_hotspots(), problem.number_of_trips, number_of_species
                )
            )
    write_json(
        os.path.join(model_folder, "model_{}.json".format(key)),
        {
            "local_mode": profile.local_mode,
            "settings": package_settings(profile),
            "version": PACKAGES_VERSION,
            "tables_signature": tables_signature(model_folder, hubs),
            "hubs_with_packages": built,
            "species": species_names,
            "scientific_names": scientific,
            "weightings": list(weightings),
        },
    )
    delete_old_package_sets(model_folder, hubs)
    return built


class HubPackages:
    """One hub's packages in memory."""

    def __init__(self, filename_npz, filename_json):
        arrays = numpy.load(filename_npz)
        self.cumulative = arrays["cumulative"]  # [week, package, day, hub species]
        self.money = arrays["money"]  # [week, package, day]: outing money of the first day + 1 days
        self.km = arrays["km"]  # [week, package, day]: the km driven or ridden on them
        self.trip_of_day = arrays["trip_of_day"]
        self.corridor = arrays["corridor"]  # [week, hub species]
        self.corridor_money = arrays["corridor_money"]
        self.corridor_km = arrays["corridor_km"]
        self.corridor_trip = arrays["corridor_trip"]
        self.species_index = arrays["species_index"]  # hub species -> model species
        details = read_json(filename_json)
        self.weightings = details["weightings"]
        self.trips = details["trips"]
        # hours[week, package, day]: that day's outing, door to door from the base (0 for none).
        # outings[week, package]: how many days of the package have an outing; a longer stay idles.
        self.hours = numpy.zeros(self.trip_of_day.shape)
        for index in zip(*numpy.nonzero(self.trip_of_day >= 0)):
            self.hours[index] = self.trips[str(int(self.trip_of_day[index]))]["hours"]
        self.outings = (self.trip_of_day >= 0).sum(axis=2)
        self.idle = (
            numpy.arange(1, MOST_DAYS_A_WEEK + 1)[None, None, :] > self.outings[:, :, None]
        )  # [week, package, days-1]

    def stops(self, week, package, day):
        """The stop names of a package's outing on a day, or None."""
        trip = int(self.trip_of_day[week, package, day])
        return None if trip < 0 else self.trips[str(trip)]["stops"]


class ContinentalModel:
    """The continental model for one profile's day settings: the catalog, the species of all hubs, each hub's packages.

    The packages are built here the first time (a few seconds a hub) and again when a hub's tables change.

    Args:
        profile: a BigYearProfile, or a local mode ("car", "bike") for the default day settings.
        packages: False for a model without packages (the simulated world: only its tables and rare birds).
    """

    def __init__(self, folder, profile="car", packages=True, log=None):
        if isinstance(profile, str):
            profile = BigYearProfile(dict(DEFAULT_BIG_YEAR_PROFILE, local_mode=profile, modes=[profile, "plane"]))
        self.folder = folder
        self.profile = profile
        self.local_mode = profile.local_mode
        self.settings = package_settings(profile)
        self.hubs = load_hub_catalog(os.path.join(folder, "hubs.json"))
        self.alert_only = alert_only_species(folder)
        self.packages = [None] * len(self.hubs)
        if not packages:
            # One hub's tables at a time, keeping only their species: all 366 hubs' tables at once take ~17 GB.
            species_of_hub = {
                hub.id: SimpleNamespace(species=hub_planning_tables(folder, hub.id, self.alert_only).species)
                for hub in self.hubs
                if has_tables(folder, hub.id)
            }
            self.species_names, self.scientific_names = merged_species(species_of_hub)
        else:
            self.key = package_key(profile)
            summary_file = os.path.join(folder, "model_{}.json".format(self.key))
            fresh = False
            if os.path.exists(summary_file):
                summary = read_json(summary_file)
                fresh = summary.get("version") == PACKAGES_VERSION and json.loads(
                    json.dumps(tables_signature(folder, self.hubs))
                ) == summary.get("tables_signature")
            if not fresh:
                if log:
                    log("building the hubs' packages for these day settings (once; saved in {})".format(folder))
                build_packages(folder, profile, log=log)
            summary = read_json(summary_file)
            os.utime(summary_file)  # most recently used (delete_old_package_sets)
            self.species_names = summary["species"]
            self.scientific_names = summary["scientific_names"]
            for number, hub in enumerate(self.hubs):
                if hub.id in summary["hubs_with_packages"]:
                    base = os.path.join(hub_folder(folder, hub.id), "packages_{}".format(self.key))
                    self.packages[number] = HubPackages(base + ".npz", base + ".json")
        self.rarities = None
        if os.path.exists(os.path.join(folder, "alerts.json")):
            self.rarities = ContinentalRarities(read_json(os.path.join(folder, "alerts.json")), self)

    def number_of_species(self):
        return len(self.species_names)

    def hub_number(self, hub_id):
        for number, hub in enumerate(self.hubs):
            if hub.id == hub_id:
                return number
        raise ValueError("no hub '{}' in the catalog".format(hub_id))

    def planned_hubs(self):
        return [number for number in range(len(self.hubs)) if self.packages[number] is not None]
