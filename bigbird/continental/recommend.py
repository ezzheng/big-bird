"""The Big Year tool in the terminal.

    python -m bigbird.continental.recommend season --model data/continental/aba_2016_2025 --profile P.json --situation S.json
    python -m bigbird.continental.recommend today ...    on a stay: today's outing and the rest of the stay
    python -m bigbird.continental.recommend chase ... [--alert "Species"]

--json prints the screen's data (screens.py) instead of text.
"""

import argparse
import json
import sys

from bigbird.continental import screens
from bigbird.continental.profile import load_big_year_profile
from bigbird.continental.situation import read_continental_situation
from bigbird.inputs import read_json
from bigbird.wording import DOT, day, money, pct

VERDICTS = {
    "on_plan": "Already in your plan",
    "worth_it": "Worth the trip",
    "not_worth_it": "Not worth the trip",
    "cannot": "No trip fits (days, money or reach)",
    "out_of_hubs": "Not near any hub",
    "on_list": "Already on your list",
    "where_unknown": "Where in the hub? Give its hotspot or coordinates",
    "out_of_reach_from_base": "Too far from the hub's base for a day's outing",
    "hub_not_built": "No tables for that hub yet",
}


def money_or_none(value):
    return "no money limit" if value is None else money(value)


def mode_text(leg):
    """How a leg goes: its mode, and the boat when it also takes one."""
    return leg["mode"] if not leg.get("boat_via") else "{} and the boat (via {})".format(leg["mode"], leg["boat_via"])


def season_lines(data):
    lines = [
        "Big Bird{}Big Year{}{}{}Week {} of 52".format(DOT, DOT, day(data["date"]), DOT, data["week"]),
        "At {}{}Year list {} species{}{} left".format(
            data["location"], DOT, data["year_list"], DOT, money_or_none(data["money_left"])
        ),
    ]
    if data["unmatched"]:
        lines.append("Not matched (left out): " + ", ".join(data["unmatched"]))
    lines.append("")
    if data["travel_this_week"]:
        for leg in data["travel_this_week"]:
            lines.append(
                "Travel {} -> {} by {}{}{}{}".format(
                    leg["from"],
                    leg["to"],
                    mode_text(leg),
                    DOT,
                    ", ".join(day(d) for d in leg["dates"]) or "same day",
                    DOT + money(leg["money"]),
                )
            )
    if data["this_week"]:
        for stay in data["this_week"]:
            lines.append("This week: {}, {}".format(stay["hub_name"], ", ".join(day(d) for d in stay["dates"])))
            lines.append(
                "  About {:.0f} new birds expected{}first outing: {}".format(
                    stay["expected_new_species"], DOT, " -> ".join(stay["first_outing"] or ["(none)"])
                )
            )
            if stay["targets"]:
                lines.append(
                    "  Targets " + DOT.join("{} {}".format(t["species"], pct(t["chance"])) for t in stay["targets"])
                )
    elif not data["travel_this_week"]:
        lines.append("This week: nothing planned (the plan's next trip is later)")
    lines.append("")
    lines.append(
        "The rest of the year ({:.0f} new birds expected by Dec 31{}{} planned{}{} nights away)".format(
            data["expected_by_dec31"], DOT, money(data["money_planned"]), DOT, data["nights_away"]
        )
    )
    for stay in data["stays"]:
        travel = ", ".join("{} by {}".format(leg["to"], mode_text(leg)) for leg in stay["legs_in"])
        lines.append(
            "  Week {:2d}  {:38s} {} day{}  +{:.1f}{}".format(
                stay["week"],
                stay["hub_name"][:38],
                stay["days"],
                "" if stay["days"] == 1 else "s",
                stay["expected_new_species"],
                "   (" + travel + ")" if travel else "",
            )
        )
    for alert in data["alerts"]:
        text = {
            "in_plan": "goes there " + day(alert.get("date", data["date"])),
            "not_in_plan": "not in the plan",
            "out_of_hubs": "not near any hub",
            "on_list": "already on your list",
        }.get(alert["code"], VERDICTS.get(alert["code"], alert["code"]))
        lines.append("Alert: {}{}{}".format(alert["species"], DOT, text))
    if data.get("trips"):
        lines.append("")
        lines.append("Trips (what each is estimated to cost, to log against what you spend):")
        for trip in data["trips"]:
            parts = DOT.join(
                "{} {}".format(category, money(dollars))
                for category, dollars in trip["money"].items()
                if dollars >= 0.5
            )
            lines.append(
                "  Week{} {}: {}{}{} = {}".format(
                    "s" if len(set(trip["weeks"])) > 1 else "",
                    ", ".join(str(w) for w in sorted(set(trip["weeks"]))),
                    ", ".join(dict.fromkeys(trip["hubs"])),
                    DOT,
                    money(trip["total"]),
                    parts,
                )
            )
    expenses = data.get("expenses")
    if expenses:
        lines.append("")
        lines.append(
            "Spent so far {} ({} row{} in your expenses file)".format(
                money(expenses["spent"]), expenses["rows"], "" if expenses["rows"] == 1 else "s"
            )
        )
        adjusted = [(category, factor) for category, factor in expenses["factors"].items() if factor != 1.0]
        if adjusted:
            lines.append(
                "Prices adjusted to what you spend: "
                + DOT.join(
                    "{} x{:.2f} ({} row{})".format(
                        category,
                        factor,
                        expenses["estimated_rows"].get(category, 0),
                        "" if expenses["estimated_rows"].get(category, 0) == 1 else "s",
                    )
                    for category, factor in adjusted
                )
            )
    lines.append("")
    sources = data.get("cost_sources")
    if sources:
        said = {
            "fares": {"table": "average fares paid", "formula": "a distance formula for fares"},
            "lodging": {"table": "government lodging ceilings", "profile": "your profile's lodging and food"},
            "gas": {"table": "regional gas prices", "baseline": "one baseline gas price"},
            "rental": {"table": "rental-car surveys", "profile": "your profile's rental price"},
        }
        lines.append(
            "Numbers are for an average eBirder; costs are estimates ({}), not prices you can book.".format(
                ", ".join(said[category][source] for category, source in sources.items())
            )
        )
    else:
        lines.append("Numbers are for an average eBirder; costs are assumed rates (fares, lodging), not prices.")
    return lines


