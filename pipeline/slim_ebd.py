"""Makes a slim copy of an EBD observations file: only the hub builder's columns and years, once, with shell tools.

Each build_hub_tables.py run reads the whole observations file, and the US one is about 140 GB gzipped with about 55
columns, most of them comments and codes the builder never reads. The builder splits lines on tabs (ebd_rows) and keeps
the NEEDED_COLUMNS, so a copy with those columns in their order, and only the rows of the years a build can use, gives
it the same rows. For an archive (.tar, .tar.gz, .zip) or a plain .txt / .txt.gz file this runs:

    <read the observations member> | <gunzip if .gz> | LC_ALL=C cut -f<columns> \\
        | LC_ALL=C awk -F'\\t' 'NR==1 || (year >= first && year <= last)' | <gzip -1> > OUT

The columns are the 1-based positions of NEEDED_COLUMNS in the file's own header, in their original order. The year
is the first 4 characters of OBSERVATION DATE, compared as a string since dates are YYYY-MM-DD. The member is chosen as
the builder chooses it (build_hub_tables.data_member). pigz is used on both sides when installed, else gzip. Output
goes to OUT.partial and is renamed only when every command exited 0 (pipefail). Keep the input's "_relMon-YYYY" in
OUT's name: the builder's release check reads it from the file name.

The tables built from the slim file are the same. Only two outputs differ: timing.json's observation row count, and
build_settings.json's not_on_aba_checklist, which the builder fills before its year filter, so names seen only before
--first-year are no longer listed. To check, build one hub from both files and compare.

The output holds eBird data (hotspot names, coordinates): keep it under data/, never in git.

Usage:
    python -m pipeline.slim_ebd ARCHIVE --out data/hubs_private/slim/ebd_US_2016_2025_slim_relOct-2026.txt.gz \\
        [--first-year 2016] [--last-year 2025] [--report slim_US.json]
"""

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import tarfile
import time
import zipfile

from pipeline.build_hub_tables import NEEDED_COLUMNS, data_member, open_ebd

DATE_COLUMN = "OBSERVATION DATE"


def reader(filename):
    """The shell command that writes the observations member to stdout, whether it is gzipped, and its stored size."""
    quoted = shlex.quote(filename)
    if filename.endswith((".tar", ".tar.gz", ".tgz")):
        with tarfile.open(filename) as archive:
            members = {item.name: item.size for item in archive.getmembers() if item.isfile()}
        member = data_member(list(members), filename, False)
        return "tar -xOf {} {}".format(quoted, shlex.quote(member)), member.endswith(".gz"), members[member]
    if filename.endswith(".zip"):
        with zipfile.ZipFile(filename) as archive:
            member = data_member(archive.namelist(), filename, False)
            size = archive.getinfo(member).compress_size
        return "unzip -p {} {}".format(quoted, shlex.quote(member)), member.endswith(".gz"), size
    return "cat {}".format(quoted), filename.endswith(".gz"), os.path.getsize(filename)


def columns_of(filename):
    """From the file's own header: the 1-based columns to keep, the date's position among them, and their names."""
    with open_ebd(filename, False) as f:
        header = f.readline().rstrip("\r\n").split("\t")
    kept = [position for position, name in enumerate(header) if name in NEEDED_COLUMNS]
    names = [header[position] for position in kept]
    if DATE_COLUMN not in names:
        raise SystemExit("{}: no {} column; is it an EBD observations file?".format(filename, DATE_COLUMN))
    return [position + 1 for position in kept], names.index(DATE_COLUMN) + 1, names


def pipeline(filename, out, first_year, last_year, compressor=None):
    """Returns (the shell pipeline, the kept column names, the compressor, the member's stored size)."""
    read, gzipped, stored = reader(filename)
    columns, date, names = columns_of(filename)
    compressor = compressor or ("pigz" if shutil.which("pigz") else "gzip")
    # The awk program also prints the rows it read and kept (header excluded) on stderr at the end.
    program = (
        "NR == 1 {{ print; next }} {{ seen++; y = substr(${d}, 1, 4) }} "
        'y >= "{a}" && y <= "{b}" {{ print; kept++ }} '
        'END {{ printf "rows %d kept %d\\n", seen, kept > "/dev/stderr" }}'
    ).format(d=date, a=first_year, b=last_year)
    steps = [read]
    if gzipped:
        steps.append("{} -dc".format(compressor))
    steps += [
        "LC_ALL=C cut -f{}".format(",".join(str(c) for c in columns)),
        "LC_ALL=C awk -F'\\t' {}".format(shlex.quote(program)),
        "{} -1".format(compressor),
    ]
    return " | ".join(steps) + " > {}".format(shlex.quote(out + ".partial")), names, compressor, stored


def main(arguments=None):
    parser = argparse.ArgumentParser(
        description="A slim copy of an EBD observations file: the builder's columns and years"
    )
    parser.add_argument("file", help="an EBD archive (.tar, .tar.gz, .zip) or observations file (.txt, .txt.gz)")
    parser.add_argument("--out", required=True, help="the .txt.gz to write (keep the _relMon-YYYY in its name)")
    parser.add_argument("--first-year", type=int, default=2016)
    parser.add_argument("--last-year", type=int, default=2025)
    parser.add_argument("--compressor", choices=["pigz", "gzip"], help="default: pigz if installed, else gzip")
    parser.add_argument("--report", help="a JSON file for the counts, sizes and time")
    args = parser.parse_args(arguments)
    if not args.out.endswith(".txt.gz"):
        raise SystemExit("--out must end in .txt.gz (the builder opens it by its name)")
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    command, names, compressor, stored = pipeline(args.file, args.out, args.first_year, args.last_year, args.compressor)
    print("columns kept ({}): {}".format(len(names), ", ".join(names)), flush=True)
    print(command, flush=True)
    started = time.time()
    done = subprocess.run(["bash", "-c", "set -o pipefail; " + command], stderr=subprocess.PIPE, text=True)
    seconds = time.time() - started
    sys.stderr.write(done.stderr)
    if done.returncode != 0:
        raise SystemExit("the pipeline failed (exit {}); {}.partial left as it is".format(done.returncode, args.out))
    counts = [line for line in done.stderr.splitlines() if line.startswith("rows ")]
    rows, kept = (int(counts[-1].split()[1]), int(counts[-1].split()[3])) if counts else (None, None)
    os.replace(args.out + ".partial", args.out)
    report = {
        "input": os.path.abspath(args.file),
        "input_bytes": os.path.getsize(args.file),
        "member_bytes": stored,
        "out": args.out,
        "out_bytes": os.path.getsize(args.out),
        "rows_read": rows,
        "rows_kept": kept,
        "columns": names,
        "first_year": args.first_year,
        "last_year": args.last_year,
        "compressor": compressor,
        "seconds": round(seconds, 1),
        "command": command,
    }
    print(
        "{}: {:,} rows read, {:,} kept, {:.2f} GB -> {:.2f} GB in {:.0f} s".format(
            os.path.basename(args.out), rows or 0, kept or 0, stored / 1e9, report["out_bytes"] / 1e9, seconds
        )
    )
    if args.report:
        with open(args.report, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=1)
            f.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
