"""Outings: one-day round trips from home to one or more hotspots, the actions of the regional MDP (Sec. 3.2).

For an outing in week w, species s is found with probability 1 - prod_h (1 - p[h, w, s]) over its stops h. Its cost is
the mode's fixed cost per trip plus its cost per km times the road km of the tour, and its hours are the road hours plus
the birding time at every stop. An outing is offered only if every stop is within the mode's range of home and the
hours fit the profile's outing_hours_limit.

The outings are every reachable hotspot alone plus a fixed list of multi-stop outings, built once per birder by greedy
insertion: for every week and every reachable hotspot (the anchor), with nothing seen yet, keep adding the hotspot with
the most expected new species per added hour while the outing fits the hour limit, up to max_stops_per_outing stops.
Every set of two or more stops met on the way is kept, and each is driven in its fastest order, trying every order
because road times differ by direction.

Two hotspots are never stops of one outing if one is the other's eBird child ("X" and "X--Y", the same ground) or they
are less than GUARD_KM apart: there the independence formula above overstates what a second stop adds.
"""

import hashlib
import itertools
import json
import os

import numpy

from bigbird import inputs
from bigbird.inputs import (
    NUMBER_OF_WEEKS,
    TRAVEL_MODES,
    distance_km_between_all,
    home_location_id,
    leg_arrays,
    load_travel_matrix,
    travel_matrix_files,
)

GUARD_KM = 1.0  # stops closer than this are never paired: on real same-day pairs they overlap
HOURS_TOLERANCE = 1e-9  # so rounding never pushes an outing just over the hour limit
ARROW = " -> "  # between the stops in an outing's name, e.g. "Coyote Hills RP -> Hayward Regional Shoreline"


class Trip:
    """One outing from home.

    Attributes:
        name: e.g. "Palo Alto Baylands" or "Palo Alto Baylands -> Shoreline Lake".
        hotspot_indices: the stops (rows of the probability table) in the order visited.
        money_cost: dollars for the whole outing.
        hours: door to door, travel plus birding.
        travel_mode: e.g. "car" or "bike".
        estimated: True if some leg uses the straight-line estimate because no road time was available.
        road_km: km driven or ridden, door to door (the continental planner prices gas from it).
    """

    def __init__(self, name, hotspot_indices, money_cost, hours, travel_mode, estimated=False, road_km=0.0):
        self.name = name
        self.hotspot_indices = hotspot_indices
        self.money_cost = money_cost
        self.hours = hours
        self.travel_mode = travel_mode
        self.estimated = estimated
        self.road_km = road_km


class TravelLegs:
    """Every leg between the hotspots and home for one travel mode.

    Places are numbered like the hotspots in the tables, with home last (self.home). hours[i, j] and km[i, j] are the
    road hours and km from place i to place j; estimated[i, j] is True where the leg uses the straight-line estimate.
    """

    def __init__(self, tables, profile, mode):
        self.mode = mode
        self.home = tables.number_of_hotspots()
        location_ids = tables.locality_ids() + [home_location_id(profile.home_latitude, profile.home_longitude)]
        latitudes = [hotspot["latitude"] for hotspot in tables.hotspots] + [profile.home_latitude]
        longitudes = [hotspot["longitude"] for hotspot in tables.hotspots] + [profile.home_longitude]
        matrix = load_travel_matrix(profile.travel_folder, TRAVEL_MODES[mode]["ors_profile"])
        self.hours, self.km, from_matrix = leg_arrays(matrix, mode, location_ids, latitudes, longitudes)
        self.estimated = ~from_matrix


def legs_with_start(legs, tables, profile, latitude, longitude):
    """The legs with one more place, where the birder is now (the day-of re-plan's "Somewhere else").

    The new place is numbered after home, so home and the hotspots keep their numbers. Its legs have no road time, so
    they use the straight-line estimate (ROAD_DISTANCE_FACTOR times the straight-line km, at the mode's speed) and
    are marked estimated.

    Returns:
        (a copy of the legs, the new place's number).
    """
    latitudes = [hotspot["latitude"] for hotspot in tables.hotspots] + [profile.home_latitude]
    longitudes = [hotspot["longitude"] for hotspot in tables.hotspots] + [profile.home_longitude]
    road_km = numpy.zeros(len(latitudes))
    for place in range(len(latitudes)):
        road_km[place] = inputs.ROAD_DISTANCE_FACTOR * inputs.distance_km(
            latitude, longitude, latitudes[place], longitudes[place]
        )
    hours = road_km / TRAVEL_MODES[legs.mode]["speed_kmh"]
    start = len(latitudes)
    extended = TravelLegs.__new__(TravelLegs)  # a copy with one more row and column, no files read
    extended.mode = legs.mode
    extended.home = legs.home
    extended.hours = with_one_more_place(legs.hours, hours, 0.0)
    extended.km = with_one_more_place(legs.km, road_km, 0.0)
    extended.estimated = with_one_more_place(legs.estimated, numpy.ones(start, dtype=bool), False)
    return extended, start


