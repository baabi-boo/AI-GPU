# SPDX-License-Identifier: Apache-2.0
"""Checked call signatures and attribution of specialized work to device helpers."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields

from aigpu_cc.ir import DType
from aigpu_cc.ir.types import integer

from .contracts import Budget, Diagnostic, LanguageError, ResourceError, Site, Usage, require
from .emitter import Value, kind_of
from .index import Index
from .linker import Package
from .networks import Expansion
from .pointer import BlockPointer, Pointer
from .signature import Kind, bind
from .source import Source


@dataclass(frozen=True, slots=True)
class ValueType:
    """The shape and storage identity seen by the block language at a call boundary.

    The signature contains no payload arrays or mutable views. The
    first axis of grid programs is absent from the logical shape.
    """

    kind: str
    dtype: DType | None = None
    shape: tuple[int, ...] = ()
    buffer: str | None = None
    children: tuple[ValueType, ...] = ()

    def describe(self):
        if self.kind == "tuple":
            return {"tuple": [child.describe() for child in self.children]}
        result = {"kind": self.kind}
        if self.dtype is not None:
            result.update(dtype=self.dtype.value, shape=self.shape)
        if self.buffer is not None:
            result["buffer"] = self.buffer
        return result


def _delta(start: Usage, end: Usage):
    return Usage(*(getattr(end, key.name)-getattr(start, key.name) for key in fields(Usage)))


def _total(charges):
    totals = [0] * len(fields(Usage))
    for charge in charges:
        for i, key in enumerate(fields(Usage)):
            totals[i] += getattr(charge, key.name)
    return Usage(*totals)


def _arguments(source, args, kwargs):
    values = bind(source.parameters, args, kwargs)
    for parameter in source.parameters:
        if parameter.kind is Kind.SCALAR:
            actual = kind_of(values[parameter.name])
            require(actual is parameter.scalar,
                    f"{source.name}.{parameter.name} expects {parameter.scalar.value}, got {actual.value}")
    return values


@dataclass(frozen=True, slots=True)
class Invocation:
    """One inlined call, recorded in entry order after evaluating its arguments."""

    index: int
    parent: int | None
    definition: int
    alias: str
    line: int
    column: int
    inputs: tuple[tuple[str, ValueType], ...]
    output: ValueType
    first_effect: int
    first_definition: int
    usage: Usage

    @property
    def effect_range(self):
        return range(self.first_effect, self.first_effect + self.usage.memory_sites)

    @property
    def definition_range(self):
        return range(self.first_definition, self.first_definition + self.usage.definitions)

    def describe(self):
        return {
            "index": self.index, "parent": self.parent, "definition": self.definition,
            "alias": self.alias, "line": self.line, "column": self.column,
            "arguments": {name: arg.describe() for name, arg in self.inputs},
            "return": self.output.describe(), "first_effect": self.first_effect,
            "first_definition": self.first_definition, "usage": self.usage.describe(),
        }


@dataclass(frozen=True, slots=True)
class Breakdown:
    """Totals across all calls to one source definition."""

    unit: int
    count: int
    direct: Usage
    inclusive: Usage

    def describe(self):
        return asdict(self)


def _owners(calls, total, attribute):
    covered = [None] * total
    for call in calls:
        for index in getattr(call, attribute):
            require(0 <= index < total and covered[index] == call.parent,
                    f"inconsistent inline {attribute} for call {call.index}")
            covered[index] = call.index
    return tuple(covered)


@dataclass(frozen=True, slots=True, init=False)
class CallTree:
    """Definition and memory effect provenance for one specialization.

    Definition numbers refer to emission attempts before graph
    slicing. Memory effect numbers refer to Compilation.effects in
    exactly the order in which the ownership checks ran.
    """

    package: Package
    usage: Usage
    calls: tuple[Invocation, ...]
    effects: tuple[int | None, ...]
    definitions: tuple[int | None, ...]
    summaries: tuple[Breakdown, ...]
    networks: tuple[Expansion, ...]
    values: int
    _children: tuple[tuple[int, ...], ...]
    _direct: tuple[Usage, ...]

    def __init__(self, package, usage, calls, values, networks):
        calls = tuple(calls)
        nodes = len(calls)
        children = [[] for _ in range(nodes+1)]
        by_unit = [[] for _ in package.units]
        units = [package.entry.index]
        stack = []
        for i, call in enumerate(calls):
            require(type(call) is Invocation and call.index == i, "incomplete inline call log")
            while stack and call.parent != stack[-1]:
                stack.pop()
                units.pop()
            require(call.parent is None or stack, "inline call parent is not active")
            owner = package.units[units[-1]]
            require(dict(owner.bindings).get(call.alias) == call.definition,
                    "call does not match its lexical device binding")
            parent = nodes if call.parent is None else call.parent
            children[parent].append(i)
            by_unit[call.definition].append(i)
            stack.append(i)
            units.append(call.definition)
        by_unit[package.entry.index].append(nodes)
        charges = [call.usage for call in calls] + [usage]
        exclusive = [_delta(_total(charges[child] for child in items), charges[i])
                     for i, items in enumerate(children)]
        require(all(value >= 0 for item in exclusive for value in item.describe().values()),
                "child calls exceed the enclosing work")
        summaries = tuple(Breakdown(i, len(indices), _total(exclusive[j] for j in indices),
                                    _total(charges[j] for j in indices))
                          for i, indices in enumerate(by_unit))
        object.__setattr__(self, "package", package)
        object.__setattr__(self, "usage", usage)
        object.__setattr__(self, "calls", calls)
        object.__setattr__(self, "values", values)
        object.__setattr__(self, "effects", _owners(calls, usage.memory_sites, "effect_range"))
        object.__setattr__(self, "definitions", _owners(calls, usage.definitions, "definition_range"))
        object.__setattr__(self, "summaries", summaries)
        object.__setattr__(self, "networks", tuple(networks))
        object.__setattr__(self, "_children", tuple(map(tuple, children)))
        object.__setattr__(self, "_direct", tuple(exclusive))

    def _index(self, call):
        if call is None:
            return len(self.calls)
        return integer(call, "call number", 0, len(self.calls)-1)

    def children(self, call=None):
        """Direct child invocations. None denotes the kernel entry."""
        return tuple(self.calls[i] for i in self._children[self._index(call)])

    def exclusive(self, call=None):
        """Work attributed directly to a call, excluding all of its descendants."""
        return self._direct[self._index(call)]

    def path(self, call):
        """Ordered outermost to innermost, excluding the entry kernel."""
        items = []
        while call is not None:
            entry = self.calls[self._index(call)]
            items.append(entry)
            call = entry.parent
        return tuple(reversed(items))

    def explain_effect(self, index):
        """Find which device calls produced a memory operation."""
        position = integer(index, "memory effect", 0, len(self.effects)-1)
        return self.path(self.effects[position])

    def describe(self):
        return {
            "package": self.package.describe(), "calls": [item.describe() for item in self.calls],
            "summary": [item.describe() for item in self.summaries], "values": self.values,
            "effect_owners": self.effects, "definition_owners": self.definitions,
            "networks": [item.describe() for item in self.networks],
        }


@dataclass(frozen=True, slots=True)
class Frame:
    """Local snapshot used while specializing a single inline definition."""

    index: int
    parent: int | None
    definition: int
    alias: str
    site: Site
    inputs: tuple[tuple[str, ValueType], ...]
    before: Usage


class Recorder:
    def __init__(self, source: Source, budget: Budget):
        self.package = Package(source, budget.limits)
        self.budget = budget
        self.frames: list[Frame] = []
        self.records: list[Invocation | None] = []
        self.networks: list[Expansion] = []
        self.values = 0

    def _signature(self, item, depth=0):
        # User expressions can pair existing tuples repeatedly. Charge
        # each visited occurrence before expanding its children, including
        # aliases to the same tuple. Never retain the actual operands.
        self.values += 1
        self.budget.check("inline_values", self.values)
        if depth > 8:
            raise ResourceError("inline argument tuple nesting exceeds eight")
        if type(item) is tuple:
            return ValueType("tuple", children=tuple(self._signature(v, depth+1) for v in item))
        if type(item) is Value:
            return ValueType("tensor", item.dtype, item.shape)
        if type(item) is Index:
            return ValueType("index", item.dtype, item.shape)
        if type(item) is Pointer:
            return ValueType("pointer", item.spec.dtype, item.shape, item.name)
        if type(item) is BlockPointer:
            return ValueType("block_pointer", item.base.spec.dtype, item.block_shape, item.base.name)
        if type(item) is DType:
            return ValueType("dtype", item)
        if type(item) is range:
            return ValueType("range")
        if item is None:
            return ValueType("none")
        if type(item) is str:
            return ValueType("string")
        if type(item) in (int, float, bool):
            return ValueType("constant", kind_of(item))
        raise LanguageError("unsupported inline argument or result")

    def stack(self):
        return tuple((frame.alias, frame.site) for frame in self.frames)

    def begin(self, alias, source, site, args, kwargs):
        self.budget.check("inline_depth", len(self.frames)+1)
        self.budget.check("inline_calls", len(self.records)+1)
        bindings = _arguments(source, args, kwargs)
        inputs = tuple((p.name, self._signature(bindings[p.name])) for p in source.parameters)
        unit = self.package.locate(source)
        parent = self.frames[-1].index if self.frames else None
        frame = Frame(len(self.records), parent, unit.index, alias, site, inputs, self.budget.usage())
        self.records.append(None)
        self.frames.append(frame)
        return bindings

    def returned(self, result, effects, loops):
        frame = self.frames[-1]
        source = self.package.units[frame.definition].source
        after = self.budget.usage()
        require(after.memory_sites == len(effects), "incomplete effect log at call exit")
        if source.effects != "all":
            for index in range(frame.before.memory_sites, len(effects)):
                effect = effects[index]
                if source.effects == "pure" or effect.action != "load":
                    issue = f"{source.name} declares {source.effects} but uses {effect.action} on {effect.argument}"
                    raise Diagnostic(effect.site, issue, loops, self.stack())
        self.records[frame.index] = Invocation(
            frame.index, frame.parent, frame.definition, frame.alias, frame.site.line, frame.site.column,
            frame.inputs, self._signature(result), frame.before.memory_sites, frame.before.definitions,
            _delta(frame.before, after),
        )

    def finish(self):
        require(not self.frames, "unclosed inline call")
        return CallTree(self.package, self.budget.usage(), self.records, self.values, self.networks)
