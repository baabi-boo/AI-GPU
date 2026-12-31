# SPDX-License-Identifier: Apache-2.0
"""Check a routed workload against the independent interpreter and, optionally, RV64."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from types import MappingProxyType
from typing import Mapping

from .. import rv64
from ..adapters.verify import Case, compare
from ..ir import InvalidIR, Tensor
from .oracle import Budget, Cost, estimate, oracle
from .request import Request


@dataclass(frozen=True, slots=True)
class Check:
    request: Request = field(repr=False)
    cost: Cost
    selection: Case
    tolerance: rv64.Tolerance
    outputs: Mapping[str, Tensor] = field(repr=False)
    comparisons: tuple[rv64.Comparison, ...] = ()
    module_sha256: str | None = None
    run_sha256: str | None = None

    @property
    def passed(self):
        return self.selection.passed and all(item.passed for item in self.comparisons)

    def require(self):
        for item in (*self.selection.outputs, *self.comparisons):
            if not item.passed:
                raise ArithmeticError(f"{item.name}: routed result differs at {item.first_mismatch}")
        return self

    def describe(self):
        record = {
            "target": "reference" if self.module_sha256 is None else "simx-rv64",
            "request": self.request.describe(), "oracle": self.cost.describe(),
            "selection": self.selection.describe(), "tolerance": asdict(self.tolerance),
            "passed": self.passed,
        }
        if self.module_sha256 is not None:
            record.update(module_sha256=self.module_sha256, run_sha256=self.run_sha256,
                          packed_reference=[c.describe() for c in self.comparisons])
        return record


def _preflight(request, tolerance, budget, module=None):
    if type(tolerance) is not rv64.Tolerance or tolerance.equal_nan:
        raise InvalidIR("expected a finite-output comparison tolerance")
    cost = estimate(request, budget=budget)
    if module is not None and (type(module) is not rv64.Module or module.plan.source != request.graph):
        raise InvalidIR("native module does not implement this routing plan")
    return cost


def _complete(request, tolerance, budget, cost, module=None, result=None):
    expected = oracle(request, budget=budget)
    if module is None:
        actual = request.reference()
        comparisons = ()
    else:
        actual = result.outputs
        comparisons = rv64.compare_graph(request.graph, request.inputs, actual, tolerance=tolerance,
                                         limits=request.model.plan.policy.limits)
    selected = compare(request.inputs, expected, actual, tolerance)
    return Check(request, cost, selected, tolerance, MappingProxyType(dict(actual)), comparisons,
                 module.digest() if module is not None else None,
                 result.digest() if result is not None else None)


def check(request, *, tolerance=rv64.Tolerance(), budget=Budget()):
    """Compare the packed reference with independent original projections."""
    cost = _preflight(request, tolerance, budget)
    return _complete(request, tolerance, budget, cost)


def execute(request, module, session, directory, *, tolerance=rv64.Tolerance(), budget=Budget(),
            timeout_s=300):
    """Execute one real generic module using this snapshot's exact factor table inputs."""
    if type(session) is not rv64.Session or type(module) is not rv64.Module:
        raise InvalidIR("expected an open native session and a compiled routing module")
    cost = _preflight(request, tolerance, budget, module)
    result = session.run(module, request.inputs, directory, timeout_s=timeout_s)
    return _complete(request, tolerance, budget, cost, module, result)


def replay(request, module, directory, *, expected_sha256, tolerance=rv64.Tolerance(), budget=Budget()):
    """Replay the device protocol, original-bank selections and packed graph checks."""
    if type(expected_sha256) is not str or type(module) is not rv64.Module:
        raise InvalidIR("replay requires the compiled module and a pinned native run")
    cost = _preflight(request, tolerance, budget, module)
    result = rv64.read_run(module, request.inputs, directory, expected_sha256=expected_sha256)
    return _complete(request, tolerance, budget, cost, module, result)
