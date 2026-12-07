"""pipeline/build_hub_tables.py on a small made-up eBird Basic Dataset (the EBD's columns, tab-separated, gzipped).

Covers the checklist filters, groups, hotspot choice, smoothing worked out by hand, the nearby prior scaled to list length
against a plain loop, the per-hub rarity rule, rare birds, and that the result plans.
"""

import gzip
import json
import math
import os

import numpy
import pytest

from bigbird.continental.model import ContinentalModel, build_packages, hub_folder
from bigbird.continental.planner import ContinentalProblem, state_on_january_1
from bigbird.continental.profile import load_big_year_profile
from bigbird.inputs import load_tables, read_json
from pipeline import build_hub_tables as builder

SAMPLING_COLUMNS = [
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
OBSERVATION_COLUMNS = SAMPLING_COLUMNS + [
    "CATEGORY",
    "COMMON NAME",
    "SCIENTIFIC NAME",
    "EXOTIC CODE",
    "APPROVED",
    "REVIEWED",
]

CATALOG = {
    "radius_km": 100,
    "hubs": [
        {"id": "east", "name": "East", "latitude": 40.0, "longitude": -75.0, "airport": "EEE", "region": "US-PA"},
        {"id": "west", "name": "West", "latitude": 37.6, "longitude": -122.3, "airport": "WWW", "region": "US-CA"},
    ],
}

# (locality id, name, latitude, longitude)
PLACES = [
    ("L1", "East Marsh", 40.05, -75.0),
    ("L2", "East Woods", 40.0, -75.10),
    ("L3", "East Park", 39.95, -74.9),
    ("L3C", "East Park--Pond", 39.96, -74.88),
    ("L4", "stakeout Vagrant Owl", 40.02, -75.02),
    ("L5", "West Shore", 37.6, -122.25),
    ("L6", "West Hills", 37.5, -122.2),
    ("L7", "Far Away", 10.0, 10.0),
]


def write_ebd(folder):
    sampling, observations = [], []
    number = [0]

    def checklist(place, date, species, protocol="Traveling", minutes=60, km=2, complete="1", group="", reviewed=()):
        number[0] += 1
        locality, name, latitude, longitude = place
        row = {
            "SAMPLING EVENT IDENTIFIER": "S{}".format(number[0]),
            "LOCALITY": name,
            "LOCALITY ID": locality,
            "LOCALITY TYPE": "H",
            "LATITUDE": str(latitude),
            "LONGITUDE": str(longitude),
            "OBSERVATION DATE": date,
            "PROTOCOL TYPE": protocol,
            "DURATION MINUTES": str(minutes),
            "EFFORT DISTANCE KM": str(km),
            "NUMBER OBSERVERS": "1",
            "ALL SPECIES REPORTED": complete,
            "GROUP IDENTIFIER": group,
            "COUNTY": "X",
        }
        sampling.append(row)
        for common in species:
            observation = dict(row)
            observation.update(
                {
                    "CATEGORY": "species",
                    "COMMON NAME": common,
                    "SCIENTIFIC NAME": common + "us",
                    "EXOTIC CODE": "",
                    "APPROVED": "1",
                    "REVIEWED": "1" if common in reviewed else "0",
                }
            )
            observations.append(observation)

    places = {place[0]: place for place in PLACES}
    for day in range(1, 29):  # four weeks of January 2024, every day
        date = "2024-01-{:02d}".format(day)
        checklist(places["L1"], date, ["Robin", "Heron"] if day % 2 == 0 else ["Robin"])
        checklist(places["L2"], date, ["Robin", "Woodpecker"])
        checklist(places["L3"], date, ["Robin"])
        checklist(places["L3C"], date, ["Robin", "Duck"])
        checklist(places["L4"], date, ["Vagrant Owl"], reviewed=["Vagrant Owl"])
        checklist(places["L5"], date, ["Gull"] + (["Lost Warbler"] if day <= 3 else []), reviewed=["Lost Warbler"])
        checklist(places["L6"], date, ["Gull", "Quail"])
        checklist(places["L7"], date, ["Gull"])
    # checklists that must not count: incomplete, too long, a group's second copy, wrong protocol
    checklist(places["L1"], "2024-01-02", ["Ghost"], complete="0")
    checklist(places["L1"], "2024-01-02", ["Ghost"], minutes=400)
    checklist(places["L1"], "2024-01-02", ["Ghost"], protocol="Incidental")
    checklist(places["L2"], "2024-01-03", ["Grouped"], group="G1")
    checklist(places["L2"], "2024-01-03", ["Grouped"], group="G1")
    for name, rows, columns in [
        ("sampling.txt.gz", sampling, SAMPLING_COLUMNS),
        ("observations.txt.gz", observations, OBSERVATION_COLUMNS),
    ]:
        with gzip.open(os.path.join(folder, name), "wt", encoding="utf-8") as f:
            f.write("\t".join(columns) + "\n")
            for row in rows:
                f.write("\t".join(row[column] for column in columns) + "\n")
    return os.path.join(folder, "sampling.txt.gz"), os.path.join(folder, "observations.txt.gz")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    folder = tmp_path_factory.mktemp("ebd")
    catalog = os.path.join(folder, "catalog.json")
    with open(catalog, "w") as f:
        json.dump(CATALOG, f)
    sampling, observations = write_ebd(str(folder))
    out = os.path.join(folder, "model")
    builder.build([sampling], [observations], out, 2024, 2024, catalog=catalog, log=lambda text: None)
    return out


# the same tables with the hub's rate as the prior and the week before and after pooled, for the smoothing worked out by
# hand
@pytest.fixture(scope="module")
def built_with_hub_rate(tmp_path_factory):
    folder = tmp_path_factory.mktemp("ebd_hub_rate")
    catalog = os.path.join(folder, "catalog.json")
    with open(catalog, "w") as f:
        json.dump(CATALOG, f)
    sampling, observations = write_ebd(str(folder))
    out = os.path.join(folder, "model")
    builder.build(
        [sampling], [observations], out, 2024, 2024, catalog=catalog, log=lambda text: None, prior="hub", window="1"
    )
    return out


def test_hotspots_chosen(built):
    east = load_tables(hub_folder(built, "east"))
    names = [h["name"] for h in east.hotspots]
    assert "stakeout Vagrant Owl" not in names  # a stakeout
    assert set(names) == {
        "East Marsh",
        "East Woods",
        "East Park",
        "East Park--Pond",
    }  # every other hotspot, a parent with its child too
    west = load_tables(hub_folder(built, "west"))
    assert "Far Away" not in [h["name"] for h in west.hotspots]  # in no hub
    settings = read_json(os.path.join(built, "build_settings.json"))
    assert "no minimum, no cap" in settings["hotspots"] and settings["prior"] == "nearby, scaled to list length"


def test_filters_and_smoothing_by_hand(built_with_hub_rate):
    east = load_tables(hub_folder(built_with_hub_rate, "east"))
    species = east.species_names()
    assert "Ghost" not in species  # incomplete, too long, incidental
    marsh = [h["name"] for h in east.hotspots].index("East Marsh")
    woods = [h["name"] for h in east.hotspots].index("East Woods")
    # Grouped: one copy of the group's checklist, on Jan 3 (week 0)
    assert east.checklist_counts[woods, 0] == (7 + 1) + 7  # pooled weeks 51 (none), 0 (7 + the group's one copy), 1
    # Heron at the marsh in week 1 (Jan 8-14): pooled weeks 0-2: Heron on even days 2..20 = 10 of 21 checklists;
    # the hub's rate those weeks: 10 detections in 4 x 21 + 1 (the group's) = 85 checklists; prior strength 5
    heron = species.index("Heron")
    expected = (10 + 5 * 10 / 85) / (21 + 5)
    assert east.probabilities[marsh, 1, heron] == pytest.approx(expected, rel=1e-6)


# The nearby prior scaled to list length (report Sec. 3.1), worked out with plain loops. For hotspot i, week w, species s:
#     near = (sum over j != i of w_ij x pooled detections_j + 2 x hub rate) / (sum over j != i of w_ij x pooled checklists_j + 2),
#     w_ij = exp(-km_ij / 3); then times lambda_i = (detections_i + 20) / (sum over weeks of checklists_i x the prior's list length + 20)
#     (at most 1); the table is (pooled detections + 5 x prior) / (pooled checklists + 5).
# Weeks are pooled with a window set by the hotspot's size: every East hotspot has 28-29 checklists ("20-49"), so +-8 weeks,
# for its own counts and for everything in its prior.
def test_the_tables_shrink_toward_the_nearby_prior_scaled_to_list_length(built, tmp_path):
    from pipeline.suggest_hubs import km_from

    catalog = os.path.join(str(tmp_path), "catalog.json")
    with open(catalog, "w") as f:
        json.dump(CATALOG, f)
    sampling, observations = write_ebd(str(tmp_path))
    hubs = builder.load_hub_catalog(catalog)
    chosen = builder.choose_hotspots([sampling], hubs, 2024, 2024, lambda text: None)
    raw = {}
    builder.count_and_build(
        [sampling], [observations], hubs, chosen, 2024, 2024, 5.0, 0.5, lambda text: None, raw=raw, prior="hub"
    )
    east = load_tables(hub_folder(built, "east"))
    data = raw[0]
    found, counts, spots = data["found"], data["counts"], data["spots"]
    assert [spot["locality_id"] for spot in spots] == east.locality_ids()
    assert all(20 <= total < 50 for total in counts.sum(axis=1))
    # the +-8 weeks, each times the default reach's multiplier (a borrowed week counts at most so many checklists)
    m = builder.reach_multipliers(counts.sum(axis=0), builder.DEFAULT_REACH)
    pool = lambda a: sum(
        m[:, offset + 8].reshape((1, 52) + (1,) * (a.ndim - 2)) * numpy.roll(a, offset, axis=1)
        for offset in range(-8, 9)
    )
    pf, pn = pool(found), pool(counts)
    hub_rate = pf.sum(axis=0) / numpy.maximum(pn.sum(axis=0), 1)[:, None]
    count = len(spots)
    prior = numpy.zeros_like(pf)
    for i in range(count):
        top, bottom = 2.0 * hub_rate, numpy.full(52, 2.0)
        for j in range(count):
            if j != i:
                weight = math.exp(
                    -float(
                        km_from(
                            spots[i]["latitude"],
                            spots[i]["longitude"],
                            numpy.array([spots[j]["latitude"]]),
                            numpy.array([spots[j]["longitude"]]),
                        )[0]
                    )
                    / 3.0
                )
                top = top + weight * pf[j]
                bottom = bottom + weight * pn[j]
        prior[i] = top / bottom[:, None]
        factor = (found[i].sum() + 20.0) / ((counts[i] * prior[i].sum(axis=1)).sum() + 20.0)
        prior[i] = numpy.minimum(prior[i] * factor, 1.0)
    expected = (pf + 5.0 * prior) / (pn[:, :, None] + 5.0)
    column = {name: number for number, name in enumerate(east.species_names())}
    order = [column[name] for name in data["species"]]
    assert east.probabilities.dtype == numpy.float32
    assert numpy.allclose(east.probabilities[:, :, order], expected, rtol=1e-5, atol=1e-7)


def test_each_hotspot_gets_its_window_by_size_and_its_reference_minutes(built):
    counts = numpy.zeros((5, 52))
    counts[:, 0] = [5, 30, 100, 300, 900]
    assert builder.window_of_rows(counts, "by-size") == ["8", "8", "tri8", "tri6", "tri3"]
    assert builder.window_of_rows(counts, "1") == ["1"] * 5
    assert builder.WINDOWS["tri3"] == pytest.approx([0.25, 0.5, 0.75, 1.0, 0.75, 0.5, 0.25])
    east = load_tables(hub_folder(built, "east"))
    assert east.metadata["window"] == "by-size" and east.metadata["effort_gamma"] == builder.EFFORT_GAMMA
    assert east.metadata["effort_gamma_thin"] == 0.3 and east.metadata["effort_thin_below"] == 50
    assert all(hotspot["reference_minutes"] == 60.0 for hotspot in east.hotspots)  # every toy checklist is 60 minutes
    settings = read_json(os.path.join(built, "build_settings.json"))
    assert (
        settings["window"] == "by-size"
        and settings["size_windows"] == builder.SIZE_WINDOWS
        and settings["effort_gamma"] == 0.5
    )
    assert settings["effort_gamma_thin"] == 0.3 and settings["effort_thin_below"] == 50
    # the planner reads a hotspot's training checklists from checklist_counts.npy (3 weeks a count): East's 28-29 each, all thin
    from bigbird.continental.model import effort_gammas

    assert sorted(east.checklist_counts.sum(axis=1) / 3) == [28, 28, 28, 29]
    assert effort_gammas(east).tolist() == [0.3] * 4
    assert builder.reference_minutes([30.0, numpy.nan, 90.0]).tolist() == [
        30.0,
        60.0,
        90.0,
    ]  # none counted: the hotspots' mean
    assert east.metadata["effort_reference"] == "power" and settings["effort_reference"] == "power"


def test_the_reference_length_is_the_power_mean_for_the_hotspots_gamma():
    # (mean of d^gamma)^(1/gamma): 16 and 64 minutes at gamma 0.5 -> ((4 + 8) / 2)^2 = 36, under their mean 40; so the adjustment
    # (d / 36)^0.5 averages exactly 1 over them, where (d / 40)^0.5 averages 0.95 and the tables would promise too few species
    rows, minutes = numpy.array([0, 0, 1, 2]), [16.0, 64.0, 30.0, 0.0]
    powers = builder.power_means(rows, minutes, 4, 0.5)
    assert powers[:2].tolist() == pytest.approx([36.0, 30.0])
    assert numpy.isnan(powers[2]) and numpy.isnan(powers[3])  # only zero-length checklists, none
    assert numpy.mean((numpy.array([16.0, 64.0]) / powers[0]) ** 0.5) == pytest.approx(1.0)
    assert builder.power_means(rows, minutes, 4, 0.3)[0] == pytest.approx(((16**0.3 + 64**0.3) / 2) ** (1 / 0.3))
    with pytest.raises(ValueError):
        builder.count_and_build([], [], {}, {}, 2024, 2024, 5.0, 0.5, lambda text: None, effort_reference="median")


def test_the_popular_design_keeps_the_earlier_tables_settings(tmp_path):
    catalog = os.path.join(str(tmp_path), "catalog.json")
    with open(catalog, "w") as f:
        json.dump(CATALOG, f)
    sampling, observations = write_ebd(str(tmp_path))
    out = os.path.join(str(tmp_path), "model")
    builder.build(
        [sampling],
        [observations],
        out,
        2024,
        2024,
        catalog=catalog,
        log=lambda text: None,
        design="popular",
        min_checklists=1,
    )
    east = load_tables(hub_folder(out, "east"))
    assert (
        east.metadata["window"] == "1"
        and east.metadata["effort_gamma"] is None
        and "effort_gamma_thin" not in east.metadata
    )
    assert not any("reference_minutes" in hotspot for hotspot in east.hotspots)
    with pytest.raises(ValueError):
        builder.build(
            [sampling], [observations], out, 2024, 2024, catalog=catalog, log=lambda text: None, window="week"
        )


def test_rarity_per_hub_and_rare_birds(built):
    assert read_json(os.path.join(hub_folder(built, "west"), "rare_species.json")) == ["Lost Warbler"]
    assert (
        read_json(os.path.join(hub_folder(built, "east"), "rare_species.json")) == []
    )  # the owl's hotspot is a stakeout
    alerts = read_json(os.path.join(built, "alerts.json"))
    warbler = [rare for rare in alerts["rare_species"] if rare["common_name"] == "Lost Warbler"][0]
    assert warbler["arrivals_per_year"] == {"west": 1.0}  # one bird (Jan 1-3), one year
    assert warbler["alert_only"]  # rare in every hub where it was recorded
    assert sum(stay["fraction"] for stay in alerts["stay_types"]) == pytest.approx(1.0)


def test_rare_birds_split_on_a_long_gap():
    days = [1, 2, 3, 30, 31]
    birds = builder.rare_birds([("X", "L1", day) for day in days])
    assert sorted((first, last) for name, first, last, reported in birds) == [(1, 3), (30, 31)]


def test_the_stay_fit_finds_two_types():
    rng = numpy.random.default_rng(0)
    nights = numpy.concatenate([rng.geometric(1 - 0.05, 600) - 1, rng.geometric(1 - 0.9, 400) - 1])
    short, long = builder.fit_stay_types(nights)
    assert short["nightly_stay_probability"] < 0.2 and long["nightly_stay_probability"] > 0.8
    assert long["fraction"] == pytest.approx(0.4, abs=0.08)


def test_the_built_model_plans(built):
    build_packages(built, load_big_year_profile())
    model = ContinentalModel(built, "car")
    assert "Lost Warbler" in model.species_names
    problem = ContinentalProblem(model, load_big_year_profile(values={"annual_budget_dollars": 3000}), 2024)
    plan, route = problem.plan_season(state_on_january_1(problem))
    assert route.feasible and route.value > 0


def test_visit_hours_are_the_median_checklist(built):
    east = load_tables(hub_folder(built, "east"))
    assert all(h["visit_hours"] == pytest.approx(1.0) for h in east.hotspots)  # every made-up checklist is 60 minutes
    assert builder.visit_hours([30, 45, 200]) == pytest.approx(0.75)
    assert builder.visit_hours([5, 5, 8]) == builder.MIN_VISIT_HOURS
    assert builder.visit_hours([]) == builder.DEFAULT_VISIT_HOURS


# The made-up EBD as it is, with a second "Robin" row (a subspecies, category issf) after the first on every L2 checklist,
# and with every row shuffled so the repeats are far from their first rows, gives the same tables and the same repeats
# reported.
def test_a_species_is_counted_once_per_checklist_in_any_order(tmp_path):
    import random

    catalog = os.path.join(str(tmp_path), "catalog.json")
    with open(catalog, "w") as f:
        json.dump(CATALOG, f)
    sampling, observations = write_ebd(str(tmp_path))
    with gzip.open(observations, "rt", encoding="utf-8") as f:
        header, rows = f.readline(), f.readlines()
    columns = header.rstrip("\n").split("\t")
    category, _, name = (
        columns.index("CATEGORY"),
        columns.index("SAMPLING EVENT IDENTIFIER"),
        columns.index("COMMON NAME"),
    )
    locality = columns.index("LOCALITY ID")

    def repeat(row):
        fields = row.rstrip("\n").split("\t")
        fields[category] = "issf"
        return "\t".join(fields) + "\n"

    adjacent = []
    for row in rows:
        adjacent.append(row)
        fields = row.rstrip("\n").split("\t")
        if fields[locality] == "L2" and fields[name] == "Robin":
            adjacent.append(repeat(row))
    shuffled = list(adjacent)
    random.Random(1).shuffle(shuffled)
    added = len(adjacent) - len(rows)
    assert added == 28
    built_tables, reports = {}, {}
    for label, lines in [("none", rows), ("adjacent", adjacent), ("shuffled", shuffled)]:
        path = os.path.join(str(tmp_path), label + ".txt.gz")
        with gzip.open(path, "wt", encoding="utf-8") as f:
            f.write(header)
            f.writelines(lines)
        said = []
        out = os.path.join(str(tmp_path), "model_" + label)
        builder.build([sampling], [path], out, 2024, 2024, catalog=catalog, log=said.append)
        built_tables[label] = {
            hub["id"]: load_tables(hub_folder(out, hub["id"]))
            for hub in CATALOG["hubs"]
            if os.path.isdir(hub_folder(out, hub["id"]))
        }
        reports[label] = [line for line in said if "detections counted" in line][0]
    for label in ["adjacent", "shuffled"]:  # (a hub's species are in the order the file first names them)
        for hub_id, tables in built_tables["none"].items():
            other = built_tables[label][hub_id]
            assert sorted(other.species_names()) == sorted(tables.species_names())
            column = {name: number for number, name in enumerate(other.species_names())}
            for number, name in enumerate(tables.species_names()):
                assert numpy.array_equal(other.probabilities[:, :, column[name]], tables.probabilities[:, :, number]), (
                    label,
                    hub_id,
                    name,
                )
            assert numpy.array_equal(other.checklist_counts, tables.checklist_counts)
    assert "{} more rows".format(added) in reports["adjacent"] and "{} more rows".format(added) in reports["shuffled"]


def test_a_thin_week_does_not_take_a_busy_weeks_species():
    # A hub with 25 checklists in week 13, 3,500 in week 21 and two a week otherwise; 25 summer birds are there only in
    # weeks 19-23. Pooled by raw counts, week 13 takes on week 21's species. With the default reach, the summer birds'
    # chance in week 13 is at most a fifth of week 21's, and a checklist there expects the residents it finds.
    import numpy

    rng = numpy.random.default_rng(0)
    hotspots, species = 40, 30
    weekly = numpy.full(52, 2.0)
    weekly[13], weekly[21] = 25, 3500
    share = numpy.r_[numpy.full(4, 0.2), numpy.full(hotspots - 4, 0.2 / (hotspots - 4))]
    counts = numpy.array([rng.multinomial(int(n), share) for n in weekly], dtype=float).T  # [hotspot, week]
    rates = numpy.zeros((52, species))
    rates[:, :5] = 0.4  # 5 residents
    rates[19:24, 5:] = 0.35  # 25 summer birds
    found = rng.binomial(counts.astype(int)[:, :, None], rates[None]).astype(numpy.float32)
    spots = [
        {"locality_id": "L%d" % i, "latitude": 64.5 + 0.004 * (i % 8), "longitude": -165.4 + 0.004 * (i // 8)}
        for i in range(hotspots)
    ]
    weights = counts[:, 13] / counts[:, 13].sum()  # where week 13's checklists were

    def week_13(reach):
        P = builder.hub_probabilities(
            found, counts.astype(numpy.float32), spots, 5.0, prior="nearby", window="by-size", reach=reach
        )[0]
        return float(P[:, 13, 5:].mean()) / float(P[:, 21, 5:].mean()), float(weights @ P[:, 13].sum(axis=1))

    share_before, expected_before = week_13(None)
    share_after, expected_after = week_13(builder.DEFAULT_REACH)
    assert share_before > 0.8 and expected_before > 3.0  # without the reach, week 13 looks like week 21
    assert share_after <= 0.2  # the summer birds stay in summer
    assert abs(expected_after - 2.0) <= 0.3  # 5 residents at 0.4: 2 species a checklist
