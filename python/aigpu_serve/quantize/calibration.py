# SPDX-License-Identifier: Apache-2.0
"""Measure projection inputs during teacher-forced local inference."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import json
from types import MappingProxyType

import numpy as np

from ..errors import (InvalidModel, InvalidRequest, ResourceLimit, check, integer, state,
                      tokens)
from ..model import Decoder, ModelOptions
from ..parameters import SafeWeights, Storage


def _hash_object(digest, value):
    data = json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True,
                      allow_nan=False).encode("ascii")
    digest.update(len(data).to_bytes(8, "little"))
    digest.update(data)


def fingerprint(weights):
    """Bind a profile to model semantics and exact tensor payloads, across resharding."""
    check(isinstance(weights, SafeWeights) and not weights.closed, "expected open checkpoint")
    check(weights.packing is None and weights.scaling is None,
          "activation calibration requires a dense checkpoint", InvalidModel)
    digest = hashlib.sha256(b"aigpu-serve-dense-input-v1\0")
    _hash_object(digest, asdict(weights.config))
    for name in sorted(weights.encoded_names):
        spec = weights.encoded_info(name)
        _hash_object(digest, [name, spec.dtype, spec.shape])
        for part in weights.encoded_chunks(name):
            digest.update(part)
    return digest.hexdigest()


@dataclass(frozen=True, slots=True, init=False)
class Moments:
    rows: int
    _squared: bytes = field(repr=False)
    _peak: bytes = field(repr=False)

    def __init__(self, rows, squared, peak):
        object.__setattr__(self, "rows", integer(rows, "projection rows"))
        for name, value in (("squared", squared), ("peak", peak)):
            check(isinstance(value, np.ndarray) and value.ndim == 1 and value.size > 0
                  and value.dtype == np.float64 and np.all(np.isfinite(value)) and np.all(value >= 0),
                  f"invalid activation {name}")
            object.__setattr__(self, "_" + name, value.astype("<f8", copy=False).tobytes())
        check(len(self.squared) == len(self.peak), "mismatched activation channels")
        check(np.max(self.peak) <= np.finfo(np.float32).max and
              np.array_equal(self.peak.astype(np.float32).astype(np.float64), self.peak),
              "impossible FP32 activation")
        peak2 = self.peak ** 2
        check(np.all(self.squared >= peak2) and
              np.all(self.squared <= peak2 * self.rows * (1. + 1.e-7)),
              "inconsistent activation moments")

    @property
    def squared(self):
        # A read-only array still permits shape and dtype edits. Give each
        # reader its own view descriptor over immutable storage.
        return np.frombuffer(self._squared, dtype="<f8")

    @property
    def peak(self):
        return np.frombuffer(self._peak, dtype="<f8")

    @property
    def width(self):
        return len(self._squared) // 8

    @property
    def seen(self):
        return bool(self.rows and np.any(self.squared))

    def energy(self):
        check(self.seen, "projection lacks nonzero observations")
        return self.squared / self.rows

    def combine(self, other):
        check(isinstance(other, Moments) and self.width == other.width, "incompatible activation widths")
        return Moments(self.rows + other.rows, self.squared + other.squared,
                       np.maximum(self.peak, other.peak))

    def describe(self):
        return {
            "rows": self.rows, "channels": self.width, "seen": self.seen,
            "active_channels": int(np.count_nonzero(self.peak)),
            "maximum": float(self.peak.max()),
            "root_mean_square": float(np.sqrt(self.squared.mean() / self.rows)) if self.rows else 0.,
        }


def _digest(value):
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


@dataclass(frozen=True, slots=True)
class Sample:
    """One nonempty ordered set of token sequences. The sequences are not retained."""

    digest: str
    documents: int
    tokens: int

    def __post_init__(self):
        check(_digest(self.digest), "invalid calibration sample digest")
        object.__setattr__(self, "documents", integer(self.documents, "sample documents", 1))
        object.__setattr__(self, "tokens", integer(self.tokens, "sample tokens", self.documents))


@dataclass(frozen=True, slots=True)
class Calibration:
    model: str
    execution: str
    samples: tuple[Sample, ...]
    observations: tuple[tuple[str, Moments], ...]

    def __post_init__(self):
        check(_digest(self.model) and _digest(self.execution), "invalid calibration identity")
        check(isinstance(self.samples, tuple) and self.samples and all(isinstance(s, Sample) for s in self.samples),
              "missing calibration samples")
        check(isinstance(self.observations, tuple) and self.observations, "no observed projections")
        names = set()
        tokens_seen = self.tokens
        for pair in self.observations:
            check(type(pair) is tuple and len(pair) == 2, "expected an immutable observation pair")
            key, moments = pair
            check(isinstance(key, str) and key.endswith(".weight") and key not in names
                  and isinstance(moments, Moments) and moments.rows <= tokens_seen,
                  "invalid projection observation")
            names.add(key)

    @property
    def documents(self):
        return sum(s.documents for s in self.samples)

    @property
    def tokens(self):
        return sum(s.tokens for s in self.samples)

    @property
    def projections(self):
        return MappingProxyType(dict(self.observations))

    @property
    def bytes(self):
        return sum(item.width * 16 for _, item in self.observations)

    def describe(self, *, detail=False):
        result = {
            "model": self.model,
            "execution": self.execution,
            "documents": self.documents,
            "tokens": self.tokens,
            "samples": len(self.samples),
            "projections": len(self.observations),
            "observed": sum(item.seen for _, item in self.observations),
            "moment_bytes": self.bytes,
        }
        if detail:
            result["statistics"] = {key: item.describe() for key, item in self.observations}
        return result

    def merge(self, other):
        """Combine disjoint or repeated samples, counting each input occurrence."""
        check(isinstance(other, Calibration) and self.model == other.model and self.execution == other.execution,
              "calibration model or execution settings differ")
        values = other.projections
        check(self.projections.keys() == values.keys(), "calibration selection differs")
        return Calibration(self.model, self.execution, self.samples + other.samples,
                           tuple((key, item.combine(values[key])) for key, item in self.observations))

    def energies(self, source, layout, *, missing="error"):
        """Project the measurements onto a conversion plan after verifying input identity."""
        return self.values_for(source, layout.selected, missing=missing)

    def values_for(self, source, selections, *, missing="error"):
        """Resolve input energies before committing to a particular checkpoint layout."""
        check(missing in ("error", "uniform"), "invalid inactive projection policy")
        check(fingerprint(source) == self.model, "calibration checkpoint differs", InvalidModel)
        table = self.projections
        result = {}
        for selection in selections:
            key = selection.name
            check(key in table, f"calibration selection omits {key}")
            moments = table[key]
            check(moments.width == source.inventory[key].shape[1], f"calibration width differs for {key}")
            if moments.seen:
                result[key] = moments.energy()
            elif missing == "uniform":
                result[key] = np.ones(moments.width, dtype=np.float64)
            else:
                raise InvalidRequest(f"no nonzero activations observed for {key}")
        return result


@dataclass(frozen=True, slots=True)
class SamplingLimits:
    documents: int = 8192
    tokens: int = 1 << 20
    moment_bytes: int = 256 << 20
    cache_bytes: int = 1 << 30
    chunk: int = 128

    def __post_init__(self):
        for field in ("documents", "tokens", "moment_bytes", "cache_bytes", "chunk"):
            object.__setattr__(self, field, integer(getattr(self, field), field, 1))


class _Accumulator:
    def __init__(self, width):
        self.rows = 0
        self.squared = np.zeros(width, dtype=np.float64)
        self.peak = np.zeros(width, dtype=np.float64)

    def observe(self, inputs):
        if not len(inputs):
            return
        values = inputs.astype(np.float64)
        self.rows += len(values)
        np.maximum(self.peak, np.max(np.abs(values), axis=0), out=self.peak)
        self.squared += np.sum(values * values, axis=0, dtype=np.float64)

    def finish(self):
        return Moments(self.rows, self.squared, self.peak)


class _ObservedWeights(SafeWeights):
    """Capture the actual linear argument once per evaluation, before output tiling."""

    def prepare(self, names, byte_limit):
        self._watch = {}
        selected = {spec.name: spec.shape[1] for spec in self.inventory
                    if spec.quantizable and not spec.alias}
        if names is not None:
            check(isinstance(names, (tuple, list)) and names and
                  all(isinstance(k, str) and k in selected for k in names) and len(set(names)) == len(names),
                  "expected unique eligible weight names")
            selected = {k: selected[k] for k in sorted(names)}
        check(sum(selected.values()) * 16 <= byte_limit, "activation moment budget exceeded", ResourceLimit)
        for name, width in selected.items():
            self._watch[name] = _Accumulator(width)

    def linear(self, prefix, x, *, start=0, stop=None):
        key = prefix + ".weight"
        value = super().linear(prefix, x, start=start, stop=stop)
        observer = self._watch.get(key)
        if observer is not None:
            state(start == 0 and value.shape[1] == self.inventory[key].shape[0],
                  "calibration requires one complete projection call")
            observer.observe(x)
        return value

    def snapshot(self):
        return tuple((key, item.finish()) for key, item in sorted(self._watch.items()))


def calibrate(source, documents, *, names=None, storage=Storage(), options=ModelOptions(), limits=SamplingLimits()):
    """Replay bounded token sequences with a fresh KV cache per document."""
    check(isinstance(storage, Storage) and storage.strict, "expected strict checkpoint storage")
    check(isinstance(limits, SamplingLimits), "invalid calibration limits")
    check(isinstance(options, ModelOptions) and not options.latent_cache,
          "calibration requires explicit key and value projections")
    check(not isinstance(documents, (str, bytes, dict)), "expected an iterable of token sequences")
    try:
        iterator = iter(documents)
    except TypeError as exc:
        raise InvalidRequest("expected an iterable of token sequences") from exc
    with _ObservedWeights.open(source, storage=storage) as weights:
        weights.prepare(names, limits.moment_bytes)
        identity = fingerprint(weights)
        execution = hashlib.sha256(b"aigpu-serve-activation-profile-v1\0")
        _hash_object(execution, [asdict(options), storage.chunk_bytes, storage.output_bytes, limits.chunk, np.__version__])
        digest = hashlib.sha256(b"aigpu-serve-documents-v1\0")
        count = length = 0
        with Decoder(weights, options=options) as model:
            for document in iterator:
                check(count < limits.documents, "too many calibration documents", ResourceLimit)
                seq = tokens(document, model.vocab, limit=min(model.context, limits.tokens - length))
                count += 1
                length += len(seq)
                _hash_object(digest, seq)
                processed = 0
                for piece in model.chunks(seq, chunk=limits.chunk, byte_limit=limits.cache_bytes):
                    processed += len(piece.ids)
                state(processed == len(seq), "incomplete calibration sequence")
            check(count > 0, "no calibration documents")
            sample = Sample(digest.hexdigest(), count, length)
            return Calibration(identity, execution.hexdigest(), (sample,), weights.snapshot())
