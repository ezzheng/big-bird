"""Real birders' ABA year lists from eBird, to put the planner's species counts on their scale (report App. E).

    python -m experiments.real_year_lists --model data/continental/aba_2016_2024 \
        --private data/hubs_private/real_year_lists --out report/results/continental/real_year_lists.json

The slim eBird copies (`pipeline/slim_ebd.py`) have no OBSERVER ID, so it is read from the sampling files and joined
to the slim observations on SAMPLING EVENT IDENTIFIER. Each observer's list for each year 2016-2025 is counted four
ways:

    a. every ABA-countable species (`countable` in `pipeline/build_hub_tables.py`), from any checklist;
    b. only the species the planning tables give a real chance (REAL_CHANCE at some hotspot in some week);
    c. as b, only from checklists under the planner's rules (`usable_checklist`: complete, at a hotspot, at most
       MAX_DISTANCE_KM and MAX_DURATION_MINUTES);
    d. as b, only from checklists at public hotspots (LOCALITY TYPE H).

A shared checklist (GROUP IDENTIFIER) counts once for each of its observers. Observer ids and each observer's lists stay
in --private; --out holds percentiles and counts only, and no observer is named. eBird withholds its sensitive species
from everyone, so both the real lists and the planner miss them. To keep memory down, checklists, observers, years and
species are integer codes, and the (observer, year, species) keys are de-duplicated in chunks.
"""

import argparse
import json
import os
import time

import numpy

from bigbird.continental.hubs import load_hub_catalog
from bigbird.continental.model import alert_only_species, has_tables, hub_planning_tables
from pipeline import build_hub_tables as builder

FIRST_YEAR, LAST_YEAR = 2016, 2025
YEARS = LAST_YEAR - FIRST_YEAR + 1
SPECIES_BITS = 12  # up to 4,096 species codes
YEAR_BITS = 4
FLAG_USABLE, FLAG_HOTSPOT = 1, 2
FLAG_BITS = 2
CHUNK = 20_000_000
MIN_LIST = 100  # the percentiles are over observers with at least this many species
REAL_CHANCE = 0.05


def event_number(text):
    """'S123456789' -> 123456789; eBird's checklist ids are S and digits."""
    return int(text[1:]) if text and text[0] == "S" else -1


def observer_number(text):
    """'obsr123456' -> 123456."""
    return int(text[4:]) if text.startswith("obsr") else -1


def group_number(text):
    return int(text[1:]) if text and text[0] == "G" else 0


def read_checklists(sampling_files, first_year=FIRST_YEAR, last_year=LAST_YEAR, log=print):
    """Read every checklist of the years from the sampling files.

    Returns:
        Arrays sorted by event number: event number, observer number, year index and flags (usable, hotspot).
    """
    builder.NEEDED_COLUMNS.add("OBSERVER ID")
    events, observers, years, flags, groups = (
        (numpy.zeros(0, numpy.int64),) * 2 + (numpy.zeros(0, numpy.int8),) * 2 + (numpy.zeros(0, numpy.int64),)
    )
    parts = []
    buffer = ([], [], [], [], [])

    def flush():
        if buffer[0]:
            parts.append(
                (
                    numpy.array(buffer[0], numpy.int64),
                    numpy.array(buffer[1], numpy.int64),
                    numpy.array(buffer[2], numpy.int8),
                    numpy.array(buffer[3], numpy.int8),
                    numpy.array(buffer[4], numpy.int64),
                )
            )
            for b in buffer:
                b.clear()

    required = builder.SAMPLING_REQUIRED + ["OBSERVER ID"]
    for row in builder.ebd_rows(sampling_files, "sampling (observers)", required):
        year = int(row["OBSERVATION DATE"][:4])
        if not first_year <= year <= last_year:
            continue
        flag = (FLAG_USABLE if builder.usable_checklist(row, first_year, last_year) else 0) | (
            FLAG_HOTSPOT if row.get("LOCALITY TYPE") == "H" else 0
        )
        buffer[0].append(event_number(row["SAMPLING EVENT IDENTIFIER"]))
        buffer[1].append(observer_number(row["OBSERVER ID"]))
        buffer[2].append(year - first_year)
        buffer[3].append(flag)
        buffer[4].append(group_number(row.get("GROUP IDENTIFIER", "")))
        if len(buffer[0]) >= CHUNK:
            flush()
            log("{:,} checklists read".format(sum(len(p[0]) for p in parts)))
    flush()
    if parts:
        events, observers, years, flags, groups = (numpy.concatenate([p[i] for p in parts]) for i in range(5))
    order = numpy.argsort(events, kind="stable")
    events, observers, years, flags, groups = events[order], observers[order], years[order], flags[order], groups[order]
    # A shared checklist once per observer: of an observer's copies of one group, the first (lowest id) is kept
    keyed = groups > 0
    if keyed.any():
        key = groups[keyed] * (1 << 23) + (observers[keyed] % (1 << 23))
        first = numpy.zeros(int(keyed.sum()), dtype=bool)
        k_order = numpy.lexsort((events[keyed], key))
        sorted_key = key[k_order]
        first_sorted = numpy.r_[True, sorted_key[1:] != sorted_key[:-1]]
        first[k_order] = first_sorted
        keep = numpy.ones(len(events), dtype=bool)
        keep[numpy.flatnonzero(keyed)[~first]] = False
        events, observers, years, flags, groups = events[keep], observers[keep], years[keep], flags[keep], groups[keep]
    log(
        "{:,} checklists in {}-{} ({:,} observers)".format(
            len(events), first_year, last_year, len(numpy.unique(observers))
        )
    )
    return events, observers, years, flags


