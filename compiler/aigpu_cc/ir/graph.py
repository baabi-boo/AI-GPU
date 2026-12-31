# SPDX-License-Identifier: Apache-2.0
"""Immutable SSA graph with structural verification at every construction boundary."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType

from .attributes import Attr, Attributes, freeze
from .infer import infer
from .tensor import Tensor
from .types import DType, InvalidIR, Layout, TensorType, check_name


MAX_VALUES = 65_536
MAX_USES = 1_048_576


def _names(values, role: str) -> tuple[str, ...]:
    if type(values) not in (tuple, list):
        raise InvalidIR(f"expected a sequence of {role} names")
    return tuple(check_name(value, role) for value in values)


@dataclass(frozen=True, slots=True)
class Input:
    name: str
    type: TensorType

    def __post_init__(self):
        check_name(self.name)
        if not isinstance(self.type, TensorType):
            raise InvalidIR(f"{self.name}: expected a tensor type")


@dataclass(frozen=True, slots=True)
class Constant:
    name: str
    value: Tensor

    def __post_init__(self):
        check_name(self.name)
        if not isinstance(self.value, Tensor):
            raise InvalidIR(f"{self.name}: expected an immutable tensor")

    @property
    def type(self) -> TensorType:
        return self.value.type


@dataclass(frozen=True, slots=True)
class Node:
    name: str
    kind: str
    inputs: tuple[str, ...]
    type: TensorType
    attrs: Attributes = ()

    def __post_init__(self):
        check_name(self.name)
        check_name(self.kind, "operation")
        object.__setattr__(self, "inputs", _names(self.inputs, "operand"))
        object.__setattr__(self, "attrs", freeze(self.attrs))
        if not isinstance(self.type, TensorType):
            raise InvalidIR(f"{self.name}: expected a tensor type")

    @property
    def options(self) -> dict[str, Attr]:
        return dict(self.attrs)

    def checked(self, types: Mapping[str, TensorType]) -> Node:
        try:
            ins = tuple(types[v] for v in self.inputs)
        except KeyError as exc:
            raise InvalidIR(f"{self.name}: operand {exc.args[0]!r} used before definition") from exc
        try:
            expected, normalized = infer(self.kind, ins, self.attrs)
        except InvalidIR as exc:
            raise InvalidIR(f"{self.name}: {exc}") from exc
        if expected != self.type:
            raise InvalidIR(f"{self.name}: declared {self.type}, inferred {expected}")
        return replace(self, attrs=normalized)


Value = Input | Constant | Node


@dataclass(frozen=True, slots=True)
class Graph:
    name: str
    inputs: tuple[Input, ...]
    constants: tuple[Constant, ...]
    nodes: tuple[Node, ...]
    outputs: tuple[str, ...]
    values: Mapping[str, Value] = field(init=False, repr=False, compare=False)
    types: Mapping[str, TensorType] = field(init=False, repr=False, compare=False)
    uses: Mapping[str, tuple[str, ...]] = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        check_name(self.name, "program")
        for key, cls in (("inputs", Input), ("constants", Constant), ("nodes", Node)):
            seq = getattr(self, key)
            if type(seq) not in (tuple, list) or not all(type(v) is cls for v in seq):
                raise InvalidIR(f"{key} must be a sequence of {cls.__name__} records")
            object.__setattr__(self, key, tuple(seq))
        object.__setattr__(self, "outputs", _names(self.outputs, "output"))
        if not self.outputs or len(set(self.outputs)) != len(self.outputs):
            raise InvalidIR("expected at least one output without duplicates")
        sequence = self.inputs + self.constants + self.nodes
        if len(sequence) > MAX_VALUES or sum(len(n.inputs) for n in self.nodes) > MAX_USES:
            raise InvalidIR("program exceeds TensorIR value or operand limits")
        table: dict[str, Value] = {}
        types: dict[str, TensorType] = {}
        uses: dict[str, list[str]] = {}
        checked = []
        for value in sequence:
            if value.name in table:
                raise InvalidIR(f"duplicate SSA definition {value.name!r}")
            if isinstance(value, Node):
                value = value.checked(types)
                checked.append(value)
                for name in value.inputs:
                    uses[name].append(value.name)
            table[value.name] = value
            types[value.name] = value.type
            uses[value.name] = []
        for output in self.outputs:
            if output not in table:
                raise InvalidIR(f"undefined result {output!r}")
        object.__setattr__(self, "nodes", tuple(checked))
        object.__setattr__(self, "values", MappingProxyType(table))
        object.__setattr__(self, "types", MappingProxyType(types))
        object.__setattr__(self, "uses", MappingProxyType({k: tuple(v) for k, v in uses.items()}))

    def reachable(self, outputs=None) -> frozenset[str]:
        pending = list(self.outputs if outputs is None else _names(outputs, "root"))
        live = set()
        while pending:
            name = pending.pop()
            if name in live:
                continue
            if name not in self.values:
                raise InvalidIR(f"no such output {name!r}")
            live.add(name)
            value = self.values[name]
            if isinstance(value, Node):
                pending.extend(value.inputs)
        return frozenset(live)

    def slice(self, outputs: tuple[str, ...], *, keep_inputs=False) -> Graph:
        live = self.reachable(outputs)
        return Graph(
            self.name,
            tuple(i for i in self.inputs if keep_inputs or i.name in live),
            tuple(c for c in self.constants if c.name in live),
            tuple(n for n in self.nodes if n.name in live),
            outputs,
        )

    def bindings(self, supplied: Mapping[str, Tensor]) -> dict[str, Tensor]:
        if not isinstance(supplied, Mapping):
            raise InvalidIR("expected a mapping of tensor arguments")
        bound = dict(supplied)
        required = {arg.name for arg in self.inputs}
        missing = required.difference(bound)
        extra = set(bound).difference(required)
        if missing or extra:
            raise InvalidIR(f"input name mismatch: missing {sorted(missing)}, unexpected {extra}")
        for arg in self.inputs:
            value = bound[arg.name]
            if not isinstance(value, Tensor) or value.type != arg.type:
                raise InvalidIR(f"{arg.name}: expected Tensor({arg.type})")
        bound.update({constant.name: constant.value for constant in self.constants})
        return bound

    def specialize(self, supplied: Mapping[str, Tensor]) -> Graph:
        remaining = {arg.name: arg for arg in self.inputs}
        constants = list(self.constants)
        for name in sorted(supplied):
            if name not in remaining:
                raise InvalidIR(f"cannot specialize {name!r}: not an input")
            value = supplied[name]
            if not isinstance(value, Tensor) or value.type != remaining[name].type:
                raise InvalidIR(f"{name}: parameter type mismatch")
            constants.append(Constant(name, value))
            del remaining[name]
        return replace(self, inputs=tuple(remaining.values()), constants=tuple(constants))


class Builder:
    """Create type-checked definitions. Failures leave the current program unchanged."""

    def __init__(self, name: str = "main"):
        self.name = check_name(name, "program")
        self._inputs: list[Input] = []
        self._constants: list[Constant] = []
        self._nodes: list[Node] = []
        self._types: dict[str, TensorType] = {}
        self._counter = 0

    def _declare(self, value: Value):
        if value.name in self._types:
            raise InvalidIR(f"duplicate SSA definition {value.name!r}")
        if len(self._types) == MAX_VALUES:
            raise InvalidIR("too many definitions")
        self._types[value.name] = value.type

    def fresh(self, prefix: str = "v") -> str:
        check_name(prefix, "prefix")
        while True:
            name = f"{prefix}_{self._counter}"
            self._counter += 1
            if name not in self._types:
                return check_name(name)

    def type(self, name: str) -> TensorType:
        check_name(name)
        if name not in self._types:
            raise InvalidIR(f"unknown operand {name!r}")
        return self._types[name]

    def input(self, name: str, shape: tuple[int, ...] | TensorType,
              dtype: DType | str | None = None, layout: Layout | str = Layout.ROW) -> str:
        if isinstance(shape, TensorType):
            if dtype is not None or layout != Layout.ROW:
                raise InvalidIR("provide a tensor type or individual type arguments")
            spec = shape
        else:
            spec = TensorType(shape, DType.FP32 if dtype is None else dtype, layout)
        arg = Input(name, spec)
        self._declare(arg)
        self._inputs.append(arg)
        return name

    def constant(self, name: str, value: Tensor) -> str:
        constant = Constant(name, value)
        self._declare(constant)
        self._constants.append(constant)
        return name

    def op(self, kind: str, *args: str, name: str | None = None, **attrs: Attr) -> str:
        types = tuple(self.type(arg) for arg in args)
        result, canonical = infer(kind, types, attrs)
        node = Node(self.fresh(kind) if name is None else name, kind, args, result, canonical)
        self._declare(node)
        self._nodes.append(node)
        return node.name

    def finish(self, *outputs: str) -> Graph:
        return Graph(self.name, tuple(self._inputs), tuple(self._constants), tuple(self._nodes), outputs)
