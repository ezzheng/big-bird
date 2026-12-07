"""One template per outcome code.

bigbird/screens/ returns codes ("swap_days", "year_list_old"), never sentences. Each code has one template here: a
complete sentence, or a headline plus at most one line, never glued from fragments. They cover the chase verdicts, why
now or can wait, the warnings, notes and messages, an alert's place in the plan, and the other outings of a week. The
terminal and the website both use these. The *_CODES lists are the codes each template takes;
bigbird/tests/test_wording.py checks that the screens use only these.
"""

from bigbird.wording.values import (
    ARROW,
    DOT,
    EN_DASH,
    MINUS,
    about,
    about_birds,
    and_list,
    birds,
    day,
    duration,
    hotspot_text,
    money,
    or_list,
    pct,
    plural,
    rounded,
    sentence,
    signed,
    typed,
    week_range,
    weekday,
)


def how_rare(birds_per_year):
    """How rare a rarity is, from separate rare birds per year at our hotspots: "About 10 a year here".

    birds_per_year is None when the species was never recorded as a rarity here. "Here" is the region the tables cover
    (How the numbers work says so), kept short to fit the chase card's value column on a phone.
    """
    if birds_per_year is None:
        return "Never recorded as a rarity here"
    if birds_per_year < 0.95:
        return "Under 1 a year here"
    return "About {:.0f} a year here".format(birds_per_year)


def chase_verdict(verdict):
    """The chase card's verdict as (headline, line), one template per code.

    verdict is a dict with "code" and its numbers. The codes are the verdicts for a chosen day, plus the plan's own
    verdicts when no day is chosen.
    """
    code = verdict["code"]
    if code == "go_on_day":  # A: on a planned outing, and the chosen day is better
        return (
            "Go on {}".format(day(verdict["chosen_day"])),
            "Chance {}, against {} on {}, your planned day".format(
                pct(verdict["chance_chosen"]), pct(verdict["chance_planned"], False), day(verdict["planned_day"])
            ),
        )
    if code == "swap_days":  # B: the better day holds this week's other outing
        return (
            "Swap days: Outing {} on {}, Outing {} on {}".format(
                verdict["bird_outing"], day(verdict["chosen_day"]), verdict["other_outing"], day(verdict["planned_day"])
            ),
            trade(verdict["changes"]),
        )
    if code == "keep_plan":  # C: the chosen day is not better, or a swap does not pay
        headline = "Go with your plan on {}".format(day(verdict["planned_day"]))
        line = "Chance {}".format(pct(verdict["chance_planned"]))
        if verdict["reason"] == "not_better":
            if rounded(verdict["chance_chosen"]) < rounded(verdict["chance_planned"]):
                line += ". {} is only {}.".format(day(verdict["chosen_day"]), pct(verdict["chance_chosen"], False))
            else:
                line += ". {} is {}, too close to change the day.".format(
                    day(verdict["chosen_day"]), pct(verdict["chance_chosen"], False)
                )
        elif verdict["reason"] == "swap_does_not_pay":
            line += ". Swapping days would trade {}.".format(trade(verdict["changes"], in_sentence=True))
        elif verdict["reason"] == "too_long":  # the bird's outing does not fit the better day's hours
            line += ". {} is {}, but outing {} is longer than the hours you have that day.".format(
                day(verdict["chosen_day"]), pct(verdict["chance_chosen"], False), verdict["bird_outing"]
            )
        return headline, line
    if code in ["extra_trip", "no_extra_trip"]:  # D and E: not on the plan, with a money limit
        headline = "{} an extra trip on {}".format(
            "Worth" if code == "extra_trip" else "Not worth", day(verdict["chosen_day"])
        )
        line = "{} by Dec 31: the trip finds {:.2f} + {:.1f}, {} its {} costs the rest of the plan {:.1f}.".format(
            birds_signed(verdict["gain"]),
            verdict["bird_expected"],
            verdict["others_expected"],
            "and" if code == "extra_trip" else "but",
            money(verdict["cost"], cents=True),
            verdict["loss"],
        )
        return headline, line
    if code == "your_time":  # F: no money limit, so the cost is the birder's time
        if verdict["comes_back"]:
            rarity = "{}, so it may come back".format(how_rare(verdict["birds_per_year"]))
        else:
            rarity = "Rare: {}".format(how_rare(verdict["birds_per_year"]).lower())
        return (
            "Worth it if you have {} on {}".format(duration(verdict["trip_hours"]), day(verdict["chosen_day"])),
            "Chance {}{}{}".format(pct(verdict["chance_chosen"]), DOT, rarity),
        )
    if code == "on_plan":  # no day chosen: this week's planned outing goes there
        if verdict["outing"] is None:
            return "Go on {}".format(day(verdict["day"])), "This week’s outing goes there."
        return "Go on {}".format(day(verdict["day"])), "Outing {} goes there.".format(verdict["outing"])
    if code == "saves_money":  # the reason in numbers, as in the stay-home week's (no_outing)
        # when the plan goes to the bird's place later, that visit is the reason worth giving
        if verdict.get("visit") is not None:
            line = "Chasing it costs {}. Your plan goes there {}, when the bird is still there with a chance of {}.".format(
                money(verdict["cost"]), week_range(verdict["visit"]), pct(verdict["still_there"], False)
            )
        else:
            line = "Chasing it costs {}. Your plan saves the money for {}, when its outing finds {}.".format(
                money(verdict["cost"]),
                week_range(verdict["saved_for"]),
                about_birds(verdict["expected_then"], start=False),
            )
        return "Not in your plan this week", line
    if code == "later_visit":
        return (
            "Not in your plan this week",
            "Your plan goes there {}, when the bird is still there with a chance of {}.".format(
                week_range(verdict["visit"]), pct(verdict["still_there"], False)
            ),
        )
    if code == "not_in_plan":
        return "Not in your plan", "Chasing it costs more new birds later than it adds."
    if code == "out_of_reach":
        return "Out of reach", "No outing within your hour limit and travel range goes there."
    if code == "cannot_afford":
        return "Cannot afford the trip", "Every outing that goes there costs more than the money left."
    raise ValueError("no template for chase verdict '{}'".format(code))


