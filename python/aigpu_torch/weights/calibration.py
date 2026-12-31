# SPDX-License-Identifier: Apache-2.0
"""Streaming activation statistics for native low-bit linear calibration."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import math
import threading

import torch
from torch import nn

from ..kernels.execution import FLOATS, check, dims, integer
from .linear import _check_layer


@dataclass(frozen=True, slots=True)
class Profile:
    """An immutable snapshot of the diagonal of X.T @ X and column ranges."""

    count: int
    squares: tuple[float, ...]
    peaks: tuple[float, ...]

    def __post_init__(self):
        integer(self.count, "observation count", high=(1 << 63) - 1)
        check(type(self.squares) is tuple and type(self.peaks) is tuple and
              self.squares and len(self.squares) == len(self.peaks), "inconsistent calibration statistics")
        for values in (self.squares, self.peaks):
            check(all(type(v) in (float, int) and math.isfinite(v) and v >= 0. for v in values),
                  "invalid calibration statistic")

    @property
    def width(self):
        return len(self.squares)

    @property
    def scale(self):
        return max(self.squares) / self.count

    def importance(self):
        """Return a normalized per-column diagonal with finite FP32 entries."""
        largest = max(self.squares)
        values = [v / largest for v in self.squares] if largest else [0.] * self.width
        return torch.tensor(values, dtype=torch.float32, device="cpu")

    def order(self):
        """Sort by decreasing channel energy, resolving ties by logical column."""
        keys = sorted(range(self.width), key=lambda i: -self.squares[i])
        return torch.tensor(keys, dtype=torch.int64, device="cpu")

    def merge(self, other):
        check(type(other) is Profile and self.width == other.width, "incompatible observation profiles")
        return Profile(self.count + other.count,
                       tuple(a + b for a, b in zip(self.squares, other.squares, strict=True)),
                       tuple(map(max, self.peaks, other.peaks)))


class Observer:
    """Collect activation statistics without retaining examples or autograd graphs."""

    def __init__(self, width, *, chunk_rows=4096):
        self.width = integer(width, "input width")
        self.chunk_rows = integer(chunk_rows, "observation chunk")
        self._lock = threading.Lock()
        self._profile = None

    def reset(self):
        with self._lock:
            self._profile = None

    def merge(self, profile):
        check(type(profile) is Profile and profile.width == self.width, "incompatible profile")
        with self._lock:
            self._profile = profile if self._profile is None else self._profile.merge(profile)

    def snapshot(self):
        with self._lock:
            check(self._profile is not None, "no active calibration rows")
            return self._profile

    @torch.no_grad()
    def update(self, value, *, enabled=None):
        """Record active rows only. Invalid observations leave the previous snapshot intact."""
        shape = dims(value, "calibration input")
        check(shape[-1] == self.width and value.dtype in FLOATS and value.device.type in ("cpu", "aigpu"),
              "expected floating observations of the configured width")
        if enabled is not None:
            check(dims(enabled, "enabled", minimum=0) == shape[:-1] and
                  enabled.dtype == torch.bool and enabled.device == value.device,
                  "enabled must be a matching boolean row mask")
            enabled = enabled.detach().reshape(-1)
        rows = value.detach().reshape(-1, self.width)
        count = 0
        energy = torch.zeros((self.width,), dtype=torch.float64, device="cpu")
        peaks = torch.zeros_like(energy)
        for start in range(0, rows.shape[0], self.chunk_rows):
            stop = start + self.chunk_rows
            part = rows[start:stop].cpu().double()
            if enabled is not None:
                part = part[enabled[start:stop].cpu()]
            if not part.shape[0]:
                continue
            check(torch.isfinite(part).all().item(), "nonfinite activation in calibration")
            count += part.size(0)
            energy.add_(part.square().sum(0))
            peaks = torch.maximum(peaks, part.abs().amax(0))
        if count:
            self.merge(Profile(count, tuple(energy.tolist()), tuple(peaks.tolist())))
        return count


def _layers(model, names=None):
    check(isinstance(model, nn.Module), "expected a PyTorch model")
    layers = {key: layer for key, layer in model.named_modules() if type(layer) is nn.Linear}
    if names is not None:
        check(not isinstance(names, str), "supply a sequence of projection names")
        selected = tuple(names)
        check(all(type(k) is str for k in selected) and len(set(selected)) == len(selected),
              "expected unique projection names")
        check(set(selected) <= layers.keys(), "unknown or aliased projection name")
        layers = {key: layer for key, layer in layers.items() if key in selected}
    check(layers, "no dense projections selected")
    for layer in layers.values():
        _check_layer(layer)
    return layers


def _hook(observer):
    def collect(module, args, kwargs):
        check((len(args) == 1 and not kwargs) or (not args and kwargs.keys() == {"input"}),
              "unexpected dense projection invocation")
        observer.update(args[0] if args else kwargs["input"])

    return collect


@contextmanager
def observe(model, names=None, *, chunk_rows=4096):
    """Temporarily attach one observer per distinct ordinary Linear.

    Shared modules contribute once per actual invocation. Only the first
    registered path to each module is used as a key. Hooks are removed
    even if a forward or the enclosing context fails.
    """
    layers = _layers(model, names)
    observers = {key: Observer(layer.in_features, chunk_rows=chunk_rows) for key, layer in layers.items()}
    handles = []
    try:
        for key, layer in layers.items():
            handles.append(layer.register_forward_pre_hook(_hook(observers[key]), with_kwargs=True))
        yield observers
    finally:
        for handle in reversed(handles):
            handle.remove()


def profiles(observers):
    """Detach the snapshots after a pass through an instrumented model."""
    result = {}
    for key, value in observers.items():
        check(type(key) is str and isinstance(value, Observer), "unexpected observer entry")
        result[key] = value.snapshot()
    return result
