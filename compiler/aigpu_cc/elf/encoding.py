# SPDX-License-Identifier: Apache-2.0
"""Emit and locate the sections of statically linked AIGPU device executables.

The source addresses and initialized bytes have already been linked.
Changing file offsets is permitted. Moving a virtual address, changing
a launch alias, or extending the initialized region would change the
runtime contract and is rejected on the independent readback pass.
"""

from __future__ import annotations

from dataclasses import dataclass
from struct import Struct
from types import MappingProxyType
from typing import Mapping

from ..ir import InvalidIR
from ..ir.types import integer
from ..rv64.elf import (
    Contents, MAX_ELF, STARTUP, _HEADER, _NOBITS, _PROGBITS, _PROGRAM, _SECTION,
    _STRTAB, _SYMBOL, _SYMTAB, _extent, _name,
)


IDENT = b"\x7fELF\x02\x01\x01" + bytes(9)
NOTE = ".note.aigpu"
NAMES = ".shstrtab"
STRINGS = ".strtab"
SYMBOLS = ".symtab"
NOTE_TYPE = 0xA1000001
NOTE_OWNER = b"AIGPU\0"
LOAD_ALIGNMENT = 64
MAX_SECTIONS = 192
ABSOLUTE = 0xFFF1
_DESCRIPTION = Struct("<III")


def require(test, reason):
    if not test:
        raise InvalidIR("device executable: "+reason)


def _aligned(length: int, alignment: int) -> int:
    return (length+alignment-1) & -alignment


def note(description: bytes) -> bytes:
    """A single ELF note, with independent four-byte name and descriptor alignment."""
    require(type(description) is bytes and bool(description), "empty device note")
    header = _DESCRIPTION.pack(len(NOTE_OWNER), len(description), NOTE_TYPE)
    return header+NOTE_OWNER+bytes(-len(NOTE_OWNER) % 4)+description+bytes(-len(description) % 4)


def read_note(data: bytes) -> bytes:
    require(type(data) is bytes and len(data) >= _DESCRIPTION.size, "truncated note")
    namesz, descsz, tag = _DESCRIPTION.unpack_from(data)
    require(namesz == len(NOTE_OWNER) and tag == NOTE_TYPE, "unexpected note owner or type")
    start = _DESCRIPTION.size + _aligned(namesz, 4)
    value = _extent(data, start, descsz, "device note")
    require(note(value) == data, "noncanonical note data or padding")
    return value


@dataclass(frozen=True, slots=True)
class Region:
    """One ELF section. Byte ranges are half-open and relative to the file."""

    index: int
    name: str
    kind: int
    flags: int
    address: int
    offset: int
    size: int
    alignment: int

    @property
    def file_bytes(self):
        return 0 if self.kind == _NOBITS else self.size

    @property
    def loadable(self):
        return bool(self.flags & 2)

    @property
    def executable(self):
        return bool(self.flags & 4)

    def describe(self):
        return {
            "index": self.index, "name": self.name, "type": self.kind,
            "flags": self.flags, "address": self.address, "offset": self.offset,
            "bytes": self.file_bytes, "size": self.size, "alignment": self.alignment,
            "allocated": self.loadable, "executable": self.executable,
        }


