"""The website: Big Bird in a browser, self-contained.

Usage:
    python -m bigbird.website                     then open http://127.0.0.1:8000 (this computer only)
    python -m bigbird.website --port 8001         another port (macOS gives port 5000 to AirPlay Receiver)
    python -m bigbird.website --date 2025-11-10   pretend today is that day
    python -m bigbird.website --setup FILE        plan from and save to another file than data/my_setup.json
    python -m bigbird.website --phone             also serve phones on this Wi-Fi, over https
    python -m bigbird.website.demo --moment january   the demo with trips (demo.py)

A small Flask app. Everything the birder enters is saved in one file on this computer (my_setup.py). Each of the four
tabs is a page module with a ``register(app)`` that adds its routes:

- ``year_page.py``: /year, the year plan, a row a week (week_page.py's /week opens this week's row).
- ``today_page.py``: /next (and /today, which redirects there): an outing day or a day of a trip (next_page.py,
  trip_day.py).
- ``alerts_page.py``: /alerts, the rare birds reported, with a chase card for each.
- ``setup_page.py``: /setup, home, travel, hours, money, the calendar and the year list.

``trip_page.py`` serves /trip/N and its PDF, and ``changes.py`` holds an outing's and a trip's own controls. This module
makes the app, the routes no page owns (/, /about, /find, /road-times) and the server.

Every page plans from the saved setup with the same bigbird/screens/ functions and the same words (bigbird/wording/) as
the terminal tool (bigbird/recommend.py). The website decides nothing about birds: it reads the request, saves what the
birder entered, calls the screens and fills the templates. It serves only this computer (127.0.0.1) unless --phone is
given. The map tiles (OpenFreeMap) and a new home's road times (openrouteservice, fetched in the background while the
plan uses estimates) need the internet.

The first plan for a new setup builds the outing list (4-11 s, bigbird/outings.py), so the page first answers with
"Planning your week", which reloads itself at once to ask for the plan.
"""

import datetime
import gzip
import os
import re
import subprocess

from flask import Flask, g, jsonify, redirect, render_template, request, send_from_directory, url_for
from markupsafe import Markup, escape

from bigbird import wording
from bigbird.inputs import read_csv_rows
from bigbird.road_times import road_time_state
from bigbird.situation import DEFAULT_PROFILE_FILE, DEFAULT_SITUATION_FILE, DEFAULT_TABLES, find_names, match_names
from bigbird.website import (
    alerts_page,
    changes,
    home_areas,
    setup_page,
    today_page,
    trip_page,
    week_page,
    year_page,
    year_plan,
)
from bigbird.website.common import (
    google_maps_url,
    road_notice_for,
    saved_today,
    species_choices,
    strip_heights,
    today_of,
)
from bigbird.website.my_setup import MY_SETUP_FILE, profile_and_situation, read_saved, user_profile
from bigbird.website.today_page import arrival
from bigbird.website.trip_page import google_flights_url

# The tabs, always the same four. This Week is Year's row of this week, and Today is in Next.
PAGES = [("year", "Year"), ("next", "Next"), ("alerts", "Alerts"), ("setup", "My Setup")]


def create_app(
    tables_folder=DEFAULT_TABLES,
    setup_file=MY_SETUP_FILE,
    now=datetime.datetime.now,
    demo_files=(DEFAULT_PROFILE_FILE, DEFAULT_SITUATION_FILE),
    continental=None,
    year_planner=None,
    areas_folder=home_areas.AREAS_FOLDER,
):
    """Make the Flask app.

    Args:
        tables_folder: the regional probability tables.
        setup_file: the birder's saved setup (my_setup.py).
        now: returns the current time; tests and --date give a fixed day.
        demo_files: the demo birder's profile and situation ("Try it with the demo birder").
        continental: the year model's folder for trips, or None for a home-area-only site.
        year_planner: a year_plan.YearPlanner to use instead of making one (tests and the demo).
        areas_folder: where the tables of an area chosen by data are made (home_areas.py, bigbird/area_tables.py).
    """
    app = Flask(__name__)
    app.config.update(
        TABLES=tables_folder,
        SETUP=setup_file,
        NOW=now,
        DEMO=demo_files,
        CONTINENTAL=continental,
        YEAR_PLANNER=year_planner,
    )
    # Areas chosen by data get their tables from this year model's hub tables, made into areas_folder.
    home_areas.FOLDERS.update(continental=continental, areas=areas_folder)
    # Set the planning switches at the start, so a plan's inputs don't change at the first plan.
    if continental:
        year_plan.set_switches(continental)
    # Load the hubs' regions so every page names a trip the same way from the first request (bigbird/wording/trip_names.py).
    if continental and os.path.exists(os.path.join(continental, "hubs.json")):
        from bigbird.continental.hubs import load_hub_catalog

        wording.know_hubs(load_hub_catalog(os.path.join(continental, "hubs.json")))

    for page in (year_page, week_page, today_page, alerts_page, setup_page, trip_page, changes):
        page.register(app)

    add_template_values(app)
    add_compression(app)
    add_save_guard(app)
    add_site_routes(app)
    return app


