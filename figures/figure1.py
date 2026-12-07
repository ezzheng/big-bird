"""Fig. 1: one Big Year simulated by Big Bird with a $30,000 budget and every day free (Sec. 1).

(a) The map, cropped to the places visited: home (a star), every hub the birder stayed at (area: days there), and every leg in its week's colour (January
light to December dark; solid: car, dashed: plane), Hawaii in an inset. The year's three biggest visits away from home are
labelled with their new species. (b) The year list week by week, in the same colours. The year drawn is receding horizon's
median one of the 8 simulated years.

Inputs: report/results/continental_runs/aba_car_plane_30000_final_v7/years.json, its profile
experiments/profiles/aba_car_plane_30000.json, the hub catalog bigbird/continental/aba_hubs.json and the ABA Area outline
figures/data/aba_outline.json (Natural Earth 1:50m).

    python -m figures.figure1 [--out report/figures] [--year SEED] [--labels 3]
"""

import argparse
import json
import math
import os
import statistics
from collections import Counter, defaultdict

import matplotlib.pyplot as plt
import numpy
from matplotlib import patheffects
from matplotlib.collections import LineCollection, PatchCollection
from matplotlib.patches import ConnectionPatch, FancyArrowPatch, Polygon

from bigbird.continental.hubs import DEFAULT_CATALOG
from bigbird.continental.profile import DEFAULT_BIG_YEAR_PROFILE
from bigbird.inputs import NUMBER_OF_WEEKS
from figures import results
from figures import style as fs

RUN = results.CONTINENTAL_RUNS["$30,000, car and plane"]
PROFILE = os.path.join(results.ROOT, "experiments", "profiles", "aba_car_plane_30000.json")
OUTLINE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "aba_outline.json")
PLANNER = "receding_horizon"
ABA_BOX = (-179.5, -50.5, 23.5, 84)  # longitude, latitude: the whole ABA Area, Aleutians included
MARGIN = (7.0, 3.5)  # degrees of longitude and latitude round the places the year visits
HAWAII_BOX = (-160.6, -154.6, 18.7, 22.4)
MAP_WIDTH = 3.7  # inches; panel (b) takes the rest of the width
PLANE_KM = 900  # the last leg home is not recorded: it is flown if longer than this
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
MONTH_START_DAY = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
HOME = "home"
COS45 = math.cos(math.radians(45))


def project(lat, lon):
    """Longitude scaled by cos 45 degrees as x, latitude as y."""
    return numpy.asarray(lon, dtype=float) * COS45, numpy.asarray(lat, dtype=float)


def km(a, b):
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    d = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(d))


def in_hawaii(lat, lon):
    return lat < 24 and lon < -150


def draw_land(ax, rings):
    patches = [
        Polygon(numpy.column_stack(project(numpy.array(r)[:, 1], numpy.array(r)[:, 0])), closed=True) for r in rings
    ]
    ax.add_collection(
        PatchCollection(patches, facecolor="none", edgecolor=fs.BORDER, linewidth=2 * fs.COAST + fs.SEAM, zorder=0)
    )
    ax.add_collection(
        PatchCollection(patches, facecolor=fs.GREY[0], edgecolor=fs.GREY[0], linewidth=fs.SEAM, zorder=0.5)
    )


def set_box(ax, box, frame=False):
    ax.set_xlim(box[0] * COS45, box[1] * COS45)
    ax.set_ylim(box[2], box[3])
    ax.set_aspect("equal")
    ax.set_xticks([])
    ax.set_yticks([])
    for spine in ax.spines.values():
        spine.set_visible(frame)
        spine.set_color(fs.BORDER)
        spine.set_linewidth(fs.LINE_WEIGHT)


def short_name(name):
    """A hub's name for a label: "Nome and the Seward Peninsula" -> "Nome"."""
    return name.split(" (")[0].split(" and ")[0].split(", ")[0]


def pick_year(years, seed):
    """The planner's year with this seed, or its median year by species."""
    mine = [r for r in years if r["planner"] == PLANNER]
    if seed is not None:
        return next(r for r in mine if r["seed"] == seed)
    median = statistics.median_low([r["species"] for r in mine])
    return next(r for r in mine if r["species"] == median)


