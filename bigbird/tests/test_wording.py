"""The words (bigbird/wording/).

Every outcome code has a template, the templates stay grammatical for 0, 1 and many and for lists of one, two and many, no
template uses a semicolon, "!" or an em dash of its own, and every outcome code the screens produce on the toy world is one
bigbird/wording/ knows.
"""

import datetime
import json
import os
import re

import pytest

from bigbird import recommend, wording
from bigbird.tests import toy_world
from bigbird.tests.conftest import PROJECT_FOLDER

CAR_PROFILE = os.path.join(PROJECT_FOLDER, "bigbird", "tests", "profile_400.json")
FREE_PROFILE = os.path.join(PROJECT_FOLDER, "bigbird", "demo", "profile.json")
WEEK = {"first": "2025-11-12", "last": "2025-11-18"}
NAMES = [{"typed": "Hermit Thursh", "suggestions": ["Hermit Thrush", "Varied Thrush"]}]
CHANGES = [
    {"species": "Rusty Blackbird", "before": 0.3, "after": 0.7},
    {"species": "Bar-tailed Godwit", "before": 0.7, "after": 0.6},
]
FORBIDDEN_WORDS = [
    "here's",
    "great",
    "seamless",
    "unlock",
    "dive",
    "crucial",
    "perfect",
    "simply",
    "just ",
    "actually",
    "let's",
    "smart",
    "point",
]  # "point": no percentage points anywhere

# one example of every outcome code, with made-up numbers in the shapes the screens produce
VERDICTS = [
    {
        "code": "go_on_day",
        "chosen_day": "2025-11-12",
        "chance_chosen": 0.7,
        "planned_day": "2025-11-10",
        "chance_planned": 0.45,
    },
    {
        "code": "swap_days",
        "bird_outing": 2,
        "other_outing": 1,
        "chosen_day": "2025-11-10",
        "planned_day": "2025-11-11",
        "net_change": 0.3,
        "changes": CHANGES,
    },
    {
        "code": "keep_plan",
        "reason": "not_better",
        "planned_day": "2025-11-10",
        "chance_planned": 0.45,
        "chosen_day": "2025-11-12",
        "chance_chosen": 0.5,
    },
    {
        "code": "keep_plan",
        "reason": "swap_does_not_pay",
        "planned_day": "2025-11-10",
        "chance_planned": 0.45,
        "chosen_day": "2025-11-12",
        "chance_chosen": 0.7,
        "net_change": -0.1,
        "changes": CHANGES,
    },
    {
        "code": "keep_plan",
        "reason": "same_day",
        "planned_day": "2025-11-10",
        "chance_planned": 0.45,
        "chosen_day": "2025-11-10",
        "chance_chosen": 0.45,
    },
    {
        "code": "extra_trip",
        "chosen_day": "2025-11-15",
        "gain": 2.05,
        "bird_expected": 0.55,
        "others_expected": 7.4,
        "loss": 5.9,
        "cost": 54.5,
    },
    {
        "code": "no_extra_trip",
        "chosen_day": "2025-11-12",
        "gain": -3.35,
        "bird_expected": 0.55,
        "others_expected": 7.4,
        "loss": 11.3,
        "cost": 54.5,
    },
    {
        "code": "your_time",
        "chosen_day": "2025-11-13",
        "chance_chosen": 0.5,
        "trip_hours": 7.45,
        "birds_per_year": 10.1,
        "comes_back": True,
    },
    {
        "code": "your_time",
        "chosen_day": "2025-11-13",
        "chance_chosen": 0.5,
        "trip_hours": 7.45,
        "birds_per_year": 0.3,
        "comes_back": False,
    },
    {"code": "on_plan", "day": "2025-11-10", "outing": None},
    {"code": "on_plan", "day": "2025-11-11", "outing": 2},
    {"code": "saves_money", "saved_for": WEEK, "visit": None, "cost": 28.4, "expected_then": 11.3},
    {"code": "saves_money", "saved_for": WEEK, "visit": WEEK, "still_there": 0.15, "cost": 28.4, "expected_then": 11.3},
    {"code": "later_visit", "visit": WEEK, "still_there": 0.65},
    {"code": "not_in_plan"},
    {"code": "out_of_reach"},
    {"code": "cannot_afford"},
    {
        "code": "keep_plan",
        "reason": "too_long",
        "planned_day": "2025-11-12",
        "chance_planned": 0.3,
        "chosen_day": "2025-11-10",
        "chance_chosen": 0.7,
        "bird_outing": 2,
    },
]
WARNINGS = [
    {"code": "year_list_old", "days": 8, "newest": "2025-11-02"},
    {"code": "tables_old", "months": 18, "last_year": 2024},
    {"code": "species_not_matched", "names": NAMES},
    {"code": "not_one_species", "names": ["gull sp."]},
    {"code": "hotspots_not_matched", "names": [{"typed": "Bayshor", "suggestions": []}]},
    {"code": "alert_species_in_tables", "species": "Snow Goose"},
    {"code": "alert_species_unknown", "names": NAMES},
    {"code": "alert_species_elsewhere", "species": "Aplomado Falcon"},
    {"code": "money_not_used", "dollars": 50.0},
    {"code": "rest_no_longer_fits", "hours": 2.5},
    {"code": "several_alerts", "count": 2, "species": "Mega rarity 1"},
]
REASONS = [
    {"code": "why_now", "species": "Mute Swan", "chance_now": 0.6, "later_best": 0.2},
    {"code": "can_wait", "hotspot": "Presidio--Battery Godfrey", "week": WEEK},
]


