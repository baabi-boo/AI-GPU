# SPDX-License-Identifier: Apache-2.0
"""Explicit GPTQ word layout, including 3-bit fields crossing 32-bit words."""

from __future__ import annotations

from dataclasses import dataclass

import torch

from ..kernels.execution import Bytes, FLOATS, Indices, check, integer, pointer
from . import abi
from .image import Image, Layout, _buffer, _call, _finish, _indices, _stage


_WORDS = (torch.int32, torch.uint32)
_CODES = (*_WORDS, torch.int64, torch.int16, torch.uint8)


def _words(length, bits):
    return (bits * length + 31) // 32


@dataclass(frozen=True, slots=True)
class GPTQ:
    """Geometry and zero-point convention for one affine packed projection."""

    rows: int
    cols: int
    group: int
    bits: int
    add_one: bool = False

    def __post_init__(self):
        integer(self.bits, "GPTQ width")
        check(self.bits in (2, 3, 4, 8), "expected 2, 3, 4 or 8 bit GPTQ")
        integer(self.rows, "rows")
        integer(self.cols, "columns")
        integer(self.group, "group", high=self.cols)
        check(type(self.add_one) is bool, "add_one must be boolean")

    def layout(self, ordered=False):
        return Layout(self.rows, self.cols, self.group, self.bits, "affine", 0, ordered)

    @property
    def groups(self):
        return (self.cols + self.group - 1) // self.group

    @property
    def weights(self):
        return (_words(self.cols, self.bits), self.rows)

    @property
    def zeros(self):
        return (self.groups, _words(self.rows, self.bits))

    @property
    def scales(self):
        return (self.groups, self.rows)

    def import_image(self, session, qweight, qzeros, scales, *, group_index=None):
        """Freeze an exact snapshot of word tensors in the native affine layout."""
        return _call(session, self._import, qweight, qzeros, scales, group_index)

    def from_state_dict(self, session, state, prefix=""):
        """Use the exact qweight, qzeros, scales and optional g_idx keys under prefix."""
        check(type(prefix) is str, "expected string prefix")
        keys = ("qweight", "qzeros", "scales")
        missing = [prefix + name for name in keys if prefix + name not in state]
        check(not missing, f"missing GPTQ tensors {missing}")
        return self.import_image(session, *(state[prefix + name] for name in keys),
                                 group_index=state.get(prefix + "g_idx"))

    def _import(self, ctx, weight, zeros, scales, index):
        layout = self.layout(ordered=index is not None)
        read = 4 * (self.weights[0] * self.rows + (self.zeros[1] + self.rows) * self.groups)
        if layout.ordered:
            read += 12 * self.cols + 4 * self.groups
        shape, storage = _buffer(ctx, layout, read)
        w = _stage(weight, self.weights, "qweight", _WORDS, torch.uint32)
        z = _stage(zeros, self.zeros, "qzeros", _WORDS, torch.uint32)
        s = _stage(scales, self.scales, "scales", FLOATS, torch.float32)
        g = _indices(index, self.cols, self.groups, "group index")
        args = abi.Gptq(pointer(w, Indices), pointer(z, Indices), pointer(s), pointer(g, Indices),
                        w.numel(), z.numel(), s.numel(), self.cols if g is not None else 0,
                        int(self.add_one), 0)
        ctx.extension(abi.Library)("gptq", shape, args, pointer(storage, Bytes), storage.numel())
        return _finish(ctx, layout, storage)

    def encode(self, codes, zeros, scales, *, group_index=None, prefix=""):
        """Pack explicit unsigned logical [rows,cols] codes and actual [groups,rows] zeros."""
        check(type(prefix) is str, "expected string prefix")
        k = self.cols
        qw = _stage(codes, (self.rows, k), "codes", _CODES, torch.int64)
        zero = _stage(zeros, self.scales, "zeros", _CODES, torch.int64)
        factors = _stage(scales, self.scales, "scales", FLOATS, torch.float32)
        check(torch.isfinite(factors).all().item() and factors.min().item() > 0, "invalid GPTQ scale")
        levels = (1 << self.bits) - 1
        check(qw.min().item() >= 0 and qw.max().item() <= levels, "invalid GPTQ weight code")
        check(zero.min().item() >= int(self.add_one) and zero.max().item() <= levels, "invalid GPTQ zero")
        entries = {
            prefix + "qweight": _pack_words(qw, self.bits).t().contiguous(),
            prefix + "qzeros": _pack_words(zero - int(self.add_one), self.bits),
            prefix + "scales": factors,
        }
        if group_index is not None:
            permutation = _indices(group_index, k, self.groups, "group index").long()
            counts = torch.bincount(permutation, minlength=self.groups)
            check((counts[:-1] == self.group).all().item(), "wrong GPTQ group populations")
            entries[prefix + "g_idx"] = permutation.to(torch.int32)
        return entries

    def export(self, session, image, *, prefix=""):
        """Recover the exact logical integer tensors from an affine image."""
        check(type(image) is Image and image.layout == self.layout(image.layout.ordered),
              "image layout is incompatible with GPTQ")
        return _call(session, self._export, image, prefix)

    def _export(self, ctx, image, prefix):
        from ..kernels.session import Footprint

        image._verify(ctx)
        # Two logical matrices for per-group codes and reordered values,
        # signed word staging and metadata. Width is at most eight bits.
        layout = image.layout
        estimate = 64 * self.rows * self.groups * self.group + 64 * (self.cols + self.rows * self.groups)
        ctx.admit(Footprint(layout.nbytes, estimate, 0, 0))
        data = image.tensor()
        records = data[layout.record_offset:].view(self.rows, self.groups, layout.record_bytes)
        scales = records[:, :, :4].view(torch.float32).squeeze(-1).t()
        zeros = records[:, :, 4:8].view(torch.int32).squeeze(-1).t()
        grouped = records[:, :, 8:8 + layout.code_bytes]
        packed = _unpack_bytes(grouped, self.bits, self.group).reshape(self.rows, -1)[:, :self.cols]
        g_idx = None
        if layout.ordered:
            end = layout.record_offset
            inverse = data[end - self.cols * 4:end].view(torch.uint32).long()
            g_idx = inverse // self.group
            packed = packed.index_select(1, inverse)
        return self.encode(packed, zeros, scales, group_index=g_idx, prefix=prefix)


def _pack_words(codes, bits):
    """Pack low bits first, by 32-column periods to bound temporary storage."""
    rows, count = codes.shape
    result = torch.zeros((rows, _words(count, bits)), dtype=torch.int64, device="cpu")
    for offset in range(min(count, 32)):
        part = codes[:, offset::32]
        word, shift = divmod(offset * bits, 32)
        destination = result[:, word::bits]
        destination[:, :part.size(1)].bitwise_or_((part << shift) & 0xffffffff)
        if shift + bits > 32:
            extra = result[:, word + 1::bits]
            extra[:, :part.size(1)].bitwise_or_(part >> (32 - shift))
    return result.to(torch.int32)


def _unpack_bytes(packed, bits, count):
    output = torch.empty((*packed.shape[:-1], count), dtype=torch.uint8, device="cpu")
    for offset in range(min(count, 8)):
        start, shift = divmod(offset * bits, 8)
        dest = output[..., offset::8]
        take = dest.shape[-1]
        code = packed[..., start::bits][..., :take] >> shift
        if shift + bits > 8:
            code.bitwise_or_(packed[..., start + 1::bits][..., :take] << (8 - shift))
        dest.copy_(code & ((1 << bits) - 1))
    return output
