# SPDX-License-Identifier: Apache-2.0
"""Optional user-defined limits on changes in decoder behavior."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields

from ..errors import check, integer, number
from .metrics import Comparison


@dataclass(frozen=True, slots=True)
class Violation:
    criterion: str
    expected: float | int
    observed: float | int


@dataclass(frozen=True, slots=True)
class Decision:
    criteria: Criteria
    violations: tuple[Violation, ...]

    @property
    def passed(self):
        return not self.violations if self.criteria.selected else None

    def describe(self):
        selected = {name: value for name, value in asdict(self.criteria).items() if value is not None}
        return {"criteria": selected, "passed": self.passed,
                "violations": [asdict(value) for value in self.violations]}


@dataclass(frozen=True, slots=True)
class Criteria:
    """Inclusive upper and lower bounds evaluated after the complete corpus."""

    min_targets: int | None = None
    min_agreement: float | None = None
    min_top_overlap: float | None = None
    max_mean_kl: float | None = None
    max_single_kl: float | None = None
    max_mean_js: float | None = None
    max_mean_variation: float | None = None
    max_nll_delta: float | None = None
    max_logit_rms: float | None = None
    max_logit_error: float | None = None

    def __post_init__(self):
        for field in fields(self):
            name = field.name
            value = getattr(self, name)
            if value is None:
                continue
            if name == "min_targets":
                limit = integer(value, "minimum scored targets", 1)
            elif name in ("min_agreement", "min_top_overlap", "max_mean_variation"):
                limit = number(value, name, 0., 1.)
            elif name == "max_nll_delta":
                limit = number(value, name)
            else:
                limit = number(value, name, 0.)
            object.__setattr__(self, name, limit)

    @property
    def selected(self):
        return any(getattr(self, field.name) is not None for field in fields(self))

    def decide(self, comparison):
        check(isinstance(comparison, Comparison) and comparison.count > 0, "expected a nonempty comparison")
        observed = {
            "min_targets": comparison.count,
            "min_agreement": comparison.greedy_agreement,
            "min_top_overlap": comparison.top_overlap,
            "max_mean_kl": comparison.mean_kl,
            "max_single_kl": comparison.max_kl,
            "max_mean_js": comparison.mean_js,
            "max_mean_variation": comparison.mean_variation,
            "max_nll_delta": comparison.mean_nll_delta,
            "max_logit_rms": comparison.logit_rms,
            "max_logit_error": comparison.logit_max,
        }
        violations = []
        for name, actual in observed.items():
            limit = getattr(self, name)
            if limit is None:
                continue
            accepted = actual >= limit if name.startswith("min_") else actual <= limit
            if not accepted:
                violations.append(Violation(name, limit, actual))
        return Decision(self, tuple(violations))
