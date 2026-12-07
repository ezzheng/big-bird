"""Simulated Big Years over the ABA Area for the continental experiments (report Sec. 5.3).

The world decides what each outing really finds. For regular birds, one uniform random number is drawn per (hub, week,
hotspot, species) from the year's seed, and a stop finds species s in week w if its number is below the world's
probability there, so every planner visiting a hotspot in a week sees the same birds (common random numbers). The
world's probabilities are the planning tables or, for a held-out test, a model folder built from another year with the
same hotspots (`pipeline/build_hub_tables.py --hotspots-from`). Rare birds are drawn once per year from the world's
rare-bird model (`bigbird/continental/rarities.py`): arrivals per (species, hub, week), a stay type each, weekly stays,
other birders' reports and the birder's detection, each with its own random numbers. An alert reaches the planner the
week after the first report.

In a year (`play_year`), the planner makes its plan for the rest of the year at the start of each week. If the plan's
next trip starts this week, the trip is committed: its travel days, with an outing on each day on the road, and each day
of the stay, re-planned every day by the local planner from what was really seen (`bigbird/continental/stay.py`). The
year then goes on from the end of that stay. Money is counted as the planner counts it: fares and fuel, local outings,
every night away, and a rental car after a flight.

The planners each return a plan {week: Stay} for the rest of the year:

    receding_horizon  Big Bird: ContinentalProblem.plan_season, again every week
    greedy            only this week: the stay with the most expected new species now
    paced_greedy      greedy that never spends faster than a weekly allowance: by week w at most the budget x
                      (w + 1) / 52, unspent money carried on, and nights away paced the same way when they are limited
    home_only         receding horizon restricted to the home hub
    random            a random reachable hub and number of days, in half of the weeks, if affordable
    ceiling           receding horizon planning with the world's own tables, the best possible forecast of the year

Run it through `python -m experiments.run_continental`.
"""

import copy
import math
import os
import time
from collections import OrderedDict

import numpy

from bigbird.continental.hubs import distance_km_points_to
from bigbird.continental.model import (
    ContinentalModel,
    effort_gammas,
    hub_folder,
    hub_planning_tables,
    hub_rare_species,
    visit_exponents,
    with_exponents,
)
from bigbird.continental.planner import (
    CarState,
    ContinentalProblem,
    ContinentalState,
    Stay,
    state_on_january_1,
)
from bigbird.continental.rarities import ContinentalAlert
from bigbird.continental.stay import HubLocals, plan_days, plan_road_day
from bigbird.inputs import NUMBER_OF_WEEKS, Tables, read_csv_rows
from bigbird.outings import visit_hours_by_hotspot
from pipeline.replay_extract import load_hub

PLANNERS = ["receding_horizon", "greedy", "home_only", "random", "paced_greedy"]
EXTRA_PLANNERS = ["ceiling"]  # run only when asked: it needs --world, and packages for the world's tables
# The world keeps the tables and random numbers of this many recently birded hubs; keeping every hub of a year takes a
# worker past 8 GB. A hub dropped and birded again gets the same tables and numbers (from its own seed), so results do
# not depend on this number.
WORLD_CACHE_HUBS = 8


class RareBird:
    """One rare bird of the simulated year: where it is, the weeks it is present, and the weeks it is reported."""

    def __init__(self, number, species, hub, hotspot, first_week, last_week, reported_weeks):
        self.number = number
        self.species = species
        self.hub = hub
        self.hotspot = hotspot
        self.first_week = first_week
        self.last_week = last_week  # the last week it is present
        self.reported_weeks = reported_weeks  # set of weeks other birders report it


