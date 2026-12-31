# SPDX-License-Identifier: Apache-2.0
"""One checked recurrent scan, including hidden/cell carry derivatives."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
from typing import NamedTuple

import torch

from ..kernels.batch import BatchJob, Interface
from ..kernels.execution import (BinaryPort, Bytes, F32, Floats, Port, U32, U64, active, check,
                                 dims, integer, require, scalar, select)
from ..nn.base import boolean


CELLS = ("tanh", "relu", "gru", "gru_before", "lstm", "coupled")
DIRECTIONS = ("forward", "reverse", "both")
_INPUTS = ("input", "wi", "wh", "bi", "bh", "initial", "peephole", "projection",
           "projection_bias", "input_scale", "hidden_scale")
_MASKS = ("enabled", "reset")
_RESULTS = ("output", "final")


class _Shape(ct.Structure):
    _fields_ = [(key, U32) for key in (
        "batches", "tokens", "input", "hidden", "projection", "cell", "direction",
        "optional", "gradients", "controls",
    )] + [(key, F32) for key in ("forget_bias", "cell_clip", "projection_clip")]


class _Sizes(ct.Structure):
    _fields_ = [("elements", U64 * len(_INPUTS))] + [(key, U64) for key in (
        "result_elements", "final_elements", "workspace_bytes", "staging_bytes", "device_bytes",
    )]


class _Arrays(ct.Structure):
    _fields_ = [("inputs", Floats * len(_INPUTS)),
                ("output_upstream", Floats), ("final_upstream", Floats),
                ("enabled", Bytes), ("reset", Bytes), ("output", Floats), ("final", Floats),
                ("derivatives", Floats * len(_INPUTS))]


class Result(NamedTuple):
    """Chronological [B,T,D,P] outputs and optional packed [D,B,S] terminal state."""

    output: torch.Tensor
    final: torch.Tensor | None

    def unpack(self):
        """Return hidden and optional cell states without copying the packed result."""
        check(self.final is not None, "final state was not requested")
        width = self.output.shape[-1]
        if width == self.final.shape[-1]:
            return self.final
        return self.final[..., :width], self.final[..., width:]


@dataclass(frozen=True, slots=True)
class Recurrence:
    """Static scan policy. Shapes derive from activations and gate tensors."""

    cell: str = "lstm"
    direction: str = "forward"
    final: bool = True
    recompute: bool = False
    forget_bias: float = 0.
    cell_clip: float = 0.
    projection_clip: float = 0.

    def __post_init__(self):
        select(self.cell, CELLS, "recurrent cell")
        select(self.direction, DIRECTIONS, "scan direction")
        boolean(self.final, "final")
        boolean(self.recompute, "recompute")
        for key in ("forget_bias", "cell_clip", "projection_clip"):
            value = getattr(self, key)
            value = scalar(value, key) if key == "forget_bias" else scalar(value, key, low=0.)
            check(self.has_cell or value == 0., f"{key} requires an LSTM")
            object.__setattr__(self, key, value)

    @property
    def has_cell(self):
        return self.cell in ("lstm", "coupled")

    @property
    def directions(self):
        return 2 if self.direction == "both" else 1

    @property
    def gates(self):
        if self.cell in ("relu", "tanh"):
            return 1
        return 4 if self.cell == "lstm" else 3

    def _bind(self, input, wi, wh, *, bi=None, bh=None, initial=None, peephole=None,
              projection=None, projection_bias=None, input_scale=None, hidden_scale=None,
              enabled=None, reset=None):
        batch, time, inputs = dims(input, "input sequence", minimum=3, maximum=3)
        directions, gates, hidden, width = dims(wi, "input matrix", minimum=4, maximum=4)
        check((directions, gates, width) == (self.directions, self.gates, inputs),
              "input matrix does not match cell, direction or activation")
        check(self.has_cell or (peephole is None and projection is None),
              "only LSTM cells accept peepholes and projections")
        projected = 0
        if projection is not None:
            _, projected, _ = dims(projection, "projection", minimum=3, maximum=3)
            integer(projected, "projection width", high=hidden)
        else:
            check(projection_bias is None and not self.projection_clip,
                  "projection bias or clipping requires projection weights")
        args = active(dict(input=input, wi=wi, wh=wh, bi=bi, bh=bh, initial=initial,
                           peephole=peephole, projection=projection, projection_bias=projection_bias,
                           input_scale=input_scale, hidden_scale=hidden_scale, enabled=enabled, reset=reset))
        check(wh is not None, "missing recurrent matrix")
        return _Scan(self, batch, time, inputs, hidden, projected, frozenset(args)), args

    def estimate(self, session, input, wi, wh, *, gradients=None, **kwargs):
        job, args = self._bind(input, wi, wh, **kwargs)
        return job.requested(session, args, gradients)

    def __call__(self, session, input, wi, wh, **kwargs):
        job, args = self._bind(input, wi, wh, **kwargs)
        outputs = job.apply(session, args).values
        return Result(outputs[0], outputs[1] if self.final else None)


@dataclass(frozen=True, slots=True)
class _Scan(BatchJob):
    spec: Recurrence
    batch: int
    time: int
    width: int
    hidden: int
    projected: int
    supplied: frozenset[str]

    interface = Interface("aigpu_recurrent", _INPUTS, _MASKS, _RESULTS, _Sizes, _Arrays)

    @property
    def output_width(self):
        return self.projected or self.hidden

    @property
    def state_width(self):
        return self.output_width + (self.hidden if self.spec.has_cell else 0)

    @property
    def inputs(self):
        d, g, h, p = self.spec.directions, self.spec.gates, self.hidden, self.output_width
        b, t, i = self.batch, self.time, self.width
        shapes = dict(
            input=(b, t, i), wi=(d, g, h, i), wh=(d, g, h, p), bi=(d, g, h), bh=(d, g, h),
            initial=(d, b, self.state_width), peephole=(d, g - 1, h), projection=(d, p, h),
            projection_bias=(d, p), input_scale=(d, b, i), hidden_scale=(d, b, p),
            enabled=(b, t), reset=(d, b, t),
        )
        return {name: (BinaryPort if name in _MASKS else Port)(shape)
                for name, shape in shapes.items() if name in self.supplied}

    @property
    def outputs(self):
        directions = self.spec.directions
        ports = {"output": Port((self.batch, self.time, directions, self.output_width))}
        if self.spec.final:
            ports["final"] = Port((directions, self.batch, self.state_width))
        return ports

    def config(self, gradients):
        require(ct.sizeof(_Shape) == 52 and _Shape.forget_bias.offset == 40
                and ct.sizeof(_Sizes) == 128, "recurrent C ABI mismatch")
        controls = int("enabled" in self.supplied) | (int("reset" in self.supplied) << 1)
        if self.spec.final:
            controls |= 4
            if gradients:
                controls |= 8
        if gradients and self.spec.recompute:
            controls |= 16
        optional = self.interface.mask(self.supplied.difference(_INPUTS[:3], _MASKS))
        return _Shape(self.batch, self.time, self.width, self.hidden, self.projected,
                      CELLS.index(self.spec.cell), DIRECTIONS.index(self.spec.direction),
                      optional, self.interface.mask(gradients), controls,
                      self.spec.forget_bias, self.spec.cell_clip, self.spec.projection_clip)

    def result_counts(self, native):
        return native.result_elements, native.final_elements
