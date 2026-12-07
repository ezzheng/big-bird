"""Gray text and the "i", checked on the templates.

The "i" explains what a term means. Gray text (--secondary) is only a value that changes or a status, or the label of a
label and value pair, and one item never has both. A new gray line has to be one of the values or statuses below, or be
written as an ink note.
"""

import os
import re

from bigbird.tests.conftest import PROJECT_FOLDER

WEBSITE = os.path.join(PROJECT_FOLDER, "bigbird", "website")
TEMPLATES = os.path.join(WEBSITE, "templates")

# what a gray line (class "small") may say: a value that changes with the plan or the day, or a status
VALUES_AND_STATUS = {
    "alert_saved_line",
    "deleted_line",
    "dismissed_line",  # statuses: saved, deleted, dismissed
    "saved_elsewhere_line",  # a status: saved, and where it went (Alerts scoped to now)
    "using_new_plan",  # a status: the new plan is in use (Year's suggestion, with Undo)
    "below_targets_line",
    "more_targets",  # values: the other species' new birds, how many more
    "chase_travel_line",
    "near_line",
    "hotspot",
    "review",  # values of a chase: the travel, where, its review status
    "facts",
    "travel_title",  # a day's travel: where to, how long, what it costs
    "head_home_now_line",
    "option_line",
    "other_outing_line",  # values of an option: home at, new birds, cost
    "plan_changed_note",
    "today_updated_note",
    "road_fetch.line",  # statuses: the plan changed, out of date, road times
    "trip_year_line",
    "warning",  # values and statuses: the year line, a warning
}


def templates():
    for name in sorted(os.listdir(TEMPLATES)):
        with open(os.path.join(TEMPLATES, name), encoding="utf-8") as f:
            yield name, f.read()


def gray_lines(text):
    for found in re.finditer(r'<(\w+)[^>]*class="(?:[^"{]* )?small(?: [^"{]*)?"[^>]*>(.*?)</\1>', text, re.S):
        yield found.group(2)


def test_a_gray_line_is_only_a_value_or_a_status():
    for name, text in templates():
        for body in gray_lines(text):
            calls = re.findall(r"\b(?:w|parts)\.(\w+)\(|\{\{ (\w+(?:\.\w+)?) ", body)
            first = [call[0] or call[1] for call in calls][:1]
            assert (
                first and first[0] in VALUES_AND_STATUS
            ), "{}: a gray line that is not a value or a status: {}".format(name, body[:120])


def test_an_item_with_an_i_has_no_gray_line():
    for name, text in templates():
        # a field (its fieldset or its div.field) or a gray line holding an "i"
        for found in re.finditer(r'<fieldset[^>]*>(.*?)</fieldset>|<div class="field[^"]*">(.*?)</div>', text, re.S):
            body = found.group(1) or found.group(2) or ""
            if "parts.info(" in body or "estimated_info(" in body:
                assert 'class="small' not in body, "{}: an item with an i and a gray line: {}".format(name, body[:160])
        for body in gray_lines(text):
            assert "info(" not in body, "{}: a gray line with an i: {}".format(name, body[:120])


def test_explaining_lines_and_labels_with_an_i_are_ink():
    with open(os.path.join(WEBSITE, "static", "style.css"), encoding="utf-8") as f:
        css = f.read()
    assert re.search(r"\.hint, \.note \{ color: var\(--ink\); \}", css)
    assert re.search(r"dt:has\(\.info\), th:has\(\.info\), \.kicker:has\(\.info\) \{ color: var\(--ink\); \}", css)
    # the ink rule comes after every rule that makes .hint gray
    assert css.rindex(".hint, .note { color: var(--ink); }") > css.rindex(
        ".hint { font-size: var(--small); color: var(--secondary)"
    )
