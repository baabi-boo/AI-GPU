# SPDX-License-Identifier: Apache-2.0
"""Immutable FP32 low-rank updates for the local decoder's weight inventory."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import hashlib
import json
import math
import struct
from types import MappingProxyType

import numpy as np

from ..config import ModelConfig
from ..errors import (InvalidModel, NumericalError, ResourceLimit, boolean, check,
                      identifier, integer, number)
from ..inventory import Inventory


@dataclass(frozen=True, slots=True)
class AdapterLimits:
    """Per-adapter capacity and per-operation buffer budgets."""

    max_rank: int = 512
    max_modules: int = 16384
    max_bytes: int = 512 << 20
    read_bytes: int = 8 << 20
    max_mix: int = 8
    workspace: int = 16 << 20

    def __post_init__(self):
        for name, hi in (("max_rank", 1 << 16), ("max_modules", 1 << 20),
                         ("max_mix", 1024), ("read_bytes", 1 << 40),
                         ("max_bytes", 1 << 40), ("workspace", 1 << 40)):
            value = integer(getattr(self, name), name, 1, hi)
            object.__setattr__(self, name, value)

    def validate(self, *, modules, rank, nbytes):
        check(modules <= self.max_modules, f"adapter has {modules} targets", ResourceLimit)
        check(rank <= self.max_rank, f"adapter rank {rank} exceeds capacity", ResourceLimit)
        check(nbytes <= self.max_bytes, f"adapter needs {nbytes} bytes", ResourceLimit)


def target(inventory, module):
    identifier(module, "adapter target")
    spec = inventory[module + ".weight"]
    check(len(spec.shape) == 2, f"cannot adapt a vector: {module}", InvalidModel)
    return spec


def _freeze(value, name):
    check(isinstance(value, np.ndarray) and value.ndim == 2 and min(value.shape) > 0,
          f"{name} must be a nonempty matrix", InvalidModel)
    check(value.dtype.kind == "f" and value.dtype.itemsize in (2, 4, 8),
          f"unsupported {name} data type", InvalidModel)
    with np.errstate(over="ignore", invalid="ignore"):
        result = np.asarray(value, dtype="<f4", order="C")
    check(np.isfinite(result).all(), f"nonfinite FP32 {name}", NumericalError)
    return result.tobytes()


@dataclass(frozen=True, eq=False, slots=True, init=False)
class Factors:
    """Delta W = (alpha / divisor) * B @ A in output-major storage."""

    _a: bytes = field(repr=False)
    _b: bytes = field(repr=False)
    shape: tuple[int, int]
    rank: int
    alpha: float
    rank_stabilized: bool

    def __init__(self, a, b, alpha, rank_stabilized=False):
        object.__setattr__(self, "_a", _freeze(a, "input factor"))
        object.__setattr__(self, "_b", _freeze(b, "output factor"))
        check(a.shape[0] == b.shape[1], "factor ranks disagree", InvalidModel)
        object.__setattr__(self, "shape", (b.shape[0], a.shape[1]))
        object.__setattr__(self, "rank", a.shape[0])
        object.__setattr__(self, "alpha", number(alpha, "LoRA alpha", 0., 1e12))
        object.__setattr__(self, "rank_stabilized", boolean(rank_stabilized, "rank-stabilized scaling"))
        check(not self.alpha or np.float32(self.scale) > 0, "LoRA scale underflow", InvalidModel)

    # A NumPy view's dtype and shape can change even with writes disabled.
    # Create a fresh descriptor over immutable bytes for every borrower.
    @property
    def a(self):
        return np.frombuffer(self._a, dtype="<f4").reshape(self.rank, self.shape[1])

    @property
    def b(self):
        return np.frombuffer(self._b, dtype="<f4").reshape(self.shape[0], self.rank)

    @property
    def scale(self):
        divisor = math.sqrt(self.rank) if self.rank_stabilized else self.rank
        return self.alpha / divisor

    @property
    def nbytes(self):
        return len(self._a) + len(self._b)

    def update_hash(self, digest):
        digest.update(struct.pack("<QQQd?", self.rank, *self.shape, self.alpha, self.rank_stabilized))
        digest.update(self._a)
        digest.update(self._b)


def _field(digest, value):
    data = value.encode("utf-8")
    digest.update(struct.pack("<Q", len(data)))
    digest.update(data)


@dataclass(frozen=True, eq=False, slots=True, init=False)
class Adapter:
    """A complete, validated update. Names omit the final .weight suffix."""

    config: ModelConfig
    factors: Mapping[str, Factors] = field(repr=False)
    base_model: str | None
    fingerprint: str
    nbytes: int
    rank: int
    parameters: int

    def __init__(self, config, factors, *, base_model=None, limits=AdapterLimits()):
        check(isinstance(config, ModelConfig), "expected a decoder configuration", InvalidModel)
        check(isinstance(limits, AdapterLimits), "expected adapter limits")
        check(isinstance(factors, Mapping) and len(factors), "missing adapter factors", InvalidModel)
        limits.validate(modules=len(factors), rank=0, nbytes=0)
        if base_model is not None:
            identifier(base_model, "base model", 2048)
        inventory = Inventory(config)
        snapshot = {}
        nbytes = rank = 0
        for module, pair in factors.items():
            spec = target(inventory, module)
            check(isinstance(pair, Factors), f"missing factors at {module}", InvalidModel)
            check(pair.shape == spec.shape, f"incompatible adapter shape at {module}", InvalidModel)
            check(module not in snapshot, f"duplicate adapter target {module}", InvalidModel)
            snapshot[module] = pair
            nbytes += pair.nbytes
            rank = max(rank, pair.rank)
            limits.validate(modules=len(snapshot), rank=rank, nbytes=nbytes)
        digest = hashlib.sha256(b"aigpu.lora.v1")
        _field(digest, json.dumps(config.as_record(), allow_nan=False, sort_keys=True, separators=(",", ":")))
        _field(digest, base_model or "")
        for name in sorted(snapshot):
            _field(digest, name)
            snapshot[name].update_hash(digest)
        object.__setattr__(self, "config", config)
        object.__setattr__(self, "factors", MappingProxyType(snapshot))
        object.__setattr__(self, "base_model", base_model)
        object.__setattr__(self, "fingerprint", digest.hexdigest())
        object.__setattr__(self, "nbytes", nbytes)
        object.__setattr__(self, "rank", rank)
        object.__setattr__(self, "parameters", nbytes // 4)

    def __len__(self):
        return len(self.factors)

    def __iter__(self):
        return iter(self.factors)

    def __getitem__(self, module):
        return self.factors[module]

    def verify(self, config, *, base_model=None, limits=AdapterLimits()):
        check(self.config == config, "adapter and decoder configurations differ", InvalidModel)
        if base_model is not None:
            check(self.base_model == base_model, "adapter base model mismatch", InvalidModel)
        limits.validate(modules=len(self), rank=self.rank, nbytes=self.nbytes)

    def describe(self, *, detailed=False):
        result = dict(base_model=self.base_model, fingerprint=self.fingerprint, rank=self.rank,
                      parameters=self.parameters, bytes=self.nbytes, modules=len(self))
        if detailed:
            result["targets"] = [
                dict(name=module, shape=pair.shape, rank=pair.rank, alpha=pair.alpha,
                     rank_stabilized=pair.rank_stabilized, scale=pair.scale)
                for module, pair in sorted(self.factors.items())
            ]
        return result


@dataclass(frozen=True, slots=True)
class Update:
    factors: Factors
    coefficient: float

    @property
    def scale(self):
        return np.float32(self.coefficient * self.factors.scale)


class Blend:
    """A fixed ordered, weighted sum of adapters for one decoder configuration."""

    __slots__ = ("_terms", "_updates", "_fingerprint", "_config", "_base_model")

    def __init__(self, terms, *, limits=AdapterLimits()):
        check(isinstance(limits, AdapterLimits), "expected adapter limits")
        digest = hashlib.sha256(b"aigpu.blend.v1")
        base_model = config = None
        updates = {}
        pairs = []
        for adapter, weight in terms:
            check(len(pairs) < limits.max_mix, "too many adapters in mixture", ResourceLimit)
            check(isinstance(adapter, Adapter), "expected an adapter")
            if config is None:
                config = adapter.config
            adapter.verify(config, limits=limits)
            if adapter.base_model is not None:
                check(base_model in (None, adapter.base_model), "mixture base models differ", InvalidModel)
                base_model = adapter.base_model
            weight = number(weight, "adapter coefficient", -1e6, 1e6)
            check(weight != 0, "zero adapter coefficient")
            digest.update(bytes.fromhex(adapter.fingerprint))
            digest.update(struct.pack("<d", weight))
            pairs.append((adapter, weight))
            for module, factors in adapter.factors.items():
                update = Update(factors, weight)
                check(not factors.alpha or update.scale != 0, "weighted scale underflow")
                updates.setdefault(module, []).append(update)
        check(pairs, "empty adapter blend")
        self._terms = tuple(pairs)
        self._updates = MappingProxyType({name: tuple(v) for name, v in updates.items()})
        self._config = config
        self._base_model = base_model
        self._fingerprint = digest.hexdigest()

    @property
    def config(self):
        return self._config

    @property
    def base_model(self):
        return self._base_model

    @property
    def fingerprint(self):
        return self._fingerprint

    @property
    def terms(self):
        return self._terms

    @property
    def modules(self):
        return self._updates.keys()

    def updates(self, module):
        return self._updates.get(module, ())

    @classmethod
    def single(cls, adapter, *, coefficient=1., limits=AdapterLimits()):
        return cls(((adapter, coefficient),), limits=limits)
