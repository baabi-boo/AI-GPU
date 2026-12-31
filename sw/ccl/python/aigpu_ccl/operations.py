# SPDX-License-Identifier: Apache-2.0
"""One-shot synchronous collectives with shape inference."""

from __future__ import annotations

from contextlib import nullcontext

from . import _abi
from ._util import array, axis_index, instance, integer, sequence
from .plan import Plan
from .request import Options, Request
from .topology import Topology


def _tensor(value, name):
    item = array(value, name)
    integer(item.ndim, "tensor dimensions", _abi.MAX_DIMENSIONS, 1)
    return item


def _tensors(arrays, *, axis=None):
    sources = sequence(arrays, "rank tensors", minimum=1)
    base = _tensor(sources[0], "input 0")
    split = None if axis is None else axis_index(axis, base.ndim)
    for rank, other in enumerate(sources[1:], 1):
        value = array(other, f"input {rank}", dtype=base.dtype)
        if value.ndim != base.ndim or any(
                a != b and i != split for i, (a, b) in enumerate(zip(base.shape, value.shape))):
            raise ValueError(f"shape {value.shape} on rank {rank} does not match {base.shape}")
    return sources


def _rooted(source, ranks, root):
    n = integer(ranks, "ranks", _abi.MAX_RANKS, 1)
    root = integer(root, "root", n - 1)
    items = [None] * n
    items[root] = _tensor(source, "root input")
    return items


def _run(request, sources, topology, options):
    manager = (Topology.uniform(len(sources)) if topology is None
               else nullcontext(instance(topology, Topology, "topology")))
    with manager as graph:
        if graph.info.ranks != len(sources):
            raise ValueError("tensor count differs from communicator size")
        with Plan.compile(graph, request, options) as plan:
            return plan.execute(sources).outputs


def all_reduce(arrays, reduction="sum", *, overflow="saturate", topology=None, options=Options()):
    """Reduce equal tensors and return one result per rank."""
    sources = _tensors(arrays)
    sample = sources[0]
    request = Request("all_reduce", sample.dtype, sample.shape, reduction=reduction,
                      overflow=overflow)
    return _run(request, sources, topology, options)


def reduce(arrays, root=0, reduction="sum", *, overflow="saturate", topology=None, options=Options()):
    """Reduce equal tensors at one rank and return that tensor."""
    sources = _tensors(arrays)
    sample = sources[0]
    request = Request("reduce", sample.dtype, sample.shape, reduction=reduction, overflow=overflow,
                      root=root)
    return _run(request, sources, topology, options)[request.root]


def broadcast(array, ranks, root=0, *, topology=None, options=Options()):
    """Replicate a single input to all ranks, including a separate result at root."""
    sources = _rooted(array, ranks, root)
    request = Request("broadcast", array.dtype, array.shape, root=root)
    return _run(request, sources, topology, options)


def _gather(operation, arrays, axis, root, topology, options):
    sources = _tensors(arrays, axis=axis)
    sample = sources[0]
    axis = axis_index(axis, sample.ndim)
    lengths = tuple(value.shape[axis] for value in sources)
    shape = list(sample.shape)
    shape[axis] = sum(lengths)
    request = Request(operation, sample.dtype, shape, axis, lengths, root=root)
    return _run(request, sources, topology, options)


def all_gather(arrays, axis=-1, *, topology=None, options=Options()):
    """Join rank shards along a common axis and replicate the result."""
    return _gather("all_gather", arrays, axis, 0, topology, options)


def gather(arrays, root=0, axis=-1, *, topology=None, options=Options()):
    """Join possibly uneven rank shards and return the result at root."""
    root = integer(root, "root", _abi.MAX_RANKS - 1)
    return _gather("gather", arrays, axis, root, topology, options)[root]


def reduce_scatter(arrays, lengths=None, axis=-1, reduction="sum", *, overflow="saturate",
                   topology=None, options=Options()):
    """Reduce equal tensors, then return the requested axis partition."""
    sources = _tensors(arrays)
    sample = sources[0]
    request = Request("reduce_scatter", sample.dtype, sample.shape, axis, lengths,
                      reduction=reduction, overflow=overflow)
    return _run(request, sources, topology, options)


def scatter(array, ranks, lengths=None, axis=-1, root=0, *, topology=None, options=Options()):
    """Partition a single root tensor in rank order. Default lengths are equal."""
    sources = _rooted(array, ranks, root)
    request = Request("scatter", array.dtype, array.shape, axis, lengths, root=root)
    return _run(request, sources, topology, options)


def all_to_all_v(arrays, counts, axis=0, *, topology=None, options=Options()):
    """Exchange groups ordered by destination. Each result is ordered by source."""
    sources = _tensors(arrays, axis=axis)
    sample = sources[0]
    axis = axis_index(axis, sample.ndim)
    shape = list(sample.shape)
    shape[axis] = 0
    request = Request("all_to_all", sample.dtype, shape, axis, counts)
    return _run(request, sources, topology, options)


def send_receive(array, ranks, source, destination, *, topology=None, options=Options()):
    """Transfer a single tensor and return the destination's independent copy."""
    sources = _rooted(array, ranks, source)
    request = Request("send_receive", array.dtype, array.shape, root=source, destination=destination)
    return _run(request, sources, topology, options)[request.destination]
