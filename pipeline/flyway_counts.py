"""Counts weekly checklists and detections of a few species at every eBird hotspot, for figures/figure3.py.

It reads the EBD directly, with the hub tables' checklist rule (build_hub_tables.usable_checklist: complete,
stationary or travelling, at a hotspot, within the duration, distance and observer limits, a shared checklist once)
and species rule (build_hub_tables.countable). It does not need the hub catalog. Each archive is read by its own
process; observation lines are split only when they contain a wanted species name, so a pass takes about as long as
unzipping. OUT.npz holds locality_id, latitude, longitude, checklists[hotspot, week] and
detections[hotspot, week, species] with the species names. It is hotspot-level eBird data, so keep it out of git.

Usage:
    python -m pipeline.flyway_counts OUT.npz EBD_FOLDER_OR_FILES... [--species "Sandhill Crane" "Northern Cardinal"]
        [--first-year 2016 --last-year 2025] [--workers 8]
"""

import argparse
import os
import sys
import time
from multiprocessing import Pool

import numpy

from bigbird.inputs import NUMBER_OF_WEEKS, year_and_week
from pipeline.build_hub_tables import SAMPLING_REQUIRED, countable, ebd_rows, open_ebd, usable_checklist
from pipeline.hubs.hub_coverage import ebd_files

OBSERVATION_COLUMNS = ["SAMPLING EVENT IDENTIFIER", "COMMON NAME", "CATEGORY", "APPROVED", "EXOTIC CODE"]


def one_archive(job):
    path, species, first_year, last_year = job
    started = time.time()
    spot_of, latitudes, longitudes, localities = {}, [], [], []
    event_of = {}  # sampling event -> (hotspot, week)
    groups = set()
    for row in ebd_rows([path], "sampling", SAMPLING_REQUIRED):
        if not usable_checklist(row, first_year, last_year):
            continue
        group = row.get("GROUP IDENTIFIER", "")
        if group:
            if group in groups:
                continue
            groups.add(group)
        locality = row["LOCALITY ID"]
        if locality not in spot_of:
            spot_of[locality] = len(localities)
            localities.append(locality)
            latitudes.append(float(row["LATITUDE"]))
            longitudes.append(float(row["LONGITUDE"]))
        event_of[row["SAMPLING EVENT IDENTIFIER"]] = (spot_of[locality], year_and_week(row["OBSERVATION DATE"])[1])
    groups = None
    checklists = numpy.zeros((len(localities), NUMBER_OF_WEEKS), dtype=numpy.int32)
    for spot, week in event_of.values():
        checklists[spot, week] += 1
    detections = numpy.zeros((len(localities), NUMBER_OF_WEEKS, len(species)), dtype=numpy.int32)
    needles = ["\t{}\t".format(name) for name in species]
    number_of = {name: s for s, name in enumerate(species)}
    seen = set()
    with open_ebd(path, sampling=False) as f:
        header = f.readline().rstrip("\r\n").split("\t")
        position = {name: header.index(name) for name in OBSERVATION_COLUMNS}
        for line in f:
            if not any(needle in line for needle in needles):
                continue
            parts = line.rstrip("\r\n").split("\t")
            row = {name: parts[at] if at < len(parts) else "" for name, at in position.items()}
            s = number_of.get(row["COMMON NAME"])
            event = event_of.get(row["SAMPLING EVENT IDENTIFIER"])
            if s is None or event is None or not countable(row) or (row["SAMPLING EVENT IDENTIFIER"], s) in seen:
                continue
            seen.add((row["SAMPLING EVENT IDENTIFIER"], s))
            detections[event[0], event[1], s] += 1
    print(
        "{}: {:,} hotspots, {:,} checklists, detections {} ({:.0f} s)".format(
            os.path.basename(path),
            len(localities),
            int(checklists.sum()),
            ", ".join("{} {:,}".format(name, int(detections[:, :, s].sum())) for s, name in enumerate(species)),
            time.time() - started,
        ),
        flush=True,
    )
    return localities, latitudes, longitudes, checklists, detections


def main(arguments=None):
    parser = argparse.ArgumentParser(
        description="Weekly checklists and detections of a few species at every eBird hotspot."
    )
    parser.add_argument("out")
    parser.add_argument("sources", nargs="+", help="EBD archives (.zip/.tar with both data files) or folders of them")
    parser.add_argument("--species", nargs="+", default=["Sandhill Crane", "Northern Cardinal"])
    parser.add_argument("--first-year", type=int, default=2016)
    parser.add_argument("--last-year", type=int, default=2025)
    parser.add_argument(
        "--workers", type=int, default=8, help="archives read at once (memory: about 2 GB each for the largest)"
    )
    args = parser.parse_args(arguments)

    files = sorted(ebd_files(args.sources), key=os.path.getsize, reverse=True)  # the largest first
    print("{} archives, {} at once".format(len(files), args.workers), flush=True)
    jobs = [(path, args.species, args.first_year, args.last_year) for path in files]
    parts = []
    with Pool(min(args.workers, len(jobs))) as pool:
        for part in pool.imap_unordered(one_archive, jobs):
            parts.append(part)
    localities = sum((list(part[0]) for part in parts), [])
    if len(set(localities)) != len(localities):
        print(
            "note: {:,} hotspots appear in two archives; their rows are kept apart".format(
                len(localities) - len(set(localities))
            )
        )
    numpy.savez_compressed(
        args.out,
        locality_id=numpy.array(localities),
        latitude=numpy.concatenate([numpy.array(part[1], dtype=float) for part in parts]),
        longitude=numpy.concatenate([numpy.array(part[2], dtype=float) for part in parts]),
        checklists=numpy.concatenate([part[3] for part in parts]),
        detections=numpy.concatenate([part[4] for part in parts]),
        species=numpy.array(args.species),
        years=numpy.array([args.first_year, args.last_year]),
        files=numpy.array([os.path.basename(path) for path in files]),
    )
    print("saved {}: {:,} hotspots".format(args.out, len(localities)))


if __name__ == "__main__":
    sys.exit(main())
