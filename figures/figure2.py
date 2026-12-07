"""Fig. 2: Big Bird's two-level planner (Sec. 2).

Inputs feed the offline models (built once), which feed the online planner's continental and regional levels; the plan
goes out to the evaluation or the website and the birds seen come back. Colour by role: white for inputs, grey for the
offline models, blue for the online planner, outlined for the outputs. No data is read.

    python -m figures.figure2 [--out report/figures]
"""

import argparse

import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

from figures import results
from figures import style as fs

INK, BORDER = fs.INK, fs.BORDER
OFFLINE_FILL = fs.NO_DATA  # built once: neutral grey
ONLINE_FILL, ONLINE_EDGE = fs.ONLINE_FILL, fs.ONLINE_EDGE
LOOP = fs.ACTION  # the planner acting in the world
WIDTH, HEIGHT = fs.TEXT_WIDTH, 1.95  # inches


def box(ax, x, y, w, h, title, body="", fill="white", edge=BORDER, lw=0.75):
    """A rounded box with its title in bold and a line or two under it, centred."""
    ax.add_patch(
        FancyBboxPatch(
            (x, y),
            w,
            h,
            boxstyle="round,pad=0,rounding_size=0.045",
            facecolor=fill,
            edgecolor=edge,
            linewidth=lw,
            zorder=2,
        )
    )
    lines = body.count("\n") + 1 if body else 0
    centre = y + h / 2
    title_y = centre + (0.047 * lines if body else 0)
    ax.text(x + w / 2, title_y, title, ha="center", va="center", fontsize=7.5, fontweight="bold", color=INK, zorder=3)
    if body:
        ax.text(
            x + w / 2,
            title_y - 0.06 - 0.047 * lines,
            body,
            ha="center",
            va="center",
            fontsize=6.5,
            color=INK,
            zorder=3,
            linespacing=1.1,
        )


