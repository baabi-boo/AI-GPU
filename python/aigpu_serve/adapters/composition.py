# SPDX-License-Identifier: Apache-2.0
"""Tiled weight overlay and low-rank composition without a dense model copy."""

from __future__ import annotations

from dataclasses import dataclass, replace
import math

import numpy as np

from ..errors import (InvalidModel, NumericalError, ResourceLimit, check, integer,
                      number)
from ..inventory import EMBEDDINGS, HEAD
from ..parameters import ParameterSource, Storage
from .factors import Adapter, AdapterLimits, Blend, Factors


def _check_blend(blend, limits):
    check(isinstance(blend, Blend), "expected a blend")
    check(isinstance(limits, AdapterLimits), "expected adapter limits")
    check(len(blend.terms) <= limits.max_mix, "mixture too large", ResourceLimit)
    for adapter, _ in blend.terms:
        adapter.verify(blend.config, limits=limits)


def _tile_delta(value, start, updates, workspace):
    """Add deltas to a private slice. Bound the temporary product independently."""
    height, width = value.shape
    columns = min(workspace // 4, width)
    check(columns > 0, "no room for an adapter product", ResourceLimit)
    rows = max(1, workspace // (4 * columns))
    with np.errstate(over="ignore", invalid="ignore"):
        for update in updates:
            factors = update.factors
            if update.scale == 0:
                continue
            a, b = factors.a, factors.b
            for row in range(0, height, rows):
                n = min(height - row, rows)
                left = b[start + row:start + row + n]
                for column in range(0, width, columns):
                    right = a[:, column:column + columns]
                    delta = left @ right
                    delta *= update.scale
                    value[row:row + n, column:column + columns] += delta
                    del delta
    check(np.isfinite(value).all(), "overflow applying adapter weights", NumericalError)


class OverlayWeights(ParameterSource):
    """A read-through view of a private, lazily merged checkpoint.

    The caller owns the source. The view has an independent decoded tile cache.
    Either side can be evicted. Closing the source invalidates the view.
    """

    def __init__(self, source, blend, *, storage=None, limits=AdapterLimits()):
        check(isinstance(source, ParameterSource) and not source.closed, "expected open base weights")
        _check_blend(blend, limits)
        config = source.config
        check(config == blend.config, "wrong base for adapter blend", InvalidModel)
        # PEFT's logical embedding and language head are independent even
        # when the unadapted model reuses the same checkpoint rows.
        if config.tied and any(key.removesuffix(".weight") in blend.modules for key in (HEAD, EMBEDDINGS)):
            config = replace(config, tied=False)
        if storage is None:
            storage = replace(source.storage, cache_bytes=0)
        check(isinstance(storage, Storage), "expected overlay storage budgets")
        super().__init__(config, storage)
        self.source = source
        self.blend = blend
        self.workspace = limits.workspace
        self.adapted_tiles = 0
        self.adapted_elements = 0

    @property
    def closed(self):
        return self.source.closed or super().closed

    def _ensure(self):
        super()._ensure()
        self.source._ensure()

    def _load(self, spec, start, stop):
        if len(spec.shape) == 1:
            return self.source.get(spec.name)[start:stop]
        # Source and overlay tile budgets can differ. Fill a single overlay
        # tile without retaining intermediate base tiles or modifying aliases.
        result = np.empty((stop - start, spec.shape[1]), dtype=np.float32)
        for offset, tile in self.source.tiles(spec.name, start, stop):
            out = offset - start
            result[out:out + len(tile)] = tile
        updates = self.blend.updates(spec.name.removesuffix(".weight"))
        if updates:
            _tile_delta(result, start, updates, self.workspace)
            self.adapted_tiles += 1
            self.adapted_elements += result.size
        return result


@dataclass(frozen=True, slots=True)
class Approximation:
    """Error of the retained singular subspace before the final FP32 cast."""

    module: str
    source_rank: int
    rank: int
    energy: float
    discarded: float
    largest_discarded: float

    @property
    def relative_error(self):
        return math.sqrt(self.discarded / self.energy) if self.energy else 0.


@dataclass(frozen=True, slots=True)
class Compression:
    adapter: Adapter
    estimates: tuple[Approximation, ...]

    @property
    def relative_error(self):
        total = math.fsum(record.energy for record in self.estimates)
        lost = math.fsum(record.discarded for record in self.estimates)
        return math.sqrt(lost / total) if total else 0.


def _sizes(updates):
    rows, cols = updates[0].factors.shape
    rank = sum(item.factors.rank for item in updates)
    return rows, cols, rank


def _stack(updates, dtype):
    rows, cols, rank = _sizes(updates)
    a = np.empty((rank, cols), dtype=dtype)
    b = np.empty((rows, rank), dtype=dtype)
    cursor = 0
    with np.errstate(over="ignore", invalid="ignore", under="ignore"):
        for item in updates:
            end = cursor + item.factors.rank
            a[cursor:end] = item.factors.a
            original = item.factors.b
            scaled = b[:, cursor:end]
            scaled[:] = original
            scaled *= item.scale
            if item.scale != 0:
                check(np.count_nonzero(scaled) == np.count_nonzero(original),
                      "underflow while stacking adapter factors", NumericalError)
            cursor = end
    check(np.isfinite(b).all(), "nonfinite stacked adapter", NumericalError)
    return a, b


def concatenate(blend, *, limits=AdapterLimits()):
    """Encode a weighted sum as one higher rank adapter, without pruning."""
    _check_blend(blend, limits)
    nbytes = 0
    for module in blend.modules:
        rows, cols, rank = _sizes(blend.updates(module))
        nbytes += 4 * rank * (rows + cols)
        limits.validate(modules=len(blend.modules), rank=rank, nbytes=nbytes)
    pairs = {}
    for module in blend.modules:
        a, b = _stack(blend.updates(module), np.float32)
        pairs[module] = Factors(a, b, a.shape[0])
    return Adapter(blend.config, pairs, base_model=blend.base_model, limits=limits)


def _reduce(module, updates, rank, workspace):
    rows, cols, size = _sizes(updates)
    # Bound the explicit FP64 input, thin orthogonal bases, triangular
    # factors, core, singular vectors and output. LAPACK uses extra work
    # memory, so this does not bound allocator overhead or process RSS.
    left, right = min(rows, size), min(cols, size)
    needed = 8 * (size * (rows + cols + left + right) + rows * left + cols * right
                  + 4 * left * right + min(left, right) + rank * (rows + cols))
    check(needed <= workspace, f"factor reduction needs {needed} bytes at {module}", ResourceLimit)
    a, b = _stack(updates, np.float64)
    try:
        qb, rb = np.linalg.qr(b, mode="reduced")
        qa, ra = np.linalg.qr(a.T, mode="reduced")
        # B A = Q_b (R_b R_a^T) Q_a^T. The SVD runs only on the core.
        u, sigma, vt = np.linalg.svd(rb @ ra.T, full_matrices=False)
    except np.linalg.LinAlgError as exc:
        raise NumericalError(f"cannot reduce factors for {module}") from exc
    check(np.isfinite(sigma).all(), "nonfinite singular values", NumericalError)
    root = np.sqrt(sigma[:rank])
    result_b = qb @ u[:, :rank]
    result_b *= root[None, :]
    result_a = vt[:rank] @ qa.T
    result_a *= root[:, None]
    estimate = Approximation(module, size, rank, float(sigma @ sigma),
                             float(sigma[rank:] @ sigma[rank:]),
                             float(sigma[rank]) if len(sigma) > rank else 0.)
    del a, b, qa, qb, ra, rb, u, vt, root, sigma
    return Factors(result_a, result_b, rank), estimate


def compress(blend, rank, *, max_relative_error=None, limits=AdapterLimits()):
    """Return a best rank-k approximation per module under a Frobenius error cap.

    The limit is per target so a large accurate layer cannot hide an
    unacceptable distortion of a small layer. The estimates concern the
    factor product, independently of the weights and activation distribution.
    """
    _check_blend(blend, limits)
    rank = integer(rank, "compression rank", 1, limits.max_rank)
    if max_relative_error is not None:
        max_relative_error = number(max_relative_error, "relative error", 0., 1.)
    targets = {}
    nbytes = 0
    for module in sorted(blend.modules):
        rows, cols, size = _sizes(blend.updates(module))
        targets[module] = r = min(rank, rows, cols, size)
        nbytes += 4 * r * (rows + cols)
        limits.validate(modules=len(blend.modules), rank=r, nbytes=nbytes)
    factors = {}
    estimates = []
    for module, r in targets.items():
        pair, report = _reduce(module, blend.updates(module), r, limits.workspace)
        if max_relative_error is not None:
            check(report.relative_error <= max_relative_error,
                  f"rank {r} exceeds allowed error at {module}", InvalidModel)
        factors[module] = pair
        estimates.append(report)
    result = Adapter(blend.config, factors, base_model=blend.base_model, limits=limits)
    return Compression(result, tuple(estimates))
