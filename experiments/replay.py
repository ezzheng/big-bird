r"""The real-checklist replay: outings scored on real 2025 checklists instead of the model (report App. C).

In the simulated years the world is drawn from the 2025 tables with the model's own formula, so a wrong model would
never show. Here a stop finds the regular species of one real 2025 checklist of REPLAY_MINUTES from that hotspot and
3-week window, drawn at random, the same draw for every planner. Rare birds stay in the model, with the same alert draws
as in the simulation. Each simulated year is played twice, in the model's world and in the replay, with the same seeds.

Every time receding horizon goes out, a random affordable outing from the same state is also scored, but not taken. If
only the planner's outings find less than expected, it is picking the luckiest of noisy estimates (the winner's
curse); if random outings do too, the cause is in the data.

    python -m experiments.run replay --tables data/tables/bay_area_2016_2024 --checklists <checklists folder> \
        --situation <file> --out <folder>
"""

import math
import multiprocessing
import os

import numpy

from bigbird.inputs import NUMBER_OF_WEEKS, read_csv_rows, read_json, write_csv_rows, year_and_week
from bigbird.planner import State, best_greedy_plan, trips_of_action
from bigbird.situation import match_names
from experiments.baselines import make_planner
from experiments.compare import print_problem
from experiments.simulator import World, initial_state, is_terminal, load_problems, number_of_species_seen

REPLAY_YEAR = 2025
REPLAY_MINUTES = (30, 150)  # checklist lengths a stop may draw, fixed before the replay was run
REPLAY_PLANNERS = ["random", "greedy", "paced", "horizon-no-alerts", "horizon", "horizon-1stop", "oracle"]
PREDICTION_BINS = [0, 1, 2, 4, 8, 16, 32, 1000]  # bins of "expected new regular species" for the calibration


def replay_checklists(problem, checklists_folder, replay_year=REPLAY_YEAR):
    """The checklists of one year that a stop can draw.

    Returns:
        (species, pools): species[c] is checklist c's regular species, a boolean per species of the problem, and
        pools[(hotspot, week)] lists the checklists of REPLAY_MINUTES at that hotspot in weeks week - 1 to week + 1.
    """
    hotspot_of_locality = {}
    for index in range(len(problem.hotspot_locality_ids)):
        hotspot_of_locality[problem.hotspot_locality_ids[index]] = index
    species_index = {}
    for index in range(problem.number_of_table_species):
        species_index[problem.species_names[index]] = index
    seen_checklists = set()
    masks = []
    weeks_of_place = {}
    for row in read_csv_rows(os.path.join(checklists_folder, "checklists.csv.gz")):
        year, week = year_and_week(row["date"])
        minutes = float(row["minutes"])
        if (
            year != replay_year
            or row["checklist"] in seen_checklists
            or row["locality"] not in hotspot_of_locality
            or not REPLAY_MINUTES[0] <= minutes <= REPLAY_MINUTES[1]
        ):
            continue
        seen_checklists.add(row["checklist"])  # a shared group checklist once
        mask = numpy.zeros(problem.number_of_species, dtype=bool)
        for name in row["species"].split(";"):
            if name in species_index:
                mask[species_index[name]] = True
        weeks_of_place.setdefault(hotspot_of_locality[row["locality"]], []).append((week, len(masks)))
        masks.append(mask)
    pools = {}
    for hotspot, entries in weeks_of_place.items():
        for week in range(NUMBER_OF_WEEKS):
            pool = [number for checklist_week, number in entries if abs(checklist_week - week) <= 1]
            if len(pool) > 0:
                pools[(hotspot, week)] = numpy.array(sorted(pool))
    return numpy.array(masks), pools