def trade(changes, in_sentence=False):
    """What a swap of days trades, one sentence per change, birds with the same change together.

    "Rusty Blackbird 30% → 70%. Bar-tailed Godwit and Least Bittern 70% → 60%." With in_sentence the changes go inside a
    sentence: "Rusty Blackbird 30% → 70% for Bar-tailed Godwit 70% → 60%".
    """
    groups = []
    for change in changes:
        move = "{} {} {}".format(pct(change["before"]), ARROW, pct(change["after"]))
        for group in groups:
            if group[1] == move:
                group[0].append(change["species"])
                break
        else:
            groups.append(([change["species"]], move))
    texts = ["{} {}".format(and_list(names), move) for names, move in groups]
    if in_sentence:
        return " for ".join(texts)
    return " ".join(text + "." for text in texts)


def birds_signed(number):
    """A change in new birds, with its sign: "+2.1 new birds", "−3.4 new birds"."""
    text = signed(number, 1)
    return "{} new bird{}".format(text, "" if text in ["+1.0", MINUS + "1.0"] else "s")


def alert_in_plan(verdict):
    """Where an alerted bird is in the plan, short, for a row of the alerts list."""
    code = verdict["code"]
    if code == "on_plan":
        if verdict["outing"] is None:
            return "This week, {}".format(weekday(verdict["day"]))
        return "Outing {}, {}".format(verdict["outing"], weekday(verdict["day"]))
    if code in ["later_visit"] or (code == "saves_money" and verdict.get("visit") is not None):
        return "Planned {}".format(week_range(verdict["visit"]))
    if code in ["saves_money", "not_in_plan"]:
        return "Not planned"
    if code == "out_of_reach":
        return "Out of reach"
    if code == "cannot_afford":
        return "Cannot afford"
    raise ValueError("no template for '{}'".format(code))


