# SPDX-License-Identifier: Apache-2.0
"""Typed tensor staging and first-order pullbacks for native kernel jobs."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
import math
from numbers import Real
from typing import Any

import torch
from torch.autograd.function import once_differentiable

from .session import Footprint, Session


MAX_U32 = (1 << 32) - 1
U32 = ct.c_uint32
U64 = ct.c_uint64
F32 = ct.c_float
F64 = ct.c_double
Floats = ct.POINTER(F32)
Indices = ct.POINTER(U32)
Longs = ct.POINTER(ct.c_int64)
Bytes = ct.POINTER(ct.c_uint8)
FLOATS = (torch.float16, torch.bfloat16, torch.float32)


def check(condition, message):
    if not condition:
        raise ValueError(message)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def integer(value, label, low=1, high=MAX_U32):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} must lie in [{low}, {high}]")
    return value


def scalar(value, label, *, low=-math.inf, high=math.inf):
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"{label} must be real")
    try:
        result = F32(value).value
    except (TypeError, OverflowError) as exc:
        raise ValueError(f"invalid FP32 scalar for {label}") from exc
    if not math.isfinite(result) or not low <= value <= high or (result == 0 and value != 0):
        raise ValueError(f"value outside FP32 range for {label}")
    return result


def select(value, labels, key):
    if not isinstance(value, str) or value not in labels:
        raise ValueError(f"{key} must be one of {labels}")
    return labels.index(value)


def dims(tensor, label, *, minimum=1, maximum=32):
    check(type(tensor) in (torch.Tensor, torch.nn.Parameter) and tensor.layout == torch.strided
          and not tensor.is_nested, f"expected a dense tensor for {label}")
    check(minimum <= tensor.ndim <= maximum, f"wrong number of dimensions for {label}")
    return tuple(integer(n, label) for n in tensor.shape)


def active(values):
    return {name: value for name, value in values.items() if value is not None}


@dataclass(frozen=True, slots=True)
class Port:
    shape: tuple[int, ...]
    dtype: torch.dtype = torch.float32
    differentiable: bool = True

    def __post_init__(self):
        for n in self.shape:
            integer(n, "tensor extent")
        check(self.elements <= ((1 << 63) - 1) // self.dtype.itemsize, "oversized tensor extent")
        check(not self.differentiable or self.dtype == torch.float32,
              "only FP32 kernel ports support derivatives")

    @property
    def elements(self):
        return math.prod(self.shape)

    @property
    def nbytes(self):
        return self.elements * self.dtype.itemsize

    def check(self, value, name, device):
        shape = dims(value, name, minimum=0)
        check(shape == self.shape, f"{name} shape {shape} differs from required {self.shape}")
        check(value.device == device and device.type in ("cpu", "aigpu"),
              f"{name} must reside on the same CPU or aigpu device")
        self.check_dtype(value, name)
        if torch.is_grad_enabled() and value.requires_grad and not self.differentiable:
            raise ValueError(f"{name} is a fixed kernel control, detach it explicitly")

    def check_dtype(self, value, name):
        if self.dtype == torch.float32:
            check(value.dtype in FLOATS, f"{name} must be FP32, FP16 or BF16")
        else:
            check(value.dtype == self.dtype, f"{name} must have type {self.dtype}")

    def stage(self, value):
        # Copy even an already contiguous CPU operand to establish alignment,
        # isolate overlapping views and keep the caller's storage private.
        return value.detach().resolve_neg().to(device="cpu", dtype=self.dtype, copy=True,
                                               memory_format=torch.contiguous_format)

    def allocate(self):
        return torch.empty(self.shape, dtype=self.dtype, device="cpu")


class BinaryPort(Port):
    """A read-only binary control stored in bytes, independent of PyTorch bool layout."""

    __slots__ = ()

    def __init__(self, shape):
        super().__init__(shape, torch.uint8, False)

    def check_dtype(self, value, name):
        check(value.dtype in (torch.uint8, torch.bool), f"{name} must be bool or uint8")

    def stage(self, value):
        staged = super().stage(value)
        check(int(staged.max()) <= 1, "mask entries must be zero or one")
        return staged


def pointers(arrays, **tensors):
    """Set the named pointer fields without changing the lifetime of their owners."""
    kinds = dict(type(arrays)._fields_)
    for key, value in tensors.items():
        if value is not None:
            setattr(arrays, key, pointer(value, kinds[key]))


def pointer(value, kind=Floats):
    if value is None:
        return None
    dtype = {Floats: torch.float32, Indices: torch.uint32, Bytes: torch.uint8, Longs: torch.int64}.get(kind)
    if not (type(value) is torch.Tensor and value.device.type == "cpu"
            and value.is_contiguous() and value.dtype == dtype and value.numel()
            and value.data_ptr() and value.data_ptr() % ct.alignment(kind._type_) == 0):
        raise RuntimeError(f"incompatible native pointer representation for {kind}")
    return ct.cast(value.data_ptr(), kind)


@dataclass(frozen=True, slots=True)
class Schedule:
    footprint: Footprint
    config: Any
    protocol: Any
    extra: Any = None


@dataclass(slots=True)
class Prepared:
    inputs: dict[str, torch.Tensor]
    outputs: dict[str, torch.Tensor]
    upstream: dict[str, torch.Tensor]
    derivatives: dict[str, torch.Tensor]
    extra: dict[str, Any]


@dataclass(frozen=True, slots=True)
class Result:
    values: tuple[torch.Tensor, ...]
    diagnostics: dict[str, Any]

    @property
    def output(self):
        return self.values[0]


class Job:
    name: str
    inputs: dict[str, Port]
    outputs: dict[str, Port]

    def validate(self, tensors):
        check(tensors.keys() == self.inputs.keys(), f"incorrect operand set for {self.name}")
        first = next(iter(tensors.values()))
        check(isinstance(first, torch.Tensor), "first operand must be a tensor")
        for key, port in self.inputs.items():
            port.check(tensors[key], key, first.device)

    def estimate(self, session, gradients=()):
        check(isinstance(session, Session), "expected an aigpu_torch kernel session")
        names = tuple(gradients)
        check(len(set(names)) == len(names), "duplicate gradient request")
        check(all(k in self.inputs and self.inputs[k].differentiable for k in names),
              "invalid gradient request")
        return session._submit(self, None, names, estimate=True)

    def volumes(self, gradients):
        source_bytes = sum(p.nbytes for p in self.inputs.values())
        result_bytes = sum(p.nbytes for p in self.outputs.values())
        if gradients:
            source_bytes += result_bytes
            result_bytes += sum(self.inputs[key].nbytes for key in gradients)
        return source_bytes, result_bytes

    def requested(self, session, values, gradients=None):
        self.validate(values)
        if gradients is None:
            gradients = tuple(k for k, v in values.items() if v.requires_grad)
        return self.estimate(session, gradients)

    def result_type(self, key, source):
        return next(iter(source.values())).dtype

    def prepare(self, context, gradients):
        raise NotImplementedError

    def invoke(self, context, plan, data):
        raise NotImplementedError

    def execute(self, context, plan, operands, gradients):
        sources, incoming, inference = operands
        # This runs under the session's serialization lock on its owner
        # thread. Recheck metadata after queuing before allocating buffers.
        # Inference mode is thread-local. Allocate on the owner's thread
        # with the caller's mode so outputs keep the right version rules.
        with torch.inference_mode() if inference else torch.no_grad():
            self.validate(sources)
            device = next(iter(sources.values())).device
            if gradients:
                check(incoming.keys() == self.outputs.keys(), "wrong set of upstream gradients")
                for key, port in self.outputs.items():
                    if incoming[key] is not None:
                        port.check(incoming[key], "upstream " + key, device)
            material = {k: v.stage(sources[k]) for k, v in self.inputs.items()}
            output = {k: v.allocate() for k, v in self.outputs.items()}
            upstream = {}
            if gradients:
                for key, port in self.outputs.items():
                    value = incoming[key]
                    upstream[key] = port.allocate().zero_() if value is None else port.stage(value)
            leaves = {key: self.inputs[key].allocate() for key in gradients}
            data = Prepared(material, output, upstream, leaves, {})
            self.invoke(context, plan, data)
            if gradients:
                return {key: v.to(device=device, dtype=sources[key].dtype) for key, v in leaves.items()}
            values = tuple(v.to(device=device, dtype=self.result_type(k, sources)) for k, v in output.items())
            return Result(values, data.extra)

    def apply(self, session, tensors):
        check(isinstance(session, Session), "expected an aigpu_torch kernel session")
        self.validate(tensors)
        diagnostics = {}
        values = tuple(tensors[name] for name in self.inputs)
        outputs = _Autograd.apply(session, self, diagnostics, *values)
        return Result(tuple(outputs), diagnostics)


class _Autograd(torch.autograd.Function):
    @staticmethod
    def forward(ctx, session, job, report, *values):
        names = tuple(job.inputs)
        operands = dict(zip(names, values, strict=True))
        result = session._submit(job, (operands, {}, torch.is_inference_mode_enabled()))
        ctx.job = job
        ctx.session = session
        ctx.set_materialize_grads(False)
        ctx.save_for_backward(*values)
        report.update(result.diagnostics)
        return result.values

    @staticmethod
    @once_differentiable
    def backward(ctx, *incoming):
        job = ctx.job
        keys = tuple(job.inputs)
        required = tuple(k for k, need in zip(keys, ctx.needs_input_grad[3:], strict=True) if need)
        leaves = {}
        if required and any(v is not None for v in incoming):
            # Reading saved_tensors invokes PyTorch's version check before
            # a recomputed forward could observe a modified weight.
            source = dict(zip(keys, ctx.saved_tensors, strict=True))
            gradients = dict(zip(job.outputs, incoming, strict=True))
            leaves = ctx.session._submit(job, (source, gradients, False), required)
        return (None, None, None, *(leaves.get(k) for k in keys))
