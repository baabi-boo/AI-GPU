# SPDX-License-Identifier: Apache-2.0
"""Packed host staging and command lowering for named tensor ports."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import ExitStack
from dataclasses import dataclass

import numpy as np

from .._base import checked, flag, number
from ..host import Command
from .copy import CopyPlan
from .geometry import Geometry
from .layout import Layout
from .schema import sorted_items
from .spans import Limits
from .tensor import Tensor
from .transfer import check_shape


@dataclass(frozen=True, slots=True)
class Port:
    """A named affine tensor at a packed byte offset in one host staging buffer."""

    name: str
    layout: Layout
    offset: int
    nodes: int


@dataclass(frozen=True, slots=True)
class Ports:
    """Immutable description of a single upload or download slab."""

    entries: tuple[Port, ...]
    bytes: int

    @property
    def names(self):
        return tuple(item.name for item in self.entries)

    def pack(self, values=None, *, bits=False):
        """Snapshot all inputs in canonical order before submitting the first job."""
        flag(bits, "bits")
        if values is None:
            values = {}
        checked(values, Mapping)
        items = sorted_items(values) if values else ()
        if tuple(key for key, _ in items) != self.names:
            raise ValueError(f"expected inputs {self.names}")
        chunks = []
        for entry, (_, value) in zip(self.entries, items):
            array = check_shape(value, entry.layout, bits=bits)
            chunks.append(array.tobytes(order="C"))
        result = b"".join(chunks)
        if len(result) != self.bytes:
            raise RuntimeError("host array sizes changed during staging")
        return result

    def unpack(self, source, *, bits=False):
        """Turn an immutable readback into independent, dense output arrays."""
        raw = flag(bits, "bits")
        if len(checked(source, bytes)) != self.bytes:
            raise ValueError("readback length mismatch")
        result = {}
        for item in self.entries:
            layout = item.layout
            dtype = layout.scalar.bits if raw else layout.dtype
            view = np.frombuffer(source, dtype=dtype, count=layout.size, offset=item.offset)
            result[item.name] = view.reshape(layout.shape).copy()
        return result


@dataclass(frozen=True, slots=True)
class PipelineLimits:
    """Total staging bytes and graph nodes per pipeline. Each operand has separate caps."""

    staging: int = 128 << 20
    nodes: int = 4096
    tensor: Limits = Limits()

    def __post_init__(self):
        object.__setattr__(self, "staging", number(self.staging, "staging", 1 << 30, 1))
        object.__setattr__(self, "nodes", number(self.nodes, "nodes", 4096, 1))
        checked(self.tensor, Limits)


def _admit(views, lease, writing, limits):
    addresses = []
    for name, tensor in views:
        with tensor.storage() as storage:
            if not lease.owns(storage):
                raise ValueError(f"foreign storage at port {name}")
            if writing:
                if not tensor.writable(limits=limits.tensor):
                    raise ValueError(f"upload {name} needs distinct writable locations")
                # Compare absolute byte intervals, including virtual aliases.
                info = storage.info
                for run in tensor.footprint(limits.tensor).segments:
                    addresses.append((info.object, info.offset + run.start, info.offset + run.end, name))
    addresses.sort()
    for previous, current in zip(addresses, addresses[1:]):
        if previous[0] == current[0] and previous[2] > current[1]:
            raise ValueError(f"overlapping uploads {previous[3]} and {current[3]}")


def bind(stack, bindings, lease, writing, limits):
    """Retain and validate the complete port table before building graph nodes."""
    if bindings is None or not checked(bindings, Mapping):
        return Ports((), 0), ()
    views = tuple((key, stack.enter_context(checked(ref, Tensor).retain()))
                  for key, ref in sorted_items(bindings))
    entries = []
    layouts = []
    offset = nodes = 0
    for key, tensor in views:
        layout = tensor.layout
        limits.tensor.admit(layout)
        dense = Layout(layout.shape, layout.scalar)
        geometry = (Geometry(layout, dense) if writing else Geometry(dense, layout))
        layouts.append((tensor, geometry))
        entries.append(Port(key, layout, offset, geometry.runs))
        offset += layout.nbytes
        nodes += geometry.runs
        if offset > limits.staging:
            raise ValueError("pipeline exceeds staging byte limit")
        if nodes > limits.nodes:
            raise ValueError("pipeline exceeds graph node limit")
    _admit(views, lease, writing, limits)
    return Ports(tuple(entries), offset), tuple(layouts)


def _ranges(geometry):
    for box in geometry:
        for z in range(box.planes):
            for y in range(box.rows):
                dst = box.destination + z * box.dst_plane + y * box.dst_row
                src = box.source + z * box.src_plane + y * box.src_row
                yield dst, src, box.width


def connections(ports, bindings, bridge, buffer, writing):
    """Yield commands for exactly the ranges addressed by the tensor layouts."""
    for entry, (tensor, geometry) in zip(ports.entries, bindings):
        with tensor.storage() as storage:
            for dst, src, size in _ranges(geometry):
                first, second = (dst, src) if writing else (src, dst)
                with storage.slice(first, size) as region, buffer.slice(entry.offset + second, size) as host:
                    operation = bridge.upload(region, host) if writing else bridge.download(host, region)
                    with operation:
                        yield ("upload " if writing else "download ") + entry.name, operation


def body(steps, bridge, budget):
    """Expand each queue copy into its native program sequence, preserving order."""
    for operation in steps:
        if isinstance(operation, CopyPlan):
            with operation.commands(bridge, budget=budget) as commands:
                for command in commands:
                    yield "copy", command
        else:
            with checked(operation, Command).retain() as command:
                yield command.label or command.kind, command


def commands(graph, sequence):
    """Keep the original node identities for later profile attribution."""
    saved = []
    previous = ()
    with ExitStack() as refs:
        for label, command in sequence:
            node = refs.enter_context(graph.add(command, after=previous))
            saved.append((label, node))
            previous = (node,)
        if not saved:
            raise ValueError("an empty pipeline cannot launch")
        refs.pop_all()
    return tuple(saved)