def read_observations(observation_files, checklists, codes, log=print):
    """Read the observations and join them to the checklists.

    Returns:
        (the unique (observer code, year, species code, flags) keys, the species names by code, the observer ids by
        code).
    """
    events, observers, years, flags = checklists
    observer_ids, observer_code = numpy.unique(observers, return_inverse=True)
    species_of, names = {}, []
    on_list = {}
    numbers, species_codes = [], []
    parts = []

    def join():
        if not numbers:
            return
        number, code = numpy.array(numbers, numpy.int64), numpy.array(species_codes, numpy.int64)
        numbers.clear()
        species_codes.clear()
        at = numpy.minimum(numpy.searchsorted(events, number), len(events) - 1)
        found = events[at] == number  # not a checklist of the years (or a group copy left out): dropped
        at, code = at[found], code[found]
        key = (
            ((observer_code[at].astype(numpy.int64) << YEAR_BITS) | years[at].astype(numpy.int64)) << SPECIES_BITS
            | code
        ) << FLAG_BITS | flags[at].astype(numpy.int64)
        parts.append(numpy.unique(key))

    for row in builder.ebd_rows(observation_files, "observations (year lists)", builder.OBSERVATIONS_REQUIRED):
        if not builder.countable(row):
            continue
        name = row["COMMON NAME"]
        if name not in on_list:
            on_list[name] = codes.code_of(name) is not None
        if not on_list[name]:
            continue
        if name not in species_of:
            species_of[name] = len(names)
            names.append(name)
        numbers.append(event_number(row["SAMPLING EVENT IDENTIFIER"]))
        species_codes.append(species_of[name])
        if len(numbers) >= CHUNK:
            join()
            merged = numpy.unique(numpy.concatenate(parts))
            parts[:] = [merged]
            log("{:,} (observer, year, species) keys so far".format(len(merged)))
    join()
    merged = numpy.unique(numpy.concatenate(parts)) if parts else numpy.zeros(0, numpy.int64)
    return merged, names, observer_ids


def year_lists(keys, species_wanted, flag_wanted=0):
    """Each observer's yearly count of the species in `species_wanted`, from checklists with every bit of `flag_wanted`.

    Args:
        species_wanted: a boolean array by species code.

    Returns:
        Arrays (observer code, year index, count).
    """
    flag = keys & ((1 << FLAG_BITS) - 1)
    species = (keys >> FLAG_BITS) & ((1 << SPECIES_BITS) - 1)
    observer_year = keys >> (FLAG_BITS + SPECIES_BITS)
    chosen = species_wanted[species] & ((flag & flag_wanted) == flag_wanted)
    # one (observer, year, species) once, whatever its flags
    unique = numpy.unique((observer_year[chosen] << SPECIES_BITS) | species[chosen])
    pairs, counts = numpy.unique(unique >> SPECIES_BITS, return_counts=True)
    return pairs >> YEAR_BITS, pairs & ((1 << YEAR_BITS) - 1), counts


def percentiles(years, counts):
    """Per year: the highest list, the 10th highest, and the 99th, 95th and 90th percentiles of lists of MIN_LIST+."""
    out = {}
    for year in range(YEARS):
        mine = numpy.sort(counts[years == year])[::-1]
        if not len(mine):
            continue
        active = mine[mine >= MIN_LIST]
        out[str(FIRST_YEAR + year)] = {
            "highest": int(mine[0]),
            "tenth_highest": int(mine[9]) if len(mine) >= 10 else None,
            "observers_with_100_or_more": int(len(active)),
            **(
                {
                    "p99": float(numpy.percentile(active, 99)),
                    "p95": float(numpy.percentile(active, 95)),
                    "p90": float(numpy.percentile(active, 90)),
                }
                if len(active)
                else {}
            ),
        }
    return out


