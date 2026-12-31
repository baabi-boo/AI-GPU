# SPDX-License-Identifier: Apache-2.0
"""Bounded input and output for profiles shared between processes."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import tempfile
from typing import BinaryIO, Iterator, NoReturn


class ProfileError(ValueError):
    """The requested operation would produce a misleading profile."""


def check(ok: bool, message: str) -> None:
    if not ok:
        raise ProfileError(message)


def uint(value, field: str, *, maximum: int = 2**64 - 1, positive: bool = False) -> int:
    lower = int(positive)
    if type(value) is not int or not lower <= value <= maximum:
        raise ProfileError(f"{field} must be an integer in [{lower}, {maximum}]")
    return value


def real(value, field: str) -> float | int:
    if type(value) is int and -(2**64) < value < 2**64:
        return value
    if type(value) is float and math.isfinite(value):
        return value
    raise ProfileError(f"{field} must be a finite number in range")


def string(value, field: str, *, limit: int = 256) -> str:
    if type(value) is not str or not value or len(value) > limit or not value.isprintable():
        raise ProfileError(f"{field} must be printable text of length 1 to {limit}")
    return value


def hex_id(value, field: str, digits: int = 64) -> str:
    if (type(value) is not str or len(value) != digits
            or not re.fullmatch(r"[0-9a-f]+", value)):
        raise ProfileError(f"malformed {field}, expected {digits} lowercase hex digits")
    return value


def mapping(value, field: str, *, required=(), exact=False) -> dict:
    if type(value) is not dict:
        raise ProfileError(f"{field} must be an object")
    missing = set(required).difference(value)
    if missing:
        raise ProfileError(f"{field} is missing {', '.join(sorted(missing))}")
    if exact:
        extra = set(value).difference(required)
        if extra:
            raise ProfileError(f"{field} contains unexpected keys {', '.join(sorted(extra))}")
    return value


def sequence(value, field: str, maximum: int, *, minimum: int = 0) -> list:
    if type(value) is not list or not minimum <= len(value) <= maximum:
        raise ProfileError(f"{field} must be an array of length {minimum} to {maximum}")
    return value


def same(actual, expected, field: str) -> None:
    """Compare JSON values without permitting bool or float aliases of integers."""
    if type(actual) is type(expected):
        if type(expected) is dict:
            mapping(actual, field, required=expected, exact=True)
            for key in expected:
                same(actual[key], expected[key], f"{field}.{key}")
            return
        if type(expected) is list and len(actual) == len(expected):
            for i, (a, b) in enumerate(zip(actual, expected)):
                same(a, b, f"{field}[{i}]")
            return
        if actual == expected:
            return
    raise ProfileError(f"inconsistent value for {field}")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _pairs(items) -> dict:
    record = {}
    for key, value in items:
        if key in record:
            raise ProfileError(f"duplicate JSON field {key[:96]!r}")
        record[key] = value
    return record


def _constant(text: str) -> NoReturn:
    raise ProfileError(f"nonfinite JSON number {text}")


def _float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        _constant(text)
    return value


def parse_json(raw: bytes, name: str):
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                          parse_constant=_constant, parse_float=_float)
    except (ValueError, RecursionError) as error:
        raise ProfileError(f"bad JSON in {name}: {error}") from error


@contextmanager
def regular(path: Path, limit: int) -> Iterator[BinaryIO]:
    path = Path(path)
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(fd)
        check(stat.S_ISREG(before.st_mode), f"{path} must be a regular file")
        check(0 < before.st_size <= limit, f"expected 1 to {limit} bytes in {path}")
        yield stream
        after = os.fstat(fd)
        check((before.st_size, before.st_mtime_ns, before.st_ctime_ns) ==
              (after.st_size, after.st_mtime_ns, after.st_ctime_ns),
              f"input changed during read: {path}")


def read_bytes(path: Path, limit: int) -> bytes:
    with regular(path, limit) as stream:
        data = stream.read(limit + 1)
        check(len(data) <= limit, f"size limit exceeded in {path}")
    return data


def read_json(path: Path, limit: int = 32 << 20):
    return parse_json(read_bytes(path, limit), str(path))


def json_bytes(value, *, pretty: bool = False) -> bytes:
    indent = 2 if pretty else None
    separators = None if pretty else (",", ":")
    return (json.dumps(value, allow_nan=False, ensure_ascii=True, sort_keys=True,
                       indent=indent, separators=separators) + "\n").encode("ascii")


def publish(path: Path, data: bytes) -> None:
    """Use link to atomically publish without clobbering another export or input."""
    path = Path(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".aigpu-prof-") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
        try:
            os.link(stream.name, path)
        except FileExistsError as error:
            raise ProfileError(f"output already exists: {path}") from error
