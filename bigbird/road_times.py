"""Road times for a new home, fetched from openrouteservice in the background (Sec. 3.2).

The planner only reads the saved matrices in data/travel/ (inputs.py); a home missing from them uses the straight-line
estimate, and its outing cards say "Travel (estimated)". Adding a home asks only for its row and column, both ways, for
the car and the bike. Homes from the original download are never removed; homes added later are kept in order, and past
HOME_CACHE_LIMIT the oldest is dropped.

The website plans at once with the estimate and fetches the road times in the background when the saved home moves to
a new 1 km square. Both modes' answers are held in memory until both are in, and dropped if the home changes first, so
a half-finished home is never written. pipeline/fetch_travel_times.py --add-home does the same from the command line.

The key is ORS_API_KEY, or ~/.config/ors_key when that is unset. It is never printed or written into the project.
"""

import json
import os
import threading
import time
import urllib.error
import urllib.request

import numpy

from bigbird.inputs import (
    HOME_DECIMALS,
    TRAVEL_MODES,
    TravelMatrix,
    home_location_id,
    load_travel_matrix,
    save_travel_matrix,
    travel_matrix_files,
)

# The free plan (account.heigit.org/info/plans) allows 500 Matrix requests a day, 40 a minute, and 3,500 origin x
# destination pairs per request. The older host api.openrouteservice.org allows a tenth of that.
ORS_MATRIX_URL = "https://api.heigit.org/openrouteservice/v2/matrix/{}"
MAX_PAIRS_PER_REQUEST = 3500
ORIGINS_PER_REQUEST = 50
DESTINATIONS_PER_REQUEST = 70  # 50 x 70 = 3,500
SECONDS_BETWEEN_REQUESTS = 3.0  # 20 a minute, under the plan's 40
MAX_TRIES = 4  # tries when the server is busy (HTTP 429) or failing (5xx)
HOME_CACHE_LIMIT = 20  # added homes kept; the original download is never one of them
USER_AGENT = "bigbird-course-project"


class FetchCancelled(Exception):
    """The home being fetched was saved over by a different one, so its answers must not be written."""


# A home rounded to about 1 km, as in a full download.
def rounded_home(latitude, longitude):
    return round(latitude, HOME_DECIMALS), round(longitude, HOME_DECIMALS)


# The key from ORS_API_KEY, or from ~/.config/ors_key when that is unset. Never printed.
def ors_api_key():
    key = os.environ.get("ORS_API_KEY", "").strip()
    if key != "":
        return key
    try:
        with open(os.path.expanduser("~/.config/ors_key"), encoding="utf-8") as f:
            key = f.read().strip()
    except OSError:
        return ""
    if key.startswith("export "):
        key = key[len("export ") :].strip()
    if key.startswith("ORS_API_KEY="):
        key = key.split("=", 1)[1].strip().strip("\"'")
    return key


def make_ors_sender(api_key, sleep=time.sleep, progress_is_saved=True):
    """The real send: POST one request to the ORS Matrix API, retrying while the server is busy.

    The key goes only into the Authorization header. progress_is_saved is True for the full download, which writes each
    answer before the next request, and False when adding one home, which writes only after every request.
    """

    def send(ors_profile, body):
        data = json.dumps(body).encode("utf-8")
        for attempt in range(1, MAX_TRIES + 1):
            request = urllib.request.Request(
                ORS_MATRIX_URL.format(ors_profile),
                data=data,
                method="POST",
                headers={
                    "Authorization": api_key,
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "User-Agent": USER_AGENT,
                },
            )
            try:
                with urllib.request.urlopen(request, timeout=120) as response:
                    return json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as error:
                retry = error.code == 429 or error.code >= 500
                if not retry or attempt == MAX_TRIES:
                    message = error.read().decode("utf-8", errors="replace")[:300]
                    if progress_is_saved:
                        follow = (
                            "The requests finished so far are saved; run the same command again "
                            "(after the quota resets, if it ran out) to continue."
                        )
                    else:
                        follow = (
                            "Nothing was saved. Run the same command again after the quota resets; "
                            "this home starts over."
                        )
                    raise SystemExit(
                        "ORS answered HTTP {} for {}: {}\n{}".format(error.code, ors_profile, message.strip(), follow)
                    ) from None
            except urllib.error.URLError as error:
                if attempt == MAX_TRIES:
                    raise RuntimeError("could not reach ORS: {}".format(error.reason)) from None
            wait = 15 * attempt
            print("  ORS busy or unreachable; trying again in {} s".format(wait))
            sleep(wait)

    return send


