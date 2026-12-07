"""The staff site: the Big Bird demo on a server for the course staff (deploy/README.md).

It serves the same website as ``python -m bigbird.website.demo`` and adds three things around it:

- A key link. The site opens only from ``/demo?key=<the key>`` (the key is ``BIGBIRD_STAFF_PASSWORD``), which leaves a
  30-day cookie holding a token made from the key. Without it, a short page says the demo opens from the staff's link.
- A birder for each visitor. Each visitor gets their own copy of the demo birder the first time they open a moment, so
  what one visitor books, skips or saves is never seen by another. "Start over" resets their copy.
- The moments. ``/demo`` lists the demo's moments (``bigbird.website.demo.MOMENTS``), and a thin bar at the top of every
  page names the moment and links back to that list.

Each (visitor, moment) pair is its own Flask app (``bigbird.website.app.create_app``) on its own setup file in
``data/staff/visitors/``. The apps share one year model in memory and plan one year at a time (``PLANS_AT_ONCE``), so two
visitors saving at once wait for each other instead of slowing the server for both.

Usage::

    BIGBIRD_STAFF_PASSWORD=... python -m deploy.staff_site [--port 8000] [--host 127.0.0.1]
"""

import argparse
import datetime
import hashlib
import hmac
import os
import re
import secrets
import shutil
import sys
import threading
import time
import urllib.parse
from html import escape

from bigbird.continental.profile import load_big_year_profile
from bigbird.website import demo, year_plan
from bigbird.website.app import clock_on, create_app
from bigbird.website.common import home_of
from bigbird.website.my_setup import read_saved

FOLDER = os.path.join("data", "staff")  # under data/: never committed
VISITOR_COOKIE = "bb_visitor"
MOMENT_COOKIE = "bb_moment"
KEY_COOKIE = "bb_key"
PLANS_AT_ONCE = 1  # year plans run one at a time (each takes about 10-30 s)
GUARD_SECONDS = 900.0  # a plan's time includes its wait for the one before it
MOST_APPS = 300  # visitor apps kept in memory; an older one is made again from its file when needed
FIRST_PAGE = {"january": "/year", "trip-week": "/year?open=now", "on-trip": "/next", "seattle": "/year"}
PLAN_TURNS = threading.BoundedSemaphore(PLANS_AT_ONCE)


class StaffPlanner(year_plan.YearPlanner):
    """The planner of one visitor's app.

    Each has its own queue, so one visitor's plan never replaces another's. All share the loaded models and take turns,
    one plan at a time across all visitors.
    """

    def __init__(self, model_folder, models):
        super().__init__(model_folder, guard_seconds=GUARD_SECONDS)
        self.models = models

    def plan(self, *arguments, **keywords):
        with PLAN_TURNS:
            return super().plan(*arguments, **keywords)