# A square array with one more row and column: the new place's values both ways (a straight line is the same either
# way) and `itself` on the diagonal.
def with_one_more_place(square, values, itself):
    size = len(square)
    bigger = numpy.zeros((size + 1, size + 1), dtype=square.dtype)
    bigger[:size, :size] = square
    bigger[size, :size] = values
    bigger[:size, size] = values
    bigger[size, size] = itself
    return bigger


def guard_allows(tables):
    """allowed[i, j]: may hotspots i and j be stops of one outing (not a parent and child, not under GUARD_KM apart)."""
    names = [hotspot["name"] for hotspot in tables.hotspots]
    km_apart = distance_km_between_all(
        [hotspot["latitude"] for hotspot in tables.hotspots], [hotspot["longitude"] for hotspot in tables.hotspots]
    )
    allowed = km_apart >= GUARD_KM
    for i in range(len(names)):
        allowed[i, i] = False
        for j in range(len(names)):
            if names[j].startswith(names[i] + "--") or names[i].startswith(names[j] + "--"):
                allowed[i, j] = False
    return allowed


def tour_hours_and_km(legs, order, start=None):
    """Road hours and km from start (default home) through the stops in this order and back home."""
    hours = 0.0
    km = 0.0
    previous = legs.home if start is None else start
    for place in list(order) + [legs.home]:
        hours += legs.hours[previous, place]
        km += legs.km[previous, place]
        previous = place
    return hours, km


def fastest_order(legs, stops, start=None):
    """The fastest order to visit the stops from start (default home) and back home, trying every order.

    Ties in hours go to the shorter tour in km. Returns (stops in that order, road hours, road km).
    """
    if len(stops) > EXACT_LOOP_STOPS:
        return fastest_order_vectorized(legs, stops, start)
    best = None
    for order in itertools.permutations(stops):
        hours, km = tour_hours_and_km(legs, order, start)
        if best is None or (hours, km) < (best[1], best[2]):
            best = (list(order), hours, km)
    return best


EXACT_LOOP_STOPS = 3  # above this many stops, the orders are tried all at once with numpy
_PERMUTATIONS = {}


def fastest_order_vectorized(legs, stops, start=None):
    """fastest_order for 4 to 6 stops (continental profiles), every order at once.

    The legs are added in the same order as tour_hours_and_km, so the hours are the same numbers, and ties go to the
    first order of itertools.permutations.
    """
    count = len(stops)
    if count not in _PERMUTATIONS:
        _PERMUTATIONS[count] = numpy.array(list(itertools.permutations(range(count))), dtype=int)
    orders = numpy.asarray(stops, dtype=int)[_PERMUTATIONS[count]]  # [order, position]
    begin = legs.home if start is None else start
    hours = numpy.zeros(len(orders))
    km = numpy.zeros(len(orders))
    previous = numpy.full(len(orders), begin)
    for position in range(count + 1):
        place = orders[:, position] if position < count else numpy.full(len(orders), legs.home)
        hours = hours + legs.hours[previous, place]
        km = km + legs.km[previous, place]
        previous = place
    best = int(numpy.lexsort((numpy.arange(len(orders)), km, hours))[0])  # least hours, then km, then first order
    return [int(stop) for stop in orders[best]], float(hours[best]), float(km[best])


NEW = -1  # the placeholder for "the one more stop" in tour_with_one_more_stop