def outing_reason(reason):
    """The one-line reason on an outing, as (label, text)."""
    if reason["code"] == "why_now":
        return (
            "Why now",
            "{} {} now, at most {} on any outing later this year".format(
                reason["species"], pct(reason["chance_now"]), pct(reason["later_best"], False)
            ),
        )
    if reason["code"] == "can_wait":
        return ("Can wait", "Planned for {} at {}".format(week_range(reason["week"]), hotspot_text(reason["hotspot"])))
    raise ValueError("no template for reason '{}'".format(reason["code"]))


# A stop's data label from its checklists in the 3-week window: "Good data: 301 checklists", ...
DATA_WORDS = {"GOOD": "Good data", "FAIR": "Fair data", "THIN": "Thin data"}


def data_label(stop):
    if stop["label"] == "NONE":
        return "No data: an alert place"
    return "{}: {}".format(DATA_WORDS[stop["label"]], plural(int(round(stop["checklists"])), "checklist"))


def warning(item):
    """A warning or note at the top of a screen: stale inputs, names that did not match."""
    code = item["code"]
    if code == "year_list_old":
        return "Your year list is {} days old. Add what you have seen since {}.".format(
            item["days"], day(item["newest"])
        )
    if code == "tables_old":
        return "The chances come from data that ends {} months ago, in {}. Rebuild the tables from a newer eBird download.".format(
            item["months"], item["last_year"]
        )
    if code == "species_not_matched":
        return "{} not matched to a species in our tables, so not in the plan. {}".format(
            plural(len(item["names"]), "name"), sentence(unmatched(item["names"]))
        )
    if code == "not_one_species":
        names = item["names"]
        return "{} {} not one species, so {} not counted.".format(
            and_list(typed(name) for name in names),
            "is" if len(names) == 1 else "are",
            "it is" if len(names) == 1 else "they are",
        )
    if code == "hotspots_not_matched":
        return "{} not matched to a hotspot, so not used. {}".format(
            plural(len(item["names"]), "name"), sentence(unmatched(item["names"]))
        )
    if code == "alert_species_in_tables":
        return "{} is a regular here. Big Bird uses this report’s chance for it, not its usual one.".format(
            item["species"]
        )
    if code == "alert_species_elsewhere":
        # a species of the ABA Area the home area's tables lack (a trip's bird): never "not a species we know"
        return "{} is not in the home area’s tables, so near home it is treated as a rarity.".format(item["species"])
    if code == "alert_species_unknown":
        return "Alert species {} is not a species we know. It is treated as a new rarity.".format(
            unmatched(item["names"])
        )
    if code == "money_not_used":
        return "Your profile has no money limit, so the {} money left is not used.".format(
            money(item["dollars"], cents=True)
        )
    if code == "rest_no_longer_fits":
        return "Your plan changed: the rest of the planned outing needs {} until home, more than the time left.".format(
            duration(item["hours"])
        )
    if code == "several_alerts":
        return "{} alerts for {}, one card per place.".format(item["count"], item["species"])
    raise ValueError("no template for warning '{}'".format(code))


def unmatched(names):
    """Names that matched nothing, with suggestions ("“Hermit Thursh”: did you mean Hermit Thrush?")."""
    parts = []
    for name in names:
        if len(name["suggestions"]) > 0:
            parts.append("{}: did you mean {}?".format(typed(name["typed"]), or_list(name["suggestions"])))
        else:
            parts.append(typed(name["typed"]))
    return " ".join(parts)


def week_boundary(boundary):
    """The week-boundary line: "This week ends Tue Nov 11. The next starts Wed Nov 12"."""
    return "This week ends {}. The days after it are in next week’s plan.".format(day(boundary["last_day"]))