class ContinentalWorld:
    """The table world: what outings find, drawn from a model's tables, and the year's rare birds.

    Args:
        model: the planning model, which fixes the hubs, hotspots and species numbering.
        world_model: the model whose tables say what is really there; by default the planning model.
        rare_model: the model whose species and hubs the rare birds are drawn over; by default the planning model. The
            ceiling plans on the world's tables but its rare birds are drawn over the training model, so it plays the
            same birds as receding horizon.
    """

    def __init__(self, model, seed, world_model=None, rare_model=None):
        self.model = model
        drawn_over = rare_model if rare_model is not None else model
        self.seed = seed
        world = world_model if world_model is not None else model
        # hub -> (world probabilities [hotspot, week, k], model species of k), for the last WORLD_CACHE_HUBS hubs used
        self.probabilities = OrderedDict()
        self.world = world
        self.uniforms = OrderedDict()  # hub -> its random numbers, for the same hubs
        self.hotspot_counts = {}
        self.rare_birds = []
        rarities = world.rarities
        if rarities is not None:
            rng = numpy.random.default_rng([seed, 7])
            for k in range(rarities.arrivals.shape[1]):
                name = world.species_names[rarities.species[k]]
                if name not in drawn_over.species_names:
                    continue
                species = model.species_names.index(name) if name in model.species_names else None
                for hub in range(len(model.hubs)):
                    rates = rarities.arrivals[:, k, hub]
                    if rates.sum() <= 0 or drawn_over.packages[hub] is None:
                        continue
                    for week in range(NUMBER_OF_WEEKS):
                        for _ in range(rng.poisson(rates[week])):
                            stay_type = rng.choice(len(rarities.stay_type_fractions), p=rarities.stay_type_fractions)
                            last = week
                            while (
                                last + 1 < NUMBER_OF_WEEKS
                                and rng.random() < rarities.weekly_stay_probabilities[stay_type]
                            ):
                                last += 1
                            reported = {week} | {
                                w for w in range(week + 1, last + 1) if rng.random() < rarities.report_probability
                            }
                            hotspot = None  # placed at a hotspot of the hub when that hub's tables are read
                            self.rare_birds.append(
                                RareBird(len(self.rare_birds), species, hub, hotspot, week, last, reported)
                            )
            # With another rare_model, every bird's species must still be one the planning model knows.
            assert all(
                bird.species is not None for bird in self.rare_birds
            ), "a rare bird the planning model does not know"
            self.detection_numbers = numpy.random.default_rng([seed, 11]).random(
                (max(len(self.rare_birds), 1), NUMBER_OF_WEEKS)
            )
            placing = numpy.random.default_rng([seed, 13])
            for bird in self.rare_birds:
                bird.hotspot = int(placing.integers(self.number_of_hotspots(bird.hub)))
        self.detection_probability = rarities.detection_probability if rarities is not None else 0.7

    def number_of_hotspots(self, hub):
        """The planning tables' hotspots at a hub, read from hotspots.csv.

        Placing the rare birds then needs no world tables, which (about 11 GB for the 366 hubs) are read only when a hub
        is birded.
        """
        if hub in self.probabilities:
            return self.probabilities[hub][0].shape[0]  # the planning tables' rows either way
        if hub not in self.hotspot_counts:
            self.hotspot_counts[hub] = len(
                read_csv_rows(os.path.join(hub_folder(self.model.folder, self.model.hubs[hub].id), "hotspots.csv"))
            )
        return self.hotspot_counts[hub]

    def hub_world(self, hub):
        """The world's probabilities at a hub, aligned to the planning tables' hotspots by locality id."""
        if hub in self.probabilities:
            self.probabilities.move_to_end(hub)
        else:
            hub_id = self.model.hubs[hub].id
            planning = hub_planning_tables(self.model.folder, hub_id, self.model.alert_only)
            world = hub_planning_tables(self.world.folder, hub_id, self.world.alert_only)
            rows = [
                world.locality_ids().index(locality) if locality in world.locality_ids() else -1
                for locality in planning.locality_ids()
            ]
            probabilities = numpy.zeros((len(rows), NUMBER_OF_WEEKS, world.number_of_species()))
            for row, world_row in enumerate(rows):
                if world_row >= 0:
                    probabilities[row] = world.probabilities[world_row]
            # The birder's visit is as long as the plan's. The world's tables, with the effort adjustment (Sec. 3.1),
            # give the chance for that visit from the world's own reference minutes, with the planning tables' gamma.
            present = [row for row, world_row in enumerate(rows) if world_row >= 0]
            if present:
                matched = [rows[row] for row in present]
                aligned = Tables(
                    world.probabilities[matched],
                    world.checklist_counts[matched],
                    [world.hotspots[r] for r in matched],
                    world.species,
                    world.metadata,
                )
                gammas = effort_gammas(planning)
                exponents = visit_exponents(
                    aligned,
                    visit_hours_by_hotspot(planning, self.model.profile)[present],
                    None if gammas is None else gammas[present],
                )
                if exponents is not None:
                    probabilities[present] = with_exponents(probabilities[present], exponents)
            index_of = {name: number for number, name in enumerate(self.model.species_names)}
            species = numpy.array([index_of.get(name, -1) for name in world.species_names()], dtype=int)
            keep = species >= 0
            self.probabilities[hub] = (probabilities[:, :, keep], species[keep])
            while len(self.probabilities) > WORLD_CACHE_HUBS:
                self.probabilities.popitem(last=False)
        return self.probabilities[hub]

    def hub_uniforms(self, hub):
        if hub in self.uniforms:
            self.uniforms.move_to_end(hub)
        else:
            probabilities, species = self.hub_world(hub)
            rng = numpy.random.default_rng([self.seed, 1000 + hub])
            self.uniforms[hub] = rng.random(
                (NUMBER_OF_WEEKS,) + probabilities.shape[:1] + probabilities.shape[2:], dtype=numpy.float32
            )
            while len(self.uniforms) > WORLD_CACHE_HUBS:
                self.uniforms.popitem(last=False)
        return self.uniforms[hub]

    def outing(self, hub, week, hotspots):
        """The model species numbers an outing to these hotspots (planning-table rows) finds."""
        probabilities, species = self.hub_world(hub)
        uniforms = self.hub_uniforms(hub)
        found = numpy.zeros(len(species), dtype=bool)
        for hotspot in hotspots:
            found |= uniforms[week, hotspot] < probabilities[hotspot, week]
        return set(int(s) for s in species[found])

    def rare_found(self, hub, week, hotspots, tried):
        """The rare birds found on an outing to these hotspots, with one try per bird and week."""
        found = []
        for bird in self.rare_birds:
            if (
                bird.hub == hub
                and bird.first_week < week <= bird.last_week
                and bird.hotspot in hotspots
                and (bird.number, week) not in tried
            ):
                tried.add((bird.number, week))
                if self.detection_numbers[bird.number, week] < self.detection_probability:
                    found.append(bird)
        return found


