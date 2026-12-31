# SPDX-License-Identifier: Apache-2.0
"""Trainable spatial normalization compatible with PyTorch state dictionaries."""

from __future__ import annotations

from dataclasses import replace
import threading

import torch
from torch import nn

from ..kernels.execution import check, dims, integer, scalar
from ..nn.base import Bound, boolean, factory_options, optional
from ..vision.layer import _parameter, _plain
from .functional import ChannelNorm, Normalized, Population, describe
from .state import Running


_BATCH = (nn.BatchNorm1d, nn.BatchNorm2d, nn.BatchNorm3d)
_INSTANCE = (nn.InstanceNorm1d, nn.InstanceNorm2d, nn.InstanceNorm3d)


def _buffer(tensor, share):
    if tensor is None or share:
        return tensor
    return tensor.detach().clone()


def _mode(layer):
    if type(layer) in _BATCH:
        return "batch", _BATCH.index(type(layer)) + 1
    if type(layer) in _INSTANCE:
        return "instance", _INSTANCE.index(type(layer)) + 1
    if type(layer) is nn.GroupNorm:
        return "group", None
    raise ValueError("expected a plain BatchNorm, InstanceNorm or GroupNorm")


def _compatible(layer, mode, channels):
    parameters = (layer.weight, layer.bias)
    for tensor in parameters:
        if tensor is not None:
            check(type(tensor) is nn.Parameter and tuple(tensor.shape) == (channels,),
                  "malformed affine parameter")
            factory_options(tensor.device, tensor.dtype)
    check(layer.affine == (layer.weight is not None), "inconsistent affine weight")
    check(layer.bias is None or layer.affine, "inconsistent affine bias")
    if mode == "group":
        check((layer.bias is not None) == layer.affine, "group normalization needs both affine parameters")
        return
    check((layer.bias is not None) == layer.affine, "inconsistent normalization bias")
    pop = Population(layer.running_mean, layer.running_var)
    counter = layer.num_batches_tracked
    if layer.track_running_stats:
        check(all(torch.is_tensor(item) for item in (*pop, counter)), "incomplete running state")
        Running.capture(pop, channels=channels, device=pop.mean.device,
                        reads=parameters, counter=counter)
    else:
        check(all(item is None for item in (*pop, counter)), "unexpected running buffers")


