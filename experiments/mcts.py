r"""Monte Carlo tree search, a baseline for the regional planner (report Sec. 4.2).

Open-loop search: a tree node is a sequence of weekly actions, not an observed state, and each simulation samples the
week's sightings and alert outcomes again from the planning tables (never the held-out world). The search looks
`max_depth` = 4 weeks ahead and values a leaf by the expected species of the greedy plan for the rest of the year.

At each node, actions are chosen by UCB1, Q(n, a) / U + c sqrt(ln N(n) / N(n, a)) with c = 1, where U is the number of
unseen species, so the mean return is on a scale near [0, 1]. Progressive widening admits a new action while a node has
fewer than floor(2 sqrt(N(n) + 1)) children, taken from `candidate_actions` in order of species gain and gain per
dollar. After the simulations, the most visited root action is taken.

The number of simulations per weekly decision comes from `simulations` or else the BIGBIRD_MCTS_SIMULATIONS
environment variable (default 200). The report's runs used 8:

    BIGBIRD_MCTS_SIMULATIONS=8 python -m experiments.run compare --planners mcts \
        --tables data/tables/bay_area_2016_2024 --world-tables data/tables/bay_area_2025 --alerts --years 8 \
        --out report/results/mcts/mcts8_8years_400budget
"""

import math
import os
from dataclasses import dataclass, field

import numpy as np

from bigbird.inputs import COST_TOLERANCE, NUMBER_OF_WEEKS, STAY_HOME
from bigbird.planner import best_greedy_plan
from experiments.baselines import best_second_trip
from experiments.simulator import step


@dataclass
class Node:
    """A search node: visit count, total return, children by action, and the unexpanded candidates."""

    visits: int = 0
    total: float = 0.0
    children: dict = field(default_factory=dict)
    edge_total: float = 0.0
    candidates: object = None

    @property
    def mean(self):
        return self.total / self.visits if self.visits else 0.0


def candidate_actions(problem, state):
    """Yield the actions progressive widening admits, best first.

    Staying home comes first, then single affordable trips alternating between the best by expected new species this
    week and the best per dollar. With two outings a week, each single is followed by its pair with the best second
    outing (`best_second_trip`), not every pair.
    """
    yield ()
    affordable = np.flatnonzero(problem.trip_costs <= state.budget_remaining + COST_TOLERANCE)
    if not len(affordable):
        return
    gains = problem.expected_new_species_this_week(state)
    costs = np.maximum(problem.trip_costs[affordable], COST_TOLERANCE)
    by_gain = affordable[np.argsort(-gains[affordable], kind="stable")]
    by_ratio = affordable[np.argsort(-gains[affordable] / costs, kind="stable")]
    emitted = {()}
    for gain_trip, ratio_trip in zip(by_gain, by_ratio):
        for trip in (int(gain_trip), int(ratio_trip)):
            single = (trip,)
            if single in emitted:
                continue
            emitted.add(single)
            yield single
            if problem.outings_per_week > 1:
                second = best_second_trip(problem, state, trip, state.budget_remaining - problem.trip_costs[trip])
                if second != STAY_HOME:
                    pair = tuple(sorted((trip, int(second))))
                    if pair not in emitted:
                        emitted.add(pair)
                        yield pair


class MonteCarloTreeSearchPlanner:
    """Open-loop MCTS over weekly actions with UCB1 and progressive widening (see the module docstring)."""

    name = "MCTS"

    def __init__(self, simulations=None, max_depth=4, exploration=1.0, widening=2.0, exponent=0.5):
        self.simulations = (
            int(os.environ.get("BIGBIRD_MCTS_SIMULATIONS", "200")) if simulations is None else int(simulations)
        )
        if self.simulations < 2 or max_depth < 1:
            raise ValueError("MCTS needs at least two simulations and one search week")
        self.max_depth = max_depth
        self.exploration = exploration
        self.widening = widening
        self.exponent = exponent

    def leaf_value(self, problem, state):
        """Expected further species of the greedy plan for the rest of the year from `state`."""
        if state.week >= NUMBER_OF_WEEKS or state.species_seen.all():
            return 0.0
        if not np.any(problem.trip_costs <= state.budget_remaining + COST_TOLERANCE):
            return 0.0
        return float(best_greedy_plan(problem, state)[1])

    def choose_action(self, problem, state, rng):
        if state.week >= NUMBER_OF_WEEKS or state.species_seen.all():
            return []
        if not np.any(problem.trip_costs <= state.budget_remaining + COST_TOLERANCE):
            return []
        root = Node()
        # U in UCB1: returns are species counts, so dividing by the unseen species puts them near [0, 1] for c = 1.
        scale = max(1, int((~state.species_seen).sum()))
        for _ in range(self.simulations):
            node = root
            simulated = state
            path = []
            for _ in range(self.max_depth):
                if simulated.week >= NUMBER_OF_WEEKS or simulated.species_seen.all():
                    break
                if not np.any(problem.trip_costs <= simulated.budget_remaining + COST_TOLERANCE):
                    break
                if node.candidates is None:
                    node.candidates = iter(candidate_actions(problem, simulated))
                limit = max(1, int(self.widening * (node.visits + 1) ** self.exponent))  # floor(2 sqrt(N + 1))
                fresh = False
                if len(node.children) < limit:
                    action = next(node.candidates, None)
                    if action is not None:
                        child = Node()
                        node.children[action] = child
                        fresh = True
                if not fresh:
                    if not node.children:
                        break

                    def ucb(item):
                        _, child = item
                        if child.visits == 0:
                            return math.inf
                        return child.edge_total / child.visits / scale + self.exploration * math.sqrt(
                            math.log(max(1, node.visits)) / child.visits  # noqa: B023 (max calls it at once)
                        )

                    action, child = max(node.children.items(), key=ucb)
                simulated, reward = step(problem, simulated, list(action), rng)
                path.append((node, child, float(reward)))
                node = child
                if fresh:
                    break
            value = self.leaf_value(problem, simulated)
            if not math.isfinite(value):
                raise FloatingPointError("Non-finite MCTS leaf value")
            node.visits += 1
            node.total += value
            for parent, child, reward in reversed(path):
                value += reward
                child.edge_total += value
                parent.visits += 1
                parent.total += value
        if not root.children:
            return []
        # The most visited root action; ties go to the higher mean return.
        return list(
            max(
                root.children,
                key=lambda a: (root.children[a].visits, root.children[a].edge_total / root.children[a].visits),
            )
        )
