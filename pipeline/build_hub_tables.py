"""The continental tables from the eBird Basic Dataset: one tables folder per hub (Sec. 3.1 and 3.3).

Usage:
    python -m pipeline.build_hub_tables --sampling S1.txt.gz [S2 ...] --observations O1.txt.gz [O2 ...] \
        --out data/continental/aba_2016_2024 --first-year 2016 --last-year 2024 [--design every|compact|popular] \
        [--packages]

A hub's stops depend on --design:
    every    (default, the report's tables) one stop per eBird hotspot, no minimum and no cap.
    compact  hotspots merged while alike (pooling z <= --compact-z, at most --compact-km wide), the busiest stops
             holding --compact-cover of the checklists, and the species rescue (pipeline/hotspot_groups.py). A
             stop's members are saved in hotspots.csv (members, member_names).
    popular  the --max-hotspots (40) busiest hotspots with at least --min-checklists (200), a hub's own limits from
             the catalog first, a parent dropped when its child is kept, and the hub's rate as the prior.

Give one EBD download per state or province (eBird's request form gives one region per file). Files may be .txt,
.gz, or .zip, .tar or .tar.gz archives; the data file inside is picked by its name (ebd_...). Everything is
streamed:

1. Sampling files, pass 1: the usable checklists at each hotspot near a hub base (every copy of a shared checklist
   counts here; pass 2 counts each group once).
2. Each hub's hotspots: every eBird hotspot in the hub with a usable checklist in the years, except stakeouts and
   hotspots whose name says the public cannot visit. A parent hotspot and its children are all kept; the outing
   builder never puts a parent and its child in one day (bigbird/outings.py).
3. Sampling files, pass 2: the checklists at those hotspots, one per group.
4. Observation files: detections on those checklists, every accepted record within a hub's radius for the rarity
   rule (a species is rare in a hub if --rare-share of its records there were flagged for review), and the flagged
   records at the hotspots (the rare birds).
5. Per hub, saved before the next so memory holds one hub: the detection table (hub_probabilities: weeks pooled
   by the hotspot's size, then a Beta prior worth --prior-strength checklists toward the nearby prior),
   rare_species.json, and each hotspot's visit_hours (median checklist length) and reference_minutes (the length
   the table's chance is for; the planner scales a visit's chance by --effort-gamma).
6. The continental alerts.json: arrivals per species and hub, the two stay types fitted by EM to how long rare
   birds stayed, and the daily report rate. Species with an ABA code of 3 or more (--aba-codes, a CSV with
   columns common_name, code) are alert only.

The rules match the Bay Area build (pipeline/build_tables.py); that code is not reused because it reads one
region at a time.
"""

import argparse
import array
import contextlib
import csv
import datetime
import difflib
import gzip
import io
import json
import os
import re
import sys
import tarfile
import time
import zipfile

import numpy

from bigbird.continental.hubs import DEFAULT_CATALOG, assign_points_to_hubs, load_hub_catalog
from bigbird.continental.model import build_packages, hub_folder
from bigbird.inputs import NUMBER_OF_WEEKS, Tables, save_tables, write_json, year_and_week
from pipeline import hotspot_groups
from pipeline.suggest_hubs import km_from

SPECIES_BITS = 20  # a row is kept as (checklist number << 20) | species number: up to a million species names
SPECIES_MASK = (1 << SPECIES_BITS) - 1
CATEGORY_BITS = 2  # ... shifted 2 more for the row's category (CATEGORY_CODES), so the repeats can be told by category
CATEGORY_CODES = {"species": 0, "issf": 1, "form": 2, "domestic": 3}

MAX_DURATION_MINUTES = 360
MAX_DISTANCE_KM = 10.0
MAX_OBSERVERS = 10
PROTOCOLS = {
    "traveling",
    "stationary",
    "p21",
    "p22",
}  # names, or eBird's protocol codes (P21 stationary, P22 traveling)
RESTRICTED_NAME_WORDS = ["permit required", "restricted", "private"]
STAKEOUT_PREFIX = "stakeout"
NEW_BIRD_AFTER_DAYS = 14  # a record more than 14 days after the last one is a new bird (Sec. 3.3)
csv.field_size_limit(sys.maxsize)

# The columns used. The EBD (release Oct 2026) has 55 observation and 33 sampling columns, tab-separated with a
# trailing tab; ebd_rows keeps only these, which is much faster than csv.DictReader.
PROTOCOL_COLUMNS = ("PROTOCOL CODE", "PROTOCOL TYPE", "PROTOCOL NAME")  # any one of them (older files: TYPE)
NEEDED_COLUMNS = {
    "SAMPLING EVENT IDENTIFIER",
    "LOCALITY ID",
    "LOCALITY",
    "LOCALITY TYPE",
    "LATITUDE",
    "LONGITUDE",
    "STATE CODE",
    "COUNTY",
    "OBSERVATION DATE",
    "DURATION MINUTES",
    "EFFORT DISTANCE KM",
    "NUMBER OBSERVERS",
    "ALL SPECIES REPORTED",
    "GROUP IDENTIFIER",
    "CATEGORY",
    "COMMON NAME",
    "SCIENTIFIC NAME",
    "EXOTIC CODE",
    "APPROVED",
    "REVIEWED",
} | set(PROTOCOL_COLUMNS)
SAMPLING_REQUIRED = [
    "SAMPLING EVENT IDENTIFIER",
    "LOCALITY ID",
    "LOCALITY",
    "LOCALITY TYPE",
    "LATITUDE",
    "LONGITUDE",
    "OBSERVATION DATE",
    "DURATION MINUTES",
    "ALL SPECIES REPORTED",
    PROTOCOL_COLUMNS,
]
OBSERVATIONS_REQUIRED = [
    "SAMPLING EVENT IDENTIFIER",
    "LOCALITY ID",
    "LATITUDE",
    "LONGITUDE",
    "OBSERVATION DATE",
    "CATEGORY",
    "COMMON NAME",
    "EXOTIC CODE",
    "APPROVED",
    "REVIEWED",
]

# What counts as a species record. An "issf" or "form" row names its species in COMMON NAME and SCIENTIFIC NAME
# (the subspecies is in the SUBSPECIES columns), so it counts as that species. Exotic code N (naturalized) counts,
# as the ABA counts established introductions; X (escapee) and P (provisional) do not.
COUNTABLE_CATEGORIES = ("species", "issf", "form")
EXCLUDED_EXOTIC_CODES = ("X", "P")
# Domestic rows that count. eBird files Rock Pigeon and Kauai's Red Junglefowl under "domestic"; the ABA counts Rock
# Pigeon everywhere and Red Junglefowl on Kauai only. {name: None (everywhere) or {(state code, county)}}.
DOMESTIC_COUNTED = {"Rock Pigeon": None, "Red Junglefowl": {("US-HI", "Kauai")}}

PASSES = {}  # label -> {"rows": ..., "seconds": ...}, filled by ebd_rows (timing.json)


def data_member(names, archive_name, sampling=None):
    """Picks the data file out of an archive's member names.

    An EBD archive also holds BCRCodes.txt, Protocols.txt, terms_of_use.txt and others; the data files are named
    ebd_... (the sampling one ebd_..._sampling.txt). sampling: True or False to pick one of the two, None for either.
    """
    data = [
        name
        for name in names
        if os.path.basename(name).startswith("ebd_") and os.path.basename(name).endswith((".txt", ".txt.gz"))
    ]
    if len(data) == 0:
        data = [name for name in names if name.endswith((".txt", ".txt.gz"))]
    if sampling is not None:
        data = [name for name in data if ("_sampling" in os.path.basename(name)) == sampling]
    if len(data) != 1:
        raise ValueError(
            "{}: expected one {} data file inside, found {}; extract it and pass the file itself".format(
                archive_name,
                "sampling" if sampling else "observations" if sampling is not None else "EBD",
                data or names,
            )
        )
    return data[0]


class ArchiveText(io.TextIOWrapper):
    """A text file that also closes the archive it came from."""

    def __init__(self, buffer, archive):
        super().__init__(buffer, encoding="utf-8", newline="")
        self.archive = archive

    def close(self):
        try:
            super().close()
        finally:
            self.archive.close()


def open_ebd(filename, sampling=None):
    """Opens an EBD file as text: .txt, .gz, or the data file inside a .zip, .tar or .tar.gz (see data_member)."""
    if filename.endswith((".tar", ".tar.gz", ".tgz")):
        archive = tarfile.open(filename)
        try:
            member = data_member([item.name for item in archive.getmembers() if item.isfile()], filename, sampling)
        except ValueError:
            archive.close()
            raise
        buffer = archive.extractfile(member)
        if member.endswith(".gz"):
            buffer = gzip.GzipFile(fileobj=buffer)
        return ArchiveText(buffer, archive)
    if filename.endswith(".zip"):
        archive = zipfile.ZipFile(filename)
        try:
            member = data_member(archive.namelist(), filename, sampling)
        except ValueError:
            archive.close()
            raise
        buffer = archive.open(member)
        if member.endswith(".gz"):
            buffer = gzip.GzipFile(fileobj=buffer)
        return ArchiveText(buffer, archive)
    if filename.endswith(".gz"):
        return gzip.open(filename, "rt", encoding="utf-8", newline="")
    return open(filename, encoding="utf-8", newline="")


def check_columns(filename, present, required):
    """Raises a clear error when a needed column is missing (required: names, or tuples of which one is enough)."""
    missing = []
    for need in required:
        options = need if isinstance(need, tuple) else (need,)
        if not any(option in present for option in options):
            missing.append(" or ".join(options))
    if missing:
        raise ValueError(
            "{} has no column {}; is it an eBird Basic Dataset file (observations or sampling)?".format(
                filename, ", ".join(missing)
            )
        )