REPLAY_BAND = (1.0 / 3.0, 5.0 / 3.0)
REPLAY_FOLDER = os.path.join("data", "hubs_private", "replay_2025")
# A hotspot-week with no checklist in the band: "own" falls back to the table world at once; "nearest" first draws from
# the nearest hotspot of the hub that has a checklist in the band, and falls back only when the hub has none.
REPLAY_RULES = ("own", "nearest")


class ContinentalReplayWorld(ContinentalWorld):
    """A world in which an outing finds what one real 2025 checklist found, not what the tables say.

    The checklist is drawn from the hotspot's checklists in weeks w - 1 to w + 1 whose length is within REPLAY_BAND of
    the planned visit, seeded by (seed, hub, hotspot, week, visit number), so every planner visiting a hotspot for the
    n-th time in a week gets the same one. The hub's rare and alert-only species are dropped from the checklists; rare
    birds stay the simulation's own draws. A hotspot-week with no such checklist follows `rule` (REPLAY_RULES), and the
    fallbacks are counted. The extract comes from `pipeline/replay_extract.py`.
    """

    def __init__(self, model, seed, world_model=None, rare_model=None, replay_folder=REPLAY_FOLDER, rule="own"):
        super().__init__(model, seed, world_model, rare_model)
        if rule not in REPLAY_RULES:
            raise ValueError("replay rule must be one of {}".format(REPLAY_RULES))
        self.rule = rule
        self.replay_folder = replay_folder
        self.moved_km = []  # "nearest": km between the planned hotspot and the one drawn from
        self.moved = 0  # "nearest": outings replayed at a neighbouring hotspot
        # Every outing, by how many 2025 checklists its hotspot has in the whole year
        self.outing_density = {"0": 0, "1-9": 0, "10-49": 0, "50+": 0}
        self.replay = OrderedDict()  # hub -> (extract arrays, model species per local species or -1, visit minutes)
        self.visits = {}  # (hub, hotspot, week) -> visits so far (the visit number of the next draw)
        self.fallbacks = {}  # hub -> [outings replayed, outings fallen back to the table world]
        # The fallen-back visits, by how many 2025 checklists their hotspot has in the whole year
        self.fallback_density = {"0": 0, "1-9": 0, "10-49": 0, "50+": 0}

    def hub_replay(self, hub):
        if hub in self.replay:
            self.replay.move_to_end(hub)
            return self.replay[hub]
        hub_id = self.model.hubs[hub].id
        data = load_hub(self.replay_folder, hub_id)
        if data is not None:
            dropped = set(hub_rare_species(self.model.folder, hub_id)) | set(self.model.alert_only)
            index_of = {name: number for number, name in enumerate(self.model.species_names)}
            data["model_species"] = numpy.array(
                [-1 if name in dropped else index_of.get(name, -1) for name in data["names"]], dtype=numpy.int64
            )
            planning = hub_planning_tables(self.model.folder, hub_id, self.model.alert_only)
            data["visit_minutes"] = 60.0 * visit_hours_by_hotspot(planning, self.model.profile)
            data["latitude"] = numpy.array([float(h["latitude"]) for h in planning.hotspots])
            data["longitude"] = numpy.array([float(h["longitude"]) for h in planning.hotspots])
            data["per_hotspot"] = numpy.bincount(data["row"].astype(numpy.int64), minlength=len(planning.hotspots))
        self.replay[hub] = data
        while len(self.replay) > WORLD_CACHE_HUBS:
            self.replay.popitem(last=False)
        return data

    def drawn_checklist(self, hub, week, hotspot, visit):
        """The checklist drawn for this visit (its number in the hub's extract), or None if none is in the band.

        Under "nearest", a hotspot-week with none draws from the nearest hotspot of the hub that has one, with the same
        seed, and the distance moved goes into self.moved_km.
        """
        data = self.hub_replay(hub)
        if data is None:
            return None
        minutes = data["visit_minutes"][hotspot] if hotspot < len(data["visit_minutes"]) else 90.0
        low, high = REPLAY_BAND[0] * minutes, REPLAY_BAND[1] * minutes
        in_band = (
            (numpy.abs(data["week"].astype(int) - week) <= 1) & (data["minutes"] >= low) & (data["minutes"] <= high)
        )
        candidates = numpy.flatnonzero((data["row"] == hotspot) & in_band)
        if len(candidates) == 0 and self.rule == "nearest" and "latitude" in data and hotspot < len(data["latitude"]):
            rows = numpy.unique(data["row"][in_band])
            rows = rows[rows != hotspot]
            if len(rows):
                km = distance_km_points_to(
                    [data["latitude"][hotspot]],
                    [data["longitude"][hotspot]],
                    data["latitude"][rows],
                    data["longitude"][rows],
                )[0]
                nearest = int(numpy.argmin(km))  # ties: the lower row (numpy.unique sorts), the same for every planner
                candidates = numpy.flatnonzero((data["row"] == rows[nearest]) & in_band)
                self.moved += 1
                self.moved_km.append(round(float(km[nearest]), 2))
        if len(candidates) == 0:
            return None
        rng = numpy.random.default_rng([self.seed, 31, hub, int(hotspot), int(week), int(visit)])
        return int(candidates[rng.integers(len(candidates))])

    def outing(self, hub, week, hotspots):
        found = set()
        counts = self.fallbacks.setdefault(hub, [0, 0])
        for hotspot in hotspots:
            key = (hub, int(hotspot), int(week))
            visit = self.visits.get(key, 0)
            self.visits[key] = visit + 1
            checklist = self.drawn_checklist(hub, week, int(hotspot), visit)
            data = self.replay.get(hub)
            total = 0 if data is None else int(numpy.count_nonzero(data["row"] == int(hotspot)))
            self.outing_density["0" if total == 0 else "1-9" if total < 10 else "10-49" if total < 50 else "50+"] += 1
            if checklist is None:
                counts[1] += 1
                self.fallback_density[
                    "0" if total == 0 else "1-9" if total < 10 else "10-49" if total < 50 else "50+"
                ] += 1
                found |= ContinentalWorld.outing(self, hub, week, [hotspot])
                continue
            counts[0] += 1
            data = self.replay[hub]
            local = data["species"][data["indptr"][checklist] : data["indptr"][checklist + 1]]
            species = data["model_species"][local]
            found |= set(int(s) for s in species[species >= 0])
        return found


