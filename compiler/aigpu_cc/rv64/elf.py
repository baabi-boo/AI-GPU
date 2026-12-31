# SPDX-License-Identifier: Apache-2.0
"""Read Vortex ELF64 images and independently reconstruct their flat launch payloads."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
from struct import Struct

from ..ir import InvalidIR
from .plan import MAX_STAGES


MAX_IMAGE = 32 << 20
MAX_ELF = 64 << 20
MAX_VXBIN = MAX_IMAGE + (64 << 10)
STARTUP = 0x180000000
_HEADER = Struct("<16sHHIQQQIHHHHHH")
_PROGRAM = Struct("<IIQQQQQQ")
_SECTION = Struct("<IIQQQQIIQQ")
_SYMBOL = Struct("<IBBHQQ")
_EXPORT = Struct("<IHHQ")
_FOOTER = Struct("<I8s")
_BOUNDS = Struct("<QQ")
_PREFIX = "__vx_kentry_"
_LOAD = 1
_PROGBITS = 1
_SYMTAB = 2
_STRTAB = 3
_NOBITS = 8
_ALLOC = 2
_EXECUTABLE = 4


def _require(test: bool, message: str):
    if not test:
        raise InvalidIR(f"RV64 image: {message}")


def _extent(data: bytes, offset: int, length: int, label: str) -> bytes:
    _require(0 <= offset <= len(data) and 0 <= length <= len(data) - offset,
             f"{label} is outside the file")
    return data[offset:offset + length]


def _name(strings: bytes, offset: int) -> str:
    _require(offset < len(strings), "string offset exceeds table")
    end = strings.find(b"\0", offset, offset + 1025)
    _require(end >= offset, "unbounded ELF name")
    try:
        return strings[offset:end].decode("ascii")
    except UnicodeDecodeError as exc:
        raise InvalidIR("RV64 image: non-ASCII ELF name") from exc


def _alignment(align: int) -> bool:
    return align == 0 or not (align & (align - 1))


@dataclass(frozen=True, slots=True)
class Segment:
    offset: int
    address: int
    file_bytes: int
    memory_bytes: int
    flags: int

    @property
    def end(self) -> int:
        return self.address + self.memory_bytes


@dataclass(frozen=True, slots=True)
class _Section:
    name: int
    kind: int
    flags: int
    address: int
    offset: int
    size: int
    link: int
    info: int
    alignment: int
    entry_size: int

    @property
    def end(self) -> int:
        return self.address + self.size

    def read(self, data: bytes) -> bytes:
        _require(self.kind != _NOBITS, "NOBITS section has no payload")
        return _extent(data, self.offset, self.size, "section")


@dataclass(frozen=True, slots=True)
class _Symbol:
    kind: int
    binding: int
    section: int
    address: int
    size: int


@dataclass(frozen=True, slots=True)
class Entry:
    name: str
    pc: int
    size: int
    sha256: str


@dataclass(frozen=True, slots=True)
class Image:
    entry_pc: int
    end: int
    data_end: int
    segments: tuple[Segment, ...]
    entries: tuple[Entry, ...]
    elf_sha256: str
    vxbin_sha256: str

    @property
    def runtime_bytes(self) -> int:
        return self.end - self.entry_pc

    @property
    def entry_points(self) -> tuple[int, ...]:
        return tuple(entry.pc for entry in self.entries)

    def loader_bytes(self, vxbin: bytes) -> bytes:
        """Give the dispatcher naturally aligned footer words without changing the image."""
        if type(vxbin) is not bytes or hashlib.sha256(vxbin).hexdigest() != self.vxbin_sha256:
            raise InvalidIR("expected the checked packed image")
        first = len(vxbin) - _FOOTER.size - len(self.entries) * _EXPORT.size
        pad = (-first) % 8
        if not pad:
            return vxbin
        start = _BOUNDS.size + self.data_end - self.entry_pc
        # Vortex2 uses the largest (offset + length) to locate the start of the
        # string blob. Its prefix can therefore hold alignment bytes, as long
        # as all offsets advance together. No padding enters the load segment.
        aligned = bytearray(vxbin[:start] + bytes(pad) + vxbin[start:first])
        for offset, length, reserved, pc in _EXPORT.iter_unpack(vxbin[first:-_FOOTER.size]):
            aligned += _EXPORT.pack(offset + pad, length, reserved, pc)
        aligned += vxbin[-_FOOTER.size:]
        return bytes(aligned)

    def describe(self) -> dict:
        return {
            "entry_pc": self.entry_pc,
            "runtime_bytes": self.runtime_bytes,
            "load_bytes": self.data_end - self.entry_pc,
            "elf_sha256": self.elf_sha256,
            "vxbin_sha256": self.vxbin_sha256,
            "segments": [asdict(segment) for segment in self.segments],
            "entries": [asdict(entry) for entry in self.entries],
        }


def _segments(data: bytes, offset: int, count: int) -> tuple[Segment, ...]:
    _require(1 <= count <= 64, "unexpected program header count")
    table = _extent(data, offset, count * _PROGRAM.size, "program headers")
    segments = []
    for kind, flags, pos, addr, phys, filesz, memsz, align in _PROGRAM.iter_unpack(table):
        _require(kind not in (2, 3), "dynamic executable")
        if kind != _LOAD:
            continue
        _require(phys == addr, "physical address differs from VMA")
        _require(_alignment(align) and (not align or addr % align == pos % align),
                 "segment alignment")
        _require(filesz <= memsz and pos + filesz <= len(data), "invalid segment length")
        _require(STARTUP <= addr <= addr + memsz <= STARTUP + MAX_IMAGE, "segment VMA bounds")
        _require((flags & 4) != 0 and (flags & ~7) == 0, "unexpected LOAD permissions")
        segments.append(Segment(pos, addr, filesz, memsz, flags))
    segments.sort(key=lambda seg: seg.address)
    _require(bool(segments) and segments[0].address == STARTUP and segments[0].flags & 1,
             "missing executable startup segment")
    for left, right in zip(segments, segments[1:]):
        _require(left.end <= right.address, "overlapping LOAD segments")
    return tuple(segments)


def _sections(data: bytes, offset: int, count: int, names: int) -> tuple[_Section, ...]:
    _require(2 <= count <= 4096 and 0 < names < count, "unexpected section count or string table")
    table = _extent(data, offset, count * _SECTION.size, "section headers")
    result = tuple(_Section(*record) for record in _SECTION.iter_unpack(table))
    _require(result[0].kind == 0 and result[names].kind == _STRTAB, "malformed section table")
    strings = result[names].read(data)
    for section in result:
        name = _name(strings, section.name)
        _require(_alignment(section.alignment), f"{name}: section alignment")
        if section.kind != _NOBITS:
            _require(section.offset + section.size <= len(data), f"{name}: truncated contents")
        if section.flags & _ALLOC:
            _require(STARTUP <= section.address <= section.end <= STARTUP + MAX_IMAGE,
                     f"{name}: section VMA bounds")
            _require(section.alignment == 0 or section.address % section.alignment == 0,
                     f"{name}: misaligned VMA")
    return result


def _symbols(data: bytes, sections: tuple[_Section, ...]) -> dict[str, _Symbol]:
    tables = [section for section in sections if section.kind == _SYMTAB]
    _require(len(tables) == 1, "expected one static symbol table")
    table = tables[0]
    _require(table.entry_size == _SYMBOL.size and table.size % table.entry_size == 0,
             "malformed symbol records")
    _require(0 < table.link < len(sections) and sections[table.link].kind == _STRTAB,
             "symbol names are missing")
    strings = sections[table.link].read(data)
    symbols = {}
    needed = {"_start", "_end", "_edata", "__vx_cta_entry"}
    for offset, info, _, section, address, length in _SYMBOL.iter_unpack(table.read(data)):
        binding = info >> 4
        if not offset or not binding:
            continue
        name = _name(strings, offset)
        if name not in needed and not name.startswith((_PREFIX, "aigpu_stage_")):
            continue
        _require(name not in symbols, f"duplicate symbol {name}")
        _require(section != 0, f"undefined symbol {name}")
        symbols[name] = _Symbol(info & 15, binding, section, address, length)
    _require(needed.issubset(symbols), "startup or region boundary symbols missing")
    _require(symbols["_start"].address == STARTUP and symbols["__vx_cta_entry"].address == STARTUP,
             "unexpected CTA entry")
    return symbols


def _payload(data: bytes, sections: tuple[_Section, ...], segments: tuple[Segment, ...],
             end: int, initialized: int) -> bytes:
    _require(STARTUP < initialized <= end <= STARTUP + MAX_IMAGE, "bad image extent")
    result = bytearray(initialized - STARTUP)
    last = STARTUP
    for section in sorted(sections, key=lambda sec: sec.address):
        if not section.flags & _ALLOC or not section.size:
            continue
        _require(last <= section.address and section.end <= end, "overlapping or unbounded sections")
        last = section.end
        covering = next((seg for seg in segments
                         if seg.address <= section.address and section.end <= seg.end), None)
        _require(covering is not None, "allocated section has no LOAD segment")
        if section.kind == _NOBITS:
            _require(section.address >= initialized, "uninitialized section in file data")
            continue
        _require(section.kind == _PROGBITS and section.end <= initialized, "unexpected file section")
        _require(section.offset - covering.offset == section.address - covering.address
                 and section.offset + section.size <= covering.offset + covering.file_bytes,
                 "section file offset disagrees with LOAD mapping")
        if section.flags & _EXECUTABLE:
            _require(covering.flags & 1, "code section outside executable LOAD")
        result[section.address - STARTUP:section.end - STARTUP] = section.read(data)
    return bytes(result)


def _entry(name: str, symbols: dict[str, _Symbol], sections: tuple[_Section, ...],
           payload: bytes) -> Entry:
    symbol = symbols[_PREFIX + name]
    _require(symbol == symbols.get(name), f"{name}: launch alias differs from function")
    _require(symbol.kind == 2 and symbol.binding == 1, f"{name}: expected a global function")
    _require(symbol.address % 4 == 0 and symbol.size > 0 and symbol.size % 4 == 0,
             f"{name}: invalid instruction extent")
    _require(0 < symbol.section < len(sections), f"{name}: invalid code section")
    section = sections[symbol.section]
    _require(section.kind == _PROGBITS and section.flags & _EXECUTABLE and section.flags & _ALLOC,
             f"{name}: function is not in executable storage")
    _require(section.address <= symbol.address and symbol.address + symbol.size <= section.end,
             f"{name}: function exceeds section bounds")
    code = _extent(payload, symbol.address - STARTUP, symbol.size, name)
    return Entry(name, symbol.address, symbol.size, hashlib.sha256(code).hexdigest())


def _read_exports(vxbin: bytes, offset: int, expected: tuple[Entry, ...]):
    """Resolve the footer independently, checking its canonical offsets and exact order."""
    trailer = _extent(vxbin, len(vxbin) - _FOOTER.size, _FOOTER.size, "symbol footer")
    count, magic = _FOOTER.unpack(trailer)
    _require(magic == b"VXSYMTAB" and count == len(expected), "invalid VXSYMTAB trailer")
    first = len(vxbin) - _FOOTER.size - count * _EXPORT.size
    names = _extent(vxbin, offset, first - offset, "symbol name blob")
    entries = _extent(vxbin, first, count * _EXPORT.size, "export records")
    cursor = 0
    for entry, record in zip(expected, _EXPORT.iter_unpack(entries), strict=True):
        start, length, pad, pc = record
        _require(start == cursor and pad == 0, "malformed symbol name offset or padding")
        name = _extent(names, start, length, "kernel name")
        _require(name == entry.name.encode("ascii") and pc == entry.pc,
                 f"{entry.name}: launch footer mismatch")
        cursor += length
    _require(cursor == len(names), "trailing symbol name bytes")


@dataclass(frozen=True, slots=True)
class Contents:
    """Resolved load image and exported kernels in static symbol order."""

    end: int
    segments: tuple[Segment, ...]
    payload: bytes
    exports: tuple[Entry, ...]

    def flatten(self) -> bytes:
        """Encode the unpadded Vortex module. Loader alignment is a separate step."""
        names = bytearray()
        records = bytearray()
        for entry in self.exports:
            encoded = entry.name.encode("ascii")
            records.extend(_EXPORT.pack(len(names), len(encoded), 0, entry.pc))
            names.extend(encoded)
        return b"".join((_BOUNDS.pack(STARTUP, self.end), self.payload, names, records,
                         _FOOTER.pack(len(self.exports), b"VXSYMTAB")))


def resolve(elf: bytes, expected: tuple[str, ...]) -> Contents:
    """Read initialized memory, BSS extent and exports without an external packager."""
    _require(type(elf) is bytes and _HEADER.size <= len(elf) <= MAX_ELF, "ELF file size")
    _require(type(expected) is tuple and 1 <= len(expected) <= MAX_STAGES
             and all(type(name) is str and name == f"aigpu_stage_{i}"
                     for i, name in enumerate(expected, 1)), "expected stage sequence")
    header = _HEADER.unpack_from(elf)
    ident, kind, machine, version, pc, ph, sh, flags, size, ph_size, nph, sh_size, nsh, names = header
    _require(ident[:7] == b"\x7fELF\x02\x01\x01" and kind == 2 and version == 1,
             "expected little-endian ELF64 executable")
    _require(machine == 243 and flags == 4 and pc == STARTUP, "expected tile RV64IMAFD LP64D")
    _require(size == _HEADER.size and ph_size == _PROGRAM.size and sh_size == _SECTION.size,
             "header record sizes")
    segments = _segments(elf, ph, nph)
    sections = _sections(elf, sh, nsh, names)
    symbols = _symbols(elf, sections)
    end = max(symbols["_end"].address, segments[-1].end)
    initialized = symbols["_edata"].address
    payload = _payload(elf, sections, segments, end, initialized)
    exports = tuple(name[len(_PREFIX):] for name in symbols if name.startswith(_PREFIX))
    _require(set(exports) == set(expected), "unexpected entry point set")
    entries = tuple(_entry(name, symbols, sections, payload) for name in exports)
    functions = sorted(entries, key=lambda entry: entry.pc)
    for left, right in zip(functions, functions[1:]):
        _require(left.pc + left.size <= right.pc, "overlapping exported functions")
    return Contents(end, segments, payload, entries)


def inspect_image(elf: bytes, vxbin: bytes, expected: tuple[str, ...]) -> Image:
    """Check a complete ELF and its packed module before passing bytes to SimX."""
    _require(type(vxbin) is bytes and _BOUNDS.size <= len(vxbin) <= MAX_VXBIN, "module size")
    image = resolve(elf, expected)
    _require(_BOUNDS.unpack_from(vxbin) == (STARTUP, image.end), "module load bounds")
    length = len(image.payload)
    _require(_extent(vxbin, _BOUNDS.size, length, "module payload") == image.payload,
             "ELF and launch payload differ")
    _read_exports(vxbin, _BOUNDS.size + length, image.exports)
    mapping = {entry.name: entry for entry in image.exports}
    return Image(STARTUP, image.end, STARTUP + length, image.segments,
                 tuple(mapping[name] for name in expected),
                 hashlib.sha256(elf).hexdigest(), hashlib.sha256(vxbin).hexdigest())
