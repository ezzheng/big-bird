"""pipeline/build_tables.py on a tiny hand-made EBD download where the right answers are known (report Sec. 3.1, 3.3).

Checks the checklist filters, the detection probabilities, rare birds and their stays (the EM fit), and the files.
"""

import datetime
import math
import os
import zipfile

import numpy
import pytest

from bigbird.alerts import ALERTS_FILE_NAME, assumed_alert_behavior
from bigbird.inputs import day_number, load_profile, load_tables, read_csv_rows, read_json, year_and_week
from bigbird.tests.conftest import PROJECT_FOLDER
from experiments.simulator import load_problems
from pipeline import build_tables
from pipeline.files import open_text_file

SAMPLING_COLUMNS = [
    "COUNTY CODE",
    "LOCALITY",
    "LOCALITY ID",
    "LOCALITY TYPE",
    "LATITUDE",
    "LONGITUDE",
    "OBSERVATION DATE",
    "SAMPLING EVENT IDENTIFIER",
    "PROTOCOL NAME",
    "DURATION MINUTES",
    "EFFORT DISTANCE KM",
    "NUMBER OBSERVERS",
    "ALL SPECIES REPORTED",
    "GROUP IDENTIFIER",
]
EBD_COLUMNS = [
    "TAXONOMIC ORDER",
    "CATEGORY",
    "COMMON NAME",
    "SCIENTIFIC NAME",
    "EXOTIC CODE",
    "COUNTY CODE",
    "LOCALITY ID",
    "OBSERVATION DATE",
    "SAMPLING EVENT IDENTIFIER",
    "APPROVED",
    "REVIEWED",
]

# Settings used by most tests: the tiny world's one county and year, no smoothing, and every
# hotspot with at least one checklist
TINY_OPTIONS = {
    "counties": ["US-CA-085"],
    "first_year": 2024,
    "last_year": 2024,
    "week_window": 0,
    "prior_strength": 0.0,
    "min_checklists": 1,
}


# a checklist row for the sampling file; the defaults describe a valid, complete checklist
def checklist(event, locality, date, complete="1", protocol="Traveling", minutes="60", km="2", group=""):
    names = {"L1": "Marsh", "L2": "Park", "L3": "Backyard"}
    locality_type = "P" if locality == "L3" else "H"  # L3 is a personal location, not a hotspot
    return [
        "US-CA-085",
        names[locality],
        locality,
        locality_type,
        "37.4",
        "-122.1",
        date,
        event,
        protocol,
        minutes,
        km,
        "1",
        complete,
        group,
    ]


CHECKLISTS = [
    # Hotspot L1 (Marsh), week 0: three valid checklists
    checklist("S1", "L1", "2024-01-02", group="G1"),
    checklist("S2", "L1", "2024-01-03"),
    checklist("S3", "L1", "2024-01-04"),  # nothing detected: only appears in the sampling file
    # Excluded checklists at L1, week 0 (each breaks one rule)
    checklist("S4", "L1", "2024-01-05", complete="0"),
    checklist("S5", "L1", "2024-01-05", group="G1"),  # second copy of shared checklist G1
    checklist("S6", "L1", "2024-01-05", km="20"),  # too far
    checklist("S7", "L1", "2024-01-05", protocol="Incidental"),
    checklist("S8", "L1", "2023-01-05"),  # outside the year range
    # Hotspot L2 (Park), week 10
    checklist("S9", "L2", "2024-03-12"),
    # A personal location: counts toward the region-wide rate, but is never a trip
    checklist("S10", "L3", "2024-01-02"),
]


# an observation row for the EBD file, with its checklist's county, place and date; reviewed="1" means eBird's filters
# flagged the record and a reviewer accepted it
def observation(event, common_name, category="species", exotic="", approved="1", order="100", reviewed="0"):
    for row in CHECKLISTS:
        if row[7] == event:
            county, locality, date = row[0], row[2], row[6]
    return [
        order,
        category,
        common_name,
        common_name + " scientific",
        exotic,
        county,
        locality,
        date,
        event,
        approved,
        reviewed,
    ]