def all_texts():
    """Every text the outcome codes can give, for the rule checks below."""
    texts = []
    for verdict in VERDICTS:
        texts.extend(wording.chase_verdict(verdict))
        texts.append(wording.alert_in_plan(verdict)) if verdict["code"] in wording.CHASE_VERDICT_CODES[6:] else None
    texts.extend(wording.warning(item) for item in WARNINGS)
    for reason in REASONS:
        texts.extend(wording.outing_reason(reason))
    texts.extend(wording.note(code) for code in wording.NOTE_CODES)
    texts.extend(wording.no_second_outing(code) for code in wording.NO_SECOND_OUTING_CODES)
    texts.extend(wording.other_outing_label(code) for code in wording.OTHER_OUTING_CODES)
    texts.extend(
        wording.chase_message(message) for message in [{"code": "no_alerts"}, {"code": "no_alert_for", "names": NAMES}]
    )
    texts.append(wording.week_boundary({"week": 45, "last_day": "2025-11-11", "next_day": "2025-11-12"}))
    texts.append(wording.chance_legend(0.7))
    return texts


def test_every_verdict_is_a_headline_plus_one_line():
    """The line has at most 2 sentences and 110 characters, and the headline is one short phrase with no full stop."""
    for verdict in VERDICTS:
        headline, line = wording.chase_verdict(verdict)
        sentences = len(re.findall(r"[.?](\s|$)", line))
        assert sentences <= 2 and len(line) <= 110, (verdict["code"], line)
        assert not headline.endswith(".") and len(headline) <= 70, (verdict["code"], headline)


def test_every_outcome_code_has_a_template():
    assert sorted(set(verdict["code"] for verdict in VERDICTS)) == sorted(wording.CHASE_VERDICT_CODES)
    assert sorted(item["code"] for item in WARNINGS) == sorted(wording.WARNING_CODES)
    assert sorted(reason["code"] for reason in REASONS) == sorted(wording.REASON_CODES)
    for text in all_texts():
        assert isinstance(text, str) and text != ""
    with pytest.raises(ValueError):
        wording.chase_verdict({"code": "no_such_code"})