def note(code):
    """A note at the bottom of a screen."""
    if code == "optimism":
        return "Expect fewer: on real 2025 checklists, picked outings found 13{}34% fewer new birds than shown.".format(
            EN_DASH
        )
    if code == "sensitive_species":
        return "Sensitive species are not shown. About says why."
    if code == "estimated_times":
        return "Estimated: no road time for a leg, so 1.3 times the straight line at the mode’s speed."
    if code == "road_times":
        return "Travel times: openrouteservice.org by HeiGIT. Map data © OpenStreetMap contributors"
    raise ValueError("no template for note '{}'".format(code))


def other_outing_label(code):
    """The label of one of the other outings this week."""
    labels = {
        "most_birds": "Most new birds this week",
        "next_most_birds": "Next most new birds this week",
        "short": "Short morning",
    }
    if code not in labels:
        raise ValueError("no template for '{}'".format(code))
    return labels[code]


def other_outing_line(option):
    """The line under one of the other outings this week: its drive time ("1 h 40 min driving").

    The list is read only, with the row's number for its new birds. The plan above is the one to follow.
    """
    return "{} driving".format(duration(option.get("driving_hours", option["hours"])))


def alternative_outings_heading():
    """The heading of the other outings, on Year's week and in the terminal alike."""
    return "Alternative outings this week"


def other_outings_footer():
    """The footer of the other outings."""
    return "These are best for this week only. Your plan above is best for the whole year."


def no_second_outing(code):
    """Why this week has only one outing when two are allowed."""
    if code == "saves_money":
        return "No second outing this week: your plan saves the money for later weeks."
    if code == "nothing_more":
        return "No second outing this week: nothing more adds enough to the plan."
    raise ValueError("no template for '{}'".format(code))


def no_outing(data, trips=True):
    """The weekly screen's answer when there is no outing to take, as (headline, line).

    trips is False for a "Home area only" birder, whose week never mentions a trip.
    """
    kind = data["kind"]
    if kind == "done":
        done = data["done"]
        line = (
            "Your next outing is in the week of {}.".format(week_range(done["next_outing"]["week"]))
            if done["next_outing"] is not None
            else "No more outings are planned this year."
        )
        return (
            "This week’s outing is done" if data["outings_this_week"] == 1 else "This week’s outings are done"
        ), line
    if kind == "no day":  # no day at home left this week and none done: never "done" before anything was done
        line = (
            "Your next outing near home is in the week of {}.".format(week_range(data["no_day"]["next_outing"]["week"]))
            if data["no_day"]["next_outing"] is not None
            else "No outing near home is planned this year."
        )
        return "No outing near home this week", "Every day left this week is {}. ".format(
            "on a trip, busy or skipped" if trips else "busy or skipped"
        ) + line
    if kind == "stay home":  # the reason in numbers: what the money buys now, and in the week it is saved for
        stay = data["stay_home"]
        if stay["saved_for"] is None:
            return (
                "Stay home this week",
                "Your plan saves the money for later weeks. The best outing now finds {}.".format(
                    about_birds(stay["best_expected_now"], start=False)
                ),
            )
        now = "Spending {} now finds {}.".format(
            money(stay["cost_now"]), about_birds(stay["best_expected_now"], start=False)
        )
        week = week_range(stay["saved_for"]["week"])
        if (
            about(stay["expected_then"]) == about(stay["best_expected_now"])
            or stay["expected_then"] < stay["best_expected_now"]
        ):
            then = "Saved for {}, the money finds more new birds over the year.".format(week)
        elif stay["same_outing"]:
            then = "The same outing finds {} in the week of {}, so your plan saves the money for then.".format(
                about_birds(stay["expected_then"], start=False), week
            )
        else:
            then = "Your plan saves the money for {}, when its outing finds {}.".format(
                week, about_birds(stay["expected_then"], start=False)
            )
        return "Stay home this week", "{} {}".format(now, then)
    if kind == "nothing":
        nothing = data["nothing"]
        if nothing["best_outing"] is None and nothing["number_of_outings"] == 0:
            headline, line = "Nothing worth the trip this week", "No outing fits your hour limit and travel range."
        elif nothing["best_outing"] is None:
            headline, line = "Nothing worth the trip this week", "No outing fits the money left."
        else:
            headline = "Nothing worth the trip this week"
            line = "The best outing finds {}.".format(birds(nothing["best_expected"]))
        if nothing["next_outing"] is not None:
            line += " Your next outing is in the week of {}.".format(week_range(nothing["next_outing"]["week"]))
        elif nothing["cheapest_trip"] is not None:
            line += " No more outings this year: the cheapest costs {}.".format(
                money(nothing["cheapest_trip"], cents=True)
            )
        return headline, line
    raise ValueError("no template for '{}'".format(kind))


