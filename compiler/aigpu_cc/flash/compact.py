# SPDX-License-Identifier: Apache-2.0
"""Prove redundant KV replications and exact static mask windows in TensorIR."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace

import numpy as np

from ..ir import Constant, DType, Graph, InvalidIR, Node, fingerprint
from ..ir.types import integer
from ..passes.rewrite import rebuild
from .problem import Problem


MAX_MASK_SEARCH = 4_194_304
CHUNK = 65_536


@dataclass(frozen=True, slots=True)
class Heads:
    """Exact grouped-query factorization of two consecutive repeat chains."""

    old_key: str
    old_value: str
    new_key: str
    new_value: str
    old_heads: int
    new_heads: int
    step_bytes: int

    def describe(self):
        return {**asdict(self), "replicas": self.old_heads//self.new_heads}


@dataclass(frozen=True, slots=True)
class Window:
    mask: str
    examined: int
    visible_scores: int
    causal: bool
    left: int
    right: int


@dataclass(frozen=True, slots=True)
class Decision:
    output: str
    heads: Heads | None
    window: Window | None
    examined: int
    mask_status: str

    @property
    def changed(self):
        return self.heads is not None or self.window is not None

    def describe(self):
        return {
            "output": self.output,
            "heads": self.heads.describe() if self.heads else None,
            "window": asdict(self.window) if self.window else None,
            "examined": self.examined,
            "mask_status": self.mask_status,
            "changed": self.changed,
        }


@dataclass(frozen=True, slots=True)
class Compaction:
    graph: Graph
    decisions: tuple[Decision, ...]
    removed: tuple[str, ...]
    removed_bytes: int

    @property
    def changed(self):
        return any(d.changed for d in self.decisions)

    @property
    def examined(self):
        return sum(d.examined for d in self.decisions)

    def describe(self):
        return {
            "graph_sha256": fingerprint(self.graph),
            "decisions": [d.describe() for d in self.decisions],
            "removed": self.removed,
            "removed_logical_bytes": self.removed_bytes,
            "examined_mask_entries": self.examined,
        }


def _one_group(graph: Graph, output: Node):
    """Recognize unsqueeze/singleton-expand/reshape without permitting cyclic tiling."""
    if output.kind != "reshape":
        return None
    expanded = graph.values[output.inputs[0]]
    if type(expanded) is not Node or expanded.kind not in ("broadcast", "repeat"):
        return None
    shape = expanded.type.shape
    if len(shape) != 5:
        return None
    batch, heads, copies, keys, width = shape
    if copies <= 1 or output.type.shape != (batch, heads*copies, keys, width):
        return None
    inserted = graph.values[expanded.inputs[0]]
    if type(inserted) is not Node or inserted.kind not in ("reshape", "unsqueeze"):
        return None
    if inserted.type.shape != (batch, heads, 1, keys, width):
        return None
    original = graph.values[inserted.inputs[0]]
    if original.type.shape == (batch, heads, keys, width):
        return original
    return None


def _origins(graph: Graph, name: str):
    """Map head counts to equivalent producers. Every edge decreases the count."""
    value = graph.values[name]
    table = {value.type.shape[1]: name}
    while type(value) is Node:
        if value.kind in ("repeat", "broadcast"):
            if value.kind == "repeat" and value.options["axis"] != 1:
                break
            source = graph.values[value.inputs[0]]
            old = source.type.shape
            if len(old) != 4 or (old[0], *old[2:]) != (value.type.shape[0], *value.type.shape[2:]):
                break
        else:
            source = _one_group(graph, value)
            if source is None:
                break
        heads = source.type.shape[1]
        if heads >= value.type.shape[1] or value.type.shape[1]%heads:
            break
        table[heads] = source.name
        value = source
    return table


def _heads(graph: Graph, node: Node):
    q, key, value, *tail = node.inputs
    keys = _origins(graph, key)
    values = _origins(graph, value)
    old = graph.types[key].shape[1]
    new = min(keys.keys() & values.keys())
    if new == old:
        return node, None
    saved = graph.types[key].nbytes + graph.types[value].nbytes
    saved -= graph.types[keys[new]].nbytes + graph.types[values[new]].nbytes
    result = rebuild(node, (q, keys[new], values[new], *tail), graph.types)
    return result, Heads(key, value, keys[new], values[new], old, new, saved)


def _visible(p: Problem, tensor, count: int):
    """Find the smallest centered interval containing every surviving key.

    Read only physically distinct batch and head planes. Within a plane
    a shared query row or key is expanded logically, under the same
    search budget. Auxiliary arrays never exceed CHUNK elements.
    """
    extents = (1,)*(4-tensor.type.rank)+tensor.type.shape
    batches, heads = extents[:2]
    mask = np.broadcast_to(tensor.array(), (batches, heads, p.queries, p.keys))
    lo = hi = visible = 0
    for start in range(0, count, CHUNK):
        end = min(start+CHUNK, count)
        live = np.flatnonzero(mask.flat[start:end]) + start
        if not len(live):
            continue
        rows, key = np.divmod(live, p.keys)
        delta = key-(rows%p.queries+p.align)
        if p.left >= 0:
            delta = delta[delta >= -p.left]
        if p.right >= 0:
            delta = delta[delta <= p.right]
        if len(delta):
            lo = min(lo, int(delta.min()))
            hi = max(hi, int(delta.max()))
            visible += len(delta)
    visible *= (p.batch//batches)*(p.heads//heads)
    return visible, -lo, hi


def _window(graph: Graph, node: Node, remaining: int):
    if len(node.inputs) == 3:
        return node, None, 0, "absent"
    name = node.inputs[3]
    mask = graph.values[name]
    if type(mask) is not Constant:
        return node, None, 0, "dynamic"
    # For nonfinite logits an additive -infinity is not equivalent to
    # selection by a predicate. Only boolean windows can be eliminated.
    if mask.type.dtype is not DType.BOOL:
        return node, None, 0, "additive"
    p = Problem(node, tuple(graph.types[key] for key in node.inputs))
    batch, heads, _, _ = (1,)*(4-mask.type.rank)+mask.type.shape
    examined = batch*heads*p.queries*p.keys
    if examined > remaining:
        return node, None, 0, "budget"
    visible, left, right = _visible(p, mask.value, examined)
    if visible == 0:
        return node, None, examined, "fully_masked"
    if left == p.keys-1:
        left = -1
    causal = p.keys >= p.queries and right == 0
    if causal or right == p.queries-1:
        right = -1
    attrs = {**node.options, "causal": causal, "window_left": left, "window_right": right}
    result = rebuild(node, node.inputs[:3], graph.types, attrs=attrs)
    candidate = Problem(result, p.inputs[:3])
    # By construction the proposed interval contains every active
    # position. Equal cardinality therefore proves exact set equality,
    # even for broadcast masks or varying windows across heads.
    if candidate.active_scores != visible:
        return node, None, examined, "not_a_window"
    return result, Window(name, examined, visible, causal, left, right), examined, "folded"


def compact(graph: Graph, *, max_mask_entries: int = MAX_MASK_SEARCH):
    """Compress live signatures, preserving named outputs and shared producers."""
    if type(graph) is not Graph:
        raise InvalidIR("expected a checked attention graph")
    remaining = integer(max_mask_entries, "mask search budget", 0, (1 << 31)-1)
    choices = []
    nodes = []
    for node in graph.nodes:
        if node.kind == "attention":
            node, heads = _heads(graph, node)
            node, window, used, status = _window(graph, node, remaining)
            remaining -= used
            choices.append(Decision(node.name, heads, window, used, status))
        nodes.append(node)
    if not any(decision.changed for decision in choices):
        return Compaction(graph, tuple(choices), (), 0)
    result = replace(graph, nodes=tuple(nodes)).slice(graph.outputs, keep_inputs=True)
    removed = tuple(name for name in graph.values if name not in result.values)
    return Compaction(result, tuple(choices), removed, sum(graph.types[name].nbytes for name in removed))
