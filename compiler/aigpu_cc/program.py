# SPDX-License-Identifier: Apache-2.0
"""Compile TensorIR to an explicitly placed serial execution plan."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path
import time
from types import MappingProxyType
from typing import Mapping

from .codegen import Call, DXAClient, DXAPolicy, DeviceError, TilePlan, execute_product, lower_product
from .codegen.dxa import Identity, Invocation
from .ir import Graph, InvalidIR, Node, Tensor, fingerprint
from .ir.infer import KINDS
from .ir.types import MAX_ADDRESS, check_name, integer
from .passes import (
    CapacityError, Change, Optimization, Scheduled, StoragePolicy, optimize, schedule,
)
from .reference import Limits, evaluate_node


class Target(str, Enum):
    REFERENCE = "reference"
    DXA = "dxa"


@dataclass(frozen=True, slots=True)
class Options:
    target: Target
    host_ops: tuple[str, ...] = ()
    optimization: Optimization = Optimization()
    storage: StoragePolicy = StoragePolicy()
    limits: Limits = Limits()
    dxa: DXAPolicy = DXAPolicy()
    schedules: tuple[str, ...] = ("source", "depth_first", "greedy")

    def __post_init__(self):
        try:
            object.__setattr__(self, "target", Target(self.target))
        except (ValueError, TypeError) as exc:
            raise InvalidIR(f"unknown compiler target {self.target!r}") from exc
        for name, cls in (("optimization", Optimization), ("storage", StoragePolicy),
                          ("limits", Limits), ("dxa", DXAPolicy)):
            if type(getattr(self, name)) is not cls:
                raise InvalidIR(f"expected {name} parameters of type {cls.__name__}")
        for name in ("host_ops", "schedules"):
            values = getattr(self, name)
            if type(values) is not tuple:
                raise InvalidIR(f"expected a tuple for {name}")
            for value in values:
                check_name(value, name)
            if len(set(values)) != len(values):
                raise InvalidIR(f"duplicate {name}")
        if self.target == Target.REFERENCE:
            if self.host_ops or self.dxa != DXAPolicy():
                raise InvalidIR("DXA policy and host operator permissions require a DXA target")
        elif {"matmul", "conv2d"} & set(self.host_ops):
            raise InvalidIR("DXA matrix and convolution products may not execute on the host")
        elif set(self.host_ops) - KINDS:
            raise InvalidIR(f"unknown host operator {min(set(self.host_ops) - KINDS)!r}")


@dataclass(frozen=True, slots=True)
class Step:
    node: Node
    placement: str
    product: TilePlan | None = None
    epilogue: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Trace:
    output: str
    op: str
    placement: str
    elapsed_ns: int
    first_call: int | None
    calls: int
    pairs: int
    result_sha256: str


@dataclass(frozen=True, slots=True)
class Execution:
    outputs: Mapping[str, Tensor]
    traces: tuple[Trace, ...]
    calls: tuple[Call, ...]
    identity: Identity | None
    source_sha256: str
    program_sha256: str
    target: Target

    def describe(self) -> dict:
        return {
            "format": "aigpu.execution.v1",
            "target": self.target.value,
            "source_sha256": self.source_sha256,
            "program_sha256": self.program_sha256,
            "identity": asdict(self.identity) if self.identity else None,
            "traces": [asdict(step) for step in self.traces],
            "calls": [asdict(call) for call in self.calls],
            "outputs": {name: {"bytes": t.type.nbytes, "sha256": t.digest()}
                        for name, t in self.outputs.items()},
        }


def _placement(scheduled: Scheduled, options: Options) -> tuple[Step, ...]:
    memory = scheduled.plan
    graph = memory.graph
    options.limits.check(graph)
    steps = []
    calls = pairs = 0
    permissions = set(options.host_ops)
    for node in graph.nodes:
        if not memory.storage[node.name].lifetime.owns_storage:
            steps.append(Step(node, "view"))
        elif options.target == Target.REFERENCE:
            steps.append(Step(node, "reference"))
        elif node.kind in ("matmul", "conv2d"):
            epilogue = []
            if len(node.inputs) == 3:
                epilogue.append("add")
            activation = node.options["activation"]
            if activation != "none":
                epilogue.append(activation)
            missing = set(epilogue).difference(permissions)
            if missing:
                raise InvalidIR(f"{node.name}: authorize host epilogue operators {sorted(missing)}")
            product = lower_product(graph, node, options.dxa)
            calls += product.calls
            pairs += product.pairs
            if calls > options.dxa.max_calls or pairs > options.dxa.max_pairs:
                raise CapacityError(f"{node.name}: graph exceeds aggregate DXA command or pair budget")
            steps.append(Step(node, "dxa", product, tuple(epilogue)))
        elif node.kind in permissions:
            steps.append(Step(node, "host"))
        else:
            raise InvalidIR(f"{node.name}: {node.kind} requires explicit host authorization")
    if options.target == Target.DXA and not calls:
        raise InvalidIR("DXA program has no live device products")
    return tuple(steps)


@dataclass(frozen=True, slots=True)
class Program:
    source_sha256: str
    options: Options
    scheduled: Scheduled
    changes: tuple[Change, ...]
    steps: tuple[Step, ...]

    def __post_init__(self):
        if type(self.options) is not Options or type(self.scheduled) is not Scheduled:
            raise InvalidIR("invalid compiler plan")
        if self.scheduled.plan.policy != self.options.storage:
            raise InvalidIR("memory plan uses different storage parameters")
        if self.steps != _placement(self.scheduled, self.options):
            raise InvalidIR("instruction stream differs from checked placement")

    @property
    def graph(self) -> Graph:
        return self.scheduled.plan.graph

    @property
    def calls(self) -> int:
        return sum(s.product.calls for s in self.steps if s.product)

    @property
    def pairs(self) -> int:
        return sum(s.product.pairs for s in self.steps if s.product)

    def describe(self) -> dict:
        return {
            "format": "aigpu.execution-plan.v1",
            "name": self.graph.name,
            "target": self.options.target.value,
            "source_sha256": self.source_sha256,
            "scheduled_graph_sha256": fingerprint(self.graph),
            "options": asdict(self.options),
            "schedule": self.scheduled.strategy,
            "trials": [asdict(t) for t in self.scheduled.trials],
            "memory": self.scheduled.plan.describe(),
            "transforms": [asdict(t) for t in self.changes],
            "calls": self.calls,
            "pairs": self.pairs,
            "steps": [
                {
                    "output": step.node.name,
                    "op": step.node.kind,
                    "inputs": list(step.node.inputs),
                    "placement": step.placement,
                    "host_epilogue": list(step.epilogue),
                    "product": step.product.describe() if step.product else None,
                }
                for step in self.steps
            ],
        }

    def digest(self) -> str:
        from hashlib import sha256
        from .ir.codec import encode_json

        return sha256(encode_json(self.describe())).hexdigest()

    def run(self, inputs: Mapping[str, Tensor], *, client: DXAClient | None = None,
            directory: str | Path | None = None, retain_traces=False, timeout_s: int = 900,
            max_arena_bytes: int = 256 << 20) -> Execution:
        """Execute or raise. No failed model command can publish a replacement output."""
        integer(timeout_s, "program timeout", 1, 86_400)
        integer(max_arena_bytes, "host arena budget", 1, MAX_ADDRESS)
        if type(retain_traces) is not bool:
            raise InvalidIR("retain_traces must be boolean")
        deadline = time.monotonic() + timeout_s
        memory = self.scheduled.plan
        arena = memory.pack(inputs, max_bytes=max_arena_bytes)
        invocation = None
        if self.options.target == Target.DXA:
            if type(client) is not DXAClient or directory is None:
                raise InvalidIR("DXA execution requires a client, model and fresh directory")
            dest = Path(directory).absolute()
            if (dest != dest.resolve() or dest.is_relative_to(client.model.parent)
                    or client.model.is_relative_to(dest) or client.client.is_relative_to(dest)):
                raise InvalidIR("use a fresh, separate command directory without symlinks")
            dest.mkdir(mode=0o700)
            invocation = Invocation(client, self.options.dxa, dest, deadline=deadline,
                                    retain_traces=retain_traces)
        elif client is not None or directory is not None or retain_traces:
            raise InvalidIR("device execution arguments require the DXA target")

        traces = []
        for step in self.steps:
            if time.monotonic() >= deadline:
                raise TimeoutError("graph execution deadline exhausted")
            node = step.node
            start = time.monotonic_ns()
            slot = memory.storage[node.name]
            first_call = None
            calls = pairs = 0
            if step.placement == "view":
                result = memory.read(arena, node.name)
            else:
                arguments = tuple(memory.read(arena, name) for name in node.inputs)
                if step.product is None:
                    result = evaluate_node(node, arguments, limits=self.options.limits)
                else:
                    if invocation is None:
                        raise DeviceError("missing DXA transport")
                    first_call = len(invocation.calls) + 1
                    before = invocation.pairs
                    result = execute_product(step.product, node, arguments, invocation)
                    calls = len(invocation.calls) - first_call + 1
                    pairs = invocation.pairs - before
                    if calls != step.product.calls or pairs != step.product.pairs:
                        raise DeviceError(f"{node.name}: incomplete product")
                if result.type != node.type:
                    raise InvalidIR(f"{node.name}: result disagrees with the compiled signature")
                arena[slot.span] = result.data
            traces.append(Trace(node.name, node.kind, step.placement, time.monotonic_ns() - start,
                                first_call, calls, pairs, result.digest()))
        if invocation:
            invocation.finish(self.calls, self.pairs)
        outputs = MappingProxyType(memory.unpack(arena))
        if time.monotonic() > deadline:
            raise TimeoutError("graph execution deadline exceeded")
        return Execution(outputs, tuple(traces), tuple(invocation.calls) if invocation else (),
                         invocation.identity if invocation else None, self.source_sha256,
                         self.digest(), self.options.target)


def compile_graph(graph: Graph, *, target: Target | str | None = None,
                  options: Options | None = None) -> Program:
    if (options is None) == (target is None):
        raise InvalidIR("select exactly one explicit target or options object")
    if options is None:
        options = Options(target)
    if type(options) is not Options:
        raise InvalidIR("expected compiler options")
    if type(graph) is not Graph:
        raise InvalidIR("expected TensorIR graph")
    # Admission must permit the original verification calculation as well as the optimized plan.
    options.limits.check(graph.slice(graph.outputs))
    optimized = optimize(graph, options.optimization)
    selected = schedule(optimized.graph, options.storage, strategies=options.schedules)
    return Program(fingerprint(graph), options, selected, optimized.changes, _placement(selected, options))