class ReplayWorld(World):
    """The model's world, except that a stop finds the regular species of one drawn real checklist."""

    def __init__(self, world_problem, seed, belief_model, species, pools):
        World.__init__(self, world_problem, seed, belief_model)
        self.species = species
        self.pools = pools
        number_of_hotspots = len(world_problem.hotspot_probabilities_by_week[0])
        self.draws = numpy.random.default_rng([seed, 3]).random((NUMBER_OF_WEEKS, number_of_hotspots))
        self.empty_stops = 0  # stops of outings taken that had no qualifying checklist

    def detections(self, week, action):
        """The species found on `action` in `week`: at each stop, the regular species of its drawn checklist, if any."""
        detected = numpy.zeros(self.problem.number_of_species, dtype=bool)
        for trip in trips_of_action(action):
            for hotspot in self.problem.trips[trip].hotspot_indices:
                pool = self.pools.get((hotspot, week))
                if pool is not None:
                    detected |= self.species[pool[int(self.draws[week, hotspot] * len(pool))]]
        return detected

    def step(self, state, action):
        """World.step, counting the stops with no qualifying checklist."""
        for trip in trips_of_action(action):
            for hotspot in self.problem.trips[trip].hotspot_indices:
                if (hotspot, state.week) not in self.pools:
                    self.empty_stops += 1
        return World.step(self, state, action)


def expected_and_found(planning_problem, world, state, action):
    """Expected and found new regular species of one outing from `state` in `world`, without taking it."""
    number = planning_problem.number_of_table_species
    unseen = ~state.species_seen[:number]
    expected = float(planning_problem.trip_probabilities_by_week[state.week, action] @ unseen.astype(numpy.float32))
    found = int((world.detections(state.week, action)[:number] & unseen).sum())
    return expected, found


def replay_year(planning_problem, world, planner, planning_rng, state, random_rng):
    """Play one year for one planner in one world, from `state` to the end of the year.

    A week's second outing is counted given the first: its expected number counts each unseen species by its chance of
    being missed by the first, and its found number leaves out what the first found.

    Returns:
        {"new_species", "new_regular", "outings"}, where each outing is (week, expected new regular species at decision
        time, new regular species found, and the same two numbers for a random affordable outing drawn with random_rng).
    """
    number = planning_problem.number_of_table_species
    outings = []
    start_regular = int(state.species_seen[:number].sum())
    start_all = number_of_species_seen(state)
    while not is_terminal(world.problem, state):
        shown = state
        if getattr(planner, "sees_true_presence", False) and len(state.alerts) > 0:  # the oracle (baselines.py)
            shown = world.state_with_true_presence(state)
        action = planner.choose_action(planning_problem, shown, planning_rng)
        trips = trips_of_action(action)
        before = int(state.species_seen[:number].sum())
        week = state.week
        records = []
        unseen = ~state.species_seen[:number]
        chance_missing = unseen.astype(numpy.float32)  # per species, after the week's earlier outings
        found_earlier = numpy.zeros(number, dtype=bool)
        for trip in trips:
            if len(records) == 0:
                predicted = expected_and_found(planning_problem, world, state, trip)[0]
            else:
                predicted = float(planning_problem.trip_probabilities_by_week[week, trip] @ chance_missing)
            found_here = world.detections(week, trip)[:number] & unseen
            found = int((found_here & ~found_earlier).sum())
            chance_missing = chance_missing * (1 - planning_problem.trip_probabilities_by_week[week, trip])
            found_earlier = found_earlier | found_here
            affordable = [
                other for other in range(planning_problem.number_of_trips) if planning_problem.can_afford(state, other)
            ]
            random_outing = affordable[random_rng.integers(len(affordable))]
            random_predicted, random_found = expected_and_found(planning_problem, world, state, random_outing)
            records.append([week, predicted, found, random_predicted, random_found])
        state, reward = world.step(state, action)
        if len(records) == 1:  # one outing: what the week found (the same number, counted from the state)
            records[0][2] = int(state.species_seen[:number].sum()) - before
        for record in records:
            outings.append(tuple(record))
    return {
        "new_species": number_of_species_seen(state) - start_all,
        "new_regular": int(state.species_seen[:number].sum()) - start_regular,
        "outings": outings,
    }