def ebd_rows(filenames, label, required):
    """Yields the rows of EBD files as dicts of the columns in NEEDED_COLUMNS (a short row is padded).

    label names the pass ("sampling pass 1", "sampling pass 2", "observations"). Its rows and seconds, including
    what the caller does with each row, are added to PASSES for timing.json.
    """
    sampling = label.startswith("sampling")
    rows = 0
    started = time.time()
    try:
        for filename in filenames:
            with open_ebd(filename, sampling) as f:
                header = f.readline().rstrip("\r\n").split("\t")
                positions = [position for position, name in enumerate(header) if name in NEEDED_COLUMNS]
                names = [header[position] for position in positions]
                check_columns(filename, set(names), required)
                width = max(positions) + 1
                for line in f:
                    parts = line.rstrip("\r\n").split("\t")
                    if len(parts) < width:
                        if len(parts) == 1 and parts[0] == "":
                            continue  # a blank line
                        parts.extend([""] * (width - len(parts)))
                    rows += 1
                    yield {name: parts[position] for name, position in zip(names, positions)}
    finally:
        entry = PASSES.setdefault(label, {"rows": 0, "seconds": 0.0})
        entry["rows"] += rows
        entry["seconds"] += time.time() - started


def number(text, default=None):
    try:
        return float(text)
    except (TypeError, ValueError):
        return default


def usable_checklist(row, first_year, last_year):
    """Whether a checklist is usable (Sec. 3.1): complete, at a hotspot, in the years, and within the effort limits."""
    if row.get("ALL SPECIES REPORTED", "") != "1" or row.get("LOCALITY TYPE", "") != "H":
        return False
    protocol = (row.get("PROTOCOL CODE") or row.get("PROTOCOL TYPE") or row.get("PROTOCOL NAME") or "").strip().lower()
    if protocol not in PROTOCOLS:
        return False
    duration = number(row.get("DURATION MINUTES"))
    if duration is None or duration > MAX_DURATION_MINUTES:
        return False
    distance = number(row.get("EFFORT DISTANCE KM"), 0.0)
    if distance > MAX_DISTANCE_KM:
        return False
    observers = number(row.get("NUMBER OBSERVERS"), 1.0)
    if observers > MAX_OBSERVERS:
        return False
    year = int(row["OBSERVATION DATE"][:4])
    return first_year <= year <= last_year


def countable(row):
    category = row.get("CATEGORY", "")
    if row.get("APPROVED", "1") != "1" or row.get("EXOTIC CODE", "") in EXCLUDED_EXOTIC_CODES:
        return False
    if category == "domestic":
        name = row.get("COMMON NAME")
        if name not in DOMESTIC_COUNTED:
            return False
        regions = DOMESTIC_COUNTED[name]
        return regions is None or (row.get("STATE CODE", ""), row.get("COUNTY", "")) in regions
    return category in COUNTABLE_CATEGORIES


def bad_hotspot_name(name):
    lower = name.lower()
    return lower.startswith(STAKEOUT_PREFIX) or any(word in lower for word in RESTRICTED_NAME_WORDS)


class HubOfLocality:
    """The hub of each locality, worked out once per locality id."""

    def __init__(self, hubs):
        self.hubs = hubs
        self.known = {}

    def __call__(self, locality_id, latitude, longitude):
        if locality_id not in self.known:
            self.known[locality_id] = int(assign_points_to_hubs(self.hubs, [float(latitude)], [float(longitude)])[0])
        return self.known[locality_id]


UNCOVERED_MIN_CHECKLISTS = 20  # hotspots outside every hub are listed (uncovered_hotspots.csv) from this many


def hub_limit(hubs, number, name, default):
    """A hub's own limit for --design popular: its catalog entry ("min_checklists", "max_hotspots") or the build's.

    Remote hubs (Gambell, St. Paul, Adak) have few checklists and would otherwise have no hotspots.
    """
    value = getattr(hubs[number], name, None)
    return default if value is None else value


def choose_hotspots(sampling_files, hubs, first_year, last_year, log, report=None, limits=None):
    """Steps 1-2: each hub's hotspots, every one with a usable checklist except those bad_hotspot_name refuses.

    Args:
        report: a dict to fill with what the hub rules kept and left out (coverage.json, uncovered_hotspots.csv).
        limits: None for every hotspot, or (min_checklists, max_hotspots) for --design popular: at least
            min_checklists, at most the max_hotspots busiest (a hub's own limits first), and a parent ("X") dropped
            when its child ("X--Y") is kept.

    Returns:
        {hub number: [hotspot dicts]}, busiest first (ties by locality id).
    """
    hub_of = HubOfLocality(hubs)
    counts = {}
    outside = {}  # locality id -> usable checklists at hotspots that belong to no hub
    info = {}
    # This pass counts every copy of a shared checklist: it only decides which hotspots to keep, and holding every
    # group id of a continent in memory would cost more than the overcount. count_and_build counts each group once.
    for row in ebd_rows(sampling_files, "sampling pass 1", SAMPLING_REQUIRED):
        if not usable_checklist(row, first_year, last_year):
            continue
        locality = row["LOCALITY ID"]
        if locality not in info:
            hub = hub_of(locality, row["LATITUDE"], row["LONGITUDE"])
            info[locality] = {
                "locality_id": locality,
                "name": row["LOCALITY"],
                "county": row.get("COUNTY", ""),
                "latitude": float(row["LATITUDE"]),
                "longitude": float(row["LONGITUDE"]),
                "hub": hub,
            }
        if info[locality]["hub"] >= 0:
            counts[locality] = counts.get(locality, 0) + 1
        else:
            outside[locality] = outside.get(locality, 0) + 1
    minimum, maximum = limits if limits is not None else (None, None)
    chosen = {}
    for locality, count in counts.items():
        spot = info[locality]
        if bad_hotspot_name(spot["name"]):
            continue
        if limits is not None and count < hub_limit(hubs, spot["hub"], "min_checklists", minimum):
            continue
        spot["number_of_checklists"] = count
        chosen.setdefault(spot["hub"], []).append(spot)
    meeting_minimum = {hub: len(spots) for hub, spots in chosen.items()}
    for hub in chosen:
        chosen[hub].sort(key=lambda spot: (-spot["number_of_checklists"], spot["locality_id"]))
        if limits is not None:
            spots = chosen[hub][: hub_limit(hubs, hub, "max_hotspots", maximum)]
            names = [spot["name"] for spot in spots]
            chosen[hub] = [spot for spot in spots if not any(other.startswith(spot["name"] + "--") for other in names)]
        log("{}: {} hotspots".format(hubs[hub].id, len(chosen[hub])))
    if report is not None:
        in_hub = {number: [] for number in range(len(hubs))}
        for locality, count in counts.items():
            in_hub[info[locality]["hub"]].append(count)
        report["usable_checklists"] = sum(counts.values()) + sum(outside.values())
        report["usable_checklists_note"] = "pass 1 counts every copy of a shared checklist; the tables count each once"
        report["usable_checklists_in_hubs"] = sum(counts.values())
        report["usable_checklists_outside_hubs"] = sum(outside.values())
        report["hotspots_outside_hubs"] = len(outside)
        ranked = sorted(outside.items(), key=lambda item: -item[1])
        report["largest_hotspots_outside_hubs"] = [
            {
                "name": info[locality]["name"],
                "locality_id": locality,
                "checklists": count,
                "latitude": info[locality]["latitude"],
                "longitude": info[locality]["longitude"],
            }
            for locality, count in ranked[:10]
        ]
        report["_uncovered"] = [
            dict(info[locality], checklists=count) for locality, count in ranked if count >= UNCOVERED_MIN_CHECKLISTS
        ]
        report["hubs"] = {}
        for number, hub in enumerate(hubs):
            kept = chosen.get(number, [])
            report["hubs"][hub.id] = {
                "hotspots_with_checklists": len(in_hub[number]),
                "hotspots_chosen": len(kept),
                **(
                    {
                        "minimum_used": hub_limit(hubs, number, "min_checklists", minimum),
                        "maximum_used": hub_limit(hubs, number, "max_hotspots", maximum),
                        "hotspots_meeting_minimum": meeting_minimum.get(number, 0),
                    }
                    if limits is not None
                    else {}
                ),
                "usable_checklists": sum(in_hub[number]),
                "usable_checklists_at_chosen": sum(spot["number_of_checklists"] for spot in kept),
                "best_hotspot_checklists": max(in_hub[number]) if in_hub[number] else 0,
            }
    return chosen


def hotspots_from(model_folder, hubs):
    """The hotspots of another model folder, so a held-out year has the planning model's hotspots."""
    chosen = {}
    for number, hub in enumerate(hubs):
        filename = os.path.join(hub_folder(model_folder, hub.id), "hotspots.csv")
        if os.path.exists(filename):
            with open(filename, encoding="utf-8", newline="") as f:
                chosen[number] = [
                    {
                        "locality_id": row["locality_id"],
                        "name": row["name"],
                        "county": row["county"],
                        "latitude": float(row["latitude"]),
                        "longitude": float(row["longitude"]),
                        "number_of_checklists": 0,
                        "hub": number,
                        **(
                            {"members": json.loads(row["members"]), "member_names": json.loads(row["member_names"])}
                            if row.get("members")
                            else {}
                        ),
                    }  # a compact model's stops stay its stops
                    for row in csv.DictReader(f)
                ]
    return chosen


def pooled_weeks(values):
    """values[hotspot, week, ...] summed with the week before and after (wrapping round the year)."""
    return values + numpy.roll(values, 1, axis=1) + numpy.roll(values, -1, axis=1)


# The weeks pooled round each week (Sec. 3.1), as weights on the weeks -half .. +half, wrapping round the year: "1" is
# the week before and after, "8" is +-8 weeks, and "tri6" is a triangle of half-width 6 (the centre week counts 1,
# the ends 1/7).
def triangle(half):
    return [1.0 - abs(j) / (half + 1) for j in range(-half, half + 1)]


