# SPDX-License-Identifier: Apache-2.0
"""Pack short output tiles without retaining a full word of logical rows."""

from __future__ import annotations

import numpy as np

from ..errors import state
from .encode import fields


class ColumnWords:
    """Maintain one partially filled output word per physical matrix row."""

    def __init__(self, rows, bits, interleaved):
        self.bits = bits
        self.interleaved = interleaved
        self.buffer = np.zeros(rows, dtype="<u4")
        self.used = 0

    def push(self, values):
        """Yield complete I32 columns. A 3-bit field can begin in the previous word."""
        state(values.ndim == 2 and values.shape[0] == len(self.buffer) and values.dtype == np.uint8,
              "inconsistent output fragment")
        for lane in values.T:
            next_bits = self.used + self.bits
            shift = self.used
            if self.interleaved:
                # AutoAWQ stores logical outputs 0,2,4,6 before 1,3,5,7.
                index = self.used // 4
                shift = (index // 2 + 4 * (index % 2)) * 4
            value = lane.astype("<u4")
            self.buffer |= value << np.uint32(shift)
            if next_bits >= 32:
                complete = self.buffer
                if next_bits == 32:
                    self.buffer = np.zeros_like(complete)
                else:
                    self.buffer = value >> np.uint32(32 - self.used)
                self.used = next_bits - 32
                yield complete.view("<i4")[:, None]
            else:
                self.used = next_bits

    def finish(self):
        if self.used:
            state(not self.interleaved, "incomplete AWQ block in checkpoint")
            yield self.buffer.view("<i4")[:, None]
            self.used = 0
            self.buffer = np.zeros_like(self.buffer)


class Fragments:
    """Emit successive column ranges for a single output-major projection."""

    def __init__(self, plan):
        self.plan = plan
        awq = plan.packing.method == "awq"
        self.weights = ColumnWords(plan.inputs, 4, True) if awq else None
        self.zeros = ColumnWords(plan.groups, plan.bits, awq)
        self.rows = 0

    def push(self, start, tile):
        state(self.rows == start, "nonconsecutive output tiles")
        self.rows += len(tile.codes)
        state(self.rows <= self.plan.outputs, "too many calibrated output rows")
        prefix = self.plan.prefix
        if self.weights is None:
            yield prefix + "qweight", fields(tile.codes, self.plan.bits).T.copy()
        else:
            for column in self.weights.push(tile.codes.T):
                yield prefix + "qweight", column
        for column in self.zeros.push(tile.zeros - tile.recipe.minimum_zero):
            yield prefix + "qzeros", column
        yield prefix + "scales", tile.scales
        if tile.group_index is not None:
            yield prefix + "g_idx", tile.group_index.astype("<i4", copy=False)

    def finish(self):
        state(self.rows == self.plan.outputs, "incomplete calibrated projection")
        if self.weights is not None:
            for column in self.weights.finish():
                yield self.plan.prefix + "qweight", column
        for column in self.zeros.finish():
            yield self.plan.prefix + "qzeros", column
