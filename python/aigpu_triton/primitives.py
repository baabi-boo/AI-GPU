# SPDX-License-Identifier: Apache-2.0
"""Closed device-language namespace and compile-time builtins."""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
import math

from aigpu_cc import DType
from aigpu_cc.ir.infer import FLOAT_UNARY, PREDICATES
from aigpu_cc.ir.types import axis_index

from . import language
from .attention import Attention
from .blocks import Blocks
from .contracts import LanguageError, Site, flag, integral, positive, require
from .convolution import Convolution
from .emitter import Emitter, Value, kind_of, shape_of
from .index import Index, Indices
from .memory import Memory
from .microscale import Microscale
from .networks import NETWORKS
from .ops import Operators
from .pointer import BlockPointer, Pointer


@dataclass(frozen=True, slots=True)
class PointerType:
    element_ty: DType


def read_attribute(value, name: str):
    if type(value) is PointerType and name == "element_ty":
        return value.element_ty
    if type(value) is DType:
        if name == "primitive_bitwidth":
            return value.bits
        if name == "element_ty":
            return value
    if type(value) in (Value, Pointer, Index, BlockPointer):
        shape = value.block_shape if type(value) is BlockPointer else value.shape
        if name == "dtype":
            if type(value) is Pointer:
                return PointerType(value.spec.dtype)
            if type(value) is BlockPointer:
                return PointerType(value.base.spec.dtype)
            return value.dtype
        if name == "shape":
            return shape
        if name == "ndim":
            return len(shape)
        if name == "numel":
            return math.prod(shape)
    raise LanguageError(f"unsupported {type(value).__name__} attribute {name!r}")


def static_range(start, end=None, step=1) -> range:
    if end is None:
        end, start = start, 0
    stride = integral(step, "loop step")
    require(stride != 0, "loop step cannot be zero")
    return range(integral(start, "loop start"), integral(end, "loop end"), stride)


def static_assert(condition, message="kernel assertion failed"):
    require(type(message) is str, "static_assert message must be a string")
    require(flag(condition, "static_assert condition"), message)


def _len(value):
    if type(value) in (tuple, str):
        return len(value)
    dimensions = shape_of(value)
    require(dimensions, "len() of a scalar")
    return dimensions[0]


def _float(value):
    if type(value) is str:
        require(value in ("inf", "+inf", "-inf"), "only +/-inf string conversions are supported")
        return float(value)
    require(type(value) in (int, float, bool), "float() needs a constexpr number")
    return float(value)


def _int(value):
    require(type(value) in (int, float, bool), "int() needs a constexpr number")
    return integral(int(value), "int() result")


def _bool(value):
    require(type(value) in (int, float, bool), "bool() needs a constexpr number")
    return bool(value)


_BUILTINS = {
    "range": static_range,
    "len": _len,
    "bool": _bool,
    "float": _float,
    "int": _int,
}
_UNARIES = FLOAT_UNARY | PREDICATES | {"exp2", "log2", "abs", "relu", "square"}
_REDUCE = frozenset({
    "max", "min", "argmax", "argmin", "sum", "any", "all", "mean", "variance", "logsumexp",
})
_BINARY = {"minimum": "minimum", "maximum": "maximum", "div": "div", "pow": "pow"}
_ATOMICS = {"atomic_add": "add", "atomic_xchg": "xchg", "atomic_min": "min", "atomic_max": "max"}
_BLOCKS = frozenset({
    "reshape", "broadcast", "broadcast_to", "expand_dims", "squeeze", "repeat", "flip",
    "join", "split", "interleave", "cumsum", "segmented_sum", "topk_indices", "take_along_axis", "softmax",
})
_METHODS = {
    "to": "cast", "reshape": "reshape", "trans": "trans", "permute": "permute",
    "broadcast_to": "broadcast_to", "expand_dims": "expand_dims", "advance": "advance",
}
_INTRINSIC_METHODS = frozenset({
    "make_block_ptr", "advance", "atomic_cas", "zeros", "zeros_like", "full", "full_like",
    "stack", "concat", "cat", "layer_norm", "rms_norm", "log_softmax", "arange", "expert_mlp",
    "multiple_of", "max_contiguous",
})
_STATIC = {
    "static_assert": static_assert, "static_range": static_range, "range": static_range,
    "cdiv": language.cdiv, "next_power_of_2": language.next_power_of_2,
    "packed_width": language.packed_width, "scale_count": language.scale_count,
    "sparse_width": language.sparse_width, "sparse_groups": language.sparse_groups,
    "conv_length": language.conv_length, "conv_remainder": language.conv_remainder,
}
_MICROSCALE = frozenset({
    "dot_scaled", "block_scale", "block_quantize", "block_dequantize", "block_pack",
    "quantize", "dequantize",
})
_ATTENTION = frozenset({"attention", "attention_mask", "alibi", "rope"})
_CONVOLUTION = frozenset({"conv2d", "conv2d_dx", "conv2d_dw", "conv_transpose2d"})
INTRINSICS = frozenset({
    *_UNARIES, *_REDUCE, *_BINARY, *_ATOMICS, *_BLOCKS, *_INTRINSIC_METHODS, *_STATIC,
    "program_id", "num_programs", "load", "store", "where", "dot", "dot_sparse", "clamp",
    "cast", "trans", "permute", "multiply_add", *_MICROSCALE, *_ATTENTION, *_CONVOLUTION, *NETWORKS,
})
POINTWISE = frozenset({
    *_UNARIES, *_BINARY, "cast", "where", "clamp", "multiply_add", "static_assert", "static_range",
})


