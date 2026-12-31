# SPDX-License-Identifier: Apache-2.0
"""Immutable tuning datasets, independent expected values and workload keys."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from aigpu_cc import Builder, Tensor
from aigpu_cc.ir.codec import encode_json, type_record
from aigpu_cc.ir.types import check_name, integer
from aigpu_cc.passes import CapacityError
from aigpu_cc.rv64.build import sha256

from ..capture import feeds
from ..contracts import require
from ..signature import Kind
from .design import Design
from .policy import MAX_CASES


def _freeze(tensors: Mapping[str, Tensor]):
    require(isinstance(tensors, Mapping) and len(tensors) <= 128, "expected a map of named tensors")
    values = {}
    for name, tensor in tensors.items():
        check_name(name, "sample argument")
        require(type(tensor) is Tensor, f"expected immutable Tensor for {name}")
        values[name] = tensor
    return MappingProxyType(values)


def describe_values(tensors: Mapping[str, Tensor]) -> dict:
    return {k: {"type": type_record(t.type), "sha256": t.digest()} for k, t in tensors.items()}


def content_digest(tensors: Mapping[str, Tensor]) -> str:
    return sha256(encode_json(describe_values(tensors)))


def _output_types(design: Design) -> dict:
    baseline = design.baseline
    return {name: baseline.signature.named(name).spec for name in baseline.output_names}


def _check_bytes(design, count, expected):
    total = count * design.bytes_per_case + expected * sum(t.nbytes for t in _output_types(design).values())
    if total > design.policy.budget.corpus_bytes:
        raise CapacityError(f"case inputs, baseline outputs and supplied expectations need {total} bytes")
    return total


@dataclass(frozen=True, slots=True)
class Case:
    name: str
    inputs: Mapping[str, Tensor]
    weight: int = 1
    expected: Mapping[str, Tensor] | None = None

    def __post_init__(self):
        check_name(self.name, "case")
        integer(self.weight, "case weight", 1, 1_000_000)
        object.__setattr__(self, "inputs", _freeze(self.inputs))
        if self.expected is not None:
            object.__setattr__(self, "expected", _freeze(self.expected))

    @classmethod
    def snapshot(cls, design: Design, arguments: Mapping[str, object], *, name: str = "main",
                 weight: int = 1, expected: Mapping[str, object] | None = None) -> Case:
        """Read only live storage. Output-only buffers may remain uninitialized."""
        require(type(design) is Design, "expected a search design")
        _check_bytes(design, 1, int(expected is not None))
        inputs = design.baseline.inputs(arguments)
        if expected is None:
            return cls(name, inputs, weight)
        require(isinstance(expected, Mapping) and set(expected) == set(design.baseline.output_names),
                "provide expected values for exactly the published outputs")
        signature = design.baseline.signature
        targets = {k: signature.named(k).tensor(value) for k, value in expected.items()}
        return cls(name, inputs, weight, targets)

    @classmethod
    def read(cls, design: Design, checkpoint: str | Path | None, *, name: str = "main",
             weight: int = 1, expected: str | Path | None = None) -> Case:
        """Read a safetensors checkpoint for the inputs and optional independent outputs."""
        require(type(design) is Design, "expected a search design")
        _check_bytes(design, 1, int(expected is not None))
        inputs = feeds(design.baseline, checkpoint)
        if expected is None:
            return cls(name, inputs, weight)
        from aigpu_cc.frontend import read_checkpoint

        builder = Builder("expected")
        results = [builder.input(k, t) for k, t in _output_types(design).items()]
        witness = builder.finish(*results)
        return cls(name, inputs, weight, read_checkpoint(witness, expected, max_bytes=design.bytes_per_case))

    def describe(self) -> dict:
        return {
            "name": self.name, "weight": self.weight, "inputs": describe_values(self.inputs),
            "expected": None if self.expected is None else describe_values(self.expected),
        }

    def check(self, design: Design):
        design.baseline.graph.bindings(self.inputs)
        if self.expected is not None:
            actual = {k: t.type for k, t in self.expected.items()}
            require(actual == _output_types(design), f"wrong expected types in {self.name}")

    def key(self, design: Design) -> dict:
        """Static shapes are always part of dispatch. Named scalars specialize by bits."""
        self.check(design)
        signature = design.baseline.signature
        entries = {}
        for name in design.space.key:
            arg = signature.named(name)
            record = arg.describe()
            if arg.kind is Kind.SCALAR:
                record["scalar_sha256"] = self.inputs[name].digest()
            entries[name] = record
        return {"design_sha256": design.digest(), "key": entries}


@dataclass(frozen=True, slots=True)
class Corpus:
    """One or more cases with identical dispatch keys, measured in declaration order."""

    design: Design
    cases: tuple[Case, ...]

    def __post_init__(self):
        require(type(self.design) is Design, "expected a tuning design")
        require(type(self.cases) in (tuple, list) and 1 <= len(self.cases) <= MAX_CASES
                and all(type(c) is Case for c in self.cases), "expected a bounded sequence of cases")
        object.__setattr__(self, "cases", tuple(self.cases))
        _check_bytes(self.design, len(self.cases), self.expectations)
        require(len({c.name for c in self.cases}) == len(self.cases), "duplicate tuning case name")
        signature = self.design.baseline.signature
        for case in self.cases:
            case.check(self.design)
            for name in self.design.space.key:
                if signature.named(name).kind is Kind.SCALAR:
                    require(self.cases[0].inputs[name] == case.inputs[name],
                            f"tuning key value for {name} differs across cases")

    @property
    def expectations(self) -> int:
        return sum(case.expected is not None for case in self.cases)

    @property
    def nbytes(self) -> int:
        return _check_bytes(self.design, len(self.cases), self.expectations)

    @property
    def key(self) -> str:
        return sha256(encode_json(self.cases[0].key(self.design)))

    def describe(self) -> dict:
        return {
            "key_sha256": self.key,
            "cases": [case.describe() for case in self.cases],
            "input_and_reference_bytes": self.nbytes,
        }

    def digest(self) -> str:
        return sha256(encode_json(self.describe()))

    @classmethod
    def read(cls, design: Design, records: list, *, max_bytes: int | None = None) -> Corpus:
        """Load named checkpoints, checking aggregate limits before opening the first file."""
        require(type(records) is list and 1 <= len(records) <= MAX_CASES,
                "expected a bounded list of case files")
        names = set()
        expected = 0
        for record in records:
            require(type(record) is dict and {"name", "inputs"} <= set(record)
                    and set(record) <= {"name", "inputs", "expected", "weight"},
                    "a case file needs name, inputs and optional expected and weight")
            name = check_name(record["name"], "case")
            require(name not in names, "repeated case name")
            names.add(name)
            integer(record.get("weight", 1), "case weight", 1, 1_000_000)
            for key in ("inputs", "expected"):
                path = record.get(key)
                require(path is None or type(path) is str and path, f"expected a {key} path or null")
            expected += int(record.get("expected") is not None)
        size = _check_bytes(design, len(records), expected)
        if max_bytes is not None and size > integer(max_bytes, "input capacity", 0, (1 << 63) - 1):
            raise CapacityError("tuning cases exceed the remaining input capacity")
        return cls(design, tuple(
            Case.read(design, entry["inputs"], name=entry["name"], weight=entry.get("weight", 1),
                      expected=entry.get("expected")) for entry in records))
