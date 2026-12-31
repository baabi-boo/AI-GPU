# SPDX-License-Identifier: Apache-2.0
"""Measure the effect of materializing adapters at the original weight precision."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
from typing import Mapping

import numpy as np

from ..ir import Graph, InvalidIR, Tensor, fingerprint
from ..ir.codec import encode_json
from ..ir.types import MAX_ADDRESS, integer
from ..reference import evaluate
from ..rv64 import Comparison, Tolerance, compare_tensor
from ..training.state import bind
from .bank import Bank
from .lower import graph_work


def digest(values):
    return hashlib.sha256(encode_json({k: t.digest() for k, t in values.items()})).hexdigest()


def _finite(data):
    for key, value in data.items():
        if value.type.dtype.floating and not np.isfinite(value.array()).all():
            raise InvalidIR(f"{key}: merge equivalence requires finite results")


@dataclass(frozen=True, slots=True)
class Case:
    inputs_sha256: str
    outputs: tuple[Comparison, ...]

    @property
    def passed(self):
        return all(c.passed for c in self.outputs)

    @property
    def exact(self):
        return all(c.exact for c in self.outputs)

    @property
    def max_absolute(self):
        return max(c.max_absolute_finite for c in self.outputs)

    def describe(self):
        return {
            "inputs_sha256": self.inputs_sha256, "passed": self.passed, "exact": self.exact,
            "max_absolute": self.max_absolute, "outputs": [c.describe() for c in self.outputs],
        }


def compare(inputs: Mapping[str, Tensor], expanded, merged, tolerance):
    if type(tolerance) is not Tolerance or tolerance.equal_nan:
        raise InvalidIR("expected a finite-output comparison tolerance")
    if not expanded or expanded.keys() != merged.keys():
        raise InvalidIR("missing or inconsistent adapter results")
    _finite(expanded)
    _finite(merged)
    results = tuple(compare_tensor(key, expanded[key], merged[key], tolerance) for key in expanded)
    return Case(digest(inputs), results)


@dataclass(frozen=True, slots=True)
class Audit:
    bank_sha256: str
    merged: Graph = field(repr=False)
    tolerance: Tolerance
    cases: tuple[Case, ...]
    work: int

    @property
    def graph_sha256(self):
        return fingerprint(self.merged)

    @property
    def passed(self):
        return all(c.passed for c in self.cases)

    @property
    def exact(self):
        return all(c.exact for c in self.cases)

    @property
    def worst(self):
        return max(range(len(self.cases)), key=lambda i: self.cases[i].max_absolute)

    def require(self):
        for index, case in enumerate(self.cases):
            for item in case.outputs:
                if not item.passed:
                    raise ArithmeticError(f"merge differs at case {index} output {item.name} "
                                          f"index {item.first_mismatch}")
        return self

    def describe(self):
        return {
            "target": "reference", "bank_sha256": self.bank_sha256,
            "merged_graph_sha256": self.graph_sha256, "tolerance": asdict(self.tolerance),
            "passed": self.passed, "exact": self.exact, "work": self.work,
            "max_absolute": self.cases[self.worst].max_absolute, "worst_case": self.worst,
            "cases": [case.describe() for case in self.cases],
        }


@dataclass(frozen=True, slots=True)
class AuditBudget:
    max_cases: int = 256
    max_work: int = 1_000_000_000
    max_bytes: int = 512 << 20
    max_outputs: int = 8192

    def __post_init__(self):
        integer(self.max_cases, "audit cases", 1, 65536)
        integer(self.max_work, "audit work", 1, (1 << 63)-1)
        integer(self.max_bytes, "audit I/O", 1, MAX_ADDRESS)
        integer(self.max_outputs, "audit output comparisons", 1, 1 << 20)

    def admit(self, plan, count):
        integer(count, "number of audit cases", 1, self.max_cases)
        if count*len(plan.original.outputs) > self.max_outputs:
            raise InvalidIR("audit exceeds output count limit")
        io = sum(spec.nbytes for spec in plan.arguments.values())
        io += 2*sum(plan.original.types[k].nbytes for k in plan.original.outputs)
        if count*io+plan.parameter_bytes+sum(v.type.nbytes for v in plan.base.values()) > self.max_bytes:
            raise InvalidIR("audit exceeds aggregate I/O limit")
        work = graph_work(plan.merge)+count*(graph_work(plan.original)+graph_work(plan.inference))
        if work > self.max_work:
            raise InvalidIR("audit exceeds aggregate work limit")
        return work


def audit(bank, batches, *, tolerance=Tolerance(), budget=AuditBudget()):
    """Evaluate both graphs with the reference interpreter on each supplied input."""
    if type(bank) is not Bank or type(budget) is not AuditBudget or type(batches) not in (list, tuple):
        raise InvalidIR("expected adapter bank, audit budget and bounded case list")
    if type(tolerance) is not Tolerance or tolerance.equal_nan:
        raise InvalidIR("use a finite-output tolerance")
    plan = bank.plan
    limits = plan.recipe.policy.limits
    cost = budget.admit(plan, len(batches))
    arguments = plan.arguments
    requests = [bind(batch, arguments, "audit batch") for batch in batches]
    merged = bank.merge_reference()
    cases = []
    for request in requests:
        direct = bank.reference(request)
        combined = evaluate(merged, request, limits=limits)
        cases.append(compare(request, direct, combined, tolerance))
    return Audit(bank.digest, merged, tolerance, tuple(cases), cost)