# The matrix without one place (its row, column and name), for when the added homes are full.
def without_location(matrix, location_id):
    index = matrix.index_of_id[location_id]
    keep = [place for place in range(len(matrix.location_ids)) if place != index]
    chosen = numpy.ix_(keep, keep)
    metadata = dict(matrix.metadata)
    points = metadata.get("points")
    if points is not None and len(points) == len(matrix.location_ids):
        metadata["points"] = [points[place] for place in keep]
    homes = dict(metadata.get("homes", {}))
    homes.pop(location_id, None)
    metadata["homes"] = homes
    metadata["homes_added_order"] = [home for home in metadata.get("homes_added_order", []) if home != location_id]
    seconds = matrix.seconds[chosen].copy()
    kilometers = matrix.kilometers[chosen].copy()
    metadata["pairs_without_route"] = int(numpy.isnan(seconds).sum())
    return TravelMatrix([matrix.location_ids[place] for place in keep], seconds, kilometers, metadata)


def add_home(
    matrix,
    latitude,
    longitude,
    send,
    pause_seconds=SECONDS_BETWEEN_REQUESTS,
    sleep=time.sleep,
    home_limit=HOME_CACHE_LIMIT,
    still_wanted=None,
):
    """Add one home to a saved matrix: its new row and column only, after rounding it to about 1 km.

    A home already in the matrix is left as it is. Homes in homes_added_order are those added after the original
    download; past home_limit the oldest of them is dropped, while a home in the file but not in that list stays.

    Args:
        send, sleep: as in the full download (tests pass a fake server and a sleep that does not wait).
        still_wanted: called before each request; False means the saved home changed, and FetchCancelled is raised.

    Returns:
        (matrix, requests sent).
    """
    home_latitude, home_longitude = rounded_home(latitude, longitude)
    home_id = home_location_id(home_latitude, home_longitude)
    if home_id in matrix.index_of_id:
        return matrix, 0
    if "points" not in matrix.metadata or len(matrix.metadata["points"]) != len(matrix.location_ids):
        raise ValueError("the saved matrix has no point for each place, so a home cannot be added")
    points = [tuple(point) for point in matrix.metadata["points"]]
    points.append((home_latitude, home_longitude))
    old_size = len(matrix.location_ids)
    home_index = old_size
    seconds = numpy.full((old_size + 1, old_size + 1), numpy.nan)
    kilometers = numpy.full((old_size + 1, old_size + 1), numpy.nan)
    seconds[:old_size, :old_size] = matrix.seconds
    kilometers[:old_size, :old_size] = matrix.kilometers
    seconds[home_index, home_index] = 0.0
    kilometers[home_index, home_index] = 0.0

    # One block of pairs, written into the new row or column. origins and destinations index `points`; ORS wants
    # [longitude, latitude], and its row r, column c is origins[r] to destinations[c].
    requests_sent = 0

    def fill(origins, destinations):
        nonlocal requests_sent
        if still_wanted is not None and not still_wanted():
            raise FetchCancelled()
        if requests_sent > 0:
            sleep(pause_seconds)
        requests_sent += 1
        chosen = origins + destinations
        body = {
            "locations": [[points[index][1], points[index][0]] for index in chosen],
            "sources": list(range(len(origins))),
            "destinations": list(range(len(origins), len(chosen))),
            "metrics": ["duration", "distance"],
            "units": "km",
        }
        answer = send(matrix.metadata["ors_profile"], body)
        for row in range(len(origins)):
            for column in range(len(destinations)):
                duration = answer["durations"][row][column]
                distance = answer["distances"][row][column]
                if duration is not None and distance is not None:
                    seconds[origins[row], destinations[column]] = duration
                    kilometers[origins[row], destinations[column]] = distance

    others = list(range(old_size))
    for start in range(0, old_size, DESTINATIONS_PER_REQUEST):
        fill([home_index], others[start : start + DESTINATIONS_PER_REQUEST])
    for start in range(0, old_size, ORIGINS_PER_REQUEST):
        fill(others[start : start + ORIGINS_PER_REQUEST], [home_index])

    metadata = dict(matrix.metadata)
    homes = dict(metadata.get("homes", {}))
    homes[home_id] = [home_latitude, home_longitude]
    order = [home for home in metadata.get("homes_added_order", []) if home != home_id]
    order.append(home_id)
    metadata["homes"] = homes
    metadata["homes_added_order"] = order
    metadata["points"] = [list(point) for point in points]
    metadata["pairs_without_route"] = int(numpy.isnan(seconds).sum())
    metadata["number_of_requests"] = metadata.get("number_of_requests", 0) + requests_sent
    added = TravelMatrix(list(matrix.location_ids) + [home_id], seconds, kilometers, metadata)
    while len(added.metadata["homes_added_order"]) > home_limit:
        oldest = added.metadata["homes_added_order"][0]
        if oldest == home_id or oldest not in added.index_of_id:
            break
        added = without_location(added, oldest)
    return added, requests_sent


# Whether this profile's saved matrix names the place (reads only the json, not the matrix).
def matrix_has_location(folder, ors_profile, location_id):
    _, metadata_file = travel_matrix_files(folder, ors_profile)
    if not os.path.exists(metadata_file):
        return False
    with open(metadata_file, encoding="utf-8") as f:
        metadata = json.load(f)
    return location_id in metadata.get("location_ids", [])


