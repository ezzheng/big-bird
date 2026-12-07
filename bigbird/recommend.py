"""The terminal tool: what should I do this week?

Usage:

    python -m bigbird.recommend                    this week's outings
    python -m bigbird.recommend morning --done "<hotspot>;..." --seen "<species>;..." --hours-left 3
    python -m bigbird.recommend chase [--alert "<species>"] [--day Tue]

"weekend" (the default) is this week's outings, "morning" the day-of re-plan, and "chase" the chase card for any day
of the coming week. Every screen takes --profile FILE and --situation FILE (defaults in bigbird/demo/), --hours H (this
outing's door-to-door limit) and --json (the screen's data instead of text, see bigbird/JSON_FORMAT.md). README.md
explains the situation file and the screens.

The screens are computed in bigbird/screens/ as plain data; this module only lays that data out as text, with the
words of bigbird/wording/ that the website also uses.
"""

import argparse
import json
import sys

from bigbird import screens, wording
from bigbird.situation import DEFAULT_PROFILE_FILE, DEFAULT_SITUATION_FILE, DEFAULT_TABLES
from bigbird.wording import DOT

SCREENS = ["weekend", "morning", "chase"]
TARGETS_PER_LINE = 4  # an outing's targets take lines of at most 4, to fit 100 columns


def outing_lines(outing, title, beyond=False):
    """The lines of one outing on the weekly screen.

    Args:
        title: the first line.
        beyond: the outing is a week's later outing, whose count excludes what the first finds.
    """
    facts = [
        wording.duration(outing["hours"]) + " door to door",
        "{} by {}".format(wording.duration(outing["driving_hours"]), outing["travel_mode"]),
        "{} of {}".format(wording.plural(len(outing["stops"]), "stop"), wording.duration(outing["hours_per_stop"])),
    ]
    if outing["money"] is not None:
        facts.append(wording.money(outing["money"]))
    if outing["estimated"]:
        facts.append("Estimated travel time")
    lines = [title, "  " + wording.stops_text(outing["stops"]), "  " + DOT.join(facts)]
    lines.append(
        "  {} new birds expected{}{}{} chance of at least 1".format(
            wording.about(outing["expected_new_species"]),
            " beyond outing 1" if beyond else "",
            DOT,
            wording.pct_at_least_one(outing["chance_of_at_least_one"]),
        )
    )
    texts = ["{} {}".format(target["species"], wording.pct(target["chance"])) for target in outing["targets"]]
    if len(texts) == 0:
        lines.append("  Targets   None at 15% or more")
    for start in range(0, len(texts), TARGETS_PER_LINE):
        lines.append(
            "  {:10s}{}".format("Targets" if start == 0 else "", DOT.join(texts[start : start + TARGETS_PER_LINE]))
        )
    lines.append("  Data      " + DOT.join(wording.data_label(stop) for stop in outing["data"]))
    names = []
    for alert in outing["alerts_here"]:  # the details are in the alerts block below, once per bird
        if alert["species"] not in names:
            names.append(alert["species"])
    if len(names) > 0:
        lines.append("  Alerts    " + wording.and_list(names))
    if outing["reason"] is not None:
        label, text = wording.outing_reason(outing["reason"])
        lines.append("  {:10s}{}".format(label, text))
    return lines


def weekend_top_lines(data):
    """The top lines of the weekly screen: the week, the birder, the year list, warnings."""
    days = DOT.join(
        "Outing {} {}{}".format(
            data["outings_done_this_week"] + number + 1,
            wording.day(day["day"]),
            " (default: the last day of the week)" if day["default"] else "",
        )
        for number, day in enumerate(data["trip_days"])
    )
    lines = [
        "Big Bird{}This week{}{}{}Week {} of 52, {}".format(
            DOT, DOT, wording.day(data["date"]), DOT, data["week"], wording.week_range(data["week_dates"])
        )
    ]
    hours = (
        "Up to {} door to door".format(wording.duration(data["outing_hours_limit"]))
        if data["outing_hours_limit"] is not None
        else "Any hours"
    )
    lines.append(
        DOT.join(
            [
                data["profile"],
                wording.plural(data["outings_per_week"], "outing") + " a week",
                hours,
                money_left(data["money_left"]),
            ]
        )
    )
    lines.append(
        "Year list {} species{}".format(
            data["year_list"],
            ""
            if data["year_list_complete_up_to"] is None
            else ", complete up to {}".format(wording.day(data["year_list_complete_up_to"])),
        )
    )
    if days != "" and data["outings_this_week"] > 1:
        lines.append(days)
    if data["week_boundary"] is not None:
        lines.append(wording.week_boundary(data["week_boundary"]))
    for item in data["warnings"]:
        lines.append(wording.warning(item))
    return lines


