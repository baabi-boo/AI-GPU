# SPDX-License-Identifier: Apache-2.0
"""Compact vocabulary rows for explicit sparse optimizers and norm updates."""

from __future__ import annotations

from dataclasses import dataclass

import torch

from ..kernels.execution import FLOATS, check, integer, scalar
from .routing import _dense


def _unique(values):
    if values.numel() == 0:
        return True
    stride = 1
    for interval, count in sorted(zip(values.stride(), values.shape)):
        if count > 1:
            if interval < stride:
                return False
            stride += (count - 1) * interval
    return True


def _finite(values, name):
    if not bool(values.isfinite().all()):
        raise FloatingPointError(f"nonfinite {name}")


def convert(value, device, dtype, label):
    if dtype != value.dtype:
        value = value.to(dtype=dtype)
        _finite(value, label)
    return value.to(device)


@dataclass(frozen=True, slots=True, eq=False)
class Rows:
    """Unique sorted global row numbers and their dense feature vectors.

    Rows represent either absolute replacements or additive gradients.
    Apply them with the corresponding method. Every use validates the
    current contents because PyTorch tensors have mutable storage.
    """

    size: int
    indices: torch.Tensor
    values: torch.Tensor

    def __post_init__(self):
        self.validate()

    @property
    def shape(self):
        return self.size, self.values.size(1)

    @property
    def count(self):
        return self.indices.numel()

    @property
    def device(self):
        return self.values.device

    @property
    def nbytes(self):
        return self.values.nbytes + self.indices.nbytes

    @property
    def density(self):
        return self.count / self.size

    def validate(self):
        integer(self.size, "number of rows")
        ids = _dense(self.indices, "row IDs")
        rows = _dense(self.values, "row data")
        check(ids.device == rows.device and ids.ndim == 1 and ids.dtype == torch.long,
              "row IDs must be a long vector on the row device")
        check(rows.ndim == 2 and rows.shape[0] == ids.numel() <= self.size
              and rows.shape[1] > 0 and rows.dtype in FLOATS, "invalid compact row shape")
        check(not rows.requires_grad, "compact updates must be detached")
        if ids.numel():
            control = ids.cpu()
            check(control[0].item() >= 0 and control[-1].item() < self.size
                  and bool((control[1:] > control[:-1]).all()), "invalid or unsorted compact row IDs")
        _finite(rows, "compact row values")
        return self

    @classmethod
    def sorted(cls, size, ids, data):
        keys, permutation = torch.sort(ids)
        return cls(size, keys, data.index_select(0, permutation))

    @classmethod
    def from_sparse(cls, tensor):
        check(isinstance(tensor, torch.Tensor) and tensor.layout == torch.sparse_coo
              and tensor.sparse_dim() == 1 and tensor.dense_dim() == 1,
              "expected a sparse COO matrix with one sparse axis")
        source = tensor.detach().coalesce()
        return cls(tensor.size(0), source.indices()[0].clone(), source.values().clone())

    def sparse(self):
        self.validate()
        check(self.device.type == "cpu", "sparse COO output is available on the CPU only")
        return torch.sparse_coo_tensor(self.indices[None, :], self.values, self.shape,
                                       device=self.device, is_coalesced=True, check_invariants=True)

    def dense(self):
        self.validate()
        result = torch.zeros(self.shape, dtype=self.values.dtype, device=self.device)
        if self.count:
            result.index_copy_(0, self.indices, self.values)
        return result

    def to(self, device, dtype=None):
        self.validate()
        dtype = self.values.dtype if dtype is None else dtype
        check(dtype in FLOATS, "expected a floating compact row dtype")
        return Rows(self.size, self.indices.to(device=device),
                    convert(self.values, device, dtype, "converted row values"))

    def partition(self, first, stop):
        """Project onto a nonempty contiguous vocabulary interval and rebase IDs."""
        self.validate()
        integer(first, "first row", 0, self.size - 1)
        integer(stop, "end row", first + 1, self.size)
        ids = self.indices.cpu()
        start = int(torch.searchsorted(ids, first))
        end = int(torch.searchsorted(ids, stop))
        return Rows(stop - first, self.indices[start:end] - first, self.values[start:end].clone())

    def scaled(self, alpha):
        self.validate()
        scale = scalar(alpha, "row multiplier")
        return Rows(self.size, self.indices.clone(), self.values.float().mul(scale))

    @classmethod
    def combine(cls, updates, *, mean=False):
        """Merge sorted contributions without materializing a dense table.

        Mean divides every contribution by the number of inputs including
        those with no update for the given row. Accumulate in FP64 on host.
        """
        check(type(updates) in (list, tuple) and updates, "empty compact row list")
        check(type(mean) is bool, "mean must be boolean")
        indices, samples = [], []
        for item in updates:
            check(isinstance(item, cls), "invalid compact row list")
            item.validate()
            check(item.shape == updates[0].shape and item.device == updates[0].device,
                  "compact row table partition mismatch")
            indices.append(item.indices.cpu())
            samples.append(item.values.to(device="cpu", dtype=torch.float64))
        first = updates[0]
        union, mapping = torch.unique(torch.cat(indices), sorted=True, return_inverse=True)
        values = torch.zeros((len(union), first.shape[1]), dtype=torch.float64, device="cpu")
        values.index_add_(0, mapping, torch.cat(samples))
        if mean:
            values.div_(len(updates))
        result = convert(values, first.device, torch.float32, "merged row values")
        return cls(first.size, union.to(first.device), result)

    def _target(self, weight):
        self.validate()
        _dense(weight, "weight")
        check(tuple(weight.shape) == self.shape and weight.device == self.device
              and weight.dtype in FLOATS, "incompatible embedding table")
        check(not weight.is_inference() and _unique(weight), "embedding table needs writable disjoint rows")
        return weight

    @torch.no_grad()
    def replace_(self, weight):
        """Write selected replacements after checking their destination representation."""
        self._target(weight)
        if self.count:
            values = convert(self.values, self.device, weight.dtype, "row replacements")
            # The source can itself be a view of the target table.
            weight.index_copy_(0, self.indices.clone(), values.clone())
        return weight

    @torch.no_grad()
    def add_(self, weight, *, alpha=1.):
        """Accumulate an update in FP32 and publish only representable results."""
        self._target(weight)
        alpha = scalar(alpha, "update scale")
        if self.count:
            values = weight.index_select(0, self.indices).float()
            values.add_(self.values.float(), alpha=alpha)
            _finite(values, "row update")
            data = convert(values, self.device, weight.dtype, "row update")
            weight.index_copy_(0, self.indices.clone(), data)
        return weight
