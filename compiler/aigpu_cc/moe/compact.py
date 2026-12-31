# SPDX-License-Identifier: Apache-2.0
"""Specialize an immutable expert bank while retaining the global routing domain."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace

import numpy as np

from ..ir import DType, Graph, InvalidIR, Tensor, TensorType, fingerprint
from ..ir.graph import Constant
from ..ir.types import integer
from ..passes import CapacityError
from .signature import Problem


def _name(graph):
    serial = 0
    while f"expert_map_{serial}" in graph.values:
        serial += 1
    return f"expert_map_{serial}"


def _parameters(graph: Graph, p: Problem):
    if p.mapped:
        raise InvalidIR("cannot compact an already mapped bank")
    names = tuple(dict.fromkeys(p.operation.inputs[1:p.first_route]))
    for name in names:
        if type(graph.values[name]) is not Constant:
            raise InvalidIR(f"expert parameter {name} must be constant before compaction")
        if name in graph.outputs or any(user != p.operation.name for user in graph.uses[name]):
            raise InvalidIR(f"expert parameter {name} is shared or returned")
    return names


def _slice(parameter: Constant, experts: tuple[int, ...]):
    """The expert axis is physically outermost for both supported matrix layouts."""
    source = parameter.value
    t = source.type
    target = replace(t, shape=(len(experts), *t.shape[1:]))
    rows = memoryview(source.data)
    size = t.nbytes//t.shape[0]
    data = b"".join(rows[e*size:(e+1)*size] for e in experts)
    return Constant(parameter.name, Tensor(target, data))


@dataclass(frozen=True, slots=True)
class Bank:
    operation: str
    names: tuple[str, ...]
    experts: int
    bytes_per_expert: int
    source_sha256: str

    @classmethod
    def inspect(cls, graph: Graph, operation: str):
        p = Problem.from_graph(graph, operation)
        names = _parameters(graph, p)
        size = sum(graph.types[n].nbytes for n in names)//p.experts
        return cls(operation, names, p.experts, size, fingerprint(graph))

    @property
    def map_bytes(self):
        return 4*self.experts

    @property
    def original_bytes(self):
        return self.experts*self.bytes_per_expert

    def compact_bytes(self, count: int):
        integer(count, "expert count", 1, self.experts)
        return self.bytes_per_expert*count+self.map_bytes

    def capacity(self, budget: int):
        """Rows that fit after reserving storage for the logical-to-physical index map."""
        integer(budget, "expert constant budget", 0, (1 << 48)-1)
        return max(0, min((budget-self.map_bytes)//self.bytes_per_expert, self.experts))


@dataclass(frozen=True, slots=True)
class Compaction:
    bank: Bank
    graph: Graph
    mapping: str
    residents: tuple[int, ...]

    @property
    def compact_bytes(self):
        return self.bank.compact_bytes(len(self.residents))

    @property
    def saved_bytes(self):
        return self.bank.original_bytes-self.compact_bytes

    def describe(self):
        return {
            **asdict(self.bank), "original_bytes": self.bank.original_bytes,
            "compact_bytes": self.compact_bytes, "saved_bytes": self.saved_bytes,
            "mapping": self.mapping, "map_bytes": self.bank.map_bytes,
            "resident_ids": self.residents, "graph_sha256": fingerprint(self.graph),
        }


def compact(graph: Graph, operation: str, residents: tuple[int, ...], *, budget: int):
    """Copy only selected expert rows and guard every selection, including zero-weight ones.

    Top-k and normalization still use all E logits, so shortening the
    physical bank cannot promote lower-ranked logits. A nonresident
    selection fails at the on-device index check before reading a table.
    """
    bank = Bank.inspect(graph, operation)
    if type(residents) is not tuple or not 1 <= len(residents) <= bank.experts:
        raise InvalidIR("expected a nonempty tuple of resident expert IDs")
    for index in residents:
        integer(index, "resident expert", 0, bank.experts-1)
    if len(set(residents)) != len(residents):
        raise InvalidIR("duplicate resident expert")
    count = len(residents)
    if bank.capacity(budget) < count:
        needed = bank.compact_bytes(count)
        raise CapacityError(f"expert constants need {needed} bytes, budget is {budget}")
    if bank.compact_bytes(count) >= bank.original_bytes:
        raise CapacityError("compaction does not reduce the expert bank after mapping overhead")
    p = Problem.from_graph(graph, operation)
    slots = np.full(bank.experts, -1, "<i4")
    slots[list(residents)] = np.arange(count, dtype="<i4")
    mapping = Constant(_name(graph), Tensor(TensorType((bank.experts,), DType.I32), slots.tobytes()))
    del slots
    constants = tuple(_slice(c, residents) if c.name in bank.names else c for c in graph.constants)
    inputs = p.operation.inputs
    position = len(inputs)-p.residual
    node = replace(p.operation, inputs=(*inputs[:position], mapping.name, *inputs[position:]),
                   attrs={**p.operation.options, "mapped": True})
    nodes = tuple(node if n.name == operation else n for n in graph.nodes)
    result = replace(graph, constants=(*constants, mapping), nodes=nodes)
    return Compaction(bank, result, mapping.name, residents)
