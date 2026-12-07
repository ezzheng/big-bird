"""The report's experiments (Sec. 5 and Apps. C-E).

`run.py` runs the regional experiments and `run_continental.py` the continental ones. `simulator.py` and
`continental_simulator.py` simulate held-out years, `baselines.py` and `mcts.py` are the planners Big Bird is compared
against, and `compare.py`, `replay.py`, `continental_report.py` and `real_year_lists.py` are one experiment each. The
experiments import the planner library (`bigbird/`); the library never imports them.
"""
