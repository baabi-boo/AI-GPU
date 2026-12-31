# SPDX-License-Identifier: Apache-2.0
"""Portable graph bundles are recompiled and checked before execution."""

from __future__ import annotations

from dataclasses import dataclass, fields
import hashlib
import os
from pathlib import Path
import stat
import tempfile

from .codegen import DXAPolicy
from .ir import Graph, InvalidIR, fingerprint, from_record, to_record
from .ir.codec import decode_json, encode_json
from .passes import Optimization, StoragePolicy
from .program import Options, Program, compile_graph
from .reference import Limits


BUNDLE_FORMAT = "aigpu.tensor-bundle.v1"
MAX_BUNDLE = 128 << 20


def read_file(path: str | Path, *, limit: int, exact: bool = False) -> bytes:
    path = Path(path)
    if path.absolute() != path.resolve():
        raise InvalidIR(f"ambiguous path {path}")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise InvalidIR(f"expected a regular file of up to {limit} bytes at {path}")
        if exact and info.st_size != limit:
            raise InvalidIR(f"{path.name}: expected {limit} bytes, got {info.st_size}")
        data = handle.read(info.st_size + 1)
        after = os.fstat(handle.fileno())
        if len(data) != info.st_size or info.st_ctime_ns != after.st_ctime_ns:
            raise InvalidIR(f"{path.name}: changed while reading")
        return data


def publish_new(path: str | Path, payload: bytes):
    """Publish one new file on the destination filesystem without replacing an old one."""
    path = Path(path).absolute()
    if path.parent != path.parent.resolve(strict=True):
        raise InvalidIR("use an unambiguous output path")
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        source = Path(directory) / "record"
        with source.open("xb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.link(source, path)


def _arguments(cls, record):
    expected = {f.name for f in fields(cls) if f.init}
    if type(record) is not dict or set(record) != expected:
        raise InvalidIR(f"{cls.__name__} expects exactly {sorted(expected)}")
    return dict(record)


def parse_options(record) -> Options:
    args = _arguments(Options, record)
    for name, cls in (("optimization", Optimization), ("storage", StoragePolicy),
                      ("limits", Limits), ("dxa", DXAPolicy)):
        args[name] = cls(**_arguments(cls, args[name]))
    for name in ("host_ops", "schedules"):
        if type(args[name]) is not list:
            raise InvalidIR(f"expected an array for {name}")
        args[name] = tuple(args[name])
    return Options(**args)


def _body(source: Graph, program: Program) -> dict:
    return {
        "format": BUNDLE_FORMAT,
        "graph": to_record(source),
        "plan": program.describe(),
    }


@dataclass(frozen=True, slots=True)
class Bundle:
    source: Graph
    program: Program

    def __post_init__(self):
        if fingerprint(self.source) != self.program.source_sha256:
            raise InvalidIR("compiled plan and source graph disagree")

    @classmethod
    def build(cls, graph: Graph, options: Options) -> Bundle:
        return cls(graph, compile_graph(graph, options=options))

    def digest(self) -> str:
        return hashlib.sha256(encode_json(_body(self.source, self.program))).hexdigest()

    def encode(self) -> bytes:
        record = _body(self.source, self.program)
        record["sha256"] = hashlib.sha256(encode_json(record)).hexdigest()
        payload = encode_json(record)
        if len(payload) > MAX_BUNDLE:
            raise InvalidIR(f"bundle exceeds {MAX_BUNDLE} bytes")
        return payload

    def write(self, path: str | Path):
        publish_new(path, self.encode())

    @classmethod
    def decode(cls, raw: bytes, *, expected_sha256: str | None = None) -> Bundle:
        record = decode_json(raw, limit=MAX_BUNDLE)
        if type(record) is not dict or set(record) != {"format", "graph", "plan", "sha256"}:
            raise InvalidIR("invalid bundle envelope")
        if record["format"] != BUNDLE_FORMAT:
            raise InvalidIR(f"unsupported bundle {record['format']!r}")
        digest = record.pop("sha256")
        try:
            actual = hashlib.sha256(encode_json(record)).hexdigest()
        except (ValueError, RecursionError) as exc:
            raise InvalidIR("bundle is not canonical JSON") from exc
        if digest != actual:
            raise InvalidIR("bundle digest mismatch")
        if expected_sha256 is not None and digest != expected_sha256:
            raise InvalidIR("bundle differs from the supplied digest")
        plan = record["plan"]
        if type(plan) is not dict or "options" not in plan:
            raise InvalidIR("bundle lacks compiler options")
        source = from_record(record["graph"])
        options = parse_options(plan["options"])
        result = cls.build(source, options)
        if result.digest() != actual:
            raise InvalidIR("bundle differs from canonical recompilation")
        return result

    @classmethod
    def read(cls, path: str | Path, *, expected_sha256: str | None = None) -> Bundle:
        return cls.decode(read_file(path, limit=MAX_BUNDLE), expected_sha256=expected_sha256)