@dataclass(frozen=True, slots=True, init=False)
class Directory:
    """Locate initialized sections of a compact RV64 executable.

    This view checks physical extents before reading application records.
    The loader separately validates virtual addresses, segments, symbols,
    instruction inventory and the exact canonical file encoding.
    """

    regions: Mapping[str, Region]
    _payload: bytes

    def __init__(self, data: bytes):
        require(type(data) is bytes and _HEADER.size <= len(data) <= MAX_ELF, "invalid file size")
        header = _HEADER.unpack_from(data)
        require(header[:5] == (IDENT, 2, 243, 1, STARTUP), "expected little-endian RV64 tile ELF")
        ph, sh, flags, size, phsize, nph, shsize, nsh, names = header[5:]
        require(flags == 4 and size == _HEADER.size, "unexpected ABI or header length")
        require(ph == size and phsize == _PROGRAM.size and 1 <= nph <= 64, "invalid segment table")
        head_end = ph+nph*phsize
        require(sh % 8 == 0 and head_end <= sh and shsize == _SECTION.size, "invalid section directory")
        require(1 < nsh <= MAX_SECTIONS and names == nsh-1 and sh+nsh*shsize == len(data),
                "unexpected section count, name table or trailing data")
        rows = tuple(_SECTION.iter_unpack(memoryview(data)[sh:]))
        require(not any(rows[0]), "nonempty null section")
        key, kind, mode, address, offset, length, *_ = rows[names]
        require((kind, mode, address) == (_STRTAB, 0, 0) and 0 < length <= 65536,
                "invalid section name table")
        strings = _extent(data, offset, length, "name table")
        require(strings[0] == 0 and _name(strings, key) == NAMES, "missing section name")
        regions = {}
        spans = []
        for index, row in enumerate(rows[1:], 1):
            key, kind, mode, address, pos, length, _, _, alignment, _ = row
            label = _name(strings, key)
            require(label and label not in regions, "empty or duplicate section name")
            require(kind in (_PROGBITS, _SYMTAB, _STRTAB, 7, _NOBITS), f"{label}: unsupported section")
            require(0 < alignment <= LOAD_ALIGNMENT and not alignment & (alignment-1)
                    and pos % alignment == 0, f"{label}: invalid alignment")
            region = Region(index, label, kind, mode, address, pos, length, alignment)
            require(head_end <= pos and pos + region.file_bytes <= sh,
                    f"{label}: file extent outside section data")
            if region.file_bytes:
                spans.append((pos, pos + region.file_bytes))
            regions[label] = region
        spans.sort()
        for left, right in zip(spans, spans[1:]):
            require(left[1] <= right[0], "overlapping initialized sections")
        object.__setattr__(self, "_payload", data)
        object.__setattr__(self, "regions", MappingProxyType(regions))

    def read(self, name: str, *, limit=MAX_ELF) -> bytes:
        require(type(name) is str and name in self.regions, f"missing section {name!r}")
        section = self.regions[name]
        require(section.kind != _NOBITS, f"{name}: no file payload")
        require(section.size <= integer(limit, "section limit", 0, MAX_ELF), f"{name}: section byte limit")
        return self._payload[section.offset:section.offset+section.size]

    def metadata(self, name: str, *, limit=MAX_ELF) -> bytes:
        data = self.read(name, limit=limit)
        region = self.regions[name]
        require(region.flags == 0 and region.address == 0 and region.kind == (7 if name == NOTE else _PROGBITS),
                f"{name}: expected a non-loaded record")
        return read_note(data) if name == NOTE else data

    def describe(self):
        return [region.describe() for region in self.regions.values()]


class _Strings:
    """Intern names in first-use order, retaining the mandatory empty string."""

    def __init__(self):
        self.values = bytearray(b"\0")
        self.names = {"": 0}

    def offset(self, name):
        if name not in self.names:
            value = name.encode("ascii")
            require(b"\0" not in value and len(value) <= 1024, "invalid ELF string")
            self.names[name] = len(self.values)
            self.values.extend(value+b"\0")
        return self.names[name]


