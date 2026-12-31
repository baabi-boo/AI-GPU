# SPDX-License-Identifier: Apache-2.0
"""Keep attention and next-token labels inside packed document boundaries."""

from __future__ import annotations

from dataclasses import dataclass
from functools import reduce
import math

import torch

from ..kernels.attention_layout import BlockMask, ScorePlane, Sequence
from ..kernels.execution import MAX_U32, check, dims, integer
from ..kernels.session import ResourceError


@dataclass(frozen=True, slots=True)
class Segment:
    length: int
    origin: int = 0

    def __post_init__(self):
        integer(self.length, "segment length")
        integer(self.origin, "position origin", 0)
        check(self.origin + self.length <= 1 << 32, "document position overflow")


@dataclass(frozen=True, slots=True, eq=False)
class Visibility:
    sequences: tuple[Sequence, ...]
    blocks: BlockMask | None
    mask: ScorePlane | None

    @property
    def nbytes(self):
        explicit = self.mask.tensor.nbytes if self.mask is not None else 0
        index = self.blocks.nbytes if self.blocks is not None else 0
        return 16 * len(self.sequences) + explicit + index

    def arguments(self):
        return dict(sequences=self.sequences, blocks=self.blocks, mask=self.mask)


def _segments(row):
    check(type(row) in (tuple, list), "each packed row must list its document segments")
    return tuple(item if isinstance(item, Segment) else Segment(item) for item in row)