def make_planner(name, model, profile, year, travel_folder=None):
    """The ContinentalProblem a planner plans with: restricted to the home hub, or to this week, as its name says."""
    problem = ContinentalProblem(model, profile, year, travel_folder)
    if name == "home_only":
        problem.hubs_allowed[:] = False
        if problem.home_hub is not None:
            problem.hubs_allowed[problem.home_hub] = True
    elif name in ("greedy", "paced_greedy"):
        problem.only_this_week = True
    elif name not in ["receding_horizon", "random"]:
        raise ValueError("unknown planner '{}'; choose from {}".format(name, PLANNERS))
    return problem


def paced_state(problem, state):
    """The same state with only this week's allowance of money and nights.

    By week w the budget x (w + 1) / 52 may have been spent, unspent money carried on, never more than what is left.
    """
    profile = problem.profile
    budget, days = state.budget_remaining, state.days_away_left
    if problem.has_money_limit:
        total = profile.annual_budget_dollars
        budget = min(
            total * (state.week + 1) / NUMBER_OF_WEEKS - (total - state.budget_remaining), state.budget_remaining
        )
        budget = max(budget, 0.0)
    if problem.has_days_limit:
        total = profile.max_days_away
        days = max(
            min(total * (state.week + 1) / NUMBER_OF_WEEKS - (total - state.days_away_left), state.days_away_left), 0.0
        )
    paced = copy.copy(state)
    paced.budget_remaining, paced.days_away_left = budget, days
    return paced


