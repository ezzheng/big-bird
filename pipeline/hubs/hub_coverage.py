"""How much of the ABA Area the hub catalog covers, from the EBD sampling files only (no tables, minutes).

Usage:
    python -m pipeline.hubs.hub_coverage OUTDIR EBD_FOLDER_OR_FILES... [--catalog aba_hubs.json]
        [--first-year 2016 --last-year 2024] [--top 40] [--min-checklists 2000]

Uses the hotspot rules of build_hub_tables.choose_hotspots (usable checklists at eBird hotspots, each hotspot in
the nearest hub base within its radius). Writes OUTDIR/coverage.json (checklists inside and outside hubs, per hub),
OUTDIR/uncovered_hotspots.csv (hotspots with 20 or more usable checklists in no hub) and OUTDIR/suggested.json
(suggest_hubs.py's clusters at the catalog's radius), and prints the share covered. Archives still being copied are
skipped. The CSV and JSON hold eBird hotspot names and coordinates, so keep OUTDIR out of git.
"""

import argparse
import glob
import json
import os
import sys
import tarfile
import zipfile

from bigbird.continental.hubs import DEFAULT_CATALOG, load_hub_catalog
from pipeline import suggest_hubs
from pipeline.build_hub_tables import choose_hotspots, write_uncovered

ARCHIVES = (".zip", ".tar", ".tar.gz", ".tgz")


def readable(path):
    """Whether an archive opens; one still being copied is skipped with a message."""
    try:
        if path.endswith(".zip"):
            zipfile.ZipFile(path).close()
        elif path.endswith(ARCHIVES):
            tarfile.open(path).close()
        return True
    except (OSError, zipfile.BadZipFile, tarfile.TarError, EOFError):
        print("skipped (not readable; still copying?):", os.path.basename(path))
        return False


def ebd_files(sources):
    """The readable EBD archives among files and folders of them."""
    files = []
    for source in sources:
        if os.path.isdir(source):
            files += sorted(
                path
                for path in glob.glob(os.path.join(source, "ebd_*"))
                if path.endswith(ARCHIVES) and not os.path.basename(path).startswith("._")
            )
        else:
            files.append(source)
    return [path for path in files if readable(path)]


def main(arguments=None):
    parser = argparse.ArgumentParser(description="Hub coverage from the EBD sampling files.")
    parser.add_argument("out")
    parser.add_argument(
        "sources", nargs="+", help="EBD archives (.zip/.tar with the sampling file inside) or folders of them"
    )
    parser.add_argument("--catalog", default=DEFAULT_CATALOG)
    parser.add_argument("--first-year", type=int, default=2016)
    parser.add_argument("--last-year", type=int, default=2024)
    parser.add_argument("--top", type=int, default=40, help="suggested hubs at most")
    parser.add_argument("--min-checklists", type=int, default=2000, help="smallest suggested hub")
    args = parser.parse_args(arguments)

    files = ebd_files(args.sources)
    print("{} files: {}".format(len(files), ", ".join(os.path.basename(path) for path in files)))
    os.makedirs(args.out, exist_ok=True)
    hubs = load_hub_catalog(args.catalog)
    report = {}
    choose_hotspots(files, hubs, args.first_year, args.last_year, lambda text: None, report=report)
    uncovered = report.pop("_uncovered")
    report["files"] = [os.path.basename(path) for path in files]
    report["catalog"] = os.path.abspath(args.catalog)
    report["hubs_in_catalog"] = len(hubs)
    report["share_in_hubs"] = report["usable_checklists_in_hubs"] / max(report["usable_checklists"], 1)
    write_uncovered(os.path.join(args.out, "uncovered_hotspots.csv"), uncovered)
    with open(os.path.join(args.out, "coverage.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1)
    print(
        "{} hubs; usable checklists {:,}; in hubs {:,} ({:.1%}); outside {:,} at {:,} hotspots".format(
            len(hubs),
            report["usable_checklists"],
            report["usable_checklists_in_hubs"],
            report["share_in_hubs"],
            report["usable_checklists_outside_hubs"],
            report["hotspots_outside_hubs"],
        )
    )
    radius = max(hub.radius_km for hub in hubs)
    return suggest_hubs.main(
        [
            os.path.join(args.out, "uncovered_hotspots.csv"),
            "--radius",
            str(radius),
            "--top",
            str(args.top),
            "--min-checklists",
            str(args.min_checklists),
            "--out",
            os.path.join(args.out, "suggested.json"),
        ]
    )


if __name__ == "__main__":
    sys.exit(main())