WINDOWS = {
    "0": [1.0],
    "1": [1.0] * 3,
    "2": [1.0] * 5,
    "3": [1.0] * 7,
    "4": [1.0] * 9,
    "5": [1.0] * 11,
    "6": [1.0] * 13,
    "8": [1.0] * 17,
    "tri": triangle(2),
    "tri3": triangle(3),
    "tri4": triangle(4),
    "tri6": triangle(6),
    "tri8": triangle(8),
}


def pool_weeks(values, window="1"):
    if window == "1":
        return pooled_weeks(values)
    weights = WINDOWS[window]
    half = len(weights) // 2
    out = numpy.zeros_like(values)
    for offset, weight in zip(range(-half, half + 1), weights):
        out += numpy.asarray(weight, dtype=values.dtype) * numpy.roll(values, offset, axis=1)
    return out


WINDOW_HALF = 8
BALANCE_FLOOR = 10.0
DEFAULT_REACH = ("tapered", 2.0, 2.0)  # chosen on held-out 2025 checklists


def reach_multipliers(weekly, reach):
    """How far a week may borrow from its neighbours, by the hub's own checklists in each week.

    Pooling by raw counts lets a week with few checklists next to busy ones take on their richness (Nome's early
    April from its June). A reach rule caps that. The multipliers apply to the window's weights, for a hotspot's
    own counts and its prior alike.

    Args:
        weekly: the hub's usable checklists by week.
        reach: None (no multipliers), or one of
            ("local", target): the window stops at the smallest half-width whose weeks hold `target` checklists;
            ("balanced", cap[, floor]): a borrowed week counts at most cap x (the centre week's checklists + floor);
            ("tapered", cap[, floor]): as balanced, with the cap falling as cap x (1 - |offset| / (WINDOW_HALF + 1));
            ("total", cap[, floor]): all borrowed weeks together count at most cap x (centre + floor), scaled alike.
            floor defaults to BALANCE_FLOOR.

    Returns:
        m[week, offset + WINDOW_HALF] for offsets -WINDOW_HALF..WINDOW_HALF (the week week - offset, as numpy.roll),
        or None.
    """
    if reach is None:
        return None
    kind, value = reach[0], reach[1]
    floor = reach[2] if len(reach) > 2 else BALANCE_FLOOR
    weekly = numpy.asarray(weekly, dtype=float)
    if kind == "local":
        m = numpy.zeros((NUMBER_OF_WEEKS, 2 * WINDOW_HALF + 1))
        for week in range(NUMBER_OF_WEEKS):
            total, reach_half = 0.0, WINDOW_HALF
            for half in range(WINDOW_HALF + 1):
                total = weekly[[(week - o) % NUMBER_OF_WEEKS for o in range(-half, half + 1)]].sum()
                if total >= value:
                    reach_half = half
                    break
            m[week, WINDOW_HALF - reach_half : WINDOW_HALF + reach_half + 1] = 1.0
        return m
    if kind in ("balanced", "tapered"):
        m = numpy.ones((NUMBER_OF_WEEKS, 2 * WINDOW_HALF + 1))
        for offset in range(-WINDOW_HALF, WINDOW_HALF + 1):
            if offset == 0:
                continue
            cap = value * (1.0 - abs(offset) / (WINDOW_HALF + 1.0)) if kind == "tapered" else value
            source = numpy.roll(weekly, offset)
            with numpy.errstate(divide="ignore", invalid="ignore"):
                m[:, offset + WINDOW_HALF] = numpy.where(
                    source > 0, numpy.minimum(1.0, cap * (weekly + floor) / source), 1.0
                )
        return m
    if kind == "total":
        m = numpy.ones((NUMBER_OF_WEEKS, 2 * WINDOW_HALF + 1))
        borrowed = numpy.zeros(NUMBER_OF_WEEKS)
        for offset in range(-WINDOW_HALF, WINDOW_HALF + 1):
            if offset:
                borrowed += numpy.roll(weekly, offset)
        with numpy.errstate(divide="ignore", invalid="ignore"):
            scale = numpy.where(borrowed > 0, numpy.minimum(1.0, value * (weekly + floor) / borrowed), 1.0)
        for offset in range(-WINDOW_HALF, WINDOW_HALF + 1):
            if offset:
                m[:, offset + WINDOW_HALF] = scale
        return m
    raise ValueError("reach must be None, ('local', target), ('balanced', cap[, floor]) or ('total', cap[, floor])")


def parse_reach(text):
    """Parses --reach: "default", "none", or "kind:value[:floor]" such as "local:200" or "tapered:2:2"."""
    if text in (None, "default"):
        return "default"
    if text == "none":
        return None
    kind, _, value = text.partition(":")
    if kind not in ("local", "balanced", "tapered", "total") or not value:
        raise ValueError("--reach must be default, none, local:TARGET, balanced:CAP[:FLOOR] or total:CAP[:FLOOR]")
    return (kind,) + tuple(float(v) for v in value.split(":"))


def pool_weeks_reaching(values, window, multipliers=None):
    """pool_weeks(values, window), each (week, offset) term times multipliers[week, offset + WINDOW_HALF] if given."""
    if multipliers is None:
        return pool_weeks(values, window)
    weights = WINDOWS[window]
    half = len(weights) // 2
    out = numpy.zeros_like(values)
    for offset, weight in zip(range(-half, half + 1), weights):
        scale = (weight * multipliers[:, offset + WINDOW_HALF]).astype(values.dtype)
        out += scale.reshape((1, len(scale)) + (1,) * (values.ndim - 2)) * numpy.roll(values, offset, axis=1)
    return out


# The window by hotspot size (Sec. 3.1, pooled neighbouring weeks): a hotspot with few checklists in the training
# years borrows wide (+-8 weeks), a busy one stays narrow (a triangle of half-width 3) so it can show a short season.
SIZE_BINS = [(0, 20, "<20"), (20, 50, "20-49"), (50, 200, "50-199"), (200, 500, "200-499"), (500, float("inf"), "500+")]
SIZE_WINDOWS = {"<20": "8", "20-49": "8", "50-199": "tri8", "200-499": "tri6", "500+": "tri3"}
WINDOW_CHOICES = ("by-size",) + tuple(WINDOWS)


def size_name(checklists):
    for low, high, name in SIZE_BINS:
        if low <= checklists < high:
            return name
    return SIZE_BINS[-1][2]


def window_of_rows(counts, window):
    """Each hotspot's window name: window itself, or by its training checklists when window is "by-size"."""
    if window != "by-size":
        return [window] * len(counts)
    return [SIZE_WINDOWS[size_name(total)] for total in counts.sum(axis=1)]


# The effort adjustment (Sec. 3.1). A hotspot's table is the chance on its own typical checklist, reference_minutes
# long; a visit of d minutes finds a species with 1 - (1 - p)^((d / reference_minutes)^gamma)
# (bigbird/continental/model.py for_visits). With gamma 0.5 a visit twice as long counts as about 1.4 visits.
# Hotspots under EFFORT_THIN_BELOW training checklists use EFFORT_GAMMA_THIN, where 0.5 left the tables promising
# too few species. The table does not depend on gamma; the metadata records it and the planner applies it.
EFFORT_GAMMA = 0.5
EFFORT_GAMMA_THIN = 0.3
EFFORT_THIN_BELOW = 50
# reference_minutes "power" is (mean of d^gamma)^(1/gamma) over the hotspot's checklists, the length at which the
# adjustment averages 1 over the checklists its table was counted on. "mean" leaves (d / mean)^gamma averaging under 1
# (Jensen's inequality), so the tables promise too few species. With "power" a new gamma needs a rebuild.
EFFORT_REFERENCES = ("mean", "power")
EFFORT_REFERENCE = "power"


def reference_minutes(means):
    """Each hotspot's reference_minutes from per-hotspot lengths; a hotspot with none gets the hotspots' mean."""
    means = numpy.asarray(means, dtype=float)
    fallback = float(numpy.nanmean(means)) if not numpy.isnan(means).all() else DEFAULT_VISIT_HOURS * 60.0
    return numpy.where(numpy.isnan(means), fallback, means)


def shrink_tables(found, n, prior_strength, prior=None, window="1"):
    pooled_found = pool_weeks(found, window)
    pooled_n = pool_weeks(n, window)
    if prior is None:
        regional = pooled_found.sum(axis=0) / numpy.maximum(pooled_n.sum(axis=0), 1)[:, None]  # [week, species]
        prior = regional[None]
    k = float(prior_strength) if numpy.ndim(prior_strength) == 0 else numpy.asarray(prior_strength, dtype=found.dtype)
    pooled_found += k * prior  # in place: one hub's table is the biggest array here
    pooled_found /= (pooled_n[:, :, None] + k).astype(pooled_found.dtype)
    numpy.clip(pooled_found, 0.0, 1.0, out=pooled_found)
    return pooled_found, pooled_n


# The prior the tables shrink toward (Sec. 3.1, the nearby rate):
#   Nearby: for each hotspot, the pooled rate at the other hotspots of the hub, each weighted by exp(-km /
#       NEARBY_SCALE_KM) and by its checklists, plus NEARBY_FLOOR checklists' worth of the hub's rate so a hotspot
#       with no neighbours still has a prior. A shoreline park borrows from the shore, not the forest 30 km away.
#   Scaled to its list length: the prior times (its detections + RICHNESS_PSEUDO) / (the detections the prior
#       expects on its checklists + RICHNESS_PSEUDO), at most 1. A hotspot whose checklists run longer or shorter
#       than its neighbours' has every species' chance moved with them.
# On held-out years this beat the hub's rate as the prior in Brier skill, most of all at thin hotspots.
NEARBY_SCALE_KM = 3.0
NEARBY_FLOOR = 2.0  # pseudo-checklists of the hub's rate in every nearby prior
RICHNESS_PSEUDO = 20.0  # pseudo-detections in the list-length factor
NEARBY_ROWS_AT_ONCE = 256  # hotspots whose neighbour weights are held at once (memory only)