def write_tsv(filename, header, rows):
    with open(filename, "w", encoding="utf-8") as f:
        f.write("\t".join(header) + "\n")
        for row in rows:
            f.write("\t".join(row) + "\n")


@pytest.fixture
def tiny_ebd(tmp_path):
    observations = [
        observation("S1", "Song Sparrow"),
        observation("S1", "Mallard", order="50"),
        observation("S1", "Song Sparrow", category="issf"),  # subspecies duplicate: still one detection
        observation("S2", "Song Sparrow"),
        observation("S2", "duck sp.", category="spuh"),  # not a species
        observation("S2", "Mute Swan", exotic="X"),  # escaped exotic
        observation("S2", "Snowy Owl", approved="0"),  # failed review
        # Snowy Owl, flagged every time, only on checklists the table does not use:
        # a rare species that is not in the detection table
        observation("S4", "Snowy Owl", reviewed="1"),
        observation("S5", "Snowy Owl", reviewed="1"),
        observation("S6", "Snowy Owl", reviewed="1"),
        observation("S7", "Snowy Owl", reviewed="1"),
        observation("S8", "Snowy Owl", reviewed="1"),  # 2023: outside the year range
        observation("S9", "Mallard", order="50"),
        observation("S10", "Mallard", order="50"),
        # Vagrant Warbler: flagged both times; at hotspot L2 (a complete checklist) and in a backyard
        observation("S9", "Vagrant Warbler", order="300", reviewed="1"),
        observation("S10", "Vagrant Warbler", order="300", reviewed="1"),
    ]
    sampling_file = os.path.join(tmp_path, "sampling.txt")
    ebd_file = os.path.join(tmp_path, "ebd.txt")
    write_tsv(sampling_file, SAMPLING_COLUMNS, CHECKLISTS)
    write_tsv(ebd_file, EBD_COLUMNS, observations)
    return ebd_file, sampling_file, os.path.join(tmp_path, "tables")


def test_counts_and_probabilities_without_smoothing(tiny_ebd):
    ebd_file, sampling_file, output_folder = tiny_ebd
    build_tables.compute(ebd_file, sampling_file, output_folder, **TINY_OPTIONS)
    tables = load_tables(output_folder)

    # Only the countable, approved, non-exotic species detected on kept checklists, in taxonomic
    # order. (The rare Vagrant Warbler is in the table; it is taken out when a problem is set up.)
    assert tables.species_names() == ["Mallard", "Song Sparrow", "Vagrant Warbler"]
    # The two hotspots, busiest first; the personal location L3 is not a hotspot
    assert tables.locality_ids() == ["L1", "L2"]

    mallard, song_sparrow = 0, 1
    marsh, park = 0, 1
    assert tables.checklist_counts[marsh, 0] == 3  # S1, S2, S3
    assert tables.checklist_counts[park, 10] == 1  # S9
    assert tables.probabilities[marsh, 0, song_sparrow] == pytest.approx(2 / 3)
    assert tables.probabilities[marsh, 0, mallard] == pytest.approx(1 / 3)
    assert tables.probabilities[park, 10, mallard] == pytest.approx(1.0)
    assert tables.probabilities[marsh, 5, song_sparrow] == 0.0  # no checklists that week and no prior


def test_shrinkage_toward_region_rate(tiny_ebd):
    ebd_file, sampling_file, output_folder = tiny_ebd
    prior_strength = 5.0
    options = dict(TINY_OPTIONS, prior_strength=prior_strength)
    build_tables.compute(ebd_file, sampling_file, output_folder, **options)
    tables = load_tables(output_folder)

    # Week 0, region-wide: 4 checklists (S1, S2, S3, S10); Mallard on S1 and S10 -> rate 2/4
    region_rate = 2 / 4
    expected = (1 + prior_strength * region_rate) / (3 + prior_strength)  # Marsh: 1 of 3 checklists
    assert tables.probabilities[0, 0, 0] == pytest.approx(expected)


def test_hotspots_need_enough_checklists(tiny_ebd):
    ebd_file, sampling_file, output_folder = tiny_ebd
    options = dict(TINY_OPTIONS, min_checklists=2)
    tables = build_tables.compute(ebd_file, sampling_file, output_folder, **options)
    assert tables.locality_ids() == ["L1"]  # L1 has 3 kept checklists, L2 only 1


