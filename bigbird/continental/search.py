"""How a continental plan is found: the three passes of report Sec. 4.1, as part of `ContinentalProblem`.

Greedy insertion scores every (hub, week, days) at once by its approximate marginal gain (Eq. 4) and cost, then checks
the best with the exact evaluation (evaluation.py). Local changes (`improve_plan`) and merging trips (`merge_trips`)
follow, and a plan from scratch ends with `refill` and, with limits, `make_room`. `plan_season` in planner.py runs them.
"""

import copy
import math

import numpy

from bigbird.continental.evaluation import DAY_TIEBREAK
from bigbird.continental.hubs import RENTAL, SHORT_LEG_HOURS
from bigbird.continental.model import MOST_DAYS_A_WEEK
from bigbird.continental.plans import TINY, CarState, Stay, week_stays, week_value
from bigbird.inputs import NUMBER_OF_WEEKS

ASCENT_SWEEPS = 2  # local-change passes over the weeks (speed vs. quality; a design choice)
ASCENT_HUBS_TRIED = 6  # hubs tried per week in a pass, the best by the approximate score
SHORT_PACKAGE = "short"  # the package whose days leave room for a short drive (model.py PACKAGE_WEIGHTINGS)
MERGE_WEEKS = 3  # a stay may join the trip of a week this many weeks before or after its own (a design choice)
MERGES_TRIED = 4  # merges refilled and judged each round, the ones losing the fewest birds (speed vs. quality)
MERGE_ROUNDS = 3  # rounds of merging while one is kept
MERGE_MIN_SAVING = 1.0  # dollars a merge must save to be tried
REFILL_ROUNDS = 3  # closing passes that spend what a plan from scratch left unspent; each stops when it gains nothing
# make_room: stays worth more than the plan can afford, tried in a plan from scratch.
MAKE_ROOM_CANDIDATES = 6  # the highest-gain stays that fit the calendar but not the limits
MAKE_ROOM_TESTED = 200  # stays looked at to find them, best first
MAKE_ROOM_MOST_DROPPED = 8  # stays dropped at most to make room for one
MAKE_ROOM_IMPROVED = 2  # of those made to fit, the best this many are improved (local changes, merging, refill)
# A seeded search multiplies greedy insertion's scores by exp(SEED_JITTER x z), z a standard normal per
# (week, hub, days) from the problem's search_seed, so it takes near-equal candidates in another order (as in
# GRASP). Plan values are never jittered.
SEED_JITTER = 0.02


