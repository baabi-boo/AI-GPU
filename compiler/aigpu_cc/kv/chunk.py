# SPDX-License-Identifier: Apache-2.0
"""Runtime feature buffers and explicit active and accepted prefix controls."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

import numpy as np

from ..ir import InvalidIR, Tensor, TensorType
from ..ir.tensor import storage_dtype
from ..ir.types import integer
from ..training.state import bind
from .config import Spec, counts
from .state import _finite, counter, identity


def _storage(tensor):
    spec = tensor.type
    words = np.frombuffer(tensor.data, dtype=storage_dtype(spec.dtype))
    return words.reshape(spec.physical_shape).transpose(spec.storage_order)


def _prefix(spec, rows):
    return TensorType((spec.shape[1], rows, spec.shape[3]), spec.dtype, spec.layout)


@dataclass(frozen=True, slots=True, init=False)
class Chunk:
    """All active queries are scored. Only the accepted prefix enters the next KV snapshot."""

    spec: Spec = field(repr=False)
    features: Mapping[str, Tensor] = field(repr=False)
    active: tuple[int, ...]
    accept: tuple[int, ...]
    digest: str

    def __init__(self, spec, features, *, active=None, accept=None):
        if type(spec) is not Spec:
            raise InvalidIR("expected streaming attention geometry")
        values = bind(features, spec.features, "stream features")
        n = (spec.chunk,)*spec.batch if active is None else counts(active, spec.batch, spec.chunk, "active")
        accepted = n if accept is None else counts(accept, spec.batch, spec.chunk, "accepted")
        if any(a > length for a, length in zip(accepted, n, strict=True)):
            raise InvalidIR("cannot accept more tokens than were scored")
        for key, value in values.items():
            _finite(key, value)
        object.__setattr__(self, "spec", spec)
        object.__setattr__(self, "features", MappingProxyType(values))
        object.__setattr__(self, "active", n)
        object.__setattr__(self, "accept", accepted)
        object.__setattr__(self, "digest", identity(self.describe()))

    @classmethod
    def pack(cls, spec, lanes, *, accept=None):
        """Pad shorter [heads, tokens, features] requests. Use None for an idle lane."""
        if type(spec) is not Spec or type(lanes) not in (tuple, list) or len(lanes) != spec.batch:
            raise InvalidIR("supply one feature set per physical lane")
        lengths = []
        values = []
        signatures = spec.features
        for lane in lanes:
            if lane is None:
                values.append(None)
                lengths.append(0)
                continue
            if (not isinstance(lane, Mapping) or type(lane.get("query")) is not Tensor
                    or lane["query"].type.rank != 3):
                raise InvalidIR("expected a rank-three query per active lane")
            count = integer(lane["query"].type.shape[1], "lane length", 1, spec.chunk)
            specs = {name: _prefix(t, count) for name, t in signatures.items()}
            values.append(bind(lane, specs, "lane"))
            lengths.append(count)
        features = {}
        for key, t in signatures.items():
            physical = np.zeros(t.physical_shape, dtype=storage_dtype(t.dtype))
            logical = physical.transpose(t.storage_order)
            for i, lane in enumerate(values):
                if lane is not None:
                    logical[i, :, :lengths[i]] = _storage(lane[key])
            features[key] = Tensor(t, physical.tobytes())
        return cls(spec, features, active=lengths, accept=accept)

    @property
    def inputs(self):
        return {**self.features, "active": counter(self.spec, self.active),
                "accept": counter(self.spec, self.accept)}

    def commit(self, lengths):
        """Prepare the same queries with different prefix decisions for another invocation."""
        return Chunk(self.spec, self.features, active=self.active, accept=lengths)

    def unpack(self, lane):
        i = integer(lane, "chunk lane", 0, self.spec.batch-1)
        length = self.active[i]
        if not length:
            return None
        record = {}
        for name, tensor in self.features.items():
            t = _prefix(tensor.type, length)
            data = _storage(tensor)[i, :, :length]
            record[name] = Tensor(t, data.transpose(t.storage_order).tobytes())
        return record

    def describe(self):
        return {"spec_sha256": self.spec.digest, "active": self.active, "accepted": self.accept,
                "features": {k: v.digest() for k, v in self.features.items()}}
