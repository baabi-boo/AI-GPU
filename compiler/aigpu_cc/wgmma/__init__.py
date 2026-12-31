# SPDX-License-Identifier: Apache-2.0
"""Dense warp-group matrix programs for eight-lane B2 compute tiles."""

from .assembly import disassemble, listing
from .balance import Balance, Work, balance
from .boundary import Boundary, LocalImage, Selection, Update, register_bank, register_bytes
from .evidence import Destination, Differential, Verification, compare, decode, digest, encode, verify
from .fetch import Demand, Fetch, Refill
from .grid import Grid, Owner, Task
from .instruction import Descriptor, Instruction, MicroOp, Source
from .numerics import Accumulation, Slice, inspect_dot
from .pipeline import Action, Event, Operation, Pipeline
from .planner import Cost, Policy, Program, Trial, lower
from .replay import Replay, ReplayLimits, Traffic, capture, replay
from .routes import Local, Route, Term, Word, Writer, explain, local, source, writer
from .storage import Binding, Order, Service, Storage
from .trace import Analysis, analyze, counts, requests
from .warp import Capture, Inputs, Payload, Registers


__all__ = (
    "Action", "Binding", "Cost", "Demand", "Descriptor", "Event", "Fetch", "Grid", "Instruction",
    "MicroOp", "Operation", "Order", "Owner", "Pipeline", "Policy", "Program", "Service", "Source",
    "Storage", "Task", "Trial", "lower",
    "Accumulation", "Analysis", "Balance", "Capture", "Inputs", "Local", "Payload", "Refill",
    "Registers", "Replay", "ReplayLimits", "Route", "Slice", "Term", "Traffic", "Word", "Work",
    "Boundary", "LocalImage", "Selection", "Update", "register_bank", "register_bytes",
    "Destination", "Differential", "Verification", "compare", "decode", "digest", "encode", "verify",
    "Writer", "analyze", "balance", "capture", "counts", "disassemble", "explain", "inspect_dot",
    "listing", "local", "replay", "requests", "source", "writer",
)
