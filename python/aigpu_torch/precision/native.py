# SPDX-License-Identifier: Apache-2.0
"""Byte-exact interface to the delayed tensor encoder on the session worker."""

from __future__ import annotations

import ctypes as ct
from dataclasses import asdict, dataclass
import math

import torch

from ..kernels.execution import (
    Bytes, F32, Floats, Port, Schedule, U32, U64, check, dims, pointers, require,
)
from ..kernels.session import Footprint
from ..nn.base import boolean, session_type
from .plane import Plane, matrix
from .recipe import FORMATS, MAX_STEPS, MODES, History, Recipe, peaks


class _Shape(ct.Structure):
    _fields_ = [(name, U32) for name in (
        "rows", "cols", "format", "mode", "flags", "history", "interval",
        "margin", "peers", "reserved",
    )] + [("minimum", F32), ("maximum", F32)]


class _Sizes(ct.Structure):
    _fields_ = [(name, U64) for name in (
        "elements", "row_bytes", "row_scales", "column_bytes", "column_scales",
        "workspace_bytes", "device_bytes",
    )] + [("bits", U32), ("block", U32), ("minimum", F32), ("maximum", F32)]


class _State(ct.Structure):
    _fields_ = [("steps", U64), ("scale", F32), ("reserved", U32)]


class _Metrics(ct.Structure):
    _fields_ = [(name, U64) for name in (
        "clipped", "underflow", "zeros", "saturated_scales",
    )] + [("peak", F32), ("max_error", F32)]


class _Summary(ct.Structure):
    _fields_ = [("rows", _Metrics), ("columns", _Metrics)] + [(name, F32) for name in (
        "observed", "reference", "used_scale", "next_scale",
    )]


class _Arrays(ct.Structure):
    _fields_ = [
        ("input", Floats), ("peers", Floats), ("history", Floats), ("state", ct.POINTER(_State)),
        ("rows", Bytes), ("row_scales", Bytes), ("columns", Bytes), ("column_scales", Bytes),
        ("restored", Floats), ("restored_columns", Floats), ("summary", ct.POINTER(_Summary)),
    ]


@dataclass(frozen=True, slots=True)
class Metrics:
    elements: int
    clipped: int
    underflow: int
    zeros: int
    saturated_scales: int
    peak: float
    max_error: float

    @classmethod
    def read(cls, raw, n, blocks):
        require(raw.clipped <= n and raw.underflow <= raw.zeros <= n
                and raw.saturated_scales <= blocks, "inconsistent quantization statistics")
        require(all(math.isfinite(f) and f >= 0 for f in (raw.peak, raw.max_error)),
                "malformed precision error report")
        return cls(n, raw.clipped, raw.underflow, raw.zeros, raw.saturated_scales, raw.peak, raw.max_error)

    @property
    def clipped_fraction(self):
        return self.clipped / self.elements

    @property
    def relative_error(self):
        """Maximum absolute error normalized by this tensor's absolute peak."""
        return self.max_error / self.peak if self.peak else 0.


@dataclass(frozen=True, slots=True)
class Report:
    step: int
    rows: Metrics
    columns: Metrics | None
    observed: float
    reference: float
    used_scale: float
    next_scale: float
    footprint: Footprint

    def as_record(self):
        return {**asdict(self), "footprint": self.footprint.as_record()}


@dataclass(frozen=True, slots=True, eq=False)
class Encoded:
    rows: Plane
    columns: Plane | None
    restored: torch.Tensor | None
    restored_columns: torch.Tensor | None
    history: History
    report: Report

    def decode(self, *, columns=False):
        """Reconstruct on CPU from the bytes, even if no restoration was requested."""
        plane = self.columns if boolean(columns, "columns") else self.rows
        check(plane is not None, "no column representation")
        return plane.dequantize()