def test_stakeout_hotspots_are_never_chosen():
    def info(name, count):
        return {"name": name, "number_of_checklists": count}

    hotspot_info = {
        "L1": info("Marsh", 900),
        "L2": info("stakeout Vagrant Warbler, Palo Alto (2022)", 2000),
        "L3": info("Park", 600),
        "L4": info("Pond", 100),
    }
    assert build_tables.choose_hotspots(hotspot_info, 500, None) == ["L1", "L3"]


def test_dropped_parent_hotspots_are_never_chosen():
    # Sunnyvale WPCP (L279204) is a parent hotspot whose children are among our hotspots
    hotspot_info = {
        "L279204": {
            "name": "Sunnyvale WPCP (please use a more specific hotspot where possible)",
            "number_of_checklists": 1141,
        },
        "L5": {"name": "Sunnyvale WPCP--East Pond", "number_of_checklists": 546},
    }
    assert build_tables.choose_hotspots(hotspot_info, 500, None) == ["L5"]


def test_hotspots_the_public_cannot_visit_are_never_chosen():
    # the name rule: "permit required", "restricted" or "private" in any case; "ONLY" is kept
    def info(name):
        return {"name": name, "number_of_checklists": 1000}

    hotspot_info = {
        "L1": info("EBMUD--Valle Vista Staging Area (permit required)"),
        "L2": info("Younger Lagoon (restricted; access only to the overhang)"),
        "L3": info("Spring Lakes Mobile Home Park--pond (PRIVATE)"),
        "L4": info("Ocean Beach-- across from Oceanside Water Polution Plant (FOR STATIONARY SEAWATCH ONLY)"),
        "L253857": info("Alcatraz Island"),
        "L6": info("Marsh"),
    }
    assert sorted(build_tables.choose_hotspots(hotspot_info, 500, None)) == ["L4", "L6"]


# hand-made records of rare species at our hotspots for count_rare_birds, from (species, date string, hotspot)
def rare_observations(records):
    observations = build_tables.Observations()
    observations.species_list = [{"common_name": "Vagrant"}, {"common_name": "Regular"}]
    observations.smallest_year, observations.largest_year = 2020, 2021
    for species, date, hotspot in records:
        observations.hotspot_species.append(species)
        observations.hotspot_days.append(day_number(date))
        observations.hotspot_weeks.append(year_and_week(date)[1])
        observations.hotspot_numbers.append(hotspot)
    return observations


def test_the_same_bird_at_neighboring_hotspots_counts_once():
    # Hotspots: 0 and 1 are about 3.3 km apart; 2 is about 30 km from both; 3 is 4.4 km from 1
    # but 7.8 km from 0 (so it is NOT merged into the bird first found at 0, even through 1).
    latitudes = [37.40, 37.43, 37.70, 37.47]
    longitudes = [-122.10, -122.10, -122.10, -122.10]
    observations = rare_observations(
        [
            (0, "2020-10-01", 0),
            (0, "2020-10-13", 0),  # bird A at hotspot 0, reported Oct 1-13
            (0, "2020-10-06", 1),
            (0, "2020-10-18", 1),  # 3.3 km and 5 days from A: the same bird, so
            # A is still reported on Oct 18
            (0, "2020-10-06", 2),  # 30 km away: a second bird
            (0, "2020-10-07", 3),  # 7.8 km from A's first hotspot: a third bird
            (0, "2020-12-15", 1),  # 58 days after hotspot 1's last record: a new
            # bird, and too late to merge into A
            (1, "2020-03-10", 0),  # a regular species: not counted
        ]
    )
    birds = build_tables.count_rare_birds(observations, [True, False], latitudes, longitudes)
    assert [(bird.hotspot, bird.first_day, bird.last_day) for bird in birds] == [
        (0, day_number("2020-10-01"), day_number("2020-10-18")),
        (2, day_number("2020-10-06"), day_number("2020-10-06")),
        (3, day_number("2020-10-07"), day_number("2020-10-07")),
        (1, day_number("2020-12-15"), day_number("2020-12-15")),
    ]
    assert birds[0].nights_reported() == 17
    assert len(birds[0].report_days) == 4  # Oct 1, 6, 13, 18 (Oct 6 and 18 at hotspot 1)
    birds_per_species, birds_per_hotspot, arrival_week_counts = build_tables.rare_bird_counts(birds, 2, 4)
    assert list(birds_per_species) == [4, 0]
    assert list(birds_per_hotspot) == [1, 1, 1, 1]
    # Arrival weeks are the weeks of the first records, week = (day of year - 1) // 7. In 2020 (a
    # leap year) Oct 1 is day 275 (week 39), Oct 6 day 280 (week 39), Oct 7 day 281 (week 40), and
    # Dec 15 day 350 (week 49)
    assert arrival_week_counts[39] == 2 and arrival_week_counts[40] == 1 and arrival_week_counts[49] == 1
    assert arrival_week_counts.sum() == 4