def plan_of(name, problem, state, rng, previous=None):
    """The named planner's plan {week: Stay} and its route from `state`; `previous` warm-starts the search."""
    if name == "ceiling":
        name = "receding_horizon"
    if name == "paced_greedy":
        plan, route = problem.plan_season(paced_state(problem, state), warm_start=previous)[:2]
        return plan, route
    if name != "random":
        plan, route = problem.plan_season(state, warm_start=previous)[:2]
        return plan, route
    if problem.available_days[state.week] < 1 or rng.random() < 0.5:
        return {}, None
    hubs = [
        hub
        for hub in range(problem.number_of_hubs)
        if problem.hubs_allowed[hub] and problem.legs.reachable[state.location, problem.location_of_hub[hub]]
    ]
    if not hubs:
        return {}, None
    hub = hubs[int(rng.integers(len(hubs)))]
    most = problem.available_days[state.week]
    if problem.location_of_hub[hub] == problem.home:
        most = min(most, problem.home_days_left(state, state.week))  # the home outings left this week
        if most < 1:
            return {}, None
    stay = Stay(hub, int(rng.integers(1, most + 1)), int(rng.integers(2)))
    route = problem.evaluate({state.week: stay}, state)
    return ({state.week: stay}, route) if route.feasible else ({}, None)


# The passes of play_year's loop that do not bird, by kind; every year counts them in its result row's "skips".
SKIP_KINDS = ["past_this_week", "no_stays_or_infeasible", "starts_later", "went_home"]


