"""Tests for the real year lists (experiments/real_year_lists.py) on tiny made-up EBD files.

The observer comes from the sampling file by the checklist's id. A shared checklist counts once per observer. The four
counts keep their own checklists (any, the planner's rules, public hotspots) and species (ABA-countable, exotic codes as
the table builder reads them).
"""

import numpy

from experiments import real_year_lists as lists

SAMPLING = [
    "SAMPLING EVENT IDENTIFIER",
    "OBSERVER ID",
    "GROUP IDENTIFIER",
    "LOCALITY ID",
    "LOCALITY",
    "LOCALITY TYPE",
    "LATITUDE",
    "LONGITUDE",
    "OBSERVATION DATE",
    "PROTOCOL CODE",
    "DURATION MINUTES",
    "EFFORT DISTANCE KM",
    "NUMBER OBSERVERS",
    "ALL SPECIES REPORTED",
]
OBSERVATIONS = [
    "CATEGORY",
    "COMMON NAME",
    "SCIENTIFIC NAME",
    "EXOTIC CODE",
    "STATE CODE",
    "COUNTY",
    "LOCALITY",
    "LOCALITY ID",
    "LOCALITY TYPE",
    "LATITUDE",
    "LONGITUDE",
    "OBSERVATION DATE",
    "SAMPLING EVENT IDENTIFIER",
    "PROTOCOL NAME",
    "PROTOCOL CODE",
    "DURATION MINUTES",
    "EFFORT DISTANCE KM",
    "NUMBER OBSERVERS",
    "ALL SPECIES REPORTED",
    "GROUP IDENTIFIER",
    "APPROVED",
    "REVIEWED",
]


def checklist(event, observer, group="", kind="H", date="2024-05-01", km="1", minutes="60"):
    return {
        "SAMPLING EVENT IDENTIFIER": event,
        "OBSERVER ID": observer,
        "GROUP IDENTIFIER": group,
        "LOCALITY ID": "L1",
        "LOCALITY": "Somewhere",
        "LOCALITY TYPE": kind,
        "LATITUDE": "37.0",
        "LONGITUDE": "-122.0",
        "OBSERVATION DATE": date,
        "PROTOCOL CODE": "P22",
        "DURATION MINUTES": minutes,
        "EFFORT DISTANCE KM": km,
        "NUMBER OBSERVERS": "2",
        "ALL SPECIES REPORTED": "1",
    }


def write(path, columns, rows):
    with open(path, "w") as f:
        f.write("\t".join(columns) + "\n")
        for row in rows:
            f.write("\t".join(row.get(column, "") for column in columns) + "\n")
    return str(path)


def observation(event, name, exotic="", date="2024-05-01"):
    return {
        "CATEGORY": "species",
        "COMMON NAME": name,
        "EXOTIC CODE": exotic,
        "SAMPLING EVENT IDENTIFIER": event,
        "OBSERVATION DATE": date,
        "LOCALITY ID": "L1",
        "LATITUDE": "37.0",
        "LONGITUDE": "-122.0",
        "APPROVED": "1",
        "REVIEWED": "0",
    }


def test_the_join_the_shared_checklist_and_the_four_counts(tmp_path):
    sampling = write(
        tmp_path / "sampling.txt",
        SAMPLING,
        [
            checklist("S1", "obsr1", group="G7"),  # obsr1's copy of a shared checklist
            checklist("S2", "obsr2", group="G7"),  # obsr2's copy of it
            checklist("S3", "obsr1", group="G7"),  # a second copy of the same group for obsr1: once per observer
            checklist("S4", "obsr2", kind="P"),  # a personal location (not a hotspot)
            checklist("S5", "obsr2", km="25"),  # a long boat or road trip: not under the planner's rules
            checklist("S6", "obsr1", date="2015-06-01"),  # outside the years
        ],
    )
    observations = write(
        tmp_path / "observations.txt",
        OBSERVATIONS,
        [
            observation("S1", "Wrentit"),
            observation("S1", "Escaped Parrot"),
            observation("S1", "Mute Swan", exotic="X"),
            observation("S2", "Wrentit"),
            observation("S2", "Oak Titmouse"),
            observation("S3", "Black Rail"),  # only on the dropped copy
            observation("S4", "California Thrasher"),
            observation("S5", "Pink-footed Shearwater"),
            observation("S6", "Bald Eagle", date="2015-06-01"),
        ],
    )
    codes_file = write(tmp_path / "codes.csv", ["common_name", "code"], [])
    with open(codes_file, "w") as f:
        f.write(
            "common_name,code\n"
            + "\n".join(
                "{},1".format(n)
                for n in [
                    "Wrentit",
                    "Oak Titmouse",
                    "Black Rail",
                    "California Thrasher",
                    "Pink-footed Shearwater",
                    "Bald Eagle",
                    "Mute Swan",
                ]
            )
        )
    from pipeline import build_hub_tables as builder

    checklists = lists.read_checklists([sampling], log=lambda text: None)
    assert sorted(checklists[0].tolist()) == [1, 2, 4, 5]  # S3 (the second copy for obsr1) and S6 (2015) left out
    keys, names, observer_ids = lists.read_observations(
        [observations], checklists, builder.read_aba_codes(codes_file), log=lambda t: None
    )
    present = {names[int(code)] for code in numpy.unique((keys >> lists.FLAG_BITS) & ((1 << lists.SPECIES_BITS) - 1))}
    assert present == {
        "Wrentit",
        "Oak Titmouse",
        "California Thrasher",
        "Pink-footed Shearwater",
    }  # no exotic, non-ABA, dropped copy or 2015 row

    def by_observer(wanted, flag):
        observer, year, count = lists.year_lists(keys, wanted, flag)
        return {int(observer_ids[o]): int(c) for o, c in zip(observer, count)}

    every = numpy.ones(len(names), dtype=bool)
    assert by_observer(every, 0) == {1: 1, 2: 4}  # obsr1: Wrentit; obsr2: Wrentit, Titmouse, Thrasher, Shearwater
    assert by_observer(every, lists.FLAG_USABLE) == {
        1: 1,
        2: 2,
    }  # the planner's rules: not the personal place, not the 25 km
    assert by_observer(every, lists.FLAG_HOTSPOT) == {1: 1, 2: 3}  # public hotspots: not the personal place
    reliable = numpy.array([name != "Pink-footed Shearwater" for name in names])
    assert by_observer(reliable, 0) == {1: 1, 2: 3}  # (b): the real-chance species only


def test_percentiles_are_over_active_observers():
    years = numpy.zeros(200, dtype=int)
    counts = numpy.r_[numpy.arange(100, 300),][:200]
    out = lists.percentiles(years, counts)["2016"]
    assert out["highest"] == 299 and out["tenth_highest"] == 290 and out["observers_with_100_or_more"] == 200
    assert 296 <= out["p99"] <= 299