def real_chance_species(model):
    """The names of the species the planner gives a real chance.

    That is REAL_CHANCE at some hotspot in some week of some hub's planning tables, with each hub's rare and alert-only
    species left out, as `concentration` in `experiments/continental_report.py` counts them.
    """
    alert_only = alert_only_species(model)
    names = set()
    for hub in load_hub_catalog(os.path.join(model, "hubs.json")):
        if not has_tables(model, hub.id):
            continue
        tables = hub_planning_tables(model, hub.id, alert_only)
        best = numpy.asarray(tables.probabilities).max(axis=(0, 1))
        names.update(name for name, b in zip(tables.species_names(), best) if b >= REAL_CHANCE)
    return names


def run(model, private, out, sampling_files=None, observation_files=None, codes_file=None, log=print):
    """Count the year lists, save the observer-level lists in `private` and write the summary to `out`."""
    with open(os.path.join(model, "build_settings.json")) as f:
        settings = json.load(f)
    sampling_files = sampling_files or settings["sampling_files"]
    observation_files = observation_files or settings["observation_files"]
    codes = builder.read_aba_codes(codes_file or settings["aba_codes"])
    started = time.time()
    checklists = read_checklists(sampling_files, log=log)
    keys, names, observer_ids = read_observations(observation_files, checklists, codes, log=log)
    checklists = None
    os.makedirs(private, exist_ok=True)  # the keys, to count again without a pass over the files (private)
    numpy.savez_compressed(os.path.join(private, "keys.npz"), keys=keys, observer_ids=observer_ids)
    with open(os.path.join(private, "species_names.json"), "w") as f:
        json.dump(names, f)
    real = real_chance_species(model)
    every = numpy.ones(len(names), dtype=bool)
    reliable = numpy.array([name in real for name in names], dtype=bool)
    counts = {
        "a_every_aba_species": (every, 0),
        "b_real_chance_species": (reliable, 0),
        "c_real_chance_planner_rules": (reliable, FLAG_USABLE),
        "d_real_chance_public_hotspots": (reliable, FLAG_HOTSPOT),
    }
    summary = {
        "years": [FIRST_YEAR, LAST_YEAR],
        "species_with_a_real_chance": int(len(real)),
        "aba_countable_species_reported": int(len(numpy.unique((keys >> FLAG_BITS) & ((1 << SPECIES_BITS) - 1)))),
        "min_list_for_percentiles": MIN_LIST,
        "counts": {},
    }
    os.makedirs(private, exist_ok=True)
    for label, (wanted, flag) in counts.items():
        observer, year, count = year_lists(keys, wanted, flag)
        summary["counts"][label] = percentiles(year, count)
        numpy.savez_compressed(
            os.path.join(private, label + ".npz"), observer=observer_ids[observer], year=year + FIRST_YEAR, count=count
        )
    # What the top real lists have that the tables do not plan for: species outside the real-chance set (rare birds,
    # boats)
    observer, year, count = year_lists(keys, every, 0)
    gaps = {}
    species = (keys >> FLAG_BITS) & ((1 << SPECIES_BITS) - 1)
    owner = keys >> (FLAG_BITS + SPECIES_BITS)
    for y in range(YEARS):
        mine = numpy.flatnonzero(year == y)
        if not len(mine):
            continue
        top = mine[numpy.argsort(count[mine])[::-1][:10]]
        missing = []
        for index in top:
            pair = (int(observer[index]) << YEAR_BITS) | y
            listed = numpy.unique(species[owner == pair])
            missing.append(int((~reliable[listed]).sum()))
        gaps[str(FIRST_YEAR + y)] = {
            "top_10_lists_species_outside_real_chance": missing,
            "median": float(numpy.median(missing)),
        }
    summary["top_lists_outside_the_tables"] = gaps
    summary["seconds"] = round(time.time() - started)
    summary["privacy"] = (
        "percentiles and counts only; observer ids and lists are in data/hubs_private/ and never committed"
    )
    if out:
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        with open(out, "w") as f:
            json.dump(summary, f, indent=1)
    return summary


def main(arguments=None):
    parser = argparse.ArgumentParser(description="real birders' ABA year lists from eBird (percentiles only)")
    parser.add_argument(
        "--model", required=True, help="the planning tables (their real-chance species and build files)"
    )
    parser.add_argument("--private", required=True, help="where observer-level lists go (data/hubs_private/...)")
    parser.add_argument("--out", required=True)
    parser.add_argument("--sampling", nargs="*")
    parser.add_argument("--observations", nargs="*")
    parser.add_argument("--aba-codes")
    args = parser.parse_args(arguments)
    started = time.time()
    summary = run(
        args.model,
        args.private,
        args.out,
        args.sampling,
        args.observations,
        args.aba_codes,
        lambda text: print("[{:6.0f} s] {}".format(time.time() - started, text), flush=True),
    )
    print(json.dumps({k: v for k, v in summary.items() if k != "counts"}, indent=1))
    for label, by_year in summary["counts"].items():
        print(label, {y: (v["highest"], v["tenth_highest"], v.get("p99")) for y, v in by_year.items()})


if __name__ == "__main__":
    main()
