"""pipeline/build_hub_tables.py on files laid out like the real EBD.

tests/test_build_hub_tables.py uses a made-up header; these use the header of the real Hawaii download (October 2026
release): 55 observation and 33 sampling columns, a tab after the last column, the species in COMMON NAME on "form" and
"issf" rows, exotic codes N, X and P, and the release in the file name. They check the fast reader against
csv.DictReader, which rows count, that one species under two forms on a checklist is one detection, coverage.json,
timing.json and build_settings.json, refusing to mix releases, ABA name matching, and that the made-up header still builds.
"""

import csv
import glob
import gzip
import json
import os
import shutil
import tarfile
import zipfile

import pytest

from bigbird.continental.model import hub_folder
from bigbird.inputs import load_tables, read_json
from pipeline import build_hub_tables as builder

OBSERVATION_COLUMNS = [
    "GLOBAL UNIQUE IDENTIFIER",
    "LAST EDITED DATE",
    "TAXONOMIC ORDER",
    "CATEGORY",
    "TAXON CONCEPT ID",
    "COMMON NAME",
    "SCIENTIFIC NAME",
    "SUBSPECIES COMMON NAME",
    "SUBSPECIES SCIENTIFIC NAME",
    "EXOTIC CODE",
    "OBSERVATION COUNT",
    "BREEDING CODE",
    "BREEDING CATEGORY",
    "BEHAVIOR CODE",
    "AGE/SEX",
    "COUNTRY",
    "COUNTRY CODE",
    "STATE",
    "STATE CODE",
    "COUNTY",
    "COUNTY CODE",
    "IBA CODE",
    "BCR CODE",
    "USFWS CODE",
    "ATLAS BLOCK",
    "LOCALITY",
    "LOCALITY ID",
    "LOCALITY TYPE",
    "LATITUDE",
    "LONGITUDE",
    "OBSERVATION DATE",
    "TIME OBSERVATIONS STARTED",
    "OBSERVER ID",
    "OBSERVER ORCID ID",
    "SAMPLING EVENT IDENTIFIER",
    "OBSERVATION TYPE",
    "PROTOCOL NAME",
    "PROTOCOL CODE",
    "PROJECT NAMES",
    "PROJECT IDENTIFIERS",
    "DURATION MINUTES",
    "EFFORT DISTANCE KM",
    "EFFORT AREA HA",
    "NUMBER OBSERVERS",
    "ALL SPECIES REPORTED",
    "GROUP IDENTIFIER",
    "HAS MEDIA",
    "APPROVED",
    "REVIEWED",
    "REASON",
    "CHECKLIST COMMENTS",
    "SPECIES COMMENTS",
]
SAMPLING_COLUMNS = [
    "LAST EDITED DATE",
    "COUNTRY",
    "COUNTRY CODE",
    "STATE",
    "STATE CODE",
    "COUNTY",
    "COUNTY CODE",
    "IBA CODE",
    "BCR CODE",
    "USFWS CODE",
    "ATLAS BLOCK",
    "LOCALITY",
    "LOCALITY ID",
    "LOCALITY TYPE",
    "LATITUDE",
    "LONGITUDE",
    "OBSERVATION DATE",
    "TIME OBSERVATIONS STARTED",
    "OBSERVER ID",
    "OBSERVER ORCID ID",
    "SAMPLING EVENT IDENTIFIER",
    "OBSERVATION TYPE",
    "PROTOCOL NAME",
    "PROTOCOL CODE",
    "PROJECT NAMES",
    "PROJECT IDENTIFIERS",
    "DURATION MINUTES",
    "EFFORT DISTANCE KM",
    "EFFORT AREA HA",
    "NUMBER OBSERVERS",
    "ALL SPECIES REPORTED",
    "GROUP IDENTIFIER",
    "CHECKLIST COMMENTS",
]

SAMPLING_NAME = "ebd_US-HI_201601_202512_smp_relOct-2026_sampling.txt"
OBSERVATIONS_NAME = "ebd_US-HI_201601_202512_smp_relOct-2026.txt"

