# SPDX-License-Identifier: Apache-2.0
"""Compact, optionally trainable rotary tables for arbitrary token positions."""

from __future__ import annotations

from dataclasses import dataclass

import torch
from torch import nn

from ..kernels.attention_layout import Rotation
from ..kernels.execution import MAX_U32, check, dims, integer, scalar
from ..nn.base import boolean, factory_options, optional


@dataclass(frozen=True, slots=True, eq=False)
class PositionMap:
    """One table shared by queries, keys and repeated document positions."""

    rotation: Rotation
    rotary: torch.Tensor
    position_ids: torch.Tensor | None

    @property
    def nbytes(self):
        return self.rotary.nbytes + (self.position_ids.nbytes if self.position_ids is not None else 0)

    def arguments(self):
        return dict(rotary=self.rotary, position_ids=self.position_ids)


def _positions(ids, context, enabled):
    shape = dims(ids, "position IDs", minimum=2, maximum=2)
    check(ids.dtype in (torch.int32, torch.int64), "position IDs must be int32 or int64")
    check(ids.device.type in ("cpu", "aigpu"), "unsupported position device")
    control = ids.detach().to(device="cpu", dtype=torch.long)
    if enabled is not None:
        check(dims(enabled, "enabled") == shape and enabled.device == ids.device
              and enabled.dtype == torch.bool, "token control must be a matching boolean matrix")
        mask = enabled.cpu()
        # Specifying no active tokens still needs a legal one-row table.
        # Reuse an active position when one exists to avoid an extra row.
        live = control[mask]
        default = live[0].item() if live.numel() else 0
        control = torch.where(mask, control, default)
    lo, hi = torch.aminmax(control)
    check(lo.item() >= 0 and hi.item() < context, "active token outside rotary context")
    return torch.unique(control, sorted=True, return_inverse=True)


class RotaryTable(nn.Module):
    """Form an FP32 table with double precision angles and optional trainable offsets.

    Frequencies are retained as immutable host values so moving a model
    through a narrow dtype cannot round the long-context angle basis.
    Trainable log-frequency offsets start at zero. The same map can feed
    every self-attention layer in a batch.
    """

    def __init__(self, frequencies, context, *, magnitude=1., pairing="split_half",
                 first_feature=0, trainable=False, device=None, dtype=None):
        super().__init__()
        self.context = integer(context, "rotary context")
        self.rotation = Rotation(0, first_feature, pairing)
        self.magnitude = scalar(magnitude, "rotary magnitude", low=2.**-149)
        check(type(frequencies) in (list, tuple) and frequencies, "missing rotary basis")
        for freq in frequencies:
            check(type(freq) in (int, float) and 0 < freq <= 1e12, "invalid inverse frequency")
        self.frequencies = tuple(map(float, frequencies))
        integer(self.features + self.rotation.first_feature, "rotary feature extent")
        options = factory_options(device, dtype)
        self.register_buffer("_anchor", torch.empty(0, **options), persistent=False)
        optional(self, "log_offset", (len(self.frequencies),), options,
                 boolean(trainable, "trainable"))
        if self.log_offset is not None:
            nn.init.zeros_(self.log_offset)

    @classmethod
    def geometric(cls, features, context, *, base=10000., stretch=1., **options):
        integer(features, "rotary features", 2, 65536)
        check(features % 2 == 0, "rotary width must be even")
        base = scalar(base, "frequency base", low=1.)
        stretch = scalar(stretch, "stretch", low=2.**-149)
        frequencies = [base ** (-i / features) / stretch for i in range(0, features, 2)]
        return cls(frequencies, context, **options)

    @classmethod
    def from_config(cls, config, context, **options):
        """Retain the serving engine's fixed-context scaling convention."""
        from aigpu_serve.rotary import RotaryConfig

        check(isinstance(config, RotaryConfig), "expected an aigpu_serve RotaryConfig")
        pairing = "interleaved" if config.interleaved else "split_half"
        return cls(config.frequencies(context).tolist(), context, magnitude=config.magnitude,
                   pairing=pairing, **options)

    @property
    def features(self):
        return 2 * len(self.frequencies)

    @property
    def device(self):
        return self._anchor.device

    def _angles(self, positions):
        basis = torch.tensor(self.frequencies, device="cpu", dtype=torch.float64)
        if self.log_offset is not None:
            basis = basis * self.log_offset.to(device="cpu", dtype=torch.float64).exp()
            if not bool((basis.isfinite() & (basis > 0.)).all()):
                raise FloatingPointError("invalid trained inverse frequency")
        phases = positions.to(torch.float64)[:, None] * basis
        if not bool(phases.isfinite().all()):
            raise FloatingPointError("nonfinite rotary angles")
        table = torch.stack((phases.cos(), phases.sin()), dim=-1)
        return (table * self.magnitude).float().to(self.device)

    def window(self, length, *, start=0):
        """Build consecutive rows for each batch, without a position index array."""
        integer(start, "start", 0, self.context - 1)
        integer(length, "time dimension", 1, self.context - start)
        positions = torch.arange(start, start + length, device="cpu")
        return PositionMap(self.rotation, self._angles(positions), None)

    def forward(self, position_ids, *, enabled=None):
        rows, compact = _positions(position_ids, self.context, enabled)
        check(self.device == position_ids.device, "rotary table and position devices differ")
        integer(rows.numel(), "distinct positions", 1, MAX_U32)
        return PositionMap(self.rotation, self._angles(rows), compact.to(self.device))

    def get_extra_state(self):
        return dict(version=1, frequencies=self.frequencies, magnitude=self.magnitude,
                    context=self.context, first_feature=self.rotation.first_feature,
                    pairing=self.rotation.pairing, learned=self.log_offset is not None)

    def set_extra_state(self, state):
        reference = self.get_extra_state()
        check(type(state) is dict and state.keys() == reference.keys(), "invalid rotary checkpoint")
        for key, expected in reference.items():
            value = state[key]
            check(type(value) is type(expected), "invalid rotary metadata")
            if key == "frequencies":
                check(all(type(n) is float for n in value), "invalid rotary basis")
            check(value == expected, "rotary configuration mismatch")

    def extra_repr(self):
        return (f"features={self.features}, context={self.context}, "
                f"pairing={self.rotation.pairing}, trainable={self.log_offset is not None}")
