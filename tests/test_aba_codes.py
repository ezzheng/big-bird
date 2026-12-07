"""The ABA Checklist's CSV turned into aba_codes.csv (pipeline/aba_codes.py), on a few rows in the ABA's layout."""

import csv

from pipeline import aba_codes
from pipeline.build_hub_tables import read_aba_codes

ROWS = [
    [',"Version 8.19 - a note",,,,'],
    ['"Ducks, Geese, and Swans (Anatidae)",,,,,'],
    [",Emperor Goose,Oie empereur,Anser canagicus,EMGO,2"],
    [',"Labrador Duck (extinct, 1858)",Eider du Labrador,Camptorhynchus labradorius,LABD,6'],
    [",Common Wood-Pigeon (Wood Pigeon),Pigeon ramier,Columba palumbus,CWPI,5"],
    [",Pacific (Fork-tailed) Swift,Martinet de Sibérie,Apus pacificus,FTSW,4"],
    [",Painted Redstart,Paruline à ailes blanches,Myioborus pictus,PARE,2"],
    [",Willet,Chevalier semipalmé,Tringa semipalmata,WILL,1"],
    [",Eurasian (Common) Hoopoe,Huppe fasciée,,COHO,5"],
    ["Provisional List A. Exotic Species,,,,,"],
    [",Japanese Quail*,,Coturnix japonica,,"],
]


def test_names_codes_renames_and_splits(tmp_path):
    checklist = tmp_path / "aba.csv"
    checklist.write_text("\n".join(row[0] for row in ROWS) + "\n", encoding="utf-8")
    model = tmp_path / "model" / "hubs" / "az-southeast"
    model.mkdir(parents=True)
    with open(model / "species.csv", "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["index", "common_name", "scientific_name"])
        for index, (name, scientific) in enumerate(
            [
                ("Painted Whitestart", "Myioborus pictus"),
                ("Prairie Willet", "Tringa inornata"),
                ("Japanese Quail", "Coturnix japonica"),
                ("Emperor Goose", "Anser canagicus"),
                ("Common Hoopoe", ""),
            ]
        ):
            writer.writerow([index, name, scientific])
    out = tmp_path / "aba_codes.csv"
    assert aba_codes.main([str(checklist), "--out", str(out), "--species-from", str(tmp_path / "model")]) == 0
    codes = read_aba_codes(str(out))
    assert codes["Emperor Goose"] == 2 and codes["Labrador Duck"] == 6  # a note in parentheses is not the name
    assert codes["Common Wood-Pigeon"] == 5 and codes["Pacific Swift"] == 4  # the AOS name in parentheses is not either
    assert (
        codes["Painted Whitestart"] == 2 and "Painted Redstart" not in codes
    )  # eBird's name, found by scientific name
    assert codes["Prairie Willet"] == 1  # split from Willet (SPLITS)
    assert "Japanese Quail" not in codes  # the Provisional List has no code
    assert codes["Common Hoopoe"] == 5 and "Eurasian Hoopoe" not in codes  # the word in parentheses is eBird's


def test_the_downloads_own_names_find_what_a_few_states_miss(tmp_path):
    # --species-names reads the download's own names, so a species missing from a few states' tables (eBird's Saltmarsh
    # Willet, the ABA's Willet) is still matched by its scientific name
    checklist = tmp_path / "aba.csv"
    checklist.write_text("\n".join(row[0] for row in ROWS) + "\n", encoding="utf-8")
    names = tmp_path / "ebird_names.csv"
    with open(names, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["common_name", "scientific_name", "rows"])
        for name, scientific in [
            ("Saltmarsh Willet", "Tringa semipalmata"),
            ("Prairie Willet", "Tringa inornata"),
            ("Painted Whitestart", "Myioborus pictus"),
            ("Japanese Quail", "Coturnix japonica"),
        ]:
            writer.writerow([name, scientific, 10])
    out = tmp_path / "aba_codes.csv"
    assert aba_codes.main([str(checklist), "--out", str(out), "--species-names", str(names)]) == 0
    codes = read_aba_codes(str(out))
    assert codes["Saltmarsh Willet"] == 1 and "Willet" not in codes  # by scientific name
    assert codes["Prairie Willet"] == 1  # the split (SPLITS)
    assert codes["Painted Whitestart"] == 2 and "Japanese Quail" not in codes
    assert "Eastern Willet" not in codes  # no made-up name


def test_a_split_counts_as_its_aba_species():
    # the ABA's Elegant Trogon is eBird's Coppery-tailed Trogon: counted once, and not as missing
    from experiments.continental_report import by_aba_species
    from pipeline.aba_codes import aba_species_of

    assert aba_species_of("Coppery-tailed Trogon") == "Elegant Trogon" and aba_species_of("Wrentit") == "Wrentit"
    codes = {
        "Elegant Trogon": 2,
        "Coppery-tailed Trogon": 2,
        "Wrentit": 1,
        "Marsh Wren": 1,
        "Western Marsh Wren": 1,
        "Eastern Marsh Wren": 1,
    }
    species, present = by_aba_species(codes, {"Coppery-tailed Trogon", "Wrentit", "Eastern Marsh Wren"})
    assert species == {"Elegant Trogon": 2, "Wrentit": 1, "Marsh Wren": 1}
    assert {"Elegant Trogon", "Wrentit", "Marsh Wren"} <= present
