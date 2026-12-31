# SPDX-License-Identifier: Apache-2.0
"""RV64 evidence for the merge, expanded inference and merged inference programs."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import os
from pathlib import Path

from .. import rv64
from ..bundle import publish_new, read_file
from ..ir import Graph, InvalidIR, fingerprint
from ..ir.codec import decode_json, encode_json
from ..ir.types import integer
from ..rv64.repository import create
from ..training.state import bind
from .bank import Bank
from .verify import AuditBudget, Case, compare, digest


FORMAT = "aigpu.adapters.native.v1"
RECORD = "equivalence.json"
LIMIT = 32 << 20
PHASES = ("materialize", "parallel", "deployed")


def _check(bank, inputs, oracle, tolerance, timeout_s, budget):
    if type(bank) is not Bank or type(budget) is not AuditBudget:
        raise InvalidIR("expected a loaded adapter and an audit budget")
    integer(timeout_s, "RV64 operation timeout", 1, 86400)
    for value in (oracle, tolerance):
        if type(value) is not rv64.Tolerance or value.equal_nan:
            raise InvalidIR("expected finite-output tolerances for oracle and merge comparison")
    budget.admit(bank.plan, 1)
    return bind(inputs, bank.plan.arguments, "native adapter arguments")


@dataclass(frozen=True, slots=True)
class Execution:
    phase: str
    graph_sha256: str
    module_sha256: str
    run_sha256: str
    inputs_sha256: str
    stages: int
    wmma_stages: int
    instructions: int
    final_cycles: int
    checks: tuple[rv64.Comparison, ...]

    def describe(self):
        return {
            "phase": self.phase, "graph_sha256": self.graph_sha256, "module_sha256": self.module_sha256,
            "run_sha256": self.run_sha256, "inputs_sha256": self.inputs_sha256,
            "stages": self.stages, "wmma_stages": self.wmma_stages, "instructions": self.instructions,
            "max_final_cycles": self.final_cycles, "reference": [c.describe() for c in self.checks],
        }


@dataclass(frozen=True, slots=True)
class NativeAudit:
    bank_sha256: str
    merged: Graph
    oracle: rv64.Tolerance
    tolerance: rv64.Tolerance
    executions: tuple[Execution, ...]
    comparison: Case

    @property
    def passed(self):
        return self.comparison.passed

    def describe(self):
        return {
            "format": FORMAT, "target": "simx-rv64", "bank_sha256": self.bank_sha256,
            "merged_graph_sha256": fingerprint(self.merged),
            "reference_tolerance": asdict(self.oracle), "merge_tolerance": asdict(self.tolerance),
            "executions": [item.describe() for item in self.executions],
            "comparison": self.comparison.describe(), "passed": self.passed,
        }

    def encoded(self):
        payload = encode_json(self.describe())
        if len(payload) > LIMIT:
            raise InvalidIR("adapter evidence manifest exceeds size limit")
        return payload

    @property
    def digest(self):
        return hashlib.sha256(self.encoded()).hexdigest()


def _pipeline(bank, inputs, oracle, tolerance, execute):
    """Use actual RV64 materialization to construct the deployed graph."""
    report = []

    def stage(phase, graph, args):
        module, result = execute(phase, graph, args)
        checked = rv64.compare_graph(graph, args, result.outputs, tolerance=oracle,
                                     limits=bank.plan.recipe.policy.limits)
        metrics = rv64.Profile(module, result).describe()
        record = Execution(phase, fingerprint(graph), module.digest(), result.digest(), digest(args),
                           len(module.plan.stages), sum(s.wmma is not None for s in module.plan.stages),
                           metrics["simx_total_instructions"], metrics["simx_max_final_cycles"], checked)
        report.append(record)
        return result.outputs

    weights = stage("materialize", bank.plan.merge, bank.values)
    merged = bank.plan.complete_merge(weights)
    branch = stage("parallel", bank.plan.inference, bank.inference_inputs(inputs))
    folded = stage("deployed", merged, inputs)
    check = compare(inputs, branch, folded, tolerance)
    return NativeAudit(bank.digest, merged, oracle, tolerance, tuple(report), check)


def run_native(bank, inputs, environment, directory, *, options=rv64.Options(), timeout_s=300,
               oracle=rv64.Tolerance(), tolerance=rv64.Tolerance(), budget=AuditBudget()):
    """Compile three RV64 modules and retain the individual launches for offline replay.

    A mismatch to an unscheduled oracle is an execution error. A
    mismatch of two individually valid models is a recorded negative
    equivalence result, suitable for investigating deployment drift.
    """
    data = _check(bank, inputs, oracle, tolerance, timeout_s, budget)
    if type(environment) is not rv64.Environment or type(options) is not rv64.Options:
        raise InvalidIR("expected RV64 environment and code generation options")
    root = create(directory)
    with rv64.Session(environment, build_timeout_s=timeout_s) as session:
        def execute(phase, graph, arguments):
            module = rv64.compile_native(graph, environment, options, timeout_s=timeout_s)
            module.write(root / (phase+"-module"))
            result = session.run(module, arguments, root / (phase+"-run"), timeout_s=timeout_s)
            return module, result

        outcome = _pipeline(bank, data, oracle, tolerance, execute)
    publish_new(root / RECORD, outcome.encoded())
    return outcome


def _read(directory, expected_sha256):
    root = Path(directory).absolute()
    if root != root.resolve(strict=True) or not root.is_dir():
        raise InvalidIR("expected an unambiguous adapter evidence directory")
    expected = {RECORD, *(p+s for p in PHASES for s in ("-module", "-run"))}
    with os.scandir(root) as files:
        for item in files:
            if item.name not in expected or item.is_symlink():
                raise InvalidIR("unexpected member of adapter evidence")
            expected.remove(item.name)
    if expected:
        raise InvalidIR("incomplete adapter evidence")
    raw = read_file(root / RECORD, limit=LIMIT)
    if type(expected_sha256) is not str or hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise InvalidIR("adapter run differs from pinned digest")
    data = decode_json(raw, limit=LIMIT)
    if type(data) is not dict or data.get("format") != FORMAT or data.get("target") != "simx-rv64":
        raise InvalidIR("expected native adapter evidence")
    phases = data.get("executions")
    if (type(phases) is not list or len(phases) != len(PHASES)
            or not all(type(p) is dict and p.get("phase") == name for p, name in zip(phases, PHASES))):
        raise InvalidIR("invalid adapter execution order")
    return root, raw, dict(zip(PHASES, phases, strict=True))


def replay_native(bank, inputs, directory, *, expected_sha256, timeout_s=300,
                  oracle=rv64.Tolerance(), tolerance=rv64.Tolerance(), budget=AuditBudget()):
    """Rebuild checks from recorded launches, including deployment of the recorded merge."""
    data = _check(bank, inputs, oracle, tolerance, timeout_s, budget)
    root, raw, records = _read(directory, expected_sha256)

    def execute(phase, graph, arguments):
        record = records[phase]
        if record.get("inputs_sha256") != digest(arguments) or record.get("graph_sha256") != fingerprint(graph):
            raise InvalidIR(f"{phase}: adapter evidence input or graph mismatch")
        module = rv64.Module.read(root / (phase+"-module"), expected_sha256=record.get("module_sha256"),
                                  timeout_s=timeout_s)
        if module.plan.source != graph:
            raise InvalidIR(f"{phase}: compiled module has a different source")
        result = rv64.read_run(module, arguments, root / (phase+"-run"),
                               expected_sha256=record.get("run_sha256"))
        return module, result

    outcome = _pipeline(bank, data, oracle, tolerance, execute)
    if outcome.encoded() != raw:
        raise InvalidIR("native adapter evidence disagrees with replay")
    return outcome
