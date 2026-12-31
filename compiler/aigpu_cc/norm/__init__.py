# SPDX-License-Identifier: Apache-2.0
"""Typed normalization, residual fusion and scale-aware row scheduling."""

from .signature import Algorithm, Bundle, Output, Problem


_EXPORTS = {
    "arithmetic": ("Moments", "Reduction", "encode", "execute", "inspect_sum", "moments", "normalize"),
    "fusion": ("Fusion", "Match", "fuse", "optimize", "split"),
    "planner": ("Candidate", "Cost", "Policy", "Program", "Rejection", "Search", "Traffic", "lower", "search"),
    "precision": ("Errors", "Example", "Study", "Trial", "isolate", "study"),
    "routes": ("Access", "Addresses", "Destination", "Field", "Route", "destination", "explain", "roles"),
    "schedule": ("Cache", "Cell", "Event", "Grid", "Group", "Phase", "Storage", "Task", "events"),
    "screening": ("Measurements", "Mode", "Ranking", "Screening", "ScreeningLimits",
                  "Summary", "Thresholds", "Worst", "screen"),
    "trace": ("Counts", "analyze", "counts", "requests"),
}

__all__ = ("Algorithm", "Bundle", "Output", "Problem", *(name for keys in _EXPORTS.values() for name in keys))


def __getattr__(name):
    # Static graph inference stays independent of NumPy. Importing
    # the numerical interpreter or a scheduling pass opts in to it.
    from importlib import import_module

    for module, keys in _EXPORTS.items():
        if name in keys:
            source = import_module(f".{module}", __name__)
            for key in keys:
                globals()[key] = getattr(source, key)
            return globals()[name]
    raise AttributeError(name)
