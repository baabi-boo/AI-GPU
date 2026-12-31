# SPDX-License-Identifier: Apache-2.0
"""Bound projection and score storage by slicing queries with complete softmax rows."""

from __future__ import annotations

from dataclasses import dataclass, replace

import torch

from ..kernels.execution import check, integer
from ..kernels.session import Footprint, ResourceError
from ..nn.base import boolean
from .native import Attention, _offset


def _ceil(n, step):
    return (n + step - 1) // step


@dataclass(frozen=True, slots=True)
class Region:
    """A rectangular query subset and the contiguous keys it may attend."""

    batch: tuple[int, int]
    query: tuple[int, int]
    memory: tuple[int, int]
    offset: int

    def slice(self, tensors, shared):
        rows, queries, keys = slice(*self.batch), slice(*self.query), slice(*self.memory)
        result = dict(tensors)
        for key in ("input", "queries", "residual"):
            if key in tensors:
                result[key] = tensors[key][rows, queries]
        result["memory"] = tensors["memory"][slice(None) if shared else rows, keys]
        if "keys" in tensors:
            result["keys"] = tensors["keys"][rows, keys]
        if "visible" in tensors:
            result["visible"] = tensors["visible"][rows, queries, keys]
        if "keep" in tensors:
            result["keep"] = tensors["keep"][rows, queries, :, keys]
        return result


def _bounds(op, begin, end, extent, trim):
    """Return a superset of all keys within any row's inclusive window."""
    if not trim:
        return 0, extent
    lo = 0 if op.left is None else max(0, begin + op.offset - op.left)
    hi = extent if op.right is None else min(extent, end + op.offset + op.right)
    if lo < hi:
        return lo, hi
    # Native descriptors need a positive key count. A single key at
    # the closest edge stays excluded by the rebased distance test.
    return (extent - 1, extent) if lo >= extent else (0, 1)


def _longest(op, length, extent, trim):
    if not trim or op.left is None or op.right is None:
        return extent
    return min(extent, op.left + length + op.right)


@dataclass(frozen=True, slots=True)
class Plan:
    """Static upper bounds for a launch, including gradient execution."""

    spec: Attention
    batch: int
    length: int
    extent: int
    batch_size: int
    query_size: int
    key_limit: int
    trim: bool
    forward: Footprint
    backward: Footprint | None

    @property
    def calls(self):
        return _ceil(self.batch, self.batch_size) * _ceil(self.length, self.query_size)

    @property
    def peak_staging(self):
        return max(self.forward.staging, self.backward.staging if self.backward else 0)

    @property
    def peak_device(self):
        return max(self.forward.device, self.backward.device if self.backward else 0)

    def regions(self):
        for batch in range(0, self.batch, self.batch_size):
            rows = batch, min(batch + self.batch_size, self.batch)
            for query in range(0, self.length, self.query_size):
                end = min(query + self.query_size, self.length)
                lo, hi = _bounds(self.spec, query, end, self.extent, self.trim)
                yield Region(rows, (query, end), (lo, hi), _offset(self.spec.offset + query - lo))


def _candidate(session, job, gradients, batches, queries, trim):
    keys = _longest(job.operator, queries, job.extent, trim)
    subset = replace(job, batch=batches, length=queries, extent=keys)
    forward = subset.estimate(session)
    backward = subset.estimate(session, gradients) if gradients else None
    return Plan(job.operator, job.batch, job.length, job.extent, batches, queries,
                keys, trim, forward, backward)


def _largest(session, job, gradients, batches, limit, trim):
    lo, hi = 1, limit
    best = None
    while lo <= hi:
        query = hi if hi == limit else (lo + hi) // 2
        try:
            best = _candidate(session, job, gradients, batches, query, trim)
        except ResourceError:
            hi = query - 1
        else:
            lo = query + 1
    return best


def _batch_candidates(count):
    while count:
        yield count
        count //= 2


def _score(plan):
    return (plan.calls, plan.spec.recompute, plan.forward.inputs * plan.calls, -plan.batch_size)


@dataclass(frozen=True, slots=True)
class Partition:
    """Search a bounded set of batch sizes for a large admissible query block.

    Shared weights and memory receive one accumulated FP32 gradient
    before conversion to reduced-precision parameter types.
    """

    max_batch: int | None = None
    max_queries: int | None = None
    trim_memory: bool = True
    allow_recompute: bool = True
    max_calls: int = 4096

    def __post_init__(self):
        if self.max_batch is not None:
            integer(self.max_batch, "maximum tile batch")
        if self.max_queries is not None:
            integer(self.max_queries, "maximum tile queries")
        integer(self.max_calls, "call limit")
        boolean(self.trim_memory, "trim_memory")
        boolean(self.allow_recompute, "allow_recompute")

    def _plan(self, session, spec, tensors, gradients):
        check(isinstance(spec, Attention), "expected a cross-attention descriptor")
        job, args = spec._bind(**tensors)
        job.validate(args)
        if gradients is None:
            gradients = tuple(k for k, v in args.items() if torch.is_grad_enabled() and v.requires_grad)
        else:
            gradients = tuple(gradients)
        batches = min(job.batch, self.max_batch or job.batch)
        queries = min(job.length, self.max_queries or job.length)
        best = None
        alternatives = [job]
        if self.allow_recompute and not spec.recompute:
            alternatives.append(replace(job, operator=replace(spec, recompute=True)))
        for variant in alternatives:
            for count in _batch_candidates(batches):
                fewest = _ceil(job.batch, count) * _ceil(job.length, queries)
                if fewest > self.max_calls or (best is not None and fewest > best.calls):
                    break
                choice = _largest(session, variant, gradients, count, queries, self.trim_memory)
                if choice is None or choice.calls > self.max_calls:
                    continue
                if best is None or _score(choice) < _score(best):
                    best = choice
                if best.calls == 1:
                    break
            if best is not None and best.calls == 1:
                break
        if best is None:
            raise ResourceError("cross-attention cannot fit the session budget and launch limit")
        # The offset is a signed wire field. Validate every origin before
        # a first submission, including a partial final block.
        for _ in best.regions():
            pass
        return best, args

    def estimate(self, session, spec, input, memory, wq, wk, wv, wo, *, gradients=None, **controls):
        tensors = dict(input=input, memory=memory, wq=wq, wk=wk, wv=wv, wo=wo, **controls)
        return self._plan(session, spec, tensors, gradients)[0]

    def __call__(self, session, spec, input, memory, wq, wk, wv, wo, **controls):
        tensors = dict(input=input, memory=memory, wq=wq, wk=wk, wv=wv, wo=wo, **controls)
        plan, args = self._plan(session, spec, tensors, None)
        if torch.is_grad_enabled() and plan.calls > 1:
            for key, tensor in args.items():
                if key not in ("input", "residual") and tensor.requires_grad:
                    args[key] = tensor.float()
        groups = []
        parts = []
        for region in plan.regions():
            op = replace(plan.spec, offset=region.offset)
            values = region.slice(args, op.shared)
            parts.append(op(session, **values))
            if region.query[1] == plan.length:
                groups.append(torch.cat(parts, dim=1) if len(parts) > 1 else parts[0])
                parts = []
        return torch.cat(groups, dim=0) if len(groups) > 1 else groups[0]
