# SPDX-License-Identifier: Apache-2.0
"""Weighted analysis, patch tokenization and normalized overlap-add on B2."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass

import torch

from ..kernels.execution import (
    BinaryPort, F32, Port, U32, active, check, dims, integer, scalar, select,
)
from ..nn.base import boolean
from .layout import Image, LAYOUTS, image_shape
from .native import SpatialJob, arrays, flags, sizes
from .window import Field, Window


_ORDERS = ("columns", "tokens", "channel_taps", "channel_sites")
_NORMS = ("sum", "mean", "energy")


class _Shape(ct.Structure):
    _fields_ = [("window", Field)] + [(name, U32) for name in (
        "batches", "channels", "optional", "gradients", "controls", "normalization",
    )] + [("epsilon", F32)]


class _Sizes(ct.Structure):
    _fields_ = sizes(2)


class _Arrays(ct.Structure):
    _fields_ = arrays(2)


@dataclass(frozen=True, slots=True)
class Patches:
    """A fixed spatial relation with independent image and column layouts.

    columns: [N, C*K, R], tokens: [N, R, C*K], channel_taps: [N, C, K, R],
    channel_sites: [N, C, R, K]. R is the product of output extents and
    K is the product of kernel extents. A single image omits N.
    """

    window: Window
    layout: str = "preserve"
    order: str = "columns"
    indexed: bool = False

    def __post_init__(self):
        check(type(self.window) is Window and not self.window.transpose and not self.window.ceil_mode,
              "patches need an ordinary direct window")
        select(self.layout, LAYOUTS, "layout")
        select(self.order, _ORDERS, "order")
        boolean(self.indexed, "index relation")
        integer(self.window.taps, "patch width")
        integer(self.window.sites, "patch count")

    @classmethod
    def resolve(cls, size, kernel_size, *, stride=1, padding=0, dilation=1, boundary="zeros",
                order="columns", layout="preserve", indexed=False):
        window = Window.resolve(size, kernel_size, stride=stride, padding=padding,
                                dilation=dilation, boundary=boundary)
        return cls(window, layout, order, indexed)

    @property
    def grid(self):
        return self.window.target

    @property
    def _tap_last(self):
        return self.order == "channel_sites"

    def patch_shape(self, channels, batch=None):
        """Return the public patch shape for either a single image or a batch."""
        integer(channels, "channels")
        prefix = () if batch is None else (integer(batch, "batch"),)
        taps, sites = self.window.taps, self.window.sites
        if self.order in ("columns", "tokens"):
            depth = integer(channels * taps, "flattened patch depth")
            return (*prefix, depth, sites) if self.order == "columns" else (*prefix, sites, depth)
        return (*prefix, channels, sites, taps) if self._tap_last else (*prefix, channels, taps, sites)

    def _raw_patches(self, patches):
        flat = self.order in ("columns", "tokens")
        rank = 3 if flat else 4
        shape = dims(patches, "patches", minimum=rank - 1, maximum=rank)
        single = len(shape) != rank
        tensor = patches.unsqueeze(0) if single else patches
        if self.order == "tokens":
            tensor = tensor.transpose(1, 2)
        batch, channels = tensor.shape[:2]
        if flat:
            check(channels % self.window.taps == 0, "incomplete set of patch taps")
            channels //= self.window.taps
            tensor = tensor.unflatten(1, (channels, self.window.taps))
        check(self.patch_shape(channels, None if single else batch) == shape,
              "patch tensor does not match the grid")
        return Image(batch, channels, self.window.source, single, self.layout == "channels_last", False), tensor

    def _present(self, image, raw):
        if self.order in ("columns", "tokens"):
            raw = raw.flatten(1, 2)
            if self.order == "tokens":
                raw = raw.transpose(1, 2)
        return raw.squeeze(0) if image.single else raw

    def reorder(self, tensor, order):
        """Convert patch order without changing tap or site coordinates."""
        select(order, _ORDERS, "patch order")
        image, raw = self._raw_patches(tensor)
        new = Patches(self.window, self.layout, order, self.indexed)
        if self._tap_last != new._tap_last:
            raw = raw.transpose(2, 3)
        return new._present(image, raw)

    def _controls(self, image, weight, enabled):
        taps, sites = self.window.taps, self.window.sites
        separate = False
        if weight is not None:
            shape = dims(weight, "patch weights", maximum=self.window.rank + 1)
            if shape == self.window.kernel or shape == (taps,):
                weight = weight.reshape(taps)
            else:
                check(shape == (image.channels, *self.window.kernel) or shape == (image.channels, taps),
                      "weights must cover all taps, optionally per channel")
                weight = weight.reshape(image.channels, taps)
                separate = True
        if enabled is not None:
            base = () if image.single else (image.batch,)
            shape = dims(enabled, "patch controls", maximum=self.window.rank + 1)
            check(shape in ((*base, sites), (*base, *self.grid)), "mask must cover the patch grid")
            enabled = enabled.reshape(image.batch, sites)
        return weight, enabled, separate

    def _bind(self, x, *, fold, weight=None, enabled=None, normalization="sum", epsilon=0.):
        boolean(fold, "fold")
        select(normalization, _NORMS, "normalization")
        epsilon = scalar(epsilon, "epsilon", low=0.)
        check(fold or normalization == "sum", "normalization applies only to synthesis")
        check(not epsilon or normalization == "energy", "epsilon requires energy normalization")
        if fold:
            image, raw = self._raw_patches(x)
        else:
            image = Image.describe(x, self.layout, self.window.rank)
            check(image.extent == self.window.source, "unexpected source image dimensions")
            self.patch_shape(image.channels, image.batch)
            raw = image.pack(x)
        weight, enabled, separate = self._controls(image, weight, enabled)
        inputs = active(dict(x=raw, weight=weight, enabled=enabled))
        return _Job(self, image, fold, normalization, epsilon, separate, inputs), inputs

    def estimate(self, session, x, *, fold=False, gradients=None, **options):
        job, inputs = self._bind(x, fold=fold, **options)
        return job.requested(session, inputs, gradients)

    def extract(self, session, x, *, weight=None, enabled=None):
        job, inputs = self._bind(x, fold=False, weight=weight, enabled=enabled)
        raw = job.apply(session, inputs).output
        return self._present(job.image, raw)

    def fold(self, session, patches, *, weight=None, enabled=None, normalization="sum", epsilon=0.):
        job, inputs = self._bind(patches, fold=True, weight=weight, enabled=enabled,
                                 normalization=normalization, epsilon=epsilon)
        return job.image.unpack(job.apply(session, inputs).output)

    def coverage(self, session, channels=1, *, batch=None, weight=None, enabled=None,
                 device=None, dtype=torch.float32):
        """Count valid incidences, or sum the squared window weights per pixel."""
        self.patch_shape(channels, batch)
        if device is None:
            device = next((v.device for v in (weight, enabled) if isinstance(v, torch.Tensor)), "cpu")
        full = image_shape(batch or 1, channels, self.window.source, self.layout == "channels_last")
        ones = torch.ones(full if batch is not None else full[1:], device=device, dtype=dtype)
        raw = self.extract(session, ones, weight=weight, enabled=enabled)
        return self.fold(session, raw, weight=weight, enabled=enabled)


class _Job(SpatialJob):
    keys = ("x", "weight")
    required = 1
    name = "aigpu_patch"
    size_type = _Sizes
    array_type = _Arrays
    abi_bytes = (124, 72, 56)

    def __init__(self, spec, image, fold, normalization, epsilon, separate, inputs):
        self.spec = spec
        self.image = image
        self.fold = fold
        self.norm = _NORMS.index(normalization)
        self.epsilon = epsilon
        self.separate = separate
        self.target = spec.grid
        taps = spec.window.taps
        sites = spec.window.sites
        shape = (sites, taps) if spec._tap_last else (taps, sites)
        patches = Port((image.batch, image.channels, *shape))
        source = Port(image.native_shape)
        self.inputs = {"x": patches if fold else source}
        if "weight" in inputs:
            self.inputs["weight"] = Port((image.channels, taps) if separate else (taps,))
        if "enabled" in inputs:
            self.inputs["enabled"] = BinaryPort((image.batch, sites))
        self.outputs = {"result": source if fold else patches}

    def config(self, gradients):
        controls = flags(self.fold, self.image.last, self.spec._tap_last, "enabled" in self.inputs,
                         self.separate, self.spec.indexed)
        return _Shape(self.spec.window.native(), self.image.batch, self.image.channels, *self.bits(gradients),
                      controls, self.norm, self.epsilon)