def today_lines(data):
    if data["message"] == "not_on_a_stay":
        return ['Not on a stay: give "stay": {"hub": ...} in the situation (the season screen says where to go)']
    lines = ["Big Bird{}Today{}{}{}{}".format(DOT, DOT, day(data["date"]), DOT, data["hub"])]
    if data["message"] == "flying_today":
        lines.append("You fly today: no outing today (a day with a flight is travel only)")
    if data["done"]:
        lines.append("Done on this stay: " + ", ".join(data["done"]))
    for entry in data["days"]:
        label = (
            "Today"
            if entry.get("date", data["date"]) == data["date"] and entry["day"] == 1
            else day(entry["date"])
            if "date" in entry
            else "Day {}".format(entry["day"])
        )
        lines.append("{}: {}".format(label, " -> ".join(entry["stops"])))
        lines.append(
            "  About {:.1f} new birds{}{:.1f} h{}".format(
                entry["expected_new_species"],
                DOT,
                entry["hours"],
                "".join(DOT + "{} {}".format(a["species"], pct(a["chance"])) for a in entry["alerts"]),
            )
        )
        if entry["targets"]:
            lines.append(
                "  Targets " + DOT.join("{} {}".format(t["species"], pct(t["chance"])) for t in entry["targets"])
            )
    if not data["days"] and data["message"] != "flying_today":
        lines.append("Nothing left here worth a day: move on")
    return lines


def chase_lines(data):
    if data["message"]:
        return ["No alerts" if data["message"] == "no_alerts" else "No alert for that species"]
    lines = []
    for card in data["cards"]:
        lines.append("Chase? {}{}{}".format(card["species"], DOT, card.get("hub", "")))
        lines.append("  " + VERDICTS[card["verdict"]])
        if "gain_by_dec31" in card:
            lines.append(
                "  {:+.1f} species by Dec 31{}arrive {}{}{}{} more".format(
                    card["gain_by_dec31"],
                    DOT,
                    day(card["arrival"]),
                    DOT,
                    ""
                    if card["chance_on_arrival"] is None
                    else "still there {}".format(pct(card["chance_on_arrival"])) + DOT,
                    money(card["extra_money"]),
                )
            )
        if "chance_there_by_day" in card:
            lines.append(
                "  Still there "
                + DOT.join("{} {}".format(day(e["date"]), pct(e["chance"])) for e in card["chance_there_by_day"][:7])
            )
    return lines


def main(arguments=None):
    parser = argparse.ArgumentParser(description="Big Bird for a Big Year over the ABA Area")
    parser.add_argument("screen", nargs="?", default="season", choices=["season", "today", "chase"])
    parser.add_argument("--model", required=True, help="a continental model folder (bigbird/continental/model.py)")
    parser.add_argument("--profile", help="a Big Year profile (bigbird/continental/profile.py)")
    parser.add_argument("--situation", required=True)
    parser.add_argument("--alert")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(arguments)
    try:
        profile = load_big_year_profile(args.profile)
        info = read_continental_situation(args.model, profile, read_json(args.situation))
        if args.screen == "season":
            data, lines = screens.season(info), None
            lines = season_lines(data)
        elif args.screen == "today":
            data = screens.today(info)
            lines = today_lines(data)
        else:
            data = screens.chase(info, args.alert)
            lines = chase_lines(data)
    except ValueError as error:
        print("Problem: {}".format(error))
        return 1
    if args.json:
        print(json.dumps(data, indent=1, default=float))
    else:
        print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
