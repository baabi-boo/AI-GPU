# SPDX-License-Identifier: Apache-2.0
"""Bounded training segments with exact replay from a pinned starting state."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import os
from pathlib import Path
from types import MappingProxyType

from ..bundle import publish_new, read_file
from ..ir import InvalidIR
from ..ir.codec import decode_json, encode_json
from ..ir.types import MAX_ADDRESS, integer
from ..reference import Limits, element_work
from .config import MAX_STEPS
from .data import Samples
from .executor import Native, Reference
from .program import Program
from .progress import Collector, Progress
from .state import State, bind


FORMAT = "aigpu.training.segment.v1"
MANIFEST = "training.json"
FINAL = "final"


def _digest(payload):
    return hashlib.sha256(payload).hexdigest()


def _folder(index):
    return f"launch-{index:08d}"


@dataclass(frozen=True, slots=True)
class Cost:
    """Logical I/O and host work estimates. These are independent of simulator cycles."""

    attempts: int
    batch_bytes: int
    work: int
    launches: int
    native_bytes_bound: int

    def describe(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class RunBudget:
    """Admission limits in addition to individual launch and interpreter budgets."""

    max_attempts: int = 4096
    max_batch_bytes: int = 512 << 20
    max_work: int = 2_000_000_000
    max_launches: int = 100_000
    max_native_bytes: int = 2 << 30
    max_manifest_bytes: int = 16 << 20

    def __post_init__(self):
        integer(self.max_attempts, "maximum attempts", 1, 1 << 20)
        integer(self.max_batch_bytes, "aggregate batch bytes", 1, MAX_ADDRESS)
        integer(self.max_work, "aggregate work", 1, MAX_STEPS)
        integer(self.max_launches, "maximum launches", 1, MAX_STEPS)
        integer(self.max_native_bytes, "native run bytes", 1, MAX_ADDRESS)
        integer(self.max_manifest_bytes, "training record bytes", 1, 128 << 20)

    def admit(self, program, count, *, module=None):
        if type(program) is not Program:
            raise InvalidIR("expected a training program")
        integer(count, "attempt count", 1, self.max_attempts)
        batch_bytes = sum(spec.nbytes for spec in program.batch_types.values())*count
        if batch_bytes > self.max_batch_bytes:
            raise InvalidIR("batches exceed aggregate input byte limit")
        graph = program.graph
        work = sum(element_work(node, tuple(graph.types[k] for k in node.inputs))
                   for node in graph.nodes)
        work += sum(graph.types[k].numel for k in graph.outputs)
        work *= count
        if work > self.max_work:
            raise InvalidIR("training exceeds aggregate work limit")
        launches = native_bytes = 0
        if module is not None:
            from ..rv64 import Module
            from ..rv64.repository import MAX_MANIFEST
            from ..rv64.result import result_limits
            if type(module) is not Module or module.plan.source != graph:
                raise InvalidIR("expected an RV64 module for the exact training graph")
            launches = count*len(module.plan.stages)
            if launches > self.max_launches:
                raise InvalidIR("training exceeds launch limit")
            native_bytes = count*(MAX_MANIFEST+sum(result_limits(module.plan).values()))
            if native_bytes > self.max_native_bytes:
                raise InvalidIR("training exceeds total native evidence byte limit")
        return Cost(count, batch_bytes, work, launches, native_bytes)


def _prepare(program, start, batches, budget, module, compare, limits):
    if type(budget) is not RunBudget or type(limits) is not Limits:
        raise InvalidIR("expected aggregate training and reference budgets")
    if type(program) is not Program or type(start) is not State or start.program_sha256 != program.digest:
        raise InvalidIR("training needs a checked program and matching state")
    if type(batches) not in (Samples, tuple, list):
        raise InvalidIR("provide explicit microbatches or a sampled dataset")
    if len(batches) > MAX_STEPS-start.clock.attempts:
        raise InvalidIR("training sequence would exhaust the attempt counter")
    cost = budget.admit(program, len(batches), module=module)
    if module is None and compare is not None:
        raise InvalidIR("only a native run has a device comparison")
    if module is not None and compare is not None:
        from ..rv64 import Tolerance
        if type(compare) is not Tolerance:
            raise InvalidIR("expected device comparison tolerances")
    if module is None or compare is not None:
        limits.check(program.graph)
    stream = None
    if type(batches) is Samples:
        if batches.dataset.program_sha256 != program.digest or batches.start != start.clock.attempts:
            raise InvalidIR("dataset cursor does not match program and starting attempt")
        stream = batches.describe()
    else:
        specs = program.batch_types
        batches = tuple(MappingProxyType(bind(b, specs, "microbatch")) for b in batches)
    header = {
        "format": FORMAT, "program_sha256": program.digest, "initial_sha256": start.digest,
        "target": "reference" if module is None else "simx-rv64",
        "module_sha256": None if module is None else module.digest(),
        "comparison": None if compare is None else asdict(compare),
        "stream": stream, "cost": cost.describe(),
    }
    return header, cost, batches


@dataclass(frozen=True, slots=True)
class Segment:
    """A verified history and a complete resumable state. Intermediate arrays are not retained."""

    state: State
    cost: Cost
    progress: Progress
    manifest: bytes = field(repr=False)

    @property
    def digest(self):
        return _digest(self.manifest)

    def record(self):
        return decode_json(self.manifest, limit=len(self.manifest))

    def describe(self):
        data = self.record()
        return {
            "training_sha256": self.digest, "program_sha256": self.state.program_sha256,
            "initial_sha256": data["initial_sha256"], "final_sha256": self.state.digest,
            "target": data["target"], "module_sha256": data["module_sha256"],
            "comparison": data["comparison"], "last_clock": self.state.clock.describe(),
            "cost": self.cost.describe(), "progress": self.progress.describe(),
        }


class _History:
    """Charge encoded rows as they arrive and discard transient tensors each iteration."""

    def __init__(self, header, start, cost, budget):
        self.header = header
        self.source = start
        self.cost = cost
        self.collector = Collector(start.clock)
        self.rows = []
        self.bytes = len(encode_json(header))
        self.limit = budget.max_manifest_bytes
        if self.bytes >= self.limit:
            raise InvalidIR("training metadata exceeds manifest limit")

    def add(self, result):
        if (result.target != self.header["target"] or result.module_sha256 != self.header["module_sha256"]
                or result.checked != (self.header["comparison"] is not None)
                or result.step.before_sha256 != self.source.digest):
            raise InvalidIR("executor changed target or starting state")
        row = result.describe()
        self.bytes += len(encode_json(row))
        if self.bytes > self.limit:
            raise InvalidIR("training history exceeds manifest limit")
        self.rows.append(row)
        self.collector.add(result)
        self.source = result.step.state

    def finish(self):
        progress = self.collector.finish()
        if progress.attempts != self.cost.attempts or progress.launches != self.cost.launches:
            raise InvalidIR("wrong attempt or launch count at end of segment")
        data = {
            **self.header, "history": self.rows, "final_sha256": self.source.digest,
            "progress": progress.describe(),
        }
        record = encode_json(data)
        if len(record) > self.limit:
            raise InvalidIR("training summary exceeds manifest limit")
        return Segment(self.source, self.cost, progress, record)


def train(program, start, batches, executor, directory, *, budget=RunBudget(), max_shard_bytes=2 << 30):
    """Execute one bounded segment. Only a completed segment gets a training manifest."""
    from ..rv64.repository import create
    integer(max_shard_bytes, "training shard size", 1, MAX_ADDRESS)
    if type(executor) is Native:
        module, compare = executor.module, executor.tolerance
    elif type(executor) is Reference:
        module = compare = None
    else:
        raise InvalidIR("select a reference or native training executor")
    header, cost, stream = _prepare(program, start, batches, budget, module, compare, executor.limits)
    history = _History(header, start, cost, budget)
    root = create(directory)
    for index, batch in enumerate(stream):
        launch = root / _folder(index) if module is not None else None
        attempt = program.prepare(history.source, batch)
        history.add(executor.execute(attempt, directory=launch))
    result = history.finish()
    result.state.write(root / FINAL, max_shard_bytes=max_shard_bytes)
    publish_new(root / MANIFEST, result.manifest)
    return result


def _layout(directory, launches):
    root = Path(directory).absolute()
    if root.resolve(strict=True) != root or not root.is_dir():
        raise InvalidIR("expected a training run directory without symlinks")
    remaining = {FINAL, MANIFEST, *(_folder(i) for i in range(launches))}
    with os.scandir(root) as entries:
        for entry in entries:
            if entry.name not in remaining or entry.is_symlink():
                raise InvalidIR(f"unexpected member {entry.name} of training run")
            remaining.remove(entry.name)
    if remaining:
        raise InvalidIR("training run is incomplete")
    return root


def _rows(header, raw, budget):
    data = decode_json(raw, limit=budget.max_manifest_bytes)
    if type(data) is not dict or set(data) != {*header, "history", "final_sha256", "progress"}:
        raise InvalidIR("invalid training manifest")
    expected = {k: data[k] for k in header}
    if encode_json(expected) != encode_json(header):
        raise InvalidIR("training run uses different inputs, module or comparison policy")
    history = data["history"]
    if (type(history) is not list or len(history) != header["cost"]["attempts"]
            or not all(type(row) is dict for row in history)):
        raise InvalidIR("invalid training history")
    return history


def replay(program, start, batches, directory, *, expected_sha256, module=None,
           compare=None, limits=Limits(), budget=RunBudget()):
    """Verify and reconstruct a segment. Device replays consume checked readbacks only."""
    header, cost, stream = _prepare(program, start, batches, budget, module, compare, limits)
    root = _layout(directory, 0 if module is None else cost.attempts)
    raw = read_file(root / MANIFEST, limit=budget.max_manifest_bytes)
    if type(expected_sha256) is not str or _digest(raw) != expected_sha256:
        raise InvalidIR("training run differs from the pinned digest")
    rows = _rows(header, raw, budget)
    runner = Reference(limits)
    history = _History(header, start, cost, budget)
    for i, (batch, row) in enumerate(zip(stream, rows, strict=True)):
        attempt = program.prepare(history.source, batch)
        if module is None:
            result = runner.execute(attempt)
        else:
            result = Native.inspect(attempt, module, root / _folder(i),
                                    expected_sha256=row.get("result_sha256"), compare=compare,
                                    limits=limits)
        if encode_json(result.describe()) != encode_json(row):
            raise InvalidIR(f"training attempt {i} differs from recorded evidence")
        history.add(result)
    result = history.finish()
    if result.manifest != raw:
        raise InvalidIR("training replay disagrees with the recorded summary")
    stored = program.read(root / FINAL, max_bytes=program.state_bytes, expected_sha256=result.state.digest)
    if stored != result.state:
        raise InvalidIR("final optimizer checkpoint differs from replay")
    return result