CATALOG = {
    "radius_km": 100,
    "hubs": [
        {"id": "kona", "name": "Kona", "latitude": 19.64, "longitude": -155.99, "airport": "KOA", "region": "US-HI"},
        {"id": "hilo", "name": "Hilo", "latitude": 19.72, "longitude": -155.08, "airport": "ITO", "region": "US-HI"},
        {"id": "oahu", "name": "Oahu", "latitude": 21.31, "longitude": -157.86, "airport": "HNL", "region": "US-HI"},
    ],
}

# (locality id, name, latitude, longitude)
KONA_MARSH = ("L1", "Kona Marsh", 19.60, -155.95)
HILO_PARK = ("L2", "Hilo Park", 19.70, -155.09)
FAR_AWAY = ("L3", "Far Away Pond", 10.0, 10.0)

BASE = {
    "LAST EDITED DATE": "2025-10-29 10:28:49.665394",
    "COUNTRY": "United States",
    "COUNTRY CODE": "US",
    "STATE": "Hawaii",
    "STATE CODE": "US-HI",
    "COUNTY": "Hawaii",
    "COUNTY CODE": "US-HI-001",
    "LOCALITY TYPE": "H",
    "TIME OBSERVATIONS STARTED": "07:00:00",
    "OBSERVER ID": "obsr1",
    "OBSERVATION TYPE": "Traveling",
    "PROTOCOL NAME": "Traveling",
    "PROTOCOL CODE": "P22",
    "DURATION MINUTES": "60",
    "EFFORT DISTANCE KM": "2.0",
    "NUMBER OBSERVERS": "1",
    "ALL SPECIES REPORTED": "1",
    "GROUP IDENTIFIER": "",
    "CHECKLIST COMMENTS": 'He said "hi" and left',
}


def species(category, common, exotic="", reviewed="0", sub=("", "")):
    return {
        "CATEGORY": category,
        "COMMON NAME": common,
        "SCIENTIFIC NAME": common + " scientificus",
        "SUBSPECIES COMMON NAME": sub[0],
        "SUBSPECIES SCIENTIFIC NAME": sub[1],
        "EXOTIC CODE": exotic,
        "APPROVED": "1",
        "REVIEWED": reviewed,
        "OBSERVATION COUNT": "1",
        "TAXONOMIC ORDER": "1",
        "TAXON CONCEPT ID": "avibase-" + common.replace(" ", "")[:8],
    }


def write_lines(path, columns, rows):
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write("\t".join(columns) + "\t\n")  # the real files end each line with a tab
        for row in rows:
            f.write("\t".join(row.get(column, "") for column in columns) + "\t\n")


def write_hawaii(folder, sampling_name=SAMPLING_NAME, observations_name=OBSERVATIONS_NAME, extra=None):
    sampling, observations = [], []
    number = [0]

    def checklist(place, date, found, **settings):
        number[0] += 1
        locality, name, latitude, longitude = place
        row = dict(
            BASE,
            **{
                "LOCALITY": name,
                "LOCALITY ID": locality,
                "LATITUDE": str(latitude),
                "LONGITUDE": str(longitude),
                "OBSERVATION DATE": date,
                "SAMPLING EVENT IDENTIFIER": "S{}".format(number[0]),
            },
        )
        row.update(settings)
        sampling.append(row)
        for kind in found:
            observations.append(dict(row, **kind))

    silverbill = species("species", "African Silverbill", exotic="N")
    for day in range(1, 29):  # four weeks of January 2024, one checklist a day at each place
        date = "2024-01-{:02d}".format(day)
        found = [silverbill]
        if day % 2 == 0:  # the coot: only ever reported as two forms on one checklist
            found += [
                species(
                    "form", "Hawaiian Coot", sub=("Hawaiian Coot (White-shielded)", "Fulica alai (White-shielded)")
                ),
                species("form", "Hawaiian Coot", sub=("Hawaiian Coot (Red-shielded)", "Fulica alai (Red-shielded)")),
            ]
        if day <= 3:
            found.append(species("species", "Vagrant Owl", reviewed="1"))  # flagged by eBird's filters: rare
        if day == 5:
            found.append(species("issf", "Night Heron", sub=("Night Heron (American)", "Nycticorax hoactli")))
        found += [
            species("species", "Escaped Parrot", exotic="X"),
            species("species", "Provisional Duck", exotic="P"),
            species("spuh", "Duck sp."),
            species("hybrid", "Mallard x Duck"),
        ]
        checklist(KONA_MARSH, date, found)
        checklist(HILO_PARK, date, [silverbill])
        checklist(FAR_AWAY, date, [silverbill])
    if extra is not None:
        extra(checklist, silverbill)
    # checklists that must not count: incomplete, incidental, too long, personal location
    checklist(KONA_MARSH, "2024-01-02", [species("species", "Ghost")], **{"ALL SPECIES REPORTED": "0"})
    checklist(
        KONA_MARSH,
        "2024-01-02",
        [species("species", "Ghost")],
        **{"PROTOCOL NAME": "Incidental", "PROTOCOL CODE": "P20"},
    )
    checklist(KONA_MARSH, "2024-01-02", [species("species", "Ghost")], **{"DURATION MINUTES": "400"})
    checklist(KONA_MARSH, "2024-01-02", [species("species", "Ghost")], **{"LOCALITY TYPE": "P"})
    sampling_path = os.path.join(folder, sampling_name)
    observations_path = os.path.join(folder, observations_name)
    write_lines(sampling_path, SAMPLING_COLUMNS, sampling)
    write_lines(observations_path, OBSERVATION_COLUMNS, observations)
    return sampling_path, observations_path


