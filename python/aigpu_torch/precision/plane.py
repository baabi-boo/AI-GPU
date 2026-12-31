# SPDX-License-Identifier: Apache-2.0
"""Typed access to an independently reusable packed representation."""

from __future__ import annotations

from dataclasses import dataclass, replace
import math

import torch

from ..kernels.execution import check, integer, scalar
from ..nn.base import boolean
from .recipe import encoding, exact


def matrix(shape):
    check(type(shape) in (tuple, list, torch.Size) and 1 <= len(shape) <= 32, "invalid logical shape")
    shape = tuple(integer(s, "tensor dimension") for s in shape)
    return integer(math.prod(shape[:-1]), "flattened height"), shape[-1]


def _array(value, shape, label):
    check(type(value) is torch.Tensor and value.layout == torch.strided
          and value.dtype == torch.uint8 and value.device.type == "cpu"
          and value.shape == shape and value.is_contiguous(),
          f"invalid {label}, expected a CPU byte tensor of shape {shape}")


def _lanes(payload, width, bits):
    """Read little-endian bit strings with independently padded lines."""
    if bits == 8:
        return payload[:, :width].to(torch.int32)
    if bits == 16:
        low = payload[:, 0::2].to(torch.int32)
        high = payload[:, 1::2].to(torch.int32)
        return low | (high << 8)
    if bits == 4:
        return torch.stack((payload & 15, payload >> 4), dim=-1).flatten(1)[:, :width].int()
    # MXFP6 stores four consecutive lanes in three bytes. The last
    # group is always materialized, including all unused zero lanes.
    words = payload.view(payload.shape[0], -1, 3).int()
    combined = words[:, :, 0] | words[:, :, 1] << 8 | words[:, :, 2] << 16
    return torch.stack(tuple((combined >> i) & 63 for i in (0, 6, 12, 18)), dim=-1).flatten(1)[:, :width]


def _values(code, layout):
    if layout.torch_type is not None:
        storage = torch.uint8 if layout.bits == 8 else torch.int16
        result = code.to(storage).view(layout.torch_type).float()
        check(bool(torch.isfinite(result).all()), "nonfinite payload code")
        return result
    sign = 1 << (layout.bits - 1)
    if layout.integer:
        return ((code ^ sign) - sign).float()
    magnitude = code & (sign - 1)
    exp = magnitude >> layout.fraction
    mantissa = magnitude & ((1 << layout.fraction) - 1)
    norm = (exp != 0).float() + mantissa.float() / (1 << layout.fraction)
    positive = torch.ldexp(norm, exp.clamp_min(1) - layout.bias)
    return torch.where((code & sign) != 0, -positive, positive)


def _multipliers(scales, nv, outer):
    if nv:
        check(bool(((scales > 0) & (scales <= 126)).all()), "invalid NVFP4 scale")
        factors = scales.view(torch.float8_e4m3fn).float() * outer
    else:
        check(bool((scales != 255).all()), "reserved MX exponent")
        factors = torch.ldexp(torch.full_like(scales, outer, dtype=torch.float64),
                              scales.int() - 127).float()
    check(bool(((factors > 0) & (factors < torch.inf)).all()), "unrepresentable block scale")
    return factors