def headlines_and_sentences():
    """The texts that are headlines, labels or values (no full stop), and those that are full sentences (one)."""
    headlines = [wording.chase_verdict(verdict)[0] for verdict in VERDICTS]
    headlines += [wording.outing_reason(reason)[0] for reason in REASONS] + [
        wording.outing_reason(reason)[1] for reason in REASONS
    ]
    headlines += [wording.other_outing_label(code) for code in wording.OTHER_OUTING_CODES]
    headlines += [
        wording.alert_in_plan(verdict) for verdict in VERDICTS if verdict["code"] in wording.CHASE_VERDICT_CODES[6:]
    ]
    sentences = [wording.warning(item) for item in WARNINGS]
    sentences += [wording.note(code) for code in wording.NOTE_CODES if code != "road_times"]
    sentences += [wording.no_second_outing(code) for code in wording.NO_SECOND_OUTING_CODES]
    sentences += [
        wording.chase_message(message) for message in [{"code": "no_alerts"}, {"code": "no_alert_for", "names": NAMES}]
    ]
    sentences += [
        wording.week_boundary({"week": 45, "last_day": "2025-11-11", "next_day": "2025-11-12"}),
        wording.chance_legend(0.7),
    ]
    sentences += [
        wording.chase_verdict(verdict)[1]
        for verdict in VERDICTS
        if verdict["code"]
        in [
            "swap_days",
            "extra_trip",
            "no_extra_trip",
            "on_plan",
            "saves_money",
            "later_visit",
            "not_in_plan",
            "out_of_reach",
            "cannot_afford",
        ]
    ]
    return headlines, sentences


def test_no_template_uses_a_semicolon_an_exclamation_mark_or_an_em_dash():
    for text in all_texts():
        own = text.replace(wording.hotspot_text("Presidio--Battery Godfrey"), "HOTSPOT")  # eBird's own "—" is allowed
        assert ";" not in own and "!" not in own and wording.EM_DASH not in own, text
        assert text[0] == text[0].upper(), text  # sentence case: a capital first letter
        assert "'" not in own.replace("Hermit Thursh", ""), text  # curly apostrophes and quotes in our own text
        for word in FORBIDDEN_WORDS:
            assert word not in text.lower(), (word, text)


def test_sentences_end_with_a_full_stop_and_headlines_do_not():
    headlines, sentences = headlines_and_sentences()
    for text in headlines:
        assert not text.endswith("."), text
    for text in sentences:
        assert text.endswith(".") or text.endswith("?"), text


def test_the_six_chase_card_templates_say_what_the_guide_says():
    texts = [wording.chase_verdict(verdict) for verdict in VERDICTS]
    assert texts[0] == ("Go on Wed Nov 12", "Chance 70%, against 45% on Mon Nov 10, your planned day")
    assert texts[1] == (
        "Swap days: Outing 2 on Mon Nov 10, Outing 1 on Tue Nov 11",
        "Rusty Blackbird 30% → 70%. Bar-tailed Godwit 70% → 60%.",
    )
    assert texts[2] == (
        "Go with your plan on Mon Nov 10",
        "Chance 45%. Wed Nov 12 is 50%, too close to change the day.",
    )
    assert texts[3] == (
        "Go with your plan on Mon Nov 10",
        "Chance 45%. Swapping days would trade Rusty Blackbird 30% → 70% for Bar-tailed Godwit 70% → 60%.",
    )
    lower = dict(VERDICTS[2], chance_chosen=0.3)
    assert wording.chase_verdict(lower)[1] == "Chance 45%. Wed Nov 12 is only 30%."
    assert texts[4] == ("Go with your plan on Mon Nov 10", "Chance 45%")
    assert texts[5] == (
        "Worth an extra trip on Sat Nov 15",
        "+2.0 new birds by Dec 31: the trip finds 0.55 + 7.4, and its $54.50 costs the rest of the plan 5.9.",
    )
    assert texts[6] == (
        "Not worth an extra trip on Wed Nov 12",
        "−3.4 new birds by Dec 31: the trip finds 0.55 + 7.4, but its $54.50 costs the rest of the plan 11.3.",
    )
    assert texts[7] == (
        "Worth it if you have 7 h 27 min on Thu Nov 13",
        "Chance 50% · About 10 a year here, so it may come back",
    )
    assert texts[8][1] == "Chance 50% · Rare: under 1 a year here"