@pytest.fixture(scope="module")
def hawaii(tmp_path_factory):
    folder = str(tmp_path_factory.mktemp("hawaii"))
    catalog = os.path.join(folder, "catalog.json")
    with open(catalog, "w") as f:
        json.dump(CATALOG, f)
    sampling, observations = write_hawaii(folder)
    out = os.path.join(folder, "model")
    messages = []
    builder.build(
        [sampling],
        [observations],
        out,
        2024,
        2024,
        catalog=catalog,
        design="popular",
        min_checklists=20,
        max_hotspots=10,
        log=messages.append,
    )
    return {
        "folder": folder,
        "catalog": catalog,
        "sampling": sampling,
        "observations": observations,
        "out": out,
        "messages": messages,
    }


def test_fast_reader_matches_dictreader(hawaii, tmp_path):
    path = str(tmp_path / OBSERVATIONS_NAME)
    shutil.copy(hawaii["observations"], path)
    with open(path, "a", encoding="utf-8", newline="") as f:  # a short row, and a quote mark in a name
        f.write("urn\t2025-01-01\t1\tspecies\n")
        f.write("\n")  # a blank line
    needed = sorted(builder.NEEDED_COLUMNS)
    fast = list(builder.ebd_rows([path], "observations", builder.OBSERVATIONS_REQUIRED))
    with open(path, encoding="utf-8", newline="") as f:
        slow = [row for row in csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE) if any(row.values())]
    assert len(fast) == len(slow)
    for a, b in zip(fast, slow):
        for column in needed:
            if column in a:
                assert a[column] == (b[column] or "")


def test_a_missing_column_is_named(hawaii, tmp_path):
    columns = [c for c in SAMPLING_COLUMNS if c != "ALL SPECIES REPORTED"]
    path = str(tmp_path / "ebd_sampling.txt")
    write_lines(path, columns, [])
    with pytest.raises(ValueError, match="ALL SPECIES REPORTED"):
        list(builder.ebd_rows([path], "sampling pass 1", builder.SAMPLING_REQUIRED))
    no_protocol = [c for c in SAMPLING_COLUMNS if not c.startswith("PROTOCOL")]
    write_lines(path, no_protocol, [])
    with pytest.raises(ValueError, match="PROTOCOL CODE or PROTOCOL TYPE or PROTOCOL NAME"):
        list(builder.ebd_rows([path], "sampling pass 1", builder.SAMPLING_REQUIRED))


def codes_files(folder):
    """what a real EBD archive holds besides the data: the codes files come first alphabetically"""
    names = {}
    for name in ["BCRCodes.txt", "IBACodes.txt", "Protocols.txt", "terms_of_use.txt"]:
        names[name] = os.path.join(folder, name)
        with open(names[name], "w") as f:
            f.write("code\tname\nA\tB\n")
    return names


