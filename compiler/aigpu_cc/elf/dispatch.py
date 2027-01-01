# SPDX-License-Identifier: Apache-2.0
"""Select among linked kernels for one exact graph under explicit resource constraints."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from ..ir import Graph, Tensor, fingerprint
from ..ir.codec import encode_json
from ..ir.types import check_name
from ..rv64.build import sha256
from .archive import Library, MAX_PROGRAMS
from .encoding import require
from .footprint import Constraints, priorities
from .program import Program


def _digest(name):
    require(type(name) is str and len(name) == 64 and set(name) <= set("0123456789abcdef"),
            "expected a graph fingerprint")


@dataclass(frozen=True, slots=True)
class Request:
    """Identify a graph by all of its input, constant, operator and output bits.

    Kernels compiled from a common graph can still use different
    floating-point evaluation orders. Limit allowed aliases to
    approved implementations or measure and compare the variants
    using a caller-selected acceptance tolerance.
    """

    graph_sha256: str
    constraints: Constraints = Constraints()
    priorities: tuple[str, ...] = ("launches", "spill_bytes", "entry_words")
    aliases: tuple[str, ...] | None = None

    def __post_init__(self):
        _digest(self.graph_sha256)
        require(type(self.constraints) is Constraints, "expected explicit dispatch constraints")
        object.__setattr__(self, "priorities", priorities(self.priorities))
        if self.aliases is not None:
            require(type(self.aliases) in (tuple, list) and 1 <= len(self.aliases) <= MAX_PROGRAMS,
                    "expected a bounded list of admitted aliases")
            names = tuple(check_name(k, "kernel alias") for k in self.aliases)
            require(len(set(names)) == len(names), "repeated kernel alias in request")
            object.__setattr__(self, "aliases", tuple(sorted(names)))

    @classmethod
    def for_graph(cls, graph: Graph, **settings):
        require(type(graph) is Graph, "expected an exact source graph")
        return cls(fingerprint(graph), **settings)

    def describe(self):
        return {
            "graph_sha256": self.graph_sha256,
            "constraints": self.constraints.describe(),
            "priorities": self.priorities,
            "allowed_aliases": self.aliases,
        }


@dataclass(frozen=True, slots=True)
class Candidate:
    alias: str
    program: Program
    costs: tuple[int, ...]
    violations: tuple[str, ...]

    @property
    def admitted(self):
        return not self.violations

    @property
    def ranking(self):
        return self.costs, self.alias

    def dominates(self, other):
        """A strict improvement without regressing another requested metric."""
        require(type(other) is Candidate and self.admitted and other.admitted
                and len(self.costs) == len(other.costs), "expected two admissible alternatives")
        return self.costs != other.costs and all(a <= b for a, b in zip(self.costs, other.costs, strict=True))

    def describe(self):
        return {
            "alias": self.alias,
            "module_sha256": self.program.module.digest(),
            "elf_sha256": self.program.digest,
            "admitted": self.admitted,
            "costs": self.costs,
            "violations": self.violations,
        }


@dataclass(frozen=True, slots=True, init=False)
class Decision:
    """Inspect all compilation variants, including explicit reasons for every rejection."""

    library: Library
    request: Request
    candidates: tuple[Candidate, ...]
    order: tuple[Candidate, ...]

    def __init__(self, library: Library, request: Request):
        require(type(library) is Library and type(request) is Request, "expected a library and a dispatch request")
        if request.aliases is not None:
            for name in request.aliases:
                program = library[name]
                require(program.graph_sha256 == request.graph_sha256, f"{name}: different source graph")
        candidates = []
        for name, program in library.programs.items():
            issues = []
            if program.graph_sha256 != request.graph_sha256:
                issues.append("different source graph")
            if request.aliases is not None and name not in request.aliases:
                issues.append("outside the requested alias set")
            issues.extend(request.constraints.violations(program.footprint))
            costs = tuple(getattr(program.footprint, metric) for metric in request.priorities)
            candidates.append(Candidate(name, program, costs, tuple(issues)))
        order = sorted((c for c in candidates if c.admitted), key=lambda choice: choice.ranking)
        object.__setattr__(self, "library", library)
        object.__setattr__(self, "request", request)
        object.__setattr__(self, "candidates", tuple(candidates))
        object.__setattr__(self, "order", tuple(order))

    @property
    def selected(self):
        if not self.order:
            failures = ", ".join(f"{c.alias} ({', '.join(c.violations)})" for c in self.candidates)
            require(False, f"no admissible kernel for the requested graph, checked {failures}")
        return self.order[0]

    @property
    def frontier(self):
        return tuple(candidate for candidate in self.order
                     if not any(other.dominates(candidate) for other in self.order))

    def run(self, session, inputs: Mapping[str, Tensor], destination=None, *, timeout_s=120):
        """Dispatch the static first choice without retry or implicit arithmetic fallback."""
        return self.selected.program.run(session, inputs, destination, timeout_s=timeout_s,
                                         constraints=self.request.constraints)

    def describe(self):
        return {
            "library_sha256": self.library.digest, "request": self.request.describe(),
            "selected": self.selected.alias if self.order else None,
            "candidates": [candidate.describe() for candidate in self.candidates],
            "admitted_order": tuple(c.alias for c in self.order),
            "frontier": tuple(c.alias for c in self.frontier),
        }

    def digest(self):
        return sha256(encode_json(self.describe()))
