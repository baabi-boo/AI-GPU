# SPDX-License-Identifier: Apache-2.0
"""Native per-channel energy normalization with state and reference derivatives."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
import math
from typing import NamedTuple

import torch

from ..kernels.execution import (Floats, Indices, Job, Port, Schedule, U32, U64, active, check,
                                 dims, integer, pointer, pointers, require)
from ..kernels.session import Footprint
from ..nn.base import boolean
from ..speech.transcript import IndexPort


PARAMETERS = ("smoothing", "strength", "bias", "exponent", "epsilon")
_FIELDS = ("input", "reference", "initial", *PARAMETERS)


class _Shape(ct.Structure):
    _fields_ = [(key, U32) for key in (
        "batches", "frames", "channels", "radius", "flags", "shared", "gradients", "stride",
    )]


class _Sizes(ct.Structure):
    _fields_ = [(key, U64) for key in (
        "signal_elements", "state_elements", "parameter_elements", "output_elements",
        "checkpoint_rows", "checkpoint_bytes", "replay_bytes", "recurrence_bytes",
        "partial_bytes", "workspace_bytes", "staging_bytes", "device_bytes",
    )]


class _Arrays(ct.Structure):
    _fields_ = ([(k, Floats) for k in (*_FIELDS, "upstream", "final_upstream")]
                + [("lengths", Indices), ("reset", Indices)]
                + [("result", Floats), ("final_state", Floats), ("trace", Floats)]
                + [("d_" + k, Floats) for k in _FIELDS])


class Energy(NamedTuple):
    """A compressed signal, differentiable final state and optional detached state history."""

    result: torch.Tensor
    final_state: torch.Tensor
    trace: torch.Tensor | None


def replay_stride(frames):
    """Minimize the number of double-pair rows held for checkpoints and replay."""
    integer(frames, "number of frames")
    k = math.isqrt(frames)
    choices = [1, k]
    if k < frames:
        choices.append(k + 1)
    # The minimum of ceil(n/s) + s is attained at floor(sqrt(n))
    # or the next integer. Stride one reuses the checkpoints in place.
    def rows(stride):
        return (frames + stride - 1) // stride + (stride if stride > 1 else 0)

    return min(choices, key=rows)


def _mask(keys):
    return sum(1 << i for i, name in enumerate(_FIELDS) if name in keys)


class _Control(IndexPort):
    """Stage host or device metadata on the owner thread after admission."""

    __slots__ = ()

    def check(self, value, name, device):
        check(isinstance(value, torch.Tensor), f"expected a tensor for {name}")
        super().check(value, name, value.device)

    def check_dtype(self, value, name):
        if name == "reset" and value.dtype in (torch.bool, torch.uint8):
            return
        super().check_dtype(value, name)


@dataclass(frozen=True, slots=True)
class PCEN:
    """PCEN over [batch, frames, channels] with scalar or per-channel controls."""

    radius: int = 0
    prime: bool = False
    stride: int | None = None

    def __post_init__(self):
        integer(self.radius, "local maximum radius", low=0)
        boolean(self.prime, "prime")
        if self.stride is not None:
            integer(self.stride, "checkpoint stride")

    def _bind(self, input, smoothing, strength, bias, exponent, epsilon, *, reference=None,
              initial=None, lengths=None, reset=None, trace=False):
        b, t, c = dims(input, "energy", minimum=3, maximum=3)
        boolean(trace, "trace")
        check(initial is None or not self.prime, "initial state and reference priming are exclusive")
        check(self.stride is None or self.stride <= t, "checkpoint stride exceeds frame count")
        controls = dict(smoothing=smoothing, strength=strength, bias=bias, exponent=exponent, epsilon=epsilon)
        shared = set()
        for name, value in controls.items():
            shape = dims(value, name, minimum=0, maximum=1)
            if not shape:
                shared.add(name)
            else:
                check(shape == (c,), f"expected a scalar or one {name} per channel")
        values = active(dict(input=input, reference=reference, initial=initial, **controls,
                             lengths=lengths, reset=reset))
        return _Normalize(self, b, t, c, frozenset(values), frozenset(shared), trace), values

    def estimate(self, session, input, *, gradients=None, **options):
        """Return an exact native footprint for one pass, including final-state traffic."""
        job, values = self._bind(input, **options)
        if gradients is None and not torch.is_grad_enabled():
            gradients = ()
        return job.requested(session, values, gradients)

    def __call__(self, session, input, *, smoothing, strength, bias, exponent, epsilon,
                 reference=None, initial=None, lengths=None, reset=None, trace=False):
        job, values = self._bind(input, smoothing, strength, bias, exponent, epsilon,
                                 reference=reference, initial=initial, lengths=lengths, reset=reset, trace=trace)
        response = job.apply(session, values)
        history = response.diagnostics.get("trace")
        return Energy(*response.values, history.to(input.device) if history is not None else None)


@dataclass(frozen=True, slots=True)
class _Normalize(Job):
    spec: PCEN
    batch: int
    frames: int
    channels: int
    supplied: frozenset[str]
    shared: frozenset[str]
    trace: bool

    name = "aigpu_pcen"

    @property
    def signal(self):
        return Port((self.batch, self.frames, self.channels))

    @property
    def state(self):
        return Port((self.batch, self.channels))

    @property
    def inputs(self):
        props = {"input": self.signal}
        if "reference" in self.supplied:
            props["reference"] = self.signal
        if "initial" in self.supplied:
            props["initial"] = self.state
        for key in PARAMETERS:
            props[key] = Port(()) if key in self.shared else Port((self.channels,))
        if "reset" in self.supplied:
            props["reset"] = _Control((self.batch, self.frames))
        if "lengths" in self.supplied:
            props["lengths"] = _Control((self.batch,))
        return props

    @property
    def outputs(self):
        return dict(result=self.signal, final_state=self.state)

    def result_type(self, key, source):
        return torch.float32

    def _shape(self, gradients, report):
        flags = sum(1 << i for i, k in enumerate(("reference", "initial", "lengths", "reset"))
                    if k in self.supplied)
        flags |= int(self.spec.prime) << 4
        flags |= int(report) << 5
        flags |= int(bool(gradients)) << 6
        stride = self.spec.stride or replay_stride(self.frames)
        return _Shape(self.batch, self.frames, self.channels, self.spec.radius, flags,
                      _mask(self.shared), _mask(gradients), stride if gradients else 0)

    def prepare(self, context, gradients):
        require(ct.sizeof(_Shape) == 32 and ct.sizeof(_Sizes) == 96 and
                ct.sizeof(_Arrays) == 23 * ct.sizeof(ct.c_void_p), "unexpected PCEN C ABI")
        protocol = context.protocol(self.name, _Shape, _Sizes, _Arrays)
        report = self.trace and not gradients
        shape = self._shape(gradients, report)
        sizes = protocol.requirements(shape)
        count = len(self.shared) + self.channels * (len(PARAMETERS) - len(self.shared))
        require((sizes.signal_elements, sizes.state_elements, sizes.parameter_elements, sizes.output_elements)
                == (self.signal.elements, self.state.elements, count, self.signal.elements),
                "incorrect PCEN tensor dimensions")
        stride = shape.stride
        rows = (self.frames + stride - 1) // stride if stride else 0
        row_bytes = 16 * self.state.elements
        require((sizes.checkpoint_rows, sizes.checkpoint_bytes, sizes.replay_bytes)
                == (rows, rows * row_bytes, (stride if stride > 1 else 0) * row_bytes),
                "incorrect PCEN checkpoint traffic")
        require(sizes.workspace_bytes == sizes.checkpoint_bytes + sizes.replay_bytes + sizes.recurrence_bytes
                + sizes.partial_bytes, "inconsistent PCEN workspace")
        read, write = self.volumes(gradients)
        if report:
            write += self.signal.nbytes
        require(sizes.staging_bytes == write and sizes.device_bytes == read + write + sizes.workspace_bytes,
                "incorrect PCEN transfer sizes")
        device = context.native is not None
        cost = Footprint(read, write, write if device else write + sizes.workspace_bytes,
                         sizes.device_bytes if device else 0)
        return Schedule(cost, shape, protocol, report)

    def invoke(self, context, plan, data):
        arrays = _Arrays()
        pointers(arrays, **data.inputs, **data.outputs)
        arrays.upstream = pointer(data.upstream.get("result"))
        arrays.final_upstream = pointer(data.upstream.get("final_state"))
        if plan.extra:
            data.extra["trace"] = self.signal.allocate()
            arrays.trace = pointer(data.extra["trace"])
        for name, value in data.derivatives.items():
            setattr(arrays, "d_" + name, pointer(value))
        plan.protocol.run(plan.config, arrays)