# The travel modes with a saved matrix in this folder.
def saved_modes(folder):
    return [
        mode
        for mode in ("car", "bike")
        if os.path.exists(travel_matrix_files(folder, TRAVEL_MODES[mode]["ors_profile"])[1])
    ]


# Whether every saved matrix already has this home (True if the folder has none).
def home_is_ready(folder, home_id):
    modes = saved_modes(folder)
    if len(modes) == 0:
        return True
    return all(matrix_has_location(folder, TRAVEL_MODES[mode]["ors_profile"], home_id) for mode in modes)


# Whether the home moved to a different 1 km square. A missing earlier home counts as a change.
def home_square_changed(old_latitude, old_longitude, latitude, longitude):
    if old_latitude is None or old_longitude is None:
        return True
    return home_location_id(old_latitude, old_longitude) != home_location_id(latitude, longitude)


def fetch_home(
    folder, latitude, longitude, send=None, pause_seconds=SECONDS_BETWEEN_REQUESTS, sleep=time.sleep, still_wanted=None
):
    """Fetch this home's road times and save them into each matrix the folder has; returns the requests sent.

    Both modes are held until both have answered. If still_wanted() turns False, FetchCancelled is raised before any
    file is written.
    """
    if send is None:
        send = make_ors_sender(ors_api_key(), sleep=sleep, progress_is_saved=False)
    pending = []
    requests_sent = 0
    for mode in saved_modes(folder):
        if still_wanted is not None and not still_wanted():
            raise FetchCancelled()
        ors_profile = TRAVEL_MODES[mode]["ors_profile"]
        matrix = load_travel_matrix(folder, ors_profile)
        if matrix is None:
            continue
        added, sent = add_home(matrix, latitude, longitude, send, pause_seconds, sleep, still_wanted=still_wanted)
        requests_sent += sent
        pending.append((ors_profile, added, sent))
    if still_wanted is not None and not still_wanted():
        raise FetchCancelled()
    for ors_profile, added, sent in pending:
        if sent > 0:
            save_travel_matrix(folder, ors_profile, added)
    return requests_sent


# The one background fetch. state is "idle", "working", "done" or "failed" for home_id; wanted is the home the worker
# should finish (None: stop and write nothing); target is (folder, latitude, longitude) for it.
_lock = threading.Lock()
_job = {"state": "idle", "home_id": None, "wanted": None, "target": None}


def road_time_state(folder, latitude, longitude):
    """What the page should say about this home's road times: "working", "failed" or "ready"."""
    home_id = home_location_id(*rounded_home(latitude, longitude))
    with _lock:
        state, current = _job["state"], _job["home_id"]
    if current != home_id:
        return "ready"
    if state == "working":
        return "working"
    if state == "failed" and not home_is_ready(folder, home_id):
        return "failed"
    return "ready"


# The background loop: finish the home asked for. If a different home is saved first, the answers so far are dropped
# and the loop starts that home, or stops.
def _fetch_queued_homes():
    while True:
        with _lock:
            wanted = _job["wanted"]
            target = _job["target"]
            if wanted is None or target is None:
                if _job["state"] == "working":
                    _job["state"] = "idle"
                    _job["home_id"] = None
                _job["wanted"] = None
                _job["target"] = None
                return
            folder, latitude, longitude = target
            home_id = wanted
            _job["state"] = "working"
            _job["home_id"] = home_id

        def still_wanted():
            with _lock:
                return _job["wanted"] == home_id  # noqa: B023 (called only within this iteration)

        failed = False
        try:
            fetch_home(folder, latitude, longitude, still_wanted=still_wanted)
            failed = not home_is_ready(folder, home_id)
        except FetchCancelled:
            continue
        except (OSError, ValueError, RuntimeError, SystemExit):
            failed = True
        with _lock:
            if _job["wanted"] != home_id:
                continue
            _job["state"] = "failed" if failed else "done"
            _job["wanted"] = None
            _job["target"] = None
            return


def begin_home_road_times(folder, latitude, longitude):
    """Start fetching this home's road times in the background and return at once.

    A home already saved starts nothing, and a fetch of another home is told to stop. With no key the plan keeps the
    estimate and the page says the road times could not be fetched.
    """
    home_id = home_location_id(*rounded_home(latitude, longitude))
    if home_is_ready(folder, home_id):
        with _lock:
            if _job["state"] == "working" and _job["wanted"] != home_id:
                _job["wanted"] = None
                _job["target"] = None
        return
    if ors_api_key() == "":
        with _lock:
            _job["state"] = "failed"
            _job["home_id"] = home_id
            _job["wanted"] = None
            _job["target"] = None
        return
    with _lock:
        _job["wanted"] = home_id
        _job["target"] = (folder, latitude, longitude)
        _job["home_id"] = home_id
        already = _job["state"] == "working"
        _job["state"] = "working"
        if already:
            return
        threading.Thread(target=_fetch_queued_homes, daemon=True).start()
