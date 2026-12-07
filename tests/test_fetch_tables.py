"""Tests for pipeline/fetch_tables.py on a toy folder.

Parts made the way the release's were (an xz tar of the folder, split, a SHA-256 per part) join and unpack into a folder
identical to the original, modification times included. A damaged or missing part stops before anything is unpacked, and
a part cut short by an interrupted download is deleted before downloading again.
"""

import hashlib
import io
import os
import tarfile

import pytest

from pipeline.fetch_tables import PartsError, checked_parts, drop_damaged_parts, main, unpack


def toy_parts(tmp_path, name="aba_toy", part_bytes=700):
    folder = tmp_path / "original" / name
    (folder / "hubs" / "ca-toy").mkdir(parents=True)
    files = {
        "hubs.json": b'{"hubs": 1}',
        "hubs/ca-toy/detection_probabilities.npy": os.urandom(3000),
        "hubs/ca-toy/hotspots.csv": b"name,lat,lon\nToy Pond,1,2\n",
    }
    for relative, content in files.items():
        (folder / relative).write_bytes(content)
        os.utime(folder / relative, (1_700_000_000, 1_700_000_000))
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:xz") as archive:
        archive.add(str(folder), arcname=name)
    data = buffer.getvalue()
    parts = tmp_path / "parts"
    parts.mkdir()
    lines = []
    for number, start in enumerate(range(0, len(data), part_bytes)):
        part = "{}.tar.xz.part-a{}".format(name, "abcdefghijklmnopqrstuvwxyz"[number])
        (parts / part).write_bytes(data[start : start + part_bytes])
        lines.append("{}  {}".format(hashlib.sha256(data[start : start + part_bytes]).hexdigest(), part))
    (parts / (name + ".sha256")).write_text("\n".join(lines) + "\n")
    assert len(lines) > 1
    return folder, parts, files


def test_the_parts_join_and_unpack_into_the_same_folder(tmp_path):
    folder, parts, files = toy_parts(tmp_path)
    paths = checked_parts(str(parts), "aba_toy")
    target = unpack(paths, "aba_toy", str(tmp_path / "continental"))
    for relative, content in files.items():
        unpacked = os.path.join(target, relative)
        assert open(unpacked, "rb").read() == content
        assert int(os.stat(unpacked).st_mtime) == 1_700_000_000  # the saved packages check their tables' times
    assert main(["aba_2016_2025", "--parts", str(parts), "--no-tool-check"]) == 1  # not in these parts: stops


def test_a_damaged_or_missing_part_stops_before_unpacking(tmp_path):
    folder, parts, files = toy_parts(tmp_path)
    second = sorted(p for p in os.listdir(parts) if ".part-" in p)[1]
    damaged = bytearray((parts / second).read_bytes())
    damaged[0] ^= 1
    (parts / second).write_bytes(bytes(damaged))
    with pytest.raises(PartsError, match="SHA-256"):
        checked_parts(str(parts), "aba_toy")
    os.remove(parts / second)
    with pytest.raises(PartsError, match="missing"):
        checked_parts(str(parts), "aba_toy")
    assert not (tmp_path / "continental").exists()


def test_a_part_cut_short_is_deleted_before_downloading_again(tmp_path):
    folder, parts, files = toy_parts(tmp_path)
    names = sorted(p for p in os.listdir(parts) if ".part-" in p)
    (parts / names[0]).write_bytes((parts / names[0]).read_bytes()[:100])
    assert drop_damaged_parts(str(parts), "aba_toy") == [names[0]]
    assert sorted(p for p in os.listdir(parts) if ".part-" in p) == names[1:]
    assert drop_damaged_parts(str(parts), "aba_toy") == []  # the good parts are kept


def test_a_side_asset_unpacks_only_package_files_into_its_folder(tmp_path):
    # a package set built after the release (fetch_tables.EXTRAS), made the way the folders' parts are
    from pipeline.fetch_tables import unpack_extra

    folder, parts, files = toy_parts(tmp_path)
    target = unpack(checked_parts(str(parts), "aba_toy"), "aba_toy", str(tmp_path / "continental"))
    for name, members in [
        ("good", {"aba_toy/model_car_x.json": b"{}", "aba_toy/hubs/ca-toy/packages_car_x.npz": b"npz"}),
        ("bad", {"aba_toy/hubs/ca-toy/hotspots.csv": b"replaced"}),
    ]:
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:xz") as archive:
            for member, content in members.items():
                info = tarfile.TarInfo(member)
                info.size = len(content)
                archive.addfile(info, io.BytesIO(content))
        (parts / (name + ".tar.xz.part-aa")).write_bytes(buffer.getvalue())
        (parts / (name + ".sha256")).write_text(
            "{}  {}\n".format(hashlib.sha256(buffer.getvalue()).hexdigest(), name + ".tar.xz.part-aa")
        )
    unpack_extra(checked_parts(str(parts), "good"), "aba_toy", str(tmp_path / "continental"))
    assert open(os.path.join(target, "hubs", "ca-toy", "packages_car_x.npz"), "rb").read() == b"npz"
    with pytest.raises(PartsError, match="not a package file"):
        unpack_extra(checked_parts(str(parts), "bad"), "aba_toy", str(tmp_path / "continental"))
    assert (
        open(os.path.join(target, "hubs", "ca-toy", "hotspots.csv"), "rb").read() == files["hubs/ca-toy/hotspots.csv"]
    )