class _Cast:
    def __init__(self, shape, history, peers, columns, restore, restore_columns):
        if isinstance(history, Recipe):
            history = history.start()
        check(isinstance(history, History), "expected a Recipe or History")
        check(history.steps < MAX_STEPS, "precision history step overflow")
        self.state = history
        self.recipe = recipe = history.recipe
        self.peers = peaks(peers)
        rows, cols = matrix(shape)
        self.port = Port(tuple(shape))
        self.name = "cast." + recipe.format
        self.columns = boolean(columns, "columns")
        self.restore = boolean(restore, "restore")
        self.restore_columns = boolean(restore_columns, "restore_columns")
        check(not restore_columns or columns, "column reconstruction requires column storage")
        flags = int(columns) | (restore << 1) | (restore_columns << 2) | (recipe.power_of_two << 3)
        self.shape = _Shape(rows, cols, FORMATS.index(recipe.format), MODES.index(recipe.mode),
                            flags, recipe.history, recipe.interval, recipe.margin,
                            len(self.peers), 0, recipe.minimum, recipe.maximum)
        self.outputs = {"rows": None, "report": None, "history": None}
        if columns:
            self.outputs["columns"] = None
        if restore:
            self.outputs["restored"] = None
        if restore_columns:
            self.outputs["restored_columns"] = None

    def prepare(self, context, gradients):
        require(not gradients, "a cast cannot compute a pullback")
        require(ct.sizeof(_Shape) == 48 and ct.sizeof(_Sizes) == 72 and ct.sizeof(_State) == 16
                and ct.sizeof(_Metrics) == 40 and ct.sizeof(_Summary) == 96
                and ct.sizeof(_Arrays) == 11 * ct.sizeof(ct.c_void_p), "cast ABI layout mismatch")
        protocol = context.protocol("aigpu_q", _Shape, _Sizes, _Arrays)
        sizes = protocol.requirements(self.shape)
        layout = self.recipe.layout
        rows, cols = self.shape.rows, self.shape.cols
        data, scales = layout.pitch(cols)
        cdata, cscales = layout.pitch(rows) if self.columns else (0, 0)
        expected = (rows * cols, rows * data, rows * scales, cols * cdata, cols * cscales,
                    layout.bits, layout.block)
        actual = (sizes.elements, sizes.row_bytes, sizes.row_scales, sizes.column_bytes,
                  sizes.column_scales, sizes.bits, sizes.block)
        require(actual == expected, "native packed geometry disagrees with the Python layout")
        for scale in (self.recipe.initial, self.state.scale):
            if scale:
                check(sizes.minimum <= scale <= sizes.maximum, "unsafe scale for tensor format")

        controls = 4 * (self.recipe.history + len(self.peers)) + ct.sizeof(_State)
        packed = sum(actual[1:5])
        outputs = packed + (self.restore + self.restore_columns) * self.port.nbytes
        require(sizes.device_bytes == sizes.workspace_bytes + outputs + self.port.nbytes,
                "native allocation size disagrees with requested planes")
        # Publication holds private copies of every output until readback
        # succeeds. Charge the calibration workspace conservatively on
        # both backends, including the maxima and decision records.
        footprint = Footprint(self.port.nbytes + controls, outputs + ct.sizeof(_Summary),
                              sizes.workspace_bytes + outputs,
                              sizes.device_bytes if context.native is not None else 0)
        return Schedule(footprint, self.shape, protocol, sizes)

    def _read(self, plan, raw, state, ring):
        sizes = plan.extra
        local = Metrics.read(raw.rows, sizes.elements, sizes.row_scales)
        columns = None
        if self.columns:
            columns = Metrics.read(raw.columns, sizes.elements, sizes.column_scales)
            require(columns.peak == local.peak, "orientations observed different tensors")
        require(raw.observed == max((local.peak, *self.peers)) and math.isfinite(raw.reference)
                and raw.reference >= 0, "inconsistent tensor observation")
        self.recipe.check_scale(raw.used_scale)
        require(sizes.minimum <= raw.used_scale <= sizes.maximum
                and sizes.minimum <= raw.next_scale <= sizes.maximum, "scale outside native limits")
        updated = self.state.advance(raw.observed, raw.next_scale)
        require(state.steps == updated.steps and state.scale == updated.scale and state.reserved == 0
                and tuple(ring.tolist()) == updated.ring, "inconsistent scale history update")
        if self.state.scale and self.recipe.mode != "current":
            require(raw.used_scale == self.state.scale, "scale used before its interval")
        if not self.recipe.mode.startswith("delayed") or updated.steps % self.recipe.interval:
            require(raw.used_scale == raw.next_scale, "unexpected delayed scale update")
        report = Report(updated.steps, local, columns, raw.observed, raw.reference,
                        raw.used_scale, raw.next_scale, plan.footprint)
        return updated, report

    def _allocate(self, columns):
        rows, cols = self.shape.rows, self.shape.cols
        lines, width = (cols, rows) if columns else (rows, cols)
        pitch, groups = self.recipe.layout.pitch(width)

        def storage(size):
            return torch.empty((lines, size), dtype=torch.uint8, device="cpu") if size else None

        return storage(pitch), storage(groups)

    @torch.no_grad()
    def execute(self, context, plan, value, gradients):
        self.port.check(value, "source", value.device)
        data = self.port.stage(value)
        history = torch.tensor(self.state.ring, dtype=torch.float32, device="cpu")
        peers = torch.tensor(self.peers, dtype=torch.float32, device="cpu") if self.peers else None
        state = _State(self.state.steps, self.state.scale, 0)
        raw = _Summary()
        rows, scales = self._allocate(False)
        columns, cscales = self._allocate(True) if self.columns else (None, None)
        restored = self.port.allocate() if self.restore else None
        second = self.port.allocate() if self.restore_columns else None
        packet = _Arrays(state=ct.pointer(state), summary=ct.pointer(raw))
        pointers(packet, input=data, peers=peers, history=history, rows=rows, row_scales=scales,
                 columns=columns, column_scales=cscales, restored=restored, restored_columns=second)
        plan.protocol.run(plan.config, packet)
        updated, report = self._read(plan, raw, state, history)
        row_plane = Plane(self.recipe.format, self.port.shape, False, report.used_scale, rows, scales)
        col_plane = None
        if self.columns:
            col_plane = Plane(self.recipe.format, self.port.shape, True, report.used_scale, columns, cscales)
        return Encoded(row_plane, col_plane, restored, second, updated, report)


def estimate(session, shape, recipe, *, peers=(), columns=False, restore=True, restore_columns=False):
    """Ask the session to admit the cast without staging or allocating a tensor."""
    session_type(session)
    job = _Cast(shape, recipe, peers, columns, restore, restore_columns)
    return session._submit(job, None, estimate=True)


def encode(session, value, recipe, *, peers=(), columns=False, restore=True, restore_columns=False):
    """Encode a dense tensor into caller-owned CPU planes and return the advanced history.

    This low-level operation is detached. Use Quantizer for a differentiable
    straight-through approximation. No caller-owned state is modified.
    """
    session_type(session)
    job = _Cast(dims(value, "source"), recipe, peers, columns, restore, restore_columns)
    job.port.check(value, "source", value.device)
    return session._submit(job, value)