class PlanSearch:
    """The plan search, mixed into ContinentalProblem."""

    def stay_gains(self, state, missing):
        """The gain of a stay at every (hub, week, days), given the chance each species is still missing (Eq. 4).

        Returns:
            (gain [hub, week offset, day], best package, its outing money, corridor gain [hub, week offset]).
        """
        weeks = NUMBER_OF_WEEKS - state.week
        gain = numpy.full((self.number_of_hubs, weeks, MOST_DAYS_A_WEEK), -numpy.inf)
        best = numpy.zeros((self.number_of_hubs, weeks, MOST_DAYS_A_WEEK), dtype=int)
        money = numpy.zeros((self.number_of_hubs, weeks, MOST_DAYS_A_WEEK))
        corridor = numpy.zeros((self.number_of_hubs, weeks))
        for hub in range(self.number_of_hubs):
            packages = self.model.packages[hub]
            if packages is None:
                continue
            here = missing[packages.species_index].astype(numpy.float32)
            if self.corridor_allowed[hub]:
                corridor[hub] = packages.corridor[state.week :] @ here
            if not self.hubs_allowed[hub]:
                continue
            all_gains = packages.cumulative[state.week :] @ here  # [week, package, day]
            all_gains[packages.idle[state.week :]] = -numpy.inf  # a stay longer than its outings: not a candidate
            short = self.short_package(hub)
            if short is not None:
                all_gains[:, short, :] = -numpy.inf  # chosen only for a short drive (short_gains)
            if self.location_of_hub[hub] == self.home:  # a week at home: at most home_outings_limit outings
                all_gains[:, :, self.home_outings_limit :] = -numpy.inf
                all_gains[0, :, self.home_days_left(state, state.week) :] = -numpy.inf  # this week: what is left of it
            best[hub] = numpy.argmax(all_gains, axis=1)
            gain[hub] = numpy.take_along_axis(all_gains, best[hub][:, None, :], axis=1)[:, 0, :]
            money[hub] = numpy.take_along_axis(self.package_money[hub][state.week :], best[hub][:, None, :], axis=1)[
                :, 0, :
            ]
        return gain, best, money, corridor

    def short_package(self, hub):
        """The number of a hub's short package, or None."""
        packages = self.model.packages[hub]
        weightings = getattr(packages, "weightings", None) or []
        return weightings.index(SHORT_PACKAGE) if packages is not None and SHORT_PACKAGE in weightings else None

    def short_helps(self, hub):
        """Whether the short package can help at a hub: only where a leg to or from it is within SHORT_LEG_HOURS."""
        if getattr(self, "_short_helps", None) is None:
            hours = self.legs.hours
            near = (hours <= SHORT_LEG_HOURS) & ~numpy.eye(len(hours), dtype=bool)
            self._short_helps = [
                self.short_package(h) is not None
                and bool(near[self.location_of_hub[h]].any() or near[:, self.location_of_hub[h]].any())
                for h in range(self.number_of_hubs)
            ]
        return self._short_helps[hub]

    def short_gains(self, state, missing):
        """The short package's gain at every [hub, week offset, day], -inf where there is none."""
        gain = numpy.full((self.number_of_hubs, NUMBER_OF_WEEKS - state.week, MOST_DAYS_A_WEEK), -numpy.inf)
        for hub in range(self.number_of_hubs):
            short = self.short_package(hub)
            if short is None or not self.hubs_allowed[hub] or not self.short_helps(hub):
                continue
            packages = self.model.packages[hub]
            here = missing[packages.species_index].astype(numpy.float32)
            gain[hub] = packages.cumulative[state.week :, short] @ here
            gain[hub][packages.idle[state.week :, short]] = -numpy.inf
            if self.location_of_hub[hub] == self.home:
                gain[hub][:, self.home_outings_limit :] = -numpy.inf
                gain[hub][0, self.home_days_left(state, state.week) :] = -numpy.inf
        return gain

    def home_days_left(self, state, week):
        """The days at home a week may still have: home_outings_limit less those this week already had."""
        used = getattr(state, "home_days_this_week", 0) if week == state.week else 0
        return max(self.home_outings_limit - used, 0)

    def greedy_plan(self, state, per_cost, alert_forecasts, plan=None, fixed_weeks=(), day_price=None):
        """Greedy insertion, the first pass of Sec. 4.1.

        Candidates are scored approximately for every hub at once: the legs to it from the stay before and on to the
        stay after (fares, travel days and corridor birds, in place of the leg between those two stays), its days on
        the calendar, and its lodging, food, rental car and outings. The best is then checked by the exact evaluation;
        one that fails is banned and the next best taken.

        Args:
            per_cost: True to rank by gain per unit of cost (money / money left + nights / nights left), a number a in
                (0, 1) to rank by gain / cost^a, False to rank by gain alone.
            plan: a plan to start from (default empty).
            fixed_weeks: weeks whose stays may not change.
            day_price: the price of a day while building (default the profile's); a search heuristic only.
        """
        day_price = self.profile.min_new_species_per_day if day_price is None else day_price
        plan = dict(plan or {})
        weeks = range(state.week, state.week + 1) if self.only_this_week else range(state.week, NUMBER_OF_WEEKS)
        # A ban changes neither the plan nor any other candidate's score, so the scores are worked out once per plan
        # and the bans applied to a working copy by week. Re-applying every ban each time would grow with the square
        # of the candidates rejected.
        scored_plan, working = None, None
        banned_by_week = {}
        counts = self.search_counts
        while True:
            if scored_plan != plan:
                working = {}
                for week, offset, score, best_package in self._greedy_scores(
                    state, per_cost, alert_forecasts, plan, fixed_weeks, day_price, weeks
                ):
                    score = score.copy()
                    for hub, days in banned_by_week.get(week, ()):
                        score[hub, days - 1] = -numpy.inf
                    working[week] = (offset, score, best_package)
                scored_plan = dict(plan)
                counts["greedy_plans_scored"] = counts.get("greedy_plans_scored", 0) + 1
            best = None
            for week, (offset, score, best_package) in working.items():
                if not numpy.isfinite(score).any():
                    continue
                flat = int(numpy.argmax(score))
                hub, day_index = divmod(flat, MOST_DAYS_A_WEEK)
                if best is None or score[hub, day_index] > best[0] + TINY:
                    best = (score[hub, day_index], week, hub, day_index + 1, int(best_package[hub, offset, day_index]))
            if best is None:
                return plan
            score, week, hub, days, package = best
            before_value = plan.get(week)
            earlier = week_stays(before_value) if before_value is not None else ()
            plan[week] = week_value(earlier + (Stay(hub, days, package),))
            feasible = self.evaluate(plan, state, alert_forecasts).feasible
            short = self.short_package(hub)
            if not feasible and short is not None and short != package and self.short_helps(hub):
                # With days short enough for the drive beside them, the legs may need no day of their own.
                plan[week] = week_value(earlier + (Stay(hub, days, short),))
                feasible = self.evaluate(plan, state, alert_forecasts).feasible
            counts["greedy_candidates_tried"] = counts.get("greedy_candidates_tried", 0) + 1
            if not feasible:
                counts["greedy_candidates_rejected"] = counts.get("greedy_candidates_rejected", 0) + 1
                if before_value is None:
                    del plan[week]
                else:
                    plan[week] = before_value
                banned_by_week.setdefault(week, []).append((hub, days))
                if week in working:
                    working[week][1][hub, days - 1] = -numpy.inf

    def _greedy_scores(self, state, per_cost, alert_forecasts, plan, fixed_weeks, day_price, weeks):
        """Every week's candidate scores for greedy_plan, before bans.

        Returns:
            [(week, offset, score [hub, days] with -inf where not usable, best_package)].
        """
        legs = self.legs
        hubs = numpy.arange(self.number_of_hubs)
        here = self.location_of_hub
        away = here != self.home
        days_range = numpy.arange(1, MOST_DAYS_A_WEEK + 1)
        out = []
        route = self.evaluate(plan, state, alert_forecasts)
        dates, week_of, kinds, first, last = self.calendar(state)
        gain, best_package, package_money, corridor = self.stay_gains(state, route.missing)
        money_left = state.budget_remaining - route.money
        nights_left = state.days_away_left - route.days_away
        stays = route.stays
        for week in weeks:
            if week in fixed_weeks or first[week] < 0:
                continue
            # In a week with stays already, a candidate is one more after its last.
            chain = week_stays(plan[week]) if week in plan else ()
            offset = week - state.week
            before = [s for s in stays if s["week"] < week or (chain and s["week"] == week)]
            after = [s for s in stays if s["week"] > week]
            previous = before[-1]["location"] if before else state.location
            start = before[-1]["end"] if before else 0
            following = after[0]["location"] if after else self.home
            limit = after[0]["start"] if after else len(dates)
            # The car at the previous stay (approximate): where the own car was and whether they rented there.
            if before:
                previous_car_at, previous_renting = before[-1]["car_at"], before[-1]["car"] == RENTAL
            else:
                cars = CarState.of(self, state)
                previous_car_at, previous_renting = cars.car_at, cars.rental_since is not None
            # The legs in: travel days, the first date the stay can take, and how many days fit.
            length_in = numpy.where(here == previous, 0, legs.days[previous, here])
            position = numpy.maximum(start + length_in, first[week])
            fits = numpy.clip(last[week] - position + 1, 0, MOST_DAYS_A_WEEK)
            length_out = numpy.where(here == following, 0, legs.days[here, following])
            if after:
                fits = numpy.minimum(fits, numpy.clip(limit - length_out - position, 0, MOST_DAYS_A_WEEK))
            fits = numpy.where(numpy.isfinite(fits), fits, 0)
            # money: the new legs' fares instead of the old one, nights away, rental, outings, access
            old_fare = 0.0 if previous == following else float(legs.money[previous, following])
            old_length = 0.0 if previous == following else float(legs.days[previous, following])
            fare = (
                numpy.where(here == previous, 0, legs.money[previous, here])
                + numpy.where(here == following, 0, legs.money[here, following])
                - old_fare
            )
            # renting at the candidate: reached by plane, or the rental goes on, unless the own car is there
            renting = away & (here != previous_car_at) & ((legs.mode[previous, here] == self.plane) | previous_renting)
            nights = (days_range[None, :] + length_in[:, None] + length_out[:, None]) * away[:, None]
            money = (
                fare[:, None]
                + self.away_per_night * nights
                + package_money[:, offset, :]
                + numpy.where((here != previous)[:, None] & away[:, None], self.access_costs[:, None], 0)
                + days_range[None, :] * (self.night_extra_by_week[:, week] * away)[:, None]
            )
            if self.profile.local_mode == "car":
                money = money + self.rental_by_week[here, week][:, None] * nights * renting[:, None]
            # birds: the stay, the corridors of the new legs instead of the old one's, the alerted birds
            extra = (
                self.incidence[previous, here] @ corridor[:, offset]
                + self.incidence[here, following] @ corridor[:, offset]
                - self.incidence[previous, following] @ corridor[:, offset]
            )
            if route.alerts_in_plan is not None:
                extra = extra + route.alerts_in_plan.gains_this_week(offset, self.number_of_hubs)
            value = gain[:, offset, :] + extra[:, None]
            usable = (
                (
                    self.hubs_allowed
                    & legs.reachable[previous, here]
                    & legs.reachable[here, following]
                    & ~numpy.isin(hubs, [stay.hub for stay in chain])
                )[:, None]
                & (days_range[None, :] <= fits[:, None])
                & (value > TINY)
                & (
                    value
                    >= (day_price + DAY_TIEBREAK)
                    * (days_range[None, :] + length_in[:, None] + length_out[:, None] - old_length)
                    - TINY
                )
            )
            if self.has_money_limit:
                usable = usable & (money <= money_left + 1e-6)
            if self.has_days_limit:
                usable = usable & (nights <= nights_left + 1e-6)
            # The trip limits. evaluate checks them exactly; these only spare greedy the candidates sure to fail. A
            # stay from home straight back home is a new trip, so none once max_trips are used. A trip lasts at least
            # its stay, and a new trip also its legs less a day each way (a leg may share a day), within max_trip_days.
            alone = away & (previous == self.home) & (following == self.home)
            if self.profile.max_trips is not None and len(route.trips) + state.trips_taken >= self.profile.max_trips:
                usable = usable & ~alone[:, None]
            if self.profile.max_trip_days is not None:
                legs_days = numpy.where(alone, numpy.maximum(length_in - 1, 0) + numpy.maximum(length_out - 1, 0), 0)
                shortest = days_range[None, :] + legs_days[:, None]
                usable = usable & ~(away[:, None] & (shortest > self.profile.max_trip_days))
            if not usable.any():
                continue
            if per_cost:
                cost = numpy.zeros_like(value)
                if self.has_money_limit:
                    cost = cost + numpy.maximum(money, 0.0) / max(state.budget_remaining, 1.0)
                if self.has_days_limit:
                    cost = cost + numpy.maximum(nights, 0.0) / max(state.days_away_left, 1.0)
                score = numpy.where(usable, value, 0.0) / numpy.maximum(cost, 1e-4)
                if per_cost is not True:
                    # gain / cost^a for 0 < a < 1, between gain (a = 0) and gain per dollar (a = 1)
                    score = numpy.where(usable, value, 0.0) / numpy.maximum(cost, 1e-4) ** float(per_cost)
            else:
                score = value
            if getattr(self, "search_seed", None) is not None:
                jitter = numpy.random.default_rng([int(self.search_seed), 977, week]).standard_normal(score.shape)
                score = score * numpy.exp(SEED_JITTER * jitter)
            score = numpy.where(usable, score, -numpy.inf)
            out.append((week, offset, score, best_package))
        return out

    def improve_plan(self, state, plan, alert_forecasts, fixed_weeks=(), sweeps=ASCENT_SWEEPS, day_price=None):
        """Local changes, the second pass of Sec. 4.1: coordinate ascent over the weeks.

        For each week it tries dropping the last stay, changing its days, moving it to one of the best few hubs, and
        adding one more hub after it, each valued exactly, and keeps any change that raises the objective.

        Args:
            day_price: judge changes as if each day cost this (default the profile's own objective).

        Returns:
            (plan, its route).
        """
        extra = 0.0 if day_price is None else day_price - self.profile.min_new_species_per_day

        def judged(route):
            return route.objective - extra * route.days_used

        plan = dict(plan)
        route = self.evaluate(plan, state, alert_forecasts)
        # Latest week first, so when two stays do the same job the later one is dropped. Swept from this week on, the
        # plan would drop this week's stay every week and never act, since receding horizon takes only this week's.
        weeks = [state.week] if self.only_this_week else range(NUMBER_OF_WEEKS - 1, state.week - 1, -1)
        for _sweep in range(sweeps):
            improved = False
            for week in weeks:
                if week in fixed_weeks or self.available_days[week] < 1:
                    continue
                offset = week - state.week
                chain = week_stays(plan[week]) if week in plan else ()
                # The week's last stay: none, or another hub or number of days instead.
                kept = chain[:-1]
                trial_plan = dict(plan)
                if kept:
                    trial_plan[week] = week_value(kept)
                else:
                    trial_plan.pop(week, None)
                without = self.evaluate(trial_plan, state, alert_forecasts)
                gain, best_package, package_money, corridor = self.stay_gains(state, without.missing)
                values = [kept] if chain else []
                hubs_ranked = list(numpy.argsort(-numpy.max(gain[:, offset, :], axis=1))[:ASCENT_HUBS_TRIED])
                if chain and chain[-1].hub not in hubs_ranked:
                    hubs_ranked.append(chain[-1].hub)
                short_gain = (
                    self.short_gains(state, without.missing) if any(map(self.short_helps, hubs_ranked)) else None
                )
                for hub in hubs_ranked:
                    if any(stay.hub == hub for stay in kept):
                        continue
                    short = self.short_package(hub)
                    for days in range(1, MOST_DAYS_A_WEEK + 1):
                        if numpy.isfinite(gain[hub, offset, days - 1]) and gain[hub, offset, days - 1] > TINY:
                            values.append(kept + (Stay(hub, days, int(best_package[hub, offset, days - 1])),))
                        if (
                            short_gain is not None
                            and short is not None
                            and numpy.isfinite(short_gain[hub, offset, days - 1])
                            and short_gain[hub, offset, days - 1] > TINY
                        ):
                            values.append(kept + (Stay(hub, days, short),))  # a short drive may then share the day
                # One more stay after it in the same week.
                if chain:
                    gain, best_package, package_money, corridor = self.stay_gains(state, route.missing)
                    ranked = numpy.argsort(-numpy.max(gain[:, offset, :], axis=1))[:ASCENT_HUBS_TRIED]
                    short_gain = self.short_gains(state, route.missing) if any(map(self.short_helps, ranked)) else None
                    for hub in ranked:
                        if any(stay.hub == hub for stay in chain):
                            continue
                        short = self.short_package(hub)
                        for days in range(1, MOST_DAYS_A_WEEK + 1):
                            if numpy.isfinite(gain[hub, offset, days - 1]) and gain[hub, offset, days - 1] > TINY:
                                values.append(chain + (Stay(hub, days, int(best_package[hub, offset, days - 1])),))
                            if (
                                short_gain is not None
                                and short is not None
                                and numpy.isfinite(short_gain[hub, offset, days - 1])
                                and short_gain[hub, offset, days - 1] > TINY
                            ):
                                values.append(chain + (Stay(hub, days, short),))
                for value in values:
                    if value == chain:
                        continue
                    trial = dict(plan)
                    if value:
                        trial[week] = week_value(value)
                    else:
                        trial.pop(week, None)
                    trial_route = self.evaluate(trial, state, alert_forecasts)
                    if trial_route.feasible and judged(trial_route) > judged(route) + 1e-7:
                        plan, route = trial, trial_route
                        improved = True
            if not improved:
                break
        return plan, route

    def merge_trips(self, state, plan, route, alert_forecasts, fixed_weeks=()):
        """Merging trips, the third pass of Sec. 4.1.

        A stay moved into a nearby week's trip finds about the same birds on one trip instead of two, for less; greedy
        insertion then spends what that saves. Kept only if the plan is worth more.

        Returns:
            (plan, its route), no worse than the plan given.
        """
        if not self.has_money_limit or not route.feasible:
            return plan, route
        for _round in range(MERGE_ROUNDS):
            candidates = []
            for week in sorted(plan):
                if week in fixed_weeks or week < state.week:
                    continue
                stays = week_stays(plan[week])
                for number, stay in enumerate(stays):
                    rest = stays[:number] + stays[number + 1 :]
                    for target in range(
                        max(state.week, week - MERGE_WEEKS), min(NUMBER_OF_WEEKS, week + MERGE_WEEKS + 1)
                    ):
                        if target == week or target not in plan or target in fixed_weeks:
                            continue
                        chain = week_stays(plan[target])
                        if any(other.hub == stay.hub for other in chain):
                            continue
                        trial = dict(plan)
                        if rest:
                            trial[week] = week_value(rest)
                        else:
                            del trial[week]
                        trial[target] = week_value(chain + (stay,))
                        merged = self.evaluate(trial, state, alert_forecasts)
                        if merged.feasible and route.money - merged.money >= MERGE_MIN_SAVING:
                            candidates.append((route.objective - merged.objective, merged.money, trial))
            candidates.sort(key=lambda candidate: (candidate[0], candidate[1]))
            kept = False
            for _loss, _money, trial in candidates[:MERGES_TRIED]:
                refilled = self.greedy_plan(state, False, alert_forecasts, plan=trial, fixed_weeks=fixed_weeks)
                refilled_route = self.evaluate(refilled, state, alert_forecasts)
                if refilled_route.feasible and refilled_route.objective > route.objective + 1e-7:
                    plan, route = self.improve_plan(state, refilled, alert_forecasts, fixed_weeks=fixed_weeks, sweeps=1)
                    kept = True
                    break
            if not kept:
                break
        return plan, route

    def refill(self, state, best, alert_forecasts, fixed_weeks=()):
        """Spend what a plan left: greedy by gain, one sweep of local changes and merging, repeated while it gains.

        A plan built by gain per dollar can stop with money left, and local changes only reshape the stays it has.
        """
        for _ in range(REFILL_ROUNDS):
            plan = self.greedy_plan(state, False, alert_forecasts, plan=best[0], fixed_weeks=set(fixed_weeks))
            plan, route = self.improve_plan(state, plan, alert_forecasts, fixed_weeks=set(fixed_weeks), sweeps=1)
            plan, route = self.merge_trips(state, plan, route, alert_forecasts, fixed_weeks=set(fixed_weeks))
            if not (route.feasible and route.objective > best[1].objective + TINY):
                break
            best = (plan, route)
        return best

    def make_room(self, state, plan, route, alert_forecasts, fixed_weeks=()):
        """Make room for a stay the plan cannot afford.

        Every other pass keeps the plan within its limits, so a stay dearer than the money left is never tried, even
        when it is worth giving up several cheaper stays. This tries the MAKE_ROOM_CANDIDATES highest-gain stays that
        fit the calendar, drops the weeks that lose the fewest birds per unit saved until the plan fits, and improves
        the best MAKE_ROOM_IMPROVED of those.

        Returns:
            (plan, route), the plan given if nothing beats it.
        """
        if not (self.has_money_limit or self.has_days_limit) or not route.feasible:
            return plan, route
        fixed_weeks = set(fixed_weeks)
        gain, best_package, _, _ = self.stay_gains(state, route.missing)
        _, _, _, first, last = self.calendar(state)
        span = numpy.where(first[state.week :] >= 0, last[state.week :] - first[state.week :] + 1, 0)
        days = numpy.arange(1, gain.shape[2] + 1)
        usable = numpy.isfinite(gain) & (days[None, None, :] <= span[None, :, None]) & self.hubs_allowed[:, None, None]
        for week in fixed_weeks:
            if state.week <= week < NUMBER_OF_WEEKS:
                usable[:, week - state.week, :] = False
        for week, value in plan.items():
            for stay in week_stays(value):
                usable[stay.hub, week - state.week, :] = False
        unlimited = copy.copy(state)
        unlimited.budget_remaining, unlimited.days_away_left = math.inf, math.inf
        order = numpy.argsort(-numpy.where(usable, gain, -numpy.inf), axis=None, kind="stable")
        candidates, tried = [], set()
        for index in order[:MAKE_ROOM_TESTED]:
            hub, offset, day = (int(x) for x in numpy.unravel_index(index, gain.shape))
            if not usable[hub, offset, day]:
                break
            if (hub, offset) in tried:
                continue
            trial = dict(plan)
            trial[state.week + offset] = week_value((Stay(hub, day + 1, int(best_package[hub, offset, day])),))
            if self.evaluate(trial, unlimited, alert_forecasts).feasible:
                tried.add((hub, offset))
                candidates.append((state.week + offset, trial))
                if len(candidates) >= MAKE_ROOM_CANDIDATES:
                    break
        made = []
        for number, (week, trial) in enumerate(candidates):
            fitted = self._drop_until_feasible(state, trial, week, alert_forecasts, fixed_weeks)
            if fitted is not None:
                made.append((-fitted[1].objective, number, fitted))
        best = (plan, route)
        for _, _, (trial, trial_route) in sorted(made, key=lambda m: m[:2])[:MAKE_ROOM_IMPROVED]:
            trial, trial_route = self.improve_plan(state, trial, alert_forecasts, fixed_weeks=fixed_weeks, sweeps=1)
            trial, trial_route = self.merge_trips(state, trial, trial_route, alert_forecasts, fixed_weeks=fixed_weeks)
            trial, trial_route = self.refill(state, (trial, trial_route), alert_forecasts, fixed_weeks)
            if trial_route.feasible and trial_route.objective > best[1].objective + TINY:
                best = (trial, trial_route)
        return best

    def _drop_until_feasible(self, state, plan, week, alert_forecasts, fixed_weeks):
        """Clear the weeks that lose the fewest birds per unit saved until the plan is feasible.

        The unit saved is greedy's per-cost measure. A whole week is cleared, not one stay, since a home day saves
        little money. None after MAKE_ROOM_MOST_DROPPED weeks.
        """
        route = self.evaluate(plan, state, alert_forecasts)
        for _ in range(MAKE_ROOM_MOST_DROPPED):
            if route.feasible:
                return plan, route
            options = []
            for other in sorted(plan):
                if other == week or other in fixed_weeks:
                    continue
                trial = dict(plan)
                del trial[other]
                trial_route = self.evaluate(trial, state, alert_forecasts)
                saved = 0.0
                if self.has_money_limit:
                    saved += (route.money - trial_route.money) / max(state.budget_remaining, 1.0)
                if self.has_days_limit:
                    saved += (route.days_away - trial_route.days_away) / max(state.days_away_left, 1.0)
                if saved > 0:
                    options.append(((route.objective - trial_route.objective) / saved, other, trial, trial_route))
            if not options:
                return None
            _, _, plan, route = min(options, key=lambda option: option[:2])
        return (plan, route) if route.feasible else None
