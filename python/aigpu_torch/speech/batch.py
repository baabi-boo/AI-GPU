# SPDX-License-Identifier: Apache-2.0
"""Length-aware grouping and loss reduction for ragged acoustic inputs."""

from __future__ import annotations

from dataclasses import dataclass, replace

import torch
from torch.nn import functional as F

from ..kernels.execution import check, integer, select
from ..kernels.session import Footprint, ResourceError
from ..nn.base import boolean
from .loss import CTC, Occupancy
from .transcript import Transcript, _canonical, _index_shape


def _indices(order, device):
    return torch.tensor(order, dtype=torch.long, device=device)


def _gather(data, rows):
    return data.index_select(0, _indices(rows, data.device))


@dataclass(frozen=True, slots=True)
class Group:
    """Source rows, physical frame count and target width of an acoustic batch."""

    rows: tuple[int, ...]
    time: int
    width: int

    @property
    def frames(self):
        return len(self.rows) * self.time

    @property
    def cells(self):
        return self.frames * (2 * self.width + 1)

    def transcript(self, source):
        """Copy active label columns and optional timing constraints for this group."""
        def subset(value):
            if value is None:
                return None
            portion = value if value.ndim == 1 else value[:, :self.width]
            return _gather(portion.long(), self.rows)
        return Transcript(*(subset(v) for v in (source.labels, source.lengths, source.first, source.stop)))


@dataclass(frozen=True, slots=True)
class Partition:
    groups: tuple[Group, ...]
    restore: tuple[int, ...]
    active_frames: int
    active_cells: int

    @property
    def frames(self):
        return sum(g.frames for g in self.groups)

    @property
    def cells(self):
        return sum(g.cells for g in self.groups)

    @property
    def padding(self):
        return self.frames - self.active_frames

    @property
    def peak_frames(self):
        return max(g.frames for g in self.groups)

    @property
    def peak_cells(self):
        return max(g.cells for g in self.groups)

    def assemble(self, blocks):
        """Undo the row permutation while preserving the autograd connection."""
        blocks = tuple(blocks)
        check(len(blocks) == len(self.groups), "wrong number of group results")
        for x, group in zip(blocks, self.groups, strict=True):
            check(x.ndim and x.shape[0] == len(group.rows), "wrong group result batch size")
        packed = torch.cat(blocks, dim=0)
        return _gather(packed, self.restore)


@dataclass(frozen=True, slots=True)
class GroupCost:
    batch: Group
    forward: Footprint
    backward: Footprint | None

    @property
    def staging(self):
        return max(self.forward.staging, self.backward.staging if self.backward else 0)

    @property
    def device(self):
        return max(self.forward.device, self.backward.device if self.backward else 0)


@dataclass(frozen=True, slots=True)
class TrainingCost:
    partition: Partition
    groups: tuple[GroupCost, ...]

    @property
    def calls(self):
        return len(self.groups) + sum(g.backward is not None for g in self.groups)

    @property
    def peak_staging(self):
        return max(g.staging for g in self.groups)

    @property
    def peak_device(self):
        return max(g.device for g in self.groups)

    @property
    def traffic(self):
        return sum(f.inputs + f.outputs for g in self.groups for f in (g.forward, g.backward) if f)


def _extents(tensor, role):
    _index_shape(tensor, 1, role)
    return _canonical(tensor, role).tolist()


def _ordered(lengths, labels, order):
    rows = range(len(lengths))
    if order == "given":
        return tuple(rows)
    if order == "targets":
        return sorted(rows, key=lambda i: (labels[i], lengths[i]))
    if order == "work":
        return sorted(rows, key=lambda i: (max(1, lengths[i]) * (2 * labels[i] + 1), lengths[i]))
    return sorted(rows, key=lambda i: (lengths[i], labels[i]))


def _partition(policy, lengths, labels, classes):
    """Find the minimum number of feasible calls and then minimize footprint.

    For a fixed row order every suffix has an optimal shorter prefix.
    Expanding the suffix only increases either capacity measure, so a
    failed candidate also excludes all longer suffixes at that position.
    """
    order = _ordered(lengths, labels, policy.order)
    count = len(order)
    best = [(0, 0)]
    links = []
    for end in range(1, count + 1):
        score = choice = None
        width, time = 0, 1
        for start in range(end - 1, max(-1, end - policy.max_batch - 1), -1):
            idx = order[start]
            width = max(width, labels[idx])
            time = max(time, lengths[idx])
            frames = (end - start) * time
            cells = frames * (2 * width + 1)
            if frames > policy.max_frames or cells > policy.max_cells:
                break
            requests, work = best[start]
            candidate = requests + 1, work + cells + classes * frames
            if score is None or candidate < score:
                score = candidate
                choice = (start, time, width)
        if choice is None:
            raise ResourceError(f"row {order[end - 1]} alone exceeds the frame or lattice limit")
        links.append(choice)
        best.append(score)
    blocks = []
    end = count
    while end:
        start, time, width = links[end - 1]
        blocks.append(Group(tuple(order[start:end]), time, width))
        end = start
    inverse = [0] * count
    for destination, source in enumerate(order):
        inverse[source] = destination
    work = sum(n * (2 * k + 1) for n, k in zip(lengths, labels, strict=True))
    return Partition(tuple(reversed(blocks)), tuple(inverse), sum(lengths), work)