@dataclass(frozen=True, slots=True)
class Documents:
    """Contiguous documents followed by right padding in each batch row.

    Document order is row-major. Origin affects rotary lookup only.
    Attention uses physical distances, which equal local distances
    inside each document. A completely padded row has an empty tuple.
    """

    rows: tuple[tuple[Segment, ...], ...]
    time: int | None = None

    def __post_init__(self):
        check(type(self.rows) in (tuple, list) and self.rows, "expected at least one batch row")
        object.__setattr__(self, "rows", tuple(_segments(row) for row in self.rows))
        longest = max(self.lengths)
        if self.time is None:
            object.__setattr__(self, "time", longest)
        integer(self.time, "padded time", max(longest, 1))
        integer(self.time * self.batches, "tokens in packed batch")

    @classmethod
    def pack_lengths(cls, lengths, time, *, align=1):
        """Greedily place whole documents, preserving order without truncation.

        Prefer attention blocks of width `align`. Close the current row
        after an unaligned document so no block crosses two documents.
        """
        integer(time, "row capacity")
        integer(align, "block alignment", 1, time)
        rows = []
        current = []
        occupied = 0
        for value in lengths:
            item = value if isinstance(value, Segment) else Segment(value)
            check(item.length <= time, "document exceeds the configured row capacity")
            if occupied and (occupied + item.length > time or occupied % align):
                rows.append(current)
                current = []
                occupied = 0
            current.append(item)
            occupied += item.length
        if current:
            rows.append(current)
        return cls(rows, time)

    @property
    def batches(self):
        return len(self.rows)

    @property
    def lengths(self):
        return tuple(sum(s.length for s in row) for row in self.rows)

    @property
    def count(self):
        return sum(map(len, self.rows))

    @property
    def active(self):
        return sum(self.lengths)

    @property
    def predictions(self):
        return self.active - self.count

    @property
    def shape(self):
        return self.batches, self.time

    @property
    def grouped(self):
        return any(len(row) > 1 for row in self.rows)

    @property
    def utilization(self):
        return self.active / (self.time * self.batches)

    def spans(self):
        """Yield (batch, start, stop, document) in input order."""
        for batch, row in enumerate(self.rows):
            start = 0
            for item in row:
                end = start + item.length
                yield batch, start, end, item
                start = end

    def enabled(self, *, device="cpu"):
        times = torch.arange(self.time, device="cpu")
        lengths = torch.tensor(self.lengths, device="cpu")
        return (times[None, :] < lengths[:, None]).to(device)

    def position_ids(self, *, device="cpu"):
        ids = torch.zeros(self.shape, dtype=torch.long, device="cpu")
        for batch, start, stop, item in self.spans():
            ids[batch, start:stop] = torch.arange(item.origin, item.origin + item.length, device="cpu")
        return ids.to(device)

    def assemble(self, documents, *, pad=0):
        """Pack leading token axes and preserve their gradient connections."""
        check(type(documents) in (tuple, list) and len(documents) == self.count > 0,
              "wrong number of documents")
        sample = documents[0]
        trailing = dims(sample, "document")[1:]
        pieces = iter(documents)
        packed = []
        for row, length in zip(self.rows, self.lengths, strict=True):
            blocks = []
            for spec in row:
                item = next(pieces)
                check(dims(item, "document") == (spec.length, *trailing),
                      "wrong number of tokens or trailing dimensions")
                check(item.dtype == sample.dtype and item.device == sample.device,
                      "document dtypes or devices differ")
                blocks.append(item)
            if length < self.time:
                blocks.append(sample.new_full((self.time - length, *trailing), pad))
            packed.append(torch.cat(blocks))
        return torch.stack(packed)

    def split(self, packed):
        """Return one view per original document without the padding."""
        shape = dims(packed, "packed batch", minimum=2)
        check(shape[:2] == self.shape, "packed batch shape mismatch")
        return tuple(packed[b, i:j] for b, i, j, _ in self.spans())

    def labels(self, tokens, *, ignore=-100):
        """Shift one step within each document. Ignore terminal and padding slots."""
        check(dims(tokens, "token IDs") == self.shape and tokens.dtype in (torch.long, torch.int32),
              "expected a packed integer token matrix")
        integer(ignore, "ignore label", -(1 << 31), (1 << 31) - 1)
        result = tokens.new_full(self.shape, ignore)
        for batch, start, stop, item in self.spans():
            if item.length > 1:
                result[batch, start:stop - 1] = tokens[batch, start + 1:stop]
        return result

    def _block_plan(self):
        interior = (s.length for row in self.rows for s in row[:-1])
        span = reduce(math.gcd, interior, 0) or self.time
        columns = (self.time + span - 1) // span
        entries = sum(((s.length + span - 1) // span) ** 2 for row in self.rows for s in row)
        return span, columns, entries

    def _blocks(self, span, columns):
        offsets = [0]
        items = []
        for row in self.rows:
            first = 0
            for segment in row:
                end = first + (segment.length + span - 1) // span
                for _ in range(first, end):
                    items.extend(range(first, end))
                    offsets.append(len(items))
                first = end
            offsets.extend([len(items)] * (columns - first))
        return BlockMask(span, span, tuple(offsets), tuple(items), scope="batch",
                         grid_shape=(self.batches, columns, columns))

    def _dense_mask(self, device):
        mask = torch.zeros((self.batches, self.time, self.time), device="cpu", dtype=torch.bool)
        for b, i, j, _ in self.spans():
            mask[b, i:j, i:j] = True
        return ScorePlane(mask.to(device), ("batch", "query"))

    def visibility(self, *, device="cpu", storage="auto", max_bytes=1 << 26):
        """Restrict sequence prefixes and, when needed, block document leakage.

        The limit covers the wire representation. Decide from lengths
        before allocating either CSR column lists or a visibility tensor.
        The attention engine applies causal and local windows separately.
        """
        integer(max_bytes, "attention metadata budget", 1, (1 << 63) - 1)
        check(storage in ("auto", "blocks", "dense"), "unknown document visibility format")
        fixed = 16 * self.batches
        if fixed > max_bytes:
            raise ResourceError("sequence limits exceed the attention metadata budget")
        sequences = tuple(Sequence(n, n) for n in self.lengths)
        if not self.grouped:
            return Visibility(sequences, None, None)
        span, columns, entries = self._block_plan()
        csr = (columns * self.batches + 1 + entries) * 4
        dense = self.batches * self.time ** 2
        if entries > MAX_U32:
            csr = math.inf
        if storage == "auto":
            storage = "blocks" if csr <= dense else "dense"
        need = csr if storage == "blocks" else dense
        if need > max_bytes - fixed:
            raise ResourceError("document separation exceeds the attention metadata budget")
        if storage == "blocks":
            return Visibility(sequences, self._blocks(span, columns), None)
        return Visibility(sequences, None, self._dense_mask(device))
