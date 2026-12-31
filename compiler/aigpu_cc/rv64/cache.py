# SPDX-License-Identifier: Apache-2.0
"""Cooperative native compilation cache for trusted, shared out-of-tree builds."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import os
from pathlib import Path
import re
import tempfile
from typing import Iterator, Mapping

from ..bundle import read_file
from ..ir import Graph, InvalidIR, Tensor
from ..ir.codec import decode_json, encode_json
from ..ir.types import MAX_ADDRESS, integer
from ..passes import CapacityError
from ..shapes import ShapeTemplate
from .artifact import FORMAT, MANIFEST, Module, compile_native
from .build import MAX_RECORD, Environment, Identity, sha256, supporting_sources
from .plan import Options, Plan, lower
from .records import ROOT
from .repository import MAX_FILES, MAX_MANIFEST, file_records
from .result import Result
from .runtime import Session
from .source import emit_source


_KEY = re.compile(r"[0-9a-f]{64}")
_STORE = "aigpu.simx-rv64.cache.v1"


class CacheMiss(LookupError):
    """A required variant is absent. No tool invocation was attempted."""


@dataclass(frozen=True, slots=True)
class Entry:
    key: str
    module_sha256: str
    bytes: int


@dataclass(frozen=True, slots=True)
class Compilation:
    entry: Entry
    module: Module
    hit: bool


@dataclass(frozen=True, slots=True)
class Inventory:
    entries: tuple[Entry, ...]
    bytes: int
    max_entries: int
    max_bytes: int

    @property
    def remaining_entries(self) -> int:
        return max(0, self.max_entries - len(self.entries))

    @property
    def remaining_bytes(self) -> int:
        return max(0, self.max_bytes - self.bytes)


def _safe_directory(root: Path) -> Path:
    path = root.absolute()
    if path.is_relative_to(ROOT) or path.parent != path.parent.resolve(strict=True):
        raise InvalidIR("use an unambiguous out-of-tree cache path")
    path.mkdir(mode=0o700, exist_ok=True)
    if path != path.resolve(strict=True) or not path.is_dir():
        raise InvalidIR("use a regular native cache directory")
    status = path.stat()
    if status.st_uid != os.geteuid() or status.st_mode & 0o022:
        raise InvalidIR("use an owner-controlled directory for trusted native artifacts")
    return path


@contextmanager
def _lock(root: Path, writing: bool):
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX if writing else fcntl.LOCK_SH)
        yield
    finally:
        os.close(fd)


def _describe(path: Path) -> Entry:
    if not _KEY.fullmatch(path.name):
        raise InvalidIR("malformed cache key")
    if path.is_symlink() or not path.is_dir():
        raise InvalidIR("unexpected cache member")
    manifest = read_file(path / MANIFEST, limit=MAX_MANIFEST)
    header = decode_json(manifest, limit=MAX_MANIFEST)
    if type(header) is not dict or header.get("format") != FORMAT:
        raise InvalidIR(f"{path.name}: unrecognized module")
    records = header.get("files")
    if type(records) is not dict or not 1 <= len(records) < MAX_FILES:
        raise InvalidIR("malformed cached module file list")
    size = len(manifest)
    for member in records.values():
        if type(member) is not dict:
            raise InvalidIR("malformed cached file record")
        size += integer(member.get("bytes"), "cached file size", 0, MAX_ADDRESS)
    return Entry(path.name, sha256(manifest), size)


def _entry(key: str, module: Module) -> Entry:
    encoded = len(encode_json(module.describe()))
    return Entry(key, module.digest(), encoded + sum(len(raw) for raw in module.files.values()))


@dataclass(frozen=True, slots=True)
class _Request:
    plan: Plan
    identity: Identity
    key: str
    runtime_root: str
    runtime: bytes
    model: bytes

    @classmethod
    def create(cls, environment: Environment, plan: Plan) -> _Request:
        identity = environment.identify()
        stamps = environment.runtime / "sw/runtime"
        runtime = read_file(stamps / "simx_rt_config.stamp", limit=MAX_RECORD)
        model = read_file(stamps / "simx_config.stamp", limit=MAX_RECORD)
        root = str(environment.runtime)
        body = {
            "format": _STORE,
            "plan": plan.digest(),
            "identity": identity.digest(),
            "runtime_root": root,
            "runtime": sha256(runtime),
            "model": sha256(model),
            "device_cpp": sha256(emit_source(plan)),
            "support": file_records(supporting_sources()),
            "config": sha256(read_file(environment.build / "config.mk", limit=MAX_RECORD)),
        }
        return cls(plan, identity, sha256(encode_json(body)), root, runtime, model)

    def check(self, module: Module):
        self.identity.compare(module.identity)
        if (module.plan.source != self.plan.source or module.plan.options != self.plan.options
                or module.plan.digest() != self.plan.digest()):
            raise InvalidIR("native variant uses a different plan")
        records = module.records
        if (self.runtime_root, self.runtime, self.model) != (
                records.runtime_root, records.runtime, records.model):
            raise InvalidIR("native runtime metadata differs from cache key")


class Cache:
    """A cache never replaces a key, evicts a module or recompiles a corrupt hit.

    The cache lock spans the build and publication. This serializes misses
    even across cooperating processes on the same host. Module objects own
    their checked immutable bytes and hold no lock while running.
    """

    def __init__(self, root: str | Path, environment: Environment, *,
                 max_entries: int = 256, max_bytes: int = 1 << 30):
        if type(environment) is not Environment:
            raise InvalidIR("expected a configured native build")
        self._environment = environment
        self._max_entries = integer(max_entries, "native cache entry budget", 1, 65536)
        self._max_bytes = integer(max_bytes, "native cache byte budget", 1, MAX_ADDRESS)
        self._directory = _safe_directory(Path(root))

    @property
    def directory(self) -> Path:
        return self._directory

    def _inventory(self) -> Inventory:
        entries = []
        size = 0
        with os.scandir(self._directory) as paths:
            for item in paths:
                if item.name.startswith(".pending-"):
                    continue
                if len(entries) >= 65536:
                    raise CapacityError("too many native cache members")
                entry = _describe(Path(item.path))
                entries.append(entry)
                size += entry.bytes
        entries.sort(key=lambda item: item.key)
        return Inventory(tuple(entries), size, self._max_entries, self._max_bytes)

    def inventory(self) -> Inventory:
        """List canonical manifest digests and declared sizes without opening every executable."""
        with _lock(self._directory, False):
            return self._inventory()

    def _read(self, request: _Request, timeout_s: int, expected_sha256: str | None) -> Compilation:
        path = self._directory / request.key
        if path.is_symlink():
            raise InvalidIR("native cache key is a symlink")
        if not path.exists():
            raise CacheMiss(request.key)
        module = Module.read(path, expected_sha256=expected_sha256, timeout_s=timeout_s)
        request.check(module)
        return Compilation(_entry(request.key, module), module, True)

    def compile(self, graph: Graph, options: Options = Options(), *, timeout_s: int = 120,
                require_cached: bool = False, expected_sha256: str | None = None) -> Compilation:
        if type(require_cached) is not bool:
            raise InvalidIR("require_cached must be boolean")
        if expected_sha256 is not None:
            if type(expected_sha256) is not str or not _KEY.fullmatch(expected_sha256):
                raise InvalidIR("expected a hexadecimal module digest")
            require_cached = True
        plan = lower(graph, options)
        with _lock(self._directory, not require_cached):
            request = _Request.create(self._environment, plan)
            try:
                return self._read(request, timeout_s, expected_sha256)
            except CacheMiss:
                if require_cached:
                    raise
            before = self._inventory()
            if not before.remaining_entries or not before.remaining_bytes:
                raise CapacityError("native module cache is full")
            module = compile_native(graph, self._environment, options, timeout_s=timeout_s)
            request.check(module)
            if _Request.create(self._environment, plan).key != request.key:
                raise InvalidIR("native cache inputs changed during the build")
            entry = _entry(request.key, module)
            if entry.bytes > before.remaining_bytes:
                raise CapacityError("new native module exceeds cache byte budget")
            destination = self._directory / entry.key
            with tempfile.TemporaryDirectory(prefix=".pending-", dir=self._directory) as staging:
                temporary = Path(staging) / "module"
                module.write(temporary)
                if destination.exists() or destination.is_symlink():
                    raise InvalidIR("concurrent noncooperating native cache writer")
                temporary.rename(destination)
            return Compilation(entry, module, False)


@dataclass(frozen=True, slots=True)
class Specialization:
    dimensions: tuple[tuple[str, int], ...]
    entry: Entry
    hit: bool


@dataclass(frozen=True, slots=True)
class SpecializedResult:
    variant: Specialization
    result: Result


@dataclass(frozen=True, slots=True)
class Family:
    """Resolve exact runtime argument shapes to static, checked native variants."""

    template: ShapeTemplate
    cache: Cache
    options: Options = Options()

    def __post_init__(self):
        if (type(self.template) is not ShapeTemplate or type(self.cache) is not Cache
                or type(self.options) is not Options):
            raise InvalidIR("expected a template, native module cache and RV64 options")

    def warm(self, *, limit: int = 32, timeout_s: int = 120) -> Iterator[Specialization]:
        """Build a bounded grid incrementally, retaining earlier successes on a later failure."""
        for point in self.template.grid(limit=limit):
            graph = self.template.specialize(point)
            entry = self.cache.compile(graph, self.options, timeout_s=timeout_s)
            yield Specialization(tuple(sorted(point.items())), entry.entry, entry.hit)

    def run(self, session: Session, inputs: Mapping[str, Tensor], destination: str | Path | None = None,
            *, require_cached: bool = True, expected_sha256: str | None = None,
            build_timeout_s: int = 120, timeout_s: int = 120) -> SpecializedResult:
        supplied = dict(inputs)
        dimensions = self.template.match(supplied)
        graph = self.template.specialize(dimensions)
        compiled = self.cache.compile(graph, self.options, timeout_s=build_timeout_s,
                                      require_cached=require_cached, expected_sha256=expected_sha256)
        variant = Specialization(tuple(sorted(dimensions.items())), compiled.entry, compiled.hit)
        result = session.run(compiled.module, supplied, destination, timeout_s=timeout_s)
        return SpecializedResult(variant, result)
