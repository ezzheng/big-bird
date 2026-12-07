"""The website: everything only the website uses. Start it with ``python -m bigbird.website``.

- ``app.py``: the Flask app, the routes no page owns (/, /about, /find, /road-times) and the server.
- ``year_page.py``, ``today_page.py``, ``alerts_page.py``, ``setup_page.py``, ``trip_page.py``, ``week_page.py``,
  ``changes.py``: one module per page or set of controls, each with its routes (``register(app)``). ``year_rows.py``,
  ``next_page.py``, ``trip_day.py``, ``home_areas.py`` and ``demo.py`` are their helpers.
- ``common.py``: what the pages share (the saved setup as of today, this week's plan, the pickers, the maps).
- ``year_plan.py``: the year plan with trips, made by the continental planner in a background thread.
- ``my_setup.py``: the birder's saved setup (data/my_setup.json).
- ``templates/``: the pages. They only display what bigbird/screens/ returns, in the words of bigbird/wording/.
- ``static/``: the stylesheet, the scripts, the fonts, MapLibre and the welcome photograph.
- ``families.csv``: genus to family, for the species pickers.
"""
