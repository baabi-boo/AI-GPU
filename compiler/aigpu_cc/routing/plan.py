# SPDX-License-Identifier: Apache-2.0
"""Reusable typed program for named adapter slots with dynamic routing indices."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib

from ..adapters.lower import graph_work
from ..ir import Graph, InvalidIR, fingerprint
from ..ir.codec import encode_json, type_record
from .layout import BASE, Access, Control, Names, Policy, Table, controls, tables, validate_banks
from .lower import lower


@dataclass(frozen=True, slots=True, init=False)
class Plan:
    """Compile table dimensions once. The graph does not embed any adapter payloads."""

    original: Graph = field(repr=False)
    policy: Policy
    labels: tuple[str, ...]
    controls: tuple[Control, ...]
    tables: tuple[Table, ...]
    accesses: tuple[Access, ...]
    graph: Graph = field(repr=False)
    digest: str

    def __init__(self, banks, *, policy=Policy(), groups=None, reserves=None):
        ordered = validate_banks(banks, policy)
        original = next(iter(ordered.values())).plan.original
        names = Names(original.values)
        storage = tables(ordered, policy, names, reserves)
        selectors = controls(original, storage, names, policy, groups)
        graph, accesses = lower(original, storage, selectors, policy, names)
        object.__setattr__(self, "original", original)
        object.__setattr__(self, "policy", policy)
        object.__setattr__(self, "labels", (BASE, *ordered))
        object.__setattr__(self, "controls", selectors)
        object.__setattr__(self, "tables", storage)
        object.__setattr__(self, "accesses", accesses)
        object.__setattr__(self, "graph", graph)
        key = hashlib.sha256(encode_json(self.describe())).hexdigest()
        object.__setattr__(self, "digest", key)

    @property
    def arguments(self):
        return {arg.name: arg.type for arg in self.original.inputs}

    @property
    def parameters(self):
        return {key: spec for table in self.tables for key, spec in table.types.items()}

    @property
    def indices(self):
        return {control.input: control.type for control in self.controls}

    @property
    def table_bytes(self):
        return sum(t.nbytes for t in self.tables)

    @property
    def request_bytes(self):
        return sum(t.nbytes for t in (*self.arguments.values(), *self.indices.values()))

    @property
    def site_control(self):
        return {site: control for control in self.controls for site in control.sites}

    @property
    def site_table(self):
        return {site: table for table in self.tables for site in table.geometry.sites}

    def bind(self, banks):
        from .resident import Model
        return Model(self, banks)

    def slot(self, label):
        if type(label) is not str or label not in self.labels:
            raise InvalidIR(f"unknown adapter label {label!r}")
        return self.labels.index(label)

    def control(self, name):
        for control in self.controls:
            if control.name == name:
                return control
        raise InvalidIR(f"unknown routing control {name!r}")

    def describe(self):
        return {
            "format": "aigpu.routing.plan.v1", "original_sha256": fingerprint(self.original),
            "graph_sha256": fingerprint(self.graph), "policy": asdict(self.policy),
            "labels": self.labels, "table_bytes": self.table_bytes, "request_bytes": self.request_bytes,
            "controls": [r.describe() for r in self.controls],
            "tables": [t.describe() for t in self.tables],
            "access": [r.describe() for r in self.accesses],
            "source_arguments": {k: type_record(t) for k, t in self.arguments.items()},
            "nodes": len(self.graph.nodes), "work": graph_work(self.graph),
            "selected_bytes_before_reuse": sum(site.selected_bytes for site in self.accesses),
        }