def legs_of(trips, home_id, place):
    """The year's legs as (from, to, mode, week); places are "home" or a hub id."""
    legs, where = [], HOME
    for trip in trips:
        here = HOME if trip["hub"] == home_id else trip["hub"]
        # "from" is None when the stay goes on where the birder already is
        start = here if trip["from"] is None else (HOME if trip["from"] in (HOME, home_id) else trip["from"])
        if start != here:
            legs.append((start, here, trip["mode"], trip["week"]))
        where = here
    if where != HOME:
        legs.append((where, HOME, "plane" if km(place(where), place(HOME)) > PLANE_KM else "car", trips[-1]["week"]))
    return legs


def biggest_visits(trips, home_id, count):
    """The year's `count` biggest visits away from home by new species, in the order of the year.

    A visit is the consecutive weeks at one hub; each hub counts once, at its best visit.
    """
    visits, before = [], 0
    for t in trips:
        gain = t["species_so_far"] - before
        before = t["species_so_far"]
        if visits and visits[-1]["hub"] == t["hub"] and t["week"] - visits[-1]["week"] <= 1:
            visits[-1].update(week=t["week"], gain=visits[-1]["gain"] + gain)
        else:
            visits.append({"hub": t["hub"], "week": t["week"], "gain": gain})
    best = {}
    for v in visits:
        if v["hub"] != home_id and (v["hub"] not in best or v["gain"] > best[v["hub"]]["gain"]):
            best[v["hub"]] = v
    return sorted(sorted(best.values(), key=lambda v: -v["gain"])[:count], key=lambda v: v["week"])


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=results.FIGURES)
    parser.add_argument("--year", type=int, help="the seed of the year to draw (default: the median year)")
    parser.add_argument("--labels", type=int, default=3, help="how many of the biggest visits to label")
    args = parser.parse_args(arguments)
    fs.apply_style()

    with open(DEFAULT_CATALOG, encoding="utf-8") as f:
        hubs = {h["id"]: h for h in json.load(f)["hubs"]}
    profile = dict(DEFAULT_BIG_YEAR_PROFILE)
    with open(PROFILE, encoding="utf-8") as f:
        profile.update({k: v for k, v in json.load(f).items() if not k.startswith("_")})
    home = (float(profile["home_latitude"]), float(profile["home_longitude"]))
    home_id = min(hubs, key=lambda h: km(home, (hubs[h]["latitude"], hubs[h]["longitude"])))
    if km(home, (hubs[home_id]["latitude"], hubs[home_id]["longitude"])) > 150:
        home_id = None

    def place(where):
        return home if where == HOME else (hubs[where]["latitude"], hubs[where]["longitude"])

    year = pick_year(results.simulated_years(RUN), args.year)
    trips = sorted(year["trips"], key=lambda t: t["week"])
    legs = legs_of(trips, home_id, place)
    days = defaultdict(int)
    for trip in trips:
        if trip["hub"] != home_id:
            days[trip["hub"]] += trip["days"]
    labelled = biggest_visits(trips, home_id, args.labels)

    # (a) cropped to the places the year visits (Hawaii aside), at its natural shape on the left; (b) and the map's legend
    # in the column beside it
    visited = [place(p) for p in set(days) | {HOME} if not in_hawaii(*place(p))]
    lats, lons = [p[0] for p in visited], [p[1] for p in visited]
    box = [
        max(ABA_BOX[0], min(lons) - MARGIN[0]),
        min(ABA_BOX[1], max(lons) + MARGIN[0]),
        max(ABA_BOX[2], min(lats) - MARGIN[1]),
        min(ABA_BOX[3], max(lats) + MARGIN[1]),
    ]
    aspect = (box[3] - box[2]) / ((box[1] - box[0]) * COS45)
    title_h, map_h = 0.2, MAP_WIDTH * aspect
    height = title_h + map_h + 0.06
    fig = plt.figure(figsize=(fs.TEXT_WIDTH, height))
    map_ax = fig.add_axes([0.0, (height - title_h - map_h) / height, MAP_WIDTH / fs.TEXT_WIDTH, map_h / height])
    strip_left, strip_bottom, legend_h = MAP_WIDTH + 0.42, 0.3, 0.62
    strip = fig.add_axes(
        [
            strip_left / fs.TEXT_WIDTH,
            strip_bottom / height,
            (fs.TEXT_WIDTH - strip_left - 0.22) / fs.TEXT_WIDTH,
            (map_h - strip_bottom - 0.14 - legend_h) / height,
        ]
    )
    with open(OUTLINE, encoding="utf-8") as f:
        outline = json.load(f)
    draw_land(map_ax, outline["rings"])
    set_box(map_ax, box)

    inset = None
    if any(in_hawaii(*place(h)) for h in days):
        inset_h = 0.2 * MAP_WIDTH / map_h * (HAWAII_BOX[3] - HAWAII_BOX[2]) / ((HAWAII_BOX[1] - HAWAII_BOX[0]) * COS45)
        inset = map_ax.inset_axes([0.005, 0.02, 0.2, inset_h])
        draw_land(inset, outline["hawaii_rings"])
        set_box(inset, HAWAII_BOX, frame=True)
        inset.text(0.07, 0.08, "Hawaii", transform=inset.transAxes, ha="left", va="bottom", fontsize=fs.SMALL)

    def xy(where):
        x, y = project(*place(where))
        return float(x), float(y)

    def axes_of(where):
        return inset if in_hawaii(*place(where)) else map_ax

    def colour(week):
        return fs.TIME_CMAP(min(max(week, 0), NUMBER_OF_WEEKS - 1) / (NUMBER_OF_WEEKS - 1))

    # Every leg in its week's colour, later legs on top. Each is drawn from its western end, so a bend always falls to the
    # same side, and a route travelled again bends a little further out, so repeats fan out instead of stacking.
    travelled = Counter()
    drawn = []
    for a, b, mode, week in sorted(legs, key=lambda leg: leg[3]):
        if place(a)[1] > place(b)[1]:
            a, b = b, a
        k = travelled[(a, b)]
        travelled[(a, b)] += 1
        if mode == "plane":
            rad, line = 0.12 + 0.045 * min(k, 5), dict(linewidth=1.3, linestyle=(0, (3, 1.8)))
        else:
            rad, line = (0.0 if k == 0 else 0.025 * min(k, 6)), dict(linewidth=1.0, linestyle="solid")
        drawn.append((a, b, rad))
        common = dict(
            arrowstyle="-",
            connectionstyle=f"arc3,rad={rad}",
            color=colour(week),
            zorder=2 + week / 100.0,
            shrinkA=0,
            shrinkB=0,
            capstyle="round",
            **line,
        )
        if axes_of(a) is axes_of(b):
            axes_of(a).add_patch(FancyArrowPatch(xy(a), xy(b), **common))
        else:  # a flight to or from Hawaii runs from the main map into the inset
            fig.add_artist(
                ConnectionPatch(
                    xy(a), xy(b), coordsA="data", coordsB="data", axesA=axes_of(a), axesB=axes_of(b), **common
                )
            )
    biggest = max(days.values())
    for hub, n in days.items():
        x, y = xy(hub)
        axes_of(hub).scatter(
            [x], [y], s=6 + 55 * n / biggest, color=fs.LINE, edgecolors=fs.GREY[0], linewidths=1.0, zorder=4
        )
    hx, hy = xy(HOME)
    map_ax.scatter([hx], [hy], marker="*", s=90, color=fs.INK, edgecolors=fs.GREY[0], linewidths=0.8, zorder=4.5)

    # Each label goes at whichever of 16 spots round its hub (8 directions, 2 distances) is farthest from every route, hub
    # and earlier label, measured in display coordinates once the map's aspect is fixed.
    fig.canvas.draw()

    def display(where):
        return axes_of(where).transData.transform(xy(where))

    obstacles = []
    for a, b, rad in drawn:  # each route as the quadratic Bezier that arc3 draws
        p0, p2 = display(a), display(b)
        control = (p0 + p2) / 2 + rad * numpy.array([p2[1] - p0[1], p0[0] - p2[0]])
        for s in numpy.linspace(0, 1, 40):
            obstacles.append((1 - s) ** 2 * p0 + 2 * (1 - s) * s * control + s**2 * p2)
    obstacles += [display(p) for p in list(days) + [HOME]]
    if inset is not None:
        e = inset.get_window_extent()
        for s in numpy.linspace(0, 1, 30):
            obstacles += [
                numpy.array([e.x0 + s * e.width, e.y1]),
                numpy.array([e.x1, e.y0 + s * e.height]),
                numpy.array([e.x0 + s * e.width, e.y0]),
                numpy.array([e.x0, e.y0 + s * e.height]),
            ]
    points = fig.dpi / 72.0
    frame = map_ax.get_window_extent()
    directions = [numpy.array([math.cos(a), math.sin(a)]) for a in numpy.radians([45, 90, 0, 135, 315, 180, 270, 225])]
    for visit in labelled:
        hub = visit["hub"]
        x, y = xy(hub)
        here = display(hub)
        label = "{} (+{})".format(short_name(hubs[hub]["name"]), visit["gain"])
        width = len(label) * fs.SMALL * 0.45  # points, roughly
        best, best_clear = None, -1.0
        for distance in (16, 24):
            for direction in directions:
                spot = here + direction * distance * points
                run = -1 if direction[0] < -0.2 else (1 if direction[0] > 0.2 else 0)
                ends = [
                    spot[0] + run * width * points,
                    spot[0] - (width / 2 * points if run == 0 else 0),
                    spot[0] + (width / 2 * points if run == 0 else 0),
                ]
                if not (
                    frame.x0 + 2 * points < min(ends + [spot[0]])
                    and max(ends + [spot[0]]) < frame.x1 - 2 * points
                    and frame.y0 + 6 * points < spot[1] < frame.y1 - 6 * points
                ):
                    continue
                near = [o for o in obstacles if numpy.hypot(*(o - here)) > 3 * points]
                along = [
                    spot + numpy.array([(run if run else 1) * w * points - (width / 2 * points if run == 0 else 0), 0])
                    for w in numpy.linspace(0, width, 8)
                ]
                clear = min(numpy.hypot(*(o - q)) for o in near for q in along) if near else 1e9
                if clear > best_clear + 0.5 * points:
                    best, best_clear = direction * distance, clear
        offset = best if best is not None else numpy.array([12.0, 12.0])
        align = "right" if offset[0] < -2 else ("left" if offset[0] > 2 else "center")
        run = -1 if align == "right" else (1 if align == "left" else 0)
        for w in numpy.linspace(0, width, 6):
            obstacles.append(here + (offset + numpy.array([run * w, 0])) * points)
        ring = 2.0 + math.sqrt(6 + 55 * days[hub] / biggest) / 2  # points: just outside the hub's dot
        ax = axes_of(hub)
        ax.scatter([x], [y], s=(2 * ring) ** 2, facecolors="none", edgecolors=fs.INK, linewidths=0.7, zorder=5.5)
        ax.annotate(
            label,
            xy=(x, y),
            xytext=tuple(offset),
            textcoords="offset points",
            ha=align,
            va="center",
            fontsize=fs.SMALL,
            color=fs.INK,
            zorder=6,
            annotation_clip=False,
            path_effects=[patheffects.withStroke(linewidth=2.4, foreground=fs.GREY[0])],
            arrowprops=dict(arrowstyle="-", color=fs.INK, linewidth=0.6, shrinkA=1.5, shrinkB=ring),
        )
    # the legend in charcoal, so its swatches do not read as a time of year
    handles = [
        plt.Line2D([], [], color=fs.LINE, linewidth=1.0, label="car"),
        plt.Line2D([], [], color=fs.LINE, linewidth=1.3, linestyle=(0, (3, 1.8)), label="plane"),
        plt.Line2D(
            [],
            [],
            marker="o",
            linestyle="none",
            color=fs.LINE,
            markeredgecolor=fs.GREY[0],
            markersize=5,
            label=r"hub (area $\propto$ days)",
        ),
        plt.Line2D([], [], marker="*", linestyle="none", color=fs.INK, markersize=7, label="home"),
    ]
    fig.legend(
        handles=handles,
        loc="upper left",
        bbox_to_anchor=((MAP_WIDTH + 0.3) / fs.TEXT_WIDTH, 1 - (title_h + 0.02) / height),
        borderaxespad=0,
        frameon=False,
        fontsize=fs.SMALL,
        labelspacing=0.3,
        handlelength=1.8,
        handletextpad=0.6,
    )
    budget = profile["annual_budget_dollars"]
    fig.text(
        0.01,
        1 - 0.06 / height,
        r"$\bf{(a)}$ "
        + r"One planned Big Year: {} species, {} nights away, \${:,.0f} spent (\${:,.0f} budget)".format(
            year["species"], year["nights_away"], year["money"], budget
        ),
        ha="left",
        va="top",
        fontsize=fs.FONT_SIZE,
    )

    # (b) the year list, each segment in its week's colour: the map's colour key
    weeks = [t["week"] for t in trips]
    seen = [t["species_so_far"] for t in trips]
    xs = [0] + [w + 1 for w in weeks] + [NUMBER_OF_WEEKS]
    ys = [0] + seen + [seen[-1]]
    segments, colours = [], []
    for i in range(len(xs) - 1):
        segments.append([(xs[i], ys[i]), (xs[i + 1], ys[i])])
        colours.append(colour(xs[i]))
        if ys[i + 1] != ys[i]:
            segments.append([(xs[i + 1], ys[i]), (xs[i + 1], ys[i + 1])])
            colours.append(colour(xs[i + 1] - 1))
    strip.add_collection(
        LineCollection(
            segments, colors=colours, linewidths=fs.DATA_LINE + 0.3, capstyle="round", joinstyle="round", zorder=2
        )
    )
    strip.annotate(
        str(seen[-1]),
        xy=(NUMBER_OF_WEEKS, seen[-1]),
        xytext=(3, 0),
        textcoords="offset points",
        ha="left",
        va="center",
        fontsize=fs.SMALL,
    )
    strip.set_xlim(0, NUMBER_OF_WEEKS + 1.3)
    top_tick = int(math.ceil(seen[-1] / 100.0) * 100)
    strip.set_ylim(0, top_tick * 1.18)
    strip.set_yticks(range(0, top_tick + 1, 200))
    # a tick at each month's start, the names (quarterly) centred under their months
    strip.set_xticks([d / 7.0 for d in MONTH_START_DAY] + [NUMBER_OF_WEEKS], [])
    strip.set_xticks(
        [(d + e) / 14.0 for d, e in zip(MONTH_START_DAY, MONTH_START_DAY[1:] + [365])],
        [m if i % 3 == 0 else "" for i, m in enumerate(MONTHS)],
        minor=True,
    )
    strip.tick_params(axis="x", which="minor", length=0, pad=1.5)
    strip.tick_params(axis="x", which="major", length=1.5)
    strip.set_ylabel("Year list", labelpad=2)
    fs.panel_title(strip, "b", "The year list", pad=3)

    print(
        "drew {} (seed {}): {} species, {} nights away, ${:,.0f} spent, {} hubs, {} legs ({} by plane)".format(
            PLANNER,
            year["seed"],
            year["species"],
            year["nights_away"],
            year["money"],
            len(days),
            len(legs),
            sum(1 for leg in legs if leg[2] == "plane"),
        )
    )
    data = {
        "seed": year["seed"],
        "species": year["species"],
        "nights_away": year["nights_away"],
        "money": round(year["money"], 2),
        "legs": [list(leg) for leg in legs],
        "days_by_hub": days,
        "labelled": [{"week": v["week"], "hub": v["hub"], "gain": v["gain"]} for v in labelled],
    }
    return fs.save(fig, args.out, "figure1", data)


if __name__ == "__main__":
    for path in main():
        print("wrote", path)
