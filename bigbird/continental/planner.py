"""The continental planner: which hubs to stay at, in which weeks (report Sec. 2.1 and 4.1, the year level).

The MDP, one level up from `bigbird/planner.py` (App. A):

- State: the week, dollars and days away left, where the birder and their own car are, any rental car, the year list
  over all hubs' species, and the alerts (`ContinentalState`).
- Action: this week's stays: none, one (hub, days, package), or several in order (`week_stays`). A stay in the home
  area is at home: day outings, no lodging.
- Transitions: the stays are joined by legs (hubs.py) on the profile's available dates. A leg takes its travel days just
  before the stay it goes to, and the trip home starts right after the last stay. Between two stays away the birder goes
  home and back if that fits and costs less, counting each travel day at value_of_a_day_dollars. Every night away pays
  lodging and food, and every rental day its pickup airport's price (`CarState`).
- Reward: new species. With the stays' packages (model.py), the corridor outings and the alerts, a plan's expected new
  species is exact by Eq. 2 (evaluation.py).

The plan is made by receding horizon: plan the rest of the year, take this week's stays, plan again next week. The
plan is built in the three passes of Sec. 4.1 (search.py):

1. Greedy insertion by the marginal gain of Eq. 4, ranked by gain and, with limits, by gain per dollar.
2. Local changes, week by week: drop a stay, change its days, move it to another hub, or add a second hub.
3. Merging nearby trips into one multi-hub trip, then spending the money saved.

A plan from scratch also spends any money left (`refill`) and, with limits, tries further starts (EXTRA_RANKINGS and
`make_room`); the best is kept. The objective is the expected new species minus the profile's min_new_species_per_day
for every day the plan uses. This file sets up the problem (`ContinentalProblem`) and runs the passes
(`plan_season`); a plan's exact value is `PlanEvaluation` in evaluation.py and the passes are `PlanSearch` in search.py.
"""

import datetime
import math

import numpy

from bigbird.alerts import ASSUMED_DETECTION_PROBABILITY
from bigbird.continental.evaluation import DAY_TIEBREAK, EARLIER_PREFERENCE, PlanEvaluation  # noqa: F401
from bigbird.continental.hubs import ContinentalLegs, home_hub_of
from bigbird.continental.model import MOST_DAYS_A_WEEK, package_settings

# Other modules, the tests and saved (pickled) plan states take these names from here.
from bigbird.continental.plans import (  # noqa: F401
    COST_CATEGORIES,
    TINY,
    CarState,
    ContinentalState,
    Stay,
    week_stays,
    week_value,
)
from bigbird.continental.prices import load_prices, local_car_dollars_per_km
from bigbird.continental.profile import HOME
from bigbird.continental.search import ASCENT_SWEEPS, REFILL_ROUNDS, SHORT_PACKAGE, PlanSearch  # noqa: F401
from bigbird.inputs import NUMBER_OF_WEEKS, TRAVEL_MODES

SEARCH_DAY_PRICE = 0.25  # a day's price for a second search pass in max_species mode (a heuristic, not the objective)
# A further start for a plan from scratch: greedy ranked by species / cost^0.3, between species (0) and per dollar (1).
EXTRA_RANKINGS = (0.3,)