def play_year(name, problem, world, locals_, seed, warm=True, first_seen=None, stop_day=None):
    """Play one year with one planner.

    Args:
        warm: start each week's plan from last week's; False plans from scratch, more slowly.
        first_seen: a dict to fill with {species number: the day (an ordinal) it was first found}.
        stop_day: an ordinal; the year ends before the first week whose next day to use is that day or later. The
            website demo (`bigbird/website/demo.py`) uses it to simulate the year up to each moment.

    Returns:
        A dict of results: species found, money, nights away, the trips, the skips and the January 1 forecast.
    """
    model = problem.model
    profile = problem.profile
    rarities = model.rarities
    rng = numpy.random.default_rng([seed, 3])
    start = state_on_january_1(problem)
    seen = numpy.zeros(problem.number_of_species, dtype=bool)
    money = 0.0
    nights = 0
    location = problem.home
    away_since = None
    car = CarState(problem, problem.home)  # the birder's own car and rental (planner.py)
    rental_paid = 0.0
    stayed_until = None  # away: the last day of the stay just done here (or of arriving)
    beliefs = {}  # rare bird number -> belief this week (the planner's)
    tried = set()
    trips = []
    week = 0
    previous_plan = None
    skips = {kind: 0 for kind in SKIP_KINDS}
    forecast = None  # the January 1 plan's own forecast: expected species by Dec 31, and its money

    def update_alerts(from_week, to_week, visited):
        # The planner's belief about every reported bird, updated week by week (report Sec. 2, Eq. 1)
        if rarities is None:
            return
        for w in range(from_week, to_week):
            for bird in world.rare_birds:
                if bird.first_week == w:
                    beliefs[bird.number] = rarities.next_week_belief(rarities.first_week_belief(), True, False)
                elif bird.number in beliefs and w > bird.first_week:
                    reported = w in bird.reported_weeks and w <= bird.last_week
                    missed = (bird.number, w) in tried and not seen[bird.species]
                    beliefs[bird.number] = rarities.next_week_belief(beliefs[bird.number], reported, missed)

    # A rental is paid when it ends (a flight out, or the trip's end); the plan counts one still open from the state's
    # rental_since, as it counts an open trip's nights from away_since.
    def pay_rentals():
        nonlocal money, rental_paid
        money += car.rental_money - rental_paid
        rental_paid = car.rental_money

    # A trip's nights away are paid when it ends.
    def close_trip(date, at_home=True):
        nonlocal nights, away_since, money, stayed_until
        stayed_until = None
        if away_since is not None:
            nights += max(date - away_since, 0)
            money += problem.away_per_night * max(date - away_since, 0)
        car.close(date, at_home)
        pay_rentals()
        away_since = None

    # Travel one leg of the plan; a leg with no day of its own is dated `date`.
    def travel_leg(leg, date):
        nonlocal money, away_since, location, stayed_until
        money += leg["money"]
        departure = leg["dates"][0] if leg["dates"] else leg.get("day", date)
        arrival = leg["dates"][-1] if leg["dates"] else leg.get("day", date)
        if leg["from"] != problem.home and stayed_until is not None:  # the nights waited here, at its lodging
            money += problem.stay_lodging_extra(leg["from"], range(stayed_until + 1, departure))
        stayed_until = arrival
        if leg["from"] == problem.home:
            away_since = departure
        car.leg(leg["from"], leg["to"], leg["mode"], departure, arrival)
        pay_rentals()
        location = leg["to"]
        return arrival

    def outing_day(hub, w, day_plan, visited, date=None):
        nonlocal money
        money += day_plan["money"]
        found = world.outing(hub, w, day_plan["hotspots"])
        for bird in world.rare_found(hub, w, day_plan["hotspots"], tried):
            found.add(bird.species)
        for species in found:
            if first_seen is not None and not seen[species]:
                first_seen[species] = date
            seen[species] = True

    first_day = None  # the first date still to use (after a stay: the next day, so the trip home can be that weekend)
    week_used = False
    home_days = {}  # week -> the days birded at home that week, since home outings are capped per week

    # On to a later point of the year; the planner's beliefs move on week by week.
    def move_to(new_week, new_first_day, used):
        nonlocal week, first_day, week_used
        update_alerts(week, new_week, ())
        if new_week != week:
            used = False if new_first_day is None or problem.week_of_date(new_first_day - 1) != new_week else used
        week, first_day, week_used = new_week, new_first_day, used

    while week < NUMBER_OF_WEEKS:
        if (
            stop_day is not None
            and (first_day or min(problem.dates_by_week[week] or [problem.last_day_of_year])) >= stop_day
        ):
            break
        if first_day is not None and (not problem.dates_by_week[week] or first_day > max(problem.dates_by_week[week])):
            skips["past_this_week"] += 1
            move_to(week + 1, None, False)
            continue
        alerts = tuple(
            ContinentalAlert(
                number,
                world.rare_birds[number].species,
                world.rare_birds[number].hub,
                world.rare_birds[number].hotspot,
                belief,
            )
            for number, belief in beliefs.items()
            if belief.sum() > 1e-3 and not seen[world.rare_birds[number].species]
        )
        budget = start.budget_remaining - money if problem.has_money_limit else math.inf
        days_left = start.days_away_left - nights if problem.has_days_limit else math.inf
        state = ContinentalState(
            week,
            budget,
            days_left,
            location,
            seen.copy(),
            alerts,
            car.rental_since,
            away_since,
            first_day,
            week_used,
            car_at=car.car_at,
            rental_at=car.rental_at,
            stayed_until=stayed_until if location != problem.home else None,
            home_days_this_week=home_days.get(week, 0),
        )
        plan, own_route = plan_of(name, problem, state, rng, previous_plan if warm else None)
        previous_plan = plan
        route = problem.evaluate(plan, state)
        if forecast is None:
            forecast_route = own_route if own_route is not None else route
            forecast = {
                "expected_species": float(forecast_route.value),
                "money": float(forecast_route.money),
                "nights_away": int(forecast_route.nights_away),
            }
        if len(route.stays) == 0 and location != problem.home and route.legs and route.legs[-1]["to"] == problem.home:
            # Nothing more is planned: go home now, by way of the birder's own car if it was left away
            today = first_day or min(problem.dates_by_week[week] or [problem.last_day_of_year])
            for leg in route.legs:
                arrival = travel_leg(leg, today)
            close_trip(arrival)
        if len(route.stays) == 0 or not route.feasible:
            skips["no_stays_or_infeasible"] += 1
            move_to(week + 1, None, False)
            continue
        first = route.stays[0]
        # The legs before the first stay, by their place in the route. Selecting them by date would also catch a short
        # drive with no day of its own from anywhere in the year.
        legs = route.legs[: first["legs_before"]]
        starts = min(
            [leg["dates"][0] if leg["dates"] else leg.get("day", first["dates"][0]) for leg in legs]
            + [first["dates"][0]]
        )
        if starts > max(problem.dates_by_week[week] or [0]):
            skips["starts_later"] += 1
            move_to(week + 1, None, False)  # the next trip starts later: nothing this week
            continue
        if name == "paced_greedy":  # its outings, too, within this week's allowance
            budget = paced_state(problem, state).budget_remaining
        weights = problem.future_missed(
            ContinentalState(first["week"], budget, days_left, location, seen, alerts), plan
        )
        # The money for this trip's outings, on the road and at the stay: what the plan set aside for them plus the
        # plan's slack. The days re-planned locally never spend more (plan_days in bigbird/continental/stay.py).
        allowance = None
        if problem.has_money_limit:
            set_aside = float(
                problem.package_money[first["stay"].hub][first["week"], first["stay"].package, first["stay"].days - 1]
            )
            for leg in legs:
                hubs_on_days = leg["corridor"]
                for day, date in enumerate(leg["dates"]):
                    if (
                        day < len(hubs_on_days)
                        and hubs_on_days[day] >= 0
                        and model.packages[hubs_on_days[day]] is not None
                    ):
                        set_aside += float(problem.corridor_money[hubs_on_days[day]][problem.week_of_date(date)])
            allowance = set_aside + max(budget - route.money, 0.0)
        # The travel: fares, the dates away, and a short outing on each day on the road. A trip home ends the committed
        # part, and planning goes on from home the day after arriving.
        went_home = False
        for leg in legs:
            travel_leg(leg, first["dates"][0])
            hubs_on_days = leg["corridor"]
            for day, date in enumerate(leg["dates"]):
                if day < len(hubs_on_days) and hubs_on_days[day] >= 0 and model.packages[hubs_on_days[day]] is not None:
                    hub = hubs_on_days[day]
                    w = problem.week_of_date(date)
                    road = plan_road_day(
                        locals_.get(hub), w, seen, weights, alerts, problem.detection_probability, allowance
                    )
                    if road is not None:
                        outing_day(hub, w, road, None, date)
                        if allowance is not None:
                            allowance -= road["money"]
            if leg["to"] == problem.home:
                arrival = (
                    leg["dates"][-1] if leg["dates"] else leg.get("day", first_day or min(problem.dates_by_week[week]))
                )
                close_trip(arrival)
                went_home = True
                arrival_week = max(week, problem.week_of_date(arrival))
                move_to(arrival_week, arrival + 1, week_used if arrival_week == week else False)
                break
        if went_home:
            skips["went_home"] += 1
            continue
        # The stay: each day, plan the rest of the stay and take today's outing
        stay = first["stay"]
        if first["location"] != problem.home and away_since is None:
            away_since = first["dates"][0]
        if first["arrived"] and first["location"] != problem.home:
            money += float(problem.access_costs[stay.hub])
        if first["location"] != problem.home:
            money += problem.stay_lodging_extra(stay.hub, first["dates"])
        local = locals_.get(stay.hub)
        done = []
        # The stay package's expected new species given the year list at the stay's start, against what the stay adds
        before_stay = int(seen.sum())
        try:
            index = problem.model.packages[stay.hub].species_index
            chances = problem.visit_chances(first["week"], "stay", stay.hub, stay.package, stay.days)
            expected_here = float(((~seen[index]) * chances).sum())
        except Exception:  # a hub without packages, in some of the random baseline's stays: not recorded
            expected_here = None
        # A day that shares a short drive (a leg with no day of its own) has only the hours the drive leaves
        limit = profile.outing_hours_limit
        arriving = legs[-1:] if first["arrived"] else []  # the leg that arrives here (route order)
        arrival_hours = arriving[-1]["hours"] if arriving and not arriving[-1]["dates"] else None
        # The leg leaving this stay: the next one in route order, if it comes before the next stay's legs
        next_legs = route.stays[1]["legs_before"] if len(route.stays) > 1 else len(route.legs)
        after = route.legs[first["legs_before"]] if first["legs_before"] < next_legs else None
        departure_hours = after["hours"] if after is not None and not after["dates"] else None
        for number in range(len(first["dates"])):
            day_limit = None
            if number == 0 and arrival_hours is not None:
                day_limit = limit - arrival_hours
            if number == len(first["dates"]) - 1 and departure_hours is not None:
                day_limit = min(day_limit if day_limit is not None else limit, limit - departure_hours)
            days = plan_days(
                local,
                first["week"],
                len(first["dates"]) - number,
                seen,
                weights,
                done,
                alerts,
                problem.detection_probability,
                max_hours=day_limit,
                money_left=allowance,
            )
            if not days:
                break
            outing_day(stay.hub, first["week"], days[0], None, first["dates"][number])
            if allowance is not None:
                allowance -= days[0]["money"]
            done.extend(days[0]["hotspots"])
        location = first["location"]
        if location == problem.home:
            home_days[first["week"]] = home_days.get(first["week"], 0) + len(first["dates"])
        # How the birder got here, for the map of figures/figure1.py: the arriving leg's mode and origin ("home" or
        # a hub id), or None when the stay continues where the birder already was
        came = arriving[-1] if arriving else None
        came_from = (
            None if came is None else ("home" if came["from"] == problem.home else problem.hubs[came["from"]].id)
        )
        trips.append(
            {
                "week": first["week"],
                "hub": problem.hubs[stay.hub].id,
                "days": len(first["dates"]),
                "species_so_far": int(seen.sum()),
                "mode": came["mode"] if came else None,
                "from": came_from,
                "expected_new": expected_here,
                "found_new": int(seen.sum()) - before_stay,
                "at_home": bool(location == problem.home),
            }
        )
        update_alerts(week, first["week"], ())
        stayed_until = first["dates"][-1]
        # A short drive home on the stay's last day (a leg with no day of its own) is driven now. Left for next week's
        # plan, the birder would wait at the hub, be away on home days (making a weekend birder's plans infeasible) and
        # pay for every night until then.
        if after is not None and not after["dates"] and after["to"] == problem.home:
            arrival = travel_leg(after, first["dates"][-1])
            close_trip(arrival)
        week, first_day, week_used = first["week"], first["dates"][-1] + 1, True
    if location != problem.home:
        hops = car.way_home(location)
        if all(choice.reachable[a, b] for a, b, choice in hops):
            money += sum(float(choice.money[a, b]) for a, b, choice in hops)
        close_trip(problem.last_day_of_year, at_home=False)
    return {
        "planner": name,
        "seed": seed,
        "species": int(seen.sum()),
        "money": money,
        "nights_away": nights,
        "trips": trips,
        "first_stay_week": min((trip["week"] for trip in trips), default=None),
        "skips": skips,
        "forecast_january_1": forecast,
    }


