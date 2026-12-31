# SPDX-License-Identifier: Apache-2.0
"""Functional recurrent state for packing, reordering and branching sequence batches."""

from __future__ import annotations

from dataclasses import dataclass
import math

import torch

from ..kernels.execution import check, dims, integer
from ..kernels.session import ResourceError


def _shape(value, key):
    shape = dims(value, key, minimum=3, maximum=3)
    check(value.device.type in ("cpu", "aigpu") and value.dtype == torch.float32,
          f"{key} must be an FP32 state on the CPU or aigpu")
    return shape


def _limit(count, max_bytes):
    if max_bytes is not None and count > integer(max_bytes, "state budget", 0, (1 << 63) - 1):
        raise ResourceError(f"recurrent state needs {count} bytes, limit {max_bytes}")


@dataclass(frozen=True, slots=True)
class Geometry:
    """The two recurrent stores have independent channel counts."""

    channels: int
    states: int
    features: int
    history: int

    def __post_init__(self):
        integer(self.channels, "state channels")
        integer(self.states, "states per channel")
        integer(self.features, "convolution features")
        integer(self.history, "history length", 0)

    def shapes(self, batches):
        integer(batches, "state rows")
        scan = (batches, self.channels, self.states)
        conv = (batches, self.features, self.history) if self.history else None
        return scan, conv

    def nbytes(self, batches):
        scan, conv = self.shapes(batches)
        size = 4 * (math.prod(scan) + (math.prod(conv) if conv else 0))
        return integer(size, "recurrent state bytes", 1, (1 << 63) - 1)

    def zeros(self, batches, *, device="cpu", max_bytes=None):
        _limit(self.nbytes(batches), max_bytes)
        check(torch.device(device).type in ("cpu", "aigpu"), "invalid state device")
        scan, conv = self.shapes(batches)
        return State(torch.zeros(scan, dtype=torch.float32, device=device),
                     torch.zeros(conv, dtype=torch.float32, device=device) if conv else None)

    def validate(self, state, batches, device):
        check(isinstance(state, State), "expected a sequence State")
        shape, history = state.validate()
        check((shape, history) == self.shapes(batches), "state differs from mixer geometry")
        check(state.device == device, "state is on the wrong device")


def _indices(rows, batches, device):
    if isinstance(rows, torch.Tensor):
        check(rows.ndim == 1 and rows.dtype in (torch.long, torch.int32), "expected integer row indices")
        rows = rows.detach().cpu().tolist()
    check(isinstance(rows, (list, tuple)) and rows, "empty or invalid row selection")
    numbers = [integer(i, "state row", 0, batches - 1) for i in rows]
    return torch.tensor(numbers, dtype=torch.long, device="cpu").to(device)


@dataclass(frozen=True, slots=True, eq=False)
class State:
    """An explicit batch of recurrent states, free of session and layer references."""

    scan: torch.Tensor
    history: torch.Tensor | None = None

    def __post_init__(self):
        self.validate()

    def validate(self):
        shape = _shape(self.scan, "scan state")
        if self.history is None:
            return shape, None
        history = _shape(self.history, "convolution history")
        check(shape[0] == history[0] and self.device == self.history.device,
              "recurrent state batch or device disagreement")
        return shape, history

    @property
    def device(self):
        return self.scan.device

    @property
    def batches(self):
        return self.scan.shape[0]

    @property
    def nbytes(self):
        return self.scan.nbytes + (self.history.nbytes if self.history is not None else 0)

    def _transform(self, method):
        self.validate()
        return State(method(self.scan), method(self.history) if self.history is not None else None)

    def detach(self):
        """Cut both autograd paths without allocating new storage."""
        return self._transform(torch.detach)

    def snapshot(self, *, device=None, max_bytes=None):
        """Own independent detached tensors for later restoration."""
        _limit(self.nbytes, max_bytes)
        if device is None:
            device = self.device
        check(torch.device(device).type in ("cpu", "aigpu"), "invalid snapshot device")
        return self._transform(lambda t: t.detach().to(device=device, copy=True,
                                                       memory_format=torch.contiguous_format))

    def select(self, rows, *, max_bytes=None):
        """Compact a live batch or duplicate hypotheses, keeping the gradient graph."""
        self.validate()
        index = _indices(rows, self.batches, self.device)
        _limit(self.nbytes // self.batches * index.numel(), max_bytes)
        return self._transform(lambda t: torch.index_select(t, 0, index))

    def chunks(self, sizes):
        """Produce batch views, requiring an exact partition of all rows."""
        self.validate()
        sizes = tuple(integer(s, "state chunk") for s in sizes)
        check(sum(sizes) == self.batches, "state chunk sizes must cover the batch")
        scan = self.scan.split(sizes)
        history = self.history.split(sizes) if self.history is not None else (None,) * len(sizes)
        return tuple(State(s, h) for s, h in zip(scan, history, strict=True))

    @classmethod
    def join(cls, states, *, max_bytes=None):
        items = tuple(states)
        check(items and all(isinstance(s, State) for s in items), "no compatible states to join")
        first = items[0]
        scan, history = first.validate()
        for item in items[1:]:
            shape, other = item.validate()
            check(first.device == item.device and shape[1:] == scan[1:] and
                  (history is None) == (other is None) and
                  (history is None or history[1:] == other[1:]), "incompatible recurrent states")
        _limit(sum(s.nbytes for s in items), max_bytes)
        result = torch.cat([s.scan for s in items], dim=0)
        merged = torch.cat([s.history for s in items], dim=0) if history else None
        return cls(result, merged)


@dataclass(frozen=True, slots=True, eq=False)
class Step:
    output: torch.Tensor
    state: State | None

    def carry(self):
        check(self.state is not None, "request a terminal state for this step")
        return self.state