def replay_years(job):
    """Replay a block of years (one job of the worker pool)."""
    planning_problem, world_problem, species, pools, planner_names, years, seed, november_state = job
    results = []
    for year in years:
        for world_name in ["model", "replay"]:
            for name in planner_names:
                for start in ["Jan 1", "Nov 10"]:
                    if start == "Nov 10" and (november_state is None or name != "horizon"):
                        continue
                    if world_name == "model":
                        world = World(world_problem, seed + year, planning_problem.alert_model)
                    else:
                        world = ReplayWorld(world_problem, seed + year, planning_problem.alert_model, species, pools)
                    state = initial_state(world_problem) if start == "Jan 1" else november_state
                    result = replay_year(
                        planning_problem,
                        world,
                        make_planner(name),
                        numpy.random.default_rng([seed + year, 1]),
                        state,
                        numpy.random.default_rng([seed + year, 4]),
                    )
                    result.update(
                        {
                            "year": year,
                            "world": world_name,
                            "planner": name,
                            "start": start,
                            "empty_stops": getattr(world, "empty_stops", 0),
                        }
                    )
                    results.append(result)
    return results


def november_state(planning_problem, situation_file):
    """The Nov 10 situation as a state of the planning problem.

    Its year list, its money (unlimited with no money limit) and the week of its date; its alerts are not carried over.
    """
    situation = read_json(situation_file)
    matched, unmatched = match_names(situation.get("species_seen", []), planning_problem.species_names)
    seen = numpy.zeros(planning_problem.number_of_species, dtype=bool)
    for name in matched:
        seen[planning_problem.species_names.index(name)] = True
    budget = float(situation["budget_remaining_dollars"]) if planning_problem.has_money_limit else math.inf
    return State(year_and_week(situation["date"])[1], budget, seen)


def mean_and_half_width(values):
    """A mean and its 95% interval half-width, 1.96 standard errors."""
    values = numpy.array(values, dtype=float)
    if len(values) < 2:
        return float(values.mean()), 0.0
    return float(values.mean()), float(1.96 * values.std(ddof=1) / numpy.sqrt(len(values)))


