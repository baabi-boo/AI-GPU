# SPDX-License-Identifier: Apache-2.0
"""Require equivalent host semantics before measuring distinct kernel specializations."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from types import MappingProxyType
from typing import Mapping

from aigpu_cc import Tensor, reference, rv64
from aigpu_cc.ir.codec import encode_json
from aigpu_cc.ir.shape import MOVEMENT
from aigpu_cc.rv64.build import sha256

from ..contracts import require
from ..kernel import Compilation
from .design import Design
from .samples import Case, Corpus, content_digest
from .select import Selection, select


class Disagreement(ArithmeticError):
    """A semantic check failed. The affected design cannot be ranked."""

    def __init__(self, case: str, variant: int, phase: str, comparisons: tuple[rv64.Comparison, ...]):
        self.case = case
        self.variant = variant
        self.phase = phase
        self.comparisons = comparisons
        bad = next(item for item in comparisons if not item.passed)
        super().__init__(f"{case}: configuration {variant} {phase}, {bad.name}: "
                         f"{bad.unacceptable} unacceptable elements, first at {bad.first_mismatch}")


def _movement(variant: Compilation) -> set[str]:
    graph = variant.graph
    exact = {value.name for value in (*graph.inputs, *graph.constants)}
    for node in graph.nodes:
        if node.kind in MOVEMENT and node.kind != "scatter_add" and set(node.inputs) <= exact:
            exact.add(node.name)
    return {name for name, tensor in variant.lowered.outputs if tensor in exact}


@dataclass(frozen=True, slots=True)
class Comparison:
    reference_sha256: str
    actual_sha256: str
    comparisons_sha256: str
    tensors: int
    exact_tensors: int
    elements: int
    different_bits: int
    max_absolute_finite: float
    max_relative_nonzero_finite: float

    @classmethod
    def checked(cls, checks: tuple[rv64.Comparison, ...]) -> Comparison:
        require(bool(checks) and all(c.passed for c in checks), "missing successful comparison")
        reference_digests = {c.name: c.reference_sha256 for c in checks}
        actual_digests = {c.name: c.device_sha256 for c in checks}
        return cls(
            sha256(encode_json(reference_digests)),
            sha256(encode_json(actual_digests)),
            sha256(encode_json([c.describe() for c in checks])),
            len(checks), sum(c.exact for c in checks), sum(c.elements for c in checks),
            sum(c.different_bits for c in checks),
            max(c.max_absolute_finite for c in checks),
            max(c.max_relative_nonzero_finite for c in checks),
        )


def _compare(design: Design, variant: Compilation, index: int, case: Case, phase: str,
             expected: Mapping[str, Tensor], actual: Mapping[str, Tensor]) -> Comparison:
    require(set(expected) == set(actual), "candidate changed the published tensor set")
    raw = _movement(design.baseline) | _movement(variant)
    checks = tuple(rv64.compare_tensor(
        key, expected[key], actual[key],
        rv64.Tolerance() if key in raw else design.policy.tolerance,
    ) for key in design.baseline.output_names)
    if not all(item.passed for item in checks):
        raise Disagreement(case.name, index, phase, checks)
    return Comparison.checked(checks)


@dataclass(frozen=True, slots=True)
class CrossCheck:
    """Candidate checked against the common baseline and optional external result."""

    baseline: Comparison
    supplied: Comparison | None


@dataclass(frozen=True, slots=True)
class Golden:
    design: Design
    case: Case
    outputs: Mapping[str, Tensor]

    @classmethod
    def compute(cls, design: Design, case: Case) -> Golden:
        case.check(design)
        variant = design.baseline
        values = reference.evaluate(variant.graph, case.inputs, limits=design.policy.limits)
        outputs = MappingProxyType(variant.outputs(values))
        if case.expected is not None:
            _compare(design, variant, design.space.baseline, case, "baseline vs supplied",
                     case.expected, outputs)
        return cls(design, case, outputs)

    def check(self, variant: Compilation, index: int, phase: str,
              outputs: Mapping[str, Tensor]) -> CrossCheck:
        baseline = _compare(self.design, variant, index, self.case, f"{phase} vs baseline",
                            self.outputs, outputs)
        supplied = None
        if self.case.expected is not None:
            supplied = _compare(self.design, variant, index, self.case, f"{phase} vs supplied",
                                self.case.expected, outputs)
        return CrossCheck(baseline, supplied)

    def host(self, variant: Compilation, index: int) -> CrossCheck:
        if index == self.design.space.baseline:
            outputs = self.outputs
        else:
            values = reference.evaluate(variant.graph, self.case.inputs, limits=self.design.policy.limits)
            outputs = variant.outputs(values)
        return self.check(variant, index, "host specialization", outputs)

    def device(self, variant: Compilation, index: int, result: rv64.Result) -> DeviceCheck:
        try:
            own = rv64.compare_graph(variant.graph, self.case.inputs, result.outputs,
                                     self.design.policy.tolerance, limits=self.design.policy.limits)
        except rv64.Mismatch as exc:
            raise Disagreement(self.case.name, index, "device vs original graph", exc.comparisons) from exc
        outputs = variant.outputs(result.outputs)
        checked = self.check(variant, index, "device", outputs)
        return DeviceCheck(Comparison.checked(own), checked, content_digest(outputs))


@dataclass(frozen=True, slots=True)
class DeviceCheck:
    original_graph: Comparison
    cross_check: CrossCheck
    outputs_sha256: str


@dataclass(frozen=True, slots=True)
class Preflight:
    corpus: Corpus
    selection: Selection
    golden: tuple[Golden, ...]
    comparisons: tuple[tuple[CrossCheck, ...], ...]

    def describe(self) -> dict:
        return {
            "format": "aigpu.jit.preflight.v1",
            "selection": self.selection.describe(),
            "corpus": self.corpus.describe(),
            "corpus_sha256": self.corpus.digest(),
            "baseline_outputs": [content_digest(item.outputs) for item in self.golden],
            "comparisons": [
                {"index": index, "cases": [asdict(item) for item in cases]}
                for index, cases in zip(self.selection.selected, self.comparisons, strict=True)
            ],
        }

    def digest(self) -> str:
        return sha256(encode_json(self.describe()))


def prepare(corpus: Corpus) -> Preflight:
    """Interpret every admitted specialization before invoking a native tool."""
    require(type(corpus) is Corpus, "expected immutable tuning cases")
    design = corpus.design
    selection = select(design, cases=len(corpus.cases))
    return _prepare(corpus, selection)


def _prepare(corpus: Corpus, selection: Selection) -> Preflight:
    design = corpus.design
    selection.check()
    expected = tuple(Golden.compute(design, case) for case in corpus.cases)
    checks = []
    for index in selection.selected:
        variant = design.compile(index)
        require(variant.key() == selection.forecast(index).variant_key, "specialization changed")
        checks.append(tuple(item.host(variant, index) for item in expected))
    return Preflight(corpus, selection, expected, tuple(checks))