def test_a_long_silence_starts_a_new_bird_but_new_year_does_not():
    observations = rare_observations(
        [
            (0, "2020-02-01", 0),
            (0, "2020-02-04", 0),
            (0, "2020-02-11", 0),  # bird 1: Feb 1-11
            (0, "2020-03-01", 0),  # 19 days of silence: bird 2 ...
            (0, "2020-03-15", 0),  # ... exactly 14 days later: still bird 2
            (0, "2020-12-28", 0),
            (0, "2021-01-06", 0),  # bird 3, reported over New Year: one bird
        ]
    )
    birds = build_tables.count_rare_birds(observations, [True, False], [37.4], [-122.1])
    assert [bird.nights_reported() for bird in birds] == [10, 14, 9]
    # With a 7-day silence rule, Mar 1 and Mar 15 are two birds, and so are Dec 28 and Jan 6
    birds = build_tables.count_rare_birds(observations, [True, False], [37.4], [-122.1], new_bird_after_days=7)
    assert [bird.nights_reported() for bird in birds] == [10, 0, 0, 0, 0]


def test_birds_near_the_start_or_end_of_the_data_are_censored():
    observations = rare_observations(
        [
            (0, "2020-01-10", 0),  # first report 9 days after the data starts
            (0, "2020-06-01", 0),
            (0, "2020-06-09", 0),  # in the middle: we saw it leave
            (0, "2021-12-20", 0),  # last report 11 days before the data ends
            (0, "2021-12-01", 1),  # last report 30 days before the end: known
        ]
    )
    birds = build_tables.count_rare_birds(observations, [True, False], [37.4, 37.8], [-122.1, -122.1])
    number_censored = build_tables.mark_censored_birds(birds, day_number("2020-01-01"), day_number("2021-12-31"), 14)
    censored_by_first_report = {datetime.date.fromordinal(bird.first_day).isoformat(): bird.censored for bird in birds}
    assert censored_by_first_report == {
        "2020-01-10": True,
        "2020-06-01": False,
        "2021-12-20": True,
        "2021-12-01": False,
    }
    assert number_censored == 2


# A RareBird with a given stay, for the tests below (day numbers counted from 0)
def bird_with_stay(report_days, censored=False):
    bird = build_tables.RareBird(0, 0, min(report_days), 0)
    bird.last_day = max(report_days)
    bird.report_days = set(report_days)
    bird.censored = censored
    return bird


def test_share_still_reported_leaves_out_censored_birds_with_unknown_answers():
    birds = [
        bird_with_stay([0]),
        bird_with_stay([0]),
        bird_with_stay([0, 1]),
        bird_with_stay([0, 5]),
        bird_with_stay([0, 10], censored=True),
        bird_with_stay([0, 3], censored=True),
    ]
    # After 1 night: still reported for the birds with 1, 5, 10 and 3 nights; stopped for the two
    # one-day birds. Everyone's answer is known.
    assert build_tables.share_still_reported(birds, 1) == (pytest.approx(4 / 6), 6)
    # After 7 nights: only the censored 10-night bird is still reported; the censored 3-night bird
    # might have reached 7 nights after the data ended, so it is left out.
    assert build_tables.share_still_reported(birds, 7) == (pytest.approx(1 / 5), 5)
    assert build_tables.share_still_reported(birds, 0) == (pytest.approx(1.0), 6)


