"""Extracts the real 2025 checklists at the planning tables' hotspots, for the replay world of the continental
experiments (experiments/continental_simulator.py, Sec. 5).

One pass over the EBD files the model was built from (its build_settings.json) keeps every usable 2025 checklist
(build_hub_tables.usable_checklist: complete, at a hotspot, an allowed protocol, at most 6 h and 10 km) at a hotspot
of the model, counting a shared checklist (one GROUP IDENTIFIER) once. Each hub gets <out>/<hub id>.npz:
    row      int32   the planning tables' hotspot row (hotspots.csv's order; a compact model's member localities map
                     to their stop's row)
    week     int8    the planner's week (bigbird.inputs.year_and_week)
    minutes  float32 the checklist's duration
    indptr   int64   CSR offsets: checklist c found species[indptr[c]:indptr[c + 1]]
    species  int16   indices into names
    names    str     the countable species the checklists found at this hub, sorted
Rare birds are kept as found. The replay world drops each hub's rare and alert-only species when it reads the hub, as
the planning tables do, so rare birds remain the simulation's own draws. No checklist, observer or locality id is
written, but the extract is still raw eBird data rearranged, so it lives in the private data/hubs_private/.

The sampling pass keeps one small tuple per usable checklist (about 5 million); the observation pass appends
(checklist, species) integer pairs to numpy blocks rather than Python sets, so the peak stays a few GB.

Usage:
    python -m pipeline.replay_extract --model data/continental/aba_2016_2024 \\
        --out data/hubs_private/replay_2025 [--hubs a,b]
"""

import argparse
import json
import os
import time

import numpy

from bigbird.continental.hubs import load_hub_catalog
from bigbird.inputs import year_and_week
from pipeline import build_hub_tables as builder

YEAR = 2025
BLOCK = 4_000_000  # observation pairs a numpy block holds before a new one is started


def stamp(started):
    return lambda text: print("[{:6.0f} s] {}".format(time.time() - started, text), flush=True)


def model_rows(model, hubs, hub_ids=None):
    """Maps each locality id of the model to [(hub number, its planning-table row)]; a hotspot may be in two hubs."""
    chosen = builder.hotspots_from(model, hubs)
    where = {}
    for hub, spots in chosen.items():
        if hub_ids and hubs[hub].id not in hub_ids:
            continue
        for row, spot in enumerate(spots):
            for locality in spot.get("members") or [spot["locality_id"]]:
                where.setdefault(locality, []).append((hub, row))
    return where