class StaffSite:
    def __init__(self, password, model_folder=year_plan.DEFAULT_CONTINENTAL, folder=FOLDER, moments=None, log=print):
        self.password = password
        self.model_folder = model_folder
        self.folder = folder
        self.lock = threading.Lock()
        self.apps = {}  # (visitor, moment) -> (app, last used)
        self.moments = {}  # moment -> its prepared setup (the demo birder with the plan of its day)
        shared = year_plan.YearPlanner(model_folder)
        self.models = shared.models
        for moment in moments or list(demo.MOMENTS):
            setup, made_now = demo.prepare(moment, planner=shared, log=log)
            pristine = os.path.join(folder, "moments", "{}_setup.json".format(moment))
            os.makedirs(os.path.dirname(pristine), exist_ok=True)
            shutil.copyfile(setup, pristine)
            self.moments[moment] = pristine
            # Load the moment's model now, before any visitor, so visitor threads only ever read the models.
            saved = read_saved(pristine)
            day = datetime.date.fromisoformat(demo.MOMENTS[moment]["day"])
            offer = year_plan.trips_offer(create_app(setup_file=pristine, continental=model_folder), home_of(saved))
            values, _ = year_plan.continental_inputs(saved, day, offer["area"])
            shared.model_for(load_big_year_profile(values=values))
            log("Ready: {} ({})".format(moment, "planned now" if made_now else "plan kept from before"))

    def app_for(self, visitor, moment):
        """One visitor's app for one moment, on their setup file (first copied from the moment's)."""
        key = (visitor, moment)
        with self.lock:
            if key in self.apps:
                app = self.apps[key][0]
                self.apps[key] = (app, time.monotonic())
                return app
            setup = self.setup_file(visitor, moment)
            if not os.path.exists(setup):
                os.makedirs(os.path.dirname(setup), exist_ok=True)
                shutil.copyfile(self.moments[moment], setup)
            day = datetime.date.fromisoformat(demo.MOMENTS[moment]["day"])
            app = create_app(
                setup_file=setup,
                now=clock_on(day),
                continental=self.model_folder,
                year_planner=StaffPlanner(self.model_folder, self.models),
            )
            self.apps[key] = (app, time.monotonic())
            if len(self.apps) > MOST_APPS:
                oldest = min(self.apps, key=lambda each: self.apps[each][1])
                del self.apps[oldest]
            return app

    def setup_file(self, visitor, moment):
        return os.path.join(self.folder, "visitors", visitor, "{}_setup.json".format(moment))

    def start_over(self, visitor, moment):
        with self.lock:
            self.apps.pop((visitor, moment), None)
            if os.path.exists(self.setup_file(visitor, moment)):
                os.remove(self.setup_file(visitor, moment))

    def __call__(self, environ, start_response):
        cookies = read_cookies(environ)
        query = urllib.parse.parse_qs(environ.get("QUERY_STRING", ""))
        if "key" in query:
            # The right key leaves the cookie and redirects, so the key does not stay in the address bar.
            if not hmac.compare_digest(query["key"][0].encode("utf-8"), self.password.encode("utf-8")):
                return self.respond(start_response, "403 Forbidden", LOCKED_PAGE, [])
            return self.respond(
                start_response, "303 See Other", b"", [cookie(KEY_COOKIE, self.pass_token(), environ)], location="/demo"
            )
        if not self.allowed(environ, cookies):
            return self.respond(start_response, "403 Forbidden", LOCKED_PAGE, [])
        visitor = cookies.get(VISITOR_COOKIE)
        new_cookies = []
        if not visitor or not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", visitor):
            visitor = secrets.token_urlsafe(18)
            new_cookies.append(cookie(VISITOR_COOKIE, visitor, environ))
        moment = cookies.get(MOMENT_COOKIE)
        path = environ.get("PATH_INFO") or "/"

        if path in ("/demo", "/demo/"):
            return self.respond(start_response, "200 OK", self.moments_page(moment), new_cookies)
        chosen = re.fullmatch(r"/demo/(start|start-over)/([a-z-]+)", path)
        if chosen and chosen.group(2) in self.moments:
            if chosen.group(1) == "start-over":
                self.start_over(visitor, chosen.group(2))
            new_cookies.append(cookie(MOMENT_COOKIE, chosen.group(2), environ))
            return self.respond(start_response, "303 See Other", b"", new_cookies, location=FIRST_PAGE[chosen.group(2)])
        if moment not in self.moments:
            return self.respond(start_response, "303 See Other", b"", new_cookies, location="/demo")

        environ = dict(environ)
        environ.pop(
            "HTTP_ACCEPT_ENCODING", None
        )  # no gzip from the app, so the bar can be inserted; the proxy compresses
        app = self.app_for(visitor, moment)
        captured = {}

        def keep(status, headers, exc_info=None):
            captured["status"], captured["headers"] = status, headers
            return lambda data: None

        body = b"".join(app(environ, keep))
        headers = [(name, value) for name, value in captured["headers"] if name.lower() != "content-length"]
        kind = dict((name.lower(), value) for name, value in headers).get("content-type", "")
        if kind.startswith("text/html") and b"<body>" in body:
            body = body.replace(b"<body>", b"<body>" + self.bar(moment), 1)
        headers += [("Set-Cookie", value) for value in new_cookies]
        headers.append(("Content-Length", str(len(body))))
        start_response(captured["status"], headers)
        return [body]

    def allowed(self, environ, cookies=None):
        """Whether this browser opened the key link (its cookie holds a token made from the key, never the key)."""
        given = (cookies if cookies is not None else read_cookies(environ)).get(KEY_COOKIE, "")
        return hmac.compare_digest(given.encode("utf-8"), self.pass_token().encode("utf-8"))

    def pass_token(self):
        return hmac.new(self.password.encode("utf-8"), b"big bird staff site", hashlib.sha256).hexdigest()

    def respond(self, start_response, status, body, new_cookies, location=None):
        headers = [
            ("Content-Type", "text/html; charset=utf-8"),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"),
        ]
        headers += [("Set-Cookie", value) for value in new_cookies]
        if location:
            headers.append(("Location", location))
        start_response(status, headers)
        return [body]

    def bar(self, moment):
        """The bar at the top of every page: the moment, the day the site pretends it is, and links back to the list."""
        day = datetime.date.fromisoformat(demo.MOMENTS[moment]["day"])
        return (
            (
                '<div class="staff-bar" style="font:13px/1.4 system-ui,sans-serif;padding:6px 16px;background:#1f3a2e;color:#fff;'
                'display:flex;flex-wrap:wrap;gap:4px 16px;justify-content:space-between">'
                "<span>CS 238 demo: {}, as of {}</span>"
                '<span><a href="/demo" style="color:#fff">Other moments</a> · '
                '<a href="/demo/start-over/{}" style="color:#fff">Start over</a></span></div>'
            )
            .format(escape(MOMENT_NAMES[moment]), day.strftime("%a %b %-d, %Y"), moment)
            .encode("utf-8")
        )

    def moments_page(self, current):
        rows = []
        for moment in self.moments:
            day = datetime.date.fromisoformat(demo.MOMENTS[moment]["day"])
            rows.append(
                '<li><a href="/demo/start/{m}"><strong>{name}</strong></a>, {day}<br>{what}{here}</li>'.format(
                    m=moment,
                    name=escape(MOMENT_NAMES[moment]),
                    day=day.strftime("%a %b %-d, %Y"),
                    what=escape(MOMENT_WHAT[moment]),
                    here=' <a href="/demo/start-over/{}">Start this one over</a>'.format(moment)
                    if moment == current
                    else "",
                )
            )
        return MOMENTS_PAGE.format(rows="\n".join(rows)).encode("utf-8")