def test_report_rates_by_hand():
    birds = [
        bird_with_stay([0, 1, 9, 20]),  # days 1-19 in between, 2 with reports; 7-day block 1 (days 7-13) has one
        bird_with_stay([0, 1]),  # nothing in between
        bird_with_stay([0, 15]),  # days 1-14 in between, none reported; block 1 silent
    ]
    daily_rate, days_counted, weekly_rate, weeks_counted = build_tables.report_rates(birds)
    assert (days_counted, weeks_counted) == (19 + 14, 2)
    assert daily_rate == pytest.approx(2 / 33)
    assert weekly_rate == pytest.approx(1 / 2)


# The log-likelihood of a stay mixture, written out independently of pipeline/build_tables.py. A bird reported for
# k nights has P = q^k (1 - q) if it was seen to leave, and q^k if censored.
def direct_log_likelihood(nights, censored, fractions, stay_probabilities):
    total = 0.0
    for k, is_censored in zip(nights, censored):
        probability = 0.0
        for fraction, q in zip(fractions, stay_probabilities):
            probability += fraction * q**k * (1.0 if is_censored else 1 - q)
        total += math.log(probability)
    return total


def test_one_stay_type_fit_is_stays_over_stays_plus_leavings():
    # Closed form: q = (nights stayed) / (nights stayed + birds seen leaving)
    nights = [0, 1, 2, 5, 10]
    censored = [False, False, True, False, True]
    fractions, q, log_likelihood = build_tables.fit_stay_mixture(nights, censored, 1)
    assert q[0] == pytest.approx(18 / (18 + 3))
    assert log_likelihood == pytest.approx(direct_log_likelihood(nights, censored, [1.0], [18 / 21]))
    # Treating the censored birds as departures would wrongly shorten the stays: 18 / (18 + 5)
    assert build_tables.fit_stay_mixture(nights, [False] * 5, 1)[1][0] == pytest.approx(18 / 23)


def test_two_stay_type_fit_matches_a_brute_force_search():
    # Many one-day birds, a few that stay a little, and some long stayers (two of them censored)
    nights = numpy.array([0] * 8 + [1, 1, 1, 2, 3] + [20, 25, 40, 60, 90])
    censored = numpy.array([False] * 13 + [False, False, True, False, True])
    fractions, q, log_likelihood = build_tables.fit_stay_mixture(nights, censored, 2)
    assert log_likelihood == pytest.approx(direct_log_likelihood(nights, censored, fractions, q))

    # Try every (fraction, q_short, q_long) on a grid of 0.01 steps
    grid = numpy.round(numpy.arange(0.0, 1.0, 0.01), 2)
    # likelihood[g, i] = P(stay of bird i | stay probability grid[g])
    likelihood = grid[:, None] ** nights[None, :] * numpy.where(censored, 1.0, 1 - grid[:, None])
    best = (-numpy.inf, None)
    for fraction in grid[1:]:
        mixture = fraction * likelihood[:, None, :] + (1 - fraction) * likelihood[None, :, :]
        with numpy.errstate(divide="ignore"):
            totals = numpy.log(mixture).sum(axis=2)  # [q_short index, q_long index]
        a, b = numpy.unravel_index(numpy.argmax(totals), totals.shape)
        if totals[a, b] > best[0]:
            best = (totals[a, b], (fraction, grid[a], grid[b]))
    best_log_likelihood, (grid_fraction, grid_q_short, grid_q_long) = best
    # EM finds at least as good an answer as the grid, and close to the grid's best point
    assert log_likelihood >= best_log_likelihood - 1e-9
    if grid_q_short > grid_q_long:
        grid_fraction, grid_q_short, grid_q_long = 1 - grid_fraction, grid_q_long, grid_q_short
    assert fractions[0] == pytest.approx(grid_fraction, abs=0.02)
    assert q == pytest.approx([grid_q_short, grid_q_long], abs=0.02)


