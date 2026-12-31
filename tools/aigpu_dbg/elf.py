# SPDX-License-Identifier: Apache-2.0
"""RISC-V ELF program images, symbol extents and virtual address translation."""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass, replace
from functools import cached_property
from hashlib import sha256
from pathlib import Path

from .binary import Cursor, DebugError, inflate, read_bytes, require
from .intervals import Index, Interval, Ranges

SHT_NULL = 0
SHT_PROGBITS = 1
SHT_SYMTAB = 2
SHT_STRTAB = 3
SHT_NOTE = 7
SHT_NOBITS = 8
SHT_DYNSYM = 11
SHT_SYMTAB_SHNDX = 18
SHF_ALLOC = 2
SHF_EXEC = 4
SHF_COMPRESSED = 1 << 11
SHN_XINDEX = 0xffff
SHN_ABS = 0xfff1
PT_LOAD = 1
PT_NOTE = 4
EM_RISCV = 243
ET_EXEC = 2
ET_DYN = 3
STT_FUNC = 2
STT_OBJECT = 1
STT_NOTYPE = 0
MAX_SECTIONS = 262144
MAX_SYMBOLS = 1 << 21
DEBUG_BUDGET = 256 << 20


@dataclass(frozen=True, slots=True)
class Section:
    index: int
    name_offset: int
    kind: int
    flags: int
    address: int
    offset: int
    size: int
    link: int
    info: int
    alignment: int
    entry_size: int
    name: str = ""

    @property
    def allocated(self):
        return bool(self.flags & SHF_ALLOC)

    @property
    def executable(self):
        return bool(self.flags & SHF_EXEC)

    @property
    def end(self):
        return self.address + self.size


@dataclass(frozen=True, slots=True)
class Segment:
    kind: int
    flags: int
    offset: int
    address: int
    physical: int
    file_size: int
    size: int
    alignment: int

    @property
    def permissions(self):
        return "".join(ch if self.flags & bit else "-" for ch, bit in zip("rwx", (4, 2, 1)))

    @property
    def end(self):
        return self.address + self.size


@dataclass(frozen=True, slots=True)
class Symbol:
    name: str
    address: int
    size: int
    section: int
    kind: int
    binding: int
    visibility: int

    @property
    def function(self):
        return self.kind == STT_FUNC

    @property
    def object(self):
        return self.kind == STT_OBJECT

    @property
    def kind_name(self):
        return {0: "label", 1: "object", 2: "function", 3: "section", 4: "file",
                6: "tls", 10: "resolver"}.get(self.kind, str(self.kind))

    def describe(self, pc):
        require(pc >= self.address, "address before symbol")
        offset = pc - self.address
        return self.name if not offset else f"{self.name}+0x{offset:x}"


