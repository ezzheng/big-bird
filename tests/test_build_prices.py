"""pipeline/build_prices.py on synthetic files shaped like the real ones (report Sec. 3.2); nothing is downloaded.

Covers DB1B airfares (averages per pair and quarter, the distance model and its fitted rows), GSA per diem lodging,
OurAirports coordinates, gas prices, rental car quotes and fare quotes, and that bigbird/continental/prices.py reads what
is written.
"""

import csv
import json
import math
import os
import shutil
import zipfile

import pytest

from bigbird.continental.hubs import DEFAULT_CATALOG
from bigbird.continental.prices import DEFAULT_PRICES_FOLDER, Prices
from bigbird.inputs import distance_km
from pipeline import build_prices as builder

QUIET = lambda text: None
CODES = ["SFO", "LAX", "DEN", "ORD", "JFK", "ANC"]
EXTRA_AIRPORTS = {
    "LAX": {"name": "Los Angeles International Airport", "latitude": 33.94250, "longitude": -118.40800},
    "JFK": {"name": "John F Kennedy International Airport", "latitude": 40.63980, "longitude": -73.77890},
}
LAW_A, LAW_B = 0.9, 0.75  # the synthetic fares: 0.9 x km^0.75


@pytest.fixture()
def folder(tmp_path):
    """a prices folder with the default airports and hub places, and a catalog of six hubs, one per airport"""
    target = tmp_path / "prices"
    target.mkdir()
    for name in ["airports.json", "hub_places.csv"]:
        shutil.copy(os.path.join(DEFAULT_PRICES_FOLDER, name), target / name)
    catalog = tmp_path / "catalog.json"
    airports = json.load(open(target / "airports.json"))
    for code, place in EXTRA_AIRPORTS.items():  # airports the catalog may no longer use (OurAirports)
        airports.setdefault(code, place)
    json.dump(airports, open(target / "airports.json", "w"))
    json.dump(
        {
            "radius_km": 100,
            "hubs": [
                {
                    "id": "hub-" + code.lower(),
                    "name": code,
                    "latitude": airports[code]["latitude"],
                    "longitude": airports[code]["longitude"],
                    "airport": code,
                    "region": "US-XX",
                }
                for code in CODES
            ],
        },
        open(catalog, "w"),
    )
    return {"prices": str(target), "catalog": str(catalog), "tmp": tmp_path, "airports": airports}


def km(airports, a, b):
    return distance_km(
        airports[a]["latitude"], airports[a]["longitude"], airports[b]["latitude"], airports[b]["longitude"]
    )


HEADER = ["ItinID", "MktID", "MktCoupons", "Quarter", "Origin", "Dest", "Passengers", "MktFare", "MktDistance", "Year"]


