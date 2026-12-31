# SPDX-License-Identifier: Apache-2.0
"""Lower the SDK's validated resident graph into executable TensorIR.

This adapter consumes CompiledGraph semantics. It does not execute an FX
module, load an ONNX protobuf or inspect user code. External tensor names
are carried separately so punctuation cannot become a path or SSA identifier.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
import math
from pathlib import Path
import re
from types import MappingProxyType

from aigpu_sdk.compiler import (
    CompiledGraph, OpKind, OpNode, TensorSpec, normalize_dtype, validate_graph,
)

from ..ir import Builder, DType, Graph, InvalidIR, Layout, Tensor, TensorType
from ..ir.types import axis_index, check_name
from .weights import WeightBinding, bind_weights


def _type(spec: TensorSpec) -> TensorType:
    if spec.dtype == "f8_e4m3":
        raise InvalidIR(f"{spec.name}: FP8 requires explicit conversion before TensorIR import")
    layout = Layout.ROW if spec.layout == "row_major" else Layout.COLUMN
    if layout == Layout.COLUMN and len(spec.shape) != 2:
        # The SDK flattens leading axes before applying a column layout.
        raise InvalidIR(f"{spec.name}: SDK column layout requires a matrix")
    return TensorType(spec.shape, spec.dtype, layout)


def _legal(name: str) -> str:
    text = re.sub("[^a-zA-Z0-9_.]", "_", name)
    if not text or text[0].isdigit() or text[0] == ".":
        text = "_" + text
    return check_name(text[:127])


def _allocate_names(specs: Mapping[str, TensorSpec]) -> dict[str, str]:
    result = {n: n for n in specs if n == _legal(n)}
    occupied = set(result)
    next_suffix = {}
    for name in sorted(specs):
        if name in result:
            continue
        base = _legal(name)
        candidate = base
        suffix = next_suffix.get(base, 0)
        while candidate in occupied:
            suffix += 1
            tail = f"_{suffix}"
            candidate = base[:127 - len(tail)] + tail
        result[name] = candidate
        occupied.add(candidate)
        next_suffix[base] = suffix
    return result


@dataclass(frozen=True, slots=True)
class ImportedGraph:
    graph: Graph
    names: Mapping[str, str]
    inputs: tuple[str, ...]
    weights: tuple[str, ...]
    outputs: tuple[str, ...]

    def bind(self, path: str | Path, overrides: Mapping[str, WeightBinding | str] | None = None, *,
             max_bytes: int = 48 << 20) -> Graph:
        """Bind all SDK weights by original name, with optional checkpoint key overrides."""
        selected = {} if overrides is None else dict(overrides)
        if set(selected) - set(self.weights):
            raise InvalidIR("a binding override names a non-weight tensor")
        if not self.weights:
            raise InvalidIR("SDK graph has no declared weights")
        bindings = {self.names[n]: selected.get(n, n) for n in self.weights}
        return bind_weights(self.graph, path, bindings, max_bytes=max_bytes)

    def feeds(self, values: Mapping[str, Tensor], *, include_weights: bool = True) -> dict[str, Tensor]:
        """Translate external input names and validate values against the imported program."""
        required = self.inputs + (self.weights if include_weights else ())
        if set(values) != set(required):
            raise InvalidIR("external input names differ from SDK declaration")
        result = {}
        for name in required:
            internal = self.names[name]
            tensor = values[name]
            if not isinstance(tensor, Tensor) or tensor.type != self.graph.types[internal]:
                raise InvalidIR(f"{name}: input type differs from SDK declaration")
            result[internal] = tensor
        return result

    def results(self, outputs: Mapping[str, Tensor]) -> dict[str, Tensor]:
        if set(outputs) != set(self.graph.outputs):
            raise InvalidIR("unexpected result set in imported SDK graph")
        result = {}
        for name in self.outputs:
            value = outputs[self.names[name]]
            if not isinstance(value, Tensor) or value.type != self.graph.types[self.names[name]]:
                raise InvalidIR(f"{name}: result type differs from SDK declaration")
            result[name] = value
        return result


def _boolean(attrs: dict, key: str, default=False) -> bool:
    value = attrs.pop(key, default)
    if type(value) is not bool:
        raise InvalidIR(f"{key} must be boolean")
    return value


def _number(attrs: dict, key: str, default) -> float:
    value = attrs.pop(key, default)
    if type(value) not in (int, float) or abs(value) > 3.4028234663852886e38 or value != value:
        raise InvalidIR(f"{key} must fit a finite FP32 value")
    return float(value)


def _alias(attrs: dict, key: str, other: str):
    if other not in attrs:
        return
    value = attrs.pop(other)
    if key in attrs and (type(attrs[key]) is not type(value) or attrs[key] != value):
        raise InvalidIR(f"conflicting {key} and {other}")
    attrs[key] = value


def _cast_target(code) -> str:
    if type(code) is int:
        choices = {1: "fp32", 2: "u8", 3: "i8", 10: "fp16", 16: "bf16"}
        if code not in choices:
            raise InvalidIR(f"unsupported cast destination {code}")
        return choices[code]
    return normalize_dtype(code)


class _Lower:
    def __init__(self, graph: CompiledGraph):
        self.graph = graph
        self.builder = Builder(_legal(graph.name))
        self.names = _allocate_names(graph.tensors)
        self.reserved = set(self.names.values())
        self.values = {}
        self.renames = {}
        for arg in graph.inputs + graph.weights:
            spec = _type(graph.tensors[arg])
            self.values[arg] = self.builder.input(self.names[arg], spec)

    def _emit(self, kind, *args, **attrs):
        while True:
            tmp = self.builder.fresh("_sdk")
            if tmp not in self.reserved:
                break
        return self.builder.op(kind, *args, name=tmp, **attrs)

    def _reshape(self, value, shape):
        if self.builder.type(value).shape == shape:
            return value
        return self._emit("reshape", value, shape=shape)

    def _cast(self, value, dtype):
        if self.builder.type(value).dtype == dtype:
            return value
        return self._emit("cast", value, dtype=dtype)

    def _scale(self, value: str, factor: float) -> str:
        if factor == 1.0:
            return value
        spec = self.builder.type(value)
        if not spec.dtype.floating:
            raise InvalidIR("non-unit Gemm factors require a floating product")
        scale = self._emit("fill", shape=(), dtype=spec.dtype, value=factor)
        return self._emit("mul", value, scale)

    def _product(self, node: OpNode, args, attrs, target):
        linear = node.op == OpKind.LINEAR
        ta = False if linear else _boolean(attrs, "transpose_a")
        tb = _boolean(attrs, "transpose_b", linear)
        alpha = _number(attrs, "alpha", 1.0)
        beta = _number(attrs, "beta", 1.0)
        residual = _boolean(attrs, "fused_residual")
        if residual and len(args) != 3:
            raise InvalidIR("fused residual requires an addend")
        # The SDK validates products over 2-D views of all operands.
        inputs = [self._reshape(v, self.graph.tensors[n].shape_2d)
                  for v, n in zip(args, node.inputs)]
        product = self._emit("matmul", *inputs[:2], transpose_a=ta, transpose_b=tb)
        product = self._scale(product, alpha)
        if len(inputs) == 3:
            bias = inputs[2]
            m, n = self.builder.type(product).shape
            if self.builder.type(bias).shape == (n, 1) and (n, 1) != (m, n):
                bias = self._reshape(bias, (1, n))
            if residual:
                # SDK fusion crossed a distinct result boundary. Keep its rounding.
                if self.builder.type(bias).dtype != target.dtype or beta != 1.0:
                    raise InvalidIR("fused residual must already have the output dtype and unit beta")
                product = self._cast(product, target.dtype)
            else:
                accumulator = self.builder.type(product).dtype
                if self.builder.type(bias).dtype.floating != accumulator.floating:
                    raise InvalidIR("mixed floating and integer Gemm bias")
                bias = self._cast(bias, accumulator)
            product = self._emit("add", product, self._scale(bias, beta))
        product = self._cast(product, target.dtype)
        return self._reshape(product, target.shape)

    def _norm(self, node, args, attrs, target):
        x = self.builder.type(args[0])
        axis = axis_index(attrs.pop("axis", -1), x.rank)
        if axis != x.rank - 1:
            raise InvalidIR("SDK normalization supports only the final axis")
        if "epsilon" in attrs and "eps" in attrs:
            if _number(attrs, "epsilon", 0.0) != attrs["eps"]:
                raise InvalidIR("conflicting epsilon and eps")
        _alias(attrs, "eps", "epsilon")
        epsilon = _number(attrs, "eps", 1e-5)
        parameters = [self._reshape(v, (x.shape[-1],)) for v in args[1:]]
        op = "layer_norm" if node.op == OpKind.LAYERNORM else "rms_norm"
        normalized = self._emit(op, args[0], *parameters, axis=axis, epsilon=epsilon)
        if "cast_epilogue_dtype" in attrs:
            if normalize_dtype(attrs.pop("cast_epilogue_dtype")) != target.dtype.value:
                raise InvalidIR("normalization cast conflicts with result type")
            normalized = self._cast(normalized, target.dtype)
        return normalized

    def _swiglu(self, args, fused):
        if len(args) == 1:
            if fused:
                raise InvalidIR("SDK SiLU-Mul fusion requires separate gate and up operands")
            shape = self.builder.type(args[0]).shape
            half = shape[-1] // 2
            gate = self._emit("slice", args[0], starts=(0,) * len(shape),
                              ends=shape[:-1] + (half,))
            up = self._emit("slice", args[0], starts=(0,) * (len(shape) - 1) + (half,),
                            ends=shape)
        else:
            gate, up = args
        if fused:
            return self._emit("mul", self._emit("silu", gate), up)
        return self._emit("swiglu", gate, up)

    def _attention(self, node, args, attrs, target):
        _alias(attrs, "causal", "is_causal")
        causal = _boolean(attrs, "causal")
        if _number(attrs, "dropout_p", 0) != 0:
            raise InvalidIR("stochastic dropout is unsupported")
        if len(args) not in (3, 4):
            raise InvalidIR("expected Q, K, V and at most one additive mask")
        ranks = tuple(self.builder.type(v).rank for v in args[:3])
        if len(set(ranks)) != 1 or not 2 <= ranks[0] <= 4:
            raise InvalidIR("expected matching attention ranks of two to four")
        expanded = []
        for value in args[:3]:
            shape = self.builder.type(value).shape
            if len(shape) == 2:
                shape = (1, 1) + shape
            elif len(shape) == 3:
                shape = (shape[0], 1, *shape[1:])
            expanded.append(self._reshape(value, shape))
        q, k, _ = expanded
        q_spec, k_spec = self.builder.type(q), self.builder.type(k)
        if node.op == OpKind.GQA_DECODE_ATTENTION and q_spec.shape[2] != 1:
            raise InvalidIR("GQA decode requires one query token")
        if causal and q_spec.shape[2] != k_spec.shape[2] and node.op != OpKind.GQA_DECODE_ATTENTION:
            raise InvalidIR("non-square causal attention requires explicit mask alignment")
        scale = _number(attrs, "scale", 1.0 / math.sqrt(q_spec.shape[3]))
        windows = {key: attrs.pop(key) for key in ("window_left", "window_right") if key in attrs}
        if len(args) == 4:
            mask = args[3]
            shape = self.builder.type(mask).shape
            if ranks[0] == 3 and len(shape) == 3:
                mask = self._reshape(mask, (shape[0], 1, *shape[1:]))
            expanded.append(mask)
        out = self._emit("attention", *expanded, scale=scale, causal=causal, **windows)
        return self._reshape(out, target.shape)

    def _lower(self, node, args, attrs, target):
        op = node.op
        fused = "fused_from" in attrs
        if fused:
            provenance = attrs.pop("fused_from")
            if (type(provenance) is not tuple or len(provenance) != 2
                    or not all(type(n) is str and n for n in provenance)):
                raise InvalidIR("invalid SDK fusion provenance")
        if op in (OpKind.MATMUL, OpKind.LINEAR):
            return self._product(node, args, attrs, target)
        if op in (OpKind.LAYERNORM, OpKind.RMSNORM):
            return self._norm(node, args, attrs, target)
        if op in (OpKind.RESIDUAL_ADD, OpKind.MUL):
            lhs, rhs = args
            if self.builder.type(lhs).shape != self.builder.type(rhs).shape:
                rhs = self._reshape(rhs, (target.shape[-1],))
            return self._emit("add" if op == OpKind.RESIDUAL_ADD else "mul", lhs, rhs)
        if op in (OpKind.SILU, OpKind.RELU, OpKind.GELU):
            if op == OpKind.GELU and attrs.pop("approximate", "none") != "none":
                raise InvalidIR("only exact GELU is supported")
            return self._emit(op.value.lower(), *args)
        if op == OpKind.SOFTMAX:
            _alias(attrs, "axis", "dim")
            return self._emit("softmax", *args, axis=attrs.pop("axis", -1))
        if op == OpKind.CAST:
            for key in ("target_dtype", "to"):
                if key in attrs and _cast_target(attrs.pop(key)) != target.dtype.value:
                    raise InvalidIR("cast differs from declared output dtype")
            return self._emit("cast", *args, dtype=target.dtype)
        if op == OpKind.SWIGLU:
            return self._swiglu(args, fused)
        if op in (OpKind.ATTENTION, OpKind.FLASH_ATTENTION, OpKind.GQA_DECODE_ATTENTION):
            return self._attention(node, args, attrs, target)
        if op == OpKind.KV_CACHE_APPEND:
            return self._emit("concat", *args, axis=attrs.pop("axis", -2))
        if op == OpKind.ROPE:
            if len(args) != 3:
                raise InvalidIR("rotary embeddings require explicit cosine and sine inputs")
            return self._emit("rope", *args, interleaved=_boolean(attrs, "interleaved"),
                              width=attrs.pop("width", target.shape[-1]))
        raise InvalidIR(f"unsupported SDK operator {op.value}")

    def _node(self, node):
        name, = node.outputs
        args = tuple(self.values[value] for value in node.inputs)
        attrs = dict(node.attrs)
        target = _type(self.graph.tensors[name])
        result = self._lower(node, args, attrs, target)
        if attrs:
            raise InvalidIR(f"unexpected SDK attributes {sorted(attrs)}")
        spec = self.builder.type(result)
        if spec.layout != target.layout:
            result = self._emit("relayout", result, layout=target.layout)
        if self.builder.type(result) != target:
            raise InvalidIR(f"SDK declares {target} but lowering produced {self.builder.type(result)}")
        if result in self.renames or result in self.reserved:
            result = self._emit("copy", result)
        self.values[name] = result
        self.renames[result] = self.names[name]

    def lower(self):
        for node in self.graph.nodes:
            try:
                self._node(node)
            except ValueError as exc:
                raise InvalidIR(f"SDK node {node.name!r} ({node.op.value}): {exc}") from exc
        private = self.builder.finish(*(self.values[n] for n in self.graph.outputs))

        def rename(name):
            return self.renames.get(name, name)

        public = replace(private, nodes=tuple(
            replace(node, name=rename(node.name), inputs=tuple(map(rename, node.inputs)))
            for node in private.nodes
        ), outputs=tuple(map(rename, private.outputs)))
        mapped = {name: self.names[name] for name in self.values}
        return ImportedGraph(public, MappingProxyType(mapped), self.graph.inputs,
                             self.graph.weights, self.graph.outputs)


def import_sdk(graph: CompiledGraph) -> ImportedGraph:
    """Import a checked CompiledGraph from the SDK FX or ONNX frontend."""
    try:
        validate_graph(graph)
    except ValueError as exc:
        raise InvalidIR(f"invalid SDK graph: {exc}") from exc
    return _Lower(graph).lower()
