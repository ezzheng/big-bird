"""One vocabulary: the planner's internal words that a page must never show.

An outing is one day's birding, a trip is at least one night away, and a long drive with no night is an outing with its
distance. "Stay", "hub" and "package" are the continental planner's own words. A birder never sees them as nouns,
because the pages already have a word for each (the trip's places, a place you stay, the trip). "Where you stay" (the
verb) is plain English and allowed.
"""

import re

# What a page's visible text must never contain (case-insensitive). Each pattern matches the noun use only.
INTERNAL_WORDS = [
    r"\bhubs?\b",
    r"\bpackages?\b",
    r"\bbases?\b(?! de\b)",  # the trip engine's word for where you sleep; a Quebec hotspot is a "base de plein air"
    r"\b(the|this|a|each|every|your|that|one|next|first|last) stay\b",
    r"\bstay[’']s\b",
    r"\bstays\b(?! (as|the same|where|in|at|on|put|with|open|closed|booked|kept|fixed))",
]


def internal_words(text):
    """Return each internal word in a page's visible text with a few words around it (empty when none)."""
    found = []
    for pattern in INTERNAL_WORDS:
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            found.append(text[max(0, match.start() - 30) : match.end() + 30].replace("\n", " "))
    return found


def visible_text(html):
    """Return a page's visible words: the HTML without scripts, styles, tags and attributes (which may say "hub")."""
    html = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", html)
    html = re.sub(r"(?s)<!--.*?-->", " ", html)
    html = re.sub(r"(?s)<[^>]+>", " ", html)
    return re.sub(r"\s+", " ", html)
