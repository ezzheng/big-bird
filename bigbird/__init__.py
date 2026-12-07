"""Big Bird: a planner for a birding Big Year (the library behind the terminal tool and the website).

Regional level: ``inputs`` (profile, detection tables, road times), ``situation`` (the date, year list, money and
alerts), ``outings`` (the outings to choose from), ``alerts`` (rare-bird belief, Eq. 1) and ``planner`` (the plan value,
Eq. 2, and the receding-horizon planner). ``continental`` plans the year as stays at hubs. ``screens`` and ``wording``
turn plans into what the birder reads; ``recommend`` is the terminal tool and ``website`` the website. Nothing here
imports ``experiments`` or ``pipeline``.

numpy built on Apple's Accelerate raises spurious "divide by zero / overflow / invalid value encountered in matmul"
warnings for products of finite numbers, because its kernels leave the floating-point flags set. They are silenced only
on Accelerate, only for matmul, and only in this project's modules; a real inf or nan still shows in the results.
"""

import warnings as _warnings

import numpy as _numpy


def _blas_is_accelerate():
    try:
        return _numpy.show_config(mode="dicts")["Build Dependencies"]["blas"]["name"] == "accelerate"
    except Exception:  # an older numpy, or no build information: keep every warning
        return False


ACCELERATE_MATMUL_WARNINGS = r"(divide by zero|overflow|invalid value) encountered in matmul"
if _blas_is_accelerate():
    _warnings.filterwarnings(
        "ignore",
        message=ACCELERATE_MATMUL_WARNINGS,
        category=RuntimeWarning,
        module=r"(bigbird|pipeline|experiments|figures)(\.|$)",
    )
