# SPDX-License-Identifier: Apache-2.0
"""Portable definitions and restart labels for a tied item table."""

from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import struct

from .._util import instance, integer
from ..embedding import Limits as Routing
from ..retrieval import Limits as Search
from ..retrieval import Scorer
from ..sparse.layout import LIMIT
from ..training.rules import real
from .dataset import Context


@dataclass(frozen=True, slots=True)
class Options:
    """The math and sampling recipe shared by every rank that trains this table."""

    context: Context = Context()
    batch_size: int = 128
    negatives: int = 8
    margin: float = 0.
    temperature: float = 1.
    seed: int | None = None

    def __post_init__(self):
        instance(self.context, Context, "context")
        batch = integer(self.batch_size, "global batch size", 1 << 22, 1)
        negatives = integer(self.negatives, "negatives", 65536, 1)
        margin = real(self.margin, "margin")
        temperature = real(self.temperature, "temperature", positive=True)
        if self.seed is not None:
            object.__setattr__(self, "seed", integer(self.seed, "shuffle seed", LIMIT))
        object.__setattr__(self, "batch_size", batch)
        object.__setattr__(self, "negatives", negatives)
        object.__setattr__(self, "margin", margin or 0.)
        object.__setattr__(self, "temperature", temperature)

    def identity(self, corpus, schedule, optimizer):
        """Bind the immutable corpus and numerical options independently of placement."""
        digest = hashlib.sha256(b"AI-GPU/NextItem/v1")
        digest.update(corpus.fingerprint)
        digest.update(self.context.encode())
        digest.update(schedule.encode())
        digest.update(struct.pack("<Idd", self.negatives, self.margin, self.temperature))
        digest.update(optimizer.layout.definition)
        return digest.digest()


@dataclass(frozen=True, slots=True)
class Resources:
    """Local bounds for pooled histories, retrieval scans and candidate dispatch."""

    routing: Routing = Routing()
    search: Search = Search()
    block_rows: int = 512
    explanations: int = 1 << 20
    scorer: Scorer | None = None

    def __post_init__(self):
        instance(self.routing, Routing, "routing limits")
        instance(self.search, Search, "retrieval limits")
        if self.scorer is not None:
            instance(self.scorer, Scorer, "scorer")
            if self.scorer.queries != "f32":
                raise ValueError("pooled histories produce FP32 queries")
        block = integer(self.block_rows, "block rows", 1 << 20, 1)
        maximum = integer(self.explanations, "contribution limit", 1 << 28)
        object.__setattr__(self, "block_rows", block)
        object.__setattr__(self, "explanations", maximum)


def label(identity, updates):
    """Encode all 256 digest bits into the vault's portable ASCII name format."""
    cursor = struct.pack("<Q", integer(updates, "successful steps", LIMIT))
    digest = hashlib.sha256(identity + cursor)
    return "rank-" + base64.b32encode(digest.digest()).decode("ascii").rstrip("=")
