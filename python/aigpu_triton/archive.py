# SPDX-License-Identifier: Apache-2.0
"""Portable source specializations and JSON requests for ahead-of-time compilation.

An archive pins the kernel source, its exact specialization signature, the
derived TensorIR and the memory-effect summary. Reading the archive runs
the restricted frontend again under caller-selected limits and compares
the entire result. No Python code or device object is deserialized.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from aigpu_cc import DType, TensorType
from aigpu_cc.bundle import publish_new, read_file
from aigpu_cc.ir import to_record
from aigpu_cc.ir.codec import decode_json, encode_json, parse_type, type_record
from aigpu_cc.ir.types import check_name

from .contracts import Grid, LanguageError, Limits, ResourceError, require
from .kernel import Compilation, Kernel, _kernel, from_source
from .linker import Inline, MAX_HELPERS, Package, _connect
from .signature import Kind, literal
from .source import Source


FORMAT = "aigpu.jit.archive.v1"
LINKED_FORMAT = "aigpu.jit.archive.v2"
REQUEST = "aigpu.jit.signature.v1"
MAX_REQUEST = 1 << 20
MAX_ARCHIVE = 64 << 20


def _fields(record, names, scope):
    if type(record) is not dict or set(record) != set(names):
        raise LanguageError(f"{scope} expects exactly {sorted(names)}")


def _encode(value):
    if type(value) is DType:
        return {"dtype": value.value}
    if type(value) is tuple:
        return [_encode(v) for v in value]
    return value


def _decode(value, depth=0):
    require(depth <= 4, "constexpr nesting exceeds four levels")
    if type(value) is dict:
        _fields(value, ("dtype",), "dtype")
        require(type(value["dtype"]) is str, "expected a dtype name")
        value = DType(value["dtype"])
    elif type(value) is list:
        value = tuple(_decode(v, depth + 1) for v in value)
    return literal(value)


@dataclass(frozen=True, slots=True)
class Recipe:
    """Static grid, buffer types and constexpr arguments. Scalars come from the source."""

    grid: Grid
    buffers: Mapping[str, TensorType]
    constexpr: Mapping[str, object]

    def __post_init__(self):
        require(type(self.grid) is Grid, "expected a checked launch grid")
        require(isinstance(self.buffers, Mapping) and isinstance(self.constexpr, Mapping),
                "buffers and constexpr declarations must be mappings")
        buffers = {}
        for name, spec in self.buffers.items():
            check_name(name, "pointer argument")
            require(type(spec) is TensorType, f"expected TensorType for buffer {name}")
            buffers[name] = spec
        constants = {}
        for name, value in self.constexpr.items():
            check_name(name, "constexpr argument")
            require(name not in buffers, f"{name} declared as both buffer and constexpr")
            constants[name] = literal(value)
        object.__setattr__(self, "buffers", MappingProxyType(buffers))
        object.__setattr__(self, "constexpr", MappingProxyType(constants))

    @classmethod
    def from_compilation(cls, variant: Compilation) -> Recipe:
        buffers = {arg.name: arg.spec for arg in variant.signature.buffers}
        return cls(variant.grid, buffers, variant.signature.meta)

    def describe(self) -> dict:
        return {
            "format": REQUEST,
            "grid": list(self.grid.shape),
            "buffers": {name: type_record(spec) for name, spec in self.buffers.items()},
            "constexpr": {name: _encode(value) for name, value in self.constexpr.items()},
        }

    @classmethod
    def parse(cls, record: dict) -> Recipe:
        _fields(record, ("format", "grid", "buffers", "constexpr"), "signature")
        require(record["format"] == REQUEST, "unknown kernel signature format")
        require(type(record["buffers"]) is dict and type(record["constexpr"]) is dict,
                "expected buffer and constexpr declarations")
        buffers = {}
        for name, spec in record["buffers"].items():
            require(type(spec) is dict, f"{name} requires shape and dtype")
            buffers[name] = parse_type({"layout": "row", **spec})
        constants = {name: _decode(value) for name, value in record["constexpr"].items()}
        return cls(Grid.parse(record["grid"]), buffers, constants)

    @classmethod
    def read(cls, path: str | Path) -> Recipe:
        return cls.parse(decode_json(read_file(path, limit=MAX_REQUEST), limit=MAX_REQUEST))

    def specialize(self, kernel: Kernel) -> Compilation:
        require(type(kernel) is Kernel, "expected a JIT kernel")
        required = {p.name for p in kernel.parameters if p.kind is Kind.POINTER}
        names = {p.name for p in kernel.parameters if p.kind is Kind.CONSTANT}
        require(set(self.buffers) == required, f"declare exactly the pointer buffers {sorted(required)}")
        extra = set(self.constexpr) - names
        require(not extra, f"unexpected constexpr arguments {sorted(extra)}")
        scalars = {p.name: TensorType((), p.scalar) for p in kernel.parameters if p.kind is Kind.SCALAR}
        return kernel.compile(self.grid, **self.buffers, **self.constexpr, **scalars)


def specialize_file(source_path: str | Path, recipe_path: str | Path, *,
                    aliases: tuple[str, ...] = ("tl",), limits: Limits = Limits()) -> Compilation:
    """Compile device source and a JSON signature without importing a Python file."""
    raw = read_file(source_path, limit=limits.source_bytes)
    source = from_source(raw.decode("utf-8"), filename=str(source_path), aliases=aliases,
                         limits=limits, entries=0)
    return Recipe.read(recipe_path).specialize(source)


def _read_linked(record, limits):
    """Rebuild each direct call graph edge from a bounded topological source table."""
    require(type(limits) is Limits, "expected frontend limits")
    _fields(record, ("units",), "linked source")
    units = record["units"]
    require(type(units) is list and 2 <= len(units) <= MAX_HELPERS+1,
            "linked archive needs helpers followed by a kernel")
    retained = 0
    nodes = 0
    definitions = []
    for i, unit in enumerate(units):
        _fields(unit, ("code", "filename", "first_line", "aliases", "bindings"), "device unit")
        aliases = unit["aliases"]
        require(type(aliases) is list and len(aliases) <= 128, "expected a list of language aliases")
        code = unit["code"]
        require(type(code) is str, "expected device source text")
        retained += len(code.encode("utf-8"))
        if retained > limits.source_bytes:
            raise ResourceError("linked archive exceeds the source byte limit")
        partial = Source.read(code, filename=unit["filename"], first_line=unit["first_line"],
                              aliases=tuple(aliases), limits=limits, helper=i < len(units)-1)
        nodes += partial._syntax(limits)[2]
        if nodes > limits.syntax_nodes:
            raise ResourceError("linked archive exceeds the syntax node limit")
        imports = unit["bindings"]
        require(type(imports) is dict and len(imports) <= limits.syntax_nodes,
                "expected a mapping of device function imports")
        visible = {}
        for alias, index in imports.items():
            require(type(index) is int and 0 <= index < i, "inline link must refer to an earlier helper")
            visible[alias] = Inline(definitions[index])
        linked = _connect(partial, visible, limits)
        require({name for name, _ in linked.links} == set(visible), "unused device binding in archive")
        definitions.append(linked)
    entry = definitions[-1]
    package = Package(entry, limits)
    require(len(package.units) == len(definitions), "unreachable device definition in archive")
    return _kernel(entry, limits, 0, 0)


@dataclass(frozen=True, slots=True)
class Archive:
    variant: Compilation

    def __post_init__(self):
        require(type(self.variant) is Compilation, "expected a checked JIT specialization")

    def _body(self) -> dict:
        variant = self.variant
        source = variant.source
        if variant.calls is None:
            version = FORMAT
            record = {
                "code": source.code,
                "filename": source.filename,
                "first_line": source.first_line,
                "aliases": source.aliases,
            }
        else:
            version = LINKED_FORMAT
            record = {"units": [unit.record() for unit in variant.calls.package.units]}
        return {
            "format": version,
            "source": record,
            "signature": Recipe.from_compilation(variant).describe(),
            "specialization": variant.describe(),
            "tensor_ir": to_record(variant.graph),
        }

    def digest(self) -> str:
        return hashlib.sha256(encode_json(self._body())).hexdigest()

    def encode(self) -> bytes:
        body = self._body()
        digest = hashlib.sha256(encode_json(body)).hexdigest()
        data = encode_json({"sha256": digest, "content": body})
        require(len(data) <= MAX_ARCHIVE, "kernel archive exceeds the byte limit")
        return data

    def write(self, path: str | Path):
        publish_new(path, self.encode())

    @classmethod
    def decode(cls, data: bytes, *, expected_sha256: str | None = None,
               limits: Limits = Limits()) -> Archive:
        envelope = decode_json(data, limit=MAX_ARCHIVE)
        _fields(envelope, ("content", "sha256"), "archive")
        body = envelope["content"]
        _fields(body, ("format", "source", "signature", "specialization", "tensor_ir"), "content")
        require(body["format"] in (FORMAT, LINKED_FORMAT), "unknown kernel archive format")
        try:
            digest = hashlib.sha256(encode_json(body)).hexdigest()
        except (ValueError, RecursionError) as exc:
            raise LanguageError("invalid kernel archive JSON") from exc
        require(digest == envelope["sha256"], "kernel archive integrity check failed")
        if expected_sha256 is not None:
            require(expected_sha256 == digest, "kernel archive differs from supplied digest")
        source = body["source"]
        if body["format"] == LINKED_FORMAT:
            kernel = _read_linked(source, limits)
        else:
            _fields(source, ("code", "filename", "first_line", "aliases"), "source")
            require(type(source["aliases"]) is list, "expected a list of language aliases")
            kernel = from_source(source["code"], filename=source["filename"], first_line=source["first_line"],
                                 aliases=tuple(source["aliases"]), limits=limits, entries=0)
        recipe = Recipe.parse(body["signature"])
        restored = cls(recipe.specialize(kernel))
        require(restored.digest() == digest, "archive differs from frontend recompilation")
        return restored

    @classmethod
    def read(cls, path: str | Path, *, expected_sha256: str | None = None,
             limits: Limits = Limits()) -> Archive:
        return cls.decode(read_file(path, limit=MAX_ARCHIVE),
                          expected_sha256=expected_sha256, limits=limits)
