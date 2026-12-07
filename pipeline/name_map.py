"""Maps the regional table's bird names to the continental model's names, by region.

Every page shows one year list, in the continental model's names (the newer eBird taxonomy, e.g. Western Marsh Wren);
the regional planner translates at its boundary (bigbird/names.py). A regional species whose name the model's hubs in
the region do not use gets the model's name for the same scientific name, or the split named in SPLITS. A species the
model lacks altogether (not ABA-countable, e.g. Mandarin Duck) keeps its name. The file holds species names only, so
it is committed.

Usage:
    python -m pipeline.name_map --regional data/tables/bay_area_2016_2025 --model data/continental/aba_2016_2025 \\
        --region US-CA --out bigbird/name_map.csv
"""

import argparse
import csv
import os
import sys

# Species eBird split after the regional table was built: (regional name, region) -> the model's name there.
SPLITS = {
    ("Marsh Wren", "US-CA"): "Western Marsh Wren",  # Cistothorus palustris -> C. paludicola in the west
    ("Willet", "US-CA"): "Prairie Willet",  # Tringa semipalmata -> the western T. inornata
}


def model_names_in(model, region):
    """Returns {scientific name: set of common names} over the model's hubs in a region.

    Hub ids start with the state code, e.g. "ca-" for US-CA.
    """
    prefix = region.split("-")[-1].lower() + "-"
    names = {}
    for hub in sorted(os.listdir(os.path.join(model, "hubs"))):
        filename = os.path.join(model, "hubs", hub, "species.csv")
        if not hub.startswith(prefix) or not os.path.exists(filename):
            continue
        with open(filename) as f:
            for row in csv.DictReader(f):
                names.setdefault(row["scientific_name"], set()).add(row["common_name"])
    return names


def name_map(regional_species, model_by_scientific, region):
    """Returns [(regional name, model name, region)] for the names that differ, in the regional table's order."""
    used = set(name for names in model_by_scientific.values() for name in names)
    rows = []
    for name, scientific in regional_species:
        if name in used:
            continue
        if (name, region) in SPLITS:
            rows.append((name, SPLITS[(name, region)], region))
            continue
        candidates = sorted(model_by_scientific.get(scientific, ()))
        if len(candidates) == 1:
            rows.append((name, candidates[0], region))
    return rows


def main(arguments=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--regional", default="data/tables/bay_area_2016_2025")
    parser.add_argument("--model", default="data/continental/aba_2016_2025")
    parser.add_argument("--region", default="US-CA")
    parser.add_argument("--out", default="bigbird/name_map.csv")
    options = parser.parse_args(arguments)
    with open(os.path.join(options.regional, "species.csv")) as f:
        regional = [(row["common_name"], row["scientific_name"]) for row in csv.DictReader(f)]
    rows = name_map(regional, model_names_in(options.model, options.region), options.region)
    with open(options.out, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["regional_name", "model_name", "region"])
        writer.writerows(rows)
    for row in rows:
        print("{} -> {} ({})".format(*row))
    return 0


if __name__ == "__main__":
    sys.exit(main())
