# SPDX-License-Identifier: Apache-2.0
"""Validate and publish channel statistics only after a successful native call."""

from __future__ import annotations

from dataclasses import dataclass

import torch

from ..kernels.execution import FLOATS, check, dims, require
from .functional import Population


def _version(tensor):
    if torch.is_inference(tensor):
        check(torch.is_inference_mode_enabled(), "cannot update an inference buffer outside inference mode")
        return None
    return tensor._version


def _separate(targets, reads):
    for index, tensor in enumerate(targets):
        for other in (*targets[:index], *reads):
            if other is not None:
                check(torch.is_tensor(other), "unexpected normalization input")
                check(not torch._C._overlaps(tensor, other),
                      "running state must use storage separate from all other operands")


def _convert(value, target):
    check(value.shape == target.shape and value.device == target.device, "unexpected running update shape")
    converted = value.detach().to(dtype=target.dtype)
    check(bool(converted.isfinite().all().item()), "running statistic overflow on conversion")
    return converted


@dataclass(frozen=True, slots=True)
class Running:
    """A private copy of the old state, suitable for repeated backward replay."""

    destination: Population
    snapshot: Population
    counter: torch.Tensor | None
    previous: int | None
    versions: tuple[int | None, ...]

    @classmethod
    def capture(cls, destination, *, channels, device, reads, counter=None):
        check(type(destination) is Population, "invalid running population")
        for item in destination:
            check(dims(item, "running statistic") == (channels,) and item.device == device
                  and item.is_contiguous() and item.dtype in FLOATS and not item.requires_grad,
                  "invalid running statistic storage")
        check(destination.mean.dtype == destination.variance.dtype, "running statistic dtypes differ")
        targets = tuple(destination)
        previous = None
        if counter is not None:
            check(dims(counter, "counter", minimum=0, maximum=0) == () and counter.dtype == torch.int64
                  and counter.device == device, "expected a scalar int64 batch counter")
            previous = counter.item()
            check(0 <= previous < (1 << 63) - 1, "batch counter outside incrementable range")
            targets = (*targets, counter)
        _separate(targets, tuple(reads))
        versions = tuple(map(_version, targets))
        return cls(destination, destination.snapshot(), counter, previous, versions)

    def factor(self, momentum):
        if momentum is not None:
            return momentum
        return 0. if self.previous is None else 1. / (self.previous + 1)

    @torch.no_grad()
    def publish(self, updated):
        """Validate both conversions before writing either running vector."""
        require(type(updated) is Population, "missing running updates from channel kernel")
        targets = tuple(self.destination)
        mean = _convert(updated.mean, self.destination.mean)
        variance = _convert(updated.variance, self.destination.variance)
        check(bool((variance >= 0).all().item()), "negative variance in running update")
        if self.counter is not None:
            targets = (*targets, self.counter)
        require(tuple(map(_version, targets)) == self.versions,
                "running buffers changed during normalization")
        # Keep the original registered objects. Optimizers and state_dict
        # readers can hold references to any of them.
        try:
            self.destination.mean.copy_(mean)
            self.destination.variance.copy_(variance)
            if self.counter is not None:
                self.counter.fill_(self.previous + 1)
        except Exception:
            self.destination.mean.copy_(self.snapshot.mean)
            self.destination.variance.copy_(self.snapshot.variance)
            if self.counter is not None:
                self.counter.fill_(self.previous)
            raise