def test_zero_one_and_many():
    assert [wording.birds(x) for x in [0, 1, 1.04, 0.4, 2.5]] == [
        "0.0 new birds",
        "1 new bird",
        "1 new bird",
        "0.4 new birds",
        "2.5 new birds",
    ]
    assert wording.birds(0.55, 2) == "0.55 new birds"
    assert [wording.whole_birds(x) for x in [0.2, 1.3, 55.9]] == ["0 new birds", "1 new bird", "56 new birds"]
    assert [wording.about(x) for x in [0.42, 0.96, 13.2, 0.0]] == ["About 0.4", "About 1", "About 13", "About 0"]
    assert [wording.about_birds(x) for x in [0, 0.42, 1.0, 13.2]] == [
        "About 0 new birds",
        "About 0.4 new birds",
        "About 1 new bird",
        "About 13 new birds",
    ]
    assert [wording.plural(n, "checklist") for n in [0, 1, 2]] == ["0 checklists", "1 checklist", "2 checklists"]
    assert wording.birds_signed(-1.0) == "−1.0 new birds" or wording.birds_signed(-1.0) == "−1.0 new bird"
    assert wording.signed(0.04, 1) == "0.0"
    assert wording.warning({"code": "species_not_matched", "names": NAMES}).startswith("1 name not matched")
    assert wording.warning({"code": "species_not_matched", "names": NAMES * 2}).startswith("2 names not matched")
    # how rare: under 1, about 1, many
    assert [wording.how_rare(x) for x in [0.3, 1.0, 54.1]] == [
        "Under 1 a year here",
        "About 1 a year here",
        "About 54 a year here",
    ]


def test_lists_of_one_two_and_many():
    assert [wording.and_list(items) for items in [[], ["A"], ["A", "B"], ["A", "B", "C"]]] == [
        "",
        "A",
        "A and B",
        "A, B and C",
    ]
    assert wording.or_list(["A", "B", "C"]) == "A, B or C"
    one = [{"species": "Rusty Blackbird", "before": 0.3, "after": 0.7}]
    verdict = dict(VERDICTS[1], changes=one, net_change=0.4)
    assert wording.chase_verdict(verdict)[1] == "Rusty Blackbird 30% → 70%."
    many = CHANGES + [{"species": "Least Bittern", "before": 0.7, "after": 0.6}]
    assert (
        wording.chase_verdict(dict(VERDICTS[1], changes=many))[1]
        == "Rusty Blackbird 30% → 70%. Bar-tailed Godwit and Least Bittern 70% → 60%."
    )
    # the alerts headline line: none, some and all on this week's outings, for 1, 2 and 3 birds
    on, off = {"on_this_weeks_outing": True}, {"on_this_weeks_outing": False}
    assert wording.alerts_line([off]) == "It is not on this week’s outings. Choose it to see if a chase is worth it."
    assert (
        wording.alerts_line([off, off])
        == "Neither is on this week’s outings. Choose one to see if a chase is worth it."
    )
    assert wording.alerts_line([off, off, off]).startswith("None is on")
    assert wording.alerts_line([on, off]) == "1 is on this week’s outings."
    assert wording.alerts_line([on, on, off]) == "2 are on this week’s outings."
    assert wording.alerts_line([on, on]) == "Both are on this week’s outings."
    assert [wording.alerts_headline(n) for n in [1, 2]] == ["alert near you", "alerts near you"]


def test_values_in_one_form_everywhere():
    assert wording.day("2025-11-10") == "Mon Nov 10" and wording.weekday("2025-11-10") == "Mon"
    assert wording.week_range({"first": "2025-11-26", "last": "2025-12-02"}) == "Nov 26–Dec 2"
    assert [wording.duration(h) for h in [0.75, 1.0, 4 + 5 / 60, 7.45]] == ["45 min", "1 h", "4 h 5 min", "7 h 27 min"]
    times = [
        datetime.time(15, 40),
        datetime.time(15, 0),
        datetime.time(12, 0),
        datetime.time(0, 0),
        datetime.time(9, 5),
    ]
    assert [wording.clock(t) for t in times] == ["3:40 pm", "3 pm", "noon", "midnight", "9:05 am"]
    assert wording.money(29.9) == "$30" and wording.money(54.5, cents=True) == "$54.50"
    assert wording.pct_at_least_one(0.995) == "Over 99%" and wording.pct_at_least_one(0.98) == "Over 95%"


