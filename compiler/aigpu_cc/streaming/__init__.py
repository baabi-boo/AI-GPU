# SPDX-License-Identifier: Apache-2.0
"""Windowed, out-of-core TensorIR contractions for host reference and SimX."""

from .comparison import Difference, compare
from .coverage import boundaries
from .execution import Kernel, Native, Quota, interpret
from .grid import Axis, Grid, Port, Tile
from .lowering import Update, Variant
from .plan import Plan
from .probes import Fiber, Observation, ProbeLimits, ProbeReport, Query, probe
from .receipt import Counters, Image, Progress, Receipt
from .request import parse, read_request, serialize, write_request
from .traffic import Demand, Exceeded, Export, IO, Limits, Traffic
from .verification import check

__all__ = (
    "Axis", "Counters", "Demand", "Exceeded", "Export", "Grid", "IO", "Image", "Kernel",
    "Limits", "Native", "Plan", "Port", "Progress", "Quota", "Receipt", "Tile", "Traffic",
    "Update", "Variant", "check", "interpret",
    "Fiber", "Observation", "ProbeLimits", "ProbeReport", "Query", "probe",
    "parse", "read_request", "serialize", "write_request",
    "Difference", "boundaries", "compare",
)
