"""What a continental plan is made of (report Sec. 2.1, the year level).

The state of the Big Year (`ContinentalState`), the birder's cars on a trip (`CarState`), a stay at a hub (`Stay`), a
week's stays in order (`week_stays`, `week_value`), and the route a plan makes (`Route`), whose value is Eq. 2 as
`PlanEvaluation.evaluate` computes it.
"""

from bigbird.continental.hubs import NO_CAR, OWN_CAR, RENTAL

# What a plan's money goes to. "gas" includes the hubs' own outings; "lodging" includes food; "access" is tours and
# ferries. The birder's expenses (situation.py) use the same names, plus "other".
COST_CATEGORIES = ["fares", "gas", "lodging", "rental", "access"]


TINY = 1e-9


class ContinentalState:
    """A state of the continental Big Year. It is never changed after it is made.

    Dates are ordinals.

    Args:
        first_day: the first date that may still be used (the tool's today); None for the week's start.
        away_since: the date the birder left home on this trip, or None.
        rental_since: the date the birder picked up the rental car they have now, or None.
        rental_at: where that rental was picked up; None for where the birder is.
        car_at: where the birder's own car is; None for home if they rent, else with them.
        stayed_until: away, the last date of the stay just done here (or of arriving). The nights since are spent
            waiting here, at its lodging. None counts from first_day.
        week_used: this week already had a stay; more stays may follow it from first_day on.
        home_days_this_week: the days of this week already birded in the home area. The cap on home outings is a
            week's, so a week planned again after each stay must not take it twice.
        trips_taken: trips already over this year (the profile's max_trips counts them).
    """

    def __init__(
        self,
        week,
        budget_remaining,
        days_away_left,
        location,
        species_seen,
        alerts=(),
        rental_since=None,
        away_since=None,
        first_day=None,
        week_used=False,
        car_at=None,
        rental_at=None,
        stayed_until=None,
        home_days_this_week=0,
        trips_taken=0,
    ):
        self.week = week
        self.budget_remaining = budget_remaining  # math.inf with no money limit
        self.days_away_left = days_away_left  # math.inf with no limit
        self.location = location  # a hub number, or problem.home
        self.species_seen = species_seen  # numpy True/False per model species
        self.alerts = alerts  # tuple of ContinentalAlert
        self.rental_since = rental_since
        self.away_since = away_since
        self.first_day = first_day
        self.week_used = week_used
        self.car_at = car_at
        self.rental_at = rental_at
        self.stayed_until = stayed_until
        self.home_days_this_week = home_days_this_week
        self.trips_taken = trips_taken