def test_a_year_row_never_shows_a_fraction_of_a_bird():
    """Under 1 is said as the site says other small numbers ("Under 1 a year here", "Under 1 km")."""
    trip, outing = [{"kind": "trip"}], [{"kind": "outing"}]
    assert wording.week_row_birds(0.5, trip) == "Under 1 new bird this week"
    assert wording.week_row_birds(0.7, outing) == "Under 1 new bird"
    assert (
        wording.week_row_birds(13.2, trip) == "About 13 new birds this week"
        and wording.week_row_birds(1.0, outing) == "About 1 new bird"
    )
    assert wording.week_row_birds(0.0, outing) == "About 0 new birds"
    # a week with no outing leaves the number out: its line says why
    assert wording.week_row_birds(0.0, []) == ""
    block = {"trip": {"new": 0.4}, "new": 0.3, "from_day": 2, "to_day": 3, "days": 4}
    assert (
        wording.trip_block_birds(block)
        == "Under 1 new bird on the whole trip. Under 1 of them counts in this week’s number."
    )


def test_a_trip_block_says_how_many_of_its_birds_the_week_counts():
    """The row counts a bird once in the year, so a trip's block says how many of its own birds the week counts."""

    def block(trip, here, first, last, days):
        return wording.trip_block_birds(
            {"trip": {"new": trip}, "new": here, "from_day": first, "to_day": last, "days": days}
        )

    assert block(4.2, 1.78, 1, 3, 3) == (
        "About 4 new birds on the trip. About 2 of them count in this week’s number: the others "
        "may be found earlier in the year."
    )
    assert block(1.82, 1.44, 1, 2, 2).startswith(
        "About 2 new birds on the trip. About 1 of them counts in this week’s number"
    )
    assert block(2.1, 2.0, 1, 3, 3) == "About 2 new birds"  # the same number: said once
    assert (
        block(139.8, 0.0, 7, 7, 7) == "About 140 new birds on the whole trip. None of them count in this week’s number."
    )
    assert (
        block(139.8, 132.5, 1, 6, 7)
        == "About 140 new birds on the whole trip. About 132 of them count in this week’s number."
    )
    assert "About 0" not in block(63.3, 0.01, 1, 1, 7)
    # on a trip under way the week's count can pass the trip's own (two plans): never "About 146 of them" of 142
    assert block(142.2, 146.3, 1, 6, 7) == (
        "About 142 new birds on the whole trip. This week’s number counts about 146 new birds " "on its days."
    )


# alerts are the ones the birder adds: an empty list never says "reported", as if Big Bird checked reports and found none
def test_no_alerts_says_none_were_added():
    assert wording.no_alerts()[0] == "No alerts added" and wording.no_alerts_side() == "No alerts added this week."
    assert "reported" not in wording.no_alerts()[0] + wording.no_alerts_side()


def test_hotspot_names_for_display_only():
    assert wording.hotspot("Presidio--Battery Godfrey") == ("Presidio—Battery Godfrey", None)
    assert wording.hotspot(
        "Ocean Beach-- across from Oceanside Water Polution Plant (FOR STATIONARY SEAWATCH ONLY)"
    ) == ("Ocean Beach—across from Oceanside Water Polution Plant", "Seawatch only")  # eBird's spelling kept
    assert wording.hotspot("Pt. Reyes--Fish Docks (DO NOT INCLUDE Chimney Rock area)") == (
        "Pt. Reyes—Fish Docks",
        "Not Chimney Rock",
    )
    assert wording.hotspot("Some Marsh (NO PUBLIC ACCESS)") == (
        "Some Marsh",
        "No public access",
    )  # a note not in the mapping
    # a county code or one capitalized word in brackets is part of the name, not a note
    assert wording.hotspot("Lake Solano County Park (SOL Co.)") == ("Lake Solano County Park (SOL Co.)", None)
    assert wording.hotspot("Sue Bierman Park (AKA Russ Bright Park)") == (
        "Sue Bierman Park (AKA Russ Bright Park)",
        None,
    )
    assert wording.hotspot_text("Ocean Beach (FOR STATIONARY SEAWATCH ONLY)") == "Ocean Beach [Seawatch only]"


