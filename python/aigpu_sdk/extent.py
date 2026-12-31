# SPDX-License-Identifier: Apache-2.0
"""File-backed tensor payloads for streaming safetensors export."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import math
from pathlib import Path
import re
from typing import Iterator

from .safetensors_io import DTYPE_SIZES
from .weights import CheckpointError, _Identity, _read_exact, _readable


@dataclass(frozen=True, slots=True)
class FileTensor:
    """Borrow an immutable extent of a regular file, optionally pinned by SHA-256.

    Opening validates size and identity without copying the bytes. Every complete
    iteration checks both the observed file identity and any supplied digest.
    Offsets are bytes. Tensors use the same row-major ordering as safetensors.
    """

    path: Path
    dtype: str
    shape: tuple[int, ...]
    offset: int = 0
    expected_sha256: str | None = None
    _identity: _Identity = field(init=False, repr=False)

    def __post_init__(self):
        if type(self.dtype) is not str or self.dtype not in DTYPE_SIZES:
            raise CheckpointError("unsupported file tensor dtype")
        if type(self.shape) not in (tuple, list) or any(type(i) is not int or i < 0 for i in self.shape):
            raise CheckpointError("expected nonnegative tensor dimensions")
        if type(self.offset) is not int or self.offset < 0:
            raise CheckpointError("invalid file tensor offset")
        expected = self.expected_sha256
        if expected is not None and (type(expected) is not str or not re.fullmatch(r"[0-9a-f]{64}", expected)):
            raise CheckpointError("invalid file tensor SHA-256")
        path = Path(self.path).absolute()
        if path.parent.resolve(strict=True) != path.parent:
            raise CheckpointError("ambiguous input file directory")
        object.__setattr__(self, "shape", tuple(self.shape))
        object.__setattr__(self, "path", path)
        with _readable(path) as (_, identity):
            if self.offset + self.nbytes > identity.size:
                raise CheckpointError(f"file tensor exceeds {identity.size} available bytes")
        object.__setattr__(self, "_identity", identity)

    @property
    def nbytes(self) -> int:
        return math.prod(self.shape) * DTYPE_SIZES[self.dtype]

    def chunks(self, chunk_bytes: int = 1 << 20) -> Iterator[bytes]:
        if type(chunk_bytes) is not int or chunk_bytes <= 0:
            raise CheckpointError("invalid file tensor chunk size")
        expected = self.expected_sha256
        digest = hashlib.sha256() if expected is not None else None
        with _readable(self.path, self._identity) as (stream, _):
            stream.seek(self.offset)
            remaining = self.nbytes
            while remaining:
                payload = _read_exact(stream, min(chunk_bytes, remaining))
                if self.dtype == "BOOL" and payload.translate(None, b"\0\1"):
                    raise CheckpointError("non-canonical boolean file tensor")
                if digest is not None:
                    digest.update(payload)
                yield payload
                remaining -= len(payload)
        if digest is not None and digest.hexdigest() != expected:
            raise CheckpointError("file tensor content differs from the supplied digest")