def weekend_lines(data):
    lines = weekend_top_lines(data)
    lines.append("")
    if data["kind"] != "outing":
        headline, line = wording.no_outing(data)
        lines.append(headline)
        lines.append("  " + line)
    if data["kind"] == "nothing":
        lines.append(
            "  Patch birding close to home{} may still be worth it".format(
                ", or a chase below," if data["alerts_in_range"] > 0 else ""
            )
        )
    if len(data["outings"]) > 0:
        if data["outings_this_week"] > 1:
            lines.append("After the first outing, add what you saw and the hotspots to done_this_week, and run again")
        if len(data["done_this_week"]) > 0:
            lines.append("Done this week: " + wording.stops_text(data["done_this_week"]))
        for number, outing in enumerate(data["outings"]):
            title = "Outing {}{}{}".format(outing["number"], DOT, wording.day(outing["day"]))
            if data["outings_this_week"] == 1:
                title = "This week’s outing{}{}".format(DOT, wording.day(outing["day"]))
            lines.extend(outing_lines(outing, title, beyond=number > 0))
    if data["no_second_outing"] is not None:
        lines.append(wording.no_second_outing(data["no_second_outing"]))
    if data["kind"] in ["outing", "stay home"]:
        lines.append("{} expected by Dec 31 with this plan".format(wording.whole_birds(data["expected_by_dec31"])))
    if len(data["also_good"]) > 0:
        lines.append("")
        lines.append(wording.alternative_outings_heading() + " (not valued over the year, the plan above is)")
        for option in data["also_good"]:
            lines.extend(outing_lines(option, wording.other_outing_label(option["label"])))
    lines.extend(alert_lines(data))
    if len(data["rest_of_year"]) > 0:
        lines.append("")
        lines.append("Rest of the year (redone every week, alerts still to come are not in it)")
        for week in data["rest_of_year"]:
            for number, stops in enumerate(week["outings"]):
                lines.append(
                    "  {:13s} {}".format(
                        wording.week_range(week["week"]) if number == 0 else "", wording.stops_text(stops)
                    )
                )
        if data["money_planned"] is not None:
            lines.append(
                "  {} planned{}{}".format(wording.money(data["money_planned"]), DOT, money_left(data["money_left"]))
            )
    lines.append("")
    lines.extend(wording.note(code) for code in data["footer"])
    return lines


def alert_lines(data):
    """The weekly screen's alerts: one line per bird an outing can chase, then the others, one line per reason."""
    if len(data["alerts"]) == 0:
        return []
    lines = ["", "Rare-bird alerts"]
    for alert in data["alerts"]:
        if not alert["can_chase"]:
            continue  # named once below, with the reason
        if alert["reported_on_the_day"]:
            when = "Reported {}".format(wording.day(alert["day"]))
        else:
            when = "Last reported {}{}Still there {} on {}".format(
                wording.day(alert["last_reported"]),
                DOT,
                wording.pct(alert["probability_there"]),
                wording.day(alert["day"]),
            )
        lines.append(
            "  {}{}{}{}{}{}{}".format(
                alert["species"],
                DOT,
                wording.hotspot_text(alert["location"]),
                DOT,
                when,
                DOT,
                wording.alert_in_plan(alert["verdict"]),
            )
        )
    species_by_reason = {}
    for alert in data["alerts"]:
        if not alert["can_chase"]:
            names = species_by_reason.setdefault(wording.alert_in_plan(alert["verdict"]), [])
            if alert["species"] not in names:
                names.append(alert["species"])
    for reason, names in species_by_reason.items():
        lines.append("  {}: {}".format(reason, wording.and_list(names)))
    lines.append("  Chase card: python -m bigbird.recommend chase --alert NAME")
    return lines


def money_left(money):
    if money is None:
        return "No money limit"
    return "{} left".format(wording.money(money))