def test_ebirds_listing_notes_leave_the_shown_name():
    """eBird's notes to checklist writers leave the shown name, in brackets or after " - "; an access note becomes a tag."""
    assert wording.hotspot("Toy Park - for long traveling lists- use more specific hotspot where appropriate") == (
        "Toy Park",
        None,
    )
    assert wording.hotspot("Toy Refuge (Please use a more specific hotspot where possible.)") == ("Toy Refuge", None)
    assert wording.hotspot("Toy Ridge--general (please use more specific hotspot locations when possible)") == (
        "Toy Ridge—general",
        None,
    )
    assert wording.hotspot("Toy Refuge--Visitor Center (do not use for whole refuge)") == (
        "Toy Refuge—Visitor Center",
        None,
    )
    assert wording.hotspot("Toy Ponds (restricted access)") == ("Toy Ponds", "Restricted access")
    assert wording.hotspot("Toy Lake (view from roadside only)") == ("Toy Lake", "View from roadside only")
    assert wording.hotspot("Toy Farm (Limited Access)") == ("Toy Farm", "Limited Access")
    assert wording.hotspot("TOY -- Toy Creek") == ("TOY—Toy Creek", None)
    assert wording.hotspot("Toy NP* (use more precise loc.)") == ("Toy NP", None)
    assert wording.hotspot("Toy Roost (HISTORICAL DATA ONLY, NOT FOR CURRENT CHECKLISTS)") == ("Toy Roost", None)
    assert wording.hotspot("Toy Trail (formerly Old Loop)") == ("Toy Trail (formerly Old Loop)", None)
    assert wording.hotspot_text("Toy Ponds (restricted access)") == "Toy Ponds [Restricted access]"


def test_what_to_count_there_and_trail_codes_leave_the_shown_name():
    """Notes on what to count there and a birding trail's map code leave the shown name, part by part in a bracket.

    "ONLY" at the end reads "only", an all-caps note on what to count stays a tag, and a note on how to behave there stays.
    """
    assert wording.hotspot("Toy Park (please do not include Toy Marsh/Toy Slough!)") == ("Toy Park", None)
    assert wording.hotspot("Toy Canyon - ONLY (waterbirds from this site OK)") == ("Toy Canyon only", None)
    assert wording.hotspot("Toy Is.--Toy Center/Toy Trail (LTC 035)") == ("Toy Is.—Toy Center/Toy Trail", None)
    assert wording.hotspot("Toy Pond (HOTE 045) (Toy Co.)") == ("Toy Pond (Toy Co.)", None)
    assert wording.hotspot("Toy Road (FM159)") == ("Toy Road (FM159)", None)  # a road's number stays
    assert wording.hotspot("Toy Lake (does not include birds on Toy Reservoir)") == ("Toy Lake", None)
    assert wording.hotspot("Toy Reservoir (excluding below dam)") == ("Toy Reservoir", None)
    assert wording.hotspot("Toy Road (north end; do not include Toy Canyon or coast)") == ("Toy Road (north end)", None)
    assert wording.hotspot("Toy Bay--north (Toy Bay; please use more specific location(s) when possible)") == (
        "Toy Bay—north (Toy Bay)",
        None,
    )
    assert wording.hotspot("Toy NWR (please consider using more specific locations)") == ("Toy NWR", None)
    assert wording.hotspot("Toy Parkway--please use a more specific location") == ("Toy Parkway", None)
    assert wording.hotspot("Toy Beach- Please use more specific location") == ("Toy Beach", None)
    assert wording.hotspot("Toy Valley--(Do not use this location)") == ("Toy Valley", None)
    assert wording.hotspot("Toy Lodge (excluding Toy trails), Toy Town") == ("Toy Lodge, Toy Town", None)
    assert wording.hotspot("Toy Rock [do not include Toy Point birds]") == ("Toy Rock", None)
    assert wording.hotspot("Toy NWR--Visitor Center ONLY") == ("Toy NWR—Visitor Center only", None)
    assert wording.hotspot("Toy Docks (DO NOT INCLUDE Toy Rock area)") == ("Toy Docks", "Do not include Toy Rock area")
    assert wording.hotspot("Toy Sod Farm (please respect farming operations and stay on roads)") == (
        "Toy Sod Farm (please respect farming operations and stay on roads)",
        None,
    )
    assert wording.hotspot("Toy Ranch - Please respect the tour guidelines") == (
        "Toy Ranch - Please respect the tour guidelines",
        None,
    )