def test_zip_and_tar_pick_the_data_file(hawaii, tmp_path):
    folder = str(tmp_path)
    others = codes_files(folder)
    plain = list(builder.ebd_rows([hawaii["observations"]], "observations", builder.OBSERVATIONS_REQUIRED))
    plain_sampling = list(builder.ebd_rows([hawaii["sampling"]], "sampling pass 1", builder.SAMPLING_REQUIRED))
    archive_zip = os.path.join(folder, "ebd_US-HI_201601_202512_smp_relOct-2026.zip")
    with zipfile.ZipFile(archive_zip, "w") as z:
        for path in list(others.values()) + [hawaii["observations"]]:
            z.write(path, os.path.basename(path))
    assert list(builder.ebd_rows([archive_zip], "observations", builder.OBSERVATIONS_REQUIRED)) == plain
    for suffix, mode in [(".tar", "w"), (".tar.gz", "w:gz")]:  # one archive with both data files
        archive = os.path.join(folder, "both" + suffix)
        with tarfile.open(archive, mode) as t:
            for path in list(others.values()) + [hawaii["sampling"], hawaii["observations"]]:
                t.add(path, os.path.basename(path))
        assert list(builder.ebd_rows([archive], "observations", builder.OBSERVATIONS_REQUIRED)) == plain
        assert list(builder.ebd_rows([archive], "sampling pass 1", builder.SAMPLING_REQUIRED)) == plain_sampling
    ambiguous = os.path.join(folder, "ambiguous.tar")
    with tarfile.open(ambiguous, "w") as t:
        for path in [hawaii["sampling"], hawaii["observations"]]:
            t.add(path, os.path.basename(path))
    with pytest.raises(ValueError, match="expected one"):
        builder.open_ebd(ambiguous)  # which of the two? (no role given)


def test_countable():
    row = {"CATEGORY": "species", "APPROVED": "1", "EXOTIC CODE": ""}
    assert builder.countable(row)
    assert builder.countable(dict(row, CATEGORY="issf")) and builder.countable(dict(row, CATEGORY="form"))
    assert builder.countable(dict(row, **{"EXOTIC CODE": "N"}))  # naturalized: counts
    assert not builder.countable(dict(row, **{"EXOTIC CODE": "X"}))  # escapee
    assert not builder.countable(dict(row, **{"EXOTIC CODE": "P"}))  # provisional
    assert not builder.countable(dict(row, APPROVED="0"))
    for category in ["spuh", "slash", "hybrid", "intergrade"]:
        assert not builder.countable(dict(row, CATEGORY=category))
    assert builder.countable(dict(row, CATEGORY="domestic", **{"COMMON NAME": "Rock Pigeon"}))
    assert not builder.countable(dict(row, CATEGORY="domestic", **{"COMMON NAME": "Domestic goose"}))


def test_red_junglefowl_counts_on_kauai_only():
    # eBird files Kauai's Red Junglefowl under "domestic" (exotic code N), and the ABA counts them (code 2) on Kauai only.
    # The same rows elsewhere (feral chickens in Hawaii or Florida), X or P codes anywhere, and other domestic birds stay out.
    row = {
        "CATEGORY": "domestic",
        "APPROVED": "1",
        "COMMON NAME": "Red Junglefowl",
        "STATE CODE": "US-HI",
        "COUNTY": "Kauai",
        "EXOTIC CODE": "N",
    }
    assert builder.countable(row)
    assert not builder.countable(dict(row, COUNTY="Honolulu"))
    assert not builder.countable(dict(row, **{"STATE CODE": "US-FL", "COUNTY": "Monroe"}))
    assert not builder.countable(
        dict(row, CATEGORY="species", **{"STATE CODE": "US-FL", "COUNTY": "Monroe", "EXOTIC CODE": "X"})
    )
    assert not builder.countable(dict(row, **{"EXOTIC CODE": "P"}))
    assert not builder.countable(dict(row, **{"COMMON NAME": "Domestic goose"}))
    assert builder.countable(dict(row, **{"COMMON NAME": "Rock Pigeon", "STATE CODE": "US-NY", "COUNTY": "Kings"}))


def test_the_real_layout_builds_with_the_right_species(hawaii):
    kona = load_tables(hub_folder(hawaii["out"], "kona"))
    names = kona.species_names()
    assert "African Silverbill" in names  # N: naturalized
    assert "Hawaiian Coot" in names  # only ever reported as forms
    assert "Night Heron" in names  # reported as a subspecies: the species
    assert "Escaped Parrot" not in names and "Provisional Duck" not in names
    assert not any(name in names for name in ["Duck sp.", "Mallard x Duck", "Ghost"])
    assert [h["name"] for h in kona.hotspots] == ["Kona Marsh"]  # the personal location is not a hotspot