class Image:
    """A linked, little-endian RISC-V executable with an optional runtime slide."""

    def __init__(self, data, *, path=None, bias=0):
        self.path = Path(path) if path is not None else None
        self.data = bytes(data)
        self.digest = sha256(self.data).hexdigest()
        self.bias = bias
        self._decoded = {}
        self._budget = DEBUG_BUDGET
        self._names_left = 64 << 20
        header = Cursor(self.data, label="ELF header")
        ident = bytes(header.take(16))
        require(ident[:4] == b"\x7fELF", "missing ELF signature")
        require(ident[4] in (1, 2), "unknown ELF class")
        require(ident[5] == 1 and ident[6] == 1, "need little-endian ELF version 1")
        self.bits = 32 if ident[4] == 1 else 64
        self.width = self.bits // 8
        self.limit = 1 << self.bits
        require(type(bias) is int and 0 <= bias < self.limit, "invalid load bias")
        fmt = "HHIIIIIHHHHHH" if self.bits == 32 else "HHIQQQIHHHHHH"
        (self.kind, machine, version, self.entry, phoff, shoff, self.flags,
         ehsize, phsize, phnum, shsize, shnum, names) = header.unpack(fmt)
        require(version == 1 and machine == EM_RISCV, "expected a RISC-V ELF image")
        require(self.kind in (ET_EXEC, ET_DYN), "expected a linked executable or shared object")
        require(ehsize == header.pos, "unexpected ELF header size")
        self.entry += self.bias
        require(self.entry < self.limit, "relocated entry point overflows")
        if shoff:
            require(shsize == (40 if self.bits == 32 else 64), "incorrect section header stride")
            zero = self._section_header(shoff, 0)
            require(zero.kind == SHT_NULL, "section zero is not null")
            if shnum == 0:
                shnum = zero.size
            if names == SHN_XINDEX:
                names = zero.link
            if phnum == 0xffff:
                phnum = zero.info
            require(0 < shnum <= MAX_SECTIONS, "invalid section count")
        else:
            require(shnum == 0 and names == 0, "section headers missing")
        require(phnum <= MAX_SECTIONS, "too many program headers")
        if phnum:
            require(phoff and phsize == (32 if self.bits == 32 else 56), "invalid program table")
        self.segments = tuple(self._segment(phoff + i * phsize) for i in range(phnum))
        self.loads = tuple(sorted((s for s in self.segments if s.kind == PT_LOAD and s.size),
                                  key=lambda s: s.address))
        self.load_map = Index(Interval(s.address, s.end, s) for s in self.loads)
        self.executable = Ranges((s.address, s.end) for s in self.loads if s.flags & 1)
        sections = [self._section_header(shoff + i * shsize, i) for i in range(shnum)]
        if names:
            require(names < shnum and sections[names].kind == SHT_STRTAB,
                    "invalid section name table")
            table = self._strings(sections[names])
            for i, section in enumerate(sections):
                name = self._name(table, section.name_offset)
                sections[i] = replace(section, name=name)
        self.sections = tuple(sections)
        self._by_name = defaultdict(list)
        for section in sections:
            self._by_name[section.name].append(section)
        self.section_map = Index(Interval(s.address, s.end, s) for s in sections
                                 if s.allocated and s.size and s.index)

    @classmethod
    def open(cls, path, *, bias=0):
        return cls(read_bytes(path), path=path, bias=bias)

    def _section_header(self, offset, index):
        reader = Cursor(self.data, start=offset, label=f"section {index} header")
        fmt = "IIIIIIIIII" if self.bits == 32 else "IIQQQQIIQQ"
        section = Section(index, *reader.unpack(fmt))
        if index:
            if section.kind != SHT_NOBITS:
                self._slice(section.offset, section.size)
            if section.allocated:
                require(section.end + self.bias <= self.limit, "section address overflow")
                section = replace(section, address=section.address + self.bias)
            align = section.alignment
            require(not align or not align & (align - 1), "invalid section alignment")
        return section

    def _segment(self, offset):
        row = Cursor(self.data, start=offset, label="program header")
        if self.bits == 32:
            kind, pos, address, physical, file_size, size, flags, alignment = row.unpack("IIIIIIII")
            segment = Segment(kind, flags, pos, address, physical, file_size, size, alignment)
        else:
            segment = Segment(*row.unpack("IIQQQQQQ"))
        self._slice(segment.offset, segment.file_size)
        if segment.kind == PT_LOAD:
            require(segment.file_size <= segment.size, "segment has more data than memory")
            require(segment.end + self.bias <= self.limit, "segment address overflow")
            align = segment.alignment
            if align > 1:
                require(not align & (align - 1), "invalid segment alignment")
                require((segment.address - segment.offset) % align == 0,
                        "inconsistent segment alignment")
            segment = replace(segment, address=segment.address + self.bias)
        return segment

    def _slice(self, start, size):
        require(0 <= start <= start + size <= len(self.data), "ELF region outside file")
        return memoryview(self.data)[start:start + size]

    def _name(self, table, offset):
        value = table.string_at(offset)
        self._names_left -= len(value)
        require(self._names_left >= 0, "ELF name expansion limit exceeded")
        return value

    def _strings(self, section):
        require(section.kind == SHT_STRTAB, "invalid string table reference")
        raw = self.contents(section)
        require(raw and raw[0] == raw[-1] == 0, "malformed ELF string table")
        return Cursor(raw, label="string table")

    def section(self, name):
        candidates = self._by_name.get(name, ())
        require(len(candidates) <= 1, f"ambiguous ELF section {name!r}")
        return candidates[0] if candidates else None

    def contents(self, section):
        require(section.kind not in (SHT_NOBITS, SHT_NULL), "section has no file data")
        if section.index in self._decoded:
            return self._decoded[section.index]
        raw = self._slice(section.offset, section.size)
        if section.flags & SHF_COMPRESSED:
            require(not section.allocated, "compressed allocatable section")
            reader = Cursor(raw, label=section.name)
            require(reader.u32() == 1, "only zlib ELF compression is supported")
            if self.bits == 64:
                require(reader.u32() == 0, "reserved ELF compression field")
            size = reader.uint(self.width)
            reader.uint(self.width)
        elif section.name.startswith(".zdebug_"):
            reader = Cursor(raw, order=">", label=section.name)
            require(reader.take(4) == b"ZLIB", "unknown legacy section compression")
            size = reader.u64()
        else:
            return raw
        data = inflate(reader.take(reader.remaining), size, self._budget)
        self._budget -= size
        self._decoded[section.index] = data
        return data

    def debug_section(self, name):
        require(name.startswith(".debug_"), "expected a debug section name")
        section = self.section(name) or self.section(".z" + name[1:])
        return b"" if section is None else self.contents(section)

    def read(self, address, size, *, permissions=0):
        require(0 <= size <= 64 << 20, "invalid image read size")
        require(0 <= address <= address + size <= self.limit, "address outside image width")
        stop = address + size
        output = bytearray()
        while address < stop:
            matches = list(self.load_map.at(address))
            require(len(matches) == 1, f"missing or overlapping segment at 0x{address:x}")
            segment = matches[0].value
            require(segment.flags & permissions == permissions, "ELF permission mismatch")
            end = min(stop, segment.end)
            for item in self.load_map.overlapping(address, end):
                require(item.value is segment, "overlapping load segments")
            offset = address - segment.address
            stored = min(end - address, max(0, segment.file_size - offset))
            if stored:
                output.extend(self._slice(segment.offset + offset, stored))
            output.extend(bytes(end - address - stored))
            address = end
        return bytes(output)

    @cached_property
    def build_id(self):
        for segment in self.segments:
            if segment.kind != PT_NOTE:
                continue
            reader = Cursor(self._slice(segment.offset, segment.file_size), label="ELF note")
            while reader.remaining >= 12:
                namesz, descsz, kind = reader.unpack("III")
                name = bytes(reader.take((namesz + 3) & ~3))[:namesz]
                desc = reader.take((descsz + 3) & ~3)[:descsz]
                if kind == 3 and name == b"GNU\0":
                    return desc.hex()
        return None

    def _read_symbols(self, section):
        expected = 16 if self.bits == 32 else 24
        require(section.entry_size == expected, "invalid ELF symbol record width")
        require(section.link < len(self.sections), "invalid symbol string table link")
        names = self._strings(self.sections[section.link])
        data = Cursor(self.contents(section), label=section.name)
        require(data.remaining % expected == 0, "partial ELF symbol")
        count = data.remaining // expected
        require(count <= MAX_SYMBOLS, "too many ELF symbols")
        extra = [s for s in self.sections if s.kind == SHT_SYMTAB_SHNDX and s.link == section.index]
        require(len(extra) < 2, "duplicate extended symbol index")
        indices = Cursor(self.contents(extra[0])) if extra else None
        if indices:
            require(indices.remaining == 4 * count, "extended symbol count mismatch")
        for i in range(count):
            if self.bits == 32:
                name, value, size, info, other, index = data.unpack("IIIBBH")
            else:
                name, info, other, index, value, size = data.unpack("IBBHQQ")
            if index == SHN_XINDEX:
                require(indices is not None, "missing extended symbol index")
                indices.seek(i * 4)
                index = indices.u32()
            if not name or not index or index == 0xfff2:
                continue
            if index != SHN_ABS:
                require(index < len(self.sections), "invalid symbol section")
                owner = self.sections[index]
                if not owner.allocated:
                    continue
                value += self.bias
            require(value < self.limit and value + size <= self.limit, "symbol address overflow")
            yield Symbol(self._name(names, name), value, size, index, info & 15, info >> 4, other & 3)

    @cached_property
    def symbols(self):
        unique = {}
        for table in self.sections:
            if table.kind in (SHT_SYMTAB, SHT_DYNSYM):
                for symbol in self._read_symbols(table):
                    unique[symbol] = None
                    require(len(unique) <= MAX_SYMBOLS, "too many symbols across ELF tables")
        return tuple(sorted(unique, key=lambda s: (s.address, s.name, s.kind, s.size)))

    @cached_property
    def symbol_map(self):
        extents = []
        starts = defaultdict(list)
        for symbol in self.symbols:
            if symbol.function:
                starts[symbol.section].append(symbol.address)
        for symbol in self.symbols:
            if symbol.kind not in (STT_NOTYPE, STT_FUNC, STT_OBJECT):
                continue
            stop = symbol.address + max(symbol.size, 1)
            if symbol.function and not symbol.size and symbol.section != SHN_ABS:
                addresses = starts[symbol.section]
                i = bisect_right(addresses, symbol.address)
                ceiling = self.sections[symbol.section].end
                if i < len(addresses):
                    ceiling = min(ceiling, addresses[i])
                stop = max(stop, ceiling)
            extents.append(Interval(symbol.address, stop, symbol))
        return Index(extents)

    def locate(self, address, *, functions=False):
        candidates = (item for item in self.symbol_map.at(address)
                      if not functions or item.value.function)
        best = min(candidates, default=None, key=lambda item: (
            not item.value.function, item.value.binding == 0, item.size, item.value.name))
        return best.value if best else None

    @cached_property
    def names(self):
        by_name = defaultdict(list)
        for symbol in self.symbols:
            by_name[symbol.name].append(symbol)
        return dict(by_name)

    def resolve(self, expression):
        if type(expression) is int:
            address = expression
        else:
            require(isinstance(expression, str) and expression, "invalid address expression")
            try:
                address = int(expression, 0)
            except ValueError:
                name = expression
                offset = 0
                if name not in self.names:
                    mark = max(name.rfind("+"), name.rfind("-"))
                    if mark > 0:
                        try:
                            offset = int(name[mark:], 0)
                        except ValueError as exc:
                            raise DebugError(f"invalid symbol offset in {name!r}") from exc
                        name = name[:mark]
                values = {s.address for s in self.names.get(name, ())}
                require(len(values) == 1, f"unknown or ambiguous symbol {name!r}")
                address = values.pop() + offset
        require(0 <= address < self.limit, "address out of range")
        return address
