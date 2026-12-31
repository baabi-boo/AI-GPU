# SPDX-License-Identifier: Apache-2.0
"""Check a two-of-four deployment against the original graph on named samples."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
import hashlib

from .. import sparse
from ..ir import Graph, InvalidIR, Tensor
from ..ir.codec import encode_json
from ..ir.types import integer
from ..passes import CapacityError
from ..reference import Limits, evaluate
from ..simt.replay import ReplayLimits
from .compare import Comparison, Mismatch, Tolerance, compare_outputs
from .flash_verify import replay_scheduled
from .plan import Options, Plan, lower


@dataclass(frozen=True, slots=True)
class SparsePolicy:
    """Corpus caps plus per-evaluation CPU and matrix replay limits."""

    tolerance: Tolerance = Tolerance()
    reference: Limits = Limits()
    replay: ReplayLimits = ReplayLimits()
    max_cases: int = 16
    max_input_bytes: int = 256 << 20
    require_saving: bool = False

    def __post_init__(self):
        integer(self.max_cases, "sparse sample limit", 1, 128)
        integer(self.max_input_bytes, "sparse sample byte limit", 1, 1 << 42)
        if type(self.require_saving) is not bool:
            raise InvalidIR("sparse constant saving control must be boolean")
        if type(self.tolerance) is not Tolerance or type(self.reference) is not Limits:
            raise InvalidIR("expected a sparse comparison policy and bounded reference limits")
        if type(self.replay) is not ReplayLimits:
            raise InvalidIR("expected sparse matrix replay limits")

    def admit(self, projection, count):
        if type(projection) is not sparse.Projection:
            raise InvalidIR("expected a static projection")
        integer(count, "sparse sample count", 1, self.max_cases)
        graph = projection.graph
        if count * sum(arg.type.nbytes for arg in graph.inputs) > self.max_input_bytes:
            raise CapacityError("sparse input corpus exceeds byte limit")
        self.reference.check(graph.slice(graph.outputs, keep_inputs=True))


def _snapshot(graph: Graph, sample):
    if not isinstance(sample, Mapping):
        raise InvalidIR("expected a named input mapping per sample")
    result = dict(sample)
    graph.bindings(result)
    return result


def _digest(sample):
    return hashlib.sha256(encode_json({k: v.digest() for k, v in sample.items()})).hexdigest()


def _observe(graph, reference, outputs, tolerance):
    try:
        return compare_outputs(graph, reference, outputs, tolerance)
    except Mismatch as exc:
        return exc.comparisons


@dataclass(frozen=True, slots=True)
class SparseExample:
    """Both pruning alone and pruning plus scheduled arithmetic versus the unconverted graph."""

    input_sha256: str
    pruned: tuple[Comparison, ...]
    scheduled: tuple[Comparison, ...]
    matrices: int

    @property
    def passed(self):
        return all(item.passed for item in (*self.pruned, *self.scheduled))

    def describe(self):
        def table(observed):
            rows = []
            for item in observed:
                row = item.describe()
                row["candidate_sha256"] = row.pop("device_sha256")
                rows.append(row)
            return rows

        return {
            "input_sha256": self.input_sha256, "passed": self.passed,
            "converted_tensor_ir": table(self.pruned), "scheduled_host_replay": table(self.scheduled),
            "matrix_instructions": self.matrices,
        }


@dataclass(frozen=True, slots=True)
class SparseSelection:
    conversion: sparse.Conversion
    policy: SparsePolicy
    plan: Plan
    training: tuple[SparseExample, ...]
    validation: tuple[SparseExample, ...]

    @property
    def passed(self):
        space = self.conversion.bytes_saved > 0 or not self.policy.require_saving
        return space and all(item.passed for item in (*self.training, *self.validation))

    def checked_graph(self) -> Graph:
        """Release a graph only when all supplied end-to-end checks pass."""
        if self.policy.require_saving and self.conversion.bytes_saved <= 0:
            raise CapacityError("two-of-four conversion does not reduce live constant storage")
        for item in (*self.training, *self.validation):
            for comparisons in (item.pruned, item.scheduled):
                if any(not check.passed for check in comparisons):
                    raise Mismatch(comparisons)
        return self.conversion.graph

    def describe(self):
        return {
            "format": "aigpu.sparse.assessment.v1",
            "reference": "source-tensor-ir", "policy": asdict(self.policy),
            "conversion": self.conversion.describe(), "plan_sha256": self.plan.digest(),
            "options": self.plan.options.describe(), "passed": self.passed,
            "training": [item.describe() for item in self.training],
            "validation": [item.describe() for item in self.validation],
        }

    def digest(self):
        return hashlib.sha256(encode_json(self.describe())).hexdigest()


def _check_case(conversion, policy, plan, inputs):
    graph = conversion.projection.graph
    original = evaluate(graph, inputs, limits=policy.reference)
    converted = evaluate(conversion.graph, inputs, limits=policy.reference)
    pruned = _observe(graph, original, converted, policy.tolerance)
    del converted
    replay = replay_scheduled(plan, inputs, limits=policy.reference, matrix_limits=policy.replay)
    scheduled = _observe(graph, original, replay.outputs, policy.tolerance)
    return SparseExample(_digest(inputs), pruned, scheduled, replay.issued)


def _assess(conversion, policy, options, training, validation):
    if type(options) is not Options:
        raise InvalidIR("expected checked RV64 lowering options")
    policy.reference.check(conversion.graph)
    plan = lower(conversion.graph, options)
    if not any(s.sparse and s.operation.name == conversion.projection.node for s in plan.stages):
        raise InvalidIR("the converted projection has no named sparse stage after optimization")
    train = tuple(_check_case(conversion, policy, plan, feed) for feed in training)
    valid = tuple(_check_case(conversion, policy, plan, feed) for feed in validation)
    return SparseSelection(conversion, policy, plan, train, valid)


def assess_sparse(conversion: sparse.Conversion, samples: tuple[Mapping[str, Tensor], ...], *,
                  policy: SparsePolicy = SparsePolicy(), options: Options = Options()):
    """Assess existing compressed constants on a validation corpus, without fitting."""
    if type(conversion) is not sparse.Conversion or type(policy) is not SparsePolicy or type(samples) is not tuple:
        raise InvalidIR("expected a sparse conversion, policy and tuple of samples")
    policy.admit(conversion.projection, len(samples))
    feeds = tuple(_snapshot(conversion.projection.graph, sample) for sample in samples)
    return _assess(conversion, policy, options, (), feeds)


def select_sparse(projection: sparse.Projection, samples: tuple[Mapping[str, Tensor], ...], *,
                  validation: tuple[Mapping[str, Tensor], ...] = (), fit: sparse.FitPolicy = sparse.FitPolicy(),
                  policy: SparsePolicy = SparsePolicy(), options: Options = Options()):
    """Fit one projection using its original live producers, then confirm all graph outputs.

    Validation samples must be absent from the fitting corpus. These
    arithmetic checks use host interpreters. They establish neither
    device execution nor accuracy on unobserved inputs.
    """
    if (type(samples) is not tuple or not samples or type(validation) is not tuple
            or type(fit) is not sparse.FitPolicy or type(policy) is not SparsePolicy):
        raise InvalidIR("expected fitting and validation tuples with sparse policies")
    policy.admit(projection, len(samples)+len(validation))
    fit.admit(projection.geometry, (projection.feature_type,)*len(samples))
    training = tuple(_snapshot(projection.graph, sample) for sample in samples)
    holdout = tuple(_snapshot(projection.graph, sample) for sample in validation)
    seen = {_digest(feed) for feed in training}
    if any(_digest(feed) in seen for feed in holdout):
        raise InvalidIR("validation input also occurs in the fitting corpus")
    graph = projection.feature_graph
    activations = tuple(evaluate(graph, feed, limits=policy.reference)[projection.features]
                        for feed in training)
    conversion = projection.fit(activations, policy=fit)
    del activations
    return _assess(conversion, policy, options, training, holdout)


def verify_sparse(projection: sparse.Projection, samples: tuple[Mapping[str, Tensor], ...], *,
                  expected_sha256: str, **options):
    """Refit and re-evaluate, including validation decisions and all returned output digests."""
    if (type(expected_sha256) is not str or len(expected_sha256) != 64
            or any(c not in "0123456789abcdef" for c in expected_sha256)):
        raise InvalidIR("expected an assessment SHA-256 digest")
    result = select_sparse(projection, samples, **options)
    if result.digest() != expected_sha256:
        raise InvalidIR("sparse assessment digest differs")
    return result