def test_two_forms_on_one_checklist_are_one_detection(hawaii):
    kona = load_tables(hub_folder(hawaii["out"], "kona"))
    coot = kona.species_names().index("Hawaiian Coot")
    # Jan 8-14 is week 1; pooled weeks 0-2 hold 21 checklists, the coot is on the 10 even days of Jan 1-21.
    # One hotspot, so the hub's rate is the hotspot's own: (10 + 5 * 10/21) / (21 + 5) = 10/21.
    # Counting each form row would give 20 detections and 0.8.
    assert kona.probabilities[0, 1, coot] == pytest.approx(10 / 21)
    assert kona.probabilities.max() <= 1.0


def test_hubs_without_tables_have_a_reason(hawaii):
    assert not os.path.exists(hub_folder(hawaii["out"], "oahu"))
    assert os.path.exists(hub_folder(hawaii["out"], "kona")) and os.path.exists(hub_folder(hawaii["out"], "hilo"))
    coverage = read_json(os.path.join(hawaii["out"], "coverage.json"))
    assert "no usable checklist at any hotspot within" in coverage["hubs_without_tables"]["oahu"]
    assert set(coverage["hubs_without_tables"]) == {"oahu"}
    assert any("no tables for oahu" in message for message in hawaii["messages"])


def test_coverage_counts_what_the_hubs_leave_out(hawaii):
    coverage = read_json(os.path.join(hawaii["out"], "coverage.json"))
    assert coverage["hotspots_outside_hubs"] == 1 and coverage["usable_checklists_outside_hubs"] == 28
    assert coverage["largest_hotspots_outside_hubs"][0]["name"] == "Far Away Pond"
    assert coverage["usable_checklists_in_hubs"] == 56 and coverage["usable_checklists"] == 84
    kona = coverage["hubs"]["kona"]
    assert (kona["hotspots_with_checklists"], kona["hotspots_chosen"], kona["usable_checklists_at_chosen"]) == (
        1,
        1,
        28,
    )
    assert coverage["hubs"]["oahu"]["hotspots_with_checklists"] == 0


def test_a_hub_whose_hotspots_are_all_too_quiet(hawaii, tmp_path):
    out = str(tmp_path / "quiet")
    builder.build(
        [hawaii["sampling"]],
        [hawaii["observations"]],
        out,
        2024,
        2024,
        catalog=hawaii["catalog"],
        design="popular",
        min_checklists=500,
        log=lambda text: None,
    )
    coverage = read_json(os.path.join(out, "coverage.json"))
    assert "no hotspot has 500 usable checklists (the best has 28)" in coverage["hubs_without_tables"]["kona"]


def test_timing_and_settings_are_written(hawaii):
    timing = read_json(os.path.join(hawaii["out"], "timing.json"))
    lines = lambda path: sum(1 for _ in open(path, encoding="utf-8")) - 1
    assert timing["passes"]["sampling pass 1"]["rows"] == lines(hawaii["sampling"])
    assert timing["passes"]["sampling pass 2"]["rows"] == lines(hawaii["sampling"])
    assert timing["passes"]["observations"]["rows"] == lines(hawaii["observations"])
    assert set(timing["steps"]) == {
        "choose hotspots",
        "count, build and save tables",
        "alert model",
    }  # each hub saved when made
    assert timing["total_seconds"] >= 0 and timing["input_megabytes"]
    assert timing["peak_memory_mb"] is None or timing["peak_memory_mb"] > 0
    settings = read_json(os.path.join(hawaii["out"], "build_settings.json"))
    assert settings["releases"] == ["Oct-2026"]
    assert settings["countable_categories"] == ["species", "issf", "form"]
    assert settings["excluded_exotic_codes"] == ["X", "P"]
    assert set(settings["hubs_with_tables"]) == {"kona", "hilo"}


