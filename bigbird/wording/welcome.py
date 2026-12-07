"""The home and About pages' words (/ and /about): the welcome, what a Big Year is, how the numbers work, and what
Big Bird leaves out.
"""


def welcome_lede():
    return "Plans your birding outings for a Big Year, week by week, to find the most new birds by Dec 31."


def welcome_steps():
    """The home page's 3 steps as (title, what it is, [(page, its name)] the step links to).

    The week is a row of Year, so planning the week is part of "Plan your year": two steps linking to the same page
    would read as two places.
    """
    return [
        (
            "Set up your year",
            "Input where you are located, how you travel, and the birds already on your year list.",
            [("setup", "My Setup")],
        ),
        (
            "Plan your year",
            "See the rest of your year week by week, up to 3 outings a week, and what it costs.",
            [("year", "Year")],
        ),
        (
            "Re-plan on the day",
            "When you’re out birding, adapt your day-of plans based on what you actually see "
            "and relevant rare-bird alerts.",
            [("next", "Next"), ("alerts", "Alerts")],
        ),
    ]


def about_page(elsewhere=None):
    """The About page as [(part heading or None, [(heading, [paragraphs])])].

    elsewhere is the birder's home area when it is not the Bay Area ("the Seattle area", or "" for a home outside every
    supported area), else None. The numbers measured for the Bay Area then say where they were measured.
    """
    return [
        (None, big_year_sections()),
        ("How the numbers work", numbers_page()),
        ("Where Big Bird plans", areas_sections()),
        ("Limitations", leaves_out_sections(elsewhere)),
    ]


def areas_sections():
    """About's supported areas (bigbird/website/home_areas.py) and what "supported" means."""
    from bigbird.website.home_areas import area_names, coming_names
    from bigbird.wording.values import and_list

    roads = (
        "with real road times."
        if len(area_names()) == 1
        else "with real road times in the Bay Area and drive times estimated from the distance elsewhere."
    )
    lines = [
        "Big Bird plans outings near home in {}. Supported means Big Bird plans each outing near your home from that area’s "
        "eBird hotspots, {}".format(and_list(area_names()), roads)
    ]
    if coming_names():
        lines.append("Coming next, chosen by how many eBird checklists each has: {}.".format(and_list(coming_names())))
    lines.append("Trips can go anywhere in the ABA Area. They start from a home in a supported area.")
    return [("Supported areas", lines)]


def big_year_sections():
    return [
        (
            "A Big Year",
            [
                "A Big Year is a personal challenge to see as many bird species as you can in one calendar "
                "year, from Jan 1 to Dec 31. Each species counts once, the first time you see it, so your "
                "year list only grows. Some birders cross the country, but most stay closer to home, in "
                "their own county or region."
            ],
        ),
        (
            "Why plan it",
            [
                "Time and money are limited, and birds come and go with the seasons. A species that is easy "
                "to find this month may be gone the next, and many rare birds stay only a day or two. So the "
                "question each week is not where the most birds are, but where the most birds you haven’t "
                "seen yet are, and which of them can wait.",
                "Big Bird answers that from ten years of eBird checklists in your region. Each week it plans "
                "your outings for the rest of the year, and on an outing day it re-plans from what you "
                "actually see.",
            ],
        ),
        (
            "Hotspots",
            [
                "A hotspot is a public birding place on eBird. Birders share their checklists from it, and Big "
                "Bird uses those checklists to estimate which birds you’re likely to see there. Every outing "
                "visits hotspots."
            ],
        ),
        (
            "Outings in the same week",
            [
                "Big Bird combines your chances across outings as if each outing were a fresh "
                "try. We checked that against real eBird birders who went out twice in one "
                "week. At two different hotspots, the second outing found as many new birds as "
                "predicted, or a few more, so if anything Big Bird plans too few second "
                "outings. A second visit to the same hotspot found fewer, so a week’s two "
                "outings never share a hotspot.",
                "The second outing did a little better than we had allowed for before the "
                "check. Big Bird keeps the formula, since that error makes it cautious rather "
                "than overconfident.",
                "Big Bird plans up to 3 outings a week. Its numbers held on real 2025 eBird "
                "checklists for up to 3, and a 4th outing found about 12% fewer of the birds "
                "still missing than expected. It plans week by week, not day by day.",
            ],
        ),
    ]