def chase_message(message):
    """A message instead of chase cards."""
    if message["code"] == "no_alerts":
        return "You have no alerts."
    if message["code"] == "no_alert_for":
        return "No alert for {} in your alerts.".format(unmatched(message["names"]).rstrip("?"))
    raise ValueError("no template for '{}'".format(message["code"]))


def review(card):
    """A report's review status, only what the alert says: ["Confirmed", "3 checklists", "No photo"]."""
    parts = []
    if card.get("confirmed") is not None:
        parts.append("Confirmed" if card["confirmed"] else "Not yet reviewed")
    if card.get("checklists") is not None:
        parts.append(plural(card["checklists"], "checklist"))
    if card.get("photo") is not None:
        parts.append("Photo" if card["photo"] else "No photo")
    return parts


def chance_legend(detection):
    """What a chase card's chance means, said once under the row of days."""
    return "The chance it is still there, times a {} chance of finding it (assumed).".format(pct(detection, False))


def choose_day_hint():
    """The hint under the row of days on the website, where each day is a link."""
    return "Choose a day to judge a chase that day."


def last_reported(card):
    """When a rare bird was last seen: "Reported today", "Last reported Sun Nov 9"."""
    if card["last_reported"] == card["today"]:
        return "Reported today"
    return "Last reported {}".format(day(card["last_reported"]))


def option_facts(option):
    """A row of the day-of options: "1.6 new birds an hour · +4 h 5 min · Home in 4 h 27 min · +$30"."""
    parts = [
        "{:.1f} new birds an hour".format(option["per_added_hour"]),
        "+{}".format(duration(option["added_hours"])),
        "Home in {}".format(duration(option["hours_until_home"])),
    ]
    if option["added_money"] is not None:
        parts.append("+{}".format(money(option["added_money"])))
    return DOT.join(parts)


# The outcome codes each template takes. Tests check that bigbird/screens/ uses only these, and that every one has a
# template that follows the rules.
CHASE_VERDICT_CODES = [
    "go_on_day",
    "swap_days",
    "keep_plan",
    "extra_trip",
    "no_extra_trip",
    "your_time",
    "on_plan",
    "saves_money",
    "later_visit",
    "not_in_plan",
    "out_of_reach",
    "cannot_afford",
]


WARNING_CODES = [
    "year_list_old",
    "tables_old",
    "species_not_matched",
    "not_one_species",
    "hotspots_not_matched",
    "alert_species_in_tables",
    "alert_species_unknown",
    "alert_species_elsewhere",
    "money_not_used",
    "rest_no_longer_fits",
    "several_alerts",
]


NOTE_CODES = ["optimism", "sensitive_species", "estimated_times", "road_times"]


REASON_CODES = ["why_now", "can_wait"]


NO_SECOND_OUTING_CODES = ["saves_money", "nothing_more"]


OTHER_OUTING_CODES = ["most_birds", "next_most_birds", "short"]


MESSAGE_CODES = ["no_alerts", "no_alert_for"]