def test_mixed_releases_are_refused_unless_allowed(hawaii, tmp_path):
    other = str(tmp_path / OBSERVATIONS_NAME.replace("relOct-2026", "relNov-2026"))
    shutil.copy(hawaii["observations"], other)
    out = str(tmp_path / "mixed")
    with pytest.raises(ValueError, match="release"):
        builder.build(
            [hawaii["sampling"]],
            [other],
            out,
            2024,
            2024,
            catalog=hawaii["catalog"],
            design="popular",
            min_checklists=20,
            log=lambda text: None,
        )
    builder.build(
        [hawaii["sampling"]],
        [other],
        out,
        2024,
        2024,
        catalog=hawaii["catalog"],
        design="popular",
        min_checklists=20,
        log=lambda text: None,
        allow_mixed_releases=True,
    )
    assert read_json(os.path.join(out, "build_settings.json"))["releases"] == ["Nov-2026", "Oct-2026"]


def test_a_held_out_model_must_match_the_planning_models_release(hawaii, tmp_path):
    newer_sampling = str(tmp_path / SAMPLING_NAME.replace("relOct-2026", "relNov-2026"))
    newer_observations = str(tmp_path / OBSERVATIONS_NAME.replace("relOct-2026", "relNov-2026"))
    shutil.copy(hawaii["sampling"], newer_sampling)
    shutil.copy(hawaii["observations"], newer_observations)
    with pytest.raises(ValueError, match="planning model"):
        builder.build(
            [newer_sampling],
            [newer_observations],
            str(tmp_path / "world"),
            2024,
            2024,
            catalog=hawaii["catalog"],
            hotspots_from_folder=hawaii["out"],
            log=lambda text: None,
        )
    world = str(tmp_path / "same")
    builder.build(
        [hawaii["sampling"]],
        [hawaii["observations"]],
        world,
        2024,
        2024,
        catalog=hawaii["catalog"],
        hotspots_from_folder=hawaii["out"],
        log=lambda text: None,
    )
    assert os.path.exists(hub_folder(world, "kona"))


def test_names_match_after_normalizing():
    assert builder.normalize_name("Black-crowned Night-Heron") == builder.normalize_name("Black-crowned Night Heron")
    assert builder.normalize_name("Cooper\u2019s Hawk") == builder.normalize_name("Cooper's  hawk")
    codes = builder.AbaCodes({"Black-crowned Night-Heron": 1})
    assert codes.code_of("Black-crowned Night Heron") == 1 and codes.code_of("Black-crowned Night-Heron") == 1
    assert codes.code_of("Hawaiian Coot") is None
    assert builder.aba_code_of({"A": 3}, "A") == 3  # a plain dict still works


def test_aba_codes_reach_the_alert_model(hawaii, tmp_path):
    csv_path = str(tmp_path / "aba_codes.csv")
    with open(csv_path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["common_name", "code"])
        writer.writerows([["Vagrant-Owl", 2], ["Night-Heron", 1], ["Siberian Rubythroat", 4], ["Hawaiian Cot", 1]])
    out = str(tmp_path / "with_codes")
    builder.build(
        [hawaii["sampling"]],
        [hawaii["observations"]],
        out,
        2024,
        2024,
        catalog=hawaii["catalog"],
        design="popular",
        min_checklists=20,
        aba_codes_file=csv_path,
        log=lambda text: None,
    )
    rare = {entry["common_name"]: entry for entry in read_json(os.path.join(out, "alerts.json"))["rare_species"]}
    # the owl is rare at Kona, and "Vagrant-Owl" (ABA spelling) is found by its eBird name: code 2, so not alert-only
    assert rare["Vagrant Owl"]["aba_code"] == 2 and rare["Vagrant Owl"]["alert_only"] is False
    assert "Vagrant-Owl" not in rare  # and not listed a second time
    assert rare["Siberian Rubythroat"]["alert_only"] is True  # an ABA rarity never recorded: alert only
    check = read_json(os.path.join(out, "aba_code_check.json"))
    assert ["Vagrant-Owl", "Vagrant Owl"] in check["renamed"] and ["Night-Heron", "Night Heron"] in check["renamed"]
    assert ["Hawaiian Cot", "Hawaiian Coot"] in check["close"]
    assert check["absent"] == 1


