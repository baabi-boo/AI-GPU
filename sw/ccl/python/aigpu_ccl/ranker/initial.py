# SPDX-License-Identifier: Apache-2.0
"""Deterministic owner-only initialization of a tied recommendation table."""

from __future__ import annotations

import struct

import numpy as np

from ..sparse import Observation
from ..sparse.layout import LIMIT
from ..training import arithmetic
from ..training.rules import real
from .._util import integer


def _masters(table, rank, padding, seed, radius):
    """Fill one owner's interval from fixed coordinates in a global PCG64 stream."""
    start, end = table.interval(rank)
    if start == end:
        return {}
    generator = np.random.PCG64(seed)
    generator.advance(start * table.width)
    count = (end - start) * table.width
    values = np.empty(count, dtype="<f4")
    # Odd multiples of 2^-24 put bin centers strictly inside
    # (-1, 1), avoiding an exactly zero master coordinate.
    for first in range(0, count, 65536):
        block = values[first:first + 65536]
        bits = generator.random_raw(block.size)
        bits >>= 40
        centered = bits.astype("f8")
        centered *= 2.0 ** -23
        centered -= 1 - 2.0 ** -24
        centered *= radius
        with np.errstate(under="ignore"):
            block[:] = centered
    rows = values.reshape(end - start, table.width)
    if padding is not None and start <= padding < end:
        rows[padding - start] = 0
    return {table.name: rows}


def initialize(trainer, tx, lease, seed, radius):
    seed = integer(seed, "initialization seed", LIMIT)
    radius = real(radius, "initialization radius", positive=True)
    tx.agree(b"RSET", trainer.identity, struct.pack("<Qd", seed, radius))
    optimizer = trainer.optimizer
    storage = optimizer._admit(tx, lease)
    # Raw stream and FP64 conversion tile. The FP32 master buffer
    # itself is one of the optimizer working arrays.
    tx.budget.admit(storage.working + min(storage.rows * storage.width, 65536) * 16)
    layout = optimizer.layout
    masters = _masters(optimizer.table, tx.rank, layout.padding, seed, radius)
    fields = layout.initialize(tx.rank, masters)
    model = arithmetic.weights(layout, fields, tx.group.session._api.path)
    # Quantization can zero the entire table. Both operands of
    # every tied dot product would then have a zero pullback.
    nonzero = False
    if model:
        raw = model[optimizer.table.name]
        mask = (1 << (8 * raw.itemsize - 1)) - 1
        nonzero = bool(np.any(np.bitwise_and(raw, mask)))
    flags = tx._gather("signal", bytes((nonzero,)))
    if any(flag not in (b"\0", b"\1") for flag in flags):
        raise ValueError("invalid initialization activity vote")
    if b"\1" not in flags:
        raise ValueError("all initialized weights round to zero at the requested precision")
    return optimizer._publish(tx, lease, fields, model, Observation("initialized", 0, 0))
