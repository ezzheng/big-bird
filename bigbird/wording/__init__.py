"""Every word the birder reads, for the terminal and the website.

`bigbird/screens/` returns each screen as numbers, names, dates and outcome codes ("swap_days", "year_list_old", ...),
never sentences. This package turns them into text. The terminal (`bigbird/recommend.py`) and the website (whose
templates call these as `w.day`, `w.money`, ...) both use it, so the two always say the same thing in the same words.
Every name is used as `wording.<name>`, whichever module holds it:

    values.py      one value: a day, a week, a chance, new birds, a duration, a clock time, money, a hotspot name, a
        list outcomes.py    one template per outcome code: chase verdicts, warnings, notes and messages parts.py
        words shared by several website pages: forms, pickers, outing cards, the map, the waiting pages year.py
        the Year page: the year plan and its trips trip.py        a trip's page (/trip/N) and its PDF for the field
        trip_names.py  a trip's short name, from the regions it visits week.py        Year's row of this week: the
        outings today.py       an outing day, shown as part of Next next.py        Next: what comes next, after that, a
        trip under way alerts.py      Alerts: the rare birds reported setup.py       My Setup: what lasts all year
        changes.py     an outing's and a trip's own controls, the calendar, the line after a change welcome.py     the
        home page and About (not about.py: wording.about is a function, and a module would hide it) vocabulary.py  the
        planner's internal words a page must never show

The rules every module follows: sentence case; label and value for facts, a sentence only for advice; "new birds" for
species not yet on the year list, always with its noun ("About 6 new birds"); "Chance" for seeing a bird and "Still
there" for a rare bird being present; no semicolons, no "!", no em dash and no "points" in our own text. A full sentence
ends with a full stop, and a headline, label, value, table cell or button does not. Our own text uses curly apostrophes
and quotes.
"""

from bigbird.wording.alerts import *  # noqa: F401,F403
from bigbird.wording.changes import *  # noqa: F401,F403
from bigbird.wording.next import *  # noqa: F401,F403
from bigbird.wording.outcomes import *  # noqa: F401,F403
from bigbird.wording.parts import *  # noqa: F401,F403
from bigbird.wording.setup import *  # noqa: F401,F403
from bigbird.wording.today import *  # noqa: F401,F403
from bigbird.wording.trip import *  # noqa: F401,F403
from bigbird.wording.trip_names import *  # noqa: F401,F403
from bigbird.wording.values import *  # noqa: F401,F403
from bigbird.wording.vocabulary import *  # noqa: F401,F403
from bigbird.wording.week import *  # noqa: F401,F403
from bigbird.wording.welcome import *  # noqa: F401,F403
from bigbird.wording.year import *  # noqa: F401,F403