def tour_with_one_more_stop(legs, leg_hours, stops):
    """Road hours and km of the fastest tour of stops + [c], for every hotspot c at once.

    The same as fastest_order(legs, stops + [c]) for each c: every order of the stops with a placeholder NEW for c is
    tried, and a leg into or out of NEW is a whole row or column of the leg arrays. Entries for c already in stops
    mean nothing. leg_hours is legs.hours or a copy with some legs made impossible.
    """
    if len(stops) >= EXACT_LOOP_STOPS:
        return tour_with_one_more_stop_inserted(legs, leg_hours, stops)
    number_of_hotspots = legs.home
    best_hours = numpy.full(number_of_hotspots, numpy.inf)
    best_km = numpy.full(number_of_hotspots, numpy.inf)
    for order in itertools.permutations(list(stops) + [NEW]):
        hours = numpy.zeros(number_of_hotspots)
        km = numpy.zeros(number_of_hotspots)
        previous = legs.home
        for place in list(order) + [legs.home]:
            if place == NEW:  # from the previous place to every candidate
                hours = hours + leg_hours[previous, :number_of_hotspots]
                km = km + legs.km[previous, :number_of_hotspots]
            elif previous == NEW:  # from every candidate to this place
                hours = hours + leg_hours[:number_of_hotspots, place]
                km = km + legs.km[:number_of_hotspots, place]
            else:
                hours = hours + leg_hours[previous, place]
                km = km + legs.km[previous, place]
            previous = place
        better = (hours < best_hours) | ((hours == best_hours) & (km < best_km))
        best_hours = numpy.where(better, hours, best_hours)
        best_km = numpy.where(better, km, best_km)
    return best_hours, best_km


def tour_with_one_more_stop_inserted(legs, leg_hours, stops):
    """tour_with_one_more_stop for a 4th or later stop: c goes into the stops' fastest order at its best place.

    Trying every order is too slow there. The result is a real tour, so its hours are never fewer than the fastest
    tour's and no outing is accepted on too few hours; outing_by_mode then works out the exact hours. Ties go to the
    shorter tour in km, then the earlier place.
    """
    number_of_hotspots = legs.home
    order = fastest_order(legs, list(stops))[0]
    places = [legs.home] + order + [legs.home]
    best_hours = numpy.full(number_of_hotspots, numpy.inf)
    best_km = numpy.full(number_of_hotspots, numpy.inf)
    for gap in range(len(places) - 1):
        hours = numpy.zeros(number_of_hotspots)
        km = numpy.zeros(number_of_hotspots)
        for number in range(len(places) - 1):
            a, b = places[number], places[number + 1]
            if number == gap:
                hours = hours + leg_hours[a, :number_of_hotspots] + leg_hours[:number_of_hotspots, b]
                km = km + legs.km[a, :number_of_hotspots] + legs.km[:number_of_hotspots, b]
            else:
                hours = hours + leg_hours[a, b]
                km = km + legs.km[a, b]
        better = (hours < best_hours) | ((hours == best_hours) & (km < best_km))
        best_hours = numpy.where(better, hours, best_hours)
        best_km = numpy.where(better, km, best_km)
    return best_hours, best_km


def visit_hours_by_hotspot(tables, profile):
    """Hours of birding at each hotspot.

    profile.hours_birding_per_visit everywhere, unless the profile says visit_time "per_hotspot" (continental profiles)
    and the tables give each hotspot's visit_hours (the typical length of its checklists).
    """
    if (
        getattr(profile, "visit_time", "fixed") == "per_hotspot"
        and tables.hotspots
        and all("visit_hours" in hotspot for hotspot in tables.hotspots)
    ):
        return numpy.array([float(hotspot["visit_hours"]) for hotspot in tables.hotspots])
    return numpy.full(len(tables.hotspots), float(profile.hours_birding_per_visit))


def uses_fixed_visit(tables, profile):
    return not (
        getattr(profile, "visit_time", "fixed") == "per_hotspot"
        and tables.hotspots
        and all("visit_hours" in hotspot for hotspot in tables.hotspots)
    )


# The birding hours of a set of stops. With the fixed time it is hours_birding_per_visit times the number of stops,
# rather than a sum, so the regional numbers are exact to the last digit.
def birding_hours(tables, profile, stops, visit_hours=None):
    if uses_fixed_visit(tables, profile):
        return profile.hours_birding_per_visit * len(stops)
    if visit_hours is None:
        visit_hours = visit_hours_by_hotspot(tables, profile)
    return float(sum(visit_hours[stop] for stop in stops))


