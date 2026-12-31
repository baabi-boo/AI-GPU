# SPDX-License-Identifier: Apache-2.0
"""Batch, instance, group and population normalization for native B2 sessions."""

from __future__ import annotations

from dataclasses import dataclass
from math import prod
from typing import NamedTuple

import torch

from ..kernels.execution import active, check, dims, integer, scalar, select
from ..nn.base import boolean
from ..vision.layout import Image, LAYOUTS
from .native import ACTIVATIONS, ChannelJob, MODES


class Population(NamedTuple):
    """One mean and variance per channel, in the order of the image channels."""

    mean: torch.Tensor
    variance: torch.Tensor

    def snapshot(self):
        """Detach both tensors from future updates, including version changes."""
        return Population(self.mean.detach().clone(), self.variance.detach().clone())


class Statistics(NamedTuple):
    """Native FP32 moments used to transform each reduction group."""

    mean: torch.Tensor
    inverse_std: torch.Tensor


class Normalized(NamedTuple):
    output: torch.Tensor
    statistics: Statistics | None
    updated: Population | None


def describe(x, layout):
    shape = dims(x, "normalization input", minimum=2, maximum=5)
    if len(shape) == 2:
        return Image(*shape, (), False, layout == "channels_last", False)
    return Image.describe(x, layout)


@dataclass(frozen=True, slots=True)
class ChannelNorm:
    """Reduce spatially organized activations or use a supplied population.

    The feature axis is axis 1 unless layout is channels_last. Preserve
    mode respects PyTorch channels-last strides on channel-first axes.
    Group normalization accepts an optional RMS-only reduction.
    """

    mode: str
    groups: int | None = None
    eps: float = 1.e-5
    rms: bool = False
    activation: str = "identity"
    layout: str = "preserve"
    partitions: int | None = None

    def __post_init__(self):
        select(self.mode, MODES, "normalization")
        select(self.activation, ACTIVATIONS, "activation")
        select(self.layout, LAYOUTS, "layout")
        boolean(self.rms, "rms")
        epsilon = scalar(self.eps, "eps", low=0.)
        check(epsilon > 0, "eps must be positive")
        object.__setattr__(self, "eps", epsilon)
        if self.mode == "group":
            integer(self.groups, "group count")
        else:
            check(self.groups is None and not self.rms, "groups and rms require group normalization")
        if self.partitions is not None:
            check(self.mode != "frozen", "population normalization has no reduction partitions")
            integer(self.partitions, "partitions", 1, 256)

    def _geometry(self, image):
        if self.mode == "group":
            check(image.channels % self.groups == 0, "channels must divide evenly into groups")
            shape = image.batch, self.groups
        elif self.mode == "instance":
            shape = image.batch, image.channels
        else:
            shape = (image.channels,)
        extent = prod(image.native_shape) // prod(shape)
        count = self.partitions
        if count is None:
            count = 0 if self.mode == "frozen" else min(256, (extent + 255) // 256)
        check(count <= extent, "more partitions than observations")
        return shape, count

    def _bind(self, x, weight, bias, *, population=None, momentum=None, enabled=None,
              residual=None, save=False):
        image = describe(x, self.layout)
        records, count = self._geometry(image)
        boolean(save, "save")
        mean = variance = None
        if population is not None:
            check(type(population) is Population, "expected a Population")
            mean, variance = population
            check(mean is not None and variance is not None, "incomplete normalization population")
        if self.mode == "frozen":
            check(population is not None, "frozen normalization requires a population")
            check(momentum is None, "frozen statistics cannot be updated")
        elif self.mode == "group":
            check(population is None and momentum is None, "group normalization has no running state")
        else:
            check((momentum is None) == (population is None),
                  "provide a momentum and population together to compute a running update")
        blend = 0. if momentum is None else scalar(momentum, "momentum", low=0., high=1.)
        sources = active(dict(x=image.pack(x), weight=weight, bias=bias,
                              residual=image.pack(residual), mean=mean, variance=variance,
                              enabled=image.pack(enabled, mask=True)))
        job = ChannelJob(self, image, records, count, blend, save, sources)
        return job, sources

    def estimate(self, session, x, weight=None, bias=None, *, gradients=None, **options):
        """Estimate the call including updates, optional statistics and selected gradients."""
        job, inputs = self._bind(x, weight, bias, **options)
        return job.requested(session, inputs, gradients)

    def __call__(self, session, x, weight=None, bias=None, *, population=None,
                 momentum=None, enabled=None, residual=None, save=False):
        """Run a pure normalization. Running updates are returned separately.

        A mask of shape [batch,*spatial] removes disabled observations
        from the reduction and suppresses their output, including residuals.
        Saved moments and running updates are detached FP32 tensors.
        """
        job, inputs = self._bind(x, weight, bias, population=population, momentum=momentum,
                                 enabled=enabled, residual=residual, save=save)
        result = job.apply(session, inputs)

        def extra(name):
            return result.diagnostics[name].to(device=x.device)

        stats = Statistics(extra("saved_mean"), extra("saved_inverse")) if save else None
        update = None
        if job.update:
            update = Population(extra("updated_mean"), extra("updated_variance"))
        return Normalized(job.image.unpack(result.output), stats, update)
