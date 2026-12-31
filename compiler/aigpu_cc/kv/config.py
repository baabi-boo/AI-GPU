# SPDX-License-Identifier: Apache-2.0
"""Typed geometry for one streaming attention layer and its positional encoding."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
import hashlib
import math

from ..ir import DType, InvalidIR, Layout, TensorType
from ..ir.codec import decode_json, encode_json
from ..ir.types import integer
from ..training.config import fp32


MAX_POSITION = 1 << 40
MAX_SPEC = 4 << 20
MAX_BATCH = 4096
MAX_FEATURES = 65536
MAX_ROWS = 1 << 20
MAX_ELEMENTS = 8 << 20
FORMAT = "aigpu.kv.v1"


def _record(cls, data):
    if type(data) is not dict or set(data) != {f.name for f in fields(cls)}:
        raise InvalidIR(f"expected a complete {cls.__name__} declaration")
    return data


def counts(vector, size, maximum, role):
    if type(vector) not in (list, tuple) or len(vector) != size:
        raise InvalidIR(f"{role}: expected exactly {size} lane values")
    return tuple(integer(v, role, 0, maximum) for v in vector)


@dataclass(frozen=True, slots=True)
class Rotary:
    """Angles at absolute token positions, with optional linear position interpolation."""

    width: int
    theta: float = 10000.
    stretch: float = 1.
    interleaved: bool = False

    def __post_init__(self):
        integer(self.width, "rotary features", 2, MAX_FEATURES)
        if self.width % 2:
            raise InvalidIR("rotary width must be even")
        if type(self.interleaved) is not bool:
            raise InvalidIR("interleaving choice must be boolean")
        for name in ("theta", "stretch"):
            value = getattr(self, name)
            if type(value) not in (int, float) or not 1 <= value <= 1.e12:
                raise InvalidIR(f"rotary {name} must be finite and in [1, 1e12]")
            object.__setattr__(self, name, float(value))

    def frequency(self, pair):
        index = integer(pair, "rotation pair", 0, self.width//2-1)
        return math.pow(self.theta, -2*index/self.width)/self.stretch


@dataclass(frozen=True, slots=True)
class Spec:
    """Fixed physical lane count and storage. Active lengths and accepted prefixes vary at runtime."""

    batch: int
    heads: int
    kv_heads: int
    width: int
    values: int
    chunk: int
    capacity: int
    dtype: DType = DType.FP32
    layout: Layout = Layout.ROW
    history: int | None = None
    scale: float | None = None
    rotary: Rotary | None = None
    slopes: tuple[float, ...] | None = None

    def __post_init__(self):
        integer(self.batch, "batch", 1, MAX_BATCH)
        integer(self.heads, "query heads", 1, MAX_FEATURES)
        integer(self.kv_heads, "KV heads", 1, self.heads)
        if self.heads % self.kv_heads:
            raise InvalidIR("query head count must be divisible by KV head count")
        for name in ("width", "values"):
            integer(getattr(self, name), name, 1, MAX_FEATURES)
        for name in ("chunk", "capacity"):
            integer(getattr(self, name), name, 1, MAX_ROWS)
        depth = self.capacity if self.history is None else self.history
        object.__setattr__(self, "history", integer(depth, "visible past tokens", 0, self.capacity))
        t = TensorType((1, 1), self.dtype, self.layout)
        if not t.dtype.floating:
            raise InvalidIR("streaming attention needs floating point features")
        object.__setattr__(self, "dtype", t.dtype)
        object.__setattr__(self, "layout", t.layout)
        scale = 1./math.sqrt(self.width) if self.scale is None else self.scale
        scale = fp32(scale, "attention scale", low=0.)
        if not scale:
            raise InvalidIR("attention scale must be positive")
        object.__setattr__(self, "scale", scale)
        if self.rotary is not None and (type(self.rotary) is not Rotary or self.rotary.width > self.width):
            raise InvalidIR("rotary configuration must fit the query and key widths")
        if self.slopes is not None:
            if type(self.slopes) not in (list, tuple) or len(self.slopes) != self.heads:
                raise InvalidIR("supply one nonnegative relative bias slope per query head")
            maximum = (2.-2.**-23)*2.**127/self.columns
            slopes = tuple(fp32(s, "relative slope", low=0., high=maximum) for s in self.slopes)
            if any(s*(self.columns-1) > (2.-2.**-23)*2.**127 for s in slopes):
                raise InvalidIR("relative position bias exceeds FP32 range")
            object.__setattr__(self, "slopes", slopes)
        for t in (*self.features.values(), *self.cache.values(), *self.angles.values(), self.context):
            if t.numel > MAX_ELEMENTS:
                raise InvalidIR("KV layer exceeds the static tensor limit")
        if self.batch*self.kv_heads*self.columns*max(self.width, self.values) > MAX_ELEMENTS:
            raise InvalidIR("combined key/value tensor exceeds the static element limit")
        if self.mask.numel > MAX_ELEMENTS:
            raise InvalidIR("explicit stream mask exceeds the static element limit")

    @property
    def columns(self):
        return self.capacity+self.chunk

    @property
    def group_size(self):
        return self.heads//self.kv_heads

    @property
    def features(self):
        def t(heads, channels):
            return TensorType((self.batch, heads, self.chunk, channels), self.dtype, self.layout)
        return {"query": t(self.heads, self.width), "key": t(self.kv_heads, self.width),
                "value": t(self.kv_heads, self.values)}

    @property
    def cache(self):
        def t(channels):
            return TensorType((self.batch, self.kv_heads, self.capacity, channels), self.dtype)
        return {"past_key": t(self.width), "past_value": t(self.values)}

    @property
    def counter(self):
        return TensorType((self.batch,), DType.I32)

    @property
    def context(self):
        return TensorType((self.batch, self.heads, self.chunk, self.values), self.dtype)

    @property
    def angles(self):
        if self.rotary is None:
            return {}
        t = TensorType((self.batch, 1, self.chunk, self.rotary.width//2), DType.FP32)
        return {"cosine": t, "sine": t}

    @property
    def mask(self):
        biased = self.slopes is not None
        shape = (self.batch, self.heads if biased else 1, self.chunk, self.columns)
        return TensorType(shape, DType.FP32 if biased else DType.BOOL)

    @property
    def inputs(self):
        return {**self.features, **self.cache, **self.angles,
                "valid": self.counter, "active": self.counter, "accept": self.counter}

    @property
    def outputs(self):
        return {"context": self.context, "next_key": self.cache["past_key"],
                "next_value": self.cache["past_value"], "next_valid": self.counter}

    @property
    def digest(self):
        return hashlib.sha256(self.dumps()).hexdigest()

    def describe(self):
        return {**asdict(self), "dtype": self.dtype.value, "layout": self.layout.value}

    def dumps(self, *, pretty=False):
        return encode_json({"format": FORMAT, "spec": self.describe()}, pretty=pretty)

    @classmethod
    def loads(cls, raw):
        data = decode_json(raw, limit=MAX_SPEC)
        if type(data) is not dict or set(data) != {"format", "spec"} or data["format"] != FORMAT:
            raise InvalidIR("invalid streaming attention document")
        args = dict(_record(cls, data["spec"]))
        if args["rotary"] is not None:
            args["rotary"] = Rotary(**_record(Rotary, args["rotary"]))
        return cls(**args)
