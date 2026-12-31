# SPDX-License-Identifier: Apache-2.0
"""Packed and masked sequence boundaries for recurrent modules."""

from __future__ import annotations

from dataclasses import dataclass

import torch
from torch.nn.utils.rnn import PackedSequence

from ..kernels.execution import BinaryPort, check, dims, integer


def _sizes(values, *, maximum):
    n, = dims(values, "batch sizes", maximum=1)
    check(values.dtype == torch.long and values.device.type == "cpu", "batch sizes must be CPU int64")
    check(n <= maximum, "packed time steps exceed row count")
    counts = tuple(values.detach().tolist())
    check(all(size > 0 for size in counts) and all(a >= b for a, b in zip(counts, counts[1:])),
          "batch sizes must be positive and non-increasing")
    check(sum(counts) == maximum, "packed row count differs from batch sizes")
    return n, counts


def _permutation(data, batch, order, reverse):
    if order is None:
        check(reverse is None, "missing sorted order")
        return
    for name, value in (("sorted", order), ("unsorted", reverse)):
        check(dims(value, name) == (batch,) and value.dtype == torch.long and value.device == data.device,
              "expected a matching integer ordering")
    indices = order.detach().cpu().tolist()
    inverse = reverse.detach().cpu().tolist()
    check(all(0 <= pos < batch and inverse[pos] == i for i, pos in enumerate(indices)),
          "packed batch permutation is not invertible")


def _length_mask(values, batch, time, device):
    check(dims(values, "lengths") == (batch,) and values.dtype in (torch.int32, torch.long)
          and (values.device == device or values.device.type == "cpu"), "invalid recurrent lengths")
    counts = values.to(device="cpu", dtype=torch.long)
    check(counts.amin().item() >= 0 and counts.amax().item() <= time, "length outside sequence")
    order = torch.arange(time, device="cpu")
    return (order[None, :] < counts[:, None]).to(device)


@dataclass(frozen=True, slots=True, eq=False)
class _Packed:
    sizes: tuple[int, ...]
    sorted: torch.Tensor | None
    unsorted: torch.Tensor | None

    @classmethod
    def read(cls, value, max_tokens, expected_width):
        data = value.data
        rows, width = dims(data, "packed data", minimum=2, maximum=2)
        check(width == expected_width, "incorrect packed feature width")
        check(rows <= max_tokens, "packed sequence exceeds token budget")
        time, sizes = _sizes(value.batch_sizes, maximum=rows)
        batch = sizes[0]
        check(batch * time <= max_tokens, "packed sequence exceeds the padded token budget")
        order, inverse = value.sorted_indices, value.unsorted_indices
        _permutation(data, batch, order, inverse)
        # Keep private index tensors for the same order at the output.
        if order is not None:
            order = order.detach().clone()
            inverse = inverse.detach().clone()
        sequence = cls(sizes, order, inverse)
        offsets = torch.tensor((0, *sizes[:-1]), dtype=torch.long, device="cpu").cumsum(0)
        entries = torch.arange(batch, dtype=torch.long, device="cpu")[:, None]
        valid = entries < value.batch_sizes[None, :]
        index = torch.where(valid, offsets[None, :] + entries, rows)
        if inverse is not None:
            permutation = inverse.cpu()
            index = index.index_select(0, permutation)
            valid = valid.index_select(0, permutation)
        # One extra constant row receives all padded references, so
        # these cannot contribute to a real input's derivative.
        padded = torch.cat((data, data.new_zeros(1, width)), dim=0)
        tokens = padded.index_select(0, index.flatten().to(data.device)).reshape(batch, time, width)
        return sequence, tokens, valid.to(data.device)

    def pack(self, output):
        if self.sorted is not None:
            output = output.index_select(0, self.sorted)
        sizes = torch.tensor(self.sizes, dtype=torch.long, device="cpu")
        batch, time, width = output.shape
        valid = torch.arange(batch, device="cpu")[None, :] < sizes[:, None]
        chronological = torch.arange(time * batch, dtype=torch.long, device="cpu").reshape(time, batch)
        order = chronological[valid].to(output.device)
        data = output.transpose(0, 1).reshape(time * batch, width).index_select(0, order)
        return PackedSequence(data, sizes, self.sorted, self.unsorted)


@dataclass(frozen=True, slots=True, eq=False)
class Sequence:
    """Internal batch-first sequence plus its original boundary convention."""

    input: torch.Tensor
    enabled: torch.Tensor | None
    batch_first: bool
    single: bool
    packed: _Packed | None

    @classmethod
    def read(cls, value, *, batch_first, width, lengths, enabled, max_tokens):
        integer(max_tokens, "token budget")
        packed = None
        single = False
        if isinstance(value, PackedSequence):
            check(lengths is None and enabled is None, "packed input already specifies enabled tokens")
            packed, data, enabled = _Packed.read(value, max_tokens, width)
        else:
            shape = dims(value, "sequence", minimum=2, maximum=3)
            single = len(shape) == 2
            data = value.unsqueeze(0) if single else value if batch_first else value.transpose(0, 1)
        batch, time, size = data.shape
        check(batch * time <= max_tokens and size == width, "sequence exceeds budget or has wrong width")
        if lengths is not None:
            check(enabled is None, "supply lengths or an enable mask")
            enabled = _length_mask(lengths, batch, time, data.device)
        if enabled is not None:
            BinaryPort((batch, time)).check(enabled, "enabled", data.device)
        return cls(data, enabled, batch_first, single, packed)

    def restore(self, output):
        if self.packed is not None:
            return self.packed.pack(output)
        if self.single:
            return output.squeeze(0)
        return output if self.batch_first else output.transpose(0, 1)


def reset_boundaries(documents, *, direction="forward", padding=-1):
    """Map batch-major document IDs to token enables and directional resets.

    Padding interrupts a document. A new document begins with zero
    carry even if its ID previously appeared at another position.
    """
    dims(documents, "document IDs", minimum=2, maximum=2)
    check(documents.dtype in (torch.int32, torch.long) and documents.device.type in ("cpu", "aigpu"),
          "expected integer document IDs")
    integer(padding, "padding ID", -(1 << 63), (1 << 63) - 1)
    check(direction in ("forward", "reverse", "both"), "unknown recurrence direction")
    values = documents.to(device="cpu", dtype=torch.long)
    enabled = values != padding
    changed = values[:, 1:] != values[:, :-1]
    forward = enabled.clone()
    forward[:, 1:] &= changed
    reverse = enabled.clone()
    reverse[:, :-1] &= changed
    markers = (forward, reverse) if direction == "both" else (reverse if direction == "reverse" else forward,)
    return enabled.to(documents.device), torch.stack(markers).to(documents.device)
