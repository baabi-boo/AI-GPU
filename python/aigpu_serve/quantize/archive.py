# SPDX-License-Identifier: Apache-2.0
"""Bounded, create-only storage for reusable local calibration statistics."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import os
from pathlib import Path
import stat
import struct
from tempfile import NamedTemporaryFile

import numpy as np

from ..errors import InvalidModel, InvalidRequest, ResourceLimit, check, integer
from ..protocol import encode_json, read_json
from .calibration import Calibration, Moments, Sample


_MAGIC = b"AIGCAL01"
_PREFIX = struct.Struct("<8sIQ")
_CHECKSUM = 32


@dataclass(frozen=True, slots=True)
class ArchiveLimits:
    header_bytes: int = 16 << 20
    moment_bytes: int = 256 << 20
    matrices: int = 100000
    samples: int = 65536

    def __post_init__(self):
        for name in ("header_bytes", "moment_bytes", "matrices", "samples"):
            maximum = (1 << 32) - 1 if name == "header_bytes" else (1 << 63) - 1
            object.__setattr__(self, name, integer(getattr(self, name), name, 1, maximum))


@dataclass(frozen=True, slots=True)
class Archive:
    path: Path
    sha256: str
    header_bytes: int
    moment_bytes: int

    @property
    def size(self):
        return _PREFIX.size + self.header_bytes + self.moment_bytes + _CHECKSUM

    def describe(self):
        return {"path": str(self.path), "sha256": self.sha256, "bytes": self.size,
                "header_bytes": self.header_bytes, "moment_bytes": self.moment_bytes}

    def read(self, *, limits=ArchiveLimits()):
        return load(self.path, expected_sha256=self.sha256, limits=limits)


def _bounds(limit, samples, matrices, payload):
    check(0 < samples <= limit.samples, "calibration sample count exceeds limit", ResourceLimit)
    check(0 < matrices <= limit.matrices, "calibration projection count exceeds limit", ResourceLimit)
    check(0 < payload <= limit.moment_bytes, "calibration moments exceed limit", ResourceLimit)


def _metadata(profile, limits):
    _bounds(limits, len(profile.samples), len(profile.observations), profile.bytes)
    header = {
        "model": profile.model,
        "execution": profile.execution,
        "samples": [asdict(s) for s in profile.samples],
        "projections": [[name, item.rows, item.width] for name, item in profile.observations],
    }
    try:
        raw = encode_json(header)
    except (ValueError, UnicodeError, TypeError) as exc:
        raise InvalidRequest("invalid calibration metadata") from exc
    check(len(raw) <= limits.header_bytes, "calibration header exceeds limit", ResourceLimit)
    return raw


def _write(stream, chunk, digest):
    if stream.write(chunk) != len(chunk):
        raise OSError("short activation archive write")
    digest.update(chunk)


def save(profile, path, *, limits=ArchiveLimits()):
    """Publish a complete profile as a new file. Return its full file digest."""
    check(isinstance(profile, Calibration) and isinstance(limits, ArchiveLimits), "expected calibration and limits")
    destination = Path(path).absolute()
    check(destination.parent.resolve(strict=True) == destination.parent, "ambiguous calibration parent")
    if os.path.lexists(destination):
        raise FileExistsError(destination)
    raw = _metadata(profile, limits)
    digest = hashlib.sha256()
    with NamedTemporaryFile(dir=destination.parent, prefix=".activation-") as stream:
        _write(stream, _PREFIX.pack(_MAGIC, len(raw), profile.bytes), digest)
        _write(stream, raw, digest)
        for _, observation in profile.observations:
            for vector in (observation.squared, observation.peak):
                _write(stream, memoryview(vector).cast("B"), digest)
        check(stream.tell() == _PREFIX.size + len(raw) + profile.bytes,
              "written calibration size differs from the plan", InvalidModel)
        _write(stream, digest.digest(), digest)
        stream.flush()
        os.fsync(stream.fileno())
        os.link(stream.name, destination)
    return Archive(destination, digest.hexdigest(), len(raw), profile.bytes)


def _read(stream, count, digest):
    result = stream.read(count)
    check(len(result) == count, "truncated activation archive", InvalidModel)
    digest.update(result)
    return result


def _parse_header(raw, payload, limits):
    header = read_json(raw)
    check(set(header) == {"model", "execution", "samples", "projections"},
          "unknown or missing calibration metadata")
    samples = header["samples"]
    matrices = header["projections"]
    check(isinstance(samples, list) and isinstance(matrices, list), "expected sample and projection lists")
    _bounds(limits, len(samples), len(matrices), payload)
    result = []
    for record in samples:
        check(isinstance(record, dict) and set(record) == {"digest", "documents", "tokens"},
              "invalid sample metadata")
        result.append(Sample(**record))
    total = 0
    keys = set()
    for row in matrices:
        check(isinstance(row, list) and len(row) == 3, "invalid projection metadata")
        name, count, width = row
        check(isinstance(name, str) and name.endswith(".weight") and name not in keys,
              "unknown or repeated projection")
        keys.add(name)
        integer(count, "observed rows")
        total += 16 * integer(width, "observed channels", 1)
    check(total == payload, "activation vector sizes disagree with payload")
    return header["model"], header["execution"], tuple(result), matrices


def _unpack(stream, expected, limits):
    before = os.fstat(stream.fileno())
    check(stat.S_ISREG(before.st_mode), "expected a regular activation archive", InvalidModel)
    digest = hashlib.sha256()
    magic, header_bytes, payload = _PREFIX.unpack(_read(stream, _PREFIX.size, digest))
    check(magic == _MAGIC, "unsupported activation archive", InvalidModel)
    check(header_bytes <= limits.header_bytes and payload <= limits.moment_bytes,
          "activation archive exceeds read budget", ResourceLimit)
    check(before.st_size == _PREFIX.size + header_bytes + payload + _CHECKSUM,
          "inconsistent activation archive length", InvalidModel)
    raw = _read(stream, header_bytes, digest)
    model, execution, samples, rows = _parse_header(raw, payload, limits)
    observations = []
    for name, count, width in rows:
        squares = np.frombuffer(_read(stream, width * 8, digest), dtype="<f8")
        peak = np.frombuffer(_read(stream, width * 8, digest), dtype="<f8")
        observations.append((name, Moments(count, squares, peak)))
    checksum = digest.digest()
    check(_read(stream, _CHECKSUM, digest) == checksum and not stream.read(1),
          "activation archive checksum or length differs", InvalidModel)
    if expected is not None:
        check(digest.hexdigest() == expected, "unexpected calibration archive digest", InvalidModel)
    after = os.fstat(stream.fileno())
    check((before.st_size, before.st_mtime_ns, before.st_ctime_ns) ==
          (after.st_size, after.st_mtime_ns, after.st_ctime_ns),
          "activation archive changed during read", InvalidModel)
    return Calibration(model, execution, samples, tuple(observations))


def load(path, *, expected_sha256=None, limits=ArchiveLimits()):
    """Read inert metadata and little-endian moment vectors. Reject invalid shapes."""
    check(isinstance(limits, ArchiveLimits), "expected activation archive limits")
    if expected_sha256 is not None:
        check(isinstance(expected_sha256, str) and len(expected_sha256) == 64
              and all(c in "0123456789abcdef" for c in expected_sha256), "invalid expected file digest")
    source = Path(path).absolute()
    check(source.parent.resolve(strict=True) == source.parent, "ambiguous calibration parent")

    def opener(name, flags):
        return os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)

    try:
        with open(source, "rb", opener=opener) as stream:
            return _unpack(stream, expected_sha256, limits)
    except InvalidRequest as exc:
        raise InvalidModel(f"invalid calibration archive: {exc}") from exc