def write_db1b(path, rows):
    with open(path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(HEADER)
        for number, (quarter, origin, destination, passengers, fare) in enumerate(rows):
            writer.writerow([number, number, 1, quarter, origin, destination, passengers, fare, 1000, 2025])


def law_rows(airports, skip=()):
    rows = []
    for a in CODES:
        for b in CODES:
            if a == b or (a, b) in skip:
                continue
            fare = LAW_A * km(airports, a, b) ** LAW_B
            rows += [(1, a, b, 15, fare * 0.9), (3, a, b, 15, fare * 1.1)]  # the two quarters average to the law
    return rows


def test_airfares_average_by_pair_and_fit_the_distance_law(folder):
    airports = folder["airports"]
    skip = {("ANC", "SFO"), ("SFO", "ANC"), ("ANC", "JFK")}  # no tickets at all for these
    rows = law_rows(airports, skip) + [
        (2, "SFO", "LAX", 40, 20.0),  # under $50: taxes without a fare, left out
        (2, "SFO", "XYZ", 99, 99999.0),  # an airport that is not in the catalog
        (2, "LAX", "LAX", 99, 5.0),
    ]  # not a pair
    path = str(folder["tmp"] / "DB1BMarket_2026_1.csv")
    write_db1b(path, rows)
    result = builder.build_airfares([path], folder["prices"], folder["catalog"], log=QUIET)
    assert result["b"] == pytest.approx(LAW_B, abs=1e-6) and math.exp(result["a"]) == pytest.approx(LAW_A, rel=1e-6)
    assert result["r_squared"] == pytest.approx(1.0, abs=1e-9)
    assert result["observed_pairs"] == 30 - 3 and result["fitted_pairs"] == 3
    prices = Prices.load(folder["prices"])  # what was written is what is read
    law = lambda a, b: LAW_A * km(airports, a, b) ** LAW_B
    assert prices.fare("SFO", "LAX") == pytest.approx(
        law("SFO", "LAX"), rel=1e-3
    )  # the 0.9 and 1.1 quarters, equal weights
    rows_written = list(csv.DictReader(open(os.path.join(folder["prices"], "airfares.csv"))))
    sfo_lax = [row for row in rows_written if (row["origin"], row["destination"]) == ("SFO", "LAX")]
    assert sorted(row["quarter"] for row in sfo_lax) == ["1", "3"] and all(
        row["source"] == "BTS DB1B market fare" for row in sfo_lax
    )
    assert all(int(row["tickets"]) == 15 for row in sfo_lax)
    fitted = [row for row in rows_written if row["source"].startswith("fitted")]
    assert sorted((row["origin"], row["destination"]) for row in fitted) == sorted(skip)
    assert prices.fare("ANC", "SFO") == pytest.approx(law("ANC", "SFO"), abs=0.01)  # the fitted row: the law's fare
    assert all(row["quarter"] == "" and row["tickets"] == "0" for row in fitted)


def test_a_pair_with_few_tickets_is_fitted_not_averaged(folder):
    airports = folder["airports"]
    rows = law_rows(airports) + [(1, "SFO", "ORD", 1, 5000.0)]  # one stray ticket at a silly fare, in addition
    rows = [row for row in rows if (row[1], row[2]) != ("SFO", "ORD")] + [(1, "SFO", "ORD", 3, 5000.0)]
    path = str(folder["tmp"] / "db1b.csv")
    write_db1b(path, rows)
    builder.build_airfares([path], folder["prices"], folder["catalog"], min_tickets=20, log=QUIET)
    prices = Prices.load(folder["prices"])
    assert prices.fare("SFO", "ORD") == pytest.approx(
        LAW_A * km(airports, "SFO", "ORD") ** LAW_B, abs=0.01
    )  # not $5,000


def test_airfares_from_a_zip_with_other_column_names_and_a_factor(folder):
    airports = folder["airports"]
    path = str(folder["tmp"] / "db1b.csv")
    write_db1b(path, law_rows(airports))
    archive = str(folder["tmp"] / "DB1BMarket_2026_1.zip")
    with zipfile.ZipFile(archive, "w") as z:
        z.write(path, "Origin_and_Destination_Survey_DB1BMarket_2026_1.csv")
    builder.build_airfares([archive], folder["prices"], folder["catalog"], fare_factor=2.0, log=QUIET)
    assert Prices.load(folder["prices"]).fare("DEN", "ORD") == pytest.approx(
        2 * LAW_A * km(airports, "DEN", "ORD") ** LAW_B, rel=1e-3
    )
    lower = str(folder["tmp"] / "lower.csv")  # the same columns in lower case and a longer name
    with open(path) as f, open(lower, "w") as g:
        rows = list(csv.reader(f))
        rows[0] = [name.lower().replace("mktfare", "market_fare") for name in rows[0]]
        csv.writer(g).writerows(rows)
    builder.build_airfares([lower], folder["prices"], folder["catalog"], log=QUIET)


def test_airfares_say_what_column_is_missing(folder):
    path = str(folder["tmp"] / "bad.csv")
    with open(path, "w") as f:
        f.write("Origin,Dest,Passengers\nSFO,LAX,3\n")
    with pytest.raises(ValueError, match="no fare column"):
        builder.build_airfares([path], folder["prices"], folder["catalog"], log=QUIET)


def test_too_few_pairs_to_fit_is_an_error(folder):
    path = str(folder["tmp"] / "few.csv")
    write_db1b(path, [(1, "SFO", "LAX", 50, 120.0), (1, "LAX", "SFO", 50, 125.0)])
    with pytest.raises(ValueError, match="distance model"):
        builder.build_airfares([path], folder["prices"], folder["catalog"], log=QUIET)


def gsa_row(city, county, state, meals, base):
    row = {"City": city, "County": county, "State": state, "Meals": str(meals), "DID": "1"}
    row.update({month: str(base + 10 * number) for number, month in enumerate(builder.MONTHS)})
    return row


def test_lodging_by_city_county_standard_and_manual(folder):
    rows = [
        gsa_row("San Francisco", "San Francisco / San Mateo", "CA", 92, 200),
        gsa_row("Key West", "Monroe", "FL", 86, 300),
        gsa_row("Bisbee", "Cochise / Santa Cruz", "AZ", 74, 120),
    ]
    prices_folder = str(folder["tmp"] / "real_places")
    os.makedirs(prices_folder)
    shutil.copy(os.path.join(DEFAULT_PRICES_FOLDER, "hub_places.csv"), prices_folder)
    manual = str(folder["tmp"] / "manual.csv")
    with open(manual, "w") as f:
        f.write(
            "hub_id,month,lodging_dollars,meals_dollars,source\nak-anchorage,,210,95,DTMO by hand\nca-bay-area,,50,10,manual wins\n"
            "hi-oahu,,,,not looked up yet\n"
        )  # a template row left blank: left out
    for name, payload in [("list.json", rows), ("wrapped.json", {"rates": rows, "request": {}})]:
        path = str(folder["tmp"] / name)
        json.dump(payload, open(path, "w"))
        result = builder.build_lodging(
            path, prices_folder, DEFAULT_CATALOG, manual=manual, fiscal_year="2027", log=QUIET
        )
        assert "fl-key-west" in " ".join(result["matched"]) and "fl-dry-tortugas" in " ".join(
            result["matched"]
        )  # city, shared by two hubs
        assert any(line.startswith("az-southeast") for line in result["matched"])  # matched by county, not city
        assert "tx-big-bend" in result["standard"] and "ca-bay-area" not in result["standard"]
        assert sorted(result["manual"]) == ["ak-anchorage", "ca-bay-area"]
        assert (
            "ak-gambell" in result["missing"]
            and "hi-oahu" in result["missing"]
            and "ak-anchorage" not in result["missing"]
        )
    prices = Prices.load(prices_folder)
    assert prices.lodging("fl-key-west") == pytest.approx((300 + 10 * 5.5, 86))  # the mean of its 12 months
    assert prices.lodging("az-southeast") == pytest.approx((120 + 10 * 5.5, 74))
    assert prices.lodging("tx-big-bend") == (builder.STANDARD_LODGING, builder.STANDARD_MEALS)
    assert prices.lodging("ak-anchorage") == (210, 95) and prices.lodging("ca-bay-area") == (
        50,
        10,
    )  # manual replaces GSA
    assert prices.lodging("hi-oahu") is None
    months = [
        row
        for row in csv.DictReader(open(os.path.join(prices_folder, "lodging.csv")))
        if row["hub_id"] == "fl-key-west"
    ]
    assert [row["month"] for row in months] == [str(n) for n in range(1, 13)]
    assert "GSA FY2027 per diem" in months[0]["source"]


def test_an_empty_gsa_file_is_an_error(folder):
    path = str(folder["tmp"] / "empty.json")
    json.dump([], open(path, "w"))
    with pytest.raises(ValueError, match="no rate rows"):
        builder.build_lodging(path, folder["prices"], DEFAULT_CATALOG, log=QUIET)


def test_place_names_match_across_spellings():
    assert builder.normalize_place("St. George") == builder.normalize_place("Saint George") == "st george"
    assert builder.normalize_place("Ste. Genevieve") != builder.normalize_place("St Genevieve")
    assert builder.find_area([{"City": "Boston", "County": "Suffolk", "State": "MA"}], "ma", "boston", "") is not None
    assert (
        builder.find_area([{"City": "Boston", "County": "Suffolk", "State": "MA"}], "NH", "Boston", "Suffolk") is None
    )


def test_airports_are_updated_and_the_ones_that_moved_reported(folder):
    path = str(folder["tmp"] / "airports.csv")
    with open(path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            ["id", "ident", "type", "name", "latitude_deg", "longitude_deg", "iata_code", "scheduled_service"]
        )
        writer.writerow(
            [1, "KSFO", "large_airport", "San Francisco Intl", 37.7213, -122.2208, "SFO", "yes"]
        )  # about 15 km from the table's
        writer.writerow([2, "XXXX", "heliport", "A heliport", 10.0, 10.0, "SFO", "no"])  # same code, not an airport
        writer.writerow(
            [3, "KLAX", "large_airport", "Los Angeles Intl", 33.9425, -118.4081, "LAX", "yes"]
        )  # as the table's
    result = builder.update_airports(path, folder["prices"], folder["catalog"], log=QUIET)
    assert result["updated"] == ["LAX", "SFO"] and [code for code, moved in result["moved"]] == ["SFO"]
    assert result["moved"][0][1] > 5 and set(result["missing"]) == {"DEN", "ORD", "JFK", "ANC"}
    updated = json.load(open(os.path.join(folder["prices"], "airports.json")))
    assert updated["SFO"]["latitude"] == 37.7213 and updated["SFO"]["name"] == "San Francisco Intl"
    assert updated["DEN"] == folder["airports"]["DEN"]  # not in the file: kept


def test_gas_prices_are_checked_and_missing_regions_listed(folder):
    path = str(folder["tmp"] / "gas_in.csv")
    with open(path, "w") as f:
        f.write("region,dollars_per_gallon,source,as_of\nUS,3.81,EIA,2026-11-16\nUS-CA,5.39,EIA,2026-11-16\n")
    assert builder.check_gas(path, folder["prices"], folder["catalog"], log=QUIET) == {
        "regions": 2,
        "without_price": [],
    }  # "US" covers US-XX
    only_ca = str(folder["tmp"] / "gas_ca.csv")
    with open(only_ca, "w") as f:
        f.write("region,dollars_per_gallon\nUS-CA,5.39\n")
    assert builder.check_gas(only_ca, folder["prices"], folder["catalog"], log=QUIET)["without_price"] == ["US-XX"]
    bad = str(folder["tmp"] / "gas_bad.csv")
    with open(bad, "w") as f:
        f.write("region,dollars_per_gallon\nUS-CA,0.54\n")  # cents typed as dollars
    with pytest.raises(ValueError, match="not plausible"):
        builder.check_gas(bad, folder["prices"], folder["catalog"], log=QUIET)
    assert Prices.load(folder["prices"]).gas_price("US-CA") == 5.39
    assert b"\r" not in open(os.path.join(folder["prices"], "gas.csv"), "rb").read()  # plain line ends


def test_the_command_line(folder, capsys):
    path = str(folder["tmp"] / "gas_in.csv")
    with open(path, "w") as f:
        f.write("region,dollars_per_gallon\nUS,3.81\n")
    assert (
        builder.main(["--prices-folder", folder["prices"], "--catalog", folder["catalog"], "gas", "--csv", path]) == 0
    )
    assert "gas.csv: 1 regions" in capsys.readouterr().out


def survey_page(season_and_year, rows):
    """a page shaped like Cheapcarrental.com's (invented prices): title, then rank, "City (CODE)", "$price" lines"""
    lines = ["Survey", "A Comparison of Car Rental Rates in the USA - " + season_and_year, "Some words."]
    for rank, (city, code, dollars) in enumerate(rows, 1):
        lines += ["{}.".format(rank), "{} ({})".format(city, code), "${}".format(dollars)]
    return "\n".join(lines + ["About the Methodology", "Rates include all taxes and fees."]) + "\n"


def test_rental_surveys_by_season_with_typos_fixed_and_a_us_mean(folder, tmp_path):
    summer = tmp_path / "summer.txt"
    summer.write_text(
        survey_page("Summer 2025", [("Anchorage", "ANC", 150), ("Reno", "RNE", 80), ("Denver", "DEN", 70)])
    )
    winter = tmp_path / "winter.txt"
    winter.write_text(survey_page("Winter 2025 / 2026", [("Anchorage", "ANC", 40), ("Denver", "DEN", 60)]))
    result = builder.build_rental([str(summer), str(winter)], folder["prices"], folder["catalog"], log=QUIET)
    assert result["seasons"] == ["summer", "winter"] and result["missing_seasons"] == ["spring", "fall"]
    prices = Prices.load(folder["prices"])
    assert (
        prices.rental("ANC", 7, "US") == 150
        and prices.rental("ANC", 1, "US") == 40
        and prices.rental("ANC", 12, "US") == 40
    )
    assert prices.rental("RNO", 8, "US") == 80  # "RNE" on the page is Reno, RNO
    assert prices.rental("SFO", 7, "US") == pytest.approx((150 + 80 + 70) / 3)  # not surveyed: the season's mean
    assert prices.rental("SFO", 4, "US") is None and prices.rental("YVR", 7, "CA") is None  # no spring survey; Canada
    assert "ANC" in result["hub_airports_covered"] and "SFO" not in result["hub_airports_covered"]


def test_rental_surveys_refuse_a_doubled_season_a_doubled_airport_and_an_unknown_code(folder, tmp_path):
    page = tmp_path / "a.txt"
    page.write_text(survey_page("Fall 2025", [("Denver", "DEN", 60)]))
    again = tmp_path / "b.txt"
    again.write_text(survey_page("Fall 2025", [("Denver", "DEN", 61)]))
    catalog = folder["catalog"]
    with pytest.raises(ValueError, match="second fall"):
        builder.build_rental([str(page), str(again)], folder["prices"], catalog, log=QUIET)
    twice = tmp_path / "c.txt"
    twice.write_text(survey_page("Spring 2025", [("Denver", "DEN", 60), ("Denver", "DEN", 62)]))
    with pytest.raises(ValueError, match="listed twice"):
        builder.build_rental([str(twice)], folder["prices"], catalog, log=QUIET)
    ourairports = tmp_path / "airports.csv"
    ourairports.write_text('iata_code,iso_country,keywords\nDEN,US,\nDJT,US,"PBI, KPBI"\nMAD,ES,\n')
    typo = tmp_path / "d.txt"
    typo.write_text(
        survey_page("Spring 2025", [("Denver", "DEN", 60), ("Palm Beach", "PBI", 50), ("Madrid", "MAD", 40)])
    )
    with pytest.raises(ValueError, match="Madrid"):  # MAD is not a US airport: a typo stops the build
        builder.build_rental([str(typo)], folder["prices"], catalog, str(ourairports), log=QUIET)
    no_title = tmp_path / "e.txt"
    no_title.write_text("Denver (DEN)\n$60\n")
    with pytest.raises(ValueError, match="title"):
        builder.build_rental([str(no_title)], folder["prices"], catalog, log=QUIET)


DTMO_CONUS = [
    "State",
    "Location",
    "County",
    "Season Begin",
    "Season End",
    "Lodging",
    "Local Meal Rate",
    "Proportional Meal Rate",
    "Local Incidental",
    "Maximum Per Diem",
    "Effective Date",
]
DTMO_OCONUS = [
    "State/Country",
    "Location",
    "Season Begin",
    "Season End",
    "Lodging",
    "Local Meal Rate",
    "Proportional Meal Rate",
    "Local Incidental",
    "Footnote Number",
    "Footnote Rate",
    "Maximum Per Diem",
    "Effective Date",
]


def dtmo_file(path, columns, rows):
    """an .xlsx shaped like DTMO's (invented rates); rows: (area, location, county or None, begin, end, lodging, meals)"""
    import pandas

    records = []
    for area, location, county, begin, end, lodging, meals in rows:
        record = dict.fromkeys(columns, "")
        record.update(
            {
                columns[0]: area,
                "Location": location,
                "Season Begin": begin,
                "Season End": end,
                "Lodging": lodging,
                "Local Meal Rate": meals,
                "Local Incidental": 5,
            }
        )
        if county is not None:
            record["County"] = county
        records.append(record)
    pandas.DataFrame(records, columns=columns).to_excel(path, index=False)
    return str(path)


def test_lodging_from_dtmo_by_city_county_and_season(tmp_path):
    pytest.importorskip("openpyxl")  # writes the .xlsx files (requirements.txt)
    prices = tmp_path / "prices"
    prices.mkdir()
    (prices / "hub_places.csv").write_text(
        "hub_id,state,city,county\naz-phoenix,AZ,Phoenix,Maricopa\n"
        "ut-southwest,UT,St. George,Washington\naz-tucson,AZ,Tucson,Pima\n"
        "az-southeast,AZ,Nowhere,Nothing\n"
    )
    (prices / "hub_places_oconus.csv").write_text("hub_id,area,location,note\nak-anchorage,ALASKA,ANCHORAGE,\n")
    catalog = tmp_path / "catalog.json"
    json.dump(
        {
            "hubs": [
                {"id": hub, "name": hub, "latitude": 0, "longitude": 0, "airport": "XXX", "region": "US-XX"}
                for hub in [
                    "az-phoenix",
                    "ut-southwest",
                    "az-tucson",
                    "az-southeast",
                    "ak-anchorage",
                    "pm-saint-pierre",
                ]
            ]
        },
        open(catalog, "w"),
    )
    conus = dtmo_file(
        tmp_path / "conus.xlsx",
        DTMO_CONUS,
        [
            ("CONUS", "STANDARD CONUS RATE", "STANDARD CONUS RATE", "01/01", "12/31", 113, 63),
            ("ARIZONA", "PHOENIX", "MARICOPA COUNTY", "10/01", "01/31", 165, 81),  # a season across the new year
            ("ARIZONA", "PHOENIX", "MARICOPA COUNTY", "02/01", "05/31", 232, 81),
            ("ARIZONA", "PHOENIX", "MARICOPA COUNTY", "06/01", "09/30", 122, 81),
            ("UTAH", "SAINT GEORGE", "WASHINGTON COUNTY", "01/01", "12/31", 120, 70),  # "St. George" in hub_places
            ("ARIZONA", "MARANA", "PIMA COUNTY", "01/01", "12/31", 150, 75),
        ],
    )  # no Tucson row: its county's
    oconus = dtmo_file(
        tmp_path / "oconus.xlsx",
        DTMO_OCONUS,
        [
            ("ALASKA", "ANCHORAGE", None, "04/01", "09/30", 329, 118),
            ("ALASKA", "ANCHORAGE", None, "10/01", "03/31", 239, 118),
        ],
    )
    result = builder.build_lodging_dtmo(conus, oconus, str(prices), str(catalog), log=QUIET)
    assert result["standard"] == ["az-southeast"] and result["missing"] == ["pm-saint-pierre"]
    loaded = Prices.load(str(prices))
    assert [loaded.lodging("az-phoenix", month)[0] for month in (1, 2, 6, 10)] == [165, 232, 122, 165]
    assert loaded.lodging("az-phoenix", 1)[1] == 81 + 5  # meals and incidentals
    assert loaded.lodging("ut-southwest", 7) == (120, 75) and loaded.lodging("az-tucson", 3) == (150, 80)
    assert loaded.lodging("az-southeast", 5) == (113, 68)
    assert [loaded.lodging("ak-anchorage", month)[0] for month in (3, 4, 9, 10)] == [239, 329, 329, 239]
    assert loaded.lodging("pm-saint-pierre", 7) is None
    # a locality hub_places_oconus.csv names that the file does not have is an error, not a silent standard rate
    (prices / "hub_places_oconus.csv").write_text("hub_id,area,location,note\nak-anchorage,ALASKA,ANKORIDGE,\n")
    with pytest.raises(ValueError, match="ANKORIDGE"):
        builder.build_lodging_dtmo(conus, oconus, str(prices), str(catalog), log=QUIET)


# Rental cars from hand quotes, on a week's basis: a quote as it is (total / 7); every survey row times the calibration
# airports' median quote / survey for its season; a season not quoted gets the mean of the quoted ones, and a "CA" row
# the Canadian mean. The survey's own rows stay in rental_survey.csv, so running it again gives the same file.
def test_rental_quotes_are_calibrated_merged_and_rerun_the_same(tmp_path):
    prices = tmp_path / "prices"
    prices.mkdir()
    rows = [["SEA", season, 100.0, "survey", "2025"] for season in ("winter", "spring", "summer", "fall")]
    rows += [["BOS", season, 80.0, "survey", "2025"] for season in ("winter", "spring", "summer", "fall")]
    rows += [["US", season, 60.0, "survey mean", "2025"] for season in ("winter", "spring", "summer", "fall")]
    builder.write_csv(str(prices / "rental.csv"), ["airport", "season", "dollars_per_day", "source", "as_of"], rows)
    quotes = tmp_path / "rental_quotes.csv"
    header = "airport,airport_name,why,winter_total_usd,spring_total_usd,summer_total_usd,fall_total_usd,winter_total_shown,spring_total_shown,summer_total_shown,fall_total_shown,currency_shown,car_class,site,quoted_on,note\n"
    quotes.write_text(
        header + "YVR,Vancouver,Canada,140,,280,,,,,,,,,,\n"  # $20 and $40 a day
        "YYZ,Toronto,Canada,70,,,,,,,,,,,,\n"  # winter only: $10 a day
        "OME,Nome,no desk,,,,,,,,,,,,,\n"  # nothing to book: keeps what it had
        "SEA,Seattle,CALIBRATION,350,,700,,,,,,,,,,\n"  # $50 / $100 against 100: 0.5 and 1.0
        "BOS,Boston,CALIBRATION,280,,560,,,,,,,,,,\n"
    )  # $40 / $80 against 80: 0.5 and 1.0
    result = builder.build_rental_quotes(str(quotes), str(prices), DEFAULT_CATALOG, log=QUIET)
    assert result["ratios"]["winter"] == pytest.approx(0.5) and result["ratios"]["summer"] == pytest.approx(1.0)
    assert result["ratios"]["spring"] == pytest.approx(0.75)  # no calibration quote: the mean of the others
    loaded = Prices.load(str(prices))
    assert loaded.rental("YVR", 1) == pytest.approx(20.0)  # the quote as it is
    assert loaded.rental("YVR", 7) == pytest.approx(40.0)
    assert loaded.rental("YVR", 4) == pytest.approx(30.0)  # spring: the mean of winter and summer
    assert loaded.rental("YYZ", 7) == pytest.approx(10.0)  # every season from its one quote
    assert loaded.rental("YYQ", 1, "CA") == pytest.approx((20.0 + 10.0) / 2)  # a Canadian airport not quoted: the mean
    assert loaded.rental("OME", 1, "US") == pytest.approx(60.0 * 0.5)  # no quote: the US mean, on a week's basis
    assert loaded.rental("SEA", 1) == pytest.approx(50.0)  # a calibration airport: its own quote
    assert loaded.rental("SEA", 4) == pytest.approx(100.0 * 0.75)  # a season it was not quoted: the survey x ratio
    assert len(builder.read_csv_rows(str(prices / builder.SURVEY_FILE))) == 12  # the survey's own rows, unscaled
    first = (prices / "rental.csv").read_text()
    builder.build_rental_quotes(str(quotes), str(prices), DEFAULT_CATALOG, log=QUIET)
    assert (prices / "rental.csv").read_text() == first
    quotes.write_text(header + "YVR,Vancouver,Canada,,,,,180,,,,CAD,,,,\nSEA,Seattle,CALIBRATION,350,,,,,,,,,,,,\n")
    with pytest.raises(ValueError, match="US dollars"):
        builder.build_rental_quotes(str(quotes), str(prices), DEFAULT_CATALOG, log=QUIET)


# The calibration pairs give the quote / DB1B ratio and a quote's spread. A new quoted pair is added on DB1B's footing
# with the weight of TICKET_SPREAD^2 / spread^2 passengers; a quoted pair DB1B already has is not added again.
def test_fare_quotes_are_calibrated_and_weighted_by_their_spread(tmp_path):
    import pandas

    from pipeline import build_fares

    codes = ["AAA", "BBB", "CCC", "DDD", "EEE", "YYY"]
    index = {code: i for i, code in enumerate(codes)}
    observed = pandas.DataFrame(
        {
            "airport_a": ["AAA", "AAA", "BBB", "CCC"],
            "airport_b": ["BBB", "CCC", "DDD", "EEE"],
            "quarter": 0,
            "median": [200.0, 100.0, 400.0, 300.0],
            "p25": 1.0,
            "p75": 1.0,
            "passengers": [1000.0, 500.0, 300.0, 50.0],
        }
    )
    quotes = tmp_path / "fare_quotes.csv"
    quotes.write_text(
        "origin,destination,why,feb_one_way_usd,jun_one_way_usd,jun_airlines,jun_stops,site,quoted_on,note\n"
        "AAA,BBB,CALIBRATION,160,160,,,,,\n"  # 0.8
        "AAA,CCC,CALIBRATION,80,80,,,,,\n"  # 0.8
        "BBB,DDD,CALIBRATION,400,400,,,,,\n"  # 1.0
        "CCC,EEE,too few DB1B passengers,600,600,,,,,\n"  # DB1B has it with 50: neither calibration nor added
        "AAA,YYY,new,80,320,,,,,\n"  # geometric mean 160
        "BBB,YYY,no flight,,,,,,,No flight available\n"
    )
    rows, summary = build_fares.quoted_pairs(str(quotes), observed, index)
    assert summary["calibration_pairs"] == 3 and summary["ratio"] == pytest.approx(0.8)
    spread = math.sqrt(math.log(1.25) ** 2 / 3)  # the logs are log 0.8, log 0.8, log 1.0 around log 0.8
    assert summary["spread_log"] == pytest.approx(spread)
    assert list(zip(rows["airport_a"], rows["airport_b"])) == [("AAA", "YYY")]
    assert rows["median"].iloc[0] == pytest.approx(160 / 0.8)
    assert rows["passengers"].iloc[0] == pytest.approx(build_fares.TICKET_SPREAD**2 / spread**2)
    with pytest.raises(SystemExit, match="calibration"):
        quotes.write_text(
            "origin,destination,why,feb_one_way_usd,jun_one_way_usd,jun_airlines,jun_stops,site,quoted_on,note\n"
            "AAA,YYY,new,80,320,,,,,\n"
        )
        build_fares.quoted_pairs(str(quotes), observed, index)