def outing_by_mode(tables, profile, legs, stops, visit_hours=None):
    """The outing to these stops by the legs' travel mode.

    Returns:
        (Trip, None) if the mode can do it, else (None, (reason, kind)) with kind "range" (a stop beyond the mode's
        range) or "hours" (over the hour limit).
    """
    travel = TRAVEL_MODES[legs.mode]
    for stop in stops:
        if travel["max_one_way_km"] is not None and legs.km[legs.home, stop] > travel["max_one_way_km"]:
            return None, (
                "{:.0f} road km away; {} range is {:.0f} km".format(
                    legs.km[legs.home, stop], legs.mode, travel["max_one_way_km"]
                ),
                "range",
            )
    order, road_hours, road_km = fastest_order(legs, stops)
    hours = road_hours + birding_hours(tables, profile, stops, visit_hours)
    if profile.outing_hours_limit is not None and hours > profile.outing_hours_limit + HOURS_TOLERANCE:
        return None, (
            "{:.1f} hours by {}; outing limit is {:.1f}".format(hours, legs.mode, profile.outing_hours_limit),
            "hours",
        )

    places = [legs.home] + order + [legs.home]
    estimated = False
    for number in range(len(places) - 1):
        if legs.estimated[places[number], places[number + 1]]:
            estimated = True

    # A continental hub sets a car's own cost per km from its gas price (continental/model.py:hub_local_profile).
    cost_per_km = travel["cost_per_km"]
    if legs.mode == "car" and getattr(profile, "car_cost_per_km", None) is not None:
        cost_per_km = profile.car_cost_per_km
    money = travel["fixed_cost_per_trip"] + cost_per_km * road_km
    name = ARROW.join(tables.hotspots[stop]["name"] for stop in order)
    return Trip(name, order, money, hours, legs.mode, estimated, float(road_km)), None


def anchor_hotspots(can_be_a_stop, probabilities, unseen, anchors=None):
    """The hotspots that start an outing: every reachable one, or only the ``anchors`` worth most alone this week.

    Listing outings is about cubic in the number of stops, so a continental hub with hundreds of hotspots grows them
    from its best hotspots only; every reachable hotspot can still be added to them. Ties go to the lower number.
    """
    reachable = numpy.nonzero(can_be_a_stop)[0]
    if anchors is None or len(reachable) <= anchors:
        return reachable
    alone = probabilities[reachable] @ unseen
    best = reachable[numpy.argsort(-alone, kind="stable")[:anchors]]
    return numpy.sort(best)


def greedy_stop_sets(profile, legs, allowed, can_be_a_stop, probabilities, unseen, visit_hours=None, anchors=None):
    """Greedy insertion for one week, from every anchor.

    Args:
        probabilities: [hotspot, species], the week's detection table.
        unseen: [species], 1.0 for species not seen yet (all ones for the fixed list).
        allowed: guard_allows(tables).
        can_be_a_stop: per hotspot, reachable on its own.
        visit_hours: birding hours at each hotspot, or None for the profile's fixed time.
        anchors: see anchor_hotspots.

    Returns:
        Lists of 2 or more stops, the anchor first and the rest in the order added.
    """
    stop_sets = []
    visit = profile.hours_birding_per_visit
    for anchor in anchor_hotspots(can_be_a_stop, probabilities, unseen, anchors):
        stops = [int(anchor)]
        chance_still_missing = unseen * (1 - probabilities[anchor])  # per species, after the stops so far
        if visit_hours is None:
            hours = fastest_order(legs, stops)[1] + visit
        else:
            hours = fastest_order(legs, stops)[1] + visit_hours[anchor]
        while len(stops) < profile.max_stops_per_outing:
            # Expected new species each hotspot would add: sum over species of P(still missing) x P(found there).
            gains = probabilities @ chance_still_missing
            if visit_hours is None:
                new_hours = tour_with_one_more_stop(legs, legs.hours, stops)[0] + visit * (len(stops) + 1)
            else:
                new_hours = (
                    tour_with_one_more_stop(legs, legs.hours, stops)[0]
                    + float(sum(visit_hours[stop] for stop in stops))
                    + visit_hours
                )
            candidates = can_be_a_stop & (gains > 0)
            for stop in stops:
                candidates = candidates & allowed[stop]
            if profile.outing_hours_limit is not None:
                candidates = candidates & (new_hours <= profile.outing_hours_limit + HOURS_TOLERANCE)
            if not candidates.any():
                break
            # Per added hour. The added hours include the new stop's birding time; the maximum only guards against 0.
            added_hours = numpy.maximum(new_hours - hours, 1e-6)
            scores = numpy.where(candidates, gains / added_hours, -numpy.inf)
            best = int(numpy.argmax(scores))  # ties: the lowest hotspot number
            stops = stops + [best]
            chance_still_missing = chance_still_missing * (1 - probabilities[best])
            hours = new_hours[best]
            stop_sets.append(stops)
    return stop_sets