def morning_lines(data):
    lines = ["Big Bird{}Today{}{}".format(DOT, DOT, wording.day(data["date"]))]
    if data["at"] is not None:
        lines.append(
            "At {}{}{} until home".format(wording.hotspot_text(data["at"]), DOT, wording.duration(data["hours_left"]))
        )
    if len(data["done"]) > 0:
        lines.append("Done today: " + wording.stops_text(data["done"]))
    if len(data["seen_today"]) > 0:
        lines.append(
            "Seen today: {}{}".format(
                wording.and_list(data["seen_today"]),
                "" if len(data["new_today"]) == 0 else ". New for the year: " + wording.and_list(data["new_today"]),
            )
        )
    for item in data["warnings"]:
        lines.append(wording.warning(item))
    if data["planned_outing"] is not None:
        lines.append("Planned outing: " + wording.stops_text(data["planned_outing"]))
    if data["other_outing"] is not None:
        lines.append(
            "Only today’s outing is re-planned. Outing on {} stays as planned: {}".format(
                wording.day(data["other_outing"]["day"]), wording.stops_text(data["other_outing"]["stops"])
            )
        )
    lines.append("")
    if data["at"] is None:
        lines.append("Not started. This week’s screen is the plan from home. Give --done once you are out")
        return lines
    lines.append("Next from here")
    if len(data["options"]) == 0:
        lines.append("  No stop fits in the hours left")
    for number, option in enumerate(data["options"]):
        label = ""
        if option["rest_of_plan"]:
            label = "   (the rest of the planned outing)"
        lines.append("  {} {}{}".format(number + 1, wording.stops_text(option["stops"]), label))
        lines.append(
            "      {} new birds expected{}{}".format(
                wording.about(option["expected_new_species"]), DOT, wording.option_facts(option)
            )
        )
        if option["saved_for"] is not None:
            lines.append(
                "      Keeps {} for {}".format(
                    wording.hotspot_text(option["saved_for"]["stop"]), wording.week_range(option["saved_for"]["week"])
                )
            )
        if len(option["targets"]) > 0:
            lines.append(
                "      Targets "
                + DOT.join(
                    "{} {}".format(target["species"], wording.pct(target["chance"]))
                    for target in option["targets"][:TARGETS_PER_LINE]
                )
            )
    if data["head_home_rate"] is not None:
        lines.append(
            "  Head home: the best option adds {:.2f} new birds an hour, under {}".format(
                data["head_home_rate"], data["head_home_below"]
            )
        )
    lines.append("")
    lines.extend(wording.note(code) for code in data["footer"])
    return lines


def chase_lines(data):
    if data["message"] is not None:
        return [wording.chase_message(data["message"])]
    lines = [wording.warning(item) for item in data["warnings"]]
    if data["week_boundary"] is not None:
        lines.append(wording.week_boundary(data["week_boundary"]))
    for card in data["cards"]:
        if len(lines) > 0:
            lines.append("")
        place = wording.hotspot_text(card["location"])
        if card["near"] is not None:
            place += " (near {}, one trip)".format(wording.hotspot_text(card["near"]))
        lines.append("Chase?  {}{}{}".format(card["species"], DOT, place))
        if card["on_list"]:
            lines.append("  Already on your year list")
            continue
        headline, line = wording.chase_verdict(card["verdict"])
        lines.append("  " + headline)
        lines.append("  " + line)
        lines.append(
            "  {:20s}{}{}First reported {}".format(
                "Report", wording.last_reported(card), DOT, wording.day(card["first_reported"])
            )
        )
        if len(wording.review(card)) > 0:
            lines.append("  {:20s}{}".format("", DOT.join(wording.review(card))))
        lines.append("  {:20s}{}".format("How rare", wording.how_rare(card["birds_per_year"])))
        travel = card["travel"]
        if travel is not None:
            facts = [
                "{} each way by {}{}".format(
                    wording.duration(travel["one_way_hours"]),
                    travel["mode"],
                    " (estimated)" if travel["estimated"] else "",
                ),
                "{} door to door".format(wording.duration(travel["hours"])),
            ]
            if travel["money"] is not None:
                facts.append(wording.money(travel["money"]))
            lines.append("  {:20s}{}".format("Travel", DOT.join(facts)))
            lines.append(
                "  {:20s}{}".format(
                    "This week’s outing" if travel["planned"] else "Outing to chase it",
                    wording.stops_text(travel["stops"]),
                )
            )
        lines.append(
            "  {:20s}{}".format(
                "Chance by day",
                DOT.join(
                    ("[{} {}]" if entry["date"] == card["judged_day"] else "{} {}").format(
                        wording.weekday(entry["date"]), wording.pct(entry["chance"])
                    )
                    for entry in card["success_by_day"]
                ),
            )
        )
        lines.append("  {:20s}{}".format("", wording.chance_legend(card["detection"])))
        lines.append(
            "  {:20s}{}".format(
                "A week later", "Chance " + wording.pct(card["probability_there_a_week_later"] * card["detection"])
            )
        )
    lines.append("")
    lines.extend(wording.note(code) for code in data["footer"])
    return lines


