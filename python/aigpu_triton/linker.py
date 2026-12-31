# SPDX-License-Identifier: Apache-2.0
"""Link named device definitions without calling Python functions or evaluating annotations."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field, replace
import hashlib
from textwrap import dedent
from types import MappingProxyType
from typing import Mapping

from aigpu_cc.ir.codec import encode_json

from .contracts import Diagnostic, LanguageError, Limits, ResourceError, require
from .networks import NETWORKS
from .source import Source, _BUILTINS


MAX_HELPERS = 128


@dataclass(frozen=True, slots=True, eq=False)
class Inline:
    """An immutable source definition. This object is only callable from the device language."""

    source: Source

    def __post_init__(self):
        require(type(self.source) is Source and self.source.helper, "expected a device helper definition")

    @property
    def name(self):
        return self.source.name

    @property
    def parameters(self):
        return self.source.parameters

    @property
    def effects(self):
        return self.source.effects

    def __call__(self, *args, **kwargs):
        raise LanguageError(f"{self.name} can be called only by a compiled kernel or inline function")


def inline(function=None, *, effects="all"):
    """Capture a reusable Python definition as a device-only routine.

    Every direct dependency must already be bound to an Inline. A
    pure routine cannot use device memory primitives. A read routine
    can load inputs but cannot store or atomically update them. These
    declarations apply transitively, including nested calls.
    """
    require(type(effects) is str and effects in ("all", "read", "pure"), "invalid inline effects")

    def decorate(fn):
        source = Source.capture(fn, Limits(), helper=True)
        require(source.effects == effects, "inline decorator differs from its captured declaration")
        return Inline(source)

    return decorate if function is None else decorate(function)


def _imports(source, function, visible):
    """Resolve direct calls lexically. A local assignment cannot rename a helper."""
    assignments = {p.name for p in source.parameters}
    calls = {}
    for node in ast.walk(function):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            assignments.add(node.id)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            calls.setdefault(node.func.id, node)
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name) and node.func.value.id in source.aliases
                and node.func.attr in NETWORKS):
            callbacks = list(node.args[2:3])
            callbacks.extend(kw.value for kw in node.keywords if kw.arg == "combine_fn")
            for target in callbacks:
                if not isinstance(target, ast.Name) or type(visible.get(target.id)) is not Inline:
                    raise Diagnostic(source.site(target), "combine_fn must name an inline function")
                calls.setdefault(target.id, target)
    links = []
    for name in sorted(calls):
        value = visible.get(name)
        if name in _BUILTINS:
            if type(value) is Inline:
                raise Diagnostic(source.site(calls[name]), f"reserved device function name {name!r}")
            continue
        if type(value) is not Inline:
            # Preserve the single-kernel frontend's deferred diagnostics
            # on unsupported calls in statically inactive branches.
            if source.helper:
                raise Diagnostic(source.site(calls[name]), f"unbound device helper {name!r}")
            continue
        if name in assignments or name in source.aliases:
            raise Diagnostic(source.site(calls[name]), f"device function {name!r} is shadowed")
        links.append((name, value.source))
    return tuple(links)


def _connect(source, visible, limits):
    require(type(source) is Source and not source.links, "expected an unlinked source")
    require(isinstance(visible, Mapping), "expected device function bindings")
    links = _imports(source, source.parse(limits), visible)
    if not links:
        return source
    callees = tuple((name, target.digest) for name, target in links)
    identity = {"format": "aigpu.jit.inline.v1", "source": source.digest, "bindings": callees}
    digest = hashlib.sha256(encode_json(identity)).hexdigest()
    return replace(source, links=links, digest=digest)


@dataclass(frozen=True, slots=True, eq=False)
class Unit:
    """A topological unit number and its direct local-name bindings."""

    index: int
    source: Source
    bindings: tuple[tuple[str, int], ...]

    def describe(self):
        return {
            "index": self.index, "name": self.source.name, "helper": self.source.helper,
            "effects": self.source.effects, "bindings": dict(self.bindings),
            "filename": self.source.filename, "first_line": self.source.first_line,
            "source_sha256": self.source.digest,
        }

    def record(self):
        source = self.source
        return {"code": source.code, "filename": source.filename, "first_line": source.first_line,
                "aliases": source.aliases, "bindings": dict(self.bindings)}


@dataclass(frozen=True, slots=True, init=False)
class Package:
    """Deduplicated source graph, with aggregate quotas across every reachable function."""

    units: tuple[Unit, ...]
    source_bytes: int
    syntax_nodes: int
    depth: int
    _numbers: Mapping[int, int] = field(repr=False, compare=False)

    def __init__(self, source: Source, limits: Limits):
        require(type(source) is Source and type(limits) is Limits,
                "expected a device definition and kernel limits")
        units, heights, active = [], [], set()
        numbers = {}
        byte_count = 0
        node_count = 0

        def visit(current, depth):
            nonlocal byte_count, node_count
            key = id(current)
            if depth > limits.inline_depth:
                raise ResourceError("inline dependency depth exceeds the declared limit")
            if key in numbers:
                return numbers[key]
            if key in active:
                raise LanguageError("recursive device function dependency")
            if len(units) + len(active) >= MAX_HELPERS + int(not source.helper):
                raise ResourceError("too many device helper definitions")
            active.add(key)
            byte_count += len(current.code.encode("utf-8"))
            if byte_count > limits.source_bytes:
                raise ResourceError("linked source exceeds the byte limit")
            _, effects, count = current._syntax(limits)
            node_count += count
            if node_count > limits.syntax_nodes:
                raise ResourceError("linked source exceeds the syntax node limit")
            require(effects == current.effects, "device memory declaration differs from source")
            bindings = []
            for name, target in current.links:
                require(type(target) is Source and target.helper, "expected a helper target")
                bindings.append((name, visit(target, depth + 1)))
            active.remove(key)
            position = len(units)
            numbers[key] = position
            units.append(Unit(position, current, tuple(bindings)))
            height = max((heights[idx] + 1 for _, idx in bindings), default=0)
            heights.append(height)
            return position

        root = visit(source, 0)
        if heights[root] > limits.inline_depth:
            raise ResourceError("inline dependency depth exceeds the declared limit")
        object.__setattr__(self, "units", tuple(units))
        object.__setattr__(self, "source_bytes", byte_count)
        object.__setattr__(self, "syntax_nodes", node_count)
        object.__setattr__(self, "depth", heights[root])
        object.__setattr__(self, "_numbers", MappingProxyType(numbers))

    @property
    def entry(self):
        return self.units[-1]

    def locate(self, source: Source) -> Unit:
        number = self._numbers.get(id(source))
        require(number is not None, "definition absent from this device package")
        return self.units[number]

    def describe(self):
        return {
            "root": self.entry.index, "definitions": [unit.describe() for unit in self.units],
            "source_bytes": self.source_bytes, "syntax_nodes": self.syntax_nodes,
            "maximum_inline_depth": self.depth,
        }


def connect(source, visible, limits):
    """Bind source to its captured globals or closure and check aggregate limits."""
    bound = _connect(source, visible, limits)
    if bound.links:
        Package(bound, limits)
    return bound


def _bindings(helpers):
    if helpers is None:
        return {}
    require(isinstance(helpers, Mapping) and len(helpers) <= MAX_HELPERS,
            "helpers must be a bounded mapping of names to inline functions")
    result = {}
    for name, item in helpers.items():
        require(type(name) is str and name.isidentifier() and len(name) <= 127
                and name not in _BUILTINS, "expected a nonreserved device function name")
        require(type(item) is Inline, f"expected a captured device definition for {name!r}")
        result[name] = item
    return result


def inline_source(code: str, *, helpers=None, filename="<aigpu-inline>", first_line=1,
                  aliases=("tl",), limits=Limits()):
    """Read one @inline definition from text, optionally importing already captured helpers."""
    source = Source.read(code, filename=filename, first_line=first_line, aliases=aliases,
                         limits=limits, helper=True)
    return Inline(connect(source, _bindings(helpers), limits))


def _split(code, filename, limits):
    """Slice a source file on AST function boundaries, retaining line origins."""
    require(type(code) is str and bool(code.strip()), "expected nonempty device source")
    require(type(filename) is str and len(filename) <= 4096, "invalid source filename")
    require(type(limits) is Limits, "expected kernel limits")
    if len(code) > limits.source_bytes or len(code.encode("utf-8")) > limits.source_bytes:
        raise ResourceError("source file exceeds the byte limit")
    text = dedent(code).replace("\r\n", "\n").replace("\r", "\n")
    try:
        module = ast.parse(text, filename=filename, mode="exec")
    except SyntaxError:
        # Delegate single-source syntax diagnostics and absolute line
        # numbering to the same reader used for decorated functions.
        return ((code, 0),)
    except (RecursionError, ValueError) as exc:
        raise LanguageError(f"cannot parse device source: {exc}") from exc
    if len(module.body) <= 1:
        return ((code, 0),)
    if len(module.body) > MAX_HELPERS + 1:
        raise ResourceError("too many device definitions in one source file")
    require(all(isinstance(node, ast.FunctionDef) for node in module.body),
            "only @inline function definitions can precede the kernel")
    lines = text.split("\n")
    chunks = []
    for function in module.body:
        start = (function.decorator_list or (function,))[0].lineno - 1
        chunks.append(("\n".join(lines[start:function.end_lineno]), start))
    return tuple(chunks)


def read_kernel(code, *, filename, first_line, aliases, limits, helpers=None):
    """Read a single kernel or a sequence of @inline definitions followed by the entry."""
    require(type(first_line) is int and 1 <= first_line < 1 << 31, "invalid source line number")
    parts = _split(code, filename, limits)
    visible = _bindings(helpers)
    declared = []
    for i, (text, offset) in enumerate(parts):
        last = i == len(parts) - 1
        definition = Source.read(text, filename=filename, first_line=first_line+offset,
                                 aliases=aliases, limits=limits, helper=not last)
        name = definition.name
        require(name not in visible, f"duplicate device definition {name!r}")
        linked = _connect(definition, visible, limits)
        if last:
            kernel = linked
        else:
            require(name not in aliases and name not in _BUILTINS,
                    f"reserved device function name {name!r}")
            visible[name] = Inline(linked)
            declared.append(linked)
    if declared or kernel.links:
        package = Package(kernel, limits)
        reachable = {id(unit.source) for unit in package.units}
        unused = [source.name for source in declared if id(source) not in reachable]
        require(not unused, f"unused device functions {unused}")
    return kernel
