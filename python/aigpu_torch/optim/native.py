# SPDX-License-Identifier: Apache-2.0
"""Resource-checked ABI for independent optimizer ranges sharing one clipping decision."""

from __future__ import annotations

import ctypes as ct
from dataclasses import asdict, dataclass
import math

import torch

from ..kernels.execution import F32, F64, Floats, Schedule, U32, U64, integer, pointers, require
from ..kernels.session import Footprint
from .policy import Clipping, Rule, SLOTS, Scale


class _Shape(ct.Structure):
    _fields_ = [(key, U32) for key in ("rows", "cols", "groups", "norm", "flags", "reserved")] + [
        (key, F32) for key in ("loss_scale", "max_norm", "clip_epsilon", "max_value")
    ]


class _Group(ct.Structure):
    _fields_ = [("end", U64), ("step", U64), ("algorithm", U32), ("flags", U32)] + [
        (key, F64) for key in ("lr", "beta1", "beta2", "eps", "weight_decay", "dampening", "lr_decay")
    ]


class _Sizes(ct.Structure):
    _fields_ = [(name, U64) for name in (
        "elements", "arena_bytes", "gradient_bytes", "group_bytes", "reduction_bytes", "device_bytes",
    )] + [("states", U32), ("reserved", U32)]


class _Summary(ct.Structure):
    _fields_ = [(key, U64) for key in ("active", "nonfinite", "clamped", "first_nonfinite")] + [
        (key, F64) for key in ("l1", "l2", "maximum", "norm", "coefficient")
    ] + [("skipped", U32), ("reserved", U32)]


class _Arrays(ct.Structure):
    _fields_ = [(key, Floats) for key in ("parameter", "gradient", *SLOTS)] + [
        ("summary", ct.POINTER(_Summary))
    ]


class _Scaling(ct.Structure):
    _fields_ = [(key, F32) for key in ("minimum", "maximum", "growth", "backoff")] + [
        ("interval", U32), ("reserved", U32)
    ]


class _State(ct.Structure):
    _fields_ = [("scale", F32), ("tracker", U32)]


class _Protocol:
    def __init__(self, context):
        require(ct.sizeof(_Shape) == 40 and ct.sizeof(_Group) == 80 and ct.sizeof(_Sizes) == 56
                and ct.sizeof(_Summary) == 80 and ct.sizeof(_Arrays) == 6 * ct.sizeof(ct.c_void_p)
                and ct.sizeof(_Scaling) == 24 and ct.sizeof(_State) == 8,
                "optimizer ABI mismatch")
        self._context = context
        config = [ct.POINTER(_Shape), ct.POINTER(_Group)]
        self._requirements = context.symbol("aigpu_opt_requirements", config + [ct.POINTER(_Sizes)])
        if context.native is None:
            self._run = context.symbol("aigpu_opt_host", [*config, ct.POINTER(_Arrays), U32])
        else:
            self._run = context.symbol("aigpu_opt_run", [ct.c_void_p, *config, ct.POINTER(_Arrays)])
        self._advance = context.symbol("aigpu_opt_advance", [ct.POINTER(_Scaling), U32, ct.POINTER(_State)])

    def requirements(self, shape, table):
        result = _Sizes()
        code = self._requirements(ct.byref(shape), table, ct.byref(result))
        self._context.require("aigpu_opt_requirements", code)
        return result

    def run(self, shape, table, tensors):
        context = self._context
        arrays = _Arrays()
        record = _Summary()
        pointers(arrays, **tensors)
        arrays.summary = ct.pointer(record)
        args = (ct.byref(shape), table, ct.byref(arrays))
        if context.native is None:
            code = self._run(*args, context.limits.workers)
        else:
            context.native._ensure()
            code = self._run(context.native._handle, *args)
        context.require("aigpu_opt", code)
        return record

    def advance(self, scale, skipped):
        limits = scale.policy
        policy = _Scaling(limits.minimum, limits.maximum, limits.growth, limits.backoff, limits.interval)
        result = _State(scale.value, scale.tracker)
        code = self._advance(ct.byref(policy), int(skipped), ct.byref(result))
        self._context.require("aigpu_opt_advance", code)
        return Scale(limits, float(result.scale), int(result.tracker))


@dataclass(frozen=True, slots=True)
class Report:
    """Statistics for a single invocation, including the skipped update case."""

    parameters: int
    active: int
    nonfinite: int
    clamped: int
    first_nonfinite: int | None
    first_parameter: tuple[int, int] | None
    l1: float
    l2: float
    maximum: float
    norm: float
    coefficient: float
    skipped: bool
    loss_scale: float
    next_scale: float
    footprint: Footprint

    def as_record(self):
        return {**asdict(self), "footprint": self.footprint.as_record()}


@dataclass(frozen=True, slots=True)
class Range:
    group: int
    index: int
    start: int
    end: int
    step: int
    rule: Rule

    def descriptor(self):
        rule = self.rule
        return _Group(self.end, self.step, rule.kind, rule.flags, rule.lr, rule.first, rule.second,
                      rule.epsilon, rule.decay, rule.dampening, rule.lr_decay)


