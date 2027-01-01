# SPDX-License-Identifier: Apache-2.0
"""Bounded CPU interpreter with explicit dispatch and no implicit device recovery."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Callable, Mapping

import numpy as np

from ..ir import ArithmeticFault, Graph, InvalidIR, Node, Tensor, TensorType, infer
from ..ir.infer import ELEMENTWISE, PACKED
from ..ir.neural import matrix_dimensions
from ..ir.shape import MOVEMENT, REDUCTIONS
from ..ir.types import integer
from .arithmetic import activate, elementwise, quantized, reduction, wide
from .neural import attention, convolution, matmul, normalize, pooling, rope, softmax
from .storage import movement


@dataclass(frozen=True, slots=True)
class Limits:
    """Upper bounds on per-value size, program element work and attention scratch."""

    max_elements: int = 8_388_608
    max_work: int = 500_000_000
    max_attention_scores: int = 4_194_304

    def __post_init__(self):
        for name in self.__slots__:
            integer(getattr(self, name), name, 1, (1 << 63) - 1)

    def check_node(self, node: Node, inputs: tuple[TensorType, ...]) -> int:
        for spec in (*inputs, node.type):
            if spec.numel > self.max_elements:
                raise InvalidIR(f"{node.name}: tensor exceeds reference element limit")
        if node.kind == "normalize_apply":
            from ..norm import Problem
            if Problem(node, inputs).source.numel > self.max_elements:
                raise InvalidIR(f"{node.name}: normalized intermediate exceeds reference element limit")
        work = element_work(node, inputs)
        if work > self.max_work:
            raise InvalidIR(f"{node.name}: exceeds reference work limit")
        if node.kind == "attention":
            if inputs[0].shape[2] * inputs[1].shape[2] > self.max_attention_scores:
                raise InvalidIR(f"{node.name}: attention score matrix exceeds scratch limit")
        return work

    def check(self, graph: Graph):
        for name in graph.outputs:
            if graph.types[name].numel > self.max_elements:
                raise InvalidIR(f"{name}: result exceeds reference element limit")
        total = 0
        for node in graph.nodes:
            inputs = tuple(graph.types[s] for s in node.inputs)
            total += self.check_node(node, inputs)
            if total > self.max_work:
                raise InvalidIR(f"{node.name}: program exceeds reference work limit")


def element_work(node: Node, inputs: tuple[TensorType, ...]) -> int:
    """Estimate scalar work for admission, independent of device timing."""
    kind = node.kind
    opts = node.options
    n = node.type.numel
    if kind == "scalar_map":
        return n * len(node.attrs)
    if kind == "expert_mlp":
        from ..moe import Problem
        return Problem(node, inputs).work
    if kind == "dot_sparse":
        from ..sparse import Problem
        return Problem(node, inputs).work
    if kind == "normalize_apply":
        from ..norm import Problem
        p = Problem(node, inputs)
        return p.source.numel*(9+2*p.center+p.first_parameter+p.affine+14*p.output.packed)+n
    if kind == "dot_scaled":
        return n * (6 * opts["length"] + 1)
    if kind == "block_scale":
        return inputs[0].numel + n * 8
    if kind == "block_quantize":
        return inputs[0].numel * 10
    if kind == "block_dequantize":
        return n * 3
    if kind == "matmul":
        _, _, depth, _ = matrix_dimensions(*inputs[:2], opts["transpose_a"], opts["transpose_b"])
        return n * (2 * depth + (len(inputs) == 3))
    if kind == "conv2d":
        return n * (2 * math.prod(inputs[1].shape[1:]) + (len(inputs) == 3))
    if kind in ("conv2d_dx", "conv2d_dw"):
        from ..conv import Problem
        return Problem(node, inputs).work
    if kind in ("max_pool2d", "avg_pool2d"):
        return n * math.prod(opts["kernel"])
    if kind == "attention":
        batch, heads, length, width = inputs[0].shape
        return batch * heads * length * inputs[1].shape[2] * (2 * (width + inputs[2].shape[3]) + 6)
    if kind == "topk_indices":
        return inputs[0].numel * inputs[0].shape[opts["axis"]].bit_length()
    if kind == "segmented_sum":
        return 3*n + n//node.type.shape[opts["axis"]]
    if kind in REDUCTIONS:
        return inputs[0].numel
    if kind == "scatter_add":
        return n + inputs[1].numel
    if kind in ("softmax", "log_softmax", "rms_norm", "layer_norm"):
        return n * 6
    return n


def _evaluate(node: Node, args: tuple[Tensor, ...]) -> Tensor:
    kind = node.kind
    if kind == "scalar_map":
        from ..ir.maps import Formula
        from .maps import _execute, check_bindings
        check_bindings(node, args)
        return _execute(Formula.from_node(node), args)
    if kind in ELEMENTWISE:
        return elementwise(node, args)
    if kind in MOVEMENT:
        return movement(node, args)
    if kind in REDUCTIONS:
        return reduction(node, args)
    if kind in PACKED:
        from .. import lowp
        if kind == "dot_scaled":
            products = node.type.numel * node.options["length"]
            return lowp.dot_scaled(*args, max_products=products, **node.options)
        if kind == "block_scale":
            return lowp.block_scale(*args, **node.options)
        if kind == "block_quantize":
            return lowp.block_quantize(*args, **node.options)
        return lowp.block_dequantize(*args, **node.options)
    if kind in ("quantize", "dequantize", "requantize"):
        return quantized(node, args)
    if kind == "matmul":
        return matmul(node, args)
    if kind == "conv2d":
        return convolution(node, args)
    if kind in ("conv2d_dx", "conv2d_dw"):
        from ..conv import Problem, gradient
        return gradient(Problem(node, tuple(arg.type for arg in args)), args)
    if kind in ("max_pool2d", "avg_pool2d"):
        return pooling(node, args)
    if kind in ("layer_norm", "rms_norm"):
        return normalize(node, args)
    if kind == "normalize_apply":
        from ..norm import Problem, execute
        return execute(Problem(node, tuple(arg.type for arg in args)), args)
    if kind == "expert_mlp":
        from ..moe import Problem, execute
        return execute(Problem(node, tuple(arg.type for arg in args)), args)
    if kind == "dot_sparse":
        from ..sparse import Problem, execute
        return execute(Problem(node, tuple(arg.type for arg in args)), args)
    if kind in ("softmax", "log_softmax"):
        result = softmax(wide(args[0].array()), node.options["axis"], log=kind == "log_softmax")
        return Tensor.from_array(result, node.type)
    if kind in ("swiglu", "geglu"):
        gate, value = (wide(t.array()) for t in args)
        product = activate("silu" if kind == "swiglu" else "gelu", gate) * value
        return Tensor.from_array(product, node.type)
    if kind == "attention":
        return attention(node, args)
    if kind == "rope":
        return rope(node, args)
    opts = node.options
    if kind == "arange":
        result = np.arange(opts["start"], opts["stop"], opts["step"], dtype=np.int64)
        return Tensor.from_array(result, node.type)
    if kind == "fill":
        return Tensor.splat(node.type, opts["value"])
    raise InvalidIR(f"{kind}: no CPU reference implementation")


def evaluate_node(node: Node, args: tuple[Tensor, ...], *, limits: Limits = Limits()) -> Tensor:
    if len(node.inputs) != len(args):
        raise InvalidIR(f"{node.name}: operand count mismatch")
    types = tuple(t.type for t in args)
    expected, normalized = infer(node.kind, types, node.attrs)
    if expected != node.type or normalized != node.attrs:
        raise InvalidIR(f"{node.name}: inconsistent result type or noncanonical attributes")
    limits.check_node(node, types)
    try:
        with np.errstate(over="ignore", divide="ignore", invalid="ignore", under="ignore"):
            result = _evaluate(node, args)
    except ArithmeticFault as exc:
        raise ArithmeticFault(f"{node.name} ({node.kind}): {exc}") from exc
    if result.type != node.type:
        raise InvalidIR(f"{node.name}: interpreter returned {result.type}, expected {node.type}")
    return result


def evaluate(graph: Graph, inputs: Mapping[str, Tensor], *, limits: Limits = Limits(),
             observe: Callable[[Node, Tensor], None] | None = None) -> dict[str, Tensor]:
    """Evaluate live definitions only. The observer receives immutable intermediate values."""
    graph = graph.slice(graph.outputs, keep_inputs=True)
    limits.check(graph)
    values = graph.bindings(inputs)
    results = set(graph.outputs)
    remaining = {name: len(uses) for name, uses in graph.uses.items()}
    for node in graph.nodes:
        args = tuple(values[s] for s in node.inputs)
        value = evaluate_node(node, args, limits=limits)
        if observe is not None:
            observe(node, value)
        values[node.name] = value
        for name in node.inputs:
            remaining[name] -= 1
            if remaining[name] == 0 and name not in results:
                del values[name]
    return {name: values[name] for name in graph.outputs}
