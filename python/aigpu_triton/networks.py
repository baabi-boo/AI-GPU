# SPDX-License-Identifier: Apache-2.0
"""Deterministic block reduction and prefix networks for user-defined associative operations.

Every merge feeds the earlier operand tuple followed by the later
tuple to a named inline definition. No host execution of the combine
function is involved. Neighbor selection and reconstruction lower to
ordinary TensorIR slicing, stacking, reshaping and concatenation.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from aigpu_cc.ir import DType
from aigpu_cc.ir.types import axis_index, integer

from .contracts import LanguageError, flag, require
from .emitter import Value
from .signature import Kind


REDUCE = "reduce"
SCAN = "associative_scan"
SEGMENTED = "segmented_scan"
NETWORKS = frozenset((REDUCE, SCAN, SEGMENTED))


@dataclass(frozen=True, slots=True)
class Layer:
    """A vectorized merge of neighboring intervals along one logical block axis."""

    operation: str
    extent: int
    pairs: int
    stride: int
    distance: int
    tail: int

    def operands(self, position):
        """Local source slots in the pre-merge arrays for one pair.

        The downsweep consumes the shorter prefix array as the first
        argument, and unmerged even slots as the second argument.
        """
        i = integer(position, "merge position", 0, self.pairs-1)
        if self.operation == "expand":
            return i, 2*i+2
        left = i*self.stride
        return left, left+self.distance


def _tree(n):
    """Pair contraction followed by reconstruction of missing even positions."""
    if n == 1:
        return
    yield Layer("contract", n, n//2, 2, 1, n % 2)
    yield from _tree(n//2)
    if n > 2:
        yield Layer("expand", n, (n-1)//2, 2, 0, n % 2)


def _reduction(n):
    while n > 1:
        yield Layer("pair", n, n//2, 2, 1, n % 2)
        n = (n+1)//2


def _doubling(n):
    distance = 1
    while distance < n:
        yield Layer("prefix", n, n-distance, 1, distance, distance)
        distance *= 2


@dataclass(frozen=True, slots=True, init=False)
class Network:
    """One balanced reduction or inclusive scan schedule of arbitrary positive width."""

    kind: str
    extent: int
    strategy: str
    layers: tuple[Layer, ...]

    def __init__(self, kind, extent, *, strategy="tree"):
        require(type(kind) is str and kind in NETWORKS, "unknown block network")
        require(type(strategy) is str and strategy in ("tree", "doubling"), "unknown prefix schedule")
        n = integer(extent, "network axis", 1, (1 << 31)-1)
        if kind == REDUCE:
            require(strategy == "tree", "reductions use a balanced merge tree")
            layers = _reduction(n)
        elif strategy == "tree":
            layers = _tree(n)
        else:
            layers = _doubling(n)
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "extent", n)
        object.__setattr__(self, "strategy", strategy)
        object.__setattr__(self, "layers", tuple(layers))

    @property
    def pairs(self):
        """Number of binary combines per independent axis, counting each vector element."""
        return sum(step.pairs for step in self.layers)

    def describe(self):
        return {
            "operator": self.kind, "axis_elements": self.extent, "strategy": self.strategy,
            "layers": [asdict(step) for step in self.layers], "pairs_per_axis": self.pairs,
        }


@dataclass(frozen=True, slots=True)
class Expansion:
    """Work and call provenance for one specialization of a collective primitive."""

    network: Network
    axis: int
    reverse: bool
    components: tuple[DType, ...]
    independent_axes: int
    first_definition: int
    definitions: int
    owner: int | None
    calls: tuple[int, ...]

    @property
    def merges(self):
        return self.network.pairs*self.independent_axes

    def describe(self):
        return {
            **self.network.describe(), "axis": self.axis, "reverse": self.reverse,
            "components": [t.value for t in self.components], "independent_axes": self.independent_axes,
            "first_definition": self.first_definition, "definitions": self.definitions,
            "owner": self.owner, "calls": self.calls, "merges": self.merges,
        }


def _parameters(source, values):
    """Check the combiner contract even when the extent is one and no merge runs."""
    require(source.effects == "pure", "combine_fn must declare @inline(effects='pure')")
    actual = (*values, *values)
    require(len(source.parameters) == len(actual),
            f"combine_fn needs exactly {len(actual)} parameters")
    for p, value in zip(source.parameters, actual, strict=True):
        require(not p.keyword_only and p.kind is not Kind.CONSTANT,
                "combine_fn must take positional block arguments")
        if p.kind is Kind.SCALAR and p.scalar != value.dtype:
            raise LanguageError(f"combiner parameter {p.name!r} expects {p.scalar.value}")


class _Program:
    def __init__(self, frontend, site, alias, plan, axis, components):
        self.frontend = frontend
        self.site = site
        self.alias = alias
        self.layers = iter(plan.layers)
        self.axis = axis
        self.states = components
        self.segmented = plan.kind == SEGMENTED
        self.blocks = frontend.library.blocks
        self.emit = frontend.emit
        self.calls = []

    def _slice(self, values, start, stop=None, step=1):
        prefix = (slice(None),)*self.axis
        key = (*prefix, slice(start, stop, step))
        return tuple(self.blocks.subscript(value, key) for value in values)

    def _concat(self, *items):
        return tuple(self.blocks.combine(pieces, self.axis, stack=False)
                     for pieces in zip(*items, strict=True))

    def _interleave(self, even, odd):
        # Collapse all axes on each side before inserting a component
        # axis. This also works for blocks already at the TensorIR rank
        # limit when the implicit grid dimension is included.
        def one(a, b):
            from math import prod
            leading = prod(a.shape[:self.axis])
            trailing = prod(a.shape[self.axis+1:])
            n = a.shape[self.axis]
            shape = leading, n, trailing
            target = (*a.shape[:self.axis], n*2, *a.shape[self.axis+1:])
            left = self.blocks.reshape(a, shape)
            right = self.blocks.reshape(b, shape)
            joined = self.blocks.combine((left, right), 2, stack=True)
            return self.blocks.reshape(joined, target)

        return tuple(one(a, b) for a, b in zip(even, odd, strict=True))

    def _merge(self, phase, earlier, later):
        expected = next(self.layers)
        require(expected.operation == phase and earlier[0].shape[self.axis] == expected.pairs,
                "internal associative schedule discrepancy")
        left = earlier[:self.states]
        right = later[:self.states]
        self.calls.append(len(self.frontend.recorder.records))
        result = self.frontend.combine(self.alias, self.site, (*left, *right))
        output = result if type(result) is tuple else (result,)
        require(len(output) == self.states, "combine_fn must return one value per input component")
        for old, value in zip(left, output, strict=True):
            require(type(value) is Value and value.shape == old.shape and value.dtype is old.dtype,
                    "combine_fn changed block shape, dtype or value kind")
        if self.segmented:
            # A new segment anywhere in the later interval discards the
            # carry. Preserve the last partial segment of that interval.
            start = later[-1]
            output = tuple(self.emit.select(start, fresh, joined)
                           for fresh, joined in zip(right, output, strict=True))
            marker = self.emit.elementwise("logical_or", earlier[-1], start)
            output += (marker,)
        return output

    def _pairs(self, phase, values, n):
        left = self._slice(values, 0, n-(n % 2), 2)
        right = self._slice(values, 1, n, 2)
        return self._merge(phase, left, right)

    def reduce(self, values):
        n = values[0].shape[self.axis]
        while n > 1:
            result = self._pairs("pair", values, n)
            values = self._concat(result, self._slice(values, n-1)) if n % 2 else result
            n = (n+1)//2
        return values

    def _tree(self, values, n):
        if n == 1:
            return values
        partials = self._pairs("contract", values, n)
        odd = self._tree(partials, n//2)
        if n == 2:
            return self._interleave(self._slice(values, 0, 1), odd)
        previous = odd if n % 2 else self._slice(odd, 0, n//2-1)
        middle = self._merge("expand", previous, self._slice(values, 2, n, 2))
        even = self._concat(self._slice(values, 0, 1), middle)
        if not n % 2:
            return self._interleave(even, odd)
        begin = self._interleave(self._slice(even, 0, n//2), odd)
        return self._concat(begin, self._slice(even, n//2))

    def _prefix(self, values, n):
        distance = 1
        while distance < n:
            left = self._slice(values, 0, n-distance)
            right = self._slice(values, distance)
            joined = self._merge("prefix", left, right)
            values = self._concat(self._slice(values, 0, distance), joined)
            distance *= 2
        return values

    def scan(self, values, plan, reverse):
        if reverse:
            values = tuple(self.blocks.flip(item, self.axis) for item in values)
        method = self._tree if plan.strategy == "tree" else self._prefix
        result = method(values, plan.extent)[:self.states]
        if reverse:
            result = tuple(self.blocks.flip(item, self.axis) for item in result)
        return result


class Networks:
    """Frontend dispatch for the closed set of higher-order block operations."""

    def __init__(self, frontend, site):
        self.frontend = frontend
        self.site = site

    def reduce(self, input, axis, combine_fn, keep_dims=False):
        return self._emit(REDUCE, input, axis, combine_fn, keep=flag(keep_dims, "keep_dims"))

    def associative_scan(self, input, axis, combine_fn, reverse=False, *, strategy="tree"):
        return self._emit(SCAN, input, axis, combine_fn, reverse=flag(reverse, "reverse"),
                          strategy=strategy)

    def segmented_scan(self, input, axis, combine_fn, heads, reverse=False, *, strategy="tree"):
        return self._emit(SEGMENTED, input, axis, combine_fn, reverse=flag(reverse, "reverse"),
                          heads=heads, strategy=strategy)

    def _emit(self, kind, input, axis, alias, *, reverse=False, strategy="tree", heads=None, keep=False):
        frontend = self.frontend
        recorder = frontend.recorder
        require(type(alias) is str and alias in frontend.links and recorder is not None,
                "combine_fn must name a linked inline function")
        emit = frontend.emit
        blocks = frontend.library.blocks
        start = frontend.budget.usage().definitions
        composite = type(input) is tuple
        operands = input if composite else (input,)
        require(1 <= len(operands) <= 8, "collective needs one to eight input components")
        values = tuple(emit.as_value(operand) for operand in operands)
        shape = values[0].shape
        require(bool(shape) and all(item.shape == shape for item in values),
                "collective input components need identical nonscalar block shapes")
        _parameters(frontend.links[alias], values)
        flatten = kind == REDUCE and axis is None
        if flatten:
            values = tuple(blocks.reshape(item, (item.numel,)) for item in values)
            index = 0
        else:
            index = axis_index(axis, len(shape))
        plan = Network(kind, values[0].shape[index], strategy=strategy)
        frontend.budget.check("inline_calls", len(recorder.records)+len(plan.layers))
        if kind == SEGMENTED:
            marker = emit.as_value(heads)
            require(marker.dtype is DType.BOOL, "segmented_scan needs boolean head flags")
            values += (emit.distribute(marker, shape),)
        count = len(operands)
        program = _Program(frontend, self.site, alias, plan, index, count)
        if kind == REDUCE:
            result = program.reduce(values)
            if flatten:
                target = (1,)*len(shape) if keep else ()
                result = tuple(blocks.reshape(item, target) for item in result)
            elif not keep:
                result = tuple(blocks.squeeze(item, index) for item in result)
        else:
            result = program.scan(values, plan, reverse)
        require(len(program.calls) == len(plan.layers), "missing associative merge rounds")
        owner = recorder.frames[-1].index if recorder.frames else None
        expansion = Expansion(plan, index, reverse, tuple(v.dtype for v in values[:count]),
                              emit.programs*(values[0].numel//plan.extent), start,
                              frontend.budget.usage().definitions-start, owner, tuple(program.calls))
        recorder.networks.append(expansion)
        return result if composite else result[0]
