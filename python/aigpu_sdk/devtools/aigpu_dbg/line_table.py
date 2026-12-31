# SPDX-License-Identifier: Apache-2.0
"""DWARF 2–5 address/line programs for linked RISC-V code."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property
from pathlib import PurePosixPath

from .binary import Cursor, require
from .intervals import Index, Interval

MAX_FILES = 262144
MAX_ROWS = 2000000
MAX_UNITS = 131072
MAX_OPS = 16000000


@dataclass(frozen=True, slots=True)
class File:
    name: str
    directory: int
    timestamp: int = 0
    size: int = 0
    md5: bytes | None = None


@dataclass(frozen=True, slots=True)
class Location:
    file: str
    line: int
    column: int
    discriminator: int
    is_statement: bool
    basic_block: bool
    prologue_end: bool
    epilogue_begin: bool
    isa: int
    unit: int

    def __str__(self):
        col = f":{self.column}" if self.column else ""
        return f"{self.file}:{self.line}{col}"


@dataclass(frozen=True, slots=True)
class Unit:
    offset: int
    version: int
    width: int
    directories: tuple[str, ...]
    files: tuple[File, ...]
    low: int | None
    high: int | None
    row_count: int


@dataclass(slots=True)
class State:
    statement: bool
    address: int = 0
    op_index: int = 0
    file: int = 1
    line: int = 1
    column: int = 0
    discriminator: int = 0
    basic_block: bool = False
    prologue_end: bool = False
    epilogue_begin: bool = False
    isa: int = 0

    def clear_flags(self):
        self.discriminator = 0
        self.basic_block = False
        self.prologue_end = False
        self.epilogue_begin = False


class Program:
    def __init__(self, parent, offset, unit, offset_size):
        self.parent = parent
        self.offset = offset
        self.offset_size = offset_size
        self.version = unit.u16()
        require(2 <= self.version <= 5, f"unsupported DWARF line version {self.version}")
        self.width = parent.image.width
        if self.version == 5:
            self.width = unit.u8()
            require(self.width == parent.image.width, "DWARF address size differs from ELF")
            require(unit.u8() == 0, "segmented DWARF addresses are unsupported")
        header_size = unit.uint(offset_size)
        self._parse_header(unit.child(header_size, "line header"))
        self.program = unit
        self._next = None
        self._count = 0
        self._low = self._high = None
        self._reset()

    def _read_form(self, data, form):
        if form == 0x08:
            return data.string()
        if form == 0x0e:
            return self.parent.strings.string_at(data.uint(self.offset_size))
        if form == 0x1f:
            return self.parent.line_strings.string_at(data.uint(self.offset_size))
        if form == 0x0f:
            return data.uleb()
        if form == 0x0d:
            return data.sleb()
        if form == 0x1e:
            return bytes(data.take(16))
        if form in (0x0b, 0x05, 0x06, 0x07, 0x0c):
            return data.uint({0x0b: 1, 0x05: 2, 0x06: 4, 0x07: 8, 0x0c: 1}[form])
        if form in (0x03, 0x04, 0x09, 0x0a):
            size = data.uleb() if form == 0x09 else data.uint({3: 2, 4: 4, 10: 1}[form])
            data.advance(size)
            return None
        if form == 0x19:
            return True
        raise data.error(f"unsupported DWARF line form 0x{form:x}")

    def _formats(self, header):
        formats = [(header.uleb(), header.uleb()) for _ in range(header.u8())]
        require(len(set(key for key, _ in formats)) == len(formats),
                "duplicate DWARF path attribute")
        return tuple(formats)

    def _entry(self, header, formats):
        fields = {key: self._read_form(header, form) for key, form in formats}
        require(isinstance(fields.get(1), str), "missing DWARF path")
        for key in (2, 3, 4):
            require(type(fields.get(key, 0)) is int and fields.get(key, 0) >= 0,
                    "invalid directory, timestamp or file size")
        require(5 not in fields or isinstance(fields[5], bytes), "invalid file MD5")
        self.parent.remaining_text -= len(fields[1])
        require(self.parent.remaining_text >= 0, "DWARF path budget exceeded")
        return File(fields[1], fields.get(2, 0), fields.get(3, 0), fields.get(4, 0), fields.get(5))

    def _v5_table(self, header):
        formats = self._formats(header)
        count = header.uleb()
        self.parent.reserve_files(count)
        return formats, [self._entry(header, formats) for _ in range(count)]

    def _old_file(self, header):
        name = header.string()
        if not name:
            return None
        self.parent.reserve_files(1)
        return File(name, header.uleb(), header.uleb(), header.uleb())

    def _parse_header(self, header):
        self.scale = header.u8()
        self.ops = header.u8() if self.version >= 4 else 1
        self.initial_statement = bool(header.u8())
        self.line_base, = header.unpack("b")
        self.line_range = header.u8()
        self.opcode_base = header.u8()
        require(self.scale and self.ops and self.line_range and self.opcode_base,
                "invalid line machine parameters")
        self.operands = (0, *header.take(self.opcode_base - 1))
        if self.version >= 5:
            _, directories = self._v5_table(header)
            self.directories = [entry.name for entry in directories]
            self.formats, self.files = self._v5_table(header)
        else:
            self.directories = [""]
            while True:
                directory = header.string()
                if not directory:
                    break
                self.parent.reserve_files(1)
                self.directories.append(directory)
            self.files = [File("", 0)]
            while (entry := self._old_file(header)) is not None:
                self.files.append(entry)
        require(header.remaining == 0, "unconsumed DWARF line header data")
        self.paths = {}

    def path(self, index):
        if index in self.paths:
            return self.paths[index]
        require(0 <= index < len(self.files), f"unknown DWARF file number {index}")
        file = self.files[index]
        name = PurePosixPath(file.name)
        if not name.is_absolute() and self.directories:
            require(file.directory < len(self.directories), "unknown DWARF directory number")
            directory = PurePosixPath(self.directories[file.directory])
            if not directory.is_absolute() and file.directory and self.version >= 5:
                directory = PurePosixPath(self.directories[0]) / directory
            name = directory / name
        self.paths[index] = str(name) if file.name else "??"
        return self.paths[index]

    def _reset(self):
        self.state = State(self.initial_statement)
        self._next = None

    def _addr(self, amount):
        s = self.state
        whole, s.op_index = divmod(s.op_index + amount, self.ops)
        s.address += self.scale * whole
        require(s.address < self.parent.image.limit, "line address overflow")

    def _emit(self, last=False):
        s = self.state
        address = s.address + self.parent.image.bias
        require(address <= self.parent.image.limit, "relocated line address overflow")
        if self._next is not None:
            start, location = self._next
            require(start <= address, "non-monotonic line sequence")
            if start != address:
                self.parent.rows.append(Interval(start, address, location))
                self._count += 1
                self._low = start if self._low is None else min(start, self._low)
                self._high = address if self._high is None else max(address, self._high)
        if last:
            self._reset()
            return
        require(s.line >= 0, "negative DWARF source line")
        self._next = (address, Location(
            self.path(s.file), s.line, s.column, s.discriminator, s.statement, s.basic_block,
            s.prologue_end, s.epilogue_begin, s.isa, self.offset))
        self.parent.reserve_row()
        s.clear_flags()

    def _extended(self):
        data = self.program
        ext = data.child(data.uleb(), "extended line opcode")
        op = ext.u8()
        if op == 1:
            self._emit(last=True)
        elif op == 2:
            self.state.address = ext.uint(self.width)
            self.state.op_index = 0
        elif op == 3:
            if self.version < 5:
                file = self._old_file(ext)
                require(file is not None, "missing file definition")
            else:
                self.parent.reserve_files(1)
                file = self._entry(ext, self.formats)
            self.files.append(file)
        elif op == 4:
            self.state.discriminator = ext.uleb()
        else:
            return
        require(ext.remaining == 0, "extended line opcode length mismatch")

    def _step(self):
        s = self.state
        data = self.program
        op = data.u8()
        if op == 0:
            self._extended()
        elif op >= self.opcode_base:
            adjusted = op - self.opcode_base
            self._addr(adjusted // self.line_range)
            s.line += self.line_base + adjusted % self.line_range
            self._emit()
        elif op == 1:
            self._emit()
        elif op == 2:
            self._addr(data.uleb())
        elif op == 3:
            s.line += data.sleb()
        elif op == 4:
            s.file = data.uleb()
        elif op == 5:
            s.column = data.uleb()
        elif op == 6:
            s.statement = not s.statement
        elif op == 7:
            s.basic_block = True
        elif op == 8:
            self._addr((255 - self.opcode_base) // self.line_range)
        elif op == 9:
            s.address += data.u16()
            s.op_index = 0
        elif op == 10:
            s.prologue_end = True
        elif op == 11:
            s.epilogue_begin = True
        elif op == 12:
            s.isa = data.uleb()
        else:
            for _ in range(self.operands[op]):
                data.uleb()

    def run(self):
        while self.program.remaining:
            self.parent.operations += 1
            require(self.parent.operations <= MAX_OPS, "DWARF opcode budget exceeded")
            self._step()
        require(self._next is None, "line program missing end_sequence")
        return Unit(self.offset, self.version, self.width, tuple(self.directories),
                    tuple(self.files), self._low, self._high, self._count)


class Lines:
    def __init__(self, image):
        self.image = image
        self.strings = Cursor(image.debug_section(".debug_str"), label=".debug_str")
        self.line_strings = Cursor(image.debug_section(".debug_line_str"), label=".debug_line_str")
        self.file_count = self.operations = self.emitted = 0
        self.remaining_text = 64 << 20
        self.rows = []
        units = []
        data = Cursor(image.debug_section(".debug_line"), label=".debug_line")
        while data.remaining:
            offset = data.pos
            length, offset_size = data.initial_length()
            require(len(units) < MAX_UNITS, "too many DWARF line units")
            program = Program(self, offset, data.child(length, f"line unit 0x{offset:x}"), offset_size)
            units.append(program.run())
        self.units = tuple(units)
        self.rows = tuple(self.rows)
        self.index = Index(self.rows)

    def reserve_row(self):
        self.emitted += 1
        require(self.emitted <= MAX_ROWS, "DWARF line row limit exceeded")

    def reserve_files(self, count):
        self.file_count += count
        require(self.file_count <= MAX_FILES, "DWARF source file limit exceeded")

    def lookup(self, address):
        row = min(self.index.at(address), default=None,
                  key=lambda item: (item.size, not item.value.is_statement, item.value.unit))
        return row.value if row else None

    @cached_property
    def reverse(self):
        lookup = defaultdict(list)
        for row in self.rows:
            lookup[row.value.file, row.value.line].append(row)
        return dict(lookup)

    def find(self, filename, line, *, statements_only=False):
        require(bool(filename) and line > 0, "invalid source position")
        direct = self.reverse.get((filename, line))
        if direct is None:
            matches = [(path, rows) for (path, number), rows in self.reverse.items()
                       if number == line and PurePosixPath(path).name == filename]
            require(len(matches) <= 1, f"ambiguous source file {filename!r}")
            direct = matches[0][1] if matches else ()
        return tuple(sorted((row for row in direct if not statements_only or row.value.is_statement),
                            key=lambda item: item.start))