def numbers_page():
    """How the numbers work, as [(heading, [paragraphs])]."""
    return [
        (
            "New birds",
            [
                "Species not yet on your year list. “About 13 new birds” is the number an outing is "
                "expected to add: each target’s chance, added up."
            ],
        ),
        (
            "Chance",
            [
                "For a target, the chance of seeing it on one 1.5-hour visit, from eBird checklists at that "
                "hotspot in the same three weeks of 2016 to 2025. An outing of several stops misses a species "
                "only if every stop misses it.",
                "For a rare bird, the chance it is still there, times a 70% chance of finding it. The 70% is "
                "assumed. “Still there” falls every night: about half of rare birds are gone after one. A bird "
                "on one day has one chance everywhere: on the outing card, in the alerts and on its chase card.",
            ],
        ),
        (
            "Season",
            [
                "The small bars show a target’s chance week by week, January to December, in the 9 bar heights "
                "eBird uses. The tall line marks this week."
            ],
        ),
        (
            "A better day for a chase",
            [
                "Big Bird suggests another day for a rare bird on your plan only when that "
                "day’s chance is higher by at least 10 points, for example 70% against 60%. "
                "Smaller differences are within the estimates’ error."
            ],
        ),
        (
            "Places",
            [
                "A rare bird reported away from a hotspot is planned with the nearest hotspot within 1 km, "
                "since one outing reaches both. The alerts list shows the place as reported, and its chase card "
                "names the hotspot used."
            ],
        ),
        (
            "How good the estimates are",
            [
                "We replayed the planner on real 2025 checklists. Its outings near home found "
                "13–34% fewer new birds than it expected, so expect fewer near home. Trips came "
                "closer, as Places with few checklists below says. Rare-bird chances were "
                "checked against 2025 reports and were about 5 points off on average."
            ],
        ),
        (
            "The plan",
            [
                "Each week the planner picks the outings that add the most new birds by Dec 31, counting "
                "money and time, then plans again the next week with what you saw. Alternative outings this "
                "week are best for this week only. The plan is best for the whole year.",
                # my_setup.as_of counts a passed planned outing as done
                "Big Bird counts a planned outing as done once its day has passed. If you didn’t go, mark that day busy "
                "in your [calendar](setup#calendar), and Big Bird plans the outing again.",
            ],
        ),
        (
            "How rare",
            [
                "“About 10 a year here” counts separate rare birds of the species at our hotspots (the region’s "
                "hotspots Big Bird plans with) in 2016 to 2025, "
                "not reports."
            ],
        ),
    ]


def leaves_out_sections(elsewhere=None):
    """What Big Bird leaves out, as [(heading, [paragraphs])].

    The numbers come from the ABA Area's tables of 2016 to 2024, as measured by experiments/continental_report.py
    (its aba_codes, concentration and budget experiments).
    """
    measured = (
        "a plan from the Bay Area expects"
        if elsewhere is None
        else "a plan from the Bay Area, where we measured it, expects"
    )
    if elsewhere is None:
        hidden_here = "In the Bay Area it leaves out Spotted Owl."
    elif elsewhere:
        hidden_here = (
            "In the Bay Area, where we checked, it leaves out Spotted Owl. We have not checked {} yet.".format(
                elsewhere
            )
        )
    else:
        hidden_here = "In the Bay Area, where we checked, it leaves out Spotted Owl."
    return [
        (
            "What Big Bird plans: the reliable part",
            [
                "Big Bird plans the birds you can expect to see from land at public eBird hotspots, "
                "seen often enough in ten years of checklists to estimate a chance. Across the ABA "
                "Area, 724 species have at least a 5% chance on one visit to some hotspot in some "
                "week, and with no limit on money or time {} about 695 of them.".format(measured),
                "The best Big Years go much higher, mostly through rare birds chased on alerts and "
                "birds seen from boats.",
            ],
        ),
        (
            "Boat trips",
            [
                "Big Bird leaves out checklists longer than 10\u00a0km or 6 hours, so seabirds seen only from boats are not "
                "planned. That means shearwaters, petrels, storm-petrels and most alcids. Bermuda Petrel and "
                "Desertas Petrel are two of them. A pelagic trip is yours to add."
            ],
        ),
        (
            "Rare birds come through alerts",
            [
                "Big Bird’s tables have all of the ABA’s code 1 birds, 97% of code 2, 89% of code 3, "
                "81% of code 4, 29% of code 5 and none of code 6. A code 3 to 5 bird in the "
                "tables still has too low a chance in any week to plan a trip for.",
                "So rare birds come to Big Bird through alerts. Add each one you hear of on "
                "[Alerts](alerts), and its card judges the chase.",
            ],
        ),
        (
            "Birds eBird hides",
            [
                "eBird withholds the records of sensitive species to protect them, so Big Bird never sees them. "
                "Across the ABA Area that leaves out Gyrfalcon, Spotted Owl, Northern Hawk Owl, Great Gray Owl, "
                "Gunnison Sage-Grouse, Lesser Prairie-Chicken, Akohekohe, Maui Parrotbill and Puaiohi. " + hidden_here
            ],
        ),
        (
            "Closed islands",
            [
                "Midway Atoll and the Northwestern Hawaiian Islands need a permit or are closed to visitors. Laysan "
                "Duck, Laysan Finch, Millerbird and Nihoa Finch live only there, and Bonin Petrel nests there, so "
                "Big Bird does not plan for them."
            ],
        ),
        # the reviewed list of 252 excluded hotspots is kept private, so no names here
        (
            "Hotspots a birder can’t use",
            [
                "Big Bird also leaves out about 250 hotspots a birder can’t use: closed to the "
                "public, for official use only, or not a place to bird. We read each one before leaving it out, so a plan "
                "never sends you to one."
            ],
        ),
        # the weekend birder's 8 years replayed on real 2025 checklists: trips found 0.80 of the forecast when planned
        # everywhere and 0.91 with the 5-checklist rule, with 411.8 against 406.0 species for the year
        (
            "Places with few checklists",
            [
                "On trips, Big Bird plans outings only at hotspots with at least 5 eBird checklists "
                "of their own in that week of the year. Elsewhere its estimates lean on other weeks and "
                "nearby places. When we replayed plans on real 2025 checklists, trips that went to such "
                "places found 80% of the new birds Big Bird expected. Planned without them, trips found "
                "91%, and the year about the same number of species."
            ],
        ),
    ]
