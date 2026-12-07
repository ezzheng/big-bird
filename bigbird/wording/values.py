"""The words for one value, used by every page and the terminal.

A day ("Mon Nov 10"), a week ("Nov 12–18"), a chance ("45%", "Under 5%"), new birds ("1 new bird", "About 13"), a
duration ("4 h 5 min"), a clock time ("3:40 pm"), money ("$30", "$54.50"), a hotspot name, and lists ("A, B and C").
The typographic marks are defined once here.
"""

import datetime
import re

MINUS = "−"  # the true minus sign, for changes ("−3.4 new birds")


EN_DASH = "–"  # ranges only ("Nov 12–18")


EM_DASH = "—"  # only inside eBird hotspot names, where eBird writes "--"


ARROW = "→"  # "from → to" only ("30% → 70%", and between the stops of an outing)


DOT = " · "  # between the items of a row


# Chances are shown rounded to the nearest 5%, about the backtest's calibration error. bigbird/screens/ rounds with the
# same rule (rounded).
PERCENT_STEP = 0.05


def day(value):
    """A date ("2025-11-10", a datetime.date, or a day number) as "Mon Nov 10"."""
    date = as_date(value)
    return "{} {} {}".format(date.strftime("%a"), date.strftime("%b"), date.day)


def weekday(value):
    """A date as its weekday, "Mon"."""
    return as_date(value).strftime("%a")


def as_date(value):
    """An ISO string, a datetime.date or a day number (datetime's ordinal) as a datetime.date."""
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, int):
        return datetime.date.fromordinal(value)
    return datetime.date.fromisoformat(value)


def week_range(week):
    """A week {"first": date, "last": date} as "Nov 12–18", or "Nov 26–Dec 2" when the month changes."""
    first, last = as_date(week["first"]), as_date(week["last"])
    if first.month == last.month:
        return "{} {}{}{}".format(first.strftime("%b"), first.day, EN_DASH, last.day)
    return "{} {}{}{} {}".format(first.strftime("%b"), first.day, EN_DASH, last.strftime("%b"), last.day)


def date_range(first, last):
    """Two ISO days as a range: one day as "Mon Nov 10", else as week_range ("Nov 12–18")."""
    if first == last:
        return day(first)
    return week_range({"first": first, "last": last})


def rounded(probability):
    """A probability rounded to the nearest 5%, as a number: 0.348 -> 0.35."""
    return int(probability / PERCENT_STEP + 0.5) * PERCENT_STEP


def pct(probability, start=True):
    """A chance as text, rounded to 5%: 0.348 -> "35%", 0.02 -> "Under 5%", 0.98 -> "Over 95%".

    Never "0%" or "100%", since the table's chances are never certain. In the middle of a sentence the words are lower
    case: pct(0.02, start=False) -> "under 5%".
    """
    if probability < PERCENT_STEP / 2:
        text = "Under 5%"
    elif probability >= 1 - PERCENT_STEP / 2:
        text = "Over 95%"
    else:
        return "{:.0f}%".format(100 * rounded(probability))
    return text if start else text[0].lower() + text[1:]


def pct_at_least_one(probability, start=True):
    """The chance of at least one new bird: as pct, but "Over 99%" above 0.99 (outings often reach it)."""
    if probability > 0.99:
        return "Over 99%" if start else "over 99%"
    return pct(probability, start)


def signed(number, decimals):
    """A number with a sign, a true minus for negatives: signed(2.05, 1) -> "+2.1", signed(-3.35, 1) -> "−3.4".

    Zero has no sign: "0.0".
    """
    text = "{:.{}f}".format(abs(number), decimals)
    if float(text) == 0:
        return text
    return ("+" if number > 0 else MINUS) + text


def birds(number, decimals=1):
    """New birds with their unit: birds(1.0) -> "1 new bird", birds(0.55, 2) -> "0.55 new birds".

    The singular is used only when the number shown is exactly 1.
    """
    text = "{:.{}f}".format(number, decimals)
    return "{} new bird{}".format(text if float(text) != 1 else "1", "" if float(text) == 1 else "s")


def about(number, start=True):
    """An expected number of new birds for a headline or a card: "About 13" for 13.2, "About 0.4" below 1.

    start=False is for the middle of a sentence ("about 13").
    """
    text = "{:.0f}".format(number) if number >= 0.95 or number < 0.05 else "{:.1f}".format(number)
    return "{} {}".format("About" if start else "about", text)


def about_birds(number, start=True):
    """An expected number of new birds with its noun: "About 13 new birds", "About 1 new bird"."""
    text = about(number, start)
    return "{} new bird{}".format(text, "" if text.endswith(" 1") else "s")


