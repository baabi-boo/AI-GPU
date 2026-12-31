# SPDX-License-Identifier: Apache-2.0
"""Padded, concatenated and time-constrained CTC transcripts."""

from __future__ import annotations

from dataclasses import dataclass

import torch

from ..kernels.execution import MAX_U32, Port, check, dims, integer


_INDEX = (torch.int64, torch.int32, torch.uint32)
_MAX_SLOTS = 1 << 24


def _index_shape(data, rank, label, *, empty=False):
    check(type(data) is torch.Tensor and data.layout == torch.strided and not data.is_nested
          and data.ndim == rank and data.dtype in _INDEX and data.device.type in ("cpu", "aigpu"),
          f"{label} must be a dense {rank}D integer tensor")
    return tuple(integer(n, label, low=0 if empty else 1) for n in data.shape)


def _canonical(values, label):
    raw = values.detach().to(device="cpu", dtype=torch.long)
    if raw.numel():
        check(raw.amin().item() >= 0 and raw.amax().item() <= MAX_U32, f"{label} must fit uint32")
    return raw


class IndexPort(Port):
    """Require unsigned wire values before narrowing PyTorch control tensors."""

    __slots__ = ()

    def __init__(self, shape):
        super().__init__(shape, torch.uint32, False)

    def check_dtype(self, value, name):
        check(value.dtype in _INDEX, f"{name} must use integer indices")

    def stage(self, value):
        indices = _canonical(value, "frame or label")
        return indices.to(dtype=torch.uint32, copy=True, memory_format=torch.contiguous_format)


def frame_lengths(scores, lengths):
    batch, tokens, _ = dims(scores, "scores", minimum=3, maximum=3)
    if lengths is None:
        return torch.tensor(tokens, device=scores.device, dtype=torch.long).expand(batch)
    check(_index_shape(lengths, 1, "input lengths") == (batch,), "incorrect input length count")
    return lengths.to(scores.device)


def _capacity(rows, slots, maximum):
    integer(maximum, "transcript slot budget")
    check(rows * max(1, slots) <= maximum, "padded transcript exceeds the slot budget")


def _padded(values, lengths, rows, columns):
    # Ignore arbitrary padding, including negative sentinels. Never
    # wrap a negative active token into a large unsigned class ID.
    on_host = values.detach().to("cpu", torch.long)
    valid = torch.arange(columns, device="cpu")[None, :] < lengths[:, None]
    result = torch.where(valid, on_host, 0)
    return _canonical(result, "active label or window").reshape(rows, columns)