def test_two_stay_type_fit_recovers_a_known_mixture_despite_censoring():
    rng = numpy.random.default_rng(0)
    number_of_birds = 20_000
    true_fractions, true_q = numpy.array([0.6, 0.4]), numpy.array([0.3, 0.95])
    types = rng.choice(2, size=number_of_birds, p=true_fractions)
    # rng.geometric counts tries until the first "leave" (probability 1 - q); minus 1 gives nights
    stays = rng.geometric(1 - true_q[types]) - 1
    # The data ends at a random number of nights after each first report
    nights_until_data_ends = rng.integers(0, 60, size=number_of_birds)
    censored = stays >= nights_until_data_ends
    nights = numpy.minimum(stays, nights_until_data_ends)
    fractions, q, _ = build_tables.fit_stay_mixture(nights, censored, 2)
    assert fractions == pytest.approx(true_fractions, abs=0.02)
    assert q == pytest.approx(true_q, abs=0.01)
    # Ignoring the censoring would make long stayers look much shorter
    assert build_tables.fit_stay_mixture(nights, numpy.zeros(number_of_birds, dtype=bool), 2)[1][1] < 0.93


def test_measured_stays_go_into_the_alert_model():
    observations = build_tables.Observations()
    observations.species_list = [{"common_name": "Vagrant", "taxonomic_order": 1.0}]
    fit = {
        "fractions": [0.6, 0.4],
        "nightly_stay_probabilities": [0.3, 0.95],
        "weekly_stay_probabilities": [round(0.3**7, 4), round(0.95**7, 4)],
    }
    measurement = {"fit": fit, "weekly_report_rate": 0.65, "daily_report_rate": 0.2}
    settings = build_tables.make_alert_settings(
        observations, [True], numpy.array([9.0]), numpy.array([9.0]), numpy.ones(52), ["L1"], 9, measurement
    )
    assert settings["stay_types"][1] == {
        "name": "long stay",
        "fraction": 0.4,
        "nightly_stay_probability": 0.95,
        "weekly_stay_probability": round(0.95**7, 4),
    }
    assert settings["report_probability"] == 0.65
    assert settings["daily_report_probability"] == 0.2
    assert settings["assumed"] == ["detection_probability"]
    for name in ["stay_types", "report_probability", "daily_report_probability"]:
        assert name in settings["measured_from_data"]
    # Too few birds to fit: the assumed stays and report probability are kept, and labeled so
    settings = build_tables.make_alert_settings(
        observations,
        [True],
        numpy.array([1.0]),
        numpy.array([1.0]),
        numpy.ones(52),
        ["L1"],
        9,
        {"fit": None, "weekly_report_rate": None, "daily_report_rate": None},
    )
    assert settings["stay_types"] == assumed_alert_behavior()["stay_types"]
    assert set(settings["assumed"]) == {"detection_probability", "stay_types", "report_probability"}


def test_a_listed_hotspot_without_checklists_is_kept(tiny_ebd):
    # A test year must have exactly the training year's hotspots, even one nobody visited
    ebd_file, sampling_file, output_folder = tiny_ebd
    rows = [
        {"locality_id": "L1", "name": "Marsh", "county": "US-CA-085", "latitude": "37.4", "longitude": "-122.1"},
        {"locality_id": "L9", "name": "Closed Pond", "county": "US-CA-085", "latitude": "37.5", "longitude": "-122.2"},
    ]
    options = dict(TINY_OPTIONS, prior_strength=5.0, hotspot_rows=rows)
    tables = build_tables.compute(ebd_file, sampling_file, output_folder, **options)
    assert tables.locality_ids() == ["L1", "L9"]
    assert tables.checklist_counts[1].sum() == 0
    # With no checklists, its estimate is the region-wide rate: Mallard in week 0 is 2 of 4
    assert tables.probabilities[1, 0, 0] == pytest.approx(0.5)


