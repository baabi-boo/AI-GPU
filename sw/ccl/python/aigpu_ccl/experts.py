# SPDX-License-Identifier: Apache-2.0
"""Two-way all-to-all expert dispatch and weighted return."""

from __future__ import annotations

from dataclasses import dataclass
from math import prod

import numpy as np

from . import _abi
from ._util import array, instance, integer, sequence
from .conversions import decode
from .plan import Plan
from .records import Execution, Statistics
from .request import Options, Request
from .routing import ExpertRouting
from .topology import Topology


def _features(value, name):
    shape = sequence(value, name, _abi.MAX_DIMENSIONS - 1, 1)
    return tuple(integer(extent, name, lower=1) for extent in shape)


def _combine(source, values, output_shape, library):
    shape = (source.tokens, *output_shape)
    # A chunk may start or end in the middle of a token's choices. The
    # global lane order and repeated-index add preserve a fixed sum order.
    result = np.zeros(shape, dtype=np.float64)
    row_elements = prod(output_shape)
    batch = max(1, (1 << 18) // row_elements)
    for start in range(0, source.reduction_order.size, batch):
        order = source.reduction_order[start:start + batch]
        selected = values[order]
        if selected.dtype == np.dtype(np.float32):
            if not np.isfinite(selected).all():
                raise _abi.CollectiveError(_abi.Status.NON_FINITE, "nonfinite expert output")
        else:
            selected = decode(selected, library=library)
        weights = source.weights[order].reshape((-1,) + (1,) * len(output_shape))
        np.add.at(result, source.rows[order], selected * weights)
    if np.max(np.abs(result), initial=0) > np.finfo(np.float32).max:
        raise _abi.CollectiveError(_abi.Status.OVERFLOW, "weighted expert result exceeds float32")
    return result.astype(np.float32)


@dataclass(frozen=True, slots=True)
class ExpertResult:
    outputs: list[np.ndarray]
    dispatch: Statistics
    combine: Statistics


class ExpertExchange:
    """Reusable routing with separately specified expert input and output shapes.

    This runs two native host collectives. Packing, grouping and weighted
    combination use NumPy. The caller supplies the expert implementation.
    """

    def __init__(self, topology: Topology, routing: ExpertRouting, input_shape, *,
                 dtype=np.float32, output_shape=None, output_dtype=None, options=Options(),
                 result_bytes=1 << 30):
        self._routing = instance(routing, ExpertRouting, "routing")
        instance(topology, Topology, "topology")
        if topology.info.ranks != routing.ranks:
            raise ValueError("routing table does not match communicator")
        source = _features(input_shape, "expert input shape")
        target = source if output_shape is None else _features(output_shape, "expert output shape")
        output_dtype = dtype if output_dtype is None else output_dtype
        limit = integer(result_bytes, "result byte budget")
        tokens = sum(item.tokens for item in routing.sources)
        if tokens * prod(target) * 4 > limit:
            raise ValueError("weighted results exceed byte budget")
        forward = Request("all_to_all", dtype, (0, *source), lengths=routing.counts)
        reverse = Request("all_to_all", output_dtype, (0, *target), lengths=zip(*routing.counts))
        self._dispatch = Plan.compile(topology, forward, options)
        try:
            self._return = Plan.compile(topology, reverse, options)
        except BaseException:
            self._dispatch.close()
            raise

    @property
    def routing(self):
        return self._routing

    @property
    def dispatch_info(self):
        return self._dispatch.info

    @property
    def return_info(self):
        return self._return.info

    @property
    def closed(self):
        return self._dispatch.closed or self._return.closed

    def close(self):
        try:
            self._dispatch.close()
        finally:
            self._return.close()

    def _check(self):
        if self.closed:
            raise _abi.CollectiveError(_abi.Status.INVALID_HANDLE, "expert exchange closed")

    def __enter__(self):
        self._check()
        return self

    def __exit__(self, *args):
        self.close()

    def dispatch(self, inputs) -> Execution:
        """Produce one expert-grouped input per destination in routing slice order."""
        self._check()
        n = self.routing.ranks
        values = sequence(inputs, "activation tensors", n, n)
        request = self._dispatch.request
        packed = []
        for rank, source in enumerate(self.routing.sources):
            shape = (source.tokens, *request.shape[1:])
            item = array(values[rank], f"input {rank}", dtype=request.dtype, shape=shape)
            packed.append(item[source.rows])
        exchange = self._dispatch.execute(packed)
        grouped = [data[target.from_wire] for data, target in zip(exchange.outputs,
                                                                 self.routing.targets)]
        return Execution(grouped, exchange.stats)

    def combine(self, outputs) -> Execution:
        """Invert grouping and return weighted float32 results, one per source."""
        self._check()
        n = self.routing.ranks
        values = sequence(outputs, "expert outputs", n, n)
        request = self._return.request
        shape = request.shape[1:]
        packed = []
        for rank, target in enumerate(self.routing.targets):
            full = (target.to_wire.size, *shape)
            item = array(values[rank], f"expert output {rank}", dtype=request.dtype, shape=full)
            packed.append(item[target.to_wire])
        exchange = self._return.execute(packed)
        result = [_combine(source, data, shape, self._return._api.path)
                  for source, data in zip(self.routing.sources, exchange.outputs)]
        return Execution(result, exchange.stats)

    def run(self, inputs, expert) -> ExpertResult:
        """Call expert(rank, global_id, rows) once for each nonempty expert."""
        if not callable(expert):
            raise TypeError("expected an expert function")
        dispatch = self.dispatch(inputs)
        shape = self._return.request.shape[1:]
        dtype = self._return.request.dtype
        outputs = []
        for rank, (target, data) in enumerate(zip(self.routing.targets, dispatch.outputs)):
            values = np.empty((len(data), *shape), dtype=dtype)
            for segment in target.slices:
                if segment.start == segment.stop:
                    continue
                answer = expert(rank, segment.expert, data[segment.rows])
                expected = (segment.stop - segment.start, *shape)
                values[segment.rows] = array(answer, f"expert {segment.expert} output",
                                             dtype=dtype, shape=expected)
            outputs.append(values)
        combined = self.combine(outputs)
        return ExpertResult(combined.outputs, dispatch.stats, combined.stats)
