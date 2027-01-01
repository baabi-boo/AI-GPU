# SPDX-License-Identifier: Apache-2.0
"""Gather typed source windows and stage binary32 partial sums in private files."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from aigpu_sdk.checkpoint import save_weights
from aigpu_sdk.extent import FileTensor
from aigpu_sdk.weights import WeightLimits, open_weights
from aigpu_sdk.windows import read_window

from ..ir import ArithmeticFault, DType, InvalidIR, Layout, Tensor
from ..ir.tensor import storage_dtype

from .traffic import IO, metadata


_DTYPE = {DType.FP16: "F16", DType.BF16: "BF16", DType.FP32: "F32"}
_EXPONENT = {DType.FP16: 0x7c00, DType.BF16: 0x7f80, DType.FP32: 0x7f800000}


def _finite(value, name, tile):
    """Check storage words directly, before widening or doing arithmetic."""
    dtype = value.type.dtype
    exponent = _EXPONENT[dtype]
    words = np.frombuffer(value.data, dtype=f"<u{dtype.bytes}")
    block = 65536
    for offset in range(0, words.size, block):
        bad = (words[offset:offset+block] & exponent) == exponent
        if np.any(bad):
            i = offset+int(bad.argmax())
            raise ArithmeticFault(f"tile {tile.index} {name}: nonfinite storage element {i}")


def _physical(spec, raw):
    if spec.layout == Layout.ROW:
        return Tensor(spec, raw)
    data = np.frombuffer(raw, dtype=storage_dtype(spec.dtype))
    return Tensor(spec, data.reshape(spec.shape).transpose(spec.storage_order).tobytes())


def _check(store, ports):
    if set(store) != {p.name for p in ports}:
        raise InvalidIR("checkpoint keys differ from stream signature")
    for p in ports:
        info = store.info(p.name)
        if info.dtype != _DTYPE[p.type.dtype] or info.shape != p.type.shape:
            raise InvalidIR(f"{p.name}: expected {_DTYPE[p.type.dtype]} with shape {p.type.shape}")


@contextmanager
def sources(plan, directory):
    with open_weights(directory, limits=WeightLimits(max_read=plan.limits.window_bytes)) as store:
        _check(store, plan.inputs)
        yield store


def destination(directory):
    root = Path(directory).absolute()
    if root.parent != root.parent.resolve(strict=True):
        raise InvalidIR("ambiguous output parent")
    if os.path.lexists(root):
        raise FileExistsError(root)
    return root


@contextmanager
def _open_planes(plan, root):
    # Sparse zero initialization also defines the untouched off-diagonal
    # entries in gradients of repeated-index operands.
    with ExitStack() as stack:
        streams = {}
        for item in plan.targets:
            for plane in item.planes:
                stream = stack.enter_context((root/plane).open("x+b"))
                stream.truncate(item.result.type.nbytes)
                streams[plane] = stream
        yield streams


class Storage:
    def __init__(self, plan, inputs, scratch):
        self.plan = plan
        self.inputs = inputs
        self.scratch = scratch
        self.io = IO()

    def arguments(self, tile):
        plan = self.plan
        types = plan.variants[tile.variant].graph.types
        max_runs = plan.limits.window_runs
        data = {}
        for port in plan.inputs:
            box = port.window(tile)
            raw = read_window(self.inputs, port.name, box, max_runs=max_runs)
            tensor = _physical(types[port.name], raw)
            _finite(tensor, port.name, tile)
            data[port.name] = tensor
            self.io += IO(source_bytes=len(raw), source_runs=box.runs)
        for update in plan.targets:
            if not update.reduction:
                continue
            box = update.result.window(tile)
            for plane, name in zip(update.planes, update.prior, strict=True):
                prior = box.gather(self.scratch[plane], 4, max_runs=max_runs,
                                   max_bytes=plan.limits.window_bytes)
                data[name] = Tensor(types[name], prior)
                self.io += IO(prior_bytes=len(prior), prior_runs=box.runs)
            if update.done:
                data[update.done] = Tensor.splat(types[update.done], update.result.last(tile))
        return data

    def accept(self, tile, outputs):
        graph = self.plan.variants[tile.variant].graph
        if set(outputs) != set(graph.outputs):
            raise InvalidIR(f"tile {tile.index}: result inventory mismatch")
        for name, value in outputs.items():
            if type(value) is not Tensor or value.type != graph.types[name]:
                raise InvalidIR(f"tile {tile.index}: inconsistent type for {name}")
            _finite(value, name, tile)
        for update in self.plan.targets:
            box = update.result.window(tile)
            for plane in update.planes:
                raw = outputs[plane].data
                box.scatter(self.scratch[plane], raw, 4, max_runs=self.plan.limits.window_runs)
                self.io += IO(written_bytes=len(raw), written_runs=box.runs)


def _export(plan, scratch, root, plan_sha256, trace_sha256):
    source = {p.name: FileTensor(scratch/p.name, "F32", p.type.shape) for p in plan.outputs}
    options = plan.export
    return save_weights(root, source, metadata=metadata(plan_sha256, trace_sha256),
                        max_shard_bytes=options.shard_bytes, chunk_bytes=options.chunk_bytes,
                        limits=options.limits)


def apply(plan, store, root, invocation, trace):
    """Publish after every block is checked and file traffic agrees with the plan."""
    with TemporaryDirectory(prefix=".stream-", dir=root.parent) as temporary:
        scratch = Path(temporary)
        with _open_planes(plan, scratch) as files:
            storage = Storage(plan, store, files)
            for tile in plan.grid:
                _execute(storage, tile, invocation, trace)
            if storage.io != plan.traffic.demand.io:
                raise InvalidIR("executed storage traffic differs from dry run")
        trace.complete()
        return _export(plan, scratch, root, trace.plan_sha256, trace.hexdigest())


def _execute(storage, tile, invocation, trace):
    # Scope all intermediate tensors to one call, including the return
    # from the backend. The next invocation may use a different shape.
    before = storage.io
    values = storage.arguments(tile)
    outputs, stats = invocation(tile.variant, values)
    storage.accept(tile, outputs)
    if before+storage.plan.demands[tile.variant] != storage.io:
        raise InvalidIR(f"tile {tile.index}: per-variant storage traffic mismatch")
    trace.record(tile, values, outputs, stats)