class ContinentalProblem(PlanEvaluation, PlanSearch):
    """The continental Big Year problem for a profile and year.

    Args:
        cost_factors: {category: factor} over COST_CATEGORIES, what the birder really spends against the estimates
            (from their expenses, situation.py). Each multiplies its category's prices; the default is 1.
    """

    def __init__(self, model, profile, year, travel_folder=None, cost_factors=None):
        self.model = model
        self.profile = profile
        self.year = year
        self.hubs = model.hubs
        self.number_of_hubs = len(self.hubs)
        self.home = self.number_of_hubs
        self.prices = load_prices(profile.prices)  # None: the single assumed prices
        self.cost_factors = {category: float((cost_factors or {}).get(category, 1.0)) for category in COST_CATEGORIES}
        factor = self.cost_factors
        self.legs = ContinentalLegs(self.hubs, profile, travel_folder, self.prices, self.cost_factors)
        self.home_hub = home_hub_of(self.hubs, profile)
        self.home_outings_limit = profile.home_outings_limit  # outings a week at home
        self.day_kinds = profile.day_kinds(year)
        self.home_days_before = numpy.concatenate([[0], numpy.cumsum([kind == HOME for kind in self.day_kinds])])
        self.dates_by_week = [
            [date.toordinal() for date in profile.available_dates(year, week)][:MOST_DAYS_A_WEEK]
            for week in range(NUMBER_OF_WEEKS)
        ]
        self.available_days = numpy.array([len(dates) for dates in self.dates_by_week])
        self.last_day_of_year = datetime.date(year, 12, 31).toordinal()
        self.number_of_species = model.number_of_species()
        self.has_money_limit = profile.has_money_limit()
        self.has_days_limit = profile.max_days_away is not None
        self.detection_probability = (
            model.rarities.detection_probability if model.rarities is not None else ASSUMED_DETECTION_PROBABILITY
        )
        self.plane = self.legs.modes.index("plane") if "plane" in self.legs.modes else -1

        # Where a stay at each hub puts the birder: the hub, or home for the home area's hubs.
        self.location_of_hub = numpy.arange(self.number_of_hubs)
        if self.home_hub is not None:
            self.location_of_hub[self.home_hub] = self.home
        # The home area: more hubs that count as home, with day outings and no lodging.
        self.home_area_hubs = sorted(
            set(
                ([] if self.home_hub is None else [self.home_hub])
                + [
                    model.hub_number(hub_id)
                    for hub_id in (profile.home_area_hubs or [])
                    if hub_id in [hub.id for hub in model.hubs]
                ]
            )
        )
        for hub in self.home_area_hubs:
            self.location_of_hub[hub] = self.home
        # Hubs a stay may use: with packages, and reachable from home.
        self.plannable = numpy.array(
            [
                model.packages[h] is not None and self.legs.reachable[self.home, self.location_of_hub[h]]
                for h in range(self.number_of_hubs)
            ],
            dtype=bool,
        )
        self.hubs_allowed = self.plannable.copy()  # baselines may narrow this (e.g. home only)
        # Trips go only to the regions picked and the home area, and en-route birding keeps to them too.
        self.corridor_allowed = numpy.ones(self.number_of_hubs, dtype=bool)
        if profile.trip_regions is not None:
            regions = set(profile.trip_regions)
            limit = numpy.array(
                [
                    hub.region in regions or self.location_of_hub[number] == self.home
                    for number, hub in enumerate(self.hubs)
                ],
                dtype=bool,
            )
            self.hubs_allowed &= limit
            self.corridor_allowed &= limit
        self.only_this_week = False  # the greedy-this-week baseline
        self.search_counts = {}  # greedy_plan's candidates tried and rejected
        # The local-change pass's sweeps from scratch; a warm start takes ascent_sweeps // ASCENT_SWEEPS, at least one.
        # search_seed None is the deterministic search; a seed jitters greedy insertion's scores (search.py
        # SEED_JITTER), and best_of keeps the best of that many seeded searches.
        self.ascent_sweeps = ASCENT_SWEEPS
        self.search_seed = None
        self.best_of = 1
        # Prices, all times the profile's price_scale. night_extra is how much more than the profile's lodging and food
        # a night at a hub costs by the price tables.
        scale = profile.price_scale
        self.away_per_night = (profile.lodging_per_night + profile.food_per_day) * scale * factor["lodging"]
        self.rental_per_day = profile.rental_car_per_day * scale * factor["rental"]
        self.access_costs = numpy.zeros(self.number_of_hubs)
        self.night_extra = numpy.zeros(self.number_of_hubs)  # the mean of the months
        self.night_extra_by_month = numpy.zeros((self.number_of_hubs, 12))  # a night of a stay there, in each month
        for number, hub in enumerate(self.hubs):
            access = self.prices.access_cost(hub.id) if self.prices is not None else None
            self.access_costs[number] = (
                (hub.access_cost_dollars if access is None else access) * scale * factor["access"]
            )
            for month in range(1, 13):
                listed = self.prices.lodging(hub.id, month) if self.prices is not None else None
                if listed is not None:
                    self.night_extra_by_month[number, month - 1] = (
                        listed[0] * profile.lodging_style + listed[1] * profile.food_style
                    ) * scale * factor["lodging"] - self.away_per_night
            self.night_extra[number] = self.night_extra_by_month[number].mean()
        # A rental car's day by pickup place and month: the price tables' for its airport (else its country's), else
        # the profile's rental_car_per_day. By week (its middle day) for the greedy scoring.
        self.rental_by_month = numpy.full((self.number_of_hubs + 1, 12), self.rental_per_day)
        if self.prices is not None:
            for number, hub in enumerate(self.hubs):
                country = hub.region.split("-")[0] if hub.region else None
                for month in range(1, 13):
                    listed = self.prices.rental(hub.airport, month, country)
                    if listed is not None:
                        self.rental_by_month[number, month - 1] = listed * scale * factor["rental"]
        january_1 = datetime.date(year, 1, 1).toordinal()
        month_of_week = [
            datetime.date.fromordinal(january_1 + 7 * week + 3).month - 1 for week in range(NUMBER_OF_WEEKS)
        ]
        self.rental_by_week = self.rental_by_month[:, month_of_week]
        self.night_extra_by_week = self.night_extra_by_month[:, month_of_week]
        # The money of each hub's outings: as the packages saved it (the all-in cost per km), or with price tables
        # and a car, each outing's fixed cost plus the gas of its km at the hub's price, as hub_local_profile does.
        self.package_money, self.corridor_money = [], []
        for number, packages in enumerate(model.packages):
            if packages is None:
                self.package_money.append(None)
                self.corridor_money.append(None)
            elif self.prices is None or profile.local_mode != "car":
                self.package_money.append(packages.money if factor["gas"] == 1.0 else packages.money * factor["gas"])
                self.corridor_money.append(
                    packages.corridor_money if factor["gas"] == 1.0 else packages.corridor_money * factor["gas"]
                )
            else:
                per_km = local_car_dollars_per_km(self.prices, self.hubs[number].region, profile.vehicle_mpg)
                fixed = TRAVEL_MODES["car"]["fixed_cost_per_trip"]
                outings = numpy.cumsum(packages.trip_of_day >= 0, axis=2)
                self.package_money.append((outings * fixed + per_km * packages.km) * factor["gas"])
                self.corridor_money.append(
                    numpy.where(packages.corridor_trip >= 0, fixed + per_km * packages.corridor_km, 0.0) * factor["gas"]
                )
        self.incidence = self.legs.corridor_incidence()
        if model.settings != package_settings(profile):
            raise ValueError(
                "the model was loaded for other day settings than this profile's; load it with "
                "ContinentalModel(folder, profile)"
            )

    def plan_season(self, state, fixed=None, alert_forecasts=None, warm_start=None):
        """The plan for the rest of the year, as (plan, route).

        From scratch it is the best of several starts, each run through the three passes: greedy by gain and, with
        limits, by gain per dollar (Sec. 4.1), then the further starts. With best_of > 1, the best of that many
        seeded searches.

        Args:
            fixed: {week: Stay} the plan must keep (a chase to judge, the stay the birder is on).
            warm_start: last week's plan. Its stays from this week on are the only start, filled in greedily and
                improved with fewer sweeps; the plan changes little from week to week.
        """
        best_of = int(getattr(self, "best_of", 1) or 1)
        if best_of <= 1 or warm_start is not None:
            return self._plan_season_once(state, fixed, alert_forecasts, warm_start)
        own_seed, best = self.search_seed, None
        try:
            for seed in range(best_of):
                self.search_seed = seed
                found = self._plan_season_once(state, fixed, alert_forecasts, warm_start)
                if best is None or (
                    found[1].feasible and (not best[1].feasible or found[1].objective > best[1].objective + TINY)
                ):
                    best = found
        finally:
            self.search_seed = own_seed
        return best

    def _plan_season_once(self, state, fixed=None, alert_forecasts=None, warm_start=None):
        if alert_forecasts is None:
            alert_forecasts = self.alert_forecasts(state)
        fixed = dict(fixed or {})
        best = None
        starts = []
        if warm_start is not None:
            kept = {
                week: stay
                for week, stay in warm_start.items()
                if week >= state.week and week not in fixed and not (week == state.week and state.week_used)
            }
            kept.update(fixed)
            if self.evaluate(kept, state, alert_forecasts).feasible:
                starts.append((False, kept, max(1, self.ascent_sweeps // ASCENT_SWEEPS)))
        if not starts:
            rankings = [False, True] if (self.has_money_limit or self.has_days_limit) else [False]
            starts = [(per_cost, fixed, self.ascent_sweeps) for per_cost in rankings]
        built = []
        for per_cost, start, sweeps in starts:
            plan = self.greedy_plan(state, per_cost, alert_forecasts, plan=start, fixed_weeks=set(fixed))
            plan, route = self.improve_plan(state, plan, alert_forecasts, fixed_weeks=set(fixed), sweeps=sweeps)
            plan, route = self.merge_trips(state, plan, route, alert_forecasts, fixed_weeks=set(fixed))
            built.append((plan, route, sweeps))
            if route.feasible and (best is None or route.objective > best[1].objective):
                best = (plan, route)
        # With limits in max_species mode, improve each plan again, first as if a day cost SEARCH_DAY_PRICE (freeing
        # money from days worth little), then by the profile's own objective. Kept only if better.
        if (
            self.profile.min_new_species_per_day < SEARCH_DAY_PRICE
            and (self.has_money_limit or self.has_days_limit)
            and warm_start is None
        ):
            for plan, route, sweeps in built:
                if not route.feasible:
                    continue
                plan, route = self.improve_plan(
                    state, plan, alert_forecasts, fixed_weeks=set(fixed), sweeps=sweeps, day_price=SEARCH_DAY_PRICE
                )
                plan, route = self.improve_plan(state, plan, alert_forecasts, fixed_weeks=set(fixed), sweeps=sweeps)
                if route.feasible and route.objective > best[1].objective:
                    best = (plan, route)
        # A plan from scratch spends the money left.
        if best is not None and warm_start is None:
            best = self.refill(state, best, alert_forecasts, set(fixed))
        # With limits it also tries more starts, since the passes only improve the plan they start from. Each is kept
        # only if better. A warm start does not need them, and the greedy-this-week baseline is one greedy step.
        if (
            best is not None
            and warm_start is None
            and (self.has_money_limit or self.has_days_limit)
            and not self.only_this_week
        ):
            for ranking in EXTRA_RANKINGS:
                found = self._plan_from_scratch(state, ranking, fixed, alert_forecasts)
                if found is not None and found[1].objective > best[1].objective + TINY:
                    best = found
            found = self.make_room(state, best[0], best[1], alert_forecasts, set(fixed))
            if found[1].objective > best[1].objective + TINY:
                best = found
        if best is None:
            # Nothing feasible with the fixed stays: no plan at all if that is feasible, else the fixed plan with
            # route.feasible False, for the screens to say why.
            for plan in [{}, dict(fixed)]:
                route = self.evaluate(plan, state, alert_forecasts)
                if route.feasible or plan == dict(fixed):
                    return plan, route
        return best

    def _plan_from_scratch(self, state, ranking, fixed, alert_forecasts):
        """One further start: plan_season's passes with greedy by this ranking. (plan, route), or None if infeasible."""
        plan = self.greedy_plan(state, ranking, alert_forecasts, plan=fixed, fixed_weeks=set(fixed))
        plan, route = self.improve_plan(state, plan, alert_forecasts, fixed_weeks=set(fixed), sweeps=self.ascent_sweeps)
        plan, route = self.merge_trips(state, plan, route, alert_forecasts, fixed_weeks=set(fixed))
        if not route.feasible:
            return None
        best = (plan, route)
        if self.profile.min_new_species_per_day < SEARCH_DAY_PRICE:
            plan, route = self.improve_plan(
                state,
                plan,
                alert_forecasts,
                fixed_weeks=set(fixed),
                sweeps=self.ascent_sweeps,
                day_price=SEARCH_DAY_PRICE,
            )
            plan, route = self.improve_plan(
                state, plan, alert_forecasts, fixed_weeks=set(fixed), sweeps=self.ascent_sweeps
            )
            if route.feasible and route.objective > best[1].objective:
                best = (plan, route)
        return self.refill(state, best, alert_forecasts, set(fixed))


def state_on_january_1(problem):
    """The state on January 1: week 0 at home, the whole budget and days, nothing seen."""
    profile = problem.profile
    budget = profile.annual_budget_dollars if profile.has_money_limit() else math.inf
    days = profile.max_days_away if profile.max_days_away is not None else math.inf
    return ContinentalState(0, budget, days, problem.home, numpy.zeros(problem.number_of_species, dtype=bool))