def replay(
    tables_folder,
    checklists_folder,
    situation_file,
    profile,
    number_of_years,
    seed,
    output_folder,
    workers,
    planner_short_names=None,
    replay_year=REPLAY_YEAR,
):
    """Replay `number_of_years` years for every planner in both worlds and write the replay CSV files.

    Args:
        situation_file: a Nov 10 situation to also replay receding horizon from; None skips it.
        planner_short_names: the planners to replay, None for REPLAY_PLANNERS; must include "horizon", since every
            planner is compared with it.
        replay_year: which year's checklists the stops draw.
    """
    planner_names = REPLAY_PLANNERS if planner_short_names is None else list(planner_short_names)
    if "horizon" not in planner_names:
        raise ValueError("replay compares every planner with receding horizon: include 'horizon' in --planners")
    planning_problem, world_problem = load_problems(tables_folder, None, profile, use_alerts=True)
    species, pools = replay_checklists(planning_problem, checklists_folder, replay_year)
    print_problem(planning_problem)
    print(
        "Replay: {:,} {} checklists of {}-{} minutes; {:,} of the {:,} (hotspot, week) cells have one".format(
            len(species),
            replay_year,
            REPLAY_MINUTES[0],
            REPLAY_MINUTES[1],
            len(pools),
            len(planning_problem.hotspot_names) * NUMBER_OF_WEEKS,
        )
    )
    start_state = november_state(planning_problem, situation_file) if situation_file is not None else None
    years_per_job = math.ceil(number_of_years / max(workers, 1))
    jobs = [
        (
            planning_problem,
            world_problem,
            species,
            pools,
            planner_names,
            range(first, min(first + years_per_job, number_of_years)),
            seed,
            start_state,
        )
        for first in range(0, number_of_years, years_per_job)
    ]
    if workers > 1:
        for variable in ["OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"]:
            os.environ[variable] = "1"  # one BLAS thread per process, as in experiments/simulator.py
        with multiprocessing.Pool(workers) as pool:
            results = [row for rows in pool.map(replay_years, jobs) for row in rows]
    else:
        results = [row for job in jobs for row in replay_years(job)]

    def runs(world, planner, start="Jan 1"):
        return sorted(
            [r for r in results if r["world"] == world and r["planner"] == planner and r["start"] == start],
            key=lambda r: r["year"],
        )

    # The planners in the model's world and in the replay, against receding horizon in the same years
    planner_rows = []
    print(
        "\n  {:20s} {:>7s} {:>16s} {:>18s}   {:>7s} {:>16s} {:>18s}   {:>11s}".format(
            "planner", "model", "regular", "vs horizon", "replay", "regular", "vs horizon", "empty stops"
        )
    )
    for name in planner_names:
        row = [name]
        text = "  {:20s}".format(name)
        for world in ["model", "replay"]:
            mine, reference = runs(world, name), runs(world, "horizon")
            total, total_half = mean_and_half_width([r["new_species"] for r in mine])
            regular, regular_half = mean_and_half_width([r["new_regular"] for r in mine])
            difference, difference_half = mean_and_half_width(
                [a["new_species"] - b["new_species"] for a, b in zip(mine, reference)]
            )
            row += [
                round(total, 3),
                round(total_half, 3),
                round(regular, 3),
                round(regular_half, 3),
                round(difference, 3),
                round(difference_half, 3),
            ]
            text += " {:7.1f} {:9.1f} +/- {:4.1f} {:+10.1f} +/- {:4.1f}  ".format(
                total, regular, regular_half, difference, difference_half
            )
        empty = numpy.mean([r["empty_stops"] for r in runs("replay", name)])
        row.append(round(float(empty), 2))
        planner_rows.append(row)
        print(text + " {:11.1f}".format(empty))
    # Every replayed year, so that two runs on the same draws can be compared year by year
    write_csv_rows(
        os.path.join(output_folder, "replay_years.csv"),
        ["year", "world", "planner", "start", "new_species", "new_regular", "outings"],
        [
            [r["year"], r["world"], r["planner"], r["start"], r["new_species"], r["new_regular"], len(r["outings"])]
            for r in sorted(results, key=lambda r: (r["world"], r["planner"], r["start"], r["year"]))
        ],
    )
    write_csv_rows(
        os.path.join(output_folder, "replay_planners.csv"),
        ["planner"]
        + [
            "{}_{}".format(world, column)
            for world in ["model", "replay"]
            for column in [
                "new_species",
                "half_width",
                "new_regular",
                "regular_half_width",
                "difference_vs_horizon",
                "difference_half_width",
            ]
        ]
        + ["replay_empty_stops_per_year"],
        planner_rows,
    )

    # Calibration of receding horizon's outings and of random affordable outings from the same states: expected new
    # regular species against found, in bins of the expected number
    calibration_rows = []
    print("\n  Expected new regular species (model) against found: receding horizon's outings, and random ones")
    print(
        "  {:12s} {:>8s} {:>9s} {:>7s} {:>7s}   {:>8s} {:>9s} {:>7s} {:>7s}".format(
            "expected", "chosen", "expected", "model", "replay", "random", "expected", "model", "replay"
        )
    )
    for low, high in zip(PREDICTION_BINS[:-1], PREDICTION_BINS[1:]):
        row = [low, high]
        for chosen in [True, False]:
            found = {}
            predicted = []
            for world in ["model", "replay"]:
                cases = []
                for r in runs(world, "horizon"):
                    for _week, p, f, random_p, random_f in r["outings"]:
                        if chosen:
                            cases.append((p, f))
                        else:
                            cases.append((random_p, random_f))
                cases = [(p, f) for p, f in cases if low <= p < high]
                found[world] = [f for p, f in cases]
                predicted = [p for p, f in cases]
            if len(predicted) == 0:
                row += [0, "", "", ""]
                continue
            row += [
                len(predicted),
                round(float(numpy.mean(predicted)), 3),
                round(float(numpy.mean(found["model"])), 3),
                round(float(numpy.mean(found["replay"])), 3),
            ]
        if row[2] == 0 and row[6] == 0:
            continue
        calibration_rows.append(row)
        text = "  {:4g} to {:4g}".format(low, high)
        for first in [2, 6]:
            if row[first] == 0:
                text += " {:8d} {:>9s} {:>7s} {:>7s}  ".format(0, "", "", "")
            else:
                text += " {:8d} {:9.2f} {:7.2f} {:7.2f}  ".format(
                    row[first], row[first + 1], row[first + 2], row[first + 3]
                )
        print(text)
    write_csv_rows(
        os.path.join(output_folder, "replay_calibration.csv"),
        [
            "expected_low",
            "expected_high",
            "outings",
            "mean_expected",
            "mean_found_model",
            "mean_found_replay",
            "random_outings",
            "random_mean_expected",
            "random_mean_found_model",
            "random_mean_found_replay",
        ],
        calibration_rows,
    )
    # Found / expected over the typical outings (2-16 expected new species), with a 95% interval over the independent
    # years
    print("\n  Found / expected in the replay, outings of 2-16 expected new regular species:")
    ratio_rows = []
    for chosen in [True, False]:
        ratios = []
        for r in runs("replay", "horizon"):
            expected_sum = 0.0
            found_sum = 0
            for _week, p, f, random_p, random_f in r["outings"]:
                if not chosen:
                    p, f = random_p, random_f
                if 2 <= p < 16:
                    expected_sum += p
                    found_sum += f
            if expected_sum > 0:
                ratios.append(found_sum / expected_sum)
        ratio, half = mean_and_half_width(ratios) if len(ratios) > 0 else (float("nan"), float("nan"))
        ratio_rows.append(["receding horizon's" if chosen else "random affordable", round(ratio, 3), round(half, 3)])
        print(
            "    {:32s} {:.3f} +/- {:.3f}".format(
                "receding horizon's outings" if chosen else "random affordable outings", ratio, half
            )
        )
    write_csv_rows(
        os.path.join(output_folder, "replay_found_over_expected.csv"),
        ["outings", "found_over_expected_2_to_16", "half_width_95"],
        ratio_rows,
    )

    # The plan's prediction from Jan 1 and from Nov 10, against the model's world and the replay
    totals_rows = []
    print(
        "\n  Receding horizon: the plan's expected new species, against the mean over {} years".format(number_of_years)
    )
    for start, state in [("Jan 1", initial_state(world_problem)), ("Nov 10", start_state)]:
        if state is None:
            continue
        plan, predicted = best_greedy_plan(planning_problem, state)
        model, model_half = mean_and_half_width([r["new_species"] for r in runs("model", "horizon", start)])
        replayed, replayed_half = mean_and_half_width([r["new_species"] for r in runs("replay", "horizon", start)])
        totals_rows.append(
            [
                start,
                round(predicted, 3),
                round(model, 3),
                round(model_half, 3),
                round(replayed, 3),
                round(replayed_half, 3),
            ]
        )
        print(
            "  from {:6s}: plan {:6.1f} · model's world {:6.1f} +/- {:.1f} · replay {:6.1f} +/- {:.1f}".format(
                start, predicted, model, model_half, replayed, replayed_half
            )
        )
    write_csv_rows(
        os.path.join(output_folder, "replay_totals.csv"),
        ["start", "plan_expected", "model_mean", "model_half_width", "replay_mean", "replay_half_width"],
        totals_rows,
    )
    return planner_rows, calibration_rows, totals_rows, ratio_rows
