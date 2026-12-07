"""Turns the ABA Checklist's CSV into aba_codes.csv (common_name, code), read by build_hub_tables.py --aba-codes.

The ABA's CSV (aba.org, copyrighted) has a family row, then one row per species: "", English name, French name,
scientific name, 4-letter code, ABA code 1-6. Where Clements/eBird and the AOS differ, the AOS word is in parentheses
("Common Wood-Pigeon (Wood Pigeon)"), and so are notes ("Labrador Duck (extinct, 1858)"); the name is the text outside
the parentheses. Species on the Provisional List have no code and are left out.

With --species-from (a model folder), a name eBird spells differently is written as eBird's, matched by scientific
name ("Painted Redstart" is eBird's "Painted Whitestart"), and species a newer eBird taxonomy split off an ABA species
get that species' code (SPLITS). eBird species still without a code are printed: exotics not on the list, or a split
to add to SPLITS. --species-names does the same from CSVs of the download's own common_name, scientific_name pairs,
before any tables exist. Use it for a full build: a model of a few states only matches those states' species, so an
ABA species eBird spells differently elsewhere (the eastern "Saltmarsh Willet") would keep the ABA's name and be left
out of the build.

Usage:
    python -m pipeline.aba_codes data/raw/aba_checklist_8.19/ABA_Checklist-8.19.csv --out data/raw/aba_codes.csv \\
        --species-from data/continental/aba_2016_2025 [--species-names ebird_names.csv]
"""

import argparse
import csv
import glob
import json
import os
import re
import sys

from pipeline.build_hub_tables import normalize_name

# eBird names (October 2026 taxonomy) -> the ABA Checklist 8.19 species they were split from.
SPLITS = {
    "Coppery-tailed Trogon": "Elegant Trogon",
    "Amur Stonechat": "Siberian Stonechat",
    "Prairie Willet": "Willet",
    "Western Marsh Wren": "Marsh Wren",
    "Eastern Marsh Wren": "Marsh Wren",
}


def read_checklist(filename):
    """Returns [(name, scientific name, code, other spellings)] for the checklist's species that have a code.

    A word in parentheses is either the other list's word ("Eurasian (Common) Hoopoe" is eBird's Common Hoopoe) or a
    note. The name without it comes first; the name with it in place of the word before it is another spelling to try.
    """
    out = []
    with open(filename, encoding="utf-8-sig", newline="") as f:
        for row in csv.reader(f):
            if len(row) > 5 and row[1].strip() and row[5].strip().isdigit():
                raw = row[1]
                name = " ".join(re.sub(r"\([^)]*\)", " ", raw).split())
                swapped = " ".join(re.sub(r"\S+\s*\(([^)]*)\)", r"\1", raw).split())
                usable = swapped != name and not re.search(r"\d|extinct", swapped)  # not a note ("extinct, 1858")
                out.append((name, row[3].strip(), int(row[5]), [swapped] if usable else []))
    return out


def ebird_species(model_folder):
    """Returns {common name: scientific name} for the species in a model folder's hubs, including the rare birds.

    rare_species.json and alerts.json have names only, so a rare bird's scientific name is empty unless the tables
    have the species too.
    """
    out = {}
    for path in glob.glob(os.path.join(model_folder, "hubs", "*", "species.csv")):
        with open(path, encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                out[row["common_name"]] = row.get("scientific_name", "")
    names = set()
    for path in glob.glob(os.path.join(model_folder, "hubs", "*", "rare_species.json")):
        with open(path, encoding="utf-8") as f:
            names.update(json.load(f))
    alerts = os.path.join(model_folder, "alerts.json")
    if os.path.exists(alerts):
        with open(alerts, encoding="utf-8") as f:
            names.update(
                entry["common_name"] for entry in json.load(f).get("rare_species", []) if entry.get("arrivals_per_year")
            )  # recorded at a hub; the rest carry the ABA's own names
    settings = os.path.join(model_folder, "build_settings.json")  # species an --aba-countable-only build left out
    if os.path.exists(settings):
        with open(settings, encoding="utf-8") as f:
            names.update(json.load(f).get("not_on_aba_checklist", []))
    for name in names:
        out.setdefault(name, "")
    return out


def ebird_names(filenames):
    """Returns {common name: scientific name} from CSVs of common_name, scientific_name (--species-names)."""
    out = {}
    for filename in filenames:
        with open(filename, encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                out.setdefault(row["common_name"].strip(), row.get("scientific_name", "").strip())
    return out


def aba_species_of(name):
    """Returns the ABA species an eBird name counts as: the parent of a split (SPLITS), else the name itself.

    eBird's Coppery-tailed Trogon is the ABA's Elegant Trogon. aba_codes.csv lists both names with the code, so a count
    of ABA species maps names through this first to count each once.
    """
    return SPLITS.get(name, name)


def codes_for(checklist, ebird=None):
    """Returns ({common name: code}, with eBird's spelling where it differs, and the eBird names never matched)."""
    codes = {}
    by_normal = {normalize_name(name): name for name in (ebird or {})}
    by_scientific = {scientific: name for name, scientific in (ebird or {}).items() if scientific}
    for name, scientific, code, others in checklist:
        spelled = next((by_normal[normalize_name(n)] for n in [name] + others if normalize_name(n) in by_normal), None)
        if spelled:
            codes[spelled] = code
        elif scientific in by_scientific:
            codes[by_scientific[scientific]] = code
        else:
            codes[name] = code
            for other in others:  # unmatched: both spellings, for a later download that has the bird
                codes.setdefault(other, code)
    of_aba = {name: code for name, _, code, _ in checklist}
    for split, parent in SPLITS.items():
        if parent in of_aba and split not in codes:
            codes[split] = of_aba[parent]
    missing = sorted(name for name in (ebird or {}) if name not in codes)
    return codes, missing


def main(arguments=None):
    parser = argparse.ArgumentParser(description="The ABA Checklist's CSV -> aba_codes.csv")
    parser.add_argument("checklist")
    parser.add_argument("--out", required=True)
    parser.add_argument("--species-from", help="a model folder whose species names to write the codes under")
    parser.add_argument(
        "--species-names", nargs="+", help="CSVs of common_name, scientific_name: the download's own names"
    )
    args = parser.parse_args(arguments)
    checklist = read_checklist(args.checklist)
    ebird = None
    if args.species_from or args.species_names:
        ebird = ebird_species(args.species_from) if args.species_from else {}
        for name, scientific in ebird_names(args.species_names or []).items():
            if not ebird.get(name):
                ebird[name] = scientific
    codes, missing = codes_for(checklist, ebird)
    with open(args.out, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["common_name", "code"])
        for name in sorted(codes):
            writer.writerow([name, codes[name]])
    print("{} species on the checklist, {} names written to {}".format(len(checklist), len(codes), args.out))
    if missing:
        print("eBird species with no ABA code ({}): {}".format(len(missing), ", ".join(missing)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