def add_template_values(app):
    """Add the values and filters every template can use: the words (w), the tabs, helpers, today, the setup's version
    stamp, the road-time notice and the home-area names."""

    @app.context_processor
    def helpers():
        return {
            "w": wording,
            "pages": PAGES,
            "strip_heights": strip_heights,
            "today": today_of(app),
            "arrival": arrival,
            "google_maps": google_maps_url,
            "google_flights": google_flights_url,
        }

    # "[text](page)" in a sentence from bigbird/wording/ becomes a link to that page. A page name may carry an anchor
    # ("setup#money_left"), and a site path ("/year?open=w19#w19") links as it is.
    @app.template_filter("links")
    def links(text):
        return Markup(
            re.sub(
                r"\[([^\]]+)\]\(((?:year|week|next|today|alerts|setup|calendar)(?:#[\w-]+)?|/[^)\s]*)\)",
                lambda found: '<a href="{}">{}</a>'.format(link_of(found.group(2)), found.group(1)),
                str(escape(text)),
            )
        )

    # This Week is Year's row of this week, and Today is Next.
    def link_of(name):
        if name.startswith("/"):
            return name
        if "#" in name:
            page, anchor = name.split("#", 1)
            return link_of(page).split("#")[0] + "#" + anchor
        return {
            "week": url_for("year", open="now"),
            "today": url_for("next"),
            "calendar": url_for("setup") + "#calendar",
        }.get(name) or url_for(name)

    @app.context_processor
    def inject_road_notice():
        return {"road_fetch": road_notice_for(app)}

    # Tell the trip names the saved home's state, so no trip is named after it.
    @app.before_request
    def know_home_state():
        from bigbird.website.common import home_of
        from bigbird.website.my_setup import read_saved
        from bigbird.wording.trip_names import know_home

        try:
            know_home(home_of(read_saved(app.config["SETUP"])))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass

    # Whether the saved home is outside every supported area: a callable, so only pages that ask read the setup.
    @app.context_processor
    def inject_home_areas():
        from bigbird.website.my_setup import read_saved

        def outside():
            try:
                return home_areas.home_outside(app, read_saved(app.config["SETUP"]))
            except (OSError, ValueError, KeyError, TypeError):
                return False

        return {
            "home_outside": outside,
            "home_area_names": home_areas.area_names,
            "coming_area_names": home_areas.coming_names,
        }

    @app.context_processor
    def inject_stamp():
        from bigbird.website.my_setup import saved_version

        def stamp():
            return Markup(
                '<input type="hidden" name="setup_version" value="{}">'.format(saved_version(app.config["SETUP"]))
            )

        return {"stamp": stamp}


def add_compression(app):
    """Gzip every text answer of 1 KB or more when the browser accepts it.

    On a phone's slow network this makes a page's HTML and MapLibre a fifth to a third of their size.
    """

    @app.after_request
    def compressed(response):
        kind = response.mimetype or ""
        if (
            "gzip" not in request.headers.get("Accept-Encoding", "")
            or response.status_code != 200
            or not (kind.startswith("text/") or kind in ["application/javascript", "application/json"])
        ):
            return response
        response.direct_passthrough = False  # a static file: read it whole
        body = response.get_data()
        if len(body) < 1024:
            return response
        response.set_data(gzip.compress(body, compresslevel=6))
        response.headers["Content-Encoding"] = "gzip"
        response.headers["Vary"] = "Accept-Encoding"
        return response


