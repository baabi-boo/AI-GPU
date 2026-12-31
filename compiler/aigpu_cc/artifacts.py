# SPDX-License-Identifier: Apache-2.0
"""Run packages and offline replay against the original tensor graph."""

from __future__ import annotations

from dataclasses import dataclass, fields
import hashlib
import os
from pathlib import Path
import re
import tempfile
from typing import Mapping

from .bundle import Bundle, publish_new, read_file
from .codegen import DXAClient, Panels, execute_product
from .codegen.dxa import Identity, verify_receipt
from .ir import Graph, InvalidIR, Tensor
from .ir.codec import decode_json, encode_json, type_record
from .ir.types import MAX_ADDRESS, integer
from .passes import CapacityError
from .program import Execution, Target, Trace
from .reference import evaluate, evaluate_node


RUN_FORMAT = "aigpu.tensor-run.v1"


def read_inputs(graph: Graph, root: str | Path, *, limit: int = 256 << 20) -> dict[str, Tensor]:
    root = Path(root)
    integer(limit, "input budget", 1, MAX_ADDRESS)
    if sum(t.type.nbytes for t in graph.inputs) > limit:
        raise CapacityError("declared input bytes exceed read budget")
    if root.absolute() != root.resolve() or not root.is_dir():
        raise InvalidIR("expected an input directory without symlinks")
    result = {}
    for arg in graph.inputs:
        data = read_file(root / f"{arg.name}.bin", limit=arg.type.nbytes, exact=True)
        result[arg.name] = Tensor(arg.type, data)
    return result


def _inputs(graph: Graph, tensors: Mapping[str, Tensor]):
    return {
        arg.name: {
            "type": type_record(arg.type),
            "bytes": arg.type.nbytes,
            "sha256": tensors[arg.name].digest(),
        }
        for arg in graph.inputs
    }


def _publish(directory: Path, tensors: Mapping[str, Tensor], record: dict):
    report = encode_json(record)
    if len(report) > 64 << 20:
        raise InvalidIR("execution report exceeds 64 MiB")
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        stage = Path(temp) / "publish"
        stage.mkdir(mode=0o700)
        for name, tensor in tensors.items():
            publish_new(stage / f"{name}.bin", tensor.data)
        publish_new(stage / "report.json", report)
        stage.rename(directory / "outputs")


def run_bundle(bundle: Bundle, inputs: Mapping[str, Tensor], destination: str | Path, *,
               client: DXAClient | None = None, retain_traces: bool = False,
               timeout_s: int = 900, max_arena_bytes: int = 256 << 20) -> Execution:
    """Publish the result set in a single rename, after every operation succeeds."""
    graph = bundle.source
    supplied = dict(inputs)
    graph.bindings(supplied)
    destination = Path(destination).absolute()
    if destination.resolve() != destination:
        raise InvalidIR("ambiguous run destination")
    if client and destination.is_relative_to(client.model.parent):
        raise InvalidIR("run destination cannot be in the model directory")
    destination.mkdir(mode=0o700)
    kwargs = {}
    if client is not None:
        kwargs["directory"] = destination / "commands"
    try:
        execution = bundle.program.run(supplied, client=client, timeout_s=timeout_s,
                                       retain_traces=retain_traces, max_arena_bytes=max_arena_bytes,
                                       **kwargs)
        record = {
            "format": RUN_FORMAT,
            "outcome": "complete",
            "bundle_sha256": bundle.digest(),
            "inputs": _inputs(graph, supplied),
            "execution": execution.describe(),
        }
        _publish(destination, execution.outputs, record)
    except (OSError, ValueError, ArithmeticError, RuntimeError) as exc:
        failure = {"format": RUN_FORMAT, "outcome": "failed", "reason": str(exc)}
        publish_new(destination / "failure.json", encode_json(failure))
        raise
    return execution


def _same(expected, actual, role):
    try:
        if encode_json(expected) == encode_json(actual):
            return
    except (ValueError, RecursionError) as exc:
        raise InvalidIR(f"invalid {role}") from exc
    raise InvalidIR(f"{role} differs from replay")


def _identity(record) -> Identity:
    if (type(record) is not dict
            or set(record) != {field.name for field in fields(Identity)}
            or not all(type(v) is str and re.fullmatch("[a-f0-9]{64}", v) for v in record.values())):
        raise InvalidIR("invalid DXA identity")
    return Identity(**record)