def nearby_prior(found, counts, latitudes, longitudes, scale_km=NEARBY_SCALE_KM, window="1", rows=None, pooled=None):
    """The nearby prior[row, week, species] (see above).

    Args:
        window: the weeks pooled (a key of WINDOWS).
        rows: only these hotspots' priors, in that order (None: all).
        pooled: (pool_weeks(found, window), pool_weeks(counts, window)) when the caller has them already.
    """
    pooled_found, pooled_n = pooled if pooled is not None else (pool_weeks(found, window), pool_weeks(counts, window))
    spots = len(latitudes)
    targets = numpy.arange(spots) if rows is None else numpy.asarray(rows, dtype=int)
    regional = (pooled_found.sum(axis=0) / numpy.maximum(pooled_n.sum(axis=0), 1)[:, None]).astype(found.dtype)
    flat = pooled_found.reshape(spots, -1)
    prior = numpy.empty((len(targets),) + pooled_found.shape[1:], dtype=pooled_found.dtype)
    latitudes, longitudes = numpy.asarray(latitudes, dtype=float), numpy.asarray(longitudes, dtype=float)
    for start in range(0, len(targets), NEARBY_ROWS_AT_ONCE):
        block = targets[start : start + NEARBY_ROWS_AT_ONCE]
        weights = numpy.array(
            [numpy.exp(-km_from(latitudes[row], longitudes[row], latitudes, longitudes) / scale_km) for row in block]
        )
        weights[numpy.arange(len(block)), block] = 0.0  # the hotspot itself left out
        near = (weights.astype(found.dtype) @ flat).reshape(len(block), *pooled_found.shape[1:])
        total = weights @ pooled_n
        near += NEARBY_FLOOR * regional[None]
        near /= (total + NEARBY_FLOOR)[:, :, None].astype(found.dtype)
        prior[start : start + len(block)] = near
    return prior


def scale_to_list_length(prior, found, counts, pseudo=RICHNESS_PSEUDO, in_place=False):
    """The prior scaled to each hotspot's list length; found and counts are the rows prior is for."""
    seen = found.sum(axis=(1, 2), dtype=float)  # [hotspot]
    expected = (counts * prior.sum(axis=2, dtype=float)).sum(axis=1)
    factor = ((seen + pseudo) / (expected + pseudo)).astype(prior.dtype)[:, None, None]
    if not in_place:
        return numpy.clip(prior * factor, 0.0, 1.0)
    prior *= factor
    return numpy.clip(prior, 0.0, 1.0, out=prior)


def nearby_matched_prior(found, counts, spots):
    latitudes = [float(spot["latitude"]) for spot in spots]
    longitudes = [float(spot["longitude"]) for spot in spots]
    return scale_to_list_length(nearby_prior(found, counts, latitudes, longitudes), found, counts, in_place=True)


PRIORS = ("nearby", "hub")


def hub_probabilities(found, counts, spots, prior_strength, prior="nearby", window="1", reach=None):
    """A hub's detection table p(h, w, s): (detections + k x prior) / (checklists + k), k = prior_strength (Sec. 3.1).

    Args:
        found: found[hotspot, week, species] detections.
        counts: counts[hotspot, week] checklists.
        prior: "nearby" (the nearby prior scaled to list length) or "hub" (the hub's rate).
        window: the weeks pooled, a key of WINDOWS or "by-size" (each hotspot's from SIZE_WINDOWS; its own counts
            and its prior are pooled with the same window).
        reach: None, or a rule for reach_multipliers.

    Returns:
        The probabilities, and the checklists of the week before and after each week (checklist_counts.npy keeps
        that meaning whatever the window).
    """
    if prior not in PRIORS:
        raise ValueError("prior must be one of {}".format(PRIORS))
    if window not in WINDOW_CHOICES:
        raise ValueError("window must be one of {}".format(WINDOW_CHOICES))
    if window == "1":
        if prior == "hub":
            return shrink_tables(found, counts, prior_strength)
        return shrink_tables(found, counts, prior_strength, prior=nearby_matched_prior(found, counts, spots))
    windows = window_of_rows(counts, window)
    multipliers = reach_multipliers(counts.sum(axis=0), reach)
    probabilities = numpy.empty(found.shape, dtype=found.dtype)
    latitudes = [float(spot["latitude"]) for spot in spots]
    longitudes = [float(spot["longitude"]) for spot in spots]
    k = float(prior_strength)
    for name in sorted(set(windows)):
        rows = numpy.array([row for row, chosen in enumerate(windows) if chosen == name], dtype=int)
        pooled_found, pooled_n = (
            pool_weeks_reaching(found, name, multipliers),
            pool_weeks_reaching(counts, name, multipliers),
        )
        if prior == "hub":
            regional = (pooled_found.sum(axis=0) / numpy.maximum(pooled_n.sum(axis=0), 1)[:, None]).astype(found.dtype)
            part = numpy.broadcast_to(regional[None], (len(rows),) + regional.shape).copy()
        else:
            part = nearby_prior(
                found, counts, latitudes, longitudes, window=name, rows=rows, pooled=(pooled_found, pooled_n)
            )
            part = scale_to_list_length(part, found[rows], counts[rows], in_place=True)
        # (detections + k x prior) / (checklists + k), in place and in blocks: a whole-array expression would hold two
        # more copies of the hub's biggest array.
        part *= k
        for start in range(0, len(rows), NEARBY_ROWS_AT_ONCE):
            block = rows[start : start + NEARBY_ROWS_AT_ONCE]
            part[start : start + len(block)] += pooled_found[block]
            part[start : start + len(block)] /= (pooled_n[block][:, :, None] + k).astype(part.dtype)
            probabilities[block] = numpy.clip(part[start : start + len(block)], 0.0, 1.0)
        part = pooled_found = pooled_n = None
    return probabilities, pooled_weeks(counts)


COMPACT_Z = 3.0  # a looser z <= 30 loses 18-21 Alaskan species to merging
COMPACT_KM = 10.0
COMPACT_COVER = 0.97
RESCUE_REACH = 0.05  # a species' "real chance" at a stop, in its best week


def pool_stops(found, counts, spots, stops):
    row_of = {spot["locality_id"]: row for row, spot in enumerate(spots)}
    rows = [[row_of[locality] for locality in stop["members"]] for stop in stops]
    return (
        numpy.array([found[r].sum(axis=0) for r in rows], dtype=found.dtype).reshape(len(stops), *found.shape[1:]),
        numpy.array([counts[r].sum(axis=0) for r in rows], dtype=counts.dtype).reshape(len(stops), counts.shape[1]),
    )


def compact_stops(
    found, counts, spots, species, rare, prior_strength, z_limit=COMPACT_Z, max_km=COMPACT_KM, cover=COMPACT_COVER
):
    """A hub's stops for --design compact, from its hotspots' counts (pipeline/hotspot_groups.py).

    1. Hotspots merged while alike (merge_similar, on all weeks' counts).
    2. The busiest stops holding `cover` of the hub's checklists (select_coverage).
    3. Dropped stops added back while some species other than the rare ones has a RESCUE_REACH chance in some week
       at a dropped stop and at no kept one (rescue_species), judged on the merged stops' hub-rate tables.

    Args:
        found: found[hotspot, week, species]; counts: counts[hotspot, week] (pass 2 checklists).

    Returns:
        (stops, the number the rescue added back); each stop is its busiest member's dict with members and
        member_names.
    """
    n = counts.sum(axis=1)
    alone = [
        dict(spot, members=[spot["locality_id"]], number_of_checklists=int(n[row])) for row, spot in enumerate(spots)
    ]
    base = hotspot_groups.merge_similar(alone, found.sum(axis=1), n, z_limit, max_km)
    kept = hotspot_groups.select_coverage(base, cover)
    position = {id(stop): index for index, stop in enumerate(base)}
    base_found, base_counts = pool_stops(found, counts, spots, base)
    reach = shrink_tables(base_found, base_counts, prior_strength)[0].max(axis=1) >= RESCUE_REACH  # [stop, species]
    base_found = base_counts = None
    rare = set(rare)
    wanted = numpy.array([name not in rare for name in species], dtype=bool)
    added = hotspot_groups.rescue_species(reach, [position[id(stop)] for stop in kept], wanted)
    return kept + [base[index] for index in added], len(added)


def medians_and_means(group, values, groups):
    """The median and mean of values in each group 0 .. groups-1 (nan for an empty group)."""
    medians, means = numpy.full(groups, numpy.nan), numpy.full(groups, numpy.nan)
    if len(values) == 0:
        return medians, means
    order = numpy.lexsort((values, group))
    group, values = group[order], values[order]
    starts = numpy.flatnonzero(numpy.r_[True, group[1:] != group[:-1]])
    ends = numpy.r_[starts[1:], len(group)]
    for start, end in zip(starts, ends):
        medians[group[start]] = numpy.median(values[start:end])
        means[group[start]] = numpy.mean(values[start:end])
    return medians, means


def power_means(group, values, groups, gamma):
    """Each group's (mean of d^gamma)^(1/gamma), nan when it has no checklist of positive length."""
    sums, counts = numpy.zeros(groups), numpy.zeros(groups)
    if len(values):
        numpy.add.at(sums, group, numpy.asarray(values, dtype=float) ** gamma)
        numpy.add.at(counts, group, 1.0)
    with numpy.errstate(divide="ignore", invalid="ignore"):
        out = (sums / counts) ** (1.0 / gamma)
    out[~(out > 0)] = numpy.nan
    return out


