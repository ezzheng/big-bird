"""One pass over the EBD sampling files: every eBird hotspot with its usable checklists, 2016-2024.

Usage:
    python -m pipeline.hubs.hotspot_pass OUT.csv EBD_FOLDER

The checklists follow the same rules as build_hub_tables.choose_hotspots. It takes a few minutes for the whole ABA
download, and hub_layout.py and make_catalog.py read its output. OUT.csv holds eBird hotspot names and coordinates,
so keep it out of git. Its columns: locality_id, name, state (eBird's STATE CODE: US-TX, CA-ON, PM), county,
latitude, longitude, checklists, bad_name.
"""

import argparse
import csv
import os
import time

from pipeline.build_hub_tables import SAMPLING_REQUIRED, bad_hotspot_name, ebd_rows, usable_checklist
from pipeline.hubs.hub_coverage import ebd_files


def main(arguments=None):
    parser = argparse.ArgumentParser(description="Every eBird hotspot with its usable checklists, 2016-2024")
    parser.add_argument("out", help="the CSV to write")
    parser.add_argument("folder", help="a folder of EBD archives")
    args = parser.parse_args(arguments)
    out, folder = args.out, args.folder
    files = ebd_files([folder])
    print(len(files), "files:", ", ".join(os.path.basename(path) for path in files), flush=True)
    info, counts = {}, {}
    started = time.time()
    for path in files:
        t = time.time()
        n = 0
        for row in ebd_rows([path], "sampling pass 1", SAMPLING_REQUIRED):
            if not usable_checklist(row, 2016, 2024):
                continue
            locality = row["LOCALITY ID"]
            if locality not in info:
                info[locality] = (
                    row["LOCALITY"],
                    row.get("STATE CODE", ""),
                    row.get("COUNTY", ""),
                    row["LATITUDE"],
                    row["LONGITUDE"],
                )
            counts[locality] = counts.get(locality, 0) + 1
            n += 1
        print("{}: {:,} usable checklists in {:.0f} s".format(os.path.basename(path), n, time.time() - t), flush=True)
    with open(out, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["locality_id", "name", "state", "county", "latitude", "longitude", "checklists", "bad_name"])
        for locality, count in counts.items():
            name, state, county, lat, lon = info[locality]
            writer.writerow([locality, name, state, county, lat, lon, count, int(bad_hotspot_name(name))])
    print(
        "{:,} hotspots, {:,} checklists, {:.0f} min".format(
            len(counts), sum(counts.values()), (time.time() - started) / 60
        )
    )


if __name__ == "__main__":
    main()