class ChannelNormNd(Bound, nn.Module):
    """Batch, instance or group normalization on an explicit native session.

    Configure spatial rank for a rank check or support for unbatched
    instances. Omitting rank expects batched inputs. The running state
    follows PyTorch's training flag, independent of torch.no_grad().
    """

    def __init__(self, session, channels, spec, *, rank=None, affine=True,
                 bias=True, track_running_stats=False, momentum=.1, device=None, dtype=None):
        super().__init__()
        self._bind(session)
        check(type(spec) is ChannelNorm and spec.mode != "frozen",
              "expected a batch, instance or group ChannelNorm")
        self.spec = spec
        self.channels = integer(channels, "channels")
        self.rank = None if rank is None else integer(rank, "rank", 1, 3)
        self.affine = boolean(affine, "affine")
        self.track_running_stats = boolean(track_running_stats, "track_running_stats")
        self.momentum = None if momentum is None else scalar(momentum, "momentum", low=0., high=1.)
        if spec.mode == "group":
            check(not track_running_stats, "group normalization has no running state")
            check(channels % spec.groups == 0, "channels must divide evenly into groups")
        options = factory_options(device, dtype)
        boolean(bias, "bias")
        optional(self, "weight", (channels,), options, affine)
        optional(self, "bias", (channels,), options, affine and bias)
        if self.track_running_stats:
            mean = torch.zeros(channels, **options)
            variance = torch.ones(channels, **options)
            counter = torch.zeros((), device=device, dtype=torch.int64)
        else:
            mean = variance = counter = None
        self.register_buffer("running_mean", mean)
        self.register_buffer("running_var", variance)
        self.register_buffer("num_batches_tracked", counter)
        self._state_lock = threading.RLock()
        self.reset_parameters()

    @property
    def population(self):
        if not self.track_running_stats:
            return None
        return Population(self.running_mean, self.running_var)

    def reset_running_stats(self):
        with self._state_lock, torch.no_grad():
            if self.track_running_stats:
                self.running_mean.zero_()
                self.running_var.fill_(1.)
                self.num_batches_tracked.zero_()

    def reset_parameters(self):
        self.reset_running_stats()
        if self.weight is not None:
            nn.init.ones_(self.weight)
        if self.bias is not None:
            nn.init.zeros_(self.bias)

    def _batch(self, value):
        shape = dims(value, "input", minimum=2, maximum=5)
        rank = self.rank
        if rank is None:
            return False
        if self.spec.mode == "instance" and len(shape) == rank + 1:
            return True
        matrix = self.spec.mode == "batch" and rank == 1 and len(shape) == 2
        check(matrix or len(shape) == rank + 2, "normalization spatial rank mismatch")
        return False

    def _prepare(self, x, residual, enabled):
        spec = self.spec
        single = self._batch(x)
        if single:
            x = x.unsqueeze(0)
            residual = None if residual is None else residual.unsqueeze(0)
            enabled = None if enabled is None else enabled.unsqueeze(0)
        image = describe(x, spec.layout)
        check(self.channels == image.channels, "unexpected channel count")
        source = self.population
        pending = None
        momentum = None
        if source is not None:
            if self.training:
                counter = self.num_batches_tracked if spec.mode == "batch" else None
                # InstanceNorm retains the PyTorch counter without writing
                # it. Its storage must still be disjoint from both updates.
                preserved = self.num_batches_tracked if spec.mode == "instance" else None
                pending = Running.capture(source, channels=self.channels, device=x.device,
                                          reads=(x, self.weight, self.bias, residual, enabled, preserved),
                                          counter=counter)
                source = pending.snapshot
                momentum = pending.factor(self.momentum)
            else:
                spec = replace(spec, mode="frozen", partitions=None)
                # A later training call may update the registered buffers
                # before this evaluation graph is differentiated.
                source = source.snapshot()
        options = dict(population=source, momentum=momentum, enabled=enabled, residual=residual)
        return spec, x, single, options, pending

    def estimate(self, input, *, residual=None, enabled=None, save=False, gradients=None):
        with self._state_lock:
            spec, x, _, options, _ = self._prepare(input, residual, enabled)
            return spec.estimate(self.session, x, self.weight, self.bias, **options,
                                 save=save, gradients=gradients)

    def analyze(self, input, *, residual=None, enabled=None, save=True):
        """Normalize and expose the per-record summary and any running update."""
        with self._state_lock:
            spec, x, single, options, pending = self._prepare(input, residual, enabled)
            result = spec(self.session, x, self.weight, self.bias, **options, save=save)
            if pending is not None and (enabled is None or bool(enabled.any().item())):
                pending.publish(result.updated)
            output = result.output.squeeze(0) if single else result.output
            return Normalized(output, result.statistics, result.updated)

    def forward(self, input, *, residual=None, enabled=None):
        return self.analyze(input, residual=residual, enabled=enabled, save=False).output

    @classmethod
    def from_module(cls, session, layer, *, share=False, partitions=None, layout="preserve"):
        """Convert a standard normalization layer, optionally sharing its state."""
        boolean(share, "share")
        mode, rank = _mode(layer)
        _plain(layer)
        groups = layer.num_groups if mode == "group" else None
        channels = layer.num_channels if mode == "group" else layer.num_features
        _compatible(layer, mode, channels)
        spec = ChannelNorm(mode, groups=groups, eps=layer.eps, layout=layout, partitions=partitions)
        tracked = mode != "group" and layer.track_running_stats
        # Initialize no temporary affine vectors or running buffers.
        output = cls(session, channels, spec, rank=rank, affine=False, dtype=torch.float32,
                     momentum=None if mode == "group" else layer.momentum)
        output.affine = layer.affine
        output.weight = _parameter(layer.weight, share)
        output.bias = _parameter(layer.bias, share)
        output.track_running_stats = tracked
        if tracked:
            output.running_mean = _buffer(layer.running_mean, share)
            output.running_var = _buffer(layer.running_var, share)
            output.num_batches_tracked = _buffer(layer.num_batches_tracked, share)
        return output.train(layer.training)

    def export(self, *, share=False):
        """Export unfused policies representable by standard torch.nn layers."""
        _plain(self)
        boolean(share, "share")
        spec = self.spec
        check(spec.layout != "channels_last" and spec.activation == "identity" and not spec.rms,
              "custom axes, activations or RMS require an explicit B2 layer")
        options = dict(affine=self.affine, eps=spec.eps, device="meta")
        if spec.mode == "group":
            check(self.rank is None, "PyTorch GroupNorm has no spatial rank constraint")
            check((self.bias is not None) == self.affine, "GroupNorm requires both affine parameters")
            result = nn.GroupNorm(spec.groups, self.channels, **options)
        else:
            check(self.rank is not None, "choose a spatial rank for PyTorch export")
            if spec.mode == "batch":
                layer_type = _BATCH[self.rank - 1]
                check((self.bias is not None) == self.affine, "BatchNorm requires both affine parameters")
            else:
                layer_type = _INSTANCE[self.rank - 1]
                check((self.bias is not None) == self.affine, "InstanceNorm requires both affine parameters")
            result = layer_type(self.channels, momentum=self.momentum,
                                track_running_stats=self.track_running_stats, **options)
            result.running_mean = _buffer(self.running_mean, share)
            result.running_var = _buffer(self.running_var, share)
            result.num_batches_tracked = _buffer(self.num_batches_tracked, share)
        result.weight = _parameter(self.weight, share)
        result.bias = _parameter(self.bias, share)
        _compatible(result, spec.mode, self.channels)
        return result.train(self.training)

    def extra_repr(self):
        return (f"channels={self.channels}, rank={self.rank}, affine={self.affine}, "
                f"bias={self.bias is not None}, track_running_stats={self.track_running_stats}, "
                f"momentum={self.momentum}, spec={self.spec}")