def arrow(ax, start, end, label=None, label_xy=None, dashed=False, color=INK, ha="center"):
    ax.add_patch(
        FancyArrowPatch(
            start,
            end,
            arrowstyle="-|>",
            mutation_scale=6,
            color=color,
            linewidth=0.75,
            linestyle=(0, (3, 2)) if dashed else "solid",
            shrinkA=0,
            shrinkB=0,
            zorder=4,
        )
    )
    if label:
        x, y = label_xy if label_xy else ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)
        ax.text(x, y, label, ha=ha, va="center", fontsize=6.3, color=INK, style="italic", zorder=5, linespacing=1.05)


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=results.FIGURES)
    args = parser.parse_args(arguments)
    fs.apply_style()

    fig = plt.figure(figsize=(WIDTH, HEIGHT))
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, WIDTH)
    ax.set_ylim(0, HEIGHT)
    ax.axis("off")

    # the columns (inches): inputs, offline, online planner, output; all share a top (TOP) and a bottom (BOTTOM)
    ix, iw = 0.03, 1.0
    ox, ow = 1.22, 1.08
    px, pw = 2.52, 1.55
    gx, gw = 4.52, 0.95  # the output group
    TOP, BOTTOM = HEIGHT - 0.2, 0.04
    for x, w, text in (
        (ix, iw, "Inputs"),
        (ox, ow, "Offline (built once)"),
        (px, pw, "Online planner"),
        (gx, gw, "Output"),
    ):
        ax.text(x + w / 2, HEIGHT - 0.09, text, ha="center", va="center", fontsize=fs.SMALL, color=INK, style="italic")

    # inputs: four rows from TOP to BOTTOM
    row_gap = 0.07
    row_h = (TOP - BOTTOM - 3 * row_gap) / 4
    rows = [TOP - row_h - k * (row_h + row_gap) for k in range(4)]
    box(ax, ix, rows[0], iw, row_h, "eBird checklists", "2016–2024")
    box(ax, ix, rows[1], iw, row_h, "Rare-bird alerts", "reports, re-reports")
    box(ax, ix, rows[2], iw, row_h, "Travel costs", "fares, lodging, cars")
    box(ax, ix, rows[3], iw, row_h, "Birder constraints", r"budget $B_0$, home," + "\ndate availability")

    # the offline models, level with the eBird and alert rows
    box(
        ax,
        ox,
        rows[0],
        ow,
        row_h,
        "Detection model",
        r"$p(h, w, s)$" + "\n" + r"hotspot $h$, week $w$, species $s$",
        fill=OFFLINE_FILL,
    )
    box(ax, ox, rows[1], ow, row_h, "Rare-bird stay model", "short- vs long-stayers", fill=OFFLINE_FILL)
    for y in rows[:2]:
        arrow(ax, (ix + iw, y + row_h / 2), (ox, y + row_h / 2))

    # the online planner: one dashed container with the two levels in it
    ax.add_patch(
        FancyBboxPatch(
            (px, BOTTOM),
            pw,
            TOP - BOTTOM,
            boxstyle="round,pad=0,rounding_size=0.06",
            facecolor="white",
            edgecolor=ONLINE_EDGE,
            linewidth=0.75,
            linestyle=(0, (4, 2)),
            zorder=1,
        )
    )
    lx, lw_ = px + 0.08, pw - 0.16
    h_level = 0.5
    y_continental = TOP - 0.06 - h_level
    y_regional = BOTTOM + 0.06
    box(
        ax,
        lx,
        y_continental,
        lw_,
        h_level,
        "Continental level",
        "after each stay: which hub\nnext, and for how long",
        fill=ONLINE_FILL,
        edge=ONLINE_EDGE,
        lw=0.9,
    )
    box(
        ax,
        lx,
        y_regional,
        lw_,
        h_level,
        "Regional level",
        "each evening: which hotspots\nfor the next outing",
        fill=ONLINE_FILL,
        edge=ONLINE_EDGE,
        lw=0.9,
    )
    middle = (y_continental + y_regional + h_level) / 2
    arrow(
        ax,
        (lx + lw_ * 0.25, y_continental),
        (lx + lw_ * 0.25, y_regional + h_level),
        r"hub, days, $f_s$",
        label_xy=(lx + lw_ * 0.25 + 0.04, middle),
        ha="left",
    )
    arrow(
        ax,
        (lx + lw_ * 0.8, y_regional + h_level),
        (lx + lw_ * 0.8, y_continental),
        "seen",
        dashed=True,
        label_xy=(lx + lw_ * 0.8 + 0.04, middle),
        ha="left",
    )

    # inputs and the offline models into the planner
    for k, y in enumerate(rows):
        arrow(ax, ((ox + ow) if k < 2 else (ix + iw), y + row_h / 2), (px, y + row_h / 2))

    # the outputs, in a loop with the whole planner: the plan goes out, the birds seen come back
    ax.add_patch(
        FancyBboxPatch(
            (gx, BOTTOM),
            gw,
            TOP - BOTTOM,
            boxstyle="round,pad=0,rounding_size=0.06",
            facecolor="white",
            edgecolor=BORDER,
            linewidth=0.75,
            linestyle=(0, (4, 2)),
            zorder=1,
        )
    )
    ux, uw = gx + 0.07, gw - 0.14
    box(ax, ux, y_continental, uw, h_level, "Evaluation", "held-out 2025\nsimulation")
    box(ax, ux, y_regional, uw, h_level, "Website", "interactive\ntrip planner")
    y_plan, y_seen = middle + 0.06, middle - 0.06
    arrow(ax, (px + pw, y_plan), (gx, y_plan), "plan", label_xy=((px + pw + gx) / 2, y_plan + 0.065), color=LOOP)
    arrow(
        ax,
        (gx, y_seen),
        (px + pw, y_seen),
        "birds seen",
        label_xy=((px + pw + gx) / 2, y_seen - 0.065),
        dashed=True,
        color=LOOP,
    )

    return fs.save(fig, args.out, "figure2")


if __name__ == "__main__":
    for path in main():
        print("wrote", path)
