"""Rebuild every figure of the report and print Table D1, from the saved results in report/results/.

Nothing is simulated and no eBird data is read. Figures 1-5 go to --out, the appendix figures to --out/appendix_figures.

    python -m figures.make_all [--out report/figures]
"""

import argparse
import os

from figures import (
    appendix_calibration,
    appendix_mixture,
    appendix_real_lists,
    appendix_trust,
    figure1,
    figure2,
    figure3,
    figure4,
    figure5,
    results,
    table_d1,
)

FIGURES = [figure1, figure2, figure3, figure4, figure5]
APPENDIX = [appendix_trust, appendix_calibration, appendix_mixture, appendix_real_lists]


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=results.FIGURES)
    args = parser.parse_args(arguments)
    written = []
    for module in FIGURES:
        print(f"\n{module.__name__}")
        written += module.main(["--out", args.out])
    for module in APPENDIX:
        print(f"\n{module.__name__}")
        written += module.main(["--out", os.path.join(args.out, "appendix_figures")])
    print("\nTable D1")
    table_d1.main([])
    print("\nwrote:")
    for path in written:
        print(" ", path)


if __name__ == "__main__":
    main()
