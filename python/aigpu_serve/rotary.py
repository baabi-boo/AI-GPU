# SPDX-License-Identifier: Apache-2.0
"""Rotary position transforms and context scaling for autoregressive inference."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import math

import numpy as np

from .errors import (InvalidModel, NumericalError, ResourceLimit, array, boolean,
                     check, integer, number, readonly)


def _positive(value, name):
    return number(value, name, 1e-12, 1e12)


def _dimension(rotations, dim, base, length):
    return dim * math.log(length / (rotations * 2 * math.pi)) / (2 * math.log(base))


def _ramp(lower, upper, half):
    lower = max(0, math.floor(lower))
    upper = min(half * 2 - 1, math.ceil(upper))
    span = max(upper - lower, .001)
    return np.clip((np.arange(half, dtype=np.float64) - lower) / span, 0, 1)


def yarn_scale(factor, multiplier=1.0):
    return 1.0 if factor <= 1.0 else 0.1 * multiplier * math.log(factor) + 1.0


@dataclass(frozen=True, slots=True)
class RotaryConfig:
    width: int
    base: float = 10000.0
    kind: str = "default"
    factor: float = 1.0
    original: int = 8192
    low_freq: float = 1.0
    high_freq: float = 4.0
    beta_fast: float = 32.0
    beta_slow: float = 1.0
    attention_factor: float | None = None
    mscale: float = 1.0
    mscale_all_dim: float = 0.0
    interleaved: bool = False

    def __post_init__(self):
        d = integer(self.width, "rotary width", 2, 65536)
        check(d % 2 == 0, "rotary width must be even")
        object.__setattr__(self, "width", d)
        object.__setattr__(self, "base", number(self.base, "rope base", 1.00001, 1e15))
        object.__setattr__(self, "original", integer(self.original, "original context", 1, 1 << 31))
        object.__setattr__(self, "factor", number(self.factor, "rope factor", 1, 1e6))
        check(self.kind in ("default", "linear", "llama3", "yarn", "dynamic"),
              "unsupported rotary scaling")
        check(self.kind != "default" or self.factor == 1.0, "unexpected scaling in default RoPE")
        check(self.kind != "dynamic" or d > 2, "dynamic RoPE needs at least four dimensions")
        for key in ("low_freq", "high_freq", "beta_fast", "beta_slow"):
            object.__setattr__(self, key, _positive(getattr(self, key), key))
        check(self.low_freq < self.high_freq, "low frequency must precede high")
        check(self.beta_slow < self.beta_fast, "invalid YaRN correction bounds")
        for key in ("mscale", "mscale_all_dim"):
            object.__setattr__(self, key, number(getattr(self, key), key, 0, 1000))
        if self.attention_factor is not None:
            object.__setattr__(self, "attention_factor", _positive(self.attention_factor, "attention factor"))
        boolean(self.interleaved, "interleaved")

    @classmethod
    def from_config(cls, config, width, *, interleaved=False):
        """Decode the HF rope_scaling and rope_parameters representations."""
        check(isinstance(config, dict), "expected model configuration", InvalidModel)
        data = config.get("rope_parameters")
        if data is None:
            data = config.get("rope_scaling")
        if data is None:
            data = {}
        check(isinstance(data, dict), "invalid rope_scaling", InvalidModel)
        if "type" in data and "rope_type" in data:
            check(data["type"] == data["rope_type"], "ambiguous rope scaling", InvalidModel)
        kind = data.get("rope_type", data.get("type", "default"))
        original = data.get("original_max_position_embeddings",
                            config.get("original_max_position_embeddings", config.get("max_position_embeddings", 8192)))
        if kind == "llama3":
            required = {"factor", "low_freq_factor", "high_freq_factor", "original_max_position_embeddings"}
            check(required <= data.keys(), "missing llama3 rotary parameters", InvalidModel)
        if kind != "default":
            check("factor" in data, "missing rotary scaling factor", InvalidModel)
        return cls(width=width, base=data.get("rope_theta", config.get("rope_theta", 10000.0)),
                   kind=kind, factor=data.get("factor", 1.0), original=original,
                   low_freq=data.get("low_freq_factor", 1.0), high_freq=data.get("high_freq_factor", 4.0),
                   beta_fast=data.get("beta_fast", 32.0), beta_slow=data.get("beta_slow", 1.0),
                   attention_factor=data.get("attention_factor"), mscale=data.get("mscale", 1.0),
                   mscale_all_dim=data.get("mscale_all_dim", 0.0), interleaved=interleaved)

    def frequencies(self, context=None):
        """Use one frequency basis for the complete cache lifetime.

        Dynamic NTK uses the configured target length for every page. A
        request cannot reuse earlier keys at another target length.
        """
        base = self.base
        if self.kind == "dynamic":
            n = integer(context, "fixed dynamic context", 1, 1 << 31)
            if n > self.original:
                stretch = self.factor * n / self.original - (self.factor - 1)
                base *= stretch ** (self.width / (self.width - 2))
        index = np.arange(0, self.width, 2, dtype=np.float64)
        raw = base ** (-index / self.width)
        if self.kind == "linear":
            raw /= self.factor
        elif self.kind == "llama3":
            cycles = self.original * raw / (2 * math.pi)
            blend = np.clip((cycles - self.low_freq) / (self.high_freq - self.low_freq), 0, 1)
            raw = raw * (blend + (1 - blend) / self.factor)
        elif self.kind == "yarn":
            first = _dimension(self.beta_fast, self.width, base, self.original)
            last = _dimension(self.beta_slow, self.width, base, self.original)
            scaled = _ramp(first, last, self.width // 2)
            raw = raw * (1 - scaled + scaled / self.factor)
        return readonly(raw)

    @property
    def magnitude(self):
        if self.attention_factor is not None:
            return self.attention_factor
        if self.kind == "yarn":
            return yarn_scale(self.factor, self.mscale) / yarn_scale(self.factor, self.mscale_all_dim)
        return 1.0

    @property
    def logit_multiplier(self):
        if self.kind == "yarn":
            return yarn_scale(self.factor, self.mscale_all_dim) ** 2
        return 1.0


class Rotary:
    """Bounded, lazily populated trigonometric tables shared by all layers."""

    def __init__(self, config, context, *, chunk=256, byte_limit=1 << 24):
        check(isinstance(config, RotaryConfig), "expected rotary configuration")
        self.config = config
        self.context = integer(context, "context", 1, 1 << 31)
        budget = integer(byte_limit, "rotary table budget", 1)
        unit = config.width * 4
        check(budget >= unit, "rotary table cannot hold one position", ResourceLimit)
        self.chunk = min(integer(chunk, "rotary chunk", 1, 1 << 16), budget // unit, self.context)
        self.capacity = budget // (self.chunk * unit)
        self._frequencies = config.frequencies(context)
        self._chunks = OrderedDict()
        self.hits = self.misses = 0

    @property
    def resident_bytes(self):
        return sum(c.nbytes + s.nbytes for c, s in self._chunks.values())

    def clear(self):
        self._chunks.clear()

    def _table(self, block):
        cached = self._chunks.get(block)
        if cached is not None:
            self._chunks.move_to_end(block)
            self.hits += 1
            return cached
        self.misses += 1
        base = block * self.chunk
        end = min(base + self.chunk, self.context)
        phase = np.outer(np.arange(base, end, dtype=np.float64), self._frequencies)
        magnitude = self.config.magnitude
        cos = (np.cos(phase) * magnitude).astype(np.float32)
        sin = (np.sin(phase) * magnitude).astype(np.float32)
        if len(self._chunks) == self.capacity:
            self._chunks.popitem(last=False)
        self._chunks[block] = cos, sin
        return cos, sin

    def angles(self, positions):
        pos = np.asarray(positions)
        check(pos.ndim == 1 and pos.dtype.kind in "iu" and pos.size > 0,
              "rotary positions must be integers")
        check(np.all(pos >= 0) and np.all(pos < self.context), "rotary position outside context")
        pos = pos.astype(np.int64, copy=False)
        blocks, offsets = np.divmod(pos, self.chunk)
        shape = (len(pos), self.config.width // 2)
        c, s = np.empty(shape, np.float32), np.empty(shape, np.float32)
        order = np.argsort(blocks, kind="stable")
        starts = np.flatnonzero(np.diff(blocks[order])) + 1
        for ii in np.split(order, starts):
            cos, sin = self._table(int(blocks[ii[0]]))
            c[ii] = cos[offsets[ii]]
            s[ii] = sin[offsets[ii]]
        return c[:, None, :], s[:, None, :]

    def _apply(self, x, cos, sin, offset, interleaved):
        check(isinstance(x, np.ndarray) and x.ndim == 3, "expected [tokens, heads, width]")
        array(x, (len(cos), x.shape[1], x.shape[2]), "rotary operand")
        width = self.config.width
        offset = integer(offset, "rotary offset", 0, x.shape[2] - width)
        source = x[:, :, offset:offset + width]
        if interleaved:
            a, b = source[..., 0::2], source[..., 1::2]
        else:
            a, b = np.split(source, 2, axis=-1)
        with np.errstate(over="ignore", invalid="ignore"):
            result = x.astype(np.float32, copy=True)
            part = result[:, :, offset:offset + width]
            if interleaved:
                part[..., 0::2] = a * cos - b * sin
                part[..., 1::2] = b * cos + a * sin
            else:
                half = width // 2
                part[..., :half] = a * cos - b * sin
                part[..., half:] = b * cos + a * sin
        check(np.isfinite(result).all(), "rotary overflow", NumericalError)
        return result

    def apply(self, x, positions, *, offset=0):
        c, s = self.angles(positions)
        return self._apply(x, c, s, offset, self.config.interleaved)

    def pair(self, query, key, positions, *, query_offset=0, key_offset=0):
        c, s = self.angles(positions)
        q = self._apply(query, c, s, query_offset, self.config.interleaved)
        k = self._apply(key, c, s, key_offset, self.config.interleaved)
        return q, k