@dataclass(frozen=True, slots=True, eq=False)
class Plane:
    """CPU bytes with the multiplier that produced them.

    Shape is logical. Physical lines run across the last dimension
    for row storage, or across all flattened rows for column storage.
    The column form can be transposed without requantization.
    """

    format: str
    shape: tuple[int, ...]
    column_major: bool
    scale: float
    payload: torch.Tensor
    scales: torch.Tensor | None = None

    def __post_init__(self):
        matrix(self.shape)
        object.__setattr__(self, "shape", tuple(self.shape))
        boolean(self.column_major, "column_major")
        object.__setattr__(self, "scale", scalar(self.scale, "tensor multiplier", low=2. ** -149))
        self._validate()

    def _validate(self):
        lines, width = self.physical
        data, scales = self.layout.pitch(width)
        _array(self.payload, (lines, data), "payload")
        if scales:
            _array(self.scales, (lines, scales), "scale plane")
        else:
            check(self.scales is None, "uniform encodings do not have a scale plane")

    @property
    def physical(self):
        rows, cols = matrix(self.shape)
        return (cols, rows) if self.column_major else (rows, cols)

    @property
    def layout(self):
        return encoding(self.format)

    @property
    def nbytes(self):
        return self.payload.numel() + (self.scales.numel() if self.scales is not None else 0)

    def transpose(self):
        """Return the transpose of the flattened matrix with shared storage."""
        rows, cols = matrix(self.shape)
        return replace(self, shape=(cols, rows), column_major=not self.column_major)

    def select_lines(self, start, count):
        """Slice complete physical lines and return a flattened matrix."""
        lines, width = self.physical
        integer(start, "start line", 0, lines - 1)
        integer(count, "line count", 1, lines - start)
        shape = (width, count) if self.column_major else (count, width)
        factors = self.scales.narrow(0, start, count) if self.scales is not None else None
        return replace(self, shape=shape, payload=self.payload.narrow(0, start, count), scales=factors)

    def _read(self, start, stop, decode):
        layout = self.layout
        _, width = self.physical
        storage = self.payload[start:stop]
        used = (width * layout.bits + 7) // 8
        trailing = (width * layout.bits) % 8
        if trailing:
            check(not bool((storage[:, used - 1] >> trailing).any()), "nonzero tail bits")
        if used < storage.size(1):
            check(not bool(storage[:, used:].any()), "nonzero padded lanes")
        lanes = _lanes(storage, width, layout.bits)
        if not decode:
            return lanes
        source = _values(lanes, layout)
        if self.scales is not None:
            scales = _multipliers(self.scales[start:stop], self.format == "nvfp4", self.scale)
            source.mul_(scales.repeat_interleave(layout.block, dim=1)[:, :width])
        else:
            source.mul_(self.scale)
        check(bool(torch.isfinite(source).all()), "overflow during packed reconstruction")
        return source

    def _tiles(self, chunk):
        self._validate()
        integer(chunk, "decode chunk")
        lines, width = self.physical
        stride = max(1, chunk // width)
        for start in range(0, lines, stride):
            yield start, min(lines, start + stride)

    def _unpack(self, chunk, decode):
        integer(chunk, "decode chunk")
        self._validate()
        result = torch.empty(matrix(self.shape), device="cpu",
                             dtype=torch.float32 if decode else torch.int32)
        physical = result.T if self.column_major else result
        for start, stop in self._tiles(chunk):
            physical[start:stop].copy_(self._read(start, stop, decode))
        return result.view(self.shape)

    def codes(self, *, chunk=1 << 18):
        """Return unscaled, unsigned raw codes in logical order."""
        return self._unpack(chunk, False)

    def dequantize(self, *, chunk=1 << 18):
        """Decode in FP32. The per-chunk target rounds to whole physical lines."""
        return self._unpack(chunk, True)

    def verify(self, *, chunk=1 << 18):
        for start, stop in self._tiles(chunk):
            self._read(start, stop, True)
        return self

    def as_record(self):
        """Return a weights-only checkpoint independent of this plane's storage."""
        self.verify()
        return dict(version=1, format=self.format, shape=self.shape, column_major=self.column_major,
                    scale=self.scale, payload=self.payload.clone(),
                    scales=None if self.scales is None else self.scales.clone())

    @classmethod
    def from_record(cls, record):
        exact(record, ("version", "format", "shape", "column_major", "scale", "payload", "scales"),
              "packed tensor record")
        integer(record["version"], "packed tensor version", 1, 1)
        source = cls(**{k: v for k, v in record.items() if k != "version"})
        scales = source.scales.clone() if source.scales is not None else None
        return replace(source, payload=source.payload.clone(), scales=scales).verify()
