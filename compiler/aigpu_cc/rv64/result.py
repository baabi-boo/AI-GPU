# SPDX-License-Identifier: Apache-2.0
"""Checked native result sets. Device readback and CPU comparison are separate operations."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
from types import MappingProxyType
from typing import Mapping

from ..ir import InvalidIR, Tensor
from ..ir.codec import decode_json, type_record
from ..passes import CapacityError
from ..reference import Limits
from .artifact import Module
from .build import sha256
from .compare import Comparison, Tolerance, compare_graph
from .metrics import (
    Metrics, Progress, completion_bytes, decode_metrics, decode_progress, metrics_bytes,
)
from .plan import MAX_ARENA, Plan, TARGET
from .repository import MAX_FILES, MAX_MANIFEST, collect, manifest_bytes


RUN_FORMAT = "aigpu.simx-rv64.run.v1"
RUN_MANIFEST = "run.json"
MAX_LOG = 4 << 20


def result_limits(plan: Plan) -> dict[str, int]:
    arena = plan.scheduled.plan.nbytes
    result = {
        "initial.bin": arena,
        "launch.bin": len(plan.descriptor()),
        "returned.bin": arena,
        "metrics.bin": metrics_bytes(plan),
        "done.bin": completion_bytes(plan),
        "runner-build.log": MAX_LOG,
        "simx.log": MAX_LOG,
        "ramulator.stats.log": MAX_LOG,
    }
    outputs = {f"outputs/{name}.bin": plan.graph.types[name].nbytes for name in plan.graph.outputs}
    if len(outputs) + len(result) + 1 > MAX_FILES or sum(outputs.values()) > MAX_ARENA:
        raise CapacityError("RV64 result set exceeds output file or byte budget")
    result.update(outputs)
    return result


def _unchanged(plan: Plan, initial: bytes, actual: bytes):
    """Disallow modifications outside the union of stage output intervals."""
    allocation = plan.scheduled.plan
    if len(initial) != allocation.nbytes or len(actual) != allocation.nbytes:
        raise InvalidIR("unexpected readback extent")
    intervals = []
    for stage in plan.stages:
        slot = allocation.storage[stage.operation.name]
        intervals.append((slot.offset, slot.end))
    cursor = 0
    before = memoryview(initial)
    after = memoryview(actual)
    for start, end in sorted(intervals) + [(allocation.nbytes, allocation.nbytes)]:
        if cursor < start and before[cursor:start] != after[cursor:start]:
            raise InvalidIR(f"readback modified bytes outside output storage in [{cursor}, {start})")
        cursor = max(cursor, end)


def _tensor_record(tensor: Tensor) -> dict:
    return {"type": type_record(tensor.type), "sha256": tensor.digest()}


@dataclass(frozen=True, slots=True)
class Result:
    outputs: Mapping[str, Tensor]
    metrics: Metrics
    progress: Progress
    manifest: bytes = field(repr=False)

    def digest(self) -> str:
        return sha256(self.manifest)

    def describe(self) -> dict:
        return decode_json(self.manifest, limit=MAX_MANIFEST)


def finalize(module: Module, supplied: Mapping[str, Tensor], files: dict[str, bytes],
             runner_sha256: str) -> Result:
    """Validate a complete invocation and add checked output files to the evidence set."""
    if type(runner_sha256) is not str or not re.fullmatch("[a-f0-9]{64}", runner_sha256):
        raise InvalidIR("invalid runner digest")
    plan = module.plan
    if files["launch.bin"] != plan.descriptor():
        raise InvalidIR("run used an unexpected launch descriptor")
    metrics = decode_metrics(plan, module.image, files["metrics.bin"])
    progress = decode_progress(plan, files["done.bin"])
    if progress.failures:
        raise InvalidIR("a faulting invocation cannot produce a result set")
    _unchanged(plan, files["initial.bin"], files["returned.bin"])
    outputs = plan.scheduled.plan.unpack(files["returned.bin"])
    for name, value in outputs.items():
        path = f"outputs/{name}.bin"
        if files.setdefault(path, value.data) != value.data:
            raise InvalidIR(f"{name}: output file differs from device readback")
    limits = result_limits(plan)
    if set(limits) != set(files) or any(len(files[name]) > n for name, n in limits.items()):
        raise InvalidIR("inconsistent result file set")
    content = {
        "target": TARGET,
        "outcome": "device-complete",
        "module_sha256": module.digest(),
        "runner_sha256": runner_sha256,
        "identity_sha256": module.identity.digest(),
        "inputs": {key: _tensor_record(value) for key, value in supplied.items()},
        "outputs": {key: _tensor_record(value) for key, value in outputs.items()},
        "progress": progress.describe(),
        "metrics": metrics.describe(),
    }
    raw = manifest_bytes(RUN_FORMAT, files, content)
    return Result(MappingProxyType(outputs), metrics, progress, raw)


def read_run(module: Module, inputs: Mapping[str, Tensor], directory: str | Path, *,
             expected_sha256: str | None = None) -> Result:
    """Replay the device protocol checks against an externally supplied input mapping."""
    supplied = dict(inputs)
    plan = module.plan
    limits = result_limits(plan)
    initial = plan.scheduled.plan.pack(supplied)
    files, record, content = collect(directory, RUN_MANIFEST, RUN_FORMAT, limits,
                                     expected_sha256=expected_sha256)
    if files["initial.bin"] != initial:
        raise InvalidIR("initial arena differs from current input bindings")
    result = finalize(module, supplied, files, content.get("runner_sha256"))
    if result.manifest != record:
        raise InvalidIR("run differs from its checked device transcript")
    return result


@dataclass(frozen=True, slots=True)
class Verified:
    result: Result
    comparisons: tuple[Comparison, ...]
    tolerance: Tolerance

    def describe(self) -> dict:
        return {
            "run_sha256": self.result.digest(),
            "reference": "original-tensor-ir",
            "tolerance": {
                "rtol": self.tolerance.rtol,
                "atol": self.tolerance.atol,
                "equal_nan": self.tolerance.equal_nan,
            },
            "comparisons": [c.describe() for c in self.comparisons],
        }


def verify_run(module: Module, inputs: Mapping[str, Tensor], directory: str | Path, *,
               expected_sha256: str | None = None, tolerance: Tolerance = Tolerance(),
               limits: Limits = Limits()) -> Verified:
    """Check the archived launch and compare every output with independent evaluation."""
    supplied = dict(inputs)
    result = read_run(module, supplied, directory, expected_sha256=expected_sha256)
    comparisons = compare_graph(module.plan.source, supplied, result.outputs, tolerance, limits=limits)
    return Verified(result, comparisons, tolerance)