def add_save_guard(app):
    """Allow one writer at a time, and refuse saves from a page older than the saved setup.

    A POST holds my_setup.SAVE_LOCK to the end of its request. Every form that saves carries the setup's version stamp
    (``{{ stamp() }}``, the hidden field setup_version), and a POST with an older stamp saves nothing and its page says
    to reload.
    """

    @app.before_request
    def stale_save():
        from bigbird.website.changes import safe_back, with_note
        from bigbird.website.my_setup import SAVE_LOCK, saved_version

        # The filter's POST saves nothing, so it never waits on a save.
        if request.method == "POST" and request.endpoint != "find":
            SAVE_LOCK.acquire()
            g.holds_save_lock = True
        sent = request.form.get("setup_version") if request.method == "POST" else None
        if sent is not None and sent != str(saved_version(app.config["SETUP"])):
            back = request.form.get("back") or request.path
            return redirect(with_note(safe_back(back), {"note": "stale"}))

    @app.teardown_request
    def release_save_lock(error=None):
        from bigbird.website.my_setup import SAVE_LOCK

        if g.pop("holds_save_lock", False):
            SAVE_LOCK.release()


def add_site_routes(app):
    """Add the routes no page owns: /favicon.ico, /, /about, /find, /road-times."""

    # Some browsers ask for /favicon.ico whatever the page links.
    @app.route("/favicon.ico")
    def favicon():
        return send_from_directory(
            os.path.join(app.static_folder, "logo"), "favicon.ico", mimetype="image/vnd.microsoft.icon"
        )

    @app.route("/")
    def home():
        return render_template("welcome.html", page=None, first_run=read_saved(app.config["SETUP"]) is None)

    # About says which lines were measured for the Bay Area when the birder's home is elsewhere.
    @app.route("/about")
    def about():
        return render_template("about.html", page="about", elsewhere=about_home_area(app))

    # The pickers' live filter: {"names": the names matching q, "suggestions": close names when none match}.
    # forms.js POSTs {"list", "q", "names"} with the names its picker shows, so it searches exactly those. A GET
    # (?list=species|year_list|hotspots&q=) searches the list named; year_list is My Setup's checklist.
    @app.route("/find", methods=["GET", "POST"])
    def find():
        sent = request.get_json(silent=True) if request.method == "POST" else None
        if isinstance(sent, dict) and isinstance(sent.get("names"), list):
            names = [name for name in sent["names"] if isinstance(name, str)]
            query = sent.get("q") if isinstance(sent.get("q"), str) else ""
            found = find_names(query, names, use_codes=sent.get("list") != "hotspots")
            suggestions = []
            if len(found) == 0 and query.strip() != "":
                suggestions = [suggestion for typed, close in match_names([query], names)[1] for suggestion in close]
            return jsonify({"names": found, "suggestions": suggestions})
        if request.args.get("list") == "hotspots":
            names = [
                hotspot["name"]
                for hotspot in read_csv_rows(os.path.join(home_areas.tables_of(app, saved_today(app)), "hotspots.csv"))
            ]
        elif request.args.get("list") == "year_list":
            names = [name for family, group in setup_page.year_list_choices(app) for name in group]
        else:
            names = [name for family, group in species_choices(app) for name in group]
        query = request.args.get("q", "")
        found = find_names(query, names, use_codes=request.args.get("list") != "hotspots")
        suggestions = []
        if len(found) == 0 and query.strip() != "":
            suggestions = [suggestion for typed, close in match_names([query], names)[1] for suggestion in close]
        return jsonify({"names": found, "suggestions": suggestions})

    # Whether this home's road-time fetch is still running. The plan pages poll this and reload once the saved
    # matrices have the home.
    @app.route("/road-times")
    def road_times():
        saved = saved_today(app)
        if saved is None:
            return jsonify({"state": "ready"})
        profile_values, _ = profile_and_situation(saved, today_of(app))
        profile = user_profile(profile_values)
        return jsonify({"state": road_time_state(profile.travel_folder, profile.home_latitude, profile.home_longitude)})


DEFAULT_PORT = 8000  # not 5000: on macOS, AirPlay Receiver answers there with a 403


def about_home_area(app):
    """The birder's home area for About (wording.about_page's ``elsewhere``).

    Returns:
        None for no home yet or a home in the Bay Area, the area's name for a home in an area chosen by data, and ""
        for a home outside every supported area.
    """
    from bigbird.website.common import home_of
    from bigbird.website.my_setup import read_saved

    try:
        saved = read_saved(app.config["SETUP"])
        home = home_of(saved) if saved is not None else None
        if home is None or None in home:
            return None
        area = home_areas.hubs_area_of(home)
        if area is not None:
            return area["name"]
        return "" if home_areas.home_outside(app, saved) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def home_network_address():
    """This computer's address on the home network, or None without one.

    A UDP socket "connected" to a private address makes the computer choose the network it would use. No packet is
    sent, since UDP has no handshake.
    """
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("10.255.255.255", 1))
            address = probe.getsockname()[0]
        except OSError:
            return None
    return None if address.startswith("127.") or address == "0.0.0.0" else address