def test_the_screens_produce_only_known_codes(tmp_path):
    """Every outcome code the screens produce on the toy world, in many situations, is one bigbird/wording/ knows."""
    folder = toy_world.save_toy_world(str(tmp_path / "toy"))
    seen = set()
    for date in ["2026-02-10", "2026-05-12", "2026-09-15", "2026-12-20"]:
        for profile in [CAR_PROFILE, FREE_PROFILE]:
            situation = str(tmp_path / "situation.json")
            with open(situation, "w") as f:
                json.dump(
                    {
                        "date": date,
                        "species_seen": ["Not a bird", "gull sp."],
                        "alerts": [
                            {"species": "Mega rarity 1", "location": "Coastal Bluffs", "first_reported": date},
                            {"species": "Mega rarity 2", "location": "Neighborhood Park", "first_reported": date},
                            {"species": "Mega rarity 1", "location": "Distant Point", "first_reported": date},
                        ],
                    },
                    f,
                )
            for day in [None, "Mon", "Fri", "Sun"]:
                result = recommend.compute(folder, profile, situation, show=False, screen="chase", day=day)
                for card in result["data"]["cards"]:
                    if not card["on_list"]:
                        assert card["verdict"]["code"] in wording.CHASE_VERDICT_CODES
                        seen.add(card["verdict"]["code"])
                        wording.chase_verdict(card["verdict"])
            weekly = recommend.compute(folder, profile, situation, show=False)["data"]
            for item in weekly["warnings"]:
                assert item["code"] in wording.WARNING_CODES
            for code in weekly["notes"] + weekly["footer"]:
                assert code in wording.NOTE_CODES
            for outing in weekly["outings"] + weekly["also_good"]:
                if outing["reason"] is not None:
                    assert outing["reason"]["code"] in wording.REASON_CODES
            for alert in weekly["alerts"]:
                wording.alert_in_plan(alert["verdict"])
    assert len(seen) >= 4


def test_the_about_page_reads_like_the_rest():
    # the template rules and full stops in every part; in What Big Bird leaves out also the forbidden words, no disclaimer
    # phrases, and 2-4 sentences a section
    disclaimers = [
        "it's important to note",
        "it’s important to note",
        "please note",
        "we want to be transparent",
        "comprehensive",
        "robust",
        "seamless",
        "note that",
    ]
    for _, sections in wording.about_page():
        for _, paragraphs in sections:
            for text in paragraphs:
                assert ";" not in text and "!" not in text and wording.EM_DASH not in text, text
                assert text.endswith("."), text
    for heading, paragraphs in wording.leaves_out_sections():
        for text in paragraphs:
            words = text.lower().replace("great gray owl", "")  # a bird's name is not the marketing word
            assert not any(word in words for word in FORBIDDEN_WORDS + disclaimers), text
        sentences = sum(len(re.findall(r"[.?](?:\s|$)", text)) for text in paragraphs)
        assert 2 <= sentences <= 4, (heading, sentences)


def test_every_function_of_the_packages_modules_is_on_the_package():
    """Every function and class of bigbird/wording/ and bigbird/screens/ is reached as wording.<name> or screens.<name>.

    A module named like one of its functions would hide that function.
    """
    import importlib
    import inspect
    import pkgutil

    from bigbird import screens

    for package in [wording, screens]:
        for info in pkgutil.iter_modules(package.__path__):
            module = importlib.import_module(package.__name__ + "." + info.name)
            for name, value in vars(module).items():
                if (inspect.isfunction(value) or inspect.isclass(value)) and value.__module__ == module.__name__:
                    assert getattr(package, name, None) is value, (module.__name__, name)


def test_the_trip_pages_when_fact():
    """The label never repeats the value, and a printed sheet gives the day it was made, not a count of days."""
    import datetime

    first, last = datetime.date(2027, 4, 24), datetime.date(2027, 4, 29)
    assert wording.trip_when(first, last, datetime.date(2027, 4, 22)) == ("Starts", "In 2 days")
    assert wording.trip_when(first, last, datetime.date(2027, 4, 23)) == ("Starts", "Tomorrow")
    assert wording.trip_when(first, last, first) == ("Starts", "Today")
    assert wording.trip_when(first, last, datetime.date(2027, 4, 26)) == ("Under way", "Day 3 of 6")
    assert wording.trip_when(first, last, datetime.date(2027, 5, 2)) == ("Ended", "Thu Apr 29")
    assert wording.trip_when(first, last, datetime.date(2027, 4, 22), printed=True) == ("Printed", "Thu Apr 22")
    for today in [datetime.date(2027, 4, 22) + datetime.timedelta(days=n) for n in range(12)]:
        label, value = wording.trip_when(first, last, today)
        assert label.split()[0].lower() not in value.lower()