def count_and_build(
    sampling_files,
    observation_files,
    hubs,
    chosen,
    first_year,
    last_year,
    prior_strength,
    rare_share,
    log,
    raw=None,
    quality=None,
    on_hub=None,
    prior="nearby",
    regroup=None,
    listed=None,
    window="1",
    effort_gamma=None,
    effort_gamma_thin=None,
    effort_reference="mean",
    reach=None,
):
    """Steps 3-5 for every hub, and the rare-bird records.

    A hub's species are in the order the files first name them.

    Args:
        quality: a dict to fill with detection counts (coverage.json's "detections").
        on_hub: on_hub(hub, entry) is called with each hub's entry as soon as it is made, and what it returns replaces
            the entry; the build saves the tables there, so one hub's arrays are in memory at a time.
        raw: a dict to receive each hub's counts (found as float64, counts, species, spots, mean_minutes,
            power_minutes), of the hotspots even when regrouped.
        regroup: None, or regroup(hub, found, counts, spots, species, rare) returning the hub's stops (dicts with
            members, locality ids of hotspots in chosen[hub]); their counts are pooled before the table is made.
        listed: the ABA codes (read_aba_codes), when a species with no code is to be left out of the tables (not
            countable in an ABA Big Year); the names left out go into quality["not_on_aba_checklist"].
        window, reach: the weeks pooled (hub_probabilities).
        effort_gamma: None, or the effort adjustment's gamma; each hotspot then gets its reference_minutes.
        effort_gamma_thin: None, or the gamma at the hotspots under EFFORT_THIN_BELOW training checklists.
        effort_reference: "mean" or "power", how reference_minutes is worked out.

    Returns:
        ({hub: (tables, rare species names, flagged records at the hub's hotspots [(species, locality, date
        ordinal)])}, {species: scientific name}).
    """
    if effort_reference not in EFFORT_REFERENCES:
        raise ValueError("effort_reference must be one of {}".format(EFFORT_REFERENCES))
    row_of = {}
    for hub, spots in chosen.items():
        for row, spot in enumerate(spots):
            for locality in spot.get("members", [spot["locality_id"]]):  # a stop may pool several hotspots
                row_of[locality] = (hub, row)
    # Every usable checklist at the hotspots gets a number, with its hub, hotspot row, week and minutes kept in arrays
    # (a continental build has millions).
    index_of_event = {}
    event_hub, event_spot, event_week, event_minutes = (
        array.array("i"),
        array.array("i"),
        array.array("b"),
        array.array("f"),
    )
    groups = set()
    for row in ebd_rows(sampling_files, "sampling pass 2", SAMPLING_REQUIRED):
        locality = row.get("LOCALITY ID")
        if locality not in row_of or not usable_checklist(row, first_year, last_year):
            continue
        group = row.get("GROUP IDENTIFIER", "")
        if group:
            if group in groups:
                continue
            groups.add(group)
        hub, hotspot = row_of[locality]
        index_of_event[row["SAMPLING EVENT IDENTIFIER"]] = len(event_hub)
        event_hub.append(hub)
        event_spot.append(hotspot)
        event_week.append(year_and_week(row["OBSERVATION DATE"])[1])
        event_minutes.append(float(row["DURATION MINUTES"]))
    groups = None
    log("{} checklists at the chosen hotspots".format(len(index_of_event)))
    event_hub = (
        numpy.frombuffer(event_hub, dtype=numpy.int32).astype(numpy.int64)
        if len(event_hub)
        else numpy.zeros(0, dtype=numpy.int64)
    )
    event_spot = (
        numpy.frombuffer(event_spot, dtype=numpy.int32).astype(numpy.int64)
        if len(event_spot)
        else numpy.zeros(0, dtype=numpy.int64)
    )
    event_week = (
        numpy.frombuffer(event_week, dtype=numpy.int8).astype(numpy.int64)
        if len(event_week)
        else numpy.zeros(0, dtype=numpy.int64)
    )
    event_minutes = (
        numpy.frombuffer(event_minutes, dtype=numpy.float32).astype(float) if len(event_minutes) else numpy.zeros(0)
    )
    scientific = {}
    records = {}  # (hub, species) -> [all accepted, flagged]
    flagged = {hub: [] for hub in chosen}
    hub_of = HubOfLocality(hubs)
    # A species is one detection on a checklist however many rows it has: a checklist may list "Dark-eyed Junco" and
    # "Dark-eyed Junco (Oregon)", and every row carries the species in COMMON NAME. Each row of a chosen checklist is
    # kept as one 64-bit number (checklist, species, category), and the repeats are removed by sorting at the end,
    # since the files are not sorted by species. name_blocks_restarted records how often a name started again.
    species_of = {}  # species name -> its number, in order of first appearance
    keys = array.array("q")
    run_name, names_closed, restarted = None, set(), 0
    on_list, not_listed = {}, set()  # name -> on the ABA Checklist (worked out once per name)
    for row in ebd_rows(observation_files, "observations", OBSERVATIONS_REQUIRED):
        if not countable(row):
            continue
        name = row["COMMON NAME"]
        if listed:
            if name not in on_list:
                on_list[name] = listed.code_of(name) is not None
                if not on_list[name]:
                    not_listed.add(name)
            if not on_list[name]:
                continue
        year = int(row["OBSERVATION DATE"][:4])
        if not first_year <= year <= last_year:
            continue
        scientific.setdefault(name, row.get("SCIENTIFIC NAME", ""))
        hub = hub_of(row["LOCALITY ID"], row["LATITUDE"], row["LONGITUDE"])
        if hub in chosen:
            tally = records.setdefault((hub, name), [0, 0])
            tally[0] += 1
            if row.get("REVIEWED") == "1":
                tally[1] += 1
                if row["LOCALITY ID"] in row_of:
                    flagged[hub].append(
                        (name, row["LOCALITY ID"], datetime.date.fromisoformat(row["OBSERVATION DATE"]).toordinal())
                    )
        event = index_of_event.get(row["SAMPLING EVENT IDENTIFIER"])
        if event is not None:
            if name != run_name:
                if run_name is not None:
                    names_closed.add(run_name)
                if name in names_closed:
                    restarted += 1
                run_name = name
            key = (event << SPECIES_BITS) | species_of.setdefault(name, len(species_of))
            keys.append((key << CATEGORY_BITS) | CATEGORY_CODES[row["CATEGORY"]])
    index_of_event = names_closed = None
    # The repeats are the rows after the first of each (checklist, species) in sorted order, so the species row is the
    # one counted and its subspecies or form rows are the repeats.
    key_array = numpy.frombuffer(keys, dtype=numpy.int64).copy() if len(keys) else numpy.zeros(0, dtype=numpy.int64)
    keys = None
    rows_read = len(key_array)
    key_array.sort()
    repeat = numpy.zeros(len(key_array), dtype=bool)
    repeat[1:] = (key_array[1:] >> CATEGORY_BITS) == (key_array[:-1] >> CATEGORY_BITS)
    names_by_number = list(species_of)
    category_names = {code: name for name, code in CATEGORY_CODES.items()}
    repeated_by_category = {
        category_names[int(code)]: int(number)
        for code, number in zip(*numpy.unique(key_array[repeat] & ((1 << CATEGORY_BITS) - 1), return_counts=True))
    }
    repeated_examples = []
    for number in numpy.unique((key_array[repeat] >> CATEGORY_BITS) & SPECIES_MASK)[:8]:
        repeated_examples.append(names_by_number[int(number)])
    kept_keys = key_array[~repeat] >> CATEGORY_BITS
    key_array = repeat = None
    if quality is not None:
        quality.update(
            detections=int(len(kept_keys)),
            repeated_detections=int(rows_read - len(kept_keys)),
            repeated_by_category=repeated_by_category,
            repeated_examples=repeated_examples,
            name_blocks_restarted=restarted,
        )
        if listed:
            quality["not_on_aba_checklist"] = sorted(not_listed)
    kept_event = kept_keys >> SPECIES_BITS
    kept_species = kept_keys & SPECIES_MASK
    kept_keys = None
    kept_hub = event_hub[kept_event]
    results = {}
    for hub, spots in chosen.items():
        mine = kept_hub == hub
        if not mine.any():
            continue
        species_here = numpy.unique(kept_species[mine])  # the hub's species, in order of first appearance in the files
        names = [names_by_number[int(number)] for number in species_here]
        local = numpy.searchsorted(species_here, kept_species[mine])
        events = kept_event[mine]
        cells, found_cells = numpy.unique(
            (event_spot[events] * NUMBER_OF_WEEKS + event_week[events]) * len(species_here) + local, return_counts=True
        )
        found = numpy.zeros(len(spots) * NUMBER_OF_WEEKS * len(species_here), dtype=numpy.float32)
        found[cells] = found_cells
        found = found.reshape(len(spots), NUMBER_OF_WEEKS, len(species_here))  # [hotspot, week, species]
        cells = found_cells = local = events = None
        in_hub = event_hub == hub
        n = numpy.zeros((len(spots), NUMBER_OF_WEEKS), dtype=numpy.float32)
        numpy.add.at(n, (event_spot[in_hub], event_week[in_hub]), 1.0)
        hub_spot, hub_minutes = event_spot[in_hub], event_minutes[in_hub]
        medians, means = medians_and_means(hub_spot, hub_minutes, len(spots))
        row_of_checklist, minutes_of_checklist = hub_spot, hub_minutes  # each checklist's hotspot, or stop below
        if raw is not None:
            raw[hub] = {
                "found": found.astype(float),
                "counts": n.astype(float),
                "species": names,
                "spots": spots,
                "mean_minutes": means,
                "power_minutes": {
                    gamma: power_means(hub_spot, hub_minutes, len(spots), gamma)
                    for gamma in (EFFORT_GAMMA, EFFORT_GAMMA_THIN)
                },
            }
        rare = [
            name
            for name in names
            if records.get((hub, name), [0, 0])[0] > 0
            and records[(hub, name)][1] >= rare_share * records[(hub, name)][0]
        ]
        here = None  # the localities of the stops, when regrouped (flagged[hub] has the hub's only)
        if regroup is not None:
            stops = regroup(hub, found, n, spots, names, rare)
            found, n = pool_stops(found, n, spots, stops)
            stop_of_row = numpy.full(len(spots), -1, dtype=numpy.int64)  # each hotspot's stop (-1: dropped)
            row_of_spot = {spot["locality_id"]: row for row, spot in enumerate(spots)}
            for number, stop in enumerate(stops):
                stop_of_row[[row_of_spot[locality] for locality in stop["members"]]] = number
            kept = stop_of_row[hub_spot] >= 0
            medians, means = medians_and_means(stop_of_row[hub_spot][kept], hub_minutes[kept], len(stops))
            row_of_checklist, minutes_of_checklist = stop_of_row[hub_spot][kept], hub_minutes[kept]
            here = {locality for stop in stops for locality in stop["members"]}
            spots = stops
        probabilities, pooled_n = hub_probabilities(found, n, spots, prior_strength, prior, window, reach)
        found = None
        references = None
        if effort_gamma and effort_reference == "power":
            powers = power_means(row_of_checklist, minutes_of_checklist, len(spots), effort_gamma)
            if effort_gamma_thin is not None:  # a thin row's own gamma, as model.py effort_gammas reads it
                thin = n.sum(axis=1) < EFFORT_THIN_BELOW
                powers = numpy.where(
                    thin, power_means(row_of_checklist, minutes_of_checklist, len(spots), effort_gamma_thin), powers
                )
            references = reference_minutes(powers)
        elif effort_gamma:
            references = reference_minutes(means)
        for row, spot in enumerate(spots):
            spot["visit_hours"] = visit_hours([] if numpy.isnan(medians[row]) else [medians[row]])
            if references is not None:
                spot["reference_minutes"] = round(float(references[row]), 1)
        tables = Tables(
            probabilities,
            pooled_n,
            spots,
            [{"common_name": name, "scientific_name": scientific.get(name, "")} for name in names],
            {
                "source": "eBird Basic Dataset",
                "first_year": first_year,
                "last_year": last_year,
                "hub": hubs[hub].id,
                "prior_strength": prior_strength,
                "prior": "nearby, scaled to list length" if prior == "nearby" else "the hub's rate",
                "nearby_scale_km": NEARBY_SCALE_KM if prior == "nearby" else None,
                "window": window,
                **({"size_windows": SIZE_WINDOWS} if window == "by-size" else {}),
                "effort_gamma": effort_gamma,
                **({"effort_reference": effort_reference} if effort_gamma else {}),
                **(
                    {"effort_gamma_thin": effort_gamma_thin, "effort_thin_below": EFFORT_THIN_BELOW}
                    if effort_gamma and effort_gamma_thin is not None
                    else {}
                ),
            },
        )
        rare_names = set(rare)
        entry = (
            tables,
            rare,
            [record for record in flagged[hub] if record[0] in rare_names and (here is None or record[1] in here)],
        )
        probabilities = pooled_n = tables = None
        results[hub] = on_hub(hub, entry) if on_hub is not None else entry
        entry = None
    return results, scientific


