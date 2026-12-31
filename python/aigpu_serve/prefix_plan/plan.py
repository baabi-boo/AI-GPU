# SPDX-License-Identifier: Apache-2.0
"""Place reusable prompts under combined archive storage and file-count limits."""

from __future__ import annotations

from dataclasses import dataclass, replace

from ..errors import boolean, check, state
from ..prefill import PrefixCatalog
from .solver import Budget, Exact, Greedy, Search, SearchLimit, SearchLimits
from .workload import Use, Workload


@dataclass(frozen=True, slots=True)
class Plan:
    profile: Workload
    budget: Budget
    search: Search
    usage: tuple[Use, ...]

    @property
    def saved_tokens(self):
        return self.search.choice.saving

    @property
    def bytes(self):
        return self.search.choice.size

    @property
    def optimal(self):
        """True if optimal token savings are proven, regardless of tie breaking."""
        return self.search.bound == self.saved_tokens

    def summary(self, *, inventory=False):
        boolean(inventory, "include selected files")
        profile = self.profile
        search = self.search
        hits = sum(item.requests for item in self.usage)
        projected = profile.input_tokens - profile.cached_tokens - self.saved_tokens
        result = {
            "index_sha256": profile.inventory,
            "budget": {"archive_bytes": self.budget.archive_bytes, "slots": self.budget.slots},
            "algorithm": search.algorithm,
            "optimal_saving": self.optimal,
            "upper_bound": search.bound,
            "fallback": search.fallback,
            "work": {"combinations": search.combinations, "states": search.states,
                     "demand_visits": search.demand_visits},
            "profile": {
                "rows": profile.rows, "requests": profile.requests, "input_tokens": profile.input_tokens,
                "ram_tokens": profile.cached_tokens, "minimum_saving": profile.minimum_saving,
                "matching_requests": profile.matching_requests, "candidates": len(profile.prefixes),
                "inventory_bytes": profile.total_bytes, "unrestricted_saving": profile.available,
            },
            "projection": {
                "files": len(self.usage), "archive_bytes": self.bytes,
                "additional_cached_tokens": self.saved_tokens,
                "remaining_prefill_tokens": projected, "archive_reads": hits,
                "read_bytes": sum(row.read_bytes for row in self.usage),
            },
        }
        if inventory:
            result["selected"] = [row.summary() for row in self.usage]
        return result

    def materialize(self, catalog):
        """Verify and return an inventory view. This never removes unused files."""
        check(isinstance(catalog, PrefixCatalog) and catalog.digest == self.profile.inventory,
              "plan does not refer to this inventory")
        check(self.usage, "the plan selected no useful prefix")
        result = catalog.subset(item.ticket for item in self.usage)
        state(result.wire_bytes == self.bytes and result.shape.entries == len(self.usage),
              "materialized catalog differs from plan")
        return result


def _search(profile, budget, algorithm, limits):
    if algorithm == "greedy":
        return Greedy(profile, budget, limits).run()
    solver = Exact(profile, budget, limits)
    try:
        return solver.run()
    except SearchLimit as exc:
        if algorithm == "exact":
            raise
        reason = str(exc)
    # Run the bounded approximation after releasing the exact solver's
    # partial table. Keep both sets of work counters in the report.
    approximation = Greedy(profile, budget, limits).run()
    return replace(approximation, fallback=reason, combinations=solver.combinations,
                   states=solver.states)


def plan(profile, budget, *, algorithm="auto", limits=SearchLimits()):
    """Maximize additional cached tokens over a fixed, frequency-weighted profile."""
    check(isinstance(profile, Workload), "expected an aggregate workload")
    check(isinstance(budget, Budget), "expected an archive budget")
    check(algorithm in ("auto", "exact", "greedy"), "unknown selection algorithm")
    check(isinstance(limits, SearchLimits), "expected search limits")
    search = _search(profile, budget, algorithm, limits)
    selected = search.choice
    usage = profile.usage(selected.mask)
    state(len(usage) == selected.count and all(item.requests > 0 for item in usage),
          "a selected file has no clients")
    state(sum(item.ticket.wire_bytes for item in usage) == selected.size,
          "prefix storage accounting mismatch")
    state(sum(item.saved_tokens for item in usage) == selected.saving,
          "prefix benefit accounting mismatch")
    state(budget.accepts(selected.size, selected.count), "selected files exceed budget")
    state(selected.saving <= search.bound <= profile.available, "invalid prefix savings bound")
    return Plan(profile, budget, search, usage)