def test_rare_species_are_the_ones_eBird_flags(tiny_ebd):
    ebd_file, sampling_file, output_folder = tiny_ebd
    build_tables.compute(ebd_file, sampling_file, output_folder, **TINY_OPTIONS)
    rows = {row["common_name"]: row for row in read_csv_rows(os.path.join(output_folder, "species_rarity.csv"))}

    # Every accepted, countable record in the county and year counts, on any checklist
    assert set(rows) == {"Mallard", "Song Sparrow", "Snowy Owl", "Vagrant Warbler"}
    assert rows["Song Sparrow"]["records"] == "3" and rows["Song Sparrow"]["rare"] == "no"
    assert rows["Snowy Owl"]["records"] == "4" and rows["Snowy Owl"]["records_flagged"] == "4"  # S4-S7
    assert rows["Snowy Owl"]["rare"] == "yes" and rows["Snowy Owl"]["in_detection_table"] == "no"
    assert rows["Vagrant Warbler"]["rare"] == "yes" and rows["Vagrant Warbler"]["in_detection_table"] == "yes"

    # One bird per (species, year, hotspot): the Snowy Owl's 4 records at L1 are one bird; the
    # warbler's backyard record is not at one of our hotspots, so it is one bird (at L2)
    assert rows["Snowy Owl"]["rare_birds_per_year_at_our_hotspots"] == "1.000"
    assert rows["Vagrant Warbler"]["rare_birds_per_year_at_our_hotspots"] == "1.000"

    settings = read_json(os.path.join(output_folder, ALERTS_FILE_NAME))
    assert [species["common_name"] for species in settings["rare_species"]] == ["Snowy Owl", "Vagrant Warbler"]
    assert settings["hotspot_weights"] == {"L1": 1.0, "L2": 1.0}
    # Arrival weeks: the owl's first record is in week 0, the warbler's in week 10, each spread
    # over +/- 2 weeks (wrapping from week 0 back to weeks 50 and 51)
    weights = numpy.array(settings["arrival_week_weights"])
    assert weights.sum() == pytest.approx(1.0)
    assert list(numpy.nonzero(weights)[0]) == [0, 1, 2, 8, 9, 10, 11, 12, 50, 51]
    # Detection is always assumed. With only 2 rare birds, too few to measure stays, the assumed
    # stays are kept too, and the file says so
    assert settings["detection_probability"] == assumed_alert_behavior()["detection_probability"]
    assert "stay_types" in settings["assumed"]

    # One row per rare bird. The owl's 4 records are all on Jan 5, 2024, 4 days after the data
    # starts, so it might have been there before: censored. The warbler (Mar 12) is not.
    stays = read_csv_rows(os.path.join(output_folder, build_tables.RARE_BIRD_STAYS_FILE_NAME))
    main_stays = [row for row in stays if row["new_bird_after_days"] == "14"]
    assert [
        (row["common_name"], row["first_report"], row["last_report"], row["censored"], row["report_nights"])
        for row in main_stays
    ] == [
        ("Snowy Owl", "2024-01-05", "2024-01-05", "yes", "0"),
        ("Vagrant Warbler", "2024-03-12", "2024-03-12", "no", "0"),
    ]
    assert sorted(set(row["new_bird_after_days"] for row in stays)) == ["14", "30", "7"]
    measurements = read_json(os.path.join(output_folder, build_tables.STAY_MEASUREMENTS_FILE_NAME))
    # Rare records: the owl's 4 (S4-S7) and the warbler's 2; the warbler's backyard record is not
    # at one of our hotspots
    assert measurements["rare_records_in_region"] == 6
    assert measurements["rare_records_at_our_hotspots"] == 5
    main = measurements["by_gap_definition"]["14"]
    assert (main["number_of_birds"], main["number_censored"], main["fit"]) == (2, 1, None)


def test_rare_species_leave_the_table_when_planning(tiny_ebd):
    ebd_file, sampling_file, output_folder = tiny_ebd
    build_tables.compute(ebd_file, sampling_file, output_folder, **TINY_OPTIONS)
    profile = load_profile(os.path.join(PROJECT_FOLDER, "experiments", "profiles", "stanford_car_budget.json"))

    # Without alerts, rare species are simply not part of the problem
    planning_problem, world_problem = load_problems(output_folder, None, profile, use_alerts=False)
    assert planning_problem.species_names == ["Mallard", "Song Sparrow"]

    # With alerts they come back, but only through alerts: their table column is all zeros, in the
    # planner's model and in a simulated world built from other tables (here: the same files)
    planning_problem, world_problem = load_problems(output_folder, output_folder, profile, use_alerts=True)
    for problem in [planning_problem, world_problem]:
        assert problem.species_names == ["Mallard", "Song Sparrow", "Snowy Owl", "Vagrant Warbler"]
        assert problem.hotspot_probabilities_by_week[:, :, 2:].max() == 0
    assert planning_problem.trip_probabilities_by_week.shape[2] == 2  # the table species only
    assert planning_problem.alert_model.arrivals_per_week.sum() == pytest.approx(2.0)  # 2 birds in 1 year


