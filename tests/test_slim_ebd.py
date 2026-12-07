"""Tests for pipeline/slim_ebd.py on a tiny fake EBD (the real header, with test_build_hub_tables_real_ebd.py's Hawaii).

The slim copy keeps the table builder's columns in their order, the header, and only the rows of the years asked. The
builder reads the same rows from it as from the original over those years, from a .tar holding a .txt.gz observations
member and the sampling file (as the real downloads are) and from a .zip. A build from the slim copy writes the same table
files as a build from the original.
"""

import filecmp
import gzip
import json
import os
import shutil
import tarfile
import zipfile

import pytest

from pipeline import build_hub_tables as builder
from pipeline import slim_ebd
from tests.test_build_hub_tables_real_ebd import (
    CATALOG,
    HILO_PARK,
    KONA_MARSH,
    OBSERVATION_COLUMNS,
    species,
    write_hawaii,
)

pytestmark = pytest.mark.skipif(shutil.which("bash") is None or shutil.which("gzip") is None, reason="needs bash, gzip")


def more_years(checklist, silverbill):
    for date in ["2015-12-31", "2016-01-01", "2025-12-31", "2026-01-01", "1999-05-05"]:
        checklist(KONA_MARSH, date, [silverbill, species("species", "Old Bird " + date[:4])])
        checklist(HILO_PARK, date, [silverbill])


@pytest.fixture(scope="module")
def download(tmp_path_factory):
    folder = str(tmp_path_factory.mktemp("slim"))
    sampling, observations = write_hawaii(folder, extra=more_years)
    with open(observations, "rb") as f, gzip.open(observations + ".gz", "wb") as g:
        shutil.copyfileobj(f, g)
    archive = os.path.join(folder, "ebd_US-HI_smp_relOct-2026.tar")
    with tarfile.open(archive, "w") as t:  # as the real US and CA downloads: a .txt.gz inside
        t.add(observations + ".gz", os.path.basename(observations) + ".gz")
        t.add(sampling, os.path.basename(sampling))
    archive_zip = os.path.join(folder, "ebd_US-HI_smp_relOct-2026.zip")
    with zipfile.ZipFile(archive_zip, "w") as z:  # as the Saint-Pierre download: plain .txt inside
        z.write(observations, os.path.basename(observations))
        z.write(sampling, os.path.basename(sampling))
    catalog = os.path.join(folder, "catalog.json")
    with open(catalog, "w") as f:
        json.dump(CATALOG, f)
    return {
        "folder": folder,
        "sampling": sampling,
        "observations": observations,
        "tar": archive,
        "zip": archive_zip,
        "catalog": catalog,
    }


def slim(download, source, name):
    out = os.path.join(download["folder"], name)
    report = out + ".json"
    slim_ebd.main(
        [
            source,
            "--out",
            out,
            "--first-year",
            "2016",
            "--last-year",
            "2025",
            "--compressor",
            "gzip",
            "--report",
            report,
        ]
    )
    with open(report) as f:
        return out, json.load(f)


def test_the_slim_copy_keeps_the_builders_columns_and_years(download):
    out, report = slim(download, download["tar"], "ebd_HI_2016_2025_slim_relOct-2026.txt.gz")
    with gzip.open(out, "rt", encoding="utf-8", newline="") as f:
        lines = f.read().split("\n")
    header = lines[0].split("\t")
    assert header == [name for name in OBSERVATION_COLUMNS if name in builder.NEEDED_COLUMNS]
    assert report["columns"] == header and not os.path.exists(out + ".partial")
    years = [line.split("\t")[header.index("OBSERVATION DATE")][:4] for line in lines[1:] if line]
    assert set(years) <= {str(year) for year in range(2016, 2026)} and "2016" in years and "2025" in years
    assert report["rows_read"] == report["rows_kept"] + 3 * 3  # 1999, 2015 and 2026: 2 rows at Kona and 1 at Hilo each
    assert report["rows_kept"] == len(years)


@pytest.mark.parametrize("source", ["tar", "zip"])
def test_the_builder_reads_the_same_rows(download, source):
    out, _ = slim(download, download[source], "ebd_HI_{}_slim_relOct-2026.txt.gz".format(source))
    original = [
        row
        for row in builder.ebd_rows([download["observations"]], "observations", builder.OBSERVATIONS_REQUIRED)
        if "2016" <= row["OBSERVATION DATE"][:4] <= "2025"
    ]
    assert list(builder.ebd_rows([out], "observations", builder.OBSERVATIONS_REQUIRED)) == original


def test_a_build_from_the_slim_copy_writes_the_same_tables(download):
    out, _ = slim(download, download["tar"], "ebd_HI_build_slim_relOct-2026.txt.gz")
    models = {}
    for label, observations in [("original", download["tar"]), ("slim", out)]:
        models[label] = os.path.join(download["folder"], "model_" + label)
        builder.build(
            [download["sampling"]],
            [observations],
            models[label],
            2016,
            2025,
            catalog=download["catalog"],
            log=lambda message: None,
        )
    compared = 0
    for root, _, files in os.walk(models["original"]):
        for name in files:
            if name == "timing.json":
                continue  # seconds and row counts (the slim copy has fewer rows)
            mine = os.path.join(root, name)
            other = os.path.join(models["slim"], os.path.relpath(mine, models["original"]))
            if name == "build_settings.json":  # the file names differ, and not_on_aba_checklist may
                continue
            assert filecmp.cmp(mine, other, shallow=False), os.path.relpath(mine, models["original"])
            compared += 1
    assert compared >= 10