def compute(
    tables_folder,
    profile_file,
    situation_file,
    show=True,
    hours=None,
    screen="weekend",
    done="",
    seen="",
    hours_left=None,
    alert=None,
    as_json=False,
    day=None,
    use_saved_outings=True,
):
    """Computes one screen (bigbird/screens/), formats it and prints it.

    Args:
        screen: "weekend", "morning" or "chase".
        hours: this outing's hour limit; None keeps the profile's outing_hours_limit.
        done, seen, hours_left: the morning screen's hotspots and species (";" between names) and hours left.
        alert, day: the chase card's species, and a weekday or date up to 7 days ahead.
        as_json: print the data as JSON instead of text.
        use_saved_outings: reuse the outing list saved in the tables folder; False builds it.

    Returns:
        The week's plan, with "action_name", "situation", "data" (the screen's data) and "lines" (its text).
    """
    if screen not in SCREENS:
        raise ValueError("unknown screen '{}'; choose from {}".format(screen, SCREENS))
    situation_info, week_plan = screens.load_and_plan(
        tables_folder, profile_file, situation_file, hours, use_saved_outings
    )
    if screen == "weekend":
        data = screens.weekend(situation_info, week_plan)
        lines = weekend_lines(data)
    elif screen == "morning":
        data = screens.morning(situation_info, week_plan, done, seen, hours_left)
        lines = morning_lines(data)
    else:
        data = screens.chase(situation_info, week_plan, alert, day)
        lines = chase_lines(data)
    if show:
        print(json.dumps(data, indent=1) if as_json else "\n".join(lines))
    result = dict(week_plan)
    result.update(
        {
            "action_name": situation_info["problem"].action_name(week_plan["action"]),
            "situation": situation_info,
            "data": data,
            "lines": lines,
        }
    )
    return result


def main():
    """Reads the command line and runs one screen; a mistake in an input file exits with one line saying what to fix."""
    arguments_given = sys.argv[1:]
    if len(arguments_given) == 0 or arguments_given[0] not in SCREENS + ["-h", "--help"]:
        arguments_given = ["weekend"] + arguments_given  # no screen named: this week's outings
    parser = argparse.ArgumentParser(description="Big Bird: what one birder should do this week.")
    subparsers = parser.add_subparsers(dest="screen", required=True)
    screen_parsers = {
        "weekend": subparsers.add_parser("weekend", help="this week's outing(s) (the main screen)"),
        "morning": subparsers.add_parser("morning", help="the day-of re-plan: what next, from where you are"),
        "chase": subparsers.add_parser(
            "chase", help="the chase card of an alerted bird, for any day of the coming week"
        ),
    }
    for screen_parser in screen_parsers.values():
        screen_parser.add_argument(
            "--profile", default=DEFAULT_PROFILE_FILE, help="who is birding (default: %(default)s)"
        )
        screen_parser.add_argument(
            "--situation",
            default=DEFAULT_SITUATION_FILE,
            help="the date, year list, money left and alerts (default: %(default)s)",
        )
        screen_parser.add_argument(
            "--hours", type=float, default=None, help="door-to-door hour limit for this outing (default: the profile's)"
        )
        screen_parser.add_argument(
            "--json", action="store_true", help="print the screen's data as JSON instead of text"
        )
    screen_parsers["morning"].add_argument(
        "--done", default="", help="hotspots done today, ';' between them (you are at the last)"
    )
    screen_parsers["morning"].add_argument(
        "--seen", default="", help="species seen today, ';' between them (4-letter codes work)"
    )
    screen_parsers["morning"].add_argument(
        "--hours-left", type=float, default=None, help="hours until you must be home"
    )
    screen_parsers["chase"].add_argument(
        "--alert", default=None, help="the species of one alert (default: every alert)"
    )
    screen_parsers["chase"].add_argument(
        "--day", default=None, help="judge a chase on this day: Mon..Sun or a date, up to 7 days ahead"
    )
    arguments = parser.parse_args(arguments_given)
    try:
        compute(
            DEFAULT_TABLES,
            arguments.profile,
            arguments.situation,
            hours=arguments.hours,
            screen=arguments.screen,
            done=getattr(arguments, "done", ""),
            seen=getattr(arguments, "seen", ""),
            hours_left=getattr(arguments, "hours_left", None),
            alert=getattr(arguments, "alert", None),
            as_json=arguments.json,
            day=getattr(arguments, "day", None),
        )
    except (ValueError, OSError) as error:
        sys.exit("Big Bird: {}".format(error))


if __name__ == "__main__":
    main()