class OutingSetup:
    """What the outing builders need for one birder.

    Attributes:
        legs: TravelLegs for the profile's travel mode.
        home_km: straight-line km from home to each hotspot.
        in_area: True for hotspots within max_distance_from_home_km (all, without that limit).
        allowed: guard_allows(tables).
        can_be_a_stop: True for hotspots the birder can reach on their own.
    """

    def __init__(self, tables, profile):
        self.tables = tables
        self.profile = profile
        self.legs = TravelLegs(tables, profile, profile.travel_mode)
        self.home_km = distance_km_between_all(
            [profile.home_latitude] + [hotspot["latitude"] for hotspot in tables.hotspots],
            [profile.home_longitude] + [hotspot["longitude"] for hotspot in tables.hotspots],
        )[0, 1:]
        self.in_area = numpy.ones(tables.number_of_hotspots(), dtype=bool)
        if profile.max_distance_from_home_km is not None:
            self.in_area = self.home_km <= profile.max_distance_from_home_km
        self.allowed = guard_allows(tables)
        # per-hotspot birding hours, or None for the profile's fixed time
        self.visit_hours = None if uses_fixed_visit(tables, profile) else visit_hours_by_hotspot(tables, profile)
        self.can_be_a_stop = numpy.zeros(tables.number_of_hotspots(), dtype=bool)
        for hotspot in range(tables.number_of_hotspots()):
            if self.in_area[hotspot]:
                trip, problem = outing_by_mode(tables, profile, self.legs, [hotspot], self.visit_hours)
                self.can_be_a_stop[hotspot] = trip is not None

    def greedy_stop_sets(self, week, unseen):
        """Every stop set greedy insertion finds in one week, as sorted tuples."""
        stop_sets = set()
        for stops in greedy_stop_sets(
            self.profile,
            self.legs,
            self.allowed,
            self.can_be_a_stop,
            self.tables.probabilities[:, week, :],
            unseen,
            self.visit_hours,
            getattr(self.profile, "outing_anchors", None),
        ):
            stop_sets.add(tuple(sorted(stops)))
        return stop_sets


def build_trips(tables, profile):
    """The outings the birder can take.

    Returns:
        (trips, unreachable): the one-stop trips in hotspot order, then the multi-stop outings; and (hotspot name,
        reason, kind) for each hotspot no trip reaches, with kind "area" (beyond max_distance_from_home_km), "hours"
        (over the hour limit) or "range" (beyond the travel mode's range).
    """
    setup = OutingSetup(tables, profile)
    trips = []
    unreachable = []
    for hotspot in range(tables.number_of_hotspots()):
        name = tables.hotspots[hotspot]["name"]
        if not setup.in_area[hotspot]:
            unreachable.append(
                (
                    name,
                    "{:.0f} km from home; your area is {:.0f} km".format(
                        setup.home_km[hotspot], profile.max_distance_from_home_km
                    ),
                    "area",
                )
            )
            continue
        trip, problem = outing_by_mode(tables, profile, setup.legs, [hotspot], setup.visit_hours)
        if trip is not None:
            trips.append(trip)
            continue
        reason, kind = problem
        unreachable.append((name, reason, kind))

    if profile.max_stops_per_outing > 1:
        stop_sets = set()
        nothing_seen = numpy.ones(tables.number_of_species())
        for week in range(NUMBER_OF_WEEKS):
            stop_sets |= setup.greedy_stop_sets(week, nothing_seen)
        for stops in sorted(stop_sets):
            trip, problem = outing_by_mode(tables, profile, setup.legs, list(stops), setup.visit_hours)
            if trip is not None:
                trips.append(trip)
    return trips, unreachable


# The tool saves the outing list in the tables folder, since building it is most of a screen's time. It depends only on
# the tables, the travel settings, the saved road times and this code, so each saved list is named after a SHA-256
# fingerprint of all of them and reused while they are unchanged. Reading a list marks it used; writing one deletes
# all but the SAVED_LISTS_KEPT most recently used. The experiments do not use it.
OUTING_LIST_PREFIX = "outing_list_cache_"
SAVED_LISTS_KEPT = 3  # e.g. the default profile, one with a budget and one by bike


