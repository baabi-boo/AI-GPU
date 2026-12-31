# SPDX-License-Identifier: Apache-2.0
"""Compile real native schedules to predict replica traffic and storage costs."""

from __future__ import annotations

from collections import Counter, OrderedDict
from dataclasses import dataclass

from .._util import instance, integer
from ..managed import Receipt
from ..plan import Plan
from ..records import PlanInfo, RankInfo
from ..request import Options, Request
from ..session import Program, ProgramInfo
from ..topology import Topology


@dataclass(frozen=True, slots=True)
class Invocation:
    """Compiled request summary shared by every bucket with the same geometry."""

    request: Request
    uses: int
    plan: PlanInfo
    program: ProgramInfo
    ranks: tuple[RankInfo, ...]

    @property
    def combinations(self):
        if self.request.operation in ("reduce", "all_reduce", "reduce_scatter"):
            return self.request.shape[0] * (self.plan.ranks - 1)
        return 0


@dataclass(frozen=True, slots=True)
class Endpoint:
    """Sums over serialized bucket execution except for peak workspace."""

    sends: int
    receives: int
    combines: int
    sent_bytes: int
    received_bytes: int
    workspace_bytes: int

    @classmethod
    def estimate(cls, rank, requests):
        def total(name):
            return sum(getattr(item.ranks[rank], name) * item.uses for item in requests)

        return cls(total("sends"), total("receives"), total("combines"), total("sent_bytes"),
                   total("received_bytes"), max(item.ranks[rank].workspace_bytes for item in requests))


@dataclass(frozen=True, slots=True)
class Reuse:
    """Expected manifest cache behavior for one pass starting empty."""

    hits: int
    misses: int
    evictions: int
    bypasses: int
    entries: int
    manifest_bytes: int
    peak_bytes: int


@dataclass(frozen=True, slots=True)
class Forecast:
    """Per-bucket native work, excluding control collectives and host-side packing.

    Estimated time is the sum of the topology model's estimates plus
    a caller-supplied per-call cost. The chosen path and integer byte
    counts can be checked independently of any timing assumption.
    """

    invocations: tuple[Invocation, ...]
    sequence: tuple[int, ...]
    endpoints: tuple[Endpoint, ...]
    launch_ns: int

    @property
    def calls(self):
        return len(self.sequence)

    def _sum(self, field):
        return sum(getattr(op.plan.estimate, field) * op.uses for op in self.invocations)

    @property
    def estimated_ns(self):
        return self._sum("estimated_ns") + self.launch_ns * self.calls

    @property
    def rounds(self):
        return self._sum("rounds")

    @property
    def payload_bytes(self):
        return self._sum("payload_bytes")

    @property
    def routed_bytes(self):
        return self._sum("routed_bytes")

    @property
    def transfers(self):
        return self._sum("transfers")

    @property
    def largest_packet(self):
        return max(item.program.largest_packet for item in self.invocations)

    @property
    def largest_manifest(self):
        return max(item.program.agreement_bytes for item in self.invocations)

    @property
    def peak_workspace(self):
        """Largest native endpoint allocation across any rank and bucket."""
        return max(endpoint.workspace_bytes for endpoint in self.endpoints)

    def cache(self, entries=16, manifest_bytes=64 << 20):
        """Simulate Group's LRU policy with an independent entry and byte limit."""
        count = integer(entries, "cache entries")
        limit = integer(manifest_bytes, "manifest bytes")
        recent = OrderedDict()
        used = peak = hits = misses = bypasses = evictions = 0
        for index in self.sequence:
            if index in recent:
                recent.move_to_end(index)
                hits += 1
                continue
            misses += 1
            size = self.invocations[index].program.agreement_bytes
            if not count or size > limit:
                bypasses += 1
                continue
            while len(recent) == count or used + size > limit:
                _, cost = recent.popitem(last=False)
                used -= cost
                evictions += 1
            recent[index] = size
            used += size
            peak = max(peak, used)
        return Reuse(hits, misses, evictions, bypasses, len(recent), used, peak)

    def check(self, report):
        """Check measured bucket counters for one completed rank.

        This compares traffic and arithmetic counts only. Equal byte
        counts cannot prove equality of tensor data or the input plan.
        """
        instance(report, Receipt, "receipt")
        if report.size != len(self.endpoints):
            raise ValueError("receipt rank count differs from forecast")
        rank = integer(report.rank, "rank", report.size - 1)
        stages = [stage for stage in report.stages if stage.totals is not None]
        if len(stages) != self.calls:
            raise ValueError("receipt bucket count differs from forecast")
        for i, stage in enumerate(stages):
            op = self.invocations[self.sequence[i]]
            local = op.ranks[rank]
            traffic = stage.report.traffic
            estimate = op.plan.estimate
            if (op.request.operation != stage.kind or estimate.transfers != stage.totals.transfers
                    or estimate.payload_bytes != stage.totals.payload_bytes
                    or op.combinations != stage.totals.combined_elements
                    or local.sent_bytes != traffic.sent_payload
                    or local.received_bytes != traffic.received_payload):
                raise ValueError(f"receipt differs from forecast for bucket {i}")
        return self


def _inspect(topology, request, uses, options):
    with Plan.compile(topology, request, options) as plan:
        plan.verify()
        with Program.prepare(plan) as program:
            ranks = tuple(plan.rank_info(i) for i in range(plan.info.ranks))
            return Invocation(request, uses, plan.info, program.info, ranks)


def predict(plan, topology, options, launch_ns):
    """Compile once per distinct native request with a bound on retained rank metadata."""
    launch = integer(launch_ns, "launch_ns", (1 << 63) - 1)
    if instance(topology, Topology, "topology").info.ranks != plan.size:
        raise ValueError("topology rank count differs from placement")
    instance(options, Options, "options")
    counts = Counter(bucket.request for bucket in plan.buckets)
    if len(counts) * plan.size > 65536:
        raise ValueError("forecast exceeds the distinct request by rank budget")
    keys = {item: i for i, item in enumerate(counts)}
    invocations = tuple(_inspect(topology, request, n, options) for request, n in counts.items())
    sequence = tuple(keys[bucket.request] for bucket in plan.buckets)
    endpoints = tuple(Endpoint.estimate(i, invocations) for i in range(plan.size))
    result = Forecast(invocations, sequence, endpoints, launch)
    if (sum(item.sent_bytes for item in endpoints) != result.payload_bytes
            or sum(item.received_bytes for item in endpoints) != result.payload_bytes
            or sum(item.sends for item in endpoints) != result.transfers
            or sum(item.receives for item in endpoints) != result.transfers):
        raise RuntimeError("native endpoint and aggregate statistics disagree")
    return result
