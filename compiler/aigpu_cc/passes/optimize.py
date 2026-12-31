# SPDX-License-Identifier: Apache-2.0
"""Checked compiler passes, bounded exact constant folding and change summaries."""

from __future__ import annotations

from dataclasses import dataclass, replace

from ..ir import ArithmeticFault, Constant, Graph, InvalidIR, Node, TensorType
from ..ir.shape import MOVEMENT
from ..ir.types import integer
from ..reference import Limits, element_work, evaluate_node
from .rewrite import (
    canonicalize, common_subexpressions, eliminate_dead, fold_transposes, fuse_epilogues,
)


@dataclass(frozen=True, slots=True)
class Optimization:
    canonicalize: bool = True
    fold_constants: bool = True
    cse: bool = True
    transpose_matmul: bool = True
    fuse_matmul: bool = True
    constant_bytes: int = 1 << 20
    constant_work: int = 1 << 20
    rounds: int = 3

    def __post_init__(self):
        for key in ("canonicalize", "fold_constants", "cse", "transpose_matmul", "fuse_matmul"):
            if type(getattr(self, key)) is not bool:
                raise InvalidIR(f"{key} must be a boolean")
        integer(self.constant_bytes, "constant byte budget", 0, 64 << 20)
        integer(self.constant_work, "constant evaluation budget", 0, 1 << 28)
        integer(self.rounds, "rewrite rounds", 1, 32)


@dataclass(frozen=True, slots=True)
class Change:
    transform: str
    iteration: int
    before: int
    after: int
    removed: tuple[str, ...]
    changed: tuple[str, ...]
    folded: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Optimized:
    graph: Graph
    changes: tuple[Change, ...]

    @property
    def folded(self) -> tuple[str, ...]:
        return tuple(name for change in self.changes for name in change.folded)


def _foldable(node: Node, types: tuple[TensorType, ...]) -> bool:
    # Operations slated for accelerator dispatch retain their provenance.
    if node.kind in ("matmul", "dot_scaled", "dot_sparse", "conv2d", "conv2d_dx", "conv2d_dw",
                     "attention", "block_load"):
        return False
    if node.kind in MOVEMENT and node.kind not in ("scatter_add", "pad"):
        return True
    return not node.type.dtype.floating and not any(t.dtype.floating for t in types)


def fold_constants(graph: Graph, *, max_bytes: int, max_work: int) -> Graph:
    """Fold exact live expressions under aggregate storage and scalar-work ceilings."""
    integer(max_bytes, "constant byte budget", 0, 64 << 20)
    integer(max_work, "constant work budget", 0, 1 << 28)
    graph = eliminate_dead(graph)
    if not max_bytes or not max_work:
        return graph
    constants = {value.name: value.value for value in graph.constants}
    keep = []
    limits = Limits(max_elements=max_bytes, max_work=max_work)
    for node in graph.nodes:
        if (node.type.nbytes > max_bytes
                or not all(name in constants for name in node.inputs)):
            keep.append(node)
            continue
        operands = tuple(constants[s] for s in node.inputs)
        types = tuple(t.type for t in operands)
        work = element_work(node, types)
        if (not _foldable(node, types) or work > max_work
                or any(t.numel > limits.max_elements for t in types)):
            keep.append(node)
            continue
        try:
            constants[node.name] = evaluate_node(node, operands, limits=limits)
        except ArithmeticFault as exc:
            raise InvalidIR(f"constant expression is undefined: {exc}") from exc
        max_bytes -= node.type.nbytes
        max_work -= work
    if len(keep) == len(graph.nodes):
        return graph
    optimized = replace(graph, constants=tuple(Constant(k, v) for k, v in constants.items()),
                        nodes=tuple(keep))
    return eliminate_dead(optimized)


def _signature(graph: Graph):
    return graph.name, graph.inputs, tuple((name, graph.types[name]) for name in graph.outputs)


def _compare(before: Graph, after: Graph, transform: str, iteration: int) -> Change:
    if _signature(before) != _signature(after):
        raise InvalidIR(f"{transform} altered the graph calling convention")
    removed = []
    changed = []
    folded = []
    for previous in before.values.values():
        current = after.values.get(previous.name)
        if current is None:
            removed.append(previous.name)
        elif isinstance(current, Constant) and isinstance(previous, Node):
            folded.append(previous.name)
        elif previous != current:
            changed.append(previous.name)
    return Change(transform, iteration, len(before.nodes), len(after.nodes),
                  tuple(removed), tuple(changed), tuple(folded))


def optimize(graph: Graph, options: Optimization = Optimization()) -> Optimized:
    """Apply reproducible, type-checked rewrites while retaining public argument order."""
    if not isinstance(graph, Graph) or not isinstance(options, Optimization):
        raise InvalidIR("expected a graph and optimization parameters")
    changes = []

    def apply(transform, iteration, **kwargs):
        nonlocal graph
        updated = transform(graph, **kwargs)
        if updated != graph:
            changes.append(_compare(graph, updated, transform.__name__, iteration))
            graph = updated

    apply(eliminate_dead, 0)
    for iteration in range(1, options.rounds + 1):
        previous = len(changes)
        if options.canonicalize:
            apply(canonicalize, iteration)
        if options.transpose_matmul:
            apply(fold_transposes, iteration)
        if options.cse:
            apply(common_subexpressions, iteration)
        if options.fuse_matmul:
            apply(fuse_epilogues, iteration)
        if len(changes) == previous:
            break
    if options.fold_constants:
        apply(fold_constants, iteration, max_bytes=options.constant_bytes, max_work=options.constant_work)
    return Optimized(graph, tuple(changes))
