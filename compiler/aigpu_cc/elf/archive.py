# SPDX-License-Identifier: Apache-2.0
"""Deterministic, interoperable ar libraries for compiler-generated RV64 tile executables.

Use ordinary uncompressed System V archive members with fixed metadata.
Long kernel aliases remain in a bounded JSON index. No member names or
paths from file contents are used to create local files during decoding.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import hashlib
from pathlib import Path
from types import MappingProxyType

from ..bundle import publish_new, read_file
from ..ir.codec import decode_json, encode_json
from ..ir.types import check_name, integer
from ..rv64.build import sha256
from ..rv64.elf import MAX_ELF
from ..rv64.process import Deadline
from .encoding import require
from .program import Program


FORMAT = "aigpu.rv64x.library.v1"
MAX_BYTES = 128 << 20
MAX_PROGRAMS = 64
MAX_INDEX = 128 << 10
_MAGIC = b"!<arch>\n"
_INDEX = "aigpu.idx"
_HEADER_SIZE = 60


def _header(filename, size):
    """POSIX ar header with neutral timestamp, UID, GID and ordinary file mode."""
    require(1 <= len(filename) <= 15 and "/" not in filename, "invalid member name")
    integer(size, "member size", 1, MAX_ELF)
    identifier = (filename+"/").ljust(16)
    return f"{identifier}{0:<12}{0:<6}{0:<6}{'100644':<8}{size:<10}\x60\n".encode("ascii")


def _span(size):
    return _HEADER_SIZE + size + (size & 1)


def _member(number):
    return f"k{number:03d}.elf"


def _emit(files):
    yield _MAGIC
    for name, data in files:
        yield _header(name, len(data))
        yield data
        if len(data) & 1:
            yield b"\n"


def _archive_hash(files):
    result = hashlib.sha256()
    for block in _emit(files):
        result.update(block)
    return result.hexdigest()


class _Cursor:
    """Sequential bounded member reader. Every header must match the canonical encoding."""

    def __init__(self, data):
        require(type(data) is bytes and len(data) <= MAX_BYTES and data.startswith(_MAGIC),
                "expected a bounded ar kernel library")
        self.data = data
        self.position = len(_MAGIC)

    def get(self, name, limit):
        start = self.position
        header = self.data[start:start+_HEADER_SIZE]
        require(len(header) == _HEADER_SIZE, f"{name}: incomplete member header")
        decimal = header[48:58].rstrip(b" ")
        require(decimal.isdigit(), f"{name}: expected decimal member size")
        size = integer(int(decimal), "archive member bytes", 1, limit)
        require(header == _header(name, size), f"{name}: unexpected archive header")
        end = start + _span(size)
        require(end <= len(self.data), f"{name}: truncated archive member")
        if size & 1:
            require(self.data[end-1] == 10, f"{name}: invalid archive padding")
        self.position = end
        return self.data[start+_HEADER_SIZE:start+_HEADER_SIZE+size]

    def finish(self):
        require(self.position == len(self.data), "unexpected trailing archive members")


@dataclass(frozen=True, slots=True)
class Entry:
    alias: str
    member: str
    bytes: int
    elf_sha256: str
    graph_sha256: str
    module_sha256: str

    @classmethod
    def of(cls, number, alias, program):
        return cls(alias, _member(number), len(program.data), program.digest,
                   program.graph_sha256, program.module.digest())

    def describe(self):
        return {key: getattr(self, key) for key in self.__slots__}


def _index(programs):
    rows = []
    for i, (name, program) in enumerate(programs.items()):
        rows.append(Entry.of(i, name, program))
    content = {
        "format": FORMAT,
        "entries": [row.describe() for row in rows],
        "identity_sha256": next(iter(programs.values())).module.identity.digest(),
    }
    data = encode_json(content)
    require(len(data) <= MAX_INDEX, "kernel catalog exceeds byte limit")
    return data, tuple(rows)


def _entries(raw):
    record = decode_json(raw, limit=MAX_INDEX)
    require(type(record) is dict and set(record) == {"format", "entries", "identity_sha256"}
            and record["format"] == FORMAT, "expected a versioned kernel library index")
    entries = record["entries"]
    require(type(entries) is list and 1 <= len(entries) <= MAX_PROGRAMS, "invalid program count")
    names = []
    for i, item in enumerate(entries):
        require(type(item) is dict and set(item) == set(Entry.__slots__),
                "invalid kernel library entry")
        alias = check_name(item["alias"], "kernel alias")
        require(not names or names[-1] < alias, "unordered or duplicate kernel alias")
        names.append(alias)
        require(item["member"] == _member(i), f"{alias}: unexpected archive filename")
        integer(item["bytes"], "ELF bytes", 1, MAX_ELF)
        for key in ("elf_sha256", "graph_sha256", "module_sha256"):
            require(type(item[key]) is str and len(item[key]) == 64, f"{alias}: invalid {key}")
    return tuple(Entry(**item) for item in entries)


@dataclass(frozen=True, slots=True, init=False, eq=False)
class Library:
    """One or more checked executables built for one runtime and compiler configuration."""

    programs: Mapping[str, Program] = field(repr=False)
    entries: tuple[Entry, ...]
    size: int
    digest: str
    _table: bytes = field(repr=False)

    def __init__(self, programs: Mapping[str, Program]):
        require(isinstance(programs, Mapping) and 1 <= len(programs) <= MAX_PROGRAMS,
                f"library expects 1 to {MAX_PROGRAMS} programs")
        resolved = {}
        seen = set()
        first = None
        size = len(_MAGIC)
        for name, program in programs.items():
            alias = check_name(name, "kernel alias")
            require(type(program) is Program and alias not in resolved, "expected a unique named executable")
            require(program.digest not in seen, f"{alias}: duplicate executable")
            seen.add(program.digest)
            size += _span(len(program.data))
            require(size <= MAX_BYTES, "kernel library exceeds byte limit")
            if first is None:
                first = program.module
            else:
                first.identity.compare(program.module.identity)
                require(first.records == program.module.records, f"{alias}: mixed compiler records")
            resolved[alias] = program
        ordered = MappingProxyType(dict(sorted(resolved.items())))
        table, entries = _index(ordered)
        size += _span(len(table))
        require(size <= MAX_BYTES, "kernel library exceeds byte limit")
        object.__setattr__(self, "programs", ordered)
        object.__setattr__(self, "entries", entries)
        object.__setattr__(self, "_table", table)
        object.__setattr__(self, "size", size)
        object.__setattr__(self, "digest", _archive_hash(self._files()))

    def _files(self):
        yield _INDEX, self._table
        for entry in self.entries:
            yield entry.member, self.programs[entry.alias].data

    @classmethod
    def from_files(cls, files: Mapping[str, str | Path], *, timeout_s=120):
        """Open ELF members within the aggregate archive cap and one validation deadline."""
        require(isinstance(files, Mapping) and 1 <= len(files) <= MAX_PROGRAMS,
                f"expected 1 to {MAX_PROGRAMS} ELF paths")
        deadline = Deadline.after(timeout_s)
        remaining = MAX_BYTES-len(_MAGIC)
        programs = {}
        for name, path in files.items():
            check_name(name, "kernel alias")
            require(name not in programs, "duplicate kernel alias")
            require(remaining > _HEADER_SIZE, "kernel library exceeds byte limit")
            raw = read_file(path, limit=min(MAX_ELF, remaining-_HEADER_SIZE))
            remaining -= _span(len(raw))
            program = object.__new__(Program)
            program._load(raw, None, deadline)
            programs[name] = program
        library = cls(programs)
        deadline.remaining("kernel packing")
        return library

    @classmethod
    def decode(cls, data: bytes, *, expected_sha256=None, timeout_s=120):
        """Fully validate all members before allowing selection, under one deadline."""
        deadline = Deadline.after(timeout_s)
        cursor = _Cursor(data)
        hash_value = sha256(data)
        if expected_sha256 is not None:
            require(hash_value == expected_sha256, "library differs from expected digest")
        table = cursor.get(_INDEX, MAX_INDEX)
        programs = {}
        for i, entry in enumerate(_entries(table)):
            raw = cursor.get(entry.member, entry.bytes)
            require(len(raw) == entry.bytes, f"{entry.alias}: member size mismatch")
            # Each nested record validation consumes the remaining
            # shared time allowance. There is no per-member reset.
            program = object.__new__(Program)
            program._load(raw, entry.elf_sha256, deadline)
            require(Entry.of(i, entry.alias, program) == entry, f"{entry.alias}: index disagrees with ELF")
            programs[entry.alias] = program
        cursor.finish()
        library = cls(programs)
        require(library._table == table and library.digest == hash_value, "noncanonical library index")
        deadline.remaining("library validation")
        return library

    @classmethod
    def read(cls, path: str | Path, *, expected_sha256=None, timeout_s=120):
        return cls.decode(read_file(path, limit=MAX_BYTES),
                          expected_sha256=expected_sha256, timeout_s=timeout_s)

    def encode(self):
        return b"".join(_emit(self._files()))

    def write(self, path: str | Path):
        publish_new(path, self.encode())

    def __getitem__(self, name):
        require(type(name) is str and name in self.programs, f"unknown kernel alias {name!r}")
        return self.programs[name]

    def subset(self, names):
        require(type(names) in (tuple, list) and 1 <= len(names) <= len(self.entries),
                "expected a nonempty kernel subset")
        selected = {}
        for name in names:
            value = self[name]
            require(name not in selected, f"duplicate kernel selection {name!r}")
            selected[name] = value
        return Library(selected)

    @property
    def groups(self):
        """Group schedules by the exact source graph, including all constant bytes."""
        families = {}
        for item in self.entries:
            families.setdefault(item.graph_sha256, []).append(item.alias)
        return MappingProxyType({key: tuple(names) for key, names in families.items()})

    def describe(self):
        return {
            "format": FORMAT, "library_sha256": self.digest, "bytes": self.size,
            "groups": dict(self.groups), "index": decode_json(self._table, limit=MAX_INDEX),
            "programs": {name: p.describe() for name, p in self.programs.items()},
        }