class CarState:
    """The birder's cars on a trip.

    The own car stays where it was last driven (home when a trip starts), and a flight leaves it there. Landing anywhere
    else, a "car" birder rents a car until their next flight out, the trip's end, or getting back to the own car; a
    "bike" birder rides their bike and rents nothing. A rental is driven between hubs but never home, so the way home
    goes by the own car. A rental is priced at its pickup place and month (`ContinentalProblem.rental_price`). A boat
    island and its gateway are one place for the cars (`same_car_place`), and a boat leg moves no car.
    """

    def __init__(self, problem, car_at, rental_since=None, rental_at=None):
        self.problem = problem
        self.car_at = car_at
        self.rental_since = rental_since
        self.rental_at = rental_at
        self.rental_days = 0
        self.rental_money = 0.0

    @classmethod
    def of(cls, problem, state):
        """The cars of a state, with ContinentalState's defaults filled in."""
        if state.location == problem.home:
            return cls(problem, problem.home)
        rental_since = state.rental_since if problem.profile.local_mode == "car" else None
        car_at = state.car_at
        if car_at is None:
            car_at = problem.home if rental_since is not None else state.location
        rental_at = None
        if rental_since is not None:
            rental_at = state.location if state.rental_at is None else state.rental_at
        return cls(problem, car_at, rental_since, rental_at)

    def situation(self, location):
        """What the birder drives at a place: OWN_CAR, RENTAL or NO_CAR (hubs.py)."""
        if self.problem.legs.same_car_place(self.car_at, location):
            return OWN_CAR
        return RENTAL if self.rental_since is not None else NO_CAR

    def choice(self, location):
        return self.problem.legs.choices[self.situation(location)]

    def way_home(self, place):
        """The legs home from a place, [(from, to, choice of mode)], by the own car if it is neither there nor home."""
        home = self.problem.home
        if self.car_at == home or self.problem.legs.same_car_place(self.car_at, place):
            return [(place, home, self.choice(place))]
        return [(place, self.car_at, self.choice(place)), (self.car_at, home, self.problem.legs.choices[OWN_CAR])]

    def end_rental(self, date):
        if self.rental_since is not None:
            days = max(date - self.rental_since, 0)
            self.rental_days += days
            self.rental_money += days * self.problem.rental_price(self.rental_at, self.rental_since)
        self.rental_since, self.rental_at = None, None

    def leg(self, a, b, mode, departure, arrival):
        """Move the cars for a leg from a to b by mode, leaving on departure and arriving on arrival (ordinals)."""
        situation = self.situation(a)
        if mode == "car":
            if situation == OWN_CAR:
                self.car_at = b
            elif situation == RENTAL and self.problem.legs.same_car_place(b, self.car_at):
                self.end_rental(arrival)  # driven back to the own car
        elif mode == "plane":
            self.end_rental(departure)
            if (
                b != self.problem.home
                and not self.problem.legs.same_car_place(b, self.car_at)
                and self.problem.profile.local_mode == "car"
            ):
                self.rental_since, self.rental_at = arrival, b

    def close(self, date, at_home=True):
        """End the trip on date and return the rental.

        Args:
            at_home: False when the year ends away.

        Returns:
            False if the birder got home without their own car, which makes the plan infeasible.
        """
        self.end_rental(date)
        car_home = self.car_at == self.problem.home
        if at_home:
            self.car_at = self.problem.home
        return car_home or not at_home


class Stay:
    """A stay of `days` days (1-7) at hub `hub`, birding its package number `package`."""

    def __init__(self, hub, days, package):
        self.hub = int(hub)
        self.days = int(days)
        self.package = int(package)

    def key(self):
        return (self.hub, self.days, self.package)

    def __eq__(self, other):
        return isinstance(other, Stay) and self.key() == other.key()

    def __hash__(self):
        return hash(self.key())

    def __repr__(self):
        return "Stay(hub={}, days={}, package={})".format(self.hub, self.days, self.package)


# A plan is {week: the week's stays}: one Stay, or a tuple of them in date order (several hubs in one week).
# week_stays reads a week's value as a tuple; week_value writes one back.
def week_stays(value):
    return (value,) if isinstance(value, Stay) else tuple(value)


def week_value(stays):
    stays = tuple(stays)
    return stays[0] if len(stays) == 1 else stays


class Route:
    """The route of a plan, valued exactly by `ContinentalProblem.evaluate`, which sets its attributes, among them:

    Attributes:
        stays: [{"week", "stay", "location", "dates", "start", "end", "arrived", "legs_before"}] in date order.
            start and end are positions in the calendar of usable dates; legs_before counts the route's legs up to
            and including the stay's arriving legs.
        legs: [{"from", "to", "mode", "dates", "day", "money"}]. money is the fare or fuel; day is the date travelled,
            for a short drive the day it shares with a stay.
        money, nights_away, days_away, days_used, feasible, reasons: totals and feasibility.
        money_by_category: {category: dollars} over COST_CATEGORIES.
        trips: [{"weeks", "hubs", "money", "nights"}] for each trip away, in order.
        at_home: {category: dollars} of the stays at home.
        visits: [(week, kind, hub, package, days)], kind "stay" or "corridor".
        value, objective: the plan's value (Eq. 2) and the objective the search maximises.
    """
