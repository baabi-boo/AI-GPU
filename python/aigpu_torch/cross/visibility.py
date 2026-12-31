# SPDX-License-Identifier: Apache-2.0
"""Positive, token-major masks for grouped cross-attention."""

from __future__ import annotations

from dataclasses import dataclass

import torch

from ..kernels.execution import BinaryPort, check, dims, integer


def _lengths(lengths, extent, name, *, pad_left):
    batch, = dims(lengths, name, maximum=1)
    check(lengths.dtype in (torch.int32, torch.int64) and lengths.device.type in ("cpu", "aigpu"),
          f"{name} must use int32 or int64 token counts")
    integer(extent, f"{name} capacity")
    values = lengths.detach().to("cpu", torch.int64)
    check(values.amin().item() >= 0 and values.amax().item() <= extent, f"{name} outside capacity")
    order = torch.arange(extent, device="cpu").expand(batch, extent)
    mask = order >= extent - values[:, None] if pad_left else order < values[:, None]
    return mask.to(lengths.device)


def _segment_ids(values, name):
    dims(values, name, minimum=2, maximum=2)
    check(values.dtype in (torch.int32, torch.int64) and values.device.type in ("cpu", "aigpu"),
          f"{name} must be a batch of integer segment IDs")


def _check_pair(first, second):
    check(first.device == second.device and first.shape[0] == second.shape[0],
          "query and key metadata must share batch and device")


def _intersect(a, b):
    if a is None:
        return b
    if b is None:
        return a
    check(a.device == b.device and a.shape == b.shape, "mismatched visibility shapes")
    return a & b


@dataclass(frozen=True, slots=True, eq=False)
class Visibility:
    """True means enabled. A disabled query suppresses the entire residual branch."""

    queries: torch.Tensor | None = None
    keys: torch.Tensor | None = None
    visible: torch.Tensor | None = None

    def __post_init__(self):
        batch = q = k = device = None
        for key, rank in (("queries", 2), ("keys", 2), ("visible", 3)):
            value = getattr(self, key)
            if value is None:
                continue
            shape = dims(value, key, minimum=rank, maximum=rank)
            check(value.dtype == torch.bool, f"{key} must be boolean")
            if device is None:
                device = value.device
                batch = shape[0]
            check(value.device == device and shape[0] == batch, "mixed visibility batches or devices")
            if key == "queries":
                q = shape[1]
            elif key == "keys":
                k = shape[1]
            else:
                check((q is None or q == shape[1]) and (k is None or k == shape[2]),
                      "pairwise visibility differs from token dimensions")

    @classmethod
    def lengths(cls, queries, keys, *, query_capacity, key_capacity, query_left=False, key_left=False):
        """Construct token masks for independently left- or right-padded batches."""
        check(type(query_left) is type(key_left) is bool, "padding options must be boolean")
        q = _lengths(queries, query_capacity, "query lengths", pad_left=query_left)
        k = _lengths(keys, key_capacity, "key lengths", pad_left=key_left)
        _check_pair(q, k)
        return cls(q, k)

    @classmethod
    def segments(cls, query_ids, key_ids, *, padding=-1, max_pairs=1 << 24):
        """Match query/key document IDs within each batch item. Padding never attends."""
        _segment_ids(query_ids, "query_ids")
        _segment_ids(key_ids, "key_ids")
        _check_pair(query_ids, key_ids)
        integer(padding, "padding ID", -(1 << 63), (1 << 63) - 1)
        count = query_ids.numel() * key_ids.shape[1]
        check(count <= integer(max_pairs, "pairwise mask limit"), "segment visibility exceeds limit")
        device = query_ids.device
        x = query_ids.to("cpu", torch.long)
        y = key_ids.to("cpu", torch.long)
        valid_q = x != padding
        valid_k = y != padding
        pairs = (x.unsqueeze(2) == y.unsqueeze(1)) & valid_q.unsqueeze(2) & valid_k.unsqueeze(1)
        return cls(valid_q.to(device), valid_k.to(device), pairs.to(device))

    @classmethod
    def blocked(cls, *, batch, query_count, key_count, key_padding_mask=None, attn_mask=None):
        """Translate PyTorch MHA's negative boolean key and query-by-key masks."""
        integer(batch, "batch")
        integer(query_count, "query_count")
        integer(key_count, "key_count")
        keys = pairs = None
        if key_padding_mask is not None:
            check(dims(key_padding_mask, "key padding mask") == (batch, key_count)
                  and key_padding_mask.dtype == torch.bool, "expected [batch, keys] boolean key padding")
            keys = ~key_padding_mask
        if attn_mask is not None:
            shape = dims(attn_mask, "attention mask", minimum=2, maximum=3)
            check(attn_mask.dtype == torch.bool, "only boolean attention masks are supported")
            if len(shape) == 2:
                check(shape == (query_count, key_count), "invalid shared attention mask")
                pairs = (~attn_mask).unsqueeze(0).expand(batch, -1, -1)
            else:
                check(shape == (batch, query_count, key_count), "expected one mask per batch item")
                pairs = ~attn_mask
        return cls(keys=keys, visible=pairs)

    def intersect(self, other):
        check(isinstance(other, Visibility), "expected a Visibility")
        return Visibility(_intersect(self.queries, other.queries), _intersect(self.keys, other.keys),
                          _intersect(self.visible, other.visible))

    def to(self, device):
        return Visibility(*(value.to(device) if value is not None else None
                            for value in (self.queries, self.keys, self.visible)))

    def arguments(self, batch, queries, keys, device):
        shapes = dict(queries=(batch, queries), keys=(batch, keys), visible=(batch, queries, keys))
        result = {}
        for key, shape in shapes.items():
            tensor = getattr(self, key)
            if tensor is not None:
                BinaryPort(shape).check(tensor, key, device)
                result[key] = tensor
        return result
