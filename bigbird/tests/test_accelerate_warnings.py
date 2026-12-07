"""The matmul warnings bigbird/__init__.py silences.

On numpy built with Apple's Accelerate, "... encountered in matmul" warnings from the project's own modules (bigbird,
pipeline) are dropped; any other warning, and the same one from outside them, still shows. On any other BLAS nothing is
dropped. Runs in a fresh interpreter, without pytest's own warning filters.
"""

import subprocess
import sys

import bigbird

WARN = """
import warnings, bigbird
for message, module in [("divide by zero encountered in matmul", "bigbird.outings"),
                        ("overflow encountered in matmul", "bigbird.continental.planner"),
                        ("divide by zero encountered in matmul", "pipeline.build_hub_tables"),
                        ("divide by zero encountered in matmul", "numpy.linalg.other"),
                        ("divide by zero encountered in divide", "bigbird.outings")]:
    warnings.warn_explicit(message, RuntimeWarning, module.replace(".", "/") + ".py", 1, module=module)
"""


def test_only_bigbirds_matmul_warnings_are_dropped_and_only_on_accelerate():
    shown = subprocess.run([sys.executable, "-c", WARN], capture_output=True, text=True, check=True).stderr
    assert "numpy/linalg/other.py" in shown  # outside the project: kept
    assert "encountered in divide" in shown  # not a matmul: kept
    dropped = bigbird._blas_is_accelerate()
    assert ("bigbird/outings.py:1: RuntimeWarning: divide by zero encountered in matmul" in shown) != dropped
    assert ("overflow encountered in matmul" in shown) != dropped
    assert ("pipeline/build_hub_tables.py" in shown) != dropped