def delete_old_outing_lists(folder):
    """Delete the saved lists in folder beyond the SAVED_LISTS_KEPT most recently used; leave any that can't be."""
    saved = []
    for filename in os.listdir(folder):
        if filename.startswith(OUTING_LIST_PREFIX) and filename.endswith(".json"):
            path = os.path.join(folder, filename)
            saved.append((os.path.getmtime(path), filename, path))
    saved.sort(reverse=True)  # most recently used first (ties: by name, so the order is fixed)
    for _modified, _filename, path in saved[SAVED_LISTS_KEPT:]:
        try:
            os.remove(path)
        except OSError:
            pass


# e.g. outing_list_cache_3f9a0c1d2e4b.json
def outing_list_file_name(fingerprint):
    return "{}{}.json".format(OUTING_LIST_PREFIX, fingerprint[:12])


def outing_list_fingerprint(tables, profile):
    """A hex fingerprint of everything the outing list depends on."""
    digest = hashlib.sha256()
    digest.update(numpy.ascontiguousarray(tables.probabilities).tobytes())
    digest.update(
        json.dumps(
            [
                [hotspot["locality_id"], hotspot["name"], hotspot["latitude"], hotspot["longitude"]]
                for hotspot in tables.hotspots
            ]
        ).encode("utf-8")
    )
    digest.update(
        json.dumps(
            [
                profile.home_latitude,
                profile.home_longitude,
                profile.travel_mode,
                profile.outing_hours_limit,
                profile.hours_birding_per_visit,
                profile.max_stops_per_outing,
                profile.max_distance_from_home_km,
                profile.travel_folder,
            ]
        ).encode("utf-8")
    )
    if getattr(profile, "car_cost_per_km", None) is not None:  # continental, with prices
        digest.update(json.dumps(["car_cost_per_km", profile.car_cost_per_km]).encode("utf-8"))
    if getattr(profile, "outing_anchors", None) is not None:  # continental: outings grown from the best hotspots
        digest.update(json.dumps(["outing_anchors", profile.outing_anchors]).encode("utf-8"))
    if not uses_fixed_visit(tables, profile):  # per-hotspot birding times (continental); nothing added otherwise
        digest.update(
            json.dumps(["per_hotspot", [hotspot["visit_hours"] for hotspot in tables.hotspots]]).encode("utf-8")
        )
    for filename in travel_matrix_files(profile.travel_folder, TRAVEL_MODES[profile.travel_mode]["ors_profile"]):
        if os.path.exists(filename):
            with open(filename, "rb") as f:
                digest.update(f.read())
    for code_file in [os.path.abspath(__file__), os.path.abspath(inputs.__file__)]:  # the code that builds it
        with open(code_file, "rb") as f:
            digest.update(f.read())
    return digest.hexdigest()


def build_trips_cached(tables, profile, folder):
    """build_trips, read from the saved list in folder if it is still valid, else built and saved.

    JSON keeps every Python float exactly, so the screens are identical either way (a test checks this).
    """
    fingerprint = outing_list_fingerprint(tables, profile)
    filename = os.path.join(folder, outing_list_file_name(fingerprint))
    if os.path.exists(filename):
        try:
            with open(filename, encoding="utf-8") as f:
                saved = json.load(f)
        except ValueError:
            saved = None  # a damaged file: build again
        if saved is not None and saved.get("fingerprint") == fingerprint:
            trips = [
                Trip(name, indices, money, hours, mode, estimated, road_km)
                for name, indices, money, hours, mode, estimated, road_km in saved["trips"]
            ]
            unreachable = [(name, reason, kind) for name, reason, kind in saved["unreachable"]]
            try:
                os.utime(filename)  # used now: it is among the most recently used (delete_old_outing_lists)
            except OSError:
                pass
            return trips, unreachable
    trips, unreachable = build_trips(tables, profile)
    values = {
        "fingerprint": fingerprint,
        "trips": [
            [
                trip.name,
                [int(stop) for stop in trip.hotspot_indices],
                float(trip.money_cost),
                float(trip.hours),
                trip.travel_mode,
                bool(trip.estimated),
                float(trip.road_km),
            ]
            for trip in trips
        ],
        "unreachable": [list(entry) for entry in unreachable],
    }
    try:
        with open(filename, "w", encoding="utf-8") as f:
            json.dump(values, f)
        delete_old_outing_lists(folder)
    except OSError:
        pass  # a read-only folder: the list is simply built every time
    return trips, unreachable