@dataclass(slots=True)
class Publication:
    candidates: tuple
    report: Report
    scaling: Scale | None


@dataclass(frozen=True, slots=True)
class Batch:
    """Bind all active ranges at once to preserve global clipping and overflow semantics."""

    ranges: tuple[Range, ...]
    clipping: Clipping
    loss_scale: float
    skip_nonfinite: bool
    scaling: Scale | None
    name = "optimizer"

    @property
    def elements(self):
        return self.ranges[-1].end

    @property
    def states(self):
        mask = 0
        for entry in self.ranges:
            mask |= entry.rule.slots
        return mask

    @property
    def outputs(self):
        result = ["parameter"]
        mask = self.states
        result.extend(name for i, name in enumerate(SLOTS) if mask & (1 << i))
        return tuple(result)

    def prepare(self, context, gradients):
        require(not gradients, "optimizer updates do not have pullbacks")
        count = integer(len(self.ranges), "optimizer parameter count")
        length = integer(self.elements, "flattened optimizer elements")
        clip = self.clipping
        shape = _Shape(1, length, count, clip.kind, int(self.skip_nonfinite), 0,
                       self.loss_scale, clip.max_norm, clip.epsilon, clip.max_value)
        # Admit the descriptor and one gradient plane before allocating
        # the range table or packing any training data.
        group_bytes = count * ct.sizeof(_Group)
        plane = length * 4
        Footprint(group_bytes + plane, 0, 0, 0).admit(context.limits)
        table = (_Group * count)()
        for i, entry in enumerate(self.ranges):
            table[i] = entry.descriptor()
        protocol = _Protocol(context)
        sizes = protocol.requirements(shape, table)
        require(sizes.elements == length and sizes.states == self.states and not sizes.reserved
                and sizes.gradient_bytes == plane and sizes.group_bytes == group_bytes
                and sizes.reduction_bytes == 160 + 88 * ((length + 255) // 256)
                and sizes.device_bytes == sizes.arena_bytes + sizes.gradient_bytes
                + sizes.group_bytes + sizes.reduction_bytes, "optimizer requirements mismatch")
        planes = 1 + sizes.states.bit_count()
        # Native storage, private publication, master weights, saved
        # rollback values and a conversion lane all coexist during a step.
        source = (planes + 1) * plane + group_bytes
        result = planes * plane + ct.sizeof(_Summary)
        scratch = sizes.arena_bytes + 3 * plane + sizes.reduction_bytes
        device = sizes.device_bytes if context.native is not None else 0
        return Schedule(Footprint(source, result, scratch, device), shape, protocol, table)

    def _report(self, plan, summary, scaling):
        index = None
        offset = None
        require(summary.active == self.elements and not summary.reserved
                and summary.nonfinite + summary.clamped <= self.elements
                and summary.skipped in (0, 1) and bool(summary.nonfinite) == bool(summary.skipped),
                "inconsistent optimizer counters")
        if summary.skipped:
            require(self.skip_nonfinite and summary.first_nonfinite < self.elements,
                    "invalid skipped step")
            offset = int(summary.first_nonfinite)
            entry = next(r for r in self.ranges if offset < r.end)
            index = entry.group, entry.index
        else:
            require(summary.first_nonfinite == (1 << 64) - 1, "spurious non-finite gradient offset")
        require(all(math.isfinite(v) and v >= 0 for v in (
            summary.norm, summary.maximum, summary.l1, summary.l2, summary.coefficient,
        )) and summary.coefficient <= 1, "invalid optimizer norm statistics")
        return Report(len(self.ranges), summary.active, summary.nonfinite, summary.clamped,
                      offset, index, summary.l1, summary.l2, summary.maximum, summary.norm,
                      summary.coefficient, bool(summary.skipped), self.loss_scale,
                      scaling.value if scaling is not None else self.loss_scale, plan.footprint)

    def execute(self, context, plan, entries, gradients):
        # Work only on private CPU planes. Nothing from the caller is
        # writable through the ABI. Publishing into live parameters is a
        # separate operation on the caller thread after validation.
        with torch.no_grad():
            tensors = {name: torch.zeros(self.elements, dtype=torch.float32, device="cpu")
                       for name in (*self.outputs, "gradient")}
            for spec, entry in zip(self.ranges, entries, strict=True):
                entry.pack(tensors, spec)
            record = plan.protocol.run(plan.config, plan.extra, tensors)
            updated = None
            if self.scaling is not None:
                updated = plan.protocol.advance(self.scaling, record.skipped)
            report = self._report(plan, record, updated)
            candidates = ()
            if not report.skipped:
                candidates = tuple(entry.candidate(tensors, spec)
                                   for spec, entry in zip(self.ranges, entries, strict=True))
            return Publication(candidates, report, updated)
