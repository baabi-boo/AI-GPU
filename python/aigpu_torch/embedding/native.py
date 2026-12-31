# SPDX-License-Identifier: Apache-2.0
"""Native B2 embedding lookup, fused segmentation and row derivative jobs."""

from __future__ import annotations

import ctypes as ct
from dataclasses import asdict, dataclass
import math

import torch

from ..kernels.execution import (
    Bytes, F32, F64, Floats, Indices, MAX_U32, Schedule, U32, U64, check,
    pointer, require,
)
from ..kernels.session import Footprint
from ..nn.base import boolean
from .routing import Derivatives, Layout, MODES
from .rows import Rows


class _Shape(ct.Structure):
    _fields_ = [(key, U32) for key in (
        "rows", "width", "tokens", "bags", "mode", "flags", "padding", "format",
    )] + [(key, F32) for key in ("multiplier", "max_norm", "order", "epsilon")]


_RESULTS = ("output", "d_table", "d_samples", "row_ids", "updated", "source")


class _Sizes(ct.Structure):
    _fields_ = [(key, U64) for key in (
        "table_bytes", "scale_bytes", *_RESULTS, "workspace_bytes", "device_bytes",
        "staging_bytes", "planning_bytes",
    )]


class _Summary(ct.Structure):
    _fields_ = [(key, U32) for key in (
        "active", "unique", "touched", "empty_bags", "clipped", "reserved",
    )] + [("peak_norm", F64)]


class _Arrays(ct.Structure):
    _fields_ = [
        ("table", ct.c_void_p), ("scales", Bytes), ("indices", Indices), ("offsets", Indices),
        ("samples", Floats), ("upstream", Floats), ("output", Floats), ("d_table", Floats),
        ("d_samples", Floats), ("row_ids", Indices), ("updated", Floats), ("source", Indices),
        ("summary", ct.POINTER(_Summary)),
    ]


@dataclass(frozen=True, slots=True)
class Report:
    tokens: int
    active: int
    unique: int
    touched: int
    empty_bags: int
    clipped: int
    peak_norm: float
    footprint: Footprint

    @classmethod
    def read(cls, layout, raw, footprint):
        pad_count = int(raw.active != layout.tokens)
        require(not raw.reserved and 0 <= raw.unique <= raw.active <= layout.tokens
                and bool(raw.active) == bool(raw.unique)
                and raw.touched == raw.unique + pad_count and raw.touched <= layout.capacity
                and (layout.pad is not None or not pad_count), "invalid native embedding counts")
        require(raw.empty_bags <= layout.bags and raw.clipped <= raw.touched
                and 0 <= raw.peak_norm < math.inf, "invalid native embedding statistics")
        if layout.renorm is None:
            require(not raw.clipped and not raw.peak_norm, "unexpected native norm statistics")
        return cls(layout.tokens, raw.active, raw.unique, raw.touched, raw.empty_bags,
                   raw.clipped, raw.peak_norm, footprint)

    def as_record(self):
        return {**asdict(self), "footprint": self.footprint.as_record()}


@dataclass(frozen=True, slots=True, eq=False)
class Result:
    """Explicit FP32 outputs on the index device. No input has been modified."""

    output: torch.Tensor
    report: Report
    table_gradient: torch.Tensor | Rows | None
    sample_gradient: torch.Tensor | None
    updates: Rows | None
    winners: torch.Tensor | None


def _stage(value, dtype=torch.float32):
    if value is None:
        return None
    return value.detach().resolve_neg().to(device="cpu", dtype=dtype, copy=True,
                                           memory_format=torch.contiguous_format)


def _optional(value, kind):
    return None if value is None or not value.numel() else pointer(value, kind)


def _host_table(layout, value, sizes):
    if layout.table.format is None:
        data, scales, kind = _stage(value), None, Floats
    else:
        data = _stage(value.payload, torch.uint8)
        scales = _stage(value.scales, torch.uint8)
        kind = Bytes
    require(data.nbytes == sizes.table_bytes
            and (scales.nbytes if scales is not None else 0) == sizes.scale_bytes,
            "embedding storage changed after admission")
    return data, scales, kind


def _bind(layout, sizes, operands, gradients):
    weight, indices, offsets, samples, upstream = operands
    layout.verify(*operands)
    check(bool(gradients) == (upstream is not None), "derivatives require matching upstream")
    ids, edges = layout.routes(indices, offsets)
    data, scales, kind = _host_table(layout, weight, sizes)
    sources = dict(scales=scales, indices=ids, offsets=edges,
                   samples=_stage(samples), upstream=_stage(upstream))
    outputs = {}
    for name in _RESULTS:
        dtype = torch.uint32 if name in ("row_ids", "source") else torch.float32
        outputs[name] = torch.empty(getattr(sizes, name), device="cpu", dtype=dtype)
    summary = _Summary()
    arrays = _Arrays()
    arrays.table = ct.cast(pointer(data, kind), ct.c_void_p)
    pointers = dict(_Arrays._fields_)
    for key, value in (*sources.items(), *outputs.items()):
        setattr(arrays, key, _optional(value, pointers[key]))
    arrays.summary = ct.pointer(summary)
    return arrays, (data, sources), outputs, summary


