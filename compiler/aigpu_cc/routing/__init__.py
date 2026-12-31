# SPDX-License-Identifier: Apache-2.0
"""Explicitly routed TensorIR adapters with immutable resident slots and dynamic indices."""

from .archive import Archive, load_packages
from .batch import Batch, Batcher, Item
from .independence import Independence, prove
from .layout import BASE, Access, Control, Policy, Table
from .oracle import Budget, Cost, estimate, oracle
from .plan import Plan
from .request import Request, encode
from .resident import Model, Registry, Revision, StaleRevision
from .schedule import Completed, RunBudget, Schedule
from .verify import Check, check, execute, replay
from .workload import read_clients, read_request

__all__ = (
    "BASE", "Access", "Budget", "Check", "Control", "Cost", "Model", "Plan", "Policy",
    "Registry", "Request", "Revision", "StaleRevision", "Table", "check", "encode",
    "estimate", "execute", "oracle", "replay",
    "Batch", "Batcher", "Completed", "Independence", "Item", "Schedule", "prove",
    "Archive", "RunBudget", "load_packages", "read_clients", "read_request",
)
