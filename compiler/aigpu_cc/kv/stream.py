# SPDX-License-Identifier: Apache-2.0
"""Compose complete streaming traces, including reorder, fork and reset steps."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
from pathlib import Path

from .. import rv64
from ..bundle import publish_new, read_file
from ..ir import InvalidIR
from ..ir.codec import decode_json, encode_json
from ..ir.types import integer
from ..rv64.repository import MAX_MANIFEST
from .chunk import Chunk
from .config import MAX_POSITION
from .oracle import Budget
from .plan import Plan
from .state import State, identity
from .verify import DEFAULT_TOLERANCE, Checked, check, execute, replay


FORMAT = "aigpu.kv.stream.v1"
MANIFEST = "stream.json"


@dataclass(frozen=True, slots=True)
class Limits:
    """Bound a complete chain of retained output, context and KV snapshots."""

    max_steps: int = 1024
    max_bytes: int = 512 << 20
    max_work: int = 2_000_000_000
    max_scores: int = 100_000_000

    def __post_init__(self):
        integer(self.max_steps, "stream length", 1, 65536)
        for name in ("max_bytes", "max_work", "max_scores"):
            integer(getattr(self, name), name, 1, (1 << 63)-1)

    def admit(self, plan, length):
        integer(length, "number of chunks", 1, self.max_steps)
        if plan.io_bytes*length > self.max_bytes:
            raise InvalidIR("stream tensor volume exceeds the byte budget")
        if plan.work*length > self.max_work:
            raise InvalidIR("stream exceeds the aggregate graph work budget")


@dataclass(frozen=True, slots=True)
class Turn:
    """Remap the incoming cache, then score the chunk and commit its declared prefix."""

    chunk: Chunk = field(repr=False)
    parents: tuple[int | None, ...] | None = None

    def __post_init__(self):
        if type(self.chunk) is not Chunk:
            raise InvalidIR("stream events require checked chunks")
        if self.parents is None:
            return
        size = self.chunk.spec.batch
        if type(self.parents) not in (tuple, list) or len(self.parents) != size:
            raise InvalidIR("supply one parent or a reset marker per cache lane")
        values = tuple(None if i is None else integer(i, "parent", 0, size-1) for i in self.parents)
        object.__setattr__(self, "parents", values if values != tuple(range(size)) else None)

    def prepare(self, plan, state):
        previous = state if self.parents is None else state.remap(self.parents)
        return plan.step(previous, self.chunk)

    def describe(self):
        return {"chunk": self.chunk.digest, "parents": self.parents}


@dataclass(frozen=True, slots=True)
class Progress:
    position: tuple[int, ...]
    valid: tuple[int, ...]
    active: int
    accepted: int
    evictions: int
    visible: int


def _advance(plan, previous, turn):
    """Predict the next token positions without materializing or copying the cache."""
    spec = plan.spec
    positions, valid = [], []
    evictions = scores = 0
    for lane, length in enumerate(turn.chunk.active):
        parent = lane if turn.parents is None else turn.parents[lane]
        position = previous.position[parent] if parent is not None else 0
        available = previous.valid[parent] if parent is not None else 0
        if position+length > MAX_POSITION:
            raise InvalidIR(f"lane {lane}: stream would exceed the token position limit")
        take = turn.chunk.accept[lane]
        positions.append(position+take)
        valid.append(min(available+take, spec.capacity))
        evictions += max(available+take-spec.capacity, 0)
        # Count the fixed history window, subtracting positions that
        # would precede the beginning of a short stream.
        missing = max(0, spec.history-available)
        partial = min(missing, length)
        lost = partial*(2*missing-partial+1)//2
        scores += (length*(spec.history+1)-lost)*spec.heads
    return Progress(tuple(positions), tuple(valid), sum(turn.chunk.active), sum(turn.chunk.accept),
                    evictions, scores)


@dataclass(frozen=True, slots=True, init=False)
class Stream:
    plan: Plan = field(repr=False)
    initial: State = field(repr=False)
    turns: tuple[Turn, ...] = field(repr=False)
    progress: tuple[Progress, ...] = field(repr=False)
    limits: Limits
    digest: str

    def __init__(self, plan, initial, turns, *, limits=Limits()):
        if (type(plan) is not Plan or type(initial) is not State or plan.spec != initial.spec
                or type(turns) not in (tuple, list) or type(limits) is not Limits):
            raise InvalidIR("expected a layer plan, matching initial state, events and limits")
        limits.admit(plan, len(turns))
        events = tuple(Turn(item) if type(item) is Chunk else item for item in turns)
        checkpoints = []
        last = initial
        total = 0
        for event in events:
            if type(event) is not Turn or event.chunk.spec != plan.spec:
                raise InvalidIR("each stream event must match the compiled layer")
            last = _advance(plan, last, event)
            total += last.visible
            if total > limits.max_scores:
                raise InvalidIR("stream exceeds the active score budget")
            checkpoints.append(last)
        object.__setattr__(self, "plan", plan)
        object.__setattr__(self, "initial", initial)
        object.__setattr__(self, "turns", events)
        object.__setattr__(self, "progress", tuple(checkpoints))
        object.__setattr__(self, "limits", limits)
        key = identity({"plan": plan.digest, "initial": initial.digest,
                        "turns": [event.describe() for event in events]})
        object.__setattr__(self, "digest", key)

    def describe(self):
        end = self.progress[-1]
        return {
            "stream_sha256": self.digest, "plan_sha256": self.plan.digest,
            "incoming_sha256": self.initial.digest, "turns": len(self.turns),
            "work": self.plan.work*len(self.turns), "io_bytes": self.plan.io_bytes*len(self.turns),
            "visible_scores": sum(item.visible for item in self.progress),
            "evictions": sum(item.evictions for item in self.progress),
            "queries": sum(item.active for item in self.progress),
            "accepted": sum(item.accepted for item in self.progress),
            "final_positions": end.position, "final_retained": end.valid,
        }

    def _apply(self, evaluator, budget):
        if type(budget) is not Budget:
            raise InvalidIR("expected a per-invocation oracle budget")
        spec = self.plan.spec
        for info in self.progress:
            if (info.visible > budget.max_pairs or info.active*spec.heads > budget.max_rows
                    or info.visible*(spec.width+spec.values) > budget.max_products):
                raise InvalidIR("a proposed stream step exceeds the oracle budget")
        current = self.initial
        results = []
        for index, (event, info) in enumerate(zip(self.turns, self.progress, strict=True)):
            step = event.prepare(self.plan, current)
            if (step.position != info.position or step.valid != info.valid or step.scores != info.visible):
                raise InvalidIR("stream counters disagree with launch geometry")
            result = evaluator(index, step)
            current = result.state
            results.append(result)
        return Result(self, tuple(results))

    def verify(self, *, tolerance=DEFAULT_TOLERANCE, budget=Budget()):
        def validate(index, step):
            return check(step, tolerance=tolerance, budget=budget)
        return self._apply(validate, budget)

    def run(self, module, session, directory, *, tolerance=DEFAULT_TOLERANCE, budget=Budget(),
            timeout_s=300):
        root = Path(directory).absolute()
        if root.parent != root.parent.resolve(strict=True) or root.exists():
            raise InvalidIR("choose a new, unambiguous stream evidence directory")

        def launch(index, step):
            if not index:
                root.mkdir(mode=0o700)
            return execute(step, module, session, root/f"step-{index}", tolerance=tolerance,
                           budget=budget, timeout_s=timeout_s)
        result = self._apply(launch, budget)
        publish_new(root/MANIFEST, result.manifest())
        return result

    def replay(self, module, directory, *, expected_sha256, tolerance=DEFAULT_TOLERANCE, budget=Budget()):
        """Replay every step using the actual checked predecessor from the preceding recording."""
        root = Path(directory).absolute()
        payload = read_file(root/MANIFEST, limit=MAX_MANIFEST)
        if type(expected_sha256) is not str or hashlib.sha256(payload).hexdigest() != expected_sha256:
            raise InvalidIR("stream manifest differs from the provided digest")
        meta = decode_json(payload, limit=MAX_MANIFEST)
        if (type(meta) is not dict or meta.get("format") != FORMAT or meta.get("stream") != self.digest
                or type(module) is not rv64.Module or meta.get("module") != module.digest()):
            raise InvalidIR("unrelated stream or device program")
        pins = meta.get("runs")
        if type(pins) is not list or len(pins) != len(self.turns) or any(type(s) is not str for s in pins):
            raise InvalidIR("missing per-step evidence digests")
        expected = {MANIFEST, *(f"step-{i}" for i in range(len(self.turns)))}
        for path in root.iterdir():
            if path.is_symlink() or path.name not in expected:
                raise InvalidIR(f"unexpected stream evidence member {path.name!r}")
            expected.remove(path.name)
        if expected:
            raise InvalidIR("incomplete stream evidence")

        def verify(index, step):
            return replay(step, module, root/f"step-{index}", expected_sha256=pins[index],
                          tolerance=tolerance, budget=budget)
        result = self._apply(verify, budget)
        if result.manifest() != payload:
            raise InvalidIR("stream replay differs from the canonical checks")
        return result


@dataclass(frozen=True, slots=True)
class Result:
    stream: Stream = field(repr=False)
    steps: tuple[Checked, ...] = field(repr=False)

    def __post_init__(self):
        if (type(self.stream) is not Stream or type(self.steps) is not tuple
                or len(self.steps) != len(self.stream.turns)
                or any(type(r) is not Checked for r in self.steps)):
            raise InvalidIR("provide one verified result per event")
        first = self.steps[0]
        module = first.device.module_sha256 if first.device else None
        previous = self.stream.initial
        for turn, result in zip(self.stream.turns, self.steps, strict=True):
            target = result.device.module_sha256 if result.device else None
            if module != target or result.tolerance != first.tolerance:
                raise InvalidIR("stream results disagree on program or tolerance")
            expected = turn.prepare(self.stream.plan, previous)
            if expected.digest != result.step.digest:
                raise InvalidIR("stream result is disconnected from its predecessor or chunk")
            previous = result.state

    @property
    def final(self):
        return self.steps[-1].state

    def manifest(self):
        native = self.steps[0].device
        chain = hashlib.sha256()
        for check_result in self.steps:
            chain.update(bytes.fromhex(identity(check_result.describe())))
        return encode_json({
            "format": FORMAT, "stream": self.stream.digest, "final": self.final.digest,
            "checks": chain.hexdigest(), "module": native.module_sha256 if native else None,
            "runs": [item.device.run_sha256 for item in self.steps] if native else [],
        })

    @property
    def digest(self):
        return hashlib.sha256(self.manifest()).hexdigest()

    def describe(self):
        stats = self.stream.describe()
        native = self.steps[0].device
        summary = {
            "target": "simx-rv64" if native else "reference", "stream": stats,
            "result_sha256": self.digest, "successor_sha256": self.final.digest,
            "tolerance": asdict(self.steps[0].tolerance),
            "exact_steps": sum(r.exact for r in self.steps),
            "max_context_error": max(c.max_absolute_finite for r in self.steps
                                     for c in r.comparisons if c.name == "context"),
        }
        if native:
            summary.update(
                module_sha256=native.module_sha256,
                device_instructions=sum(r.device.instructions for r in self.steps),
                total_simx_max_cycles=sum(r.device.cycles for r in self.steps),
                replayed_tiles=sum(r.device.tiles for r in self.steps),
                replayed_empty_passes=sum(r.device.empty_rows for r in self.steps),
            )
        return summary