@dataclass(frozen=True, slots=True)
class Batching:
    """Group by lengths under independent row, frame and expanded-state ceilings."""

    max_batch: int
    max_frames: int = (1 << 63) - 1
    max_cells: int = (1 << 63) - 1
    order: str = "frames"

    def __post_init__(self):
        integer(self.max_batch, "maximum batch size", high=4096)
        integer(self.max_frames, "frame budget", high=(1 << 63) - 1)
        integer(self.max_cells, "state budget", high=(1 << 63) - 1)
        select(self.order, ("frames", "targets", "work", "given"), "row order")

    def partition(self, input_lengths, target_lengths, *, classes=1):
        """Plan contiguous groups after a stable sort. A zero-frame group needs one physical row."""
        integer(classes, "class count")
        lengths = _extents(input_lengths, "input lengths")
        sizes = _extents(target_lengths, "target lengths")
        check(len(lengths) == len(sizes), "different input and target batch sizes")
        return _partition(self, lengths, sizes, classes)

    def _plan(self, session, spec, scores, targets, input_lengths, weights, bias, posterior):
        check(isinstance(spec, CTC), "expected a CTC specification")
        boolean(posterior, "posterior")
        full, args = spec._bind(scores, targets, input_lengths, weights, bias, posterior)
        full.validate(args)
        lengths = _extents(args["input_lengths"], "input lengths")
        sizes = _extents(args["target_lengths"], "target lengths")
        check(max(lengths) <= full.time and max(sizes) <= full.targets, "length exceeds tensor storage")
        partition = _partition(self, lengths, sizes, full.classes)
        gradients = tuple(name for name, item in args.items() if item.requires_grad and torch.is_grad_enabled())
        costs = []
        for group in partition.groups:
            job = _subset(full, group)
            forward = job.estimate(session)
            backward = job.estimate(session, gradients) if gradients else None
            costs.append(GroupCost(group, forward, backward))
        return TrainingCost(partition, tuple(costs)), full, args

    def estimate(self, session, spec, scores, targets, input_lengths=None, *,
                 weights=None, bias=None, posterior=False):
        """Preflight both directions of every kernel call without gathering the score rows."""
        return self._plan(session, spec, scores, targets, input_lengths, weights, bias, posterior)[0]

    def loss(self, session, spec, scores, targets, input_lengths=None, *,
             weights=None, bias=None, posterior=False):
        """Run bucket-local unreduced objectives, undo sorting, and reduce across the full batch."""
        plan, full, args = self._plan(session, spec, scores, targets, input_lengths, weights, bias, posterior)
        losses = []
        posteriors = []
        # Cast common operands once to accumulate their gradients in FP32.
        # Gather only each group's active slice from the original scores.
        shared = bias.float() if bias is not None else None
        source = targets.to(scores.device)
        for g in plan.partition.groups:
            x = _gather(scores[:, :g.time], g.rows)
            transcript = g.transcript(source)
            inputs = _gather(args["input_lengths"].long(), g.rows)
            w = _gather(weights, g.rows) if weights is not None else None
            kernel = _subset(full, g).spec
            if posterior:
                value, prob = kernel.occupancy(session, x, transcript, inputs, weights=w, bias=shared)
                posteriors.append(F.pad(prob, (0, 0, 0, full.time - g.time)))
            else:
                value = kernel(session, x, transcript, inputs, weights=w, bias=shared)
            losses.append(value)
        combined = plan.partition.assemble(losses)
        if spec.reduction != "none":
            # An FP32 sum may overflow before the divisor is applied
            # even when every row and the final mean fit comfortably.
            aggregate = combined.double()
            if spec.reduction == "mean":
                aggregate = aggregate / source.lengths.long().clamp_min(1)
            reduced = aggregate.sum() if spec.reduction == "sum" else aggregate.mean()
            if not abs(reduced.detach().item()) <= torch.finfo(torch.float32).max:
                raise OverflowError("grouped CTC reduction exceeds FP32 range")
            combined = reduced.float()
        if posterior:
            return Occupancy(combined, plan.partition.assemble(posteriors))
        return combined


def _subset(full, group):
    stride = min(full.spec.stride, group.time) if full.spec.stride is not None else None
    policy = replace(full.spec, reduction="none", stride=stride)
    supplied = full.supplied
    if not group.width:
        supplied = supplied.difference(("targets", "first", "stop"))
    return replace(full, batch=len(group.rows), time=group.time, targets=group.width,
                   spec=policy, supplied=supplied)