class _Writer:
    def __init__(self, loads):
        count = integer(loads, "number of LOAD segments", 1, 64)
        self.data = bytearray(_HEADER.size+count*_PROGRAM.size)
        self.segments = []
        self.rows = [bytes(_SECTION.size)]
        self.names = _Strings()
        self.symbols = bytearray(_SYMBOL.size)
        self.strings = _Strings()
        self.code = []

    def _extend(self, data):
        require(len(self.data)+len(data) <= MAX_ELF, "serialized image exceeds ELF byte limit")
        self.data.extend(data)

    def _section(self, name, kind, pos, size, *, flags=0, addr=0, align=1, link=0, info=0, record=0):
        require(name not in self.names.names and len(self.rows) < MAX_SECTIONS, "invalid section layout")
        offset = self.names.offset(name)
        self.rows.append(_SECTION.pack(offset, kind, flags, addr, pos, size, link, info, align, record))
        return len(self.rows)-1

    def segment(self, region, payload):
        """Materialize initialized bytes at their exact relative addresses."""
        index = len(self.segments)
        position = region.address-STARTUP
        require(position >= 0, "negative segment offset")
        data = payload[position:position+region.file_bytes]
        self._extend(bytes((region.address-len(self.data)) % LOAD_ALIGNMENT))
        pos = len(self.data)
        self.segments.append(_PROGRAM.pack(1, region.flags, pos, region.address, region.address,
                                           len(data), region.memory_bytes, LOAD_ALIGNMENT))
        flags = 2 | ((region.flags & 1) << 2) | ((region.flags & 2) >> 1)
        if data:
            base = ".text" if region.flags & 1 else ".data" if region.flags & 2 else ".rodata"
            name = base if not any(key.startswith(base) for key in self.names.names) else f"{base}.{index}"
            align = 4 if region.address % 4 == 0 else 1
            section = self._section(name, _PROGBITS, pos, len(data), flags=flags, addr=region.address, align=align)
            if region.flags & 1:
                self.code.append((region.address, region.address+len(data), section))
            self._extend(data)
        extra = region.memory_bytes-len(data)
        if extra:
            self._section(f".bss.{index}", _NOBITS, len(self.data), extra, flags=flags,
                          addr=region.address+len(data))

    def _reference(self, pc, length):
        for lo, hi, section in self.code:
            if lo <= pc and pc+length <= hi:
                return section
        raise InvalidIR(f"device executable: symbol at {pc:#x} has no executable section")

    def _symbol(self, label, section, kind, address, length=0):
        offset = self.strings.offset(label)
        self.symbols.extend(_SYMBOL.pack(offset, 0x10 | kind, 0, section, address, length))

    def exports(self, image):
        start = self._reference(STARTUP, 4)
        self._symbol("_start", start, 2, STARTUP)
        self._symbol("__vx_cta_entry", start, 2, STARTUP)
        self._symbol("_edata", ABSOLUTE, 0, STARTUP+len(image.payload))
        self._symbol("_end", ABSOLUTE, 0, image.end)
        for entry in image.exports:
            section = self._reference(entry.pc, entry.size)
            self._symbol(entry.name, section, 2, entry.pc, entry.size)
            self._symbol("__vx_kentry_"+entry.name, section, 2, entry.pc, entry.size)

    def record(self, name, data, *, kind=_PROGBITS, align=1, **kwargs):
        self._extend(bytes(-len(self.data) % align))
        self._section(name, kind, len(self.data), len(data), align=align, **kwargs)
        self._extend(data)

    def finish(self):
        self.record(SYMBOLS, self.symbols, kind=_SYMTAB, align=8, link=len(self.rows)+1,
                    info=1, record=_SYMBOL.size)
        self.record(STRINGS, self.strings.values, kind=_STRTAB)
        offset = self.names.offset(NAMES)
        self.rows.append(_SECTION.pack(offset, _STRTAB, 0, 0, len(self.data), len(self.names.values), 0, 0, 1, 0))
        self._extend(self.names.values)
        self._extend(bytes(-len(self.data) % 8))
        count = len(self.rows)
        require(count <= MAX_SECTIONS, "too many ELF sections")
        header = _HEADER.pack(IDENT, 2, 243, 1, STARTUP, _HEADER.size, len(self.data), 4,
                              _HEADER.size, _PROGRAM.size, len(self.segments), _SECTION.size, count, count-1)
        self.data[:_HEADER.size + len(self.segments)*_PROGRAM.size] = header+b"".join(self.segments)
        self._extend(b"".join(self.rows))
        return bytes(self.data)


def emit(image: Contents, description: bytes, fields: Mapping[str, bytes]) -> bytes:
    """Encode a compact ELF64 file with byte-identical Vortex code and data."""
    require(type(image) is Contents, "expected a resolved Vortex application")
    require(isinstance(fields, Mapping) and len(fields) <= 32, "invalid application field table")
    writer = _Writer(len(image.segments))
    for segment in image.segments:
        writer.segment(segment, image.payload)
    writer.exports(image)
    writer.record(NOTE, note(description), kind=7, align=4)
    for label in sorted(fields):
        data = fields[label]
        require(type(label) is str and label.startswith(".aigpu.") and type(data) is bytes,
                "expected named device record bytes")
        writer.record(label, data, align=8)
    return writer.finish()
