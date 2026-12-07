"""The report figures' shared style: colours, fonts, line weights and a few drawing helpers.

Every figure script takes its colours from here, so the same thing has the same colour in every figure. Figures are drawn
at the NeurIPS text width (5.5 in) in Times, 8 pt (7 pt for notes inside a figure), with left and bottom spines only, and
saved as PDF (embedded fonts) and 300 dpi PNG.

Planners go from light to dark, weakest to strongest (greedy grey, paced greedy light blue, MCTS teal, receding horizon
navy), so they separate in greyscale; their 95% bands are the line's colour at BAND_ALPHA.
"""

import json
import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap

# One blue ramp and one grey ramp, light to dark, and one accent.
BLUE = {
    50: "#EEF3FD",
    100: "#C9D8F8",
    200: "#A3BDF3",
    300: "#81A3ED",
    400: "#5B81DB",
    500: "#3B5FBF",
    600: "#2B4A9C",
    700: "#1A2E6B",
}
GREY = {
    0: "#FFFFFF",
    50: "#EEEEEE",
    100: "#E6E6E6",
    300: "#BDBDBD",
    400: "#A6A6A6",
    600: "#666666",
    800: "#222222",
    900: "#000000",
}
TEAL = "#2A9D8F"

INK = GREY[900]  # all text
LINE = GREY[800]  # dark lines that are not a planner
BORDER = GREY[600]  # box outlines, coastlines, dashed guide lines
NO_DATA = GREY[50]  # the diagram's offline boxes, light separators
EMPTY = GREY[100]  # map hotspots without detections
ONLINE_FILL, ONLINE_EDGE = BLUE[50], BLUE[500]  # the diagram's online planner
ACTION = BLUE[600]  # the diagram's plan / birds-seen loop

PLANNER = {
    "Greedy": GREY[400],
    "Paced greedy": BLUE[200],
    "MCTS": TEAL,
    "Receding horizon": BLUE[700],
    "Ceiling": TEAL,
}
BAND_ALPHA = 0.12

# Fig. 1: the time of year, January light to December dark.
TIME_CMAP = LinearSegmentedColormap.from_list(
    "time_of_year", [BLUE[300], BLUE[400], BLUE[500], BLUE[600], BLUE[700]], N=512
)
# Fig. 3: detection probability on the maps, on a square-root scale; a detection is never near-white.
MAP_CMAP = LinearSegmentedColormap.from_list(
    "detection_map", [BLUE[200], BLUE[300], BLUE[400], BLUE[500], BLUE[600], BLUE[700]], N=512
)
MAP_GAMMA = 0.5

TEXT_WIDTH = 5.5  # inches
FONT_SIZE, SMALL = 8, 7
LINE_WEIGHT = 0.6  # axes and ticks (points)
DATA_LINE = 1.1  # planner lines (points)
DPI = 300
# The maps' outer edge: each country's outline drawn 2 * COAST + SEAM wide, then filled white with a SEAM-wide white edge,
# which hides the US-Canada border and leaves COAST of the coastline showing.
COAST, SEAM = 0.45, 0.5


def apply_style():
    matplotlib.rcParams.update(
        {
            "font.family": "serif",
            "font.serif": ["Times New Roman", "Times", "STIXGeneral", "DejaVu Serif"],
            "mathtext.fontset": "stix",
            "font.size": FONT_SIZE,
            "axes.labelsize": FONT_SIZE,
            "axes.titlesize": FONT_SIZE,
            "xtick.labelsize": FONT_SIZE,
            "ytick.labelsize": FONT_SIZE,
            "legend.fontsize": FONT_SIZE,
            "axes.linewidth": LINE_WEIGHT,
            "xtick.major.width": LINE_WEIGHT,
            "ytick.major.width": LINE_WEIGHT,
            "xtick.major.size": 2,
            "ytick.major.size": 2,
            "lines.linewidth": 1.0,
            "text.color": INK,
            "axes.labelcolor": INK,
            "xtick.color": INK,
            "ytick.color": INK,
            "axes.edgecolor": INK,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "pdf.fonttype": 42,
            "ps.fonttype": 42,
            "figure.facecolor": GREY[0],
            "axes.facecolor": GREY[0],
            "savefig.facecolor": GREY[0],
        }
    )


def panel_title(ax, letter, text, **kwargs):
    """Title a panel "(a) text" with a bold letter, flush left."""
    ax.set_title(r"$\bf{(" + letter + r")}$ " + text, loc="left", **kwargs)


def axis_break(ax, x, width=0.035, height=0.035):
    """Break the bottom spine at axes fraction x: a short gap with a slash on each side."""
    ax.plot([x - width / 2, x + width / 2], [0, 0], color=GREY[0], linewidth=3, transform=ax.transAxes, clip_on=False)
    for end in (x - width / 2, x + width / 2):
        ax.plot(
            [end - width / 4, end + width / 4],
            [-height, height],
            color=INK,
            linewidth=LINE_WEIGHT,
            transform=ax.transAxes,
            clip_on=False,
        )


def save(fig, out, name, data=None, bbox_inches=None):
    """Save fig as out/name.pdf and .png (and the plotted numbers as out/name.json); return the paths written."""
    os.makedirs(out, exist_ok=True)
    base = os.path.join(out, name)
    written = []
    for extension in ("pdf", "png"):
        fig.savefig(base + "." + extension, dpi=DPI, bbox_inches=bbox_inches)
        written.append(base + "." + extension)
    plt.close(fig)
    if data is not None:
        with open(base + ".json", "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        written.append(base + ".json")
    return written
