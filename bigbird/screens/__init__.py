"""The regional planner's screens as plain data: what each page asks the planner for.

Everything the tool does except writing words: read the birder's situation, plan this week (bigbird/planner.py),
and turn the plan into what a birder needs: the chance of at least one new bird, named targets, how much data a stop
has, a "why now" or "can wait" reason, the day-of options and the chase cards. Each screen returns plain data:
numbers, names as eBird spells them, ISO dates and outcome codes such as "swap_days", never sentences.
bigbird/wording/ turns them into words for the terminal (bigbird/recommend.py) and the website; --json prints them as
they are (bigbird/JSON_FORMAT.md). Every name is used as screens.<name>:

- outing.py: one outing's numbers (chances, expected new birds, targets, data labels).
- plan.py: the plan every page starts from (plan_with, this week's outings, chase verdicts, warnings, notes).
- week.py: weekend, the This Week page (and the Year page's home-area weeks).
- today.py: morning, the day-of re-plan.
- alerts.py: chase, the Alerts page's chase cards.

The Year page's trips come from the continental planner's screens (bigbird/continental/screens.py).
"""

from bigbird.screens.alerts import *  # noqa: F401,F403
from bigbird.screens.outing import *  # noqa: F401,F403
from bigbird.screens.plan import *  # noqa: F401,F403
from bigbird.screens.today import *  # noqa: F401,F403
from bigbird.screens.week import *  # noqa: F401,F403