def extract(model, out, hub_ids=None, year=YEAR, log=print):
    """Writes the per-hub extracts and summary.json; returns the summary."""
    with open(os.path.join(model, "build_settings.json")) as f:
        settings = json.load(f)
    hubs = load_hub_catalog(os.path.join(model, "hubs.json"))
    where = model_rows(model, hubs, hub_ids)
    log("{:,} localities of {} hubs".format(len(where), len({h for places in where.values() for h, _ in places})))
    # Sampling pass: checklist id -> its number, and per number the (hub, row) places, week and minutes.
    number_of, places, weeks, minutes = {}, [], [], []
    groups = set()
    for row in builder.ebd_rows(settings["sampling_files"], "sampling pass 2", builder.SAMPLING_REQUIRED):
        locality = row["LOCALITY ID"]
        if locality not in where or not builder.usable_checklist(row, year, year):
            continue
        group = row.get("GROUP IDENTIFIER", "")
        if group:
            if group in groups:
                continue
            groups.add(group)
        number_of[row["SAMPLING EVENT IDENTIFIER"]] = len(places)
        places.append(where[locality])
        weeks.append(year_and_week(row["OBSERVATION DATE"])[1])
        minutes.append(float(row["DURATION MINUTES"]))
    groups = None
    log("{:,} usable {} checklists at the model's hotspots".format(len(places), year))
    # Observation pass: (checklist number, species number) pairs in numpy blocks.
    name_number, names = {}, []
    blocks, block, filled = [], numpy.empty((BLOCK, 2), dtype=numpy.int32), 0
    for row in builder.ebd_rows(settings["observation_files"], "observations", builder.OBSERVATIONS_REQUIRED):
        number = number_of.get(row["SAMPLING EVENT IDENTIFIER"])
        if number is None or not builder.countable(row):
            continue
        name = row["COMMON NAME"]
        if name not in name_number:
            name_number[name] = len(names)
            names.append(name)
        block[filled] = (number, name_number[name])
        filled += 1
        if filled == BLOCK:
            blocks.append(block)
            block, filled = numpy.empty((BLOCK, 2), dtype=numpy.int32), 0
    blocks.append(block[:filled])
    number_of = None
    pairs = numpy.unique(numpy.concatenate(blocks), axis=0)  # sorted by checklist, a species once (issf / form rows)
    blocks = None
    log("{:,} detections of {:,} species".format(len(pairs), len(names)))
    weeks = numpy.array(weeks, dtype=numpy.int8)
    minutes = numpy.array(minutes, dtype=numpy.float32)
    starts = numpy.searchsorted(pairs[:, 0], numpy.arange(len(places) + 1))
    # Each hub's checklists, in sampling order.
    by_hub = {}
    for number, mine in enumerate(places):
        for hub, row in mine:
            by_hub.setdefault(hub, []).append((number, row))
    os.makedirs(out, exist_ok=True)
    summary = {"year": year, "model": os.path.normpath(model), "hubs": {}}
    for hub, items in sorted(by_hub.items()):
        numbers = numpy.array([n for n, _ in items], dtype=numpy.int64)
        rows = numpy.array([r for _, r in items], dtype=numpy.int32)
        lengths = starts[numbers + 1] - starts[numbers]
        indptr = numpy.concatenate([[0], numpy.cumsum(lengths)]).astype(numpy.int64)
        found = (
            numpy.concatenate([pairs[starts[n] : starts[n + 1], 1] for n in numbers])
            if len(numbers)
            else numpy.zeros(0, numpy.int32)
        )
        used = numpy.unique(found)
        local_names = sorted(names[k] for k in used)
        local = numpy.full(len(names), -1, dtype=numpy.int32)
        local[[name_number[name] for name in local_names]] = numpy.arange(len(local_names))
        numpy.savez_compressed(
            os.path.join(out, hubs[hub].id + ".npz"),
            row=rows,
            week=weeks[numbers],
            minutes=minutes[numbers],
            indptr=indptr,
            species=local[found].astype(numpy.int16),
            names=numpy.array(local_names),
        )
        summary["hubs"][hubs[hub].id] = {
            "checklists": int(len(numbers)),
            "detections": int(len(found)),
            "species": len(local_names),
        }
    summary["checklists"] = len(places)
    summary["detections"] = int(len(pairs))
    summary["passes"] = builder.PASSES
    with open(os.path.join(out, "summary.json"), "w") as f:
        json.dump(summary, f, indent=1)
    log("saved {} hubs to {}".format(len(by_hub), out))
    return summary


def load_hub(folder, hub_id):
    """One hub's extract as a dict of the arrays above (names as a list), or None if it has none."""
    filename = os.path.join(folder, hub_id + ".npz")
    if not os.path.exists(filename):
        return None
    arrays = numpy.load(filename)
    return {
        "row": arrays["row"],
        "week": arrays["week"],
        "minutes": arrays["minutes"],
        "indptr": arrays["indptr"],
        "species": arrays["species"],
        "names": [str(n) for n in arrays["names"]],
    }


def main(arguments=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default=os.path.join("data", "continental", "aba_2016_2024"))
    parser.add_argument("--out", default=os.path.join("data", "hubs_private", "replay_2025"))
    parser.add_argument("--hubs", default=None, help="hub ids, comma separated (default all)")
    parser.add_argument("--year", type=int, default=YEAR)
    args = parser.parse_args(arguments)
    extract(args.model, args.out, args.hubs.split(",") if args.hubs else None, args.year, stamp(time.time()))


if __name__ == "__main__":
    main()
