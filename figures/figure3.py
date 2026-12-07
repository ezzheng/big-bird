"""Fig. 3: the detection model captures migration (Sec. 3.1).

(a) The median latitude of each species' detections by week: the migratory Sandhill Crane (solid, middle 50% shaded) and
the resident Northern Cardinal (dashed). (i)-(iii) The Sandhill Crane's detection probabilities p(h, w, s) in mid-winter,
early spring and mid-summer, on a square-root colour scale; grey where hotspots exist but the species is not found.

The figure is drawn from report/results/flyways/flyways.json, a summary of the 2016-2024 hub tables: per week, quantiles of
the latitude of each species' detections (each hotspot weighted by its detection probability, smoothed over 1 degree and
1 week), and the maps on a 0.5-degree grid (each cell the mean probability over its hotspots). With --model, the
summary is first rebuilt from the hub tables (data/continental/aba_2016_2024, not in the repository: eBird's terms).

    python -m figures.figure3 [--out report/figures] [--model data/continental/aba_2016_2024]
"""

import argparse
import csv
import json
import os

import matplotlib
import matplotlib.pyplot as plt
import numpy
from matplotlib.collections import PatchCollection
from matplotlib.legend_handler import HandlerTuple
from matplotlib.patches import Patch, Polygon

from bigbird.continental.hubs import DEFAULT_CATALOG
from figures import results
from figures import style as fs

SUMMARY = os.path.join(results.RESULTS, "flyways", "flyways.json")
OUTLINE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "aba_outline.json")
MIGRANT, RESIDENT = "Sandhill Crane", "Northern Cardinal"
MAP_WEEKS = [2, 11, 27]  # 0-based: mid-January, late March, mid-July
MAP_TITLES = ["(i) Mid-winter\n(mid-Jan)", "(ii) Early spring\n(late Mar)", "(iii) Mid-summer\n(mid-Jul)"]
MAP_BOX = (-169, -52, 24, 72)  # longitude, latitude: the ABA Area without Hawaii
CELL = 0.5  # degrees: the maps' grid
FOUND = 0.01  # a cell is coloured from this probability
VMAX = 0.6  # the colour bar's top; higher values are drawn at its colour
BAR_TICKS = [0, 0.1, 0.3, 0.6]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
MONTH_START_DAY = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
COS45 = numpy.cos(numpy.radians(45))

# Rebuilding the summary (--model)
LATITUDES = (24, 72)
BANDS = numpy.arange(LATITUDES[0], LATITUDES[1] + 1)
QUANTILES = (0.10, 0.25, 0.50, 0.75, 0.90)
UPSAMPLE = 4  # the latitude-week grid is smoothed this many times finer than 1 degree x 1 week
SIGMA = 1.0  # the smoothing: a Gaussian of 1 degree and 1 week (round the year)


