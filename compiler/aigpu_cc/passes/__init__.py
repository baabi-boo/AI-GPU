# SPDX-License-Identifier: Apache-2.0
"""Verified transformations and arena planning for TensorIR."""

from .liveness import Lifetime, Pressure, StoragePolicy, lifetimes, pressure, view_displacement
from .memory import CapacityError, MemoryPlan, Slot, plan_memory
from .optimize import Change, Optimization, Optimized, fold_constants, optimize
from .rewrite import (
    canonicalize, common_subexpressions, eliminate_dead, fold_transposes, fuse_epilogues,
)
from .scheduling import Scheduled, ScheduleTrial, depth_first, greedy, schedule

__all__ = (
    "CapacityError", "Change", "Lifetime", "MemoryPlan", "Optimization", "Optimized",
    "Pressure", "ScheduleTrial", "Scheduled", "Slot", "StoragePolicy", "canonicalize",
    "common_subexpressions", "depth_first", "eliminate_dead", "fold_constants",
    "fold_transposes", "fuse_epilogues", "greedy", "lifetimes", "optimize", "plan_memory",
    "pressure", "schedule", "view_displacement",
)