MIN_VISIT_HOURS = 0.25  # a stop takes at least 15 minutes, however short its checklists
DEFAULT_VISIT_HOURS = 1.5  # the Bay Area default


def visit_hours(durations):
    """A hotspot's visit time in hours: the median of its checklists' minutes, within MIN_VISIT_HOURS and the
    longest usable checklist, so a planned visit is as long as the visits behind its numbers."""
    if len(durations) == 0:
        return DEFAULT_VISIT_HOURS
    return float(min(max(numpy.median(durations) / 60.0, MIN_VISIT_HOURS), MAX_DURATION_MINUTES / 60.0))


def rare_birds(records):
    """Rare birds from flagged records (Sec. 3.3): one bird per (species, locality) and run of records with no gap
    over NEW_BIRD_AFTER_DAYS. Returns [(species, first day, last day, set of report days)]."""
    by_place = {}
    for name, locality, day in records:
        by_place.setdefault((name, locality), set()).add(day)
    birds = []
    for (name, _locality), days in by_place.items():
        days = sorted(days)
        start = 0
        for k in range(1, len(days) + 1):
            if k == len(days) or days[k] - days[k - 1] > NEW_BIRD_AFTER_DAYS:
                birds.append((name, days[start], days[k - 1], set(days[start:k])))
                start = k
    return birds


def fit_stay_types(nights, iterations=200):
    """Two stay types by EM (Sec. 3.3): stays of K = last - first nights, P(K = n | type j) = q_j^n (1 - q_j).

    Censoring at the ends of the data is not modelled, unlike the Bay Area fit. Returns None with fewer than 20
    stays, else the short and long stay types.
    """
    nights = numpy.asarray(nights, dtype=float)
    if len(nights) < 20:
        return None
    fraction = numpy.array([0.5, 0.5])
    q = numpy.array([0.1, 0.9])
    for _ in range(iterations):
        likelihood = fraction[None, :] * q[None, :] ** nights[:, None] * (1 - q[None, :])
        weight = likelihood / numpy.maximum(likelihood.sum(axis=1, keepdims=True), 1e-300)
        fraction = weight.mean(axis=0)
        mean = (weight * nights[:, None]).sum(axis=0) / numpy.maximum(weight.sum(axis=0), 1e-12)
        q = numpy.clip(mean / (1 + mean), 1e-4, 1 - 1e-4)
    order = numpy.argsort(q)
    return [
        {
            "name": name,
            "fraction": float(fraction[j]),
            "nightly_stay_probability": float(q[j]),
            "weekly_stay_probability": float(q[j] ** 7),
        }
        for name, j in zip(["short stay", "long stay"], order)
    ]


def alert_model(results, hubs, first_year, last_year, aba_codes):
    """Step 6: the continental alerts.json."""
    years = last_year - first_year + 1
    per_species = {}
    nights = []
    inside_days = 0
    inside_reported = 0
    for hub, (_tables, _rare, records) in results.items():
        for name, first, last, reported in rare_birds(records):
            entry = per_species.setdefault(name, {"arrivals": {}, "weeks": numpy.zeros(NUMBER_OF_WEEKS)})
            entry["arrivals"][hubs[hub].id] = entry["arrivals"].get(hubs[hub].id, 0) + 1.0 / years
            entry["weeks"][year_and_week(datetime.date.fromordinal(first).isoformat())[1]] += 1
            nights.append(last - first)
            if last - first >= 2:
                inside_days += last - first - 1
                inside_reported += len([day for day in reported if first < day < last])
    stay_types = fit_stay_types(nights) or [
        {
            "name": "short stay",
            "fraction": 0.54,
            "nightly_stay_probability": 0.061,
            "weekly_stay_probability": 0.061**7,
        },
        {"name": "long stay", "fraction": 0.46, "nightly_stay_probability": 0.937, "weekly_stay_probability": 0.937**7},
    ]
    daily = inside_reported / inside_days if inside_days > 0 else 0.2
    every_hub_rare = {}
    for tables, rare, _records in results.values():
        for name in tables.species_names():
            every_hub_rare.setdefault(name, []).append(name in rare)
    rare_species = []
    for name, entry in sorted(per_species.items()):
        code = aba_code_of(aba_codes, name)
        alert_only = (code >= 3) if code is not None else all(every_hub_rare.get(name, [True]))
        rare_species.append(
            {
                "common_name": name,
                "alert_only": bool(alert_only),
                "aba_code": code,
                "arrivals_per_year": entry["arrivals"],
                "arrival_week_weights": [float(w) + 0.1 for w in entry["weeks"]],
            }
        )
    for name, code in aba_codes.items():  # ABA rarities never recorded at our hubs: alert only, no arrivals
        if (
            code >= 3
            and name not in per_species
            and normalize_name(name) not in set(normalize_name(n) for n in per_species)
        ):
            rare_species.append({"common_name": name, "alert_only": True, "aba_code": code, "arrivals_per_year": {}})
    return {
        "_about": "Measured from flagged eBird records at the hubs' hotspots, {}-{}; detection_probability is "
        "ASSUMED (eBird does not record misses)".format(first_year, last_year),
        "detection_probability": 0.7,
        "report_probability": float(1 - (1 - daily) ** 7),
        "daily_report_probability": float(daily),
        "stay_types": stay_types,
        "rare_species": rare_species,
        "rare_birds_measured": len(nights),
    }


def normalize_name(name):
    """A name with case, hyphens, apostrophes and extra spaces removed, so the ABA's "Black-crowned Night-Heron"
    matches eBird's "Black-crowned Night Heron"."""
    text = name.lower().replace("\u2019", "'").replace("-", " ").replace("'", "")
    return " ".join(text.split())


class AbaCodes(dict):
    """The ABA codes by the name in the CSV; code_of also finds a name spelled differently (normalize_name)."""

    def __init__(self, values=()):
        super().__init__(values)
        self.normalized = {normalize_name(name): code for name, code in self.items()}

    def code_of(self, name):
        if name in self:
            return self[name]
        return self.normalized.get(normalize_name(name))


