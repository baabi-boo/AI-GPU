# SPDX-License-Identifier: Apache-2.0
"""Spatial geometry, training and implicit-GEMM scheduling for grouped convolutions."""

from .duality import Audit, AuditLimits, Balance, Triplet
from .gradient import gradient
from .mapping import Mapping, Order, Term
from .replay import Receipt, Replay, capture, replay
from .routes import Contribution, Edge, Route, cross_reference, explain, output_terms, packed_input
from .schedule import Candidate, Cost, Policy, Program, lower, search
from .signature import Direction, Problem
from .spatial import Axis, transpose_length
from .trace import Addresses, analyze, counts, requests
from .training import Gradients, Training, backward, training, transpose

__all__ = (
    "Audit", "AuditLimits", "Balance", "Triplet",
    "Addresses", "Axis", "Candidate", "Contribution", "Cost", "Direction", "Edge", "Gradients",
    "Mapping", "Order", "Policy", "Route", "analyze", "counts", "cross_reference", "explain",
    "output_terms", "packed_input", "requests",
    "Problem", "Program", "Receipt", "Replay", "Term", "Training", "backward", "capture",
    "gradient", "lower", "replay", "search", "training", "transpose", "transpose_length",
)
