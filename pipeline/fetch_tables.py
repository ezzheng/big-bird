"""Fetches the continental tables from the project team's private GitHub release (team members only).

The three folders of data/continental/ are published as release assets: each an xz-compressed tar split into parts
under 1.9 GiB (GitHub's limit per file is 2 GiB), with a <folder>.sha256 listing every part's SHA-256. This downloads
a folder's parts (with the GitHub CLI, gh, if it is installed and logged in), checks each part against its hash, joins
and unpacks them into data/continental/, and checks that the planner runs on them: the season command on the demo
files, which uses the saved packages and takes seconds rather than the 30 minutes of building them.

The tables are derived from the eBird Basic Dataset and shared only within the team under eBird's terms; anyone else
builds them with pipeline/build_hub_tables.py (README.md, Data).

Usage:
    python -m pipeline.fetch_tables                     all three folders, downloaded into data/share_github/
    python -m pipeline.fetch_tables aba_2016_2025       only the folder the planner and website use
    python -m pipeline.fetch_tables --parts DIR         parts already downloaded into DIR from the release page
"""

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import time

FOLDERS = ["aba_2016_2025", "aba_2016_2024", "aba_2025"]  # the planner's first; the experiments need the other two
TAG = "tables-c59-2026-12"
# Package sets built after a folder was released, unpacked into it. Each is an xz tar of <folder>/model_<key>.json and
# <folder>/hubs/*/packages_<key>.npz and .json, split and hashed like the folders. aba_2016_2025's is the website's year
# plan with the selection discount (key car_be5a47a1039a). Without it the site builds that set on its first year plan
# with trips, which takes 30-45 minutes, past the plan's 180 s limit, so that plan is dropped.
EXTRAS = {"aba_2016_2025": ["aba_2016_2025-packages-car_be5a47a1039a"]}
REPOSITORY = "ezzheng/bigbird"
CHUNK = 16 * 1024 * 1024


class PartsError(Exception):
    pass


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def listed_parts(parts_folder, name):
    """The parts <name>.sha256 lists, sorted: [(part file name, its SHA-256)]."""
    listing = os.path.join(parts_folder, name + ".sha256")
    if not os.path.exists(listing):
        raise PartsError("no {} in {}".format(name + ".sha256", parts_folder))
    expected = []
    with open(listing) as f:
        for line in f:
            if line.strip():
                digest, part = line.split()
                expected.append((part.lstrip("*"), digest))
    if not expected:
        raise PartsError("{} lists no parts".format(listing))
    return sorted(expected)


def drop_damaged_parts(parts_folder, name):
    """Deletes the parts that do not match their SHA-256 and returns their names.

    An interrupted download leaves a part cut short, which a download that skips existing parts would keep.
    """
    dropped = []
    for part, digest in listed_parts(parts_folder, name):
        path = os.path.join(parts_folder, part)
        if os.path.exists(path) and sha256_of(path) != digest:
            os.remove(path)
            dropped.append(part)
    return dropped


def checked_parts(parts_folder, name):
    """The paths of a folder's parts in order, each checked against <name>.sha256.

    Raises:
        PartsError: a part is missing or does not match.
    """
    listing = os.path.join(parts_folder, name + ".sha256")
    paths = []
    for part, digest in listed_parts(parts_folder, name):
        path = os.path.join(parts_folder, part)
        if not os.path.exists(path):
            raise PartsError("missing part {}".format(path))
        if sha256_of(path) != digest:
            raise PartsError(
                "{} does not match its SHA-256 in {}: delete it and download it again (without --parts, "
                "a run deletes and downloads it again by itself)".format(path, listing)
            )
        paths.append(path)
    return paths


class Joined:
    """Reads the parts one after another as one file, the archive they were split from."""

    def __init__(self, paths):
        self.paths, self.current = list(paths), None

    def read(self, size=-1):
        out = b""
        while size < 0 or len(out) < size:
            if self.current is None:
                if not self.paths:
                    break
                self.current = open(self.paths.pop(0), "rb")
            block = self.current.read(-1 if size < 0 else size - len(out))
            if not block:
                self.current.close()
                self.current = None
                continue
            out += block
        return out

    def close(self):
        if self.current is not None:
            self.current.close()


def unpack(paths, name, destination):
    """Joins and unpacks a folder's checked parts into destination/<name>/.

    Files keep their modification times: the saved packages record their tables' sizes and times and are rebuilt if
    those differ.
    """
    os.makedirs(destination, exist_ok=True)
    target = os.path.join(destination, name)
    if os.path.exists(target):
        raise PartsError("{} exists already: move it away first".format(target))
    joined = Joined(paths)
    try:
        with tarfile.open(fileobj=joined, mode="r|xz") as archive:
            for member in archive:
                if not (member.name == name or member.name.startswith(name + "/")):
                    raise PartsError("{} holds {}, outside {}/".format(paths[0], member.name, name))
                archive.extract(member, destination, filter="data")
    finally:
        joined.close()
    return target


