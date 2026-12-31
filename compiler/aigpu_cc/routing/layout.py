# SPDX-License-Identifier: Apache-2.0
"""Static route controls and factor table geometry for a heterogeneous adapter set."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from ..adapters import Bank, Geometry
from ..adapters.config import MAX_RANK
from ..ir import DType, InvalidIR, TensorType
from ..ir.codec import type_record
from ..ir.types import MAX_ADDRESS, MAX_DIM, check_name, integer
from ..reference import Limits


BASE = "base"


@dataclass(frozen=True, slots=True)
class Policy:
    """Choose routing granularity and independent graph construction budgets."""

    granularity: str = "row"
    materialize: bool = False
    max_slots: int = 128
    max_table_bytes: int = 128 << 20
    max_indices: int = 1_048_576
    max_nodes: int = 32768
    max_pack_work: int = 1_000_000_000
    limits: Limits = Limits()

    def __post_init__(self):
        if type(self.granularity) is not str or self.granularity not in ("row", "batch", "global"):
            raise InvalidIR("choose row, batch or global routing")
        if type(self.materialize) is not bool or type(self.limits) is not Limits:
            raise InvalidIR("expected boolean materialization and reference limits")
        integer(self.max_slots, "non-base slots", 1, 4096)
        integer(self.max_table_bytes, "resident parameter bytes", 1, MAX_ADDRESS)
        integer(self.max_indices, "routing indices", 1, MAX_DIM)
        integer(self.max_nodes, "routing definitions", 1, 65536)
        integer(self.max_pack_work, "table preparation work", 1, (1 << 63)-1)


def validate_banks(banks, policy):
    """Establish a stable slot ABI by sorting labels, reserving index zero for the base."""
    if type(policy) is not Policy or not isinstance(banks, Mapping):
        raise InvalidIR("expected a routing policy and named adapter banks")
    integer(len(banks), "non-base adapters", 1, policy.max_slots)
    for key, bank in banks.items():
        check_name(key, "adapter slot")
        if key == BASE or type(bank) is not Bank:
            raise InvalidIR("expected a named adapter bank distinct from the base")
    result = {name: banks[name] for name in sorted(banks)}
    first = next(iter(result.values())).plan
    shapes = tuple(p.geometry for p in first.layers)
    for name, bank in result.items():
        plan = bank.plan
        if first.original != plan.original or tuple(p.geometry for p in plan.layers) != shapes:
            raise InvalidIR(f"{name}: different source model, base values or projection set")
    return result


class Names:
    """Generate IR identifiers independently of external adapter labels."""

    def __init__(self, reserved):
        self._names = set(reserved)
        self._next = 0

    def new(self, role):
        while True:
            value = f"router_{role}_{self._next}"
            self._next += 1
            if value not in self._names:
                self._names.add(value)
                return value


@dataclass(frozen=True, slots=True)
class Control:
    """One route tensor can address any number of sites of matching granularity."""

    name: str
    input: str
    type: TensorType
    sites: tuple[str, ...]

    def describe(self):
        return {"name": self.name, "input": self.input, "type": type_record(self.type), "sites": self.sites}


def _shape(node, granularity):
    if granularity == "global":
        return ()
    if node.kind == "conv2d" or granularity == "batch":
        return node.type.shape[:1]
    return node.type.shape[:-1]


def controls(original, layers, names, policy, groups):
    """Resolve optional site-to-control names and reject accidental incompatible joins."""
    if groups is None:
        groups = {}
    if not isinstance(groups, Mapping):
        raise InvalidIR("expected a mapping from projection site to control name")
    live = original.reachable()
    active = {site for layer in layers for site in layer.geometry.sites if site in live}
    if not set(groups) <= active:
        raise InvalidIR("route controls refer to an unselected or dead projection")
    sites, specs = {}, {}
    total = 0
    for node in original.nodes:
        if node.name not in active:
            continue
        key = check_name(groups.get(node.name, node.name), "route control")
        spec = TensorType(_shape(node, policy.granularity), "i32")
        if key not in sites:
            sites[key] = []
            specs[key] = spec
            total += spec.numel
        if spec != specs[key]:
            raise InvalidIR(f"{key}: shared route sites have different index shapes")
        if total > policy.max_indices:
            raise InvalidIR("request routing indices exceed the configured bound")
        sites[key].append(node.name)
    return tuple(Control(k, names.new("ids"), specs[k], tuple(v)) for k, v in sites.items())


@dataclass(frozen=True, slots=True)
class Table:
    """Either complete output-major weights or zero-extended factors and per-slot scales."""

    geometry: Geometry
    slots: int
    rank: int
    dtype: DType
    first: str
    second: str | None
    scales: str | None

    @property
    def materialized(self):
        return self.second is None

    @property
    def types(self):
        g = self.geometry
        if self.materialized:
            return {self.first: TensorType((self.slots, *g.matrix_shape), g.base.dtype)}
        return {
            self.first: TensorType((self.slots, *g.prefix, self.rank, g.features), self.dtype),
            self.second: TensorType((self.slots, *g.prefix, g.outputs, self.rank), self.dtype),
            self.scales: TensorType((self.slots,), DType.FP32),
        }

    @property
    def nbytes(self):
        return sum(t.nbytes for t in self.types.values())

    def validate(self, projection):
        g = self.geometry
        if g != projection.geometry:
            raise InvalidIR(f"{g.weight}: projection geometry changed")
        if not self.materialized:
            if projection.magnitude is not None or projection.target.mode != "parallel":
                raise InvalidIR(f"{g.weight}: resident table requires parallel factors")
            if projection.dtype != self.dtype or projection.target.rank > self.rank:
                raise InvalidIR(f"{g.weight}: incompatible precision or rank for the reserved table")

    def describe(self):
        return {
            "weight": self.geometry.weight, "encoding": "weights" if self.materialized else "factors",
            "slots": self.slots, "reserved_rank": self.rank, "dtype": self.dtype.value,
            "ports": {name: type_record(t) for name, t in self.types.items()}, "bytes": self.nbytes,
        }


def tables(banks, policy, names, reserves):
    """Build per-weight rank ceilings, allowing future adapters up to each reserved rank."""
    first = next(iter(banks.values())).plan
    if reserves is None:
        reserves = {}
    if not isinstance(reserves, Mapping) or not set(reserves) <= first.base.keys():
        raise InvalidIR("provide rank reserves by selected weight name")
    slots = len(banks)+1
    result = []
    total = 0
    for i, p in enumerate(first.layers):
        g = p.geometry
        projections = [bank.plan.layers[i] for bank in banks.values()]
        parallel = [layer.target.mode == "parallel" for layer in projections]
        if policy.materialize or not any(parallel):
            if g.weight in reserves:
                raise InvalidIR(f"{g.weight}: rank reserves require a parallel table")
            table = Table(g, slots, 0, g.base.dtype, names.new("weight"), None, None)
        else:
            if not all(parallel):
                raise InvalidIR(f"{g.weight}: mixed projection modes require explicit materialization")
            minimum = max(layer.target.rank for layer in projections)
            rank = integer(reserves.get(g.weight, minimum), "reserved adapter rank", minimum,
                           min(MAX_RANK, g.rank_limit))
            table = Table(g, slots, rank, p.dtype, names.new("a"), names.new("b"), names.new("scale"))
        total += table.nbytes
        if total > policy.max_table_bytes:
            raise InvalidIR("packed adapter tables exceed byte budget")
        for layer in projections:
            table.validate(layer)
        result.append(table)
    return tuple(result)


@dataclass(frozen=True, slots=True)
class Access:
    """Static gather volume before common-subexpression and liveness optimization."""

    site: str
    control: str
    selections: int
    products: int
    selected_bytes: int
    rows_per_selection: int

    def describe(self):
        return {name: getattr(self, name) for name in self.__slots__}


def access(node, table, control):
    g = table.geometry
    count = control.type.numel
    rows = node.type.numel//(g.groups*g.outputs*count)
    original = node.type.numel*g.features
    additional = 0 if table.materialized else count*rows*g.per_rank*table.rank
    return Access(node.name, control.name, count, original+additional,
                  count*(table.nbytes//table.slots), rows)