def test_with_countable_only_a_species_with_no_aba_code_is_left_out(hawaii, tmp_path):
    csv_path = str(tmp_path / "aba_codes.csv")
    with open(csv_path, "w", newline="") as f:
        csv.writer(f).writerows([["common_name", "code"], ["Vagrant-Owl", 2], ["Night-Heron", 1]])
    plain, only = str(tmp_path / "plain"), str(tmp_path / "only")
    for out, flag in ((plain, False), (only, True)):
        builder.build(
            [hawaii["sampling"]],
            [hawaii["observations"]],
            out,
            2024,
            2024,
            catalog=hawaii["catalog"],
            design="popular",
            min_checklists=20,
            aba_codes_file=csv_path,
            aba_countable_only=flag,
            log=lambda text: None,
        )
    names = lambda out: {
        name
        for path in glob.glob(os.path.join(out, "hubs", "*", "species.csv"))
        for name in (row["common_name"] for row in csv.DictReader(open(path)))
    }
    assert (
        names(only) == {"Vagrant Owl", "Night Heron"} < names(plain)
    )  # found by their eBird spelling; the rest left out
    settings = read_json(os.path.join(only, "build_settings.json"))
    assert settings["aba_countable_only"] is True and set(settings["not_on_aba_checklist"]) >= names(plain) - names(
        only
    )
    assert not set(settings["not_on_aba_checklist"]) & names(only)
    assert read_json(os.path.join(plain, "build_settings.json"))["not_on_aba_checklist"] == []
    with pytest.raises(ValueError):
        builder.build(
            [hawaii["sampling"]],
            [hawaii["observations"]],
            str(tmp_path / "x"),
            2024,
            2024,
            catalog=hawaii["catalog"],
            aba_countable_only=True,
            log=lambda text: None,
        )


def test_a_header_without_the_real_files_extra_columns_builds(tmp_path):
    columns = [
        "SAMPLING EVENT IDENTIFIER",
        "LOCALITY",
        "LOCALITY ID",
        "LOCALITY TYPE",
        "LATITUDE",
        "LONGITUDE",
        "OBSERVATION DATE",
        "PROTOCOL TYPE",
        "DURATION MINUTES",
        "EFFORT DISTANCE KM",
        "NUMBER OBSERVERS",
        "ALL SPECIES REPORTED",
        "GROUP IDENTIFIER",
        "COUNTY",
    ]
    observation_columns = columns + [
        "CATEGORY",
        "COMMON NAME",
        "SCIENTIFIC NAME",
        "EXOTIC CODE",
        "APPROVED",
        "REVIEWED",
    ]
    sampling, observations = [], []
    for day in range(1, 29):
        row = {
            "SAMPLING EVENT IDENTIFIER": "S{}".format(day),
            "LOCALITY": "Marsh",
            "LOCALITY ID": "L1",
            "LOCALITY TYPE": "H",
            "LATITUDE": "40.05",
            "LONGITUDE": "-75.0",
            "OBSERVATION DATE": "2024-01-{:02d}".format(day),
            "PROTOCOL TYPE": "Traveling",
            "DURATION MINUTES": "60",
            "EFFORT DISTANCE KM": "2",
            "NUMBER OBSERVERS": "1",
            "ALL SPECIES REPORTED": "1",
            "GROUP IDENTIFIER": "",
            "COUNTY": "X",
        }
        sampling.append(row)
        observations.append(
            dict(
                row,
                CATEGORY="species",
                **{
                    "COMMON NAME": "Robin",
                    "SCIENTIFIC NAME": "Robinus",
                    "EXOTIC CODE": "",
                    "APPROVED": "1",
                    "REVIEWED": "0",
                },
            )
        )
    sampling_path, observations_path = str(tmp_path / "sampling.txt.gz"), str(tmp_path / "observations.txt.gz")
    for path, rows, header in [
        (sampling_path, sampling, columns),
        (observations_path, observations, observation_columns),
    ]:
        with gzip.open(path, "wt", encoding="utf-8") as f:
            f.write("\t".join(header) + "\n")
            for row in rows:
                f.write("\t".join(row[column] for column in header) + "\n")
    catalog = str(tmp_path / "catalog.json")
    with open(catalog, "w") as f:
        json.dump({"radius_km": 100, "hubs": [{"id": "east", "name": "East", "latitude": 40.0, "longitude": -75.0}]}, f)
    built = builder.build(
        [sampling_path],
        [observations_path],
        str(tmp_path / "model"),
        2024,
        2024,
        catalog=catalog,
        design="popular",
        min_checklists=20,
        log=lambda text: None,
    )
    assert built == ["east"]
    assert read_json(str(tmp_path / "model" / "build_settings.json"))["releases"] == []