class Primitives:
    def __init__(self, emit: Emitter):
        self.emit = emit
        self.idx = Indices(emit.budget)
        self.memory = Memory(emit, self.idx)
        self.ops = Operators(emit, self.idx)
        self.microscale = Microscale(emit)
        self.attention = Attention(emit, self.idx)
        self.convolution = Convolution(emit)
        self.blocks = Blocks(emit, self.idx)
        self.builtins = {
            **_BUILTINS, "min": partial(self.ops.binary, "minimum"),
            "max": partial(self.ops.binary, "maximum"), "abs": partial(self.ops.unary, "abs"),
        }
        self.functions = {
            **_STATIC,
            "program_id": self.idx.program,
            "num_programs": self.idx.grid.count,
            "cast": self.ops.cast,
            "where": self.ops.select,
            "dot": self.ops.dot,
            "dot_sparse": self.ops.dot_sparse,
            "clamp": self.ops.clamp,
            "multiply_add": self.ops.multiply_add,
            "trans": self.blocks.transpose,
            "permute": self.blocks.transpose,
        }
        for op in _UNARIES:
            self.functions[op] = partial(self.ops.unary, op)
        for op in _REDUCE:
            self.functions[op] = partial(self.blocks.reduce, op)
        for name, op in _BINARY.items():
            self.functions[name] = partial(self.ops.binary, op)
        for name in _INTRINSIC_METHODS:
            self.functions[name] = getattr(self, name)
        for name in _BLOCKS:
            self.functions[name] = getattr(self.blocks, name)
        for name in _MICROSCALE:
            self.functions[name] = getattr(self.microscale, name)
        for name in _ATTENTION:
            self.functions[name] = getattr(self.attention, name)
        for name in _CONVOLUTION:
            self.functions[name] = getattr(self.convolution, name)

    def resolve(self, site: Site, name: str):
        if name in ("load", "store"):
            return partial(getattr(self.memory, name), site)
        if name in _ATOMICS:
            return partial(self.memory.atomic, site, _ATOMICS[name])
        if name == "atomic_cas":
            return partial(self.atomic_cas, site)
        if name in ("layer_norm", "rms_norm", "expert_mlp"):
            return partial(getattr(self, name), site)
        require(name in self.functions, f"unknown language operation tl.{name}")
        return self.functions[name]

    def method(self, site: Site, value, name: str):
        require(name in _METHODS, f"unsupported method {name!r}")
        require(type(value) in (Value, Index, BlockPointer), f"invalid method receiver for {name}")
        return partial(self.resolve(site, _METHODS[name]), value)

    def make_block_ptr(self, base, shape, strides, offsets, block_shape, order):
        return BlockPointer.make(self.idx, base, shape, strides, offsets, block_shape, order)

    def advance(self, pointer, offsets):
        require(type(pointer) is BlockPointer, "advance expects a block pointer")
        return pointer.advance(self.idx, offsets)

    def atomic_cas(self, site, pointer, cmp, val, mask=None):
        return self.memory.atomic(site, "cas", pointer, val, mask, compare=cmp)

    def arange(self, start, end, step=1):
        return self.idx.arange(start, end, step)

    def zeros(self, shape, dtype):
        return self.blocks.full(shape, False if dtype is DType.BOOL else 0, dtype)

    def zeros_like(self, x):
        return self.zeros(shape_of(x), kind_of(x))

    def full(self, shape, value, dtype):
        return self.blocks.full(shape, value, dtype)

    def full_like(self, x, value):
        return self.full(shape_of(x), value, kind_of(x))

    def stack(self, values, axis=0):
        return self.blocks.combine(values, axis, stack=True)

    def concat(self, values, axis=0):
        return self.blocks.combine(values, axis, stack=False)

    def cat(self, first, second, axis=0):
        return self.concat((first, second), axis)

    def _normalize(self, site, x, axis, epsilon, rms, weight, bias):
        value = self.emit.as_value(x)
        index = axis_index(axis, value.ndim)
        shape = value.shape[index:]
        require(weight is not None or bias is None, "a normalization bias requires a weight")
        parameters = tuple(self.memory.shared_parameter(site, pointer, shape, name)
                           for pointer, name in ((weight, "weight"), (bias, "bias")) if pointer is not None)
        return self.blocks.normalize(value, axis, epsilon=epsilon, rms=rms, parameters=parameters)

    def layer_norm(self, site, x, axis=-1, *, epsilon=1e-5, weight=None, bias=None):
        return self._normalize(site, x, axis, epsilon, False, weight, bias)

    def rms_norm(self, site, x, axis=-1, *, epsilon=1e-5, weight=None):
        return self._normalize(site, x, axis, epsilon, True, weight, None)

    def expert_mlp(self, site, x, up, down, route, *, experts, hidden, outputs, k,
                   router="selected", weights=None, gate=None, activation="silu",
                   residual=None, mapping=None, resident=None):
        """Use a shared expert bank for one or more token rows per program."""
        e = self.emit
        tokens = e.as_value(x)
        require(tokens.ndim >= 1, "expert_mlp expects a block with a feature dimension")
        batch, width = tokens.shape[:-1], tokens.shape[-1]
        rows = e.programs*math.prod(batch)
        experts = positive(experts, "expert count")
        hidden = positive(hidden, "intermediate width")
        outputs = positive(outputs, "output width")
        k = positive(k, "route count")
        require(router in ("external", "selected", "full"), "unsupported expert routing mode")
        require((router == "external") == (weights is not None),
                "only external routing accepts and requires explicit weights")
        require((mapping is None) == (resident is None), "expert mapping and resident must be paired")
        physical = experts if resident is None else positive(resident, "resident count")
        require(physical <= experts, "a compact bank cannot exceed the expert count")

        def table(pointer, shape, role):
            return self.memory.shared_parameter(site, pointer, shape, role)

        def per_token(value, n, role):
            block = e.as_value(value)
            require(block.shape == (*batch, n), f"invalid expert {role} block shape")
            return e.reshape(block.name, (rows, n))

        shape = (physical, width, hidden)
        args = [e.reshape(tokens.name, (rows, width)), table(up, shape, "up"),
                table(down, (physical, hidden, outputs), "down")]
        if gate is not None:
            args.append(table(gate, shape, "gate"))
        args.append(per_token(route, k if router == "external" else experts, "routing"))
        if weights is not None:
            args.append(per_token(weights, k, "weights"))
        if mapping is not None:
            args.append(table(mapping, (experts,), "mapping"))
        if residual is not None:
            args.append(per_token(residual, outputs, "residual"))
        y = e.operation("expert_mlp", *args, router=router, activation=activation, k=k,
                        gated=gate is not None, residual=residual is not None, mapped=mapping is not None)
        return e.value(e.reshape(y, (e.programs, *batch, outputs)))

    def log_softmax(self, x, axis=-1):
        return self.blocks.softmax(x, axis, log=True)

    def multiple_of(self, value, factor):
        """Prove divisibility of every static index in the block."""
        modulus = positive(factor, "alignment factor")
        offsets = value.offset if type(value) is Pointer else self.idx.cast(value, boolean=False)
        require(bool((offsets.data % modulus == 0).all()), "multiple_of assertion failed")
        return value

    def max_contiguous(self, value, extent):
        """Prove contiguous rows in each group of a static trailing axis."""
        width = positive(extent, "contiguous run")
        offsets = value.offset if type(value) is Pointer else self.idx.cast(value, boolean=False)
        require(offsets.shape and offsets.shape[-1] % width == 0,
                "trailing dimension must be divisible by the contiguous run")
        rows = offsets.data.reshape(-1, width)
        require(bool((rows[:, 1:] - rows[:, :-1] == 1).all()), "max_contiguous assertion failed")
        return value