def read_aba_codes(filename):
    codes = {}
    if filename is None:
        return AbaCodes(codes)
    with open(filename, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            codes[row["common_name"].strip()] = int(row["code"])
    return AbaCodes(codes)


def aba_code_of(codes, name):
    if hasattr(codes, "code_of"):
        return codes.code_of(name)
    return codes.get(name)


def check_aba_codes(codes, species_names, log):
    """How the ABA codes' names match the EBD's (aba_code_check.json).

    "renamed" names matched after normalize_name; "close" ones nearly match and are not matched (a spelling to fix
    in the CSV); "absent" ones are not in this data.
    """
    species_names = set(species_names)
    by_normal = {}
    for name in sorted(species_names):
        by_normal.setdefault(normalize_name(name), name)
    normals = list(by_normal)
    exact = 0
    renamed = []
    close = []
    absent = 0
    for name in sorted(codes):
        if name in species_names:
            exact += 1
        elif normalize_name(name) in by_normal:
            renamed.append([name, by_normal[normalize_name(name)]])
        else:
            near = difflib.get_close_matches(normalize_name(name), normals, n=1, cutoff=0.88)
            if near:
                close.append([name, by_normal[near[0]]])
            else:
                absent += 1
    spelled_alike = {}
    for name, code in codes.items():
        spelled_alike.setdefault(normalize_name(name), []).append([name, code])
    clashes = [names for names in spelled_alike.values() if len(names) > 1]
    log(
        "ABA codes: {} names; {} match the EBD exactly, {} after normalizing, {} nearly ({}); {} not in this "
        "data".format(
            len(codes),
            exact,
            len(renamed),
            len(close),
            "; ".join("{} ~ {}".format(*pair) for pair in close[:5]),
            absent,
        )
    )
    return {
        "names": len(codes),
        "exact": exact,
        "renamed": renamed,
        "close": close,
        "absent": absent,
        "clashes": clashes,
    }


# The EBD release in a file's name: ebd_US-HI_201601_202512_smp_relOct-2026.txt is "Oct-2026".
RELEASE_PATTERN = re.compile(r"_rel([A-Za-z]{3})-(\d{4})")


def release_of(filename):
    found = RELEASE_PATTERN.search(os.path.basename(filename))
    return "{}-{}".format(found.group(1).title(), found.group(2)) if found else None


def check_releases(files, hotspots_from_folder, allow_mixed, log):
    """Refuses files from more than one EBD release unless allow_mixed; returns the releases.

    Every release maps all years to its own taxonomy, so files from different releases can disagree on species names.
    """
    releases = sorted(set(release_of(name) for name in files if release_of(name)))
    unknown = [name for name in files if release_of(name) is None]
    if unknown:
        log(
            "warning: no EBD release in the name of {}; cannot check them".format(
                ", ".join(os.path.basename(n) for n in unknown)
            )
        )
    problems = []
    if len(releases) > 1:
        problems.append("the files come from different EBD releases ({})".format(", ".join(releases)))
    if hotspots_from_folder:
        settings = os.path.join(hotspots_from_folder, "build_settings.json")
        if os.path.exists(settings):
            with open(settings, encoding="utf-8") as f:
                before = json.load(f).get("releases") or []
            if before and releases and set(before) != set(releases):
                problems.append(
                    "the planning model {} was built from release {}, these files are {}".format(
                        hotspots_from_folder, ", ".join(before), ", ".join(releases)
                    )
                )
    if problems:
        message = "; ".join(problems) + " (species names may differ between releases; --allow-mixed-releases to go on)"
        if not allow_mixed:
            raise ValueError("EBD release mismatch: " + message)
        log("warning: " + message)
    return releases


def write_uncovered(filename, spots):
    """Writes uncovered_hotspots.csv, the hotspots in no hub (pipeline/suggest_hubs.py reads it)."""
    with open(filename, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["locality_id", "name", "county", "latitude", "longitude", "checklists"])
        for spot in spots:
            writer.writerow(
                [
                    spot["locality_id"],
                    spot["name"],
                    spot["county"],
                    spot["latitude"],
                    spot["longitude"],
                    spot["checklists"],
                ]
            )


def skipped_hubs(hubs, results, chosen, report):
    """Why each hub without tables has none, for coverage.json."""
    skipped = {}
    for number, hub in enumerate(hubs):
        if number in results:
            continue
        info = report.get("hubs", {}).get(hub.id)
        if info is None:
            skipped[hub.id] = (
                "no hotspots listed for it in the planning model"
                if number not in chosen
                else "no countable detections at its hotspots"
            )
        elif info["hotspots_with_checklists"] == 0:
            skipped[hub.id] = "no usable checklist at any hotspot within {:.0f} km of its base".format(hub.radius_km)
        elif info.get("hotspots_meeting_minimum") == 0:  # popular only
            skipped[hub.id] = "no hotspot has {} usable checklists (the best has {})".format(
                info["minimum_used"], info["best_hotspot_checklists"]
            )
        elif info["hotspots_chosen"] == 0:
            skipped[hub.id] = "every hotspot with checklists is a stakeout or not open to the public"
        else:
            skipped[hub.id] = "no countable detections at its hotspots"
    return skipped


@contextlib.contextmanager
def timed(steps, name, log):
    """Records a step's seconds in steps[name]."""
    started = time.time()
    try:
        yield
    finally:
        steps[name] = round(time.time() - started, 2)
        log("{}: {:.1f} s".format(name, steps[name]))


def peak_memory_mb():
    try:
        import resource  # Unix only
    except ImportError:
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(peak / (1024 * 1024) if sys.platform == "darwin" else peak / 1024, 1)  # bytes on macOS, KB on Linux


def write_timing(out, steps, started, files, log):
    passes = {}
    for label, entry in PASSES.items():
        seconds = max(entry["seconds"], 1e-9)
        passes[label] = {
            "rows": entry["rows"],
            "seconds": round(entry["seconds"], 1),
            "rows_per_second": int(entry["rows"] / seconds),
        }
        log(
            "{}: {:,} rows in {:.1f} s ({:,} rows/s)".format(
                label, entry["rows"], entry["seconds"], passes[label]["rows_per_second"]
            )
        )
    write_json(
        os.path.join(out, "timing.json"),
        {
            "total_seconds": round(time.time() - started, 1),
            "steps": steps,
            "passes": passes,
            "peak_memory_mb": peak_memory_mb(),
            "input_megabytes": {name: round(os.path.getsize(name) / 1e6, 1) for name in files if os.path.exists(name)},
            "python": sys.version.split()[0],
            "_about": "a pass's seconds include what the builder does with each row, not only reading",
        },
    )
    log("peak memory: {} MB".format(peak_memory_mb()))


DESIGNS = ("every", "compact", "popular")
POPULAR_MIN_CHECKLISTS = 200
POPULAR_MAX_HOTSPOTS = 40


def design_description(design, min_checklists, max_hotspots, compact_z, compact_km, compact_cover):
    if design == "popular":
        return "the {} busiest hotspots with at least {} checklists (a hub's own limits first), parents of kept children dropped".format(
            max_hotspots, min_checklists
        )
    if design == "compact":
        return (
            "every hotspot, merged while alike (z <= {:g}, at most {:g} km wide), the busiest stops holding {:.0%} of the checklists, "
            "and the species rescue".format(compact_z, compact_km, compact_cover)
        )
    return "every hotspot with a usable checklist (no minimum, no cap)"


def build(
    sampling_files,
    observation_files,
    out,
    first_year,
    last_year,
    catalog=DEFAULT_CATALOG,
    hub_ids=None,
    prior_strength=5.0,
    rare_share=0.5,
    aba_codes_file=None,
    hotspots_from_folder=None,
    log=print,
    allow_mixed_releases=False,
    prior=None,
    design="every",
    min_checklists=None,
    max_hotspots=None,
    compact_z=COMPACT_Z,
    compact_km=COMPACT_KM,
    compact_cover=COMPACT_COVER,
    aba_countable_only=False,
    window=None,
    effort_gamma=None,
    effort_gamma_thin=None,
    effort_reference=EFFORT_REFERENCE,
    reach="default",
):
    """Builds the tables folder of every hub; returns the ids of the hubs with tables.

    Args:
        design: "every", "compact" or "popular" (see the module docstring). min_checklists and max_hotspots are
            popular's (default POPULAR_MIN_CHECKLISTS, POPULAR_MAX_HOTSPOTS); compact_z, compact_km and
            compact_cover are compact's.
        aba_countable_only: leave out the species aba_codes_file gives no code; it must then be the whole ABA
            Checklist (pipeline/aba_codes.py).
        prior: None for the design's (the hub's rate for popular, the nearby prior otherwise), "nearby" or "hub".
        window: None for the design's ("1" for popular, else "by-size"), "by-size" or a key of WINDOWS.
        reach: "default" (DEFAULT_REACH with the by-size window, else None), None, or a reach_multipliers rule.
        effort_gamma: None for the design's (none for popular, else EFFORT_GAMMA), or 0 for no effort adjustment.
        effort_gamma_thin: None for EFFORT_GAMMA_THIN, or the gamma under EFFORT_THIN_BELOW training checklists; a
            negative number uses effort_gamma everywhere.
    """
    if aba_countable_only and not aba_codes_file:
        raise ValueError("aba_countable_only needs the ABA codes (aba_codes_file)")
    if design not in DESIGNS:
        raise ValueError("design must be one of {}".format(DESIGNS))
    if design != "popular" and (min_checklists is not None or max_hotspots is not None):
        raise ValueError(
            "min_checklists and max_hotspots are --design popular's; the {} design has no minimum and no cap".format(
                design
            )
        )
    if prior is None:
        prior = "hub" if design == "popular" else "nearby"
    if window is None:
        window = "1" if design == "popular" else "by-size"
    if window not in WINDOW_CHOICES:
        raise ValueError("window must be one of {}".format(WINDOW_CHOICES))
    if reach == "default":
        reach = DEFAULT_REACH if window == "by-size" else None
    if effort_gamma is None:
        effort_gamma = None if design == "popular" else EFFORT_GAMMA
    effort_gamma = float(effort_gamma) if effort_gamma else None
    if effort_gamma_thin is None:
        effort_gamma_thin = EFFORT_GAMMA_THIN
    effort_gamma_thin = float(effort_gamma_thin) if effort_gamma and effort_gamma_thin >= 0 else None
    min_checklists = POPULAR_MIN_CHECKLISTS if min_checklists is None else min_checklists
    max_hotspots = POPULAR_MAX_HOTSPOTS if max_hotspots is None else max_hotspots
    started = time.time()
    PASSES.clear()
    files = list(sampling_files) + list(observation_files)
    releases = check_releases(files, hotspots_from_folder, allow_mixed_releases, log)
    steps = {}
    with open(catalog, encoding="utf-8") as f:
        catalog_values = json.load(f)
    if hub_ids is not None:
        catalog_values["hubs"] = [hub for hub in catalog_values["hubs"] if hub["id"] in hub_ids]
    os.makedirs(out, exist_ok=True)
    write_json(os.path.join(out, "hubs.json"), catalog_values)
    hubs = load_hub_catalog(os.path.join(out, "hubs.json"))
    report = {}
    with timed(steps, "choose hotspots", log):
        if hotspots_from_folder:
            chosen = hotspots_from(hotspots_from_folder, hubs)
        else:
            chosen = choose_hotspots(
                sampling_files,
                hubs,
                first_year,
                last_year,
                log,
                report,
                limits=(min_checklists, max_hotspots) if design == "popular" else None,
            )

    # compact: each hub's stops from its hotspots' counts; with --hotspots-from that model's stops are kept
    regroup = None
    if design == "compact" and not hotspots_from_folder:

        def regroup(hub, found, counts, spots, species, rare):
            stops, rescued = compact_stops(
                found, counts, spots, species, rare, prior_strength, compact_z, compact_km, compact_cover
            )
            log(
                "{}: {} stops ({} hotspots, {} added back by the rescue)".format(
                    hubs[hub].id, len(stops), len(spots), rescued
                )
            )
            entry = report.setdefault("hubs", {}).setdefault(hubs[hub].id, {})
            entry.update(
                stops=len(stops), stops_rescued=rescued, hotspots_in_stops=sum(len(stop["members"]) for stop in stops)
            )
            return stops

    # Each hub's tables are saved as soon as they are made and read back memory-mapped, so the build holds one hub's
    # arrays at a time.
    def save(hub, entry):
        tables, rare, records = entry
        folder = hub_folder(out, hubs[hub].id)
        save_tables(tables, folder)
        write_json(os.path.join(folder, "rare_species.json"), sorted(rare))
        log(
            "{}: {:,} hotspots, {:,} species".format(
                hubs[hub].id, tables.number_of_hotspots(), tables.number_of_species()
            )
        )
        saved = Tables(
            numpy.load(os.path.join(folder, "detection_probabilities.npy"), mmap_mode="r"),
            tables.checklist_counts,
            tables.hotspots,
            tables.species,
            tables.metadata,
        )
        return saved, rare, records

    aba_codes = read_aba_codes(aba_codes_file)
    with timed(steps, "count, build and save tables", log):
        quality = {}
        results, scientific = count_and_build(
            sampling_files,
            observation_files,
            hubs,
            chosen,
            first_year,
            last_year,
            prior_strength,
            rare_share,
            log,
            quality=quality,
            on_hub=save,
            prior=prior,
            regroup=regroup,
            listed=aba_codes if aba_codes_file and aba_countable_only else None,
            window=window,
            reach=reach,
            effort_gamma=effort_gamma,
            effort_gamma_thin=effort_gamma_thin,
            effort_reference=effort_reference,
        )
    if quality.get("not_on_aba_checklist"):
        log("not on the ABA Checklist, left out: {}".format(", ".join(quality["not_on_aba_checklist"])))
    with timed(steps, "alert model", log):
        write_json(os.path.join(out, "alerts.json"), alert_model(results, hubs, first_year, last_year, aba_codes))
    if aba_codes_file:
        write_json(os.path.join(out, "aba_code_check.json"), check_aba_codes(aba_codes, scientific.keys(), log))
    skipped = skipped_hubs(hubs, results, chosen, report)
    for hub_id, reason in skipped.items():
        log("no tables for {}: {}".format(hub_id, reason))
    report["hubs_without_tables"] = skipped
    report["detections"] = quality
    log(
        "{:,} detections counted; {:,} more rows of a species already on the checklist (its subspecies, forms) were counted once".format(
            quality.get("detections", 0), quality.get("repeated_detections", 0)
        )
    )
    if quality.get("name_blocks_restarted"):
        log(
            "the observations are not sorted by species ({} names started again); each species is still counted once "
            "per checklist".format(quality["name_blocks_restarted"])
        )
    uncovered = report.pop("_uncovered", None)
    if uncovered is not None:
        write_uncovered(os.path.join(out, "uncovered_hotspots.csv"), uncovered)
    write_json(os.path.join(out, "coverage.json"), report)
    write_json(
        os.path.join(out, "build_settings.json"),
        {
            "sampling_files": sampling_files,
            "observation_files": observation_files,
            "first_year": first_year,
            "last_year": last_year,
            "design": design,
            "hotspots": design_description(design, min_checklists, max_hotspots, compact_z, compact_km, compact_cover),
            **({"min_checklists": min_checklists, "max_hotspots": max_hotspots} if design == "popular" else {}),
            **(
                {"compact_z": compact_z, "compact_km": compact_km, "compact_cover": compact_cover}
                if design == "compact"
                else {}
            ),
            "prior": "nearby, scaled to list length" if prior == "nearby" else "the hub's rate",
            "nearby_scale_km": NEARBY_SCALE_KM if prior == "nearby" else None,
            "window": window,
            **({"size_windows": SIZE_WINDOWS} if window == "by-size" else {}),
            "reach": list(reach) if reach else None,
            "effort_gamma": effort_gamma,
            "effort_gamma_thin": effort_gamma_thin,
            "effort_thin_below": EFFORT_THIN_BELOW if effort_gamma_thin is not None else None,
            "effort_reference": effort_reference if effort_gamma else None,
            "prior_strength": prior_strength,
            "rare_share": rare_share,
            "aba_codes": aba_codes_file,
            "aba_countable_only": aba_countable_only,
            "not_on_aba_checklist": quality.get("not_on_aba_checklist", []),
            "hotspots_from": hotspots_from_folder,
            "releases": releases,
            "countable_categories": list(COUNTABLE_CATEGORIES),
            "excluded_exotic_codes": list(EXCLUDED_EXOTIC_CODES),
            "domestic_counted": {
                name: None if regions is None else sorted(map(list, regions))
                for name, regions in DOMESTIC_COUNTED.items()
            },
            "built": datetime.date.today().isoformat(),
            "hubs_with_tables": [hubs[hub].id for hub in results],
        },
    )
    write_timing(out, steps, started, files, log)
    return [hubs[hub].id for hub in results]


def main(arguments=None):
    parser = argparse.ArgumentParser(description="Build one tables folder per hub from eBird Basic Dataset files")
    parser.add_argument("--sampling", nargs="+", required=True)
    parser.add_argument("--observations", nargs="+", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--first-year", type=int, required=True)
    parser.add_argument("--last-year", type=int, required=True)
    parser.add_argument("--catalog", default=DEFAULT_CATALOG)
    parser.add_argument("--hubs", nargs="*", help="only these hub ids")
    parser.add_argument(
        "--design", choices=DESIGNS, default="every", help="a hub's stops (the top of build_hub_tables.py)"
    )
    parser.add_argument("--min-checklists", type=int, help="popular only (default {})".format(POPULAR_MIN_CHECKLISTS))
    parser.add_argument("--max-hotspots", type=int, help="popular only (default {})".format(POPULAR_MAX_HOTSPOTS))
    parser.add_argument(
        "--compact-z", type=float, default=COMPACT_Z, help="compact: merge while the pooling z is at most this"
    )
    parser.add_argument("--compact-km", type=float, default=COMPACT_KM, help="compact: a stop at most this wide")
    parser.add_argument(
        "--compact-cover", type=float, default=COMPACT_COVER, help="compact: keep the busiest stops holding this share"
    )
    parser.add_argument("--prior-strength", type=float, default=5.0)
    parser.add_argument(
        "--window",
        choices=WINDOW_CHOICES,
        help="the weeks pooled (default: by-size; popular: 1, the week before and after)",
    )
    parser.add_argument(
        "--reach",
        default="default",
        help="how far a week may borrow default (DEFAULT_REACH with the by-size window), none, "
        "local:TARGET or balanced:CAP[:FLOOR]",
    )
    parser.add_argument(
        "--effort-gamma",
        type=float,
        help="the effort adjustment's gamma (default {}; popular: none); 0 for none".format(EFFORT_GAMMA),
    )
    parser.add_argument(
        "--effort-gamma-thin",
        type=float,
        help="its gamma at hotspots under {} training checklists (default {}); -1 for --effort-gamma everywhere".format(
            EFFORT_THIN_BELOW, EFFORT_GAMMA_THIN
        ),
    )
    parser.add_argument(
        "--effort-reference",
        choices=EFFORT_REFERENCES,
        default=EFFORT_REFERENCE,
        help="a hotspot's reference length: the power mean of its checklists for its gamma, or their mean (before; "
        "default: %(default)s)",
    )
    parser.add_argument("--rare-share", type=float, default=0.5)
    parser.add_argument("--aba-codes", help="CSV with columns common_name, code (the ABA Checklist)")
    parser.add_argument(
        "--aba-countable-only",
        action="store_true",
        help="leave out the species with no ABA code (needs the whole checklist as --aba-codes; pipeline/aba_codes.py)",
    )
    parser.add_argument("--hotspots-from", help="a model folder whose hotspots to use (a held-out year)")
    parser.add_argument(
        "--allow-mixed-releases",
        action="store_true",
        help="go on although the files (or the --hotspots-from model) come from different EBD releases",
    )
    parser.add_argument(
        "--packages", nargs="*", choices=["car", "bike"], help="also build packages for these local modes"
    )
    args = parser.parse_args(arguments)
    built = build(
        args.sampling,
        args.observations,
        args.out,
        args.first_year,
        args.last_year,
        args.catalog,
        args.hubs,
        args.prior_strength,
        args.rare_share,
        args.aba_codes,
        args.hotspots_from,
        allow_mixed_releases=args.allow_mixed_releases,
        design=args.design,
        min_checklists=args.min_checklists,
        max_hotspots=args.max_hotspots,
        compact_z=args.compact_z,
        compact_km=args.compact_km,
        compact_cover=args.compact_cover,
        aba_countable_only=args.aba_countable_only,
        window=args.window,
        reach=parse_reach(args.reach),
        effort_gamma=args.effort_gamma,
        effort_gamma_thin=args.effort_gamma_thin,
        effort_reference=args.effort_reference,
    )
    print("{} hubs with tables in {}".format(len(built), args.out))
    if args.packages is not None:
        from bigbird.continental.profile import load_big_year_profile

        for mode in args.packages or ["car"]:
            profile = load_big_year_profile(values={"local_mode": mode, "modes": [mode, "plane"]})
            print("packages ({}): {} hubs".format(mode, len(build_packages(args.out, profile, log=print))))


if __name__ == "__main__":
    main()
