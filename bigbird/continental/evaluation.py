"""A continental plan's exact value and cost, as part of `ContinentalProblem` (report Sec. 2.1 and 3.2).

It lays the days that may be used out as a calendar, places the legs between stays on it, pays for lodging, food,
rental cars and outings, checks the limits, and computes the expected new species by Eq. 2, with the alerted birds
(`AlertsInPlan` of `bigbird/planner.py`). The search (search.py) proposes plans and this judges each one.
"""

import bisect
import datetime

import numpy

from bigbird.alerts import AlertForecast
from bigbird.continental.hubs import OWN_CAR
from bigbird.continental.model import MOST_DAYS_A_WEEK
from bigbird.continental.plans import COST_CATEGORIES, CarState, Route, week_stays
from bigbird.continental.profile import AWAY, BIRD, HOME, STAY
from bigbird.inputs import NUMBER_OF_WEEKS
from bigbird.planner import AlertsInPlan

EARLIER_PREFERENCE = 1e-6  # per stay and week of delay: breaks exact ties toward acting now
DAY_TIEBREAK = 1e-4  # per day used: among plans worth the same, the one using fewer days (no padded stays)


class PlanEvaluation:
    """The exact evaluation of a plan, mixed into ContinentalProblem. Dates are ordinals."""

    def stay_lodging_extra(self, hub, dates):
        """What the nights of a stay at a hub cost beyond the profile's lodging and food, each in its month."""
        return float(sum(self.night_extra_by_month[hub, datetime.date.fromordinal(date).month - 1] for date in dates))

    def rental_price(self, location, date):
        """A rental car's day picked up at a location on a date, price_scale included."""
        return float(self.rental_by_month[location, datetime.date.fromordinal(date).month - 1])

    def week_of_date(self, date):
        return min((date - datetime.date(self.year, 1, 1).toordinal()) // 7, NUMBER_OF_WEEKS - 1)

    def calendar(self, state):
        """The calendar from a state on: the BIRD and AWAY days that may be used (profile.py).

        A STAY day is not used, but a trip may go on over it; no trip may span a HOME day.

        Returns:
            (dates, week of each, kind of each, first and last BIRD position of each week or -1), where positions are
            indices into dates.
        """
        key = (state.week, state.first_day)
        if getattr(self, "_calendar_key", None) == key:
            return self._calendar
        self._calendar_key = key
        self._calendar = self._make_calendar(state)
        return self._calendar

    def _make_calendar(self, state):
        dates, weeks, kinds = [], [], []
        first = numpy.full(NUMBER_OF_WEEKS, -1)
        last = numpy.full(NUMBER_OF_WEEKS, -1)
        january_1 = datetime.date(self.year, 1, 1).toordinal()
        bird_in_week = numpy.zeros(NUMBER_OF_WEEKS, dtype=int)
        start = max(state.first_day or 0, january_1 + 7 * state.week)
        for date in range(start, self.last_day_of_year + 1):
            kind = self.day_kinds[date - january_1]
            if kind in (HOME, STAY):
                continue
            week = self.week_of_date(date)
            if kind == BIRD and bird_in_week[week] < MOST_DAYS_A_WEEK:
                bird_in_week[week] += 1
                if first[week] < 0:
                    first[week] = len(dates)
                last[week] = len(dates)
            elif kind == BIRD:
                kind = AWAY  # an 8th or 9th BIRD day of the last week: travel only (stays are at most 7 days)
            dates.append(date)
            weeks.append(week)
            kinds.append(kind)
        self._bird_positions = [[] for week in range(NUMBER_OF_WEEKS)]
        for position, kind in enumerate(kinds):
            if kind == BIRD:
                self._bird_positions[weeks[position]].append(position)
        return dates, weeks, kinds, first, last

    def home_day_between(self, a, b):
        """Whether there is a HOME day from date a to date b, both included."""
        january_1 = datetime.date(self.year, 1, 1).toordinal()
        a, b = max(a - january_1, 0), min(b - january_1, len(self.home_days_before) - 2)
        if b < a:
            return False
        return self.home_days_before[b + 1] - self.home_days_before[a] > 0

    def leg_length(self, a, b, before_hours=None, after_hours=None, choice=None):
        """The travel days of a leg.

        A leg of at most SHORT_LEG_HOURS takes 0 days if its hours fit beside the outing of the stay day before it
        (before_hours) or after it (after_hours), and 1 otherwise.

        Args:
            choice: the legs' choice of mode for the birder's car there (hubs.py LegChoice); default no car rule.
        """
        choice = self.legs if choice is None else choice
        if a == b:
            return 0
        days = choice.days[a, b]
        if not numpy.isfinite(days):
            return 0
        if days > 0:
            return int(days)
        hours = choice.hours[a, b]
        limit = self.profile.outing_hours_limit
        if (before_hours is not None and before_hours + hours <= limit + 1e-9) or (
            after_hours is not None and after_hours + hours <= limit + 1e-9
        ):
            return 0
        return 1

    def evaluate(self, plan, state, alert_forecasts=None, start_missing=None):
        """The exact route, cost and value (Eq. 2) of a plan on the calendar.

        Args:
            plan: {week: Stay or tuple of Stay} for weeks from state.week on.
            start_missing: the chance each species is still missing before the plan (default 1 for species not on
                the year list, 0 for those on it).

        Returns:
            A Route.
        """
        dates, week_of, kinds, first, last = self.calendar(state)
        route = Route()
        route.stays, route.legs, route.visits, route.reasons = [], [], [], []
        route.money = 0.0
        route.money_by_category = {category: 0.0 for category in COST_CATEGORIES}
        route.trips = []
        route.at_home = {category: 0.0 for category in COST_CATEGORIES}
        route.nights_away = 0
        route.days_used = 0.0
        legs = self.legs
        cursor = 0
        location = state.location
        away_since = state.away_since if location != self.home else None
        car = CarState.of(self, state)
        start_date = dates[0] if len(dates) > 0 else self.last_day_of_year
        last_stay_hours = None  # the outing hours of the last stay day just before the cursor
        trip = None  # the trip away being counted: {"weeks", "hubs", "money", "nights"}

        def new_trip():
            return {"weeks": [], "hubs": [], "money": {category: 0.0 for category in COST_CATEGORIES}, "nights": 0}

        if location != self.home:
            trip = new_trip()  # the birder is away already: the trip goes on

        # Money spent goes to the plan, its category, and the trip it is for (or the stays at home).
        def spend(category, dollars):
            route.money += dollars
            route.money_by_category[category] += dollars
            (trip["money"] if trip is not None else route.at_home)[category] += dollars

        def go(a, b, positions, at_date):
            nonlocal away_since, trip
            if a == self.home:
                trip = new_trip()
            choice = car.choice(a)
            fare = float(choice.money[a, b]) if choice.reachable[a, b] else 0.0
            leg = {
                "from": a,
                "to": b,
                "mode": choice.mode_name(a, b),
                "dates": [dates[i] for i in positions],
                "money": fare,
                "car": car.situation(a),
                "hours": float(choice.hours[a, b]) if choice.reachable[a, b] else 0.0,
            }
            route.legs.append(leg)
            spend("fares" if leg["mode"] == "plane" else "gas", fare)
            route.days_used += len(positions)
            if not choice.reachable[a, b]:
                route.reasons.append(("unreachable", None))
            hubs_that_day = legs.corridor_days(a, b, choice)
            leg["corridor"] = hubs_that_day
            for day, position in enumerate(positions):
                if (
                    day < len(hubs_that_day)
                    and hubs_that_day[day] >= 0
                    and self.model.packages[hubs_that_day[day]] is not None
                    and self.corridor_allowed[hubs_that_day[day]]
                ):
                    hub = hubs_that_day[day]
                    route.visits.append((week_of[position], "corridor", hub, 0, 1))
                    spend("gas", float(self.corridor_money[hub][week_of[position]]))
            departure = leg["dates"][0] if len(positions) > 0 else at_date
            arrival = leg["dates"][-1] if len(positions) > 0 else at_date
            leg["day"] = departure  # the date it is travelled (a leg of no day of its own shares this one)
            if a == self.home:
                away_since = departure
            car.leg(a, b, leg["mode"], departure, arrival)
            if b == self.home:
                close_trip(arrival)

        rental_counted = 0.0  # the rental money already spent (car.rental_money counts every rental)

        def close_trip(date, at_home=True):
            nonlocal away_since, trip, rental_counted
            if away_since is not None:
                nights = max(date - away_since, 0)
                route.nights_away += nights
                if trip is not None:
                    trip["nights"] += nights
                spend("lodging", self.away_per_night * nights)
                if self.home_day_between(away_since, date):
                    route.reasons.append(("away_on_a_home_day", None))
            if not car.close(date, at_home):
                route.reasons.append(("car_left_away", None))
            spend("rental", car.rental_money - rental_counted)  # every rental of the trip, those ended at a flight too
            rental_counted = car.rental_money
            if (
                trip is not None
                and self.profile.max_trip_days is not None
                and trip["nights"] + 1 > self.profile.max_trip_days + 1e-6
            ):
                route.reasons.append(("trip_too_long", None))  # home to home: its nights plus one (both end days count)
            # A trip that has ended at home and is shorter than min_trip_days is not one the birder would take. A trip
            # still going on Dec 31 is not judged.
            if (
                trip is not None
                and at_home
                and getattr(self.profile, "min_trip_days", None) is not None
                and trip["nights"] > 0
                and trip["nights"] + 1 < self.profile.min_trip_days - 1e-6
            ):
                route.reasons.append(("trip_too_short", None))
            away_since = None
            if trip is not None:
                route.trips.append(trip)
                trip = None

        # The travel days of a row of legs [(from, to, choice)]: the first may share the day before it, the last the
        # day after it (leg_length).
        def lengths_of(hops, before_hours, after_hours):
            return [
                self.leg_length(
                    a, b, before_hours if k == 0 else None, after_hours if k == len(hops) - 1 else None, choice
                )
                for k, (a, b, choice) in enumerate(hops)
            ]

        def reachable(hops):
            return all(choice.reachable[a, b] for a, b, choice in hops)

        def money_of(hops):
            return sum(float(choice.money[a, b]) for a, b, choice in hops)

        # Go along a row of legs from calendar position `position` on, each taking its travel days; a leg of no day
        # is dated at_date.
        def travel(hops, lengths, position, at_date):
            for (a, b, _choice), length in zip(hops, lengths):
                go(a, b, list(range(position, position + length)), at_date)
                position += length

        # The first n BIRD positions of a week at or after position p (fewer if the week has fewer).
        def bird_positions(week, p, n):
            positions = self._bird_positions[week]
            start = bisect.bisect_left(positions, p)
            return positions[start : start + n]

        for week, stay in [(planned, stay) for planned in sorted(plan) for stay in week_stays(plan[planned])]:
            if week < state.week:
                continue
            here = int(self.location_of_hub[stay.hub])
            packages = self.model.packages[stay.hub]
            if not self.hubs_allowed[stay.hub] or packages is None:
                route.reasons.append(("hub_not_allowed", week))
                continue
            if [other.hub for other in week_stays(plan[week])].count(stay.hub) > 1:
                route.reasons.append(("hub_twice_in_a_week", week))
            if first[week] < 0 or stay.days < 1 or stay.days > MOST_DAYS_A_WEEK:
                route.reasons.append(("not_available", week))
                continue
            if stay.days > packages.outings[week, stay.package]:
                route.reasons.append(("idle_days", week))  # a day with no outing is not a birding day
            if here == self.home and sum(
                other.days for other in week_stays(plan[week]) if self.location_of_hub[other.hub] == self.home
            ) > self.home_days_left(state, week):
                # home_outings_limit counts all home-area hubs together.
                route.reasons.append(("home_outings_over", week))
            first_hours = float(packages.hours[week, stay.package, 0])
            arrived = here != location
            before_hours = last_stay_hours if cursor > 0 else None
            if not arrived:
                stay_positions = bird_positions(week, cursor, stay.days)
            else:
                options = []
                # Direct: the legs just before the stay (to home, the way home by the own car).
                hops = car.way_home(location) if here == self.home else [(location, here, car.choice(location))]
                if reachable(hops):
                    lengths = lengths_of(hops, before_hours, first_hours)
                    stay_positions = bird_positions(week, cursor + sum(lengths), stay.days)
                    if stay_positions:
                        begin = stay_positions[0]
                        previous_end = dates[cursor - 1] if cursor > 0 else start_date
                        waiting = 0 if location == self.home else dates[begin] - previous_end
                        valid = location == self.home or not self.home_day_between(previous_end, dates[begin])
                        # The nights waiting at the place before leaving, from the last stay there (or the state's
                        # stayed_until) to the first travel day, at its own lodging beyond the profile's.
                        waiting_extra = 0.0
                        if location != self.home:
                            since = (
                                dates[cursor - 1]
                                if cursor > 0
                                else (state.stayed_until if state.stayed_until is not None else start_date)
                            )
                            leaving = dates[begin - sum(lengths)] if sum(lengths) > 0 else dates[begin]
                            waiting_extra = self.stay_lodging_extra(location, range(since + 1, leaving))
                        cost = (
                            money_of(hops)
                            + self.profile.value_of_a_day_dollars * sum(lengths)
                            + self.away_per_night * max(waiting - sum(lengths), 0)
                            + waiting_extra
                        )
                        options.append((cost, "direct", stay_positions, hops, lengths, valid, waiting_extra))
                        # Home at once: the way home right after the last stay, when it still arrives before this
                        # home stay's first day. Waiting at home costs nothing; waiting at the hub costs its nights.
                        if here == self.home and location != self.home and cursor > 0:
                            early = lengths_of(hops, before_hours, None)
                            if cursor + sum(early) <= begin:
                                arrival = dates[cursor + sum(early) - 1] if sum(early) > 0 else dates[cursor - 1]
                                cost_now = money_of(hops) + self.profile.value_of_a_day_dollars * sum(early)
                                options.append(
                                    (
                                        cost_now,
                                        "home_now",
                                        stay_positions,
                                        hops,
                                        early,
                                        not self.home_day_between(dates[cursor - 1], arrival),
                                        0.0,
                                    )
                                )
                # By home: the way home right after the last stay, then from home just before this one.
                if location != self.home and here != self.home:
                    hops_home = car.way_home(location)
                    hop_out = (self.home, here, legs.choices[OWN_CAR])  # from home: the own car is there
                    if reachable(hops_home + [hop_out]):
                        lengths = lengths_of(hops_home + [hop_out], before_hours, first_hours)
                        stay_positions = bird_positions(week, cursor + sum(lengths), stay.days)
                        if stay_positions:
                            cost = money_of(hops_home + [hop_out]) + self.profile.value_of_a_day_dollars * sum(lengths)
                            options.append((cost, "home", stay_positions, hops_home + [hop_out], lengths, True, 0.0))
                fitting = [option for option in options if len(option[2]) == stay.days and option[5]]
                if len(fitting) == 0:
                    route.reasons.append(("not_available", week))
                    if len(options) == 0:
                        if not car.choice(location).reachable[location, here]:
                            route.reasons.append(("unreachable", week))
                        continue
                    fitting = options
                cost, kind, stay_positions, hops, lengths, valid, waiting_extra = min(
                    fitting, key=lambda option: option[0]
                )
                spend("lodging", waiting_extra)
                begin = stay_positions[0]
                after_last = dates[min(max(cursor - 1, 0), len(dates) - 1)]
                if kind == "direct":
                    travel(hops, lengths, begin - sum(lengths), dates[begin])
                elif kind == "home_now":
                    travel(hops, lengths, cursor, after_last)
                else:
                    travel(hops[:-1], lengths[:-1], cursor, after_last)
                    travel(hops[-1:], lengths[-1:], begin - lengths[-1], dates[begin])
            if len(stay_positions) < stay.days:
                route.reasons.append(("not_available", week))
                if not stay_positions:
                    continue
            if here != self.home and away_since is None:
                away_since = dates[stay_positions[0]]
            stay_dates = [dates[position] for position in stay_positions]
            if here != self.home and trip is None:
                trip = new_trip()  # (a trip whose first leg takes no day of its own)
            if trip is not None and here != self.home:
                trip["weeks"].append(week)
                trip["hubs"].append(stay.hub)
            spend("gas", float(self.package_money[stay.hub][week, stay.package, stay.days - 1]))
            if arrived and here != self.home:
                spend("access", float(self.access_costs[stay.hub]))
            if here != self.home:
                spend("lodging", self.stay_lodging_extra(stay.hub, stay_dates))
            route.days_used += stay.days
            route.stays.append(
                {
                    "week": week,
                    "stay": stay,
                    "location": here,
                    "dates": stay_dates,
                    "start": stay_positions[0],
                    "end": stay_positions[-1] + 1,
                    "arrived": arrived,
                    "car": car.situation(here),
                    "car_at": car.car_at,
                    "legs_before": len(route.legs),
                }
            )
            route.visits.append((week, "stay", stay.hub, stay.package, stay.days))
            cursor = stay_positions[-1] + 1
            last_stay_hours = float(packages.hours[week, stay.package, min(stay.days, MOST_DAYS_A_WEEK) - 1])
            location = here
        # Home at the end, right after the last stay. If that does not fit before Dec 31, the trip runs to Dec 31 (the
        # fares are still paid), which is allowed only with must_return_home false.
        route.final_location = location
        if location != self.home:
            hops = car.way_home(location)
            can_go = reachable(hops)
            lengths = lengths_of(hops, last_stay_hours if cursor > 0 else None, None) if can_go else [0] * len(hops)
            if can_go and cursor + sum(lengths) <= len(dates):
                travel(hops, lengths, cursor, dates[min(max(cursor - 1, 0), len(dates) - 1)])
            else:
                if self.profile.must_return_home:
                    route.reasons.append(("no_time_to_return", None))
                if can_go:
                    for a, b, choice in hops:
                        spend("fares" if choice.mode_name(a, b) == "plane" else "gas", float(choice.money[a, b]))
                close_trip(self.last_day_of_year, at_home=False)
        close_trip(self.last_day_of_year, at_home=False)  # nothing is open by now unless the year ended away
        route.rental_days = car.rental_days
        route.days_away = route.nights_away
        if self.has_money_limit and route.money > state.budget_remaining + 1e-6:
            route.reasons.append(("money", None))
        if self.has_days_limit and route.days_away > state.days_away_left + 1e-6:
            route.reasons.append(("days_away", None))
        if (
            self.profile.max_trips is not None
            and len(route.trips) + getattr(state, "trips_taken", 0) > self.profile.max_trips
        ):
            route.reasons.append(("too_many_trips", None))
        route.feasible = len(route.reasons) == 0

        # The value, Eq. 2: regular species through the packages, alerted birds through AlertsInPlan.
        if start_missing is None:
            start_missing = (~state.species_seen).astype(float)
        missing = numpy.array(start_missing, dtype=float)
        for week, kind, hub, package, days in route.visits:
            missing[self.model.packages[hub].species_index] *= 1 - self.visit_chances(week, kind, hub, package, days)
        route.missing_table = missing
        route.alert_missed = numpy.ones(self.number_of_species)
        if alert_forecasts is None:
            alert_forecasts = self.alert_forecasts(state)
        route.alerts_in_plan = None
        if len(alert_forecasts) > 0:
            route.alerts_in_plan = self.alerts_in_plan(state, alert_forecasts, route.visits)
            for species, indices in route.alerts_in_plan.forecasts_of_species.items():
                for index in indices:
                    route.alert_missed[species] *= 1 - route.alerts_in_plan.probability_found[index]
        route.missing = route.missing_table * route.alert_missed
        route.value = float(numpy.sum(start_missing) - route.missing.sum())
        # Plans are compared by the value less min_new_species_per_day for every day used (0 in max_species mode).
        route.objective = route.value - (self.profile.min_new_species_per_day + DAY_TIEBREAK) * route.days_used
        # Ties go to the plan whose stays come earlier, since the plan is redone with what was seen.
        route.objective -= EARLIER_PREFERENCE * sum(stay["week"] - state.week for stay in route.stays)
        route.car = car
        return route

    def visit_chances(self, week, kind, hub, package, days):
        """The chance one visit finds each of its hub's species, in the hub's species order."""
        packages = self.model.packages[hub]
        if kind == "stay":
            return packages.cumulative[week, package, days - 1].astype(float)
        return packages.corridor[week].astype(float)

    def alert_forecasts(self, state):
        """For each alerted bird not yet on the list, the chance it is present in each remaining week (Sec. 3.3).

        Each is an AlertForecast of `bigbird/alerts.py` with the hub as its hotspot.
        """
        forecasts = []
        if self.model.rarities is None:
            return forecasts
        for alert in state.alerts:
            if state.species_seen[alert.species] or not self.hubs_allowed[alert.hub]:
                continue
            present = self.model.rarities.probability_present_in_coming_weeks(
                alert.belief, NUMBER_OF_WEEKS - state.week
            )
            forecasts.append(AlertForecast(alert.species, alert.hub, present))
        return forecasts

    def alerts_in_plan(self, state, forecasts, visits):
        """AlertsInPlan with hubs as its trips: a stay tries once for every alerted bird at its hub.

        A corridor day does not, since a short outing may not go to the bird.
        """
        adapter = _HubsAsTrips(self.number_of_hubs, self.detection_probability)
        in_plan = AlertsInPlan(adapter, forecasts)
        for week, kind, hub, _package, _days in visits:
            if kind == "stay" and week - state.week >= 0:
                in_plan.add_visit(week - state.week, hub)
        return in_plan

    def future_missed(self, state, plan):
        """f_s: the chance each species is missed by the plan's visits after this week (App. B; stay.py's weights)."""
        nothing_seen = numpy.ones(self.number_of_species)
        if state.week + 1 >= NUMBER_OF_WEEKS:
            return nothing_seen
        route = self.evaluate(plan, state, start_missing=nothing_seen)
        missing = numpy.ones(self.number_of_species)
        for week, kind, hub, package, days in route.visits:
            if week > state.week:
                missing[self.model.packages[hub].species_index] *= 1 - self.visit_chances(
                    week, kind, hub, package, days
                )
        if route.alerts_in_plan is not None:
            later = self.alerts_in_plan(
                state, self.alert_forecasts(state), [visit for visit in route.visits if visit[0] > state.week]
            )
            for species, indices in later.forecasts_of_species.items():
                for index in indices:
                    missing[species] *= 1 - later.probability_found[index]
        return missing


class _HubsAsTrips:
    """Hubs in the shape AlertsInPlan expects of a problem: trip h visits hotspot h."""

    def __init__(self, number_of_hubs, detection_probability):
        self.trips_visiting_hotspot = {hub: [hub] for hub in range(number_of_hubs)}
        self.alert_model = _Detection(detection_probability)


class _Detection:
    def __init__(self, detection_probability):
        self.detection_probability = detection_probability