def phone_certificate(address, folder):
    """A self-signed certificate for the phone address, made once per address and kept in ``folder``.

    A phone browser shares its location only over https. The certificate names this computer's Wi-Fi address,
    127.0.0.1 and localhost, so the same page opens on a phone and on this computer.

    Returns:
        (cert file, key file).
    """
    cert_file = os.path.join(folder, "cert.pem")
    key_file = os.path.join(folder, "key.pem")
    stamp_file = os.path.join(folder, "address.txt")
    if os.path.exists(cert_file) and os.path.exists(key_file) and os.path.exists(stamp_file):
        with open(stamp_file, encoding="utf-8") as stamp:
            if stamp.read().strip() == address:
                return cert_file, key_file
    os.makedirs(folder, exist_ok=True)
    names = "IP:{},IP:127.0.0.1,DNS:localhost".format(address)
    made = subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-sha256",
            "-days",
            "825",
            "-nodes",
            "-keyout",
            key_file,
            "-out",
            cert_file,
            "-subj",
            "/CN=Big Bird",
            "-addext",
            "subjectAltName=" + names,
        ],
        capture_output=True,
        text=True,
    )
    if made.returncode != 0:
        raise RuntimeError(made.stderr.strip() or "openssl could not make a certificate")
    os.chmod(key_file, 0o600)
    with open(stamp_file, "w", encoding="utf-8") as stamp:
        stamp.write(address + "\n")
    return cert_file, key_file


def main(arguments=None):
    """Start the website on this computer only, or with --phone also over https for phones on the same Wi-Fi."""
    import argparse

    parser = argparse.ArgumentParser(
        description="The Big Bird website, on this computer only (or, with --phone, also on this Wi-Fi)"
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="the port (default {})".format(DEFAULT_PORT))
    parser.add_argument(
        "--date", help="pretend today is this day, e.g. 2025-11-10 (the demo; the clock keeps its time)"
    )
    parser.add_argument(
        "--setup",
        default=MY_SETUP_FILE,
        help="the setup file to plan from and save to (default {}; a demo uses a copy of its own, "
        "python -m bigbird.website.demo)".format(MY_SETUP_FILE),
    )
    parser.add_argument(
        "--phone",
        action="store_true",
        help="also open it to phones on this Wi-Fi while it runs (anyone on this Wi-Fi can open it)",
    )
    arguments = parser.parse_args(arguments)
    day = datetime.date.fromisoformat(arguments.date) if arguments.date is not None else None
    serve(arguments.setup, day, arguments.port, arguments.phone)


def serve(setup_file=MY_SETUP_FILE, day=None, port=DEFAULT_PORT, phone=False):
    """Run the site until Ctrl+C.

    Args:
        setup_file: the setup file to plan from and save to.
        day: the day the site pretends it is, or None for today.
        port: the port.
        phone: also serve the home network over https.
    """
    import socket

    host = "127.0.0.1"
    if phone:
        host = home_network_address()
        if host is None:
            print("No home network found. Connect this computer to Wi-Fi, or start Big Bird without --phone.")
            return
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(1.0)  # on this computer, the answer is immediate
        if probe.connect_ex((host, port)) == 0:
            print(
                "Port {} is already in use. Start Big Bird on another one: python -m bigbird.website --port {}".format(
                    port, port + 1
                )
            )
            return
    context = None
    if phone:
        try:
            context = phone_certificate(host, os.path.join("data", "phone_https"))
        except (OSError, RuntimeError) as error:
            print(
                "Could not make a certificate ({}), so this stays plain http and a phone cannot share its location.".format(
                    error
                )
            )
        scheme = "https" if context else "http"
        warning = " The first time, continue past the certificate warning." if context else ""
        print(
            "Big Bird is running at {}://{}:{}. Open that on a phone on the same Wi-Fi.{} Stop it with Ctrl+C.".format(
                scheme, host, port, warning
            )
        )
        print("Anyone on this Wi-Fi can open it while it runs.")
    else:
        print("Big Bird is running at http://127.0.0.1:{} (this computer only). Stop it with Ctrl+C.".format(port))
    app = create_app(setup_file=setup_file, now=clock_on(day), continental=year_plan.DEFAULT_CONTINENTAL)
    app.run(host=host, port=port, debug=False, ssl_context=context)


def clock_on(day=None):
    """The site's clock: the computer's, or this day at the computer's time of day."""
    if day is None:
        return datetime.datetime.now
    return lambda: datetime.datetime.combine(day, datetime.datetime.now().time())


if __name__ == "__main__":
    main()