@dataclass(frozen=True, slots=True, eq=False)
class Transcript:
    """Labels and optional target windows with explicit lengths for each example."""

    labels: torch.Tensor
    lengths: torch.Tensor
    first: torch.Tensor | None = None
    stop: torch.Tensor | None = None

    def __post_init__(self):
        b, s = _index_shape(self.labels, 2, "labels", empty=True)
        check(b > 0 and _index_shape(self.lengths, 1, "target lengths") == (b,),
              "one target length is required per sequence")
        check((self.first is None) == (self.stop is None), "supply both target window boundaries")
        if self.first is not None:
            for key, item in (("first", self.first), ("stop", self.stop)):
                check(_index_shape(item, 2, key, empty=True) == (b, s), "incorrect target window shape")
        check(all(t.device == self.labels.device for t in (self.lengths, self.first, self.stop)
                  if t is not None), "all transcript tensors must share a device")

    @property
    def batch(self):
        return self.labels.shape[0]

    @property
    def capacity(self):
        return self.labels.shape[1]

    @classmethod
    def padded(cls, labels, lengths=None, *, first=None, stop=None, max_slots=_MAX_SLOTS):
        """Copy a padded batch, replacing ignored entries with canonical zeros."""
        rows, columns = _index_shape(labels, 2, "labels", empty=True)
        check(rows, "empty transcript batch")
        _capacity(rows, columns, max_slots)
        if lengths is None:
            counts = torch.full((rows,), columns, dtype=torch.long, device="cpu")
        else:
            check(_index_shape(lengths, 1, "target lengths") == (rows,), "incorrect target lengths")
            counts = _canonical(lengths, "target lengths").clone()
            check(counts.amax().item() <= columns, "target lengths exceed label storage")

        def clean(item, role):
            if item is None:
                return None
            check(_index_shape(item, 2, role, empty=True) == (rows, columns),
                  f"incorrect {role} dimensions")
            return _padded(item, counts, rows, columns).to(labels.device)

        return cls(clean(labels, "labels"), counts.to(labels.device),
                   clean(first, "first"), clean(stop, "stop"))

    @classmethod
    def concatenated(cls, labels, lengths, *, first=None, stop=None, max_slots=_MAX_SLOTS):
        """Expand a concatenation without requiring nonempty targets."""
        count, = _index_shape(labels, 1, "labels", empty=True)
        rows, = _index_shape(lengths, 1, "target lengths")
        _capacity(rows, 0, max_slots)
        counts = _canonical(lengths, "target lengths").clone()
        width = counts.amax().item()
        _capacity(rows, width, max_slots)
        check(counts.sum().item() == count, "concatenation length differs from target lengths")
        valid = torch.arange(width, device="cpu")[None, :] < counts[:, None]

        def unpack(data, role):
            if data is None:
                return None
            check(_index_shape(data, 1, role, empty=True) == (count,), f"incorrect {role} length")
            padded = torch.zeros((rows, width), dtype=torch.long, device="cpu")
            padded[valid] = _canonical(data, role)
            return padded.to(labels.device)

        return cls(unpack(labels, "labels"), counts.to(labels.device), unpack(first, "first"), unpack(stop, "stop"))

    @classmethod
    def rows(cls, rows, *, device=None, max_slots=_MAX_SLOTS):
        """Build a transcript from token lists or tuples. Empty rows are valid."""
        check(type(rows) in (tuple, list) and len(rows), "expected at least one transcript")
        check(all(type(row) in (tuple, list) for row in rows), "expected a sequence of label sequences")
        _capacity(len(rows), 0, max_slots)
        sizes = tuple(len(row) for row in rows)
        _capacity(len(rows), max(sizes), max_slots)
        labels = [integer(value, "label", low=0) for row in rows for value in row]
        ids = torch.tensor(labels, device="cpu", dtype=torch.long)
        counts = torch.tensor(sizes, device="cpu", dtype=torch.long)
        result = cls.concatenated(ids, counts, max_slots=max_slots)
        return result if device is None else result.to(device)

    def to(self, device):
        if self.labels.device == torch.device(device):
            return self
        return Transcript(*(None if t is None else t.to(device)
                            for t in (self.labels, self.lengths, self.first, self.stop)))

    def arguments(self):
        result = {"target_lengths": self.lengths}
        if self.capacity:
            result["targets"] = self.labels
            if self.first is not None:
                result.update(first=self.first, stop=self.stop)
        return result

    def minimum_frames(self):
        """Return earliest completion, or -1 for inconsistent windows.

        Repeated neighboring tokens require an intervening blank.
        This bound ignores input length. It accounts for required
        wait frames before a lower target window boundary.
        """
        counts = _canonical(self.lengths, "target lengths")
        check(counts.amax().item() <= self.capacity, "target length exceeds storage")
        labels = self.labels.to("cpu", torch.long)
        first = self.first.to("cpu", torch.long) if self.first is not None else None
        stop = self.stop.to("cpu", torch.long) if self.stop is not None else None
        result = torch.zeros(self.batch, dtype=torch.long, device="cpu")
        possible = torch.ones(self.batch, dtype=torch.bool, device="cpu")
        for pos in range(counts.amax().item()):
            enabled = counts > pos
            next_frame = result
            if pos:
                next_frame = next_frame + (labels[:, pos] == labels[:, pos - 1]).long()
            if first is not None:
                next_frame = torch.maximum(next_frame, first[:, pos])
                possible &= ~enabled | (next_frame < stop[:, pos])
            result = torch.where(enabled, next_frame + 1, result)
        return torch.where(possible, result, -1).to(self.labels.device)