class _Reader:
    def __init__(self, bundle: Bundle, directory: Path, identity: Identity):
        self.policy = bundle.program.options.dxa
        self.directory = directory
        self.identity = identity
        self.calls = []
        self.pairs = 0

    def __call__(self, pair: Panels) -> bytes:
        root = self.directory / f"call-{len(self.calls) + 1:05d}"
        shape = pair.launch.shape
        for filename, panel in (("A.i8", pair.left), ("B.i8", pair.right)):
            submitted = read_file(root / filename, limit=len(panel), exact=True)
            if panel != submitted:
                raise InvalidIR(f"{root.name}: {filename} differs from reconstructed operand")
        result = read_file(root / "C.i32le", limit=4 * shape.m * shape.n, exact=True)
        receipt = read_file(root / "receipt.json", limit=64 << 20)
        call = verify_receipt(receipt, result, pair, self.policy, self.identity, root.name)
        self.calls.append(call)
        self.pairs += call.pairs
        return result


@dataclass(frozen=True, slots=True)
class Verification:
    bundle_sha256: str
    report_sha256: str
    outputs: tuple[str, ...]
    bytes_compared: int
    calls: int
    pairs: int


def _replay(bundle: Bundle, inputs: dict[str, Tensor], location: Path, recorded: dict,
            max_arena_bytes: int) -> dict[str, Tensor]:
    program = bundle.program
    plan = program.scheduled.plan
    arena = plan.pack(inputs, max_bytes=max_arena_bytes)
    if type(recorded) is not dict or type(recorded.get("traces")) is not list:
        raise InvalidIR("missing execution traces")
    if len(recorded["traces"]) != len(program.steps):
        raise InvalidIR("wrong number of execution traces")
    reader = None
    if program.options.target == Target.DXA:
        reader = _Reader(bundle, location / "commands", _identity(recorded.get("identity")))
    traces = []
    for raw, step in zip(recorded["traces"], program.steps):
        if type(raw) is not dict:
            raise InvalidIR("bad execution trace")
        elapsed = integer(raw.get("elapsed_ns"), "elapsed_ns", 0, (1 << 63) - 1)
        node = step.node
        start = None
        calls = pairs = 0
        if step.placement == "view":
            result = plan.read(arena, node.name)
        else:
            args = tuple(plan.read(arena, name) for name in node.inputs)
            if step.product is not None:
                if reader is None:
                    raise InvalidIR("missing device identity")
                start = len(reader.calls) + 1
                old_pairs = reader.pairs
                result = execute_product(step.product, node, args, reader)
                calls = len(reader.calls) - start + 1
                pairs = reader.pairs - old_pairs
            else:
                result = evaluate_node(node, args, limits=program.options.limits)
            arena[plan.storage[node.name].span] = result.data
        traces.append(Trace(node.name, node.kind, step.placement, elapsed, start, calls, pairs, result.digest()))
    outputs = plan.unpack(arena)
    replay = Execution(outputs, tuple(traces), tuple(reader.calls) if reader else (),
                       reader.identity if reader else None, program.source_sha256,
                       program.digest(), program.options.target)
    _same(replay.describe(), recorded, "execution")
    return outputs


def verify_and_load(bundle: Bundle, inputs: Mapping[str, Tensor], destination: str | Path, *,
                    max_arena_bytes: int = 256 << 20) -> tuple[Verification, dict[str, Tensor]]:
    """Verify the report, replay all commands and return CPU-checked result bytes."""
    location = Path(destination).absolute()
    if os.path.lexists(location / "failure.json"):
        raise InvalidIR("run has a failure marker")
    supplied = dict(inputs)
    bundle.source.bindings(supplied)
    raw = read_file(location / "outputs/report.json", limit=64 << 20)
    record = decode_json(raw)
    if type(record) is not dict:
        raise InvalidIR("missing report")
    execution = record.pop("execution", None)
    _same({
        "format": RUN_FORMAT,
        "outcome": "complete",
        "bundle_sha256": bundle.digest(),
        "inputs": _inputs(bundle.source, supplied),
    }, record, "run header")
    replayed = _replay(bundle, supplied, location, execution, max_arena_bytes)
    expected = evaluate(bundle.source, supplied, limits=bundle.program.options.limits)
    total = 0
    for name, value in expected.items():
        stored = read_file(location / "outputs" / f"{name}.bin", limit=value.type.nbytes, exact=True)
        if replayed[name] != value or stored != value.data:
            raise InvalidIR(f"{name}: output differs from recomputed graph")
        total += len(stored)
    receipt = Verification(bundle.digest(), hashlib.sha256(raw).hexdigest(), bundle.source.outputs,
                           total, bundle.program.calls, bundle.program.pairs)
    return receipt, replayed


def verify_run(bundle: Bundle, inputs: Mapping[str, Tensor], destination: str | Path, *,
               max_arena_bytes: int = 256 << 20) -> Verification:
    """Check input bindings, stored command receipts, reconstruction and CPU output bytes."""
    return verify_and_load(bundle, inputs, destination, max_arena_bytes=max_arena_bytes)[0]
