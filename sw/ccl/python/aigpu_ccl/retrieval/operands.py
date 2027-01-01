# SPDX-License-Identifier: Apache-2.0
"""Keep the original query and table encodings through the owner boundary."""

from __future__ import annotations

import numpy as np

from .. import owner
from ..conversions import decode
from ..embedding.inputs import numeric
from ..replicated.buckets import scalar_dtype


def encoding(policy, table):
    """Resolve both input formats before a transfer, even on a rank with no cells."""
    if policy is None:
        return owner.Encoding()
    if not policy.compact:
        return owner.Encoding(queries=policy.queries)
    kind = owner.Encoding.from_dtypes(np.float32, scalar_dtype(table.scalar))
    return owner.Encoding(policy.queries, kind.table)


# Positive bit patterns at and above these thresholds denote nonfinite
# values. The same ranges with bit 15 or 7 set cover negative values.
# E4M3FN keeps exponent 15, mantissae 0 through 6 finite.
_LIMITS = {
    "f16": 0x7c00,
    "bf16": 0x7f80,
    "e4m3fn": 0x7f,
    "e5m2": 0x7c,
}


def queries(values, shape, formats, name="queries"):
    """Check a whole matrix in its original storage without a mask or decoded copy."""
    if formats.queries == "f32":
        return numeric(values, shape, name)
    formats.check_queries(values, shape)
    if not values.size or formats.queries == "i8":
        return values
    limit = _LIMITS[formats.queries]
    # Signed order puts all positive representations above every
    # negative one. Unsigned order puts the negative NaNs last.
    # The two maxima cover the two tails, including signaling NaNs,
    # without interpreting a floating-point payload on the CPU.
    width = formats.query_bytes
    signed = np.int16 if width == 2 else np.int8
    unsigned = np.uint16 if width == 2 else np.uint8
    sign = 1 << (width * 8 - 1)
    if int(values.view(signed).max()) >= limit or int(values.view(unsigned).max()) >= sign + limit:
        raise ValueError(f"{name} contains a nonfinite element")
    return values


def floats(values, tx):
    """Exact widening for the verification path and sampled softmax pullback."""
    if values.dtype == np.float32:
        return values
    return decode(values, library=tx.group.session._api.path)
