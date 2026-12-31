# SPDX-License-Identifier: Apache-2.0
"""Differentiable grouped attention with explicit rotary, masks and optional row losses."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
from math import sqrt

import torch

from .attention_layout import BlockMask, Geometry, ORDERS, PAIRINGS, Rotation, SCOPES, Sequence
from .execution import (Bytes, F32, Floats, Indices, MAX_U32, U32, U64, BinaryPort,
                        Job, Port, Schedule, check, dims, integer, pointers, require, scalar, select)
from .session import Footprint


_FLAGS = ("sequences", "bias", "mask", "keep", "slopes", "head_scales",
          "logsumexp", "entropy", "g_logsumexp", "g_entropy")
_GROUPS = {"head_scales": ("heads", 0), "slopes": ("heads", 1),
           "scale": ("shared", 0), "cap": ("shared", 1)}
_DERIVATIVES = ("query", "key", "value", "bias", "heads", "shared")


class _Shape(ct.Structure):
    _fields_ = [(name, U32) for name in (
        "batches", "queries", "keys", "heads", "kv_heads", "width", "values", "order",
        "flags", "gradients", "partitions", "left", "right", "sinks", "bias_axes",
        "mask_axes", "keep_axes", "query_block", "key_block", "block_scope", "block_entries",
        "first_position", "positions", "first_feature", "rotary_features", "pairing", "reserved",
    )] + [(name, F32) for name in ("scale", "cap", "multiplier")]


class _Sequence(ct.Structure):
    _fields_ = [(name, U32) for name in ("queries", "keys", "query_origin", "key_origin")]


class _Sizes(ct.Structure):
    _fields_ = [(name, U64) for name in (
        "query_rows", "kv_rows", "query_elements", "key_elements", "value_elements",
        "output_elements", "bias_elements", "mask_elements", "keep_elements", "rotary_elements",
        "offset_elements", "arena_bytes", "metadata_bytes", "tape_bytes", "split_bytes",
        "device_bytes",
    )]


class _Arrays(ct.Structure):
    _fields_ = [(name, Floats) for name in (
        "query", "key", "value", "bias", "slopes", "head_scales", "rotary",
    )] + [
        ("sequences", ct.POINTER(_Sequence)), ("mask", Bytes), ("keep", Bytes),
        ("offsets", Indices), ("columns", Indices),
    ] + [(name, Floats) for name in (
        "upstream", "g_logsumexp", "g_entropy", "output", "logsumexp", "entropy",
        "d_query", "d_key", "d_value", "d_bias", "d_heads", "d_shared",
    )]


def _bits(keys, names):
    return sum(1 << i for i, name in enumerate(names) if name in keys)


def _parameter(key, value):
    result = scalar(value, key, low=0.)
    if key == "scale":
        check(result > 0, "attention scale must be positive")
    return result


def _coefficients(scale, cap, width, inputs, values):
    """The descriptor depends on the actual values only at invocation.

    Use admissible placeholders for tensor-valued hyperparameters in the
    shape-only query. Data checks happen after the staging budget is met.
    """
    if scale is None:
        scale = 1 / sqrt(width)
    result = {}
    for name, value in (("scale", scale), ("cap", cap)):
        if isinstance(value, torch.Tensor):
            inputs[name] = Port(())
            values[name] = value
            result[name] = 1.
        else:
            result[name] = _parameter(name, value)
    return result["scale"], result["cap"]


@dataclass(frozen=True, slots=True)
class AttentionResult:
    output: torch.Tensor
    logsumexp: torch.Tensor | None
    entropy: torch.Tensor | None


@dataclass(frozen=True, slots=True)
class Attention:
    """Select layout and window in absolute token positions.

    Use right=0 for causal attention. Without sequence metadata, both
    origins are zero. Use Sequence.suffix for a longer KV history.
    Partitions=0 selects direct accumulation. Positive counts select
    the split reduction, including the one-partition case.
    """

    order: str = "head_major"
    partitions: int = 0
    left: int | None = None
    right: int | None = None
    sinks: int = 0
    logsumexp: bool = False
    entropy: bool = False

    def __post_init__(self):
        select(self.order, ORDERS, "order")
        integer(self.partitions, "partitions", 0)
        integer(self.sinks, "sinks", 0)
        for field in ("left", "right"):
            if getattr(self, field) is not None:
                integer(getattr(self, field), field, 0)
        for name in ("logsumexp", "entropy"):
            check(type(getattr(self, name)) is bool, f"{name} must be boolean")

    def _job(self, query, key, value, *, bias=None, mask=None, keep=None,
             multiplier=None, slopes=None, head_scales=None, scale=None, cap=0.,
             sequences=None, blocks=None, rotary=None, rotation=None):
        grid = Geometry.infer(query, key, value, self.order)
        check(self.partitions <= grid.keys and self.sinks <= grid.keys,
              "partitions and sinks must fit the key dimension")
        values = {"query": query, "key": key, "value": value}
        ports = {name: Port(tuple(tensor.shape)) for name, tensor in values.items()}
        slots = ()
        if sequences is not None:
            slots = tuple(sequences)
            check(len(slots) == grid.batches, "supply one Sequence per batch")
            for seq in slots:
                check(isinstance(seq, Sequence), "expected an attention Sequence")
                seq.check(grid)
        if blocks is not None:
            check(isinstance(blocks, BlockMask), "expected a BlockMask")
            blocks.check(grid)
        if rotary is None:
            check(rotation is None, "rotation settings require a rotary table")
        else:
            if rotation is None:
                rotation = Rotation()
            check(isinstance(rotation, Rotation), "expected Rotation metadata")
            table = dims(rotary, "rotary", minimum=3, maximum=3)
            rotation.check(table, grid.width, slots or (Sequence(grid.queries, grid.keys),))
            ports["rotary"] = Port(table, differentiable=False)
            values["rotary"] = rotary
        axes = []
        for name, plane in (("bias", bias), ("mask", mask), ("keep", keep)):
            if plane is None:
                axes.append(0)
                continue
            tensor, variation = grid.project(plane, name)
            axes.append(variation)
            ports[name] = (Port if name == "bias" else BinaryPort)(tuple(tensor.shape))
            values[name] = tensor
        if keep is None:
            check(multiplier is None, "a dropout multiplier requires a keep mask")
            factor = 0.
        else:
            factor = scalar(multiplier if multiplier is not None else 1., "multiplier", low=1.)
        for name, vector in (("slopes", slopes), ("head_scales", head_scales)):
            if vector is not None:
                ports[name] = Port((grid.heads,))
                values[name] = vector
        scale, cap = _coefficients(scale, cap, grid.width, ports, values)
        job = _Attention(self, grid, tuple(ports.items()), tuple(axes), scale, cap, factor, slots,
                         blocks, rotation)
        return job, values

    def estimate(self, session, query, key, value, *, gradients=None, **controls):
        job, values = self._job(query, key, value, **controls)
        return job.requested(session, values, gradients)

    def __call__(self, session, query, key, value, **controls):
        job, values = self._job(query, key, value, **controls)
        result = job.apply(session, values)
        answers = dict(zip(job.outputs, result.values, strict=True))
        return AttentionResult(result.output, answers.get("logsumexp"), answers.get("entropy"))


@dataclass(frozen=True, slots=True)
class _Attention(Job):
    options: Attention
    grid: Geometry
    operands: tuple[tuple[str, Port], ...]
    axes: tuple[int, int, int]
    scale: float
    cap: float
    multiplier: float
    sequences: tuple[Sequence, ...]
    blocks: BlockMask | None
    rotation: Rotation | None
    name = "attention"

    @property
    def inputs(self):
        return dict(self.operands)

    @property
    def outputs(self):
        rows = self.inputs["query"].shape[:-1]
        results = {"output": Port(rows + (self.grid.values,))}
        if self.options.logsumexp:
            results["logsumexp"] = Port(rows)
        if self.options.entropy:
            results["entropy"] = Port(rows)
        return results

    def result_type(self, key, source):
        return source["query"].dtype if key == "output" else torch.float32

    def _shape(self, gradients):
        opts = self.options
        g = self.grid
        flags = set(self.inputs) | set(self.outputs)
        if self.sequences:
            flags.add("sequences")
        if gradients:
            flags.update("g_" + key for key in self.outputs if key != "output")
        leaves = {_GROUPS[k][0] if k in _GROUPS else k for k in gradients}
        shape = _Shape(
            g.batches, g.queries, g.keys, g.heads, g.kv_heads, g.width, g.values,
            ORDERS.index(g.order), _bits(flags, _FLAGS), _bits(leaves, _DERIVATIVES),
            opts.partitions, MAX_U32 if opts.left is None else opts.left,
            MAX_U32 if opts.right is None else opts.right, opts.sinks, *self.axes,
            scale=self.scale, cap=self.cap, multiplier=self.multiplier,
        )
        blocks = self.blocks
        if blocks is not None:
            shape.query_block = blocks.query_block
            shape.key_block = blocks.key_block
            shape.block_scope = SCOPES.index(blocks.scope)
            shape.block_entries = len(blocks.columns)
        rot = self.rotation
        if rot is not None:
            positions, pairs, _ = self.inputs["rotary"].shape
            shape.first_position = rot.first_position
            shape.positions = positions
            shape.first_feature = rot.first_feature
            shape.rotary_features = pairs * 2
            shape.pairing = PAIRINGS.index(rot.pairing)
        return shape, leaves

    def _validate_sizes(self, sizes):
        g = self.grid
        inputs = self.inputs
        require(sizes.query_rows == g.batches * g.queries * g.heads
                and sizes.kv_rows == g.batches * g.keys * g.kv_heads
                and sizes.output_elements == self.outputs["output"].elements,
                "invalid attention row count")
        for key in ("query", "key", "value", "bias", "mask", "keep", "rotary"):
            count = inputs[key].elements if key in inputs else 0
            require(count == getattr(sizes, key + "_elements"), f"invalid attention {key} count")
        offsets = len(self.blocks.offsets) if self.blocks is not None else 0
        require(sizes.offset_elements == offsets
                and bool(sizes.split_bytes) == bool(self.options.partitions)
                and sizes.device_bytes == sizes.arena_bytes + sizes.metadata_bytes
                + sizes.tape_bytes + sizes.split_bytes, "invalid attention workspace counts")

    def prepare(self, context, gradients):
        require(ct.sizeof(_Shape) == 120 and ct.sizeof(_Sizes) == 128 and ct.sizeof(_Sequence) == 16
                and ct.sizeof(_Arrays) == 24 * ct.sizeof(ct.c_void_p)
                and _Arrays.output.offset == 15 * ct.sizeof(ct.c_void_p), "attention ABI mismatch")
        shape, leaves = self._shape(gradients)
        protocol = context.protocol("aigpu_attn", _Shape, _Sizes, _Arrays)
        sizes = protocol.requirements(shape)
        self._validate_sizes(sizes)
        read, write = self.volumes(gradients)
        read += ct.sizeof(_Sequence) * len(self.sequences)
        if self.blocks is not None:
            read += self.blocks.nbytes
        temporary = {}
        if "heads" in leaves:
            temporary["heads"] = Port((self.grid.heads, 2))
        if "shared" in leaves:
            temporary["shared"] = Port((2,))
        scratch = sizes.arena_bytes + sizes.metadata_bytes + sum(p.nbytes for p in temporary.values())
        if context.native is None:
            scratch += sizes.tape_bytes + sizes.split_bytes
        else:
            scratch += sizes.metadata_bytes
        memory = Footprint(read, write, scratch, 0 if context.native is None else sizes.device_bytes)
        return Schedule(memory, shape, protocol, temporary)

    def _metadata(self, arrays):
        # Setting a ctypes pointer field from its array retains the Python
        # owner for the entire call. Empty CSR columns use a null pointer.
        if self.sequences:
            packets = (_Sequence * len(self.sequences))()
            for i, seq in enumerate(self.sequences):
                packets[i] = _Sequence(*seq.fields())
            arrays.sequences = packets
        if self.blocks is not None:
            offsets = self.blocks.offsets
            columns = self.blocks.columns
            arrays.offsets = (U32 * len(offsets))(*offsets)
            if columns:
                arrays.columns = (U32 * len(columns))(*columns)

    def invoke(self, context, plan, data):
        arrays = _Arrays()
        self._metadata(arrays)
        inputs = dict(data.inputs)
        for name in ("scale", "cap"):
            if name in inputs:
                value = float(inputs.pop(name))
                setattr(plan.config, name, _parameter(name, value))
        reverse = {key: p.allocate() for key, p in plan.extra.items()}
        reverse.update((k, v) for k, v in data.derivatives.items() if k not in _GROUPS)
        pointers(arrays, **inputs, **data.outputs, upstream=data.upstream.get("output"),
                 g_logsumexp=data.upstream.get("logsumexp"), g_entropy=data.upstream.get("entropy"),
                 **{"d_" + k: v for k, v in reverse.items()})
        plan.protocol.run(plan.config, arrays)
        for name, destination in data.derivatives.items():
            if name in _GROUPS:
                group, index = _GROUPS[name]
                destination.copy_(reverse[group][..., index])


def attention(session, query, key, value, *, mask=None, bias=None, causal=False, order="head_major",
              scale=None, cap=0., left=None, right=None, sinks=0, partitions=0,
              sequences=None, blocks=None, slopes=None, head_scales=None,
              keep=None, multiplier=None, rotary=None, rotation=None):
    """Grouped scaled dot-product attention with an explicit deterministic dropout mask."""
    check(type(causal) is bool, "causal must be boolean")
    check(not causal or right is None, "supply causal or right, not both")
    spec = Attention(order, partitions, left, 0 if causal else right, sinks)
    return spec(session, query, key, value, bias=bias, mask=mask, keep=keep,
                multiplier=multiplier, slopes=slopes, head_scales=head_scales, scale=scale,
                cap=cap, blocks=blocks, sequences=sequences, rotary=rotary, rotation=rotation).output