def read_rows(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def gaussian(values, sigma, axis, wrap):
    half = int(numpy.ceil(3 * sigma))
    kernel = numpy.exp(-0.5 * (numpy.arange(-half, half + 1) / sigma) ** 2)
    kernel /= kernel.sum()
    pad = [(0, 0)] * values.ndim
    pad[axis] = (half, half)
    padded = numpy.pad(values, pad, mode="wrap" if wrap else "constant")
    return numpy.apply_along_axis(lambda line: numpy.convolve(line, kernel, mode="valid"), axis, padded)


def latitude_quantiles(weights):
    """Weekly quantiles of latitude from (bands x weeks) weights, smoothed on a finer grid; returns (quantiles x weeks)."""
    fine = numpy.kron(weights, numpy.ones((UPSAMPLE, UPSAMPLE)))
    known = numpy.ones_like(fine)
    for axis, wrap in ((0, False), (1, True)):
        fine = gaussian(fine, SIGMA * UPSAMPLE, axis, wrap)
        known = gaussian(known, SIGMA * UPSAMPLE, axis, wrap)
    smooth = numpy.nan_to_num(numpy.where(known > 0.35, fine / numpy.maximum(known, 1e-12), numpy.nan))
    latitudes = BANDS[0] + (numpy.arange(smooth.shape[0]) + 0.5) / UPSAMPLE
    edges = numpy.concatenate([[latitudes[0] - 0.5 / UPSAMPLE], latitudes + 0.5 / UPSAMPLE])
    out = numpy.full((len(QUANTILES), smooth.shape[1]), numpy.nan)
    for column in range(smooth.shape[1]):
        total = smooth[:, column].sum()
        if total > 0:
            cdf = numpy.concatenate([[0.0], numpy.cumsum(smooth[:, column]) / total])
            out[:, column] = numpy.interp(QUANTILES, cdf, edges)
    return out[:, UPSAMPLE // 2 :: UPSAMPLE]  # one value per week


def build_summary(model):
    """The figure's summary from a continental model folder's hub tables (hubs/<id>/detection_probabilities.npy)."""
    with open(DEFAULT_CATALOG, encoding="utf-8") as f:
        catalog = json.load(f)["hubs"]
    lat, lon, values = [], [], {MIGRANT: [], RESIDENT: []}
    for hub in catalog:
        folder = os.path.join(model, "hubs", hub["id"])
        if not os.path.exists(os.path.join(folder, "detection_probabilities.npy")):
            continue
        spots = read_rows(os.path.join(folder, "hotspots.csv"))
        names = [row["common_name"] for row in read_rows(os.path.join(folder, "species.csv"))]
        p = numpy.load(os.path.join(folder, "detection_probabilities.npy"), mmap_mode="r")
        lat.append(numpy.array([float(row["latitude"]) for row in spots]))
        lon.append(numpy.array([float(row["longitude"]) for row in spots]))
        for name in values:
            column = numpy.asarray(p[:, :, names.index(name)], dtype=float) if name in names else None
            values[name].append(column if column is not None else numpy.zeros((len(spots), 52)))
    lat, lon = numpy.concatenate(lat), numpy.concatenate(lon)
    bands = numpy.floor(lat).astype(int) - LATITUDES[0]
    summary = {"source": f"hub tables {os.path.basename(os.path.normpath(model))}, {len(lat):,} hotspots"}
    for name in values:
        p = numpy.concatenate(values[name])
        weights = numpy.zeros((len(BANDS) - 1, 52))
        for b in range(len(BANDS) - 1):
            if (bands == b).any():
                weights[b] = p[bands == b].sum(axis=0)
        q = latitude_quantiles(weights)
        summary.setdefault("latitude_quantiles", {})[name] = {
            "quantiles": list(QUANTILES),
            "by_week": [[None if numpy.isnan(v) else round(float(v), 2) for v in column] for column in q.T],
        }
    # the maps: per grid cell with hotspots, the migrant's mean probability over them in each map week
    keep = (lon >= MAP_BOX[0]) & (lon <= MAP_BOX[1]) & (lat >= MAP_BOX[2]) & (lat <= MAP_BOX[3])
    cells = numpy.floor(numpy.column_stack([lat[keep], lon[keep]]) / CELL).astype(int)
    p = numpy.concatenate(values[MIGRANT])[keep][:, MAP_WEEKS]
    unique, index = numpy.unique(cells, axis=0, return_inverse=True)
    mean = numpy.zeros((len(unique), len(MAP_WEEKS)))
    numpy.add.at(mean, index.ravel(), p)
    mean /= numpy.bincount(index.ravel())[:, None]
    summary["maps"] = {
        "species": MIGRANT,
        "weeks": MAP_WEEKS,
        "cell_degrees": CELL,
        "cells": [[int(a), int(b)] + [round(float(v), 3) for v in row] for (a, b), row in zip(unique, mean)],
    }
    return summary


def month_axis(ax):
    ax.set_xlim(0, 52)
    ax.set_xticks([d / 7.0 for d in MONTH_START_DAY], [])
    ax.set_xticks(
        [(d + e) / 14.0 for d, e in zip(MONTH_START_DAY, MONTH_START_DAY[1:] + [365])],
        [m if i % 3 == 0 else "" for i, m in enumerate(MONTHS)],
        minor=True,
    )
    ax.tick_params(axis="x", which="major", length=1.5, width=0.4)
    ax.tick_params(axis="x", which="minor", length=0, pad=1.5)


def draw_outline(ax, rings):
    patches = []
    for ring in rings:
        points = numpy.array(ring, dtype=float)
        patches.append(Polygon(numpy.column_stack([points[:, 0] * COS45, points[:, 1]]), closed=True))
    ax.add_collection(
        PatchCollection(patches, facecolor="none", edgecolor=fs.BORDER, linewidth=2 * fs.COAST + fs.SEAM, zorder=0)
    )
    ax.add_collection(
        PatchCollection(patches, facecolor=fs.GREY[0], edgecolor=fs.GREY[0], linewidth=fs.SEAM, zorder=0.5)
    )


def draw_map(ax, rings, cells, column, norm):
    draw_outline(ax, rings)
    lat = (cells[:, 0] + 0.5) * CELL
    lon = (cells[:, 1] + 0.5) * CELL
    values = cells[:, 2 + column]
    ax.scatter(lon * COS45, lat, s=0.5, c=fs.EMPTY, linewidths=0, rasterized=True, zorder=1)
    found = values >= FOUND
    order = numpy.argsort(values[found])  # the highest on top
    ax.scatter(
        (lon[found] * COS45)[order],
        lat[found][order],
        s=0.9,
        c=values[found][order],
        cmap=fs.MAP_CMAP,
        norm=norm,
        linewidths=0,
        rasterized=True,
        zorder=2,
    )
    ax.set_xlim(MAP_BOX[0] * COS45, MAP_BOX[1] * COS45)
    ax.set_ylim(*MAP_BOX[2:])
    ax.set_aspect("equal")
    ax.axis("off")


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=results.FIGURES)
    parser.add_argument(
        "--model", help="rebuild report/results/flyways/flyways.json from this model's hub tables first"
    )
    args = parser.parse_args(arguments)
    fs.apply_style()
    if args.model:
        summary = build_summary(args.model)
        with open(SUMMARY, "w", encoding="utf-8") as f:
            json.dump(summary, f, separators=(",", ":"))
        print("rebuilt", SUMMARY, "from", summary["source"])
    with open(SUMMARY, encoding="utf-8") as f:
        summary = json.load(f)
    with open(OUTLINE, encoding="utf-8") as f:
        rings = json.load(f)["rings"]

    fig = plt.figure(figsize=(fs.TEXT_WIDTH, 1.45))
    strip = fig.add_axes([0.075, 0.2, 0.185, 0.57])
    weeks = numpy.arange(52) + 0.5
    styles = {
        MIGRANT: dict(color=fs.BLUE[500], linestyle="-", band=fs.BLUE[100], label="Sandhill Crane"),
        RESIDENT: dict(color=fs.INK, linestyle=(0, (3, 1.5)), band=None, label="N. Cardinal"),
    }
    handles = []
    for name, style in styles.items():
        q = numpy.array(summary["latitude_quantiles"][name]["by_week"], dtype=float).T
        line = strip.plot(weeks, q[2], color=style["color"], linestyle=style["linestyle"], linewidth=1.0, zorder=3)[0]
        if style["band"]:
            strip.fill_between(weeks, q[1], q[3], color=style["band"], linewidth=0, zorder=1)
            handles.append(((Patch(color=style["band"], linewidth=0), line), style["label"]))
        else:
            handles.append((line, style["label"]))
        print(f"{name}: median latitude {numpy.nanmin(q[2]):.1f}-{numpy.nanmax(q[2]):.1f} N")
    for number, week in enumerate(MAP_WEEKS):
        strip.axvline(week + 0.5, color=fs.BORDER, linewidth=0.5, linestyle=(0, (2, 2)), zorder=2)
        strip.text(week + 0.5, 73, ["i", "ii", "iii"][number], ha="center", va="bottom", fontsize=fs.SMALL)
    month_axis(strip)
    strip.set_ylim(27, 72)
    strip.set_yticks([30, 50, 70])
    strip.set_ylabel("Latitude (°N)", labelpad=2)
    strip.tick_params(axis="y", pad=1.5)
    fs.panel_title(strip, "a", "Latitude over year", pad=10)
    strip.legend(
        [h for h, _ in handles],
        [label for _, label in handles],
        handler_map={tuple: HandlerTuple(ndivide=None, pad=0)},
        loc="upper left",
        bbox_to_anchor=(0.02, 1.0),
        frameon=False,
        fontsize=6.5,
        handlelength=1.6,
        handletextpad=0.4,
        labelspacing=0.15,
        borderaxespad=0.2,
    )

    cells = numpy.array(summary["maps"]["cells"], dtype=float)
    norm = matplotlib.colors.PowerNorm(fs.MAP_GAMMA, vmin=0, vmax=VMAX)
    map_width, gap, left = 0.19, 0.008, 0.29
    for column, title in enumerate(MAP_TITLES):
        ax = fig.add_axes([left + column * (map_width + gap), 0.05, map_width, 0.75])
        draw_map(ax, rings, cells, column, norm)
        ax.set_title(title, fontsize=fs.FONT_SIZE, pad=2, linespacing=1.0)

    bar_ax = fig.add_axes([0.9, 0.3, 0.018, 0.5])
    bar = fig.colorbar(plt.cm.ScalarMappable(cmap=fs.MAP_CMAP, norm=norm), cax=bar_ax)
    bar.set_ticks(BAR_TICKS, labels=["{:.2f}".format(t) for t in BAR_TICKS[:-1]] + ["≥{:.2f}".format(VMAX)])
    bar.outline.set_edgecolor(fs.LINE)
    bar.outline.set_linewidth(fs.LINE_WEIGHT)
    bar.ax.tick_params(length=0, pad=2)
    bar.ax.yaxis.set_label_position("right")
    bar.set_label("Detection prob.", labelpad=4, fontsize=fs.FONT_SIZE)
    # the "none" swatch under the bar: hotspots where the species is not found
    swatch = fig.add_axes([0.9, 0.12, 0.018, 0.1])
    swatch.set_facecolor(fs.EMPTY)
    swatch.set_xticks([])
    swatch.set_yticks([])
    for spine in swatch.spines.values():
        spine.set_visible(True)
        spine.set_edgecolor(fs.LINE)
        spine.set_linewidth(fs.LINE_WEIGHT)
    swatch.text(1.25, 0.5, "none", transform=swatch.transAxes, ha="left", va="center", fontsize=fs.FONT_SIZE)
    return fs.save(fig, args.out, "figure3")


if __name__ == "__main__":
    for path in main():
        print("wrote", path)
