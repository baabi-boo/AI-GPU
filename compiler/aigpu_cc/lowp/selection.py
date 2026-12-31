# SPDX-License-Identifier: Apache-2.0
"""Compare whole-program rewrites over an identical, byte-pinned set of examples."""

from __future__ import annotations

from dataclasses import dataclass, replace
import math

from ..ir import InvalidIR, fingerprint
from ..ir.types import MAX_ADDRESS, check_name, integer
from .checkpoint import Archive
from .deployment import Deployment
from .qualification import Batch, Bounds, Evidence, Gates, admit, qualify


@dataclass(frozen=True, slots=True)
class Variant:
    """A previously prepared conversion and its optional open weight store."""

    name: str
    deployment: Deployment
    archive: Archive | None = None

    def __post_init__(self):
        check_name(self.name, "variant")
        if type(self.deployment) is not Deployment:
            raise InvalidIR("expected a packed deployment")
        change = self.deployment.change
        if self.archive is not None:
            if (type(self.archive) is not Archive
                    or self.archive.catalog.digest() != change.selection.catalog_sha256):
                raise InvalidIR(f"{self.name}: wrong packed archive")
        elif change.external:
            raise InvalidIR(f"{self.name}: external packed archive required")


@dataclass(frozen=True, slots=True)
class Trial:
    """Output error is pooled across every output element and every case. Taps gate only."""

    name: str
    evidence: Evidence

    @property
    def accepted(self):
        return self.evidence.accepted

    @property
    def nbytes(self):
        return self.evidence.packed_bytes

    @property
    def rms(self):
        if not self.accepted:
            return None
        outputs = [out for obs in self.evidence.observations for out in obs.numeric.outputs]
        squares = math.fsum(out.elements*out.rmse**2 for out in outputs)
        return math.sqrt(squares / sum(out.elements for out in outputs))

    @property
    def maximum(self):
        return max(out.max_abs for obs in self.evidence.observations for out in obs.numeric.outputs)

    @property
    def min_agreement(self):
        if self.evidence.gates.classification is None:
            return None
        return min(obs.classification.match for obs in self.evidence.observations)

    def describe(self):
        return {
            "name": self.name,
            "accepted": self.accepted,
            "rejected": self.evidence.rejected,
            "packed_bytes": self.nbytes,
            "pooled_output_rmse": self.rms,
            "maximum_absolute": self.maximum,
            "minimum_class_match": self.min_agreement,
            "deployment_sha256": self.evidence.deployment_sha256,
            "evidence_sha256": self.evidence.digest(),
        }


@dataclass(frozen=True, slots=True)
class Comparison:
    """The nondominated accepted alternatives, in ascending packed operand bytes."""

    trials: tuple[Trial, ...]

    def __post_init__(self):
        if type(self.trials) is not tuple or not self.trials or not all(type(t) is Trial for t in self.trials):
            raise InvalidIR("expected a nonempty tuple of qualified alternatives")
        names = set()
        revisions = set()
        original = self.trials[0].evidence
        inputs = tuple((o.name, o.input_sha256) for o in original.observations)
        for trial in self.trials:
            evidence = trial.evidence
            if trial.name in names or evidence.deployment_sha256 in revisions:
                raise InvalidIR("duplicate variant name or deployment")
            names.add(trial.name)
            revisions.add(evidence.deployment_sha256)
            if (evidence.source_sha256 != original.source_sha256 or evidence.gates != original.gates
                    or evidence.bounds != original.bounds or evidence.admission.baseline != original.admission.baseline):
                raise InvalidIR("incomparable source, outputs or policies")
            if tuple((o.name, o.input_sha256) for o in evidence.observations) != inputs:
                raise InvalidIR("qualification cases or payload digests differ")

    @property
    def frontier(self):
        best = math.inf
        keep = []
        ordered = sorted((t for t in self.trials if t.accepted), key=lambda t: (t.nbytes, t.rms))
        for trial in ordered:
            error = trial.rms
            if error < best:
                keep.append(trial)
                best = error
        return tuple(keep)

    def choose(self, *, capacity: int = MAX_ADDRESS, criterion: str = "error"):
        """Minimize pooled RMSE under capacity, or minimize bytes among accepted variants."""
        integer(capacity, "packed operand capacity", 1, MAX_ADDRESS)
        if criterion not in ("error", "size"):
            raise InvalidIR("criterion must be error or size")
        fitting = [t for t in self.frontier if t.nbytes <= capacity]
        if not fitting:
            raise InvalidIR(f"no accepted variant fits {capacity} bytes")
        return fitting[0] if criterion == "size" else fitting[-1]

    def describe(self):
        return {
            "source_sha256": self.trials[0].evidence.source_sha256,
            "frontier": [t.name for t in self.frontier],
            "trials": [t.describe() for t in self.trials],
            "estimated_reference_work": sum(t.evidence.admission.total_work for t in self.trials),
        }


def compare(variants: list[Variant] | tuple[Variant, ...], batches: tuple[Batch, ...] | list[Batch], *,
            gates: Gates = Gates(), bounds: Bounds = Bounds()) -> Comparison:
    """Admit all trials before reading payloads. Pin every input after the first observation."""
    if (type(variants) not in (list, tuple) or not 1 <= len(variants) <= 64
            or any(type(v) is not Variant for v in variants)):
        raise InvalidIR("supply 1–64 variants")
    candidates = tuple(variants)
    if len({v.name for v in candidates}) != len(candidates):
        raise InvalidIR("duplicate variant name")
    if len({v.deployment.digest() for v in candidates}) != len(candidates):
        raise InvalidIR("duplicate deployment")
    if len({fingerprint(v.deployment.source) for v in candidates}) != 1:
        raise InvalidIR("variants must originate from the same graph")
    if type(bounds) is not Bounds or bounds.max_records < len(candidates):
        raise InvalidIR("provide enough comparison records for each variant")
    # All candidates have identical output sets by construction. Taps
    # are comparable only if they were requested on the same products.
    allowance = replace(bounds, max_records=bounds.max_records//len(candidates))
    total = 0
    names = None
    for variant in candidates:
        plan = admit(variant.deployment, batches, gates=gates, bounds=allowance)
        if names is not None and names != plan.baseline.outputs:
            raise InvalidIR("select identical intermediate products when gating taps")
        names = plan.baseline.outputs
        total += plan.total_work
    if total > bounds.max_total_work:
        raise InvalidIR("comparison would exceed the corpus work limit")
    frozen = tuple(batches)
    observations = []
    for variant in candidates:
        result = qualify(variant.deployment, frozen, gates=gates, bounds=bounds, archive=variant.archive)
        observations.append(Trial(variant.name, result))
        frozen = result.cases()
    return Comparison(tuple(observations))
