# SPDX-License-Identifier: Apache-2.0
"""Boundary types for static PyTorch graphs and immutable TensorIR payloads."""

from __future__ import annotations

from dataclasses import dataclass
import math
import sys

import torch

from aigpu_cc import DType, Tensor, TensorType


class Unsupported(ValueError):
    """The requested graph cannot be represented under the selected execution policy."""


def need(condition, reason):
    if not condition:
        raise Unsupported(reason)


TORCH = {
    DType.FP32: torch.float32,
    DType.FP16: torch.float16,
    DType.BF16: torch.bfloat16,
    DType.I32: torch.int32,
    DType.BOOL: torch.bool,
    DType.I8: torch.int8,
    DType.U8: torch.uint8,
}
WIRE = {v: k for k, v in TORCH.items()}


def dtype(value):
    if value not in WIRE:
        raise Unsupported(f"unsupported torch dtype {value}")
    return WIRE[value]


def static_shape(value):
    shape = tuple(value.shape)
    need(all(type(n) is int and n > 0 for n in shape),
         "symbolic or empty tensor extent, select dynamic=False and use positive dimensions")
    return shape


def strides(tensor):
    result = tuple(tensor.stride())
    need(all(type(n) is int and n >= 0 for n in result), "unsupported symbolic or negative stride")
    return result


def dense(shape, stride):
    """Whether a new tensor with this layout can own a compact, writable allocation."""
    pitch = 1
    for step, n in sorted(zip(stride, shape, strict=True)):
        if n > 1:
            if step != pitch:
                return False
            pitch *= n
    return True


@dataclass(frozen=True, slots=True)
class Fixed:
    """Specialized scalar argument whose value is part of the graph contract."""

    name: str
    expected: int | float | str | bool | None

    def __post_init__(self):
        value = self.expected
        need(value is None or type(value) in (int, float, str, bool), "unrecognized scalar argument")
        if type(value) is float:
            need(math.isfinite(value), "nonfinite scalar argument")

    def check(self, value):
        need(type(value) is type(self.expected) and value == self.expected and
             (type(value) is not float or value.hex() == self.expected.hex()),
             f"specialized value of {self.name} changed")


@dataclass(frozen=True, slots=True)
class EmptyStats:
    """The two unused evaluation statistics have metadata but no payload."""

    name: str
    device: torch.device
    logical: torch.dtype

    def check(self, tensor):
        need(isinstance(tensor, torch.Tensor) and tensor.layout == torch.strided
             and not tensor.is_nested and tensor.device == self.device
             and tensor.device.type in ("cpu", "aigpu") and tensor.dtype == self.logical
             and dtype(self.logical).floating and tuple(tensor.shape) == (0,)
             and strides(tensor) == (1,), "expected an empty normalization statistic")

    def allocate(self):
        return torch.empty((0,), dtype=self.logical, device=self.device)


@dataclass(frozen=True, slots=True)
class Port:
    name: str
    spec: TensorType
    device: torch.device
    logical: torch.dtype
    stride: tuple[int, ...]
    layout_sensitive: bool = False

    @classmethod
    def capture(cls, name, value):
        need(isinstance(value, torch.Tensor) and value.layout == torch.strided and
             not value.is_nested and not value.is_quantized, "expected a dense input tensor")
        need(value.device.type in ("cpu", "aigpu"), "only CPU and aigpu inputs are supported")
        # Wide input IDs have a dedicated index path with checked staging.
        physical = DType.I32 if value.dtype == torch.long else dtype(value.dtype)
        return cls(name, TensorType(static_shape(value), physical), value.device, value.dtype, strides(value))

    def check(self, value):
        actual = Port.capture(self.name, value)
        need(actual.spec == self.spec and actual.logical == self.logical and actual.device == self.device,
             f"argument {self.name} differs from its static signature")
        need(not self.layout_sensitive or actual.stride == self.stride,
             f"argument {self.name} has different strides for a captured view")

    def pack(self, value):
        self.check(value)
        need(sys.byteorder == "little", "TensorIR wire staging requires a little-endian host")
        host = value.detach().resolve_neg().to("cpu").contiguous()
        if self.logical == torch.long:
            low, high = DType.I32.bounds
            need(host.amin().item() >= low and host.amax().item() <= high,
                 f"indices in {self.name} exceed signed i32")
            host = host.to(torch.int32)
        if self.spec.dtype == DType.BOOL:
            # Normalize true encoded with a noncanonical byte via a byte view.
            host = torch.ne(host, False)
        raw = host.reshape(-1).view(torch.uint8).numpy().tobytes()
        return Tensor(self.spec, raw)


def unpack(value, device, stride=None, logical=None):
    need(sys.byteorder == "little", "TensorIR wire staging requires a little-endian host")
    spec = value.type
    # The returned tensor must own writable storage independent of the
    # input and the compiler's immutable constant and result objects.
    result = torch.frombuffer(bytearray(value.data), dtype=TORCH[spec.dtype]).reshape(spec.shape)
    if logical is not None and logical != result.dtype:
        need(logical == torch.long and spec.dtype == DType.I32, "unsupported result conversion")
        result = result.long()
    if stride is not None and stride != tuple(result.stride()):
        need(dense(spec.shape, stride), "cannot restore a non-dense arithmetic result")
        other = torch.empty_strided(spec.shape, stride, device=device, dtype=result.dtype)
        return other.copy_(result)
    return result.to(device=device)


@dataclass(frozen=True, slots=True)
class View:
    """A metadata operation replayed on an input or output at the graph boundary."""

    kind: str
    args: tuple

    def apply(self, value):
        if self.kind == "transpose":
            return value.permute(self.args)
        if self.kind == "reshape":
            return value.reshape(self.args)
        if self.kind == "view":
            return value.view(self.args)
        if self.kind == "unsqueeze":
            return value.unsqueeze(*self.args)
        if self.kind == "squeeze":
            return value.squeeze(self.args)
        if self.kind == "broadcast":
            return value.expand(self.args)
        if self.kind == "slice":
            return value[tuple(slice(*part) for part in self.args)]
        if self.kind == "alias":
            return value.detach()
        raise Unsupported(f"unknown output view {self.kind}")


@dataclass(frozen=True, slots=True)
class Value:
    name: str
    spec: TensorType
    index64: bool = False
    base: str | None = None
    views: tuple[View, ...] = ()

    @property
    def shape(self):
        return self.spec.shape

    @property
    def rank(self):
        return self.spec.rank

    @property
    def dtype(self):
        return self.spec.dtype

    @property
    def logical(self):
        return torch.long if self.index64 else TORCH[self.spec.dtype]

    @property
    def root(self):
        return self.name if self.base is None else self.base

    def check(self, example):
        need(isinstance(example, torch.Tensor), f"{self.name} expected tensor metadata")
        need(static_shape(example) == self.shape and example.dtype == self.logical,
             f"result {self.name} inferred {self.shape} {self.logical}, "
             f"captured {tuple(example.shape)} {example.dtype}")


@dataclass(frozen=True, slots=True)
class Uninitialized:
    """A shape-only allocation. Only a complete overwrite may consume it."""

    spec: TensorType
