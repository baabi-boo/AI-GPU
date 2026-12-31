# SPDX-License-Identifier: Apache-2.0
"""Identify the decoder state used to produce a transferable attention prefix."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import os
import struct

import numpy as np

from ..errors import InvalidModel, check, state
from ..latent import LatentPaged
from ..layers import Paged
from ..model import Decoder
from ..native_attention import NativeAttention
from ..native_latent import NativeLatentAttention
from ..parameters import ArrayWeights, SafeWeights
from ..protocol import encode_json


def _metadata(digest, data):
    record = encode_json(data)
    digest.update(struct.pack("<Q", len(record)))
    digest.update(record)


def _artifact(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _attention(model):
    backend = model.attention
    fields = {"kind": type(backend).__name__}
    if type(backend) in (Paged, LatentPaged):
        fields.update(query_tile=backend.query_tile, split=backend.split,
                      score_limit=backend.score_limit, output_bytes=backend.output_bytes)
        if type(backend) is LatentPaged:
            fields.update(head_tile=backend.head_tile)
    elif type(backend) in (NativeAttention, NativeLatentAttention):
        backend._ensure()
        try:
            fields.update(library=_artifact(backend.library), module=_artifact(backend.module))
        except OSError as exc:
            raise InvalidModel("cannot read the active attention artifacts") from exc
        fields.update(blocks=backend.max_blocks, partitions=backend.partitions,
                      driver=os.environ.get("VORTEX_DRIVER"))
    else:
        raise InvalidModel("unsupported prefix attention implementation")
    return fields


@dataclass(frozen=True, slots=True)
class ModelIdentity:
    """Physical storage filenames and shard boundaries are intentionally omitted."""

    digest: str
    tensors: int
    expanded_bytes: int
    backend: str

    @classmethod
    def measure(cls, model):
        """Scan actual decoded weights once, in bounded row tiles.

        Checkpoints and native artifacts must be immutable for the lifetime
        of a decoder. This binds the declared model path and precision. It
        cannot prove device, BLAS or platform equivalence across machines.
        """
        check(type(model) is Decoder and type(model.weights) in (ArrayWeights, SafeWeights),
              "prefix sharing requires a local decoder", InvalidModel)
        model._ensure()
        digest = hashlib.sha256(b"aigpu-serve-prefill-v1\0")
        backend = _attention(model)
        _metadata(digest, asdict(model.config))
        _metadata(digest, asdict(model.options))
        _metadata(digest, backend)
        _metadata(digest, {"numpy": np.__version__, "weight_tile_bytes": model.weights.storage.chunk_bytes})
        tensors = total = 0
        for spec in model.weights.inventory:
            _metadata(digest, asdict(spec))
            if spec.alias:
                continue
            rows = 0
            for offset, data in model.weights.tiles(spec.name):
                state(rows == offset, "noncontiguous weight stream")
                block = np.ascontiguousarray(data, dtype="<f4")
                digest.update(memoryview(block).cast("B"))
                rows += len(block)
                total += block.nbytes
            state(rows == spec.shape[0], "missing weight rows")
            tensors += 1
        return cls(digest.hexdigest(), tensors, total, backend["kind"])