def row_birds(number, start=True):
    """A year row's new birds, whole: "About 13 new birds", and "Under 1 new bird" for 0.05 to 0.95.

    "About 0.5 new birds this week" reads as half a bird, so a row says it as the site says other small numbers ("Under
    1 km").
    """
    if 0.05 <= number < 0.95:
        return "{} 1 new bird".format("Under" if start else "under")
    return about_birds(number, start)


def headline_number(number):
    """The one big number of a page: whole from 10 up ("19"), one decimal below ("4.1")."""
    return "{:.0f}".format(number) if number >= 9.95 else "{:.1f}".format(number)


def whole_birds(number):
    """A whole number of new birds for a headline: "56 new birds", "1 new bird" (rounded)."""
    count = int(round(number))
    return "{} new bird{}".format(count, "" if count == 1 else "s")


def duration(hours):
    """A duration in hours as "4 h 5 min", or "45 min" under an hour."""
    minutes = int(round(hours * 60))
    if minutes < 60:
        return "{} min".format(minutes)
    if minutes % 60 == 0:
        return "{} h".format(minutes // 60)
    return "{} h {} min".format(minutes // 60, minutes % 60)


def clock(time):
    """A time of day (a datetime.datetime or datetime.time) as "3:40 pm", "3 pm", "noon" or "midnight"."""
    if time.hour == 12 and time.minute == 0:
        return "noon"
    if time.hour == 0 and time.minute == 0:
        return "midnight"
    hour = time.hour % 12 or 12
    suffix = "am" if time.hour < 12 else "pm"
    if time.minute == 0:
        return "{} {}".format(hour, suffix)
    return "{}:{:02d} {}".format(hour, time.minute, suffix)


def money(dollars, cents=False):
    """Money: "$30" in whole dollars for a headline or a row, money(54.5, cents=True) -> "$54.50" for a breakdown."""
    if cents:
        return "${:,.2f}".format(dollars)
    return "${:,.0f}".format(dollars)


# Short tags for eBird's all-caps notes. A note not listed is shown in sentence case.
SHORT_TAGS = {
    "FOR STATIONARY SEAWATCH ONLY": "Seawatch only",
    "DO NOT INCLUDE Chimney Rock area": "Not Chimney Rock",
    "DO NOT INCLUDE Horseshoe Pond or beach/estero beyond Horseshoe Pond": "Not Horseshoe Pond",
}


def hotspot(name):
    """An eBird hotspot name for display, as (name, tag or None).

    eBird's "--" becomes "—" (the only em dash we show). An all-caps note in brackets (two or more all-caps words) is
    split off as a tag, short (SHORT_TAGS) or in sentence case. Matching always uses the exact eBird name; this is for
    display only. For example "Ocean Beach-- across from Oceanside Water Polution Plant (FOR STATIONARY SEAWATCH ONLY)"
    becomes ("Ocean Beach—across from Oceanside Water Polution Plant", "Seawatch only").
    """
    name = without_listing_notes(name)
    tag = None
    match = re.search(r"\s*\(([^()]*\b[A-Z]{2,}\s+[A-Z]{2,}\b[^()]*)\)", name)
    if match is not None:
        note = match.group(1).strip()
        if note in SHORT_TAGS:
            tag = SHORT_TAGS[note]
        else:
            words = [word.lower() if word.isupper() else word for word in note.split()]
            tag = " ".join(words)
            tag = tag[0].upper() + tag[1:]
        name = (name[: match.start()] + name[match.end() :]).strip()
    if tag is None:
        # an access note in brackets ("(limited access)", "(view from roadside only)") is worth knowing, so it is a tag
        match = next(
            (found for found in re.finditer(r"\s*\(([^()]*)\)", name) if ACCESS_NOTE.search(found.group(1))), None
        )
        if match is not None:
            words = [word.lower() if word.isupper() and len(word) >= 4 else word for word in match.group(1).split()]
            tag = " ".join(words)
            tag = tag[0].upper() + tag[1:]
            name = (name[: match.start()] + name[match.end() :]).strip()
    name = re.sub(r"\s*--\s*", EM_DASH, name)
    return name, tag


# eBird's notes to checklist writers in a hotspot's name ("(Please use a more specific hotspot where possible.)") say
# how to list there, which a birder going there does not need. They leave the shown name, in brackets or after a " - ",
# and so do notes on what to count and birding trails' map codes. The tables and every key keep eBird's exact name. A
# note on how to behave there ("please park by the playground", "stay on roads") stays.
LISTING_NOTE = re.compile(
    r"\b(us(e|ing) (a )?more (specific|precise|detailed|specified)|consider (using|a)\b|do not use|"
    r"please do not list|do not list|do not report|please use|please include|please split|checklist|"
    r"(check)?lists|historical|retired)\b",
    re.IGNORECASE,
)
# What a checklist there should count, in brackets only ("does not include Oso Reservoir", "excluding below dam")
SCOPE_NOTE = re.compile(
    r"\b((do(es)?|not to|don'?t) (not )?include|not including|not included|exclud(e|es|ing))\b|\s\bOK$", re.IGNORECASE
)
# A birding trail's map code, such as "(LTC 035)" on the Great Texas Coastal Birding Trail
TRAIL_CODE = re.compile(r"\s*\((UTC|CTC|LTC|HOTE|HOTW|FWTX|PHP|PPWE|PPWW|NABT) \d{1,3}[A-Za-z]?\)")
ACCESS_NOTE = re.compile(r"\b(access|restricted|permit|permission|closed|private|only)\b", re.IGNORECASE)


def without_listing_notes(name):
    """A hotspot name without its notes to checklist writers, for display.

    A bracket loses its notes part by part ("(north end; do not include Toy Cove)" -> "(north end)"). An all-caps note
    on what to count ("(DO NOT INCLUDE Toy Rock area)") stays, for hotspot() to make its tag.
    """

    def kept(found):
        opening, inside, closing = found.group(0).strip()[0], found.group(1), found.group(0).strip()[-1]
        parts = [
            part
            for part in inside.split(";")
            if not (
                LISTING_NOTE.search(part)
                or SCOPE_NOTE.search(part)
                and not re.search(r"\b[A-Z]{2,}\s+[A-Z]{2,}\b", part)
            )
        ]
        if len(parts) == len(inside.split(";")):
            return found.group(0)
        return "" if not parts else " {}{}{}".format(opening, ";".join(parts).strip(), closing)

    shown = TRAIL_CODE.sub("", name)
    shown = re.sub(r"\s*\(((?:[^()]|\([^()]*\))*)\)", kept, shown)  # one bracket inside allowed: "location(s)"
    shown = re.sub(r"\s*\[([^\[\]]*)\]", kept, shown)
    for found in re.finditer(r"\s+-+\s*", shown):
        if LISTING_NOTE.search(shown[found.end() :]) and not LISTING_NOTE.search(shown[: found.start()]):
            shown = shown[: found.start()]
            break
    # a note after eBird's "--" or a "-" ("Toy Park--please use a more ..."), or after "please" at the end
    shown = re.sub(
        r"\s*-+\s*(please (consider|use)|consider|use more|do not use|exclud(e|es|ing))\b.*$",
        "",
        shown,
        flags=re.IGNORECASE,
    )
    shown = re.sub(r"\s+please\s+(consider|use)\b.*$", "", shown, flags=re.IGNORECASE)
    shown = re.sub(r"(\s+-+)?\s+ONLY$", " only", shown)  # "Toy Canyon - ONLY", "Toy NWR--Visitor Center ONLY"
    if shown != name:
        shown = re.sub(
            r"\*(?=\s|$)", "", shown
        )  # eBird's mark of a general hotspot, before its note ("Toy NP* (use more ...)")
        shown = re.sub(
            r"[\s;,:-]+$", "", shown
        )  # what stood before a note cut off ("Toy Valley--(Do not use this location)")
    return shown.strip() or name


def hotspot_text(name):
    """A hotspot name as one string for the terminal: the name, then its tag in square brackets."""
    shown, tag = hotspot(name)
    return shown if tag is None else "{} [{}]".format(shown, tag)


def stops_text(stops):
    """The stops of an outing as one string: "Presidio—Battery Godfrey → Fort Mason"."""
    return " {} ".format(ARROW).join(hotspot_text(stop) for stop in stops)


def and_list(items):
    """A list in words: [] -> "", ["A"] -> "A", ["A", "B"] -> "A and B", ["A", "B", "C"] -> "A, B and C"."""
    items = list(items)
    if len(items) <= 1:
        return "".join(items)
    return "{} and {}".format(", ".join(items[:-1]), items[-1])


def or_list(items):
    """As and_list, with "or": ["A", "B"] -> "A or B"."""
    items = list(items)
    if len(items) <= 1:
        return "".join(items)
    return "{} or {}".format(", ".join(items[:-1]), items[-1])


def plural(count, noun, nouns=None):
    """A count with its noun: plural(1, "checklist") -> "1 checklist", plural(3, "checklist") -> "3 checklists"."""
    return "{} {}".format(count, noun if count == 1 else (nouns or noun + "s"))


def typed(text):
    """A name the birder typed that matched nothing, in quotes so a typo is visible: "“Hermit Thursh”"."""
    return "“{}”".format(text)


def sentence(text):
    """A sentence from a message: a capital first letter, and a full stop unless it ends with "?" or "."."""
    text = text.strip()
    if text == "":
        return text
    text = text[0].upper() + text[1:]
    return text if text[-1] in ".?" else text + "."