MOMENT_NAMES = {
    "january": "January",
    "trip-week": "The week of a trip",
    "on-trip": "On a trip",
    "seattle": "A Seattle home",
}
MOMENT_WHAT = {
    "january": "The demo birder's year planned in early January, with its five trips. Start here.",
    "trip-week": "The day before the first trip: this week's outing near home, and the trip leaving tomorrow.",
    "on-trip": "Day 3 of that trip: Next shows the day's outings, and you can tick what you saw or plan the rest again.",
    "seattle": "The same birder's settings with a home in downtown Seattle, at the start of the year, nothing booked yet.",
}
LOCKED_PAGE = (
    b'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, '
    b'initial-scale=1"><title>Big Bird demo</title></head><body style="font:16px/1.5 system-ui,sans-serif;max-width:40rem;'
    b'margin:2rem auto;padding:0 16px"><h1>Big Bird</h1><p>This demo opens from the link the CS 238 staff were given.</p>'
    b"</body></html>"
)
MOMENTS_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Big Bird demo</title>
<style>body{{font:16px/1.5 system-ui,sans-serif;max-width:40rem;margin:2rem auto;padding:0 16px;color:#1b1b1b;background:#fff}}
li{{margin:0 0 1rem}} a{{color:#1f6b45}}
@media (prefers-color-scheme: dark){{body{{color:#eee;background:#151515}} a{{color:#7fd1a4}}}}</style></head><body>
<h1>Big Bird</h1>
<p>Big Bird plans a birder's Big Year: which weeks to bird near home, which trips to take across the ABA Area, and what to
look for at each stop. This demo follows one made-up birder through 2027. Pick a moment of their year:</p>
<ul>
{rows}
</ul>
<p>Everything works as on our own computers: change the setup, book or skip a trip, mark busy days, and Big Bird plans the year
again (well under a minute). Your changes are yours alone. Another visitor sees the demo as it started, and Start over puts yours back.
The bar at the top of each page leads back here.</p>
</body></html>"""


def read_cookies(environ):
    found = {}
    for part in environ.get("HTTP_COOKIE", "").split(";"):
        name, _, value = part.strip().partition("=")
        if name:
            found[name] = value
    return found


def cookie(name, value, environ):
    secure = (
        "; Secure"
        if environ.get("HTTP_X_FORWARDED_PROTO") == "https" or environ.get("wsgi.url_scheme") == "https"
        else ""
    )
    return "{}={}; Path=/; Max-Age=2592000; HttpOnly; SameSite=Lax{}".format(name, value, secure)


def main(arguments=None):
    parser = argparse.ArgumentParser(
        description="The Big Bird demo for the course staff, behind a password (deploy/README.md)"
    )
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--host", default="127.0.0.1", help="127.0.0.1 behind the https proxy (deploy/Caddyfile)")
    parser.add_argument("--threads", type=int, default=16)
    arguments = parser.parse_args(arguments)
    password = os.environ.get("BIGBIRD_STAFF_PASSWORD", "")
    if len(password) < 8:
        sys.exit("Set BIGBIRD_STAFF_PASSWORD (8 characters or more) to start the staff site.")
    site = StaffSite(password)
    import waitress  # only the staff site needs it (deploy/requirements.txt)

    print(
        "The staff site is running at http://{}:{} (behind the https proxy). Stop it with Ctrl+C.".format(
            arguments.host, arguments.port
        ),
        flush=True,
    )
    waitress.serve(
        site,
        host=arguments.host,
        port=arguments.port,
        threads=arguments.threads,
        trusted_proxy="127.0.0.1",
        trusted_proxy_headers="x-forwarded-proto x-forwarded-for",
        clear_untrusted_proxy_headers=True,
        channel_timeout=300,
    )


if __name__ == "__main__":
    main()