def unpack_extra(paths, folder, destination):
    """Unpacks an EXTRAS asset into its folder, already unpacked; it may hold only that folder's package files."""
    if not os.path.isdir(os.path.join(destination, folder)):
        raise PartsError("{} is not unpacked in {}".format(folder, destination))
    joined = Joined(paths)
    try:
        with tarfile.open(fileobj=joined, mode="r|xz") as archive:
            for member in archive:
                base = os.path.basename(member.name)
                if (
                    not member.name.startswith(folder + "/")
                    or not member.isfile()
                    or not (base.startswith("packages_") or base.startswith("model_"))
                ):
                    raise PartsError("{} holds {}, not a package file of {}/".format(paths[0], member.name, folder))
                archive.extract(member, destination, filter="data")
    finally:
        joined.close()


def download(name, parts_folder, tag, repository):
    page = "https://github.com/{}/releases/tag/{}".format(repository, tag)
    if shutil.which("gh") is None:
        raise PartsError(
            "the GitHub CLI (gh) is not installed. Download {0}.sha256 and every {0}.tar.xz.part-* from {1} "
            "into {2}, then run this again with --parts {2}".format(name, page, parts_folder)
        )
    os.makedirs(parts_folder, exist_ok=True)
    failed = PartsError(
        "gh could not download the parts (logged in? `gh auth login`); or download them from {} into {} and "
        "run this again with --parts {}".format(page, parts_folder, parts_folder)
    )
    common = ["gh", "release", "download", tag, "--repo", repository, "--dir", parts_folder]
    if subprocess.run(common + ["--clobber", "--pattern", name + ".sha256"]).returncode != 0:
        raise failed
    for part in drop_damaged_parts(parts_folder, name):
        print("  {} was incomplete or damaged: downloading it again".format(part), flush=True)
    if subprocess.run(common + ["--skip-existing", "--pattern", name + ".tar.xz.part-*"]).returncode != 0:
        raise failed


def tool_runs(model_folder):
    """Runs the season command on the demo files from the repository root: (succeeded, seconds, output tail)."""
    started = time.time()
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "bigbird.continental.recommend",
            "season",
            "--model",
            model_folder,
            "--profile",
            os.path.join("bigbird", "continental", "demo", "profile.json"),
            "--situation",
            os.path.join("bigbird", "continental", "demo", "situation.json"),
        ],
        capture_output=True,
        text=True,
    )
    return result.returncode == 0, time.time() - started, (result.stdout + result.stderr)[-600:]


def main(arguments=None):
    parser = argparse.ArgumentParser(description="Fetch the continental tables from the GitHub release")
    parser.add_argument("folders", nargs="*", help="which folders (default: all three: {})".format(", ".join(FOLDERS)))
    parser.add_argument("--parts", help="a folder holding parts already downloaded (no download)")
    parser.add_argument("--download-to", default=os.path.join("data", "share_github"))
    parser.add_argument("--destination", default=os.path.join("data", "continental"))
    parser.add_argument("--tag", default=TAG)
    parser.add_argument("--repository", default=REPOSITORY)
    parser.add_argument("--no-tool-check", action="store_true")
    args = parser.parse_args(arguments)
    args.folders = args.folders or FOLDERS
    unknown = [name for name in args.folders if name not in FOLDERS]
    if unknown:
        parser.error("unknown folder {}: the release holds {}".format(", ".join(unknown), ", ".join(FOLDERS)))
    parts_folder = args.parts or args.download_to
    try:
        for name in args.folders:
            if args.parts is None:
                print("downloading", name, "into", parts_folder, flush=True)
                download(name, parts_folder, args.tag, args.repository)
            paths = checked_parts(parts_folder, name)
            print(
                "{}: {} parts, every SHA-256 matches; unpacking into {}".format(name, len(paths), args.destination),
                flush=True,
            )
            unpack(paths, name, args.destination)
            for extra in EXTRAS.get(name, []):
                if args.parts is None:
                    print("downloading", extra, "into", parts_folder, flush=True)
                    download(extra, parts_folder, args.tag, args.repository)
                elif not os.path.exists(os.path.join(parts_folder, extra + ".sha256")):
                    print(
                        "no {} in {}: the website will build those packages on its first year plan with trips (30-45 "
                        "minutes)".format(extra, parts_folder),
                        flush=True,
                    )
                    continue
                unpack_extra(checked_parts(parts_folder, extra), name, args.destination)
                print("{}: unpacked into {}".format(extra, os.path.join(args.destination, name)), flush=True)
        if "aba_2016_2025" in args.folders and not args.no_tool_check:
            ok, seconds, tail = tool_runs(os.path.join(args.destination, "aba_2016_2025"))
            print(
                ("the tool runs: the demo's season plan in {:.0f} s" if ok else "the tool FAILED ({:.0f} s):").format(
                    seconds
                )
            )
            if not ok:
                print(tail)
                return 1
    except PartsError as error:
        print("stopped:", error)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
