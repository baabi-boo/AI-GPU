# SPDX-License-Identifier: Apache-2.0
"""Structured 2:4 row packing and native sparse warp contractions."""

from .calibration import Admission, Fit, FitPolicy, calibrate
from .codec import Mode, Packed, pack, select
from .convert import Conversion, Projection, Side
from .fragments import Fragment, Issue, Step
from .geometry import Geometry, PATTERNS, alternatives, compressed_length, positions
from .instruction import Instruction, Load, MicroOp, logical, micro_ops, physical, words
from .metadata import Location, Packet, locate, origin
from .problem import Problem
from .reference import execute
from .replay import Receipt, Replay, capture, compare, replay
from .routes import Field, Route, Selector, Transfer, Window, Writer, explain
from .schedule import Cost, Grid, Panel, Program, Storage, Task, lower, search
from .trace import Addresses, Counts, analyze, requests

__all__ = (
    "Admission", "Conversion", "Fit", "FitPolicy", "Projection", "Side", "calibrate",
    "Addresses", "Counts", "Field", "Route", "Selector", "Transfer", "Window", "Writer",
    "analyze", "explain", "requests",
    "Cost", "Fragment", "Geometry", "Grid", "Instruction", "Issue", "Load", "Location", "MicroOp",
    "Mode", "PATTERNS", "Packed", "Packet", "Panel", "Problem", "Program", "Receipt", "Replay",
    "Step", "Storage", "Task", "alternatives", "capture", "compare", "compressed_length", "execute",
    "locate", "logical", "lower", "micro_ops", "origin", "pack", "physical", "positions", "replay",
    "search", "select", "words",
)
