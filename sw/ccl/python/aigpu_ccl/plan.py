# SPDX-License-Identifier: Apache-2.0
"""Reusable collective programs over NumPy tensors."""

from __future__ import annotations

import ctypes as ct
import threading

from . import _abi
from ._util import instance, integer, location, operand, sequence
from .records import (Candidate, Execution, LinkStats, LocalResult, PlanInfo, RankInfo, Round,
                      Route, Segment, Statistics, Step, Transfer)
from .request import Options, Request
from .topology import Topology


class Plan(_abi.Owned):
    """A compiled schedule. Calls can execute concurrently with separate buffers."""

    __slots__ = ("_info", "_request", "_options", "_ranks")

    @classmethod
    def compile(cls, topology: Topology, request: Request, options: Options = Options()):
        instance(topology, Topology, "topology")
        api = topology._api
        operation = instance(request, Request, "request")._native()
        config = instance(options, Options, "options")._native(api)
        with topology._lease() as graph:
            plan = cls._create(api, api.Compile, graph, ct.byref(operation), ct.byref(config))
        try:
            plan._request = request
            plan._options = Options._from(config)
            with plan._lease() as handle:
                plan._info = PlanInfo._from(api.query(_abi.PlanInfo, api.GetPlan, handle))
                plan._ranks = tuple(RankInfo._from(api.query(_abi.RankInfo, api.GetRankInfo,
                                                            handle, rank))
                                    for rank in range(plan.info.ranks))
        except BaseException:
            plan.close()
            raise
        return plan

    @property
    def request(self):
        return self._request

    @property
    def options(self):
        """Budgets with any unset default fields resolved."""
        return self._options

    @property
    def info(self):
        return self._info

    def _rank(self, number):
        return integer(number, "rank", self.info.ranks - 1)

    def rank_info(self, rank):
        return self._ranks[self._rank(rank)]

    def verify(self):
        """Re-run schedule verification on the native plan."""
        with self._lease() as handle:
            self._api.check(self._api.Verify(handle))

    def candidate(self, index):
        item = self._get(_abi.Candidate, self._api.GetCandidate, integer(index, "candidate"))
        return Candidate._from(item)

    def link_stats(self, index):
        item = self._get(_abi.LinkStats, self._api.GetLinkStats, integer(index, "link"))
        return LinkStats(item.transfers, item.bytes, item.busy_ns)

    def route(self, source, destination):
        item = self._get(_abi.Route, self._api.GetRoute, self._rank(source), self._rank(destination))
        return Route(item.latency_ns, item.estimated_ns, item.bottleneck_bytes_per_us,
                     tuple(item.links[:item.hops]))

    def round(self, index):
        item = self._get(_abi.Round, self._api.GetRound, integer(index, "round"))
        return Round(item.first, item.count, item.payload_bytes, item.estimated_ns)

    def segment(self, index):
        item = self._get(_abi.Segment, self._api.GetSegment, integer(index, "segment"))
        return Segment._from(item)

    def transfer(self, index):
        item = self._get(_abi.Transfer, self._api.GetTransfer, integer(index, "transfer"))
        return Transfer(item.round, item.segment, item.source, item.destination,
                        ("combine", "copy")[item.action])

    def _inputs(self, arrays):
        n = self.info.ranks
        sources = sequence(arrays, "rank inputs", n, n)
        for rank, value in enumerate(sources):
            operand(value, self._ranks[rank].input, self.request.dtype, f"input {rank}")
        return sources

    def _outputs(self, arrays):
        dtype = self.request.dtype
        if arrays is None:
            return [rank.output.allocate(dtype) for rank in self._ranks]
        n = self.info.ranks
        destinations = list(sequence(arrays, "rank outputs", n, n))
        for rank, value in enumerate(destinations):
            operand(value, self._ranks[rank].output, dtype, f"output {rank}", output=True)
        return destinations

    def execute(self, inputs, *, outputs=None) -> Execution:
        """Synchronously run every rank as one transaction.

        Inputs and outputs may alias. Distinct nonempty outputs may not overlap.
        Do not concurrently resize or modify participating arrays.
        """
        with self._lease() as handle:
            sources = self._inputs(inputs)
            destinations = self._outputs(outputs)
            count = self.info.ranks
            bindings = (_abi.Binding * count)()
            for rank, (source, target) in enumerate(zip(sources, destinations)):
                bindings[rank] = _abi.Binding(*location(source), *location(target))
            stats = self._api.query(_abi.Statistics, self._api.Execute, handle, bindings, count)
        totals = Statistics(stats.transfers, stats.combined_elements, stats.saturated_elements,
                            stats.payload_bytes)
        return Execution(destinations, totals)

    def begin(self, rank, source):
        """Snapshot one rank. The returned participant owns its remaining state."""
        rank = self._rank(rank)
        layout = self._ranks[rank]
        checked = operand(source, layout.input, self.request.dtype, f"input {rank}")
        with self._lease() as handle:
            participant = Participant._create(self._api, self._api.Begin, handle, rank,
                                              *location(checked))
        participant._rank = rank
        participant._output = layout.output
        participant._dtype = self.request.dtype
        participant._movement = threading.Lock()
        return participant


class Participant(_abi.Owned):
    """Single rank execution with a caller-supplied packet transport.

    Each operation rechecks the expected event under a lock. Integrations
    should assign a single driver to each participant and agree on one
    plan and event numbering before exchanging packets.
    """

    __slots__ = ("_rank", "_output", "_dtype", "_movement")

    @property
    def rank(self):
        return self._rank

    def _current(self, handle):
        return Step._from(self._api.query(_abi.Step, self._api.Next, handle))

    def next(self):
        with self._movement, self._lease() as handle:
            return self._current(handle)

    def _expect(self, handle, direction, event=None):
        step = self._current(handle)
        if step.direction != direction or step.event != event:
            raise _abi.CollectiveError(_abi.Status.INVALID_ORDER,
                                       f"rank {self.rank} expects {step.direction} event {step.event}")
        return step

    def send(self, event) -> bytes:
        """Advance a send and return an immutable copy of the exact payload."""
        index = integer(event, "send event")
        with self._movement, self._lease() as handle:
            step = self._expect(handle, "send", index)
            payload = ct.create_string_buffer(step.bytes)
            self._api.check(self._api.Send(handle, index, payload, step.bytes))
            return payload.raw

    def receive(self, event, payload: bytes):
        """Consume one raw packet from the prescribed source rank."""
        if type(payload) is not bytes:
            raise TypeError("received packet must be bytes")
        index = integer(event, "receive event")
        with self._movement, self._lease() as handle:
            self._expect(handle, "receive", index)
            self._api.check(self._api.Receive(handle, index, payload, len(payload)))

    def finish(self, *, output=None) -> LocalResult:
        """Publish one local result after the final transfer has completed."""
        with self._movement, self._lease() as handle:
            self._expect(handle, "finish")
            if output is None:
                output = self._output.allocate(self._dtype)
            else:
                operand(output, self._output, self._dtype, f"output {self.rank}", output=True)
            stats = self._api.query(_abi.Size, self._api.Finish, handle, *location(output))
        return LocalResult(output, stats.value)