def play_year_all(
    model_folder,
    profile,
    year,
    seed,
    planners,
    world_folder=None,
    travel_folder=None,
    replay_folder=None,
    search=None,
    replay_rule="own",
):
    """Play one year with every planner in the same world (common random numbers).

    The ceiling is receding horizon planning with the world's own tables, day plans included: it knows each week's real
    chances, not which birds turn up. Everything else is the same: the world, the random numbers and the rare birds.

    Args:
        replay_folder: play every planner in the replay world (ContinentalReplayWorld) on this extract; each row then
            gets the fallback counts ("replay_fallbacks": {hub id: [replayed, fallen back]}).
        search: the year planner's search settings, {"sweeps": the local-change pass's sweeps, "best_of": K}.
        replay_rule: the replay world's rule for a hotspot-week with no checklist (REPLAY_RULES).

    Returns:
        One result row per planner, from play_year.
    """
    model = ContinentalModel(model_folder, profile)
    world_model = ContinentalModel(world_folder, profile, packages=False) if world_folder else None
    results = []
    for name in planners:
        started = time.time()
        if name == "ceiling":
            if world_folder is None:
                raise ValueError("the ceiling needs a world (--world)")
            ceiling_model = ContinentalModel(world_folder, profile)
            world = (
                ContinentalReplayWorld(
                    ceiling_model, seed, world_model, rare_model=model, replay_folder=replay_folder, rule=replay_rule
                )
                if replay_folder
                else ContinentalWorld(ceiling_model, seed, world_model, rare_model=model)
            )
            problem = make_planner("receding_horizon", ceiling_model, profile, year, travel_folder)
            with_search(problem, search)
            results.append(play_year("ceiling", problem, world, HubLocals(ceiling_model, profile), seed))
        else:
            world = (
                ContinentalReplayWorld(model, seed, world_model, replay_folder=replay_folder, rule=replay_rule)
                if replay_folder
                else ContinentalWorld(model, seed, world_model)
            )
            problem = make_planner(name, model, profile, year, travel_folder)
            with_search(problem, search)
            results.append(play_year(name, problem, world, HubLocals(model, profile), seed))
        results[-1]["seconds"] = round(time.time() - started, 1)  # this planner's year, one core
        if replay_folder:
            results[-1]["replay_fallbacks"] = {
                problem.model.hubs[hub].id: counts for hub, counts in world.fallbacks.items()
            }
            results[-1]["replay_fallback_density"] = dict(world.fallback_density)
            results[-1]["replay_rule"] = world.rule
            results[-1]["replay_outing_density"] = dict(world.outing_density)
            results[-1]["replay_moved"] = {"outings": world.moved, "km": world.moved_km}
    return results


def with_search(problem, search):
    """Apply the search settings of play_year_all to a problem."""
    if search:
        if search.get("sweeps"):
            problem.ascent_sweeps = int(search["sweeps"])
        if search.get("best_of"):
            problem.best_of = int(search["best_of"])
    return problem