def test_year_next_and_flight_words_keep_the_rules():
    """Year's rows, Next, a flight's card and the long lists: headlines without a full stop, sentences with one."""
    trip_row = {
        "kind": "trip",
        "trip": {"stays": [{"hub": "Kauai"}, {"hub": "Kona"}]},
        "modes": ["car", "plane"],
        "days": 6,
    }
    home_row = {"kind": "home", "count": 2, "first": "2027-04-16", "last": "2027-04-22"}
    coming = [
        None,
        {"kind": "outing", "date": "2027-04-21"},
        {"kind": "trip", "date": "2027-04-24", "row": {"first": "2027-04-24", "last": "2027-04-29"}},
        {"kind": "week", "date": "2027-05-07", "row": {"first": "2027-05-07", "last": "2027-05-13"}},
    ]
    headlines = [
        wording.year_row_what(trip_row),
        wording.year_row_what(home_row),
        wording.year_row_what(dict(home_row, count=0)),
        wording.year_row_dates([("2027-04-16", "2027-04-17"), ("2027-04-20", "2027-04-20")]),
        wording.year_past_heading([1, 2]),
        wording.year_past_row({"skipped": True, "places": ["Kauai"], "how": "flew"}),
        wording.year_past_row({"skipped": False, "places": ["Kauai"], "how": "flew"}),
        wording.show_all(12),
        wording.show_fewer(),
        wording.year_week_outing(1, 2),
        wording.plan_today_button(),
        wording.after_that_label(),
        wording.open_in_year(),
        wording.done_tick(),
        wording.done_line(2, "2027-04-25"),
        wording.update_trip_heading(),
        wording.skip_trip_button(),
        wording.flight_kicker(),
        wording.find_flights(),
        wording.arrival_kicker(),
        wording.leaving_kicker(),
        wording.flight_route({"from": "home", "to": "Kauai", "from_airport": "SFO", "to_airport": "LIH"}),
    ]
    headlines += [wording.next_heading(item, days)[0] for item in coming for days in (0, 1, 3, 20)]
    sentences = [
        wording.year_week_none(),
        wording.plan_today_hint(),
        wording.update_trip_hint(),
        wording.skip_trip_hint(),
        wording.arrival_day_hint("Kauai"),
        wording.leaving_day_hint("Kauai"),
        wording.back_by_hint("Kauai"),
        wording.back_by_hint("Kauai", "Kauai"),
        wording.skipped_note(),
        wording.plan_today_error("plan_today_days_left"),
        wording.plan_today_error("other"),
        wording.next_heading(None, 0)[1],
        wording.info("where_you_bird")[1],
        wording.info("getting_there")[1],
    ]
    for text in headlines + sentences:
        assert ";" not in text and "!" not in text and wording.EM_DASH not in text and "'" not in text, text
        assert text[0] == text[0].upper(), text
    for text in headlines:
        assert not text.endswith("."), text
    for text in sentences:
        assert text.endswith(".") or text.endswith("?"), text
    assert wording.year_row_what(trip_row) == "Kauai, with a stop in Kona · drive and fly · 6 days"
    assert wording.how_far(0) == "today" and wording.how_far(1) == "tomorrow" and wording.how_far(3) == "in 3 days"
    assert "[calendar](calendar)" in wording.plan_today_hint()  # where it writes is a link


def test_a_rest_day_line_does_not_say_skipped():
    line = wording.outing_gone_line("rest", "2027-05-06")
    assert line.startswith("Thu May 6: a rest day") and "skipped" not in line


def test_one_trip_outing_is_not_each():
    assert wording.trip_outings(1, 10, 6) == "1 outing, up to 10 h with up to 6 stops"
    assert wording.trip_outings(4, 10, 6) == "4 outings, each up to 10 h with up to 6 stops"
