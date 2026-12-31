# SPDX-License-Identifier: Apache-2.0
"""Logical head grouping, projection row order and external checkpoint layouts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import torch

from ..kernels.execution import FLOATS, check, dims, integer, scalar
from .state import Geometry


def _matrix(tensor, rows, cols, name):
    check(dims(tensor, name) == (rows, cols), f"{name} must have shape {(rows, cols)}")
    check(tensor.dtype in FLOATS and tensor.device.type in ("cpu", "aigpu"), f"unsupported {name} storage")
    return tensor


@dataclass(frozen=True, slots=True)
class DeltaLayout:
    """A group owns one query and key and an equal number of contiguous value heads."""

    width: int
    heads: int
    groups: int
    keys: int
    values: int
    kernel: int = 4
    epsilon: float = 1.e-6
    qk_epsilon: float = 1.e-6

    def __post_init__(self):
        for name in ("width", "heads", "groups", "keys", "values", "kernel"):
            integer(getattr(self, name), name)
        check(self.heads % self.groups == 0, "value heads must divide into equal groups")
        integer(self.projection, "packed projection width")
        integer(self.heads * 2, "step projection width")
        integer(self.heads * self.keys, "flattened memory rows")
        for name in ("epsilon", "qk_epsilon"):
            value = scalar(getattr(self, name), name)
            check(value > 0, f"{name} must be positive")
            object.__setattr__(self, name, value)

    @classmethod
    def from_config(cls, data):
        """Parse the local linear-attention section of a Qwen3-Next configuration."""
        check(isinstance(data, Mapping) and data.get("model_type") == "qwen3_next",
              "expected a Qwen3-Next configuration")
        check(data.get("hidden_act", "silu") == "silu", "unsupported delta convolution activation")
        return cls(data.get("hidden_size"), data.get("linear_num_value_heads"),
                   data.get("linear_num_key_heads"), data.get("linear_key_head_dim"),
                   data.get("linear_value_head_dim"), data.get("linear_conv_kernel_dim", 4),
                   data.get("rms_norm_eps", 1.e-6))

    @property
    def fanout(self):
        return self.heads // self.groups

    @property
    def key_width(self):
        return self.keys * self.groups

    @property
    def value_width(self):
        return self.values * self.heads

    @property
    def projection(self):
        return self.features + self.value_width

    @property
    def features(self):
        return self.key_width * 2 + self.value_width

    @property
    def geometry(self):
        return Geometry(self.heads * self.keys, self.values, self.features, self.kernel - 1)

    @property
    def parts(self):
        v = self.fanout * self.values
        return self.keys, self.keys, v, v

    def unpack_projection(self, values, steps):
        """Reorder grouped Q/K/V/Z and beta/duration logits into the filter and control axes."""
        batch, time, width = dims(values, "packed projection", minimum=3, maximum=3)
        check(width == self.projection and dims(steps, "step projection") == (batch, time, 2 * self.heads),
              "packed projections have inconsistent dimensions")
        check(values.device == steps.device and values.dtype == steps.dtype,
              "packed projection devices or dtypes differ")
        prefix = (batch, time, self.groups)
        grouping = values.reshape(*prefix, sum(self.parts))
        q, k, v, z = grouping.split(self.parts, dim=3)
        beta, duration = steps.reshape(*prefix, self.fanout * 2).chunk(2, dim=3)
        joined = torch.cat((q.flatten(2), k.flatten(2), v.flatten(2)), dim=2)
        return joined, z.reshape(batch, time, self.heads, self.values), beta.flatten(2), duration.flatten(2)

    def split_filter(self, filtered):
        batch, time, width = dims(filtered, "filtered projection", minimum=3, maximum=3)
        check(width == self.features, "filter width mismatch")
        q, k, v = filtered.split((self.key_width, self.key_width, self.value_width), dim=2)
        key_shape = (batch, time, self.groups, self.keys)
        return q.reshape(key_shape), k.reshape(key_shape), v.reshape(batch, time, self.heads, self.values)

    def pack_rows(self, qkv, gate, beta, duration):
        """Convert separate [Q,K,V], Z, B and A projection matrices to grouped rows."""
        raw = (_matrix(qkv, self.features, self.width, "qkv"),
               _matrix(gate, self.value_width, self.width, "gate"),
               _matrix(beta, self.heads, self.width, "beta"),
               _matrix(duration, self.heads, self.width, "duration"))
        check(all(x.device == qkv.device and x.dtype == qkv.dtype for x in raw),
              "separate matrices must share device and dtype")
        q, k, v = qkv.split((self.key_width, self.key_width, self.value_width), dim=0)

        def interleave(tensors):
            blocks = [value.reshape(self.groups, -1, self.width) for value in tensors]
            return torch.cat(blocks, dim=1).flatten(0, 1)

        return interleave((q, k, v, gate)), interleave((beta, duration))

    def split_rows(self, qkvz, ba):
        """Inverse of pack_rows. Logical output matrices use ordinary nn.Linear order."""
        _matrix(qkvz, self.projection, self.width, "qkvz")
        _matrix(ba, 2 * self.heads, self.width, "ba")
        check(qkvz.dtype == ba.dtype and qkvz.device == ba.device, "incompatible packed matrices")
        shape = self.groups, sum(self.parts), self.width
        q, k, v, gate = [p.flatten(0, 1) for p in qkvz.reshape(shape).split(self.parts, 1)]
        beta, duration = ba.reshape(self.groups, self.fanout * 2, self.width).chunk(2, dim=1)
        return torch.cat((q, k, v), dim=0), gate, beta.flatten(0, 1), duration.flatten(0, 1)

    def memory(self, state):
        """Restore a four-dimensional delta matrix from the common mixer state."""
        self.geometry.validate(state, state.batches, state.device)
        return state.scan.reshape(state.batches, self.heads, self.keys, self.values)