def _rows(layout, report, out, count, key):
    shape = layout.table
    ids = out["row_ids"][:count].long()
    values = out[key].view(-1, shape.width)[:count]
    if key == "updated" and report.touched > report.unique:
        require(ids[-1].item() == layout.pad, "invalid padding row in norm updates")
        # The native contract places padding last. Return canonical
        # sorted row IDs for reuse with gradient combiners.
        ids, permutation = torch.sort(ids)
        values = values.index_select(0, permutation)
    return Rows(shape.rows, ids.to(layout.device), values.to(layout.device))


def _publish(job, plan, out, raw):
    layout, deriv = job.layout, job.derivatives
    report = Report.read(layout, raw, plan.footprint)
    y = out["output"].view(layout.output_shape).to(layout.device)
    table = samples = updates = winners = None
    if deriv.sparse:
        table = _rows(layout, report, out, report.unique, "d_table")
    elif deriv.table:
        table = out["d_table"].view(layout.table.shape).to(layout.device)
    if deriv.samples:
        samples = out["d_samples"].view(layout.index_shape).to(layout.device)
    if layout.renorm is not None:
        updates = _rows(layout, report, out, report.touched, "updated")
    if job.winners:
        positions = out["source"].long()
        positions.masked_fill_(positions == MAX_U32, -1)
        require(not bool((positions >= layout.tokens).any()), "invalid native winning position")
        winners = positions.view(layout.output_shape).to(layout.device)
    return Result(y, report, table, samples, updates, winners)


@dataclass(frozen=True, slots=True)
class Job:
    layout: Layout
    derivatives: Derivatives
    winners: bool

    def __post_init__(self):
        self.derivatives.validate(self.layout)
        boolean(self.winners, "winners")
        check(not self.winners or self.layout.mode == "max", "winning positions require max mode")

    @property
    def name(self):
        return "embedding." + self.layout.mode

    @property
    def outputs(self):
        names = ["output", "report"]
        if self.winners:
            names.append("winners")
        if self.layout.renorm:
            names.append("updates")
        return names

    def _shape(self):
        layout, deriv = self.layout, self.derivatives
        table = layout.table
        renorm = layout.renorm
        switches = (
            layout.pad is not None, layout.sample_dtype is not None, deriv.by_frequency,
            deriv.table, deriv.samples, deriv.sparse, renorm is not None, table.format is not None,
            table.columns, self.winners,
        )
        flags = sum(int(active) << i for i, active in enumerate(switches))
        return _Shape(table.rows, table.width, layout.tokens, layout.bags, MODES.index(layout.mode),
                      flags, layout.pad or 0, table.code, table.multiplier,
                      renorm.max_norm if renorm else 0., renorm.order if renorm else 0.,
                      renorm.epsilon if renorm else 0.)

    def prepare(self, context, gradients):
        require(ct.sizeof(_Shape) == 48 and ct.sizeof(_Sizes) == 96 and ct.sizeof(_Summary) == 32
                and ct.sizeof(_Arrays) == 13 * ct.sizeof(ct.c_void_p), "embedding ABI size mismatch")
        require(self.derivatives.names == tuple(gradients), "inconsistent embedding derivatives")
        layout = self.layout
        config = self._shape()
        protocol = context.protocol("aigpu_emb", _Shape, _Sizes, _Arrays)
        sizes = protocol.requirements(config)
        counts = self.derivatives.counts(layout, self.winners)
        require((sizes.table_bytes, sizes.scale_bytes) == layout.table.volumes
                and tuple(getattr(sizes, key) for key in _RESULTS) == counts,
                "inconsistent native embedding lengths")
        returned = 4 * sum(counts) + ct.sizeof(_Summary)
        require(sizes.staging_bytes == returned and sizes.workspace_bytes <= sizes.planning_bytes
                and sizes.workspace_bytes <= sizes.device_bytes, "invalid embedding workspace")
        controls = layout.tokens + layout.offset_count
        samples = layout.tokens if layout.sample_dtype is not None else 0
        upstream = layout.volume if gradients else 0
        incoming = sum(layout.table.volumes) + 4 * (controls + samples + upstream)
        # Staged uint32 control arrays are narrowed only after range
        # validation in int64. Exclude framework allocations for returned
        # objects, tensor bookkeeping, autograd and the caller's inputs.
        scratch = returned + sizes.planning_bytes + 8 * controls
        device = sizes.device_bytes if context.native is not None else 0
        return Schedule(Footprint(incoming, returned, scratch, device), config, protocol, sizes)

    @torch.no_grad()
    def execute(self, context, plan, operands, gradients):
        arrays, owners, out, summary = _bind(self.layout, plan.extra, operands, gradients)
        # Retain every private source, including the temporary packed
        # byte planes, through the synchronous native transaction.
        plan.protocol.run(plan.config, arrays)
        del owners
        return _publish(self, plan, out, summary)

    def submit(self, session, operands=None, *, estimate=False):
        return session._submit(self, operands, self.derivatives.names, estimate=estimate)