# zip a file the way macOS Finder does: the file itself plus a hidden "__MACOSX/._name" entry
def zip_like_finder(filename):
    zip_filename = filename + ".zip"
    name = os.path.basename(filename)
    with zipfile.ZipFile(zip_filename, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(filename, name)
        archive.writestr("__MACOSX/._" + name, "not data")
    return zip_filename


def test_zipped_files_give_the_same_tables(tiny_ebd, tmp_path):
    ebd_file, sampling_file, output_folder = tiny_ebd
    build_tables.compute(ebd_file, sampling_file, output_folder, **TINY_OPTIONS)
    zipped_folder = os.path.join(tmp_path, "tables_from_zip")
    build_tables.compute(zip_like_finder(ebd_file), zip_like_finder(sampling_file), zipped_folder, **TINY_OPTIONS)
    plain = load_tables(output_folder)
    zipped = load_tables(zipped_folder)
    assert numpy.array_equal(plain.probabilities, zipped.probabilities)
    assert numpy.array_equal(plain.checklist_counts, zipped.checklist_counts)
    assert plain.species_names() == zipped.species_names()


def test_a_zip_with_two_files_is_refused(tmp_path):
    zip_filename = os.path.join(tmp_path, "two.zip")
    with zipfile.ZipFile(zip_filename, "w") as archive:
        archive.writestr("a.txt", "x")
        archive.writestr("b.txt", "y")
    with pytest.raises(ValueError):
        open_text_file(zip_filename)


def test_week_pooling_wraps_around_new_year():
    counts = numpy.zeros(52)
    counts[0] = 1.0
    pooled = build_tables.pool_neighboring_weeks(counts, 1, week_axis=0)
    assert pooled[51] == 1.0 and pooled[0] == 1.0 and pooled[1] == 1.0 and pooled.sum() == 3.0


def test_year_and_week():
    assert build_tables.year_and_week("2024-01-01") == (2024, 0)
    assert build_tables.year_and_week("2024-01-08") == (2024, 1)
    assert build_tables.year_and_week("2024-12-31") == (2024, 51)  # day 366 folds into the last week


def test_parse_counties():
    assert build_tables.parse_counties("all") == []
    assert "US-CA-085" in build_tables.parse_counties("bay_area")
    assert build_tables.parse_counties("US-CA-085, US-CA-081") == ["US-CA-085", "US-CA-081"]


# a smoke test on eBird's real sample download
SAMPLE_FOLDER = os.path.join(PROJECT_FOLDER, "data", "ebd_sample")
SAMPLE_EBD = os.path.join(SAMPLE_FOLDER, "ebd_US-AL-125_202503_202503_smp_relMar-2025.txt")
SAMPLE_SAMPLING = os.path.join(SAMPLE_FOLDER, "ebd_US-AL-125_202503_202503_smp_relMar-2025_sampling.txt")


@pytest.mark.slow
@pytest.mark.skipif(
    not os.path.exists(SAMPLE_EBD),
    reason="needs eBird's sample download for US-AL-125, March 2025, in data/ebd_sample/",
)
def test_real_sample_download(tmp_path):
    tables = build_tables.compute(
        SAMPLE_EBD, SAMPLE_SAMPLING, os.path.join(tmp_path, "tables"), counties=[], min_checklists=5
    )
    assert tables.number_of_hotspots() > 0
    for hotspot in tables.hotspots:
        assert hotspot["number_of_checklists"] >= 5
    assert tables.number_of_species() > 50
    assert 0.0 <= tables.probabilities.min() and tables.probabilities.max() <= 1.0


def test_start_times_in_minutes():
    assert build_tables.start_minutes("07:45:00") == 465 and build_tables.start_minutes("") == -1
