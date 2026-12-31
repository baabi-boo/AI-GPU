# SPDX-License-Identifier: Apache-2.0
"""Host register-level replay of matrix broadcasts with TensorIR arithmetic."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from struct import Struct

import numpy as np

from ..ir import ArithmeticFault, DType, InvalidIR
from ..ir.tensor import storage_dtype
from .dense import dot
from .fragments import Fragment, RegisterImage, verify_collective
from .matrix import LANES, WORDS, MatrixInstruction, MatrixType, Role, micro_operations


@dataclass(frozen=True, slots=True)
class Routing:
    """Physical broadcast indices into the packed register files."""

    a: tuple[int, ...]
    b: tuple[int, ...]
    c: tuple[int, ...]


@lru_cache(maxsize=1)
def broadcasts() -> tuple[Routing, ...]:
    result = []
    for op in micro_operations():
        a = []
        b = []
        c = []
        for lane in range(LANES):
            for word in range(2):
                source, physical = op.source_a(lane, word)
                a.append(source * WORDS + physical - Role.A.first_register)
                source, physical = op.source_b(lane, word)
                b.append(source * WORDS + physical - Role.B.first_register)
            c.append(lane * WORDS + op.c_register - Role.C.first_register)
        result.append(Routing(tuple(a), tuple(b), tuple(c)))
    return tuple(result)


def _decode(image: RegisterImage):
    spec = image.fragment
    values = np.frombuffer(image.data, dtype=storage_dtype(spec.dtype))
    if spec.dtype.integral:
        values = values.astype(np.int64)
    elif spec.dtype is DType.BF16:
        values = (values.astype("<u4") << 16).view("<f4")
    else:
        values = values.astype(np.float32)
    return values.reshape(LANES * WORDS, spec.packing)


def clear(kind: MatrixType) -> RegisterImage:
    value = Fragment(kind, Role.C)
    return RegisterImage(value, bytes(value.spec.nbytes))


def _validate(instruction, left, right, accumulator):
    if type(instruction) is not MatrixInstruction:
        raise InvalidIR("expected an RV64X matrix instruction")
    kind = instruction.kind
    verify_collective(kind)
    for role, image in zip(Role, (left, right, accumulator)):
        if type(image) is not RegisterImage or image.fragment != Fragment(kind, role):
            raise InvalidIR(f"unexpected {role.value} register format")
    return kind


_BANK = Struct(f"<{LANES*WORDS}I")


def execute_tfr(instruction: MatrixInstruction, left: RegisterImage, right: RegisterImage,
                accumulator: RegisterImage) -> RegisterImage:
    """Reduce each pair of lane broadcasts with the TFR carry and rounding rules."""
    kind = _validate(instruction, left, right, accumulator)
    a = _BANK.unpack(left.data)
    b = _BANK.unpack(right.data)
    c = list(_BANK.unpack(accumulator.data))
    for route in broadcasts():
        for lane, index in enumerate(route.c):
            ai, aj = route.a[2*lane:2*lane+2]
            bi, bj = route.b[2*lane:2*lane+2]
            c[index] = dot(kind, (a[ai], a[aj]), (b[bi], b[bj]), c[index]).word
    return RegisterImage(accumulator.fragment, _BANK.pack(*c))


def execute(instruction: MatrixInstruction, left: RegisterImage, right: RegisterImage,
            accumulator: RegisterImage) -> RegisterImage:
    """Interpret lane routing without first unpacking any fragment to a matrix.

    FP32 products and sums here are rounded in reduction-coordinate order.
    A physical tensor core may round differently within its reduction tree.
    """
    kind = _validate(instruction, left, right, accumulator)
    a = _decode(left)
    b = _decode(right)
    c = _decode(accumulator).reshape(-1)
    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        for route in broadcasts():
            destinations = list(route.c)
            x = a[list(route.a)].reshape(LANES, -1)
            y = b[list(route.b)].reshape(LANES, -1)
            sums = c[destinations]
            products = x * y
            for term in products.T:
                sums += term
            if kind.accumulator.integral and (
                    sums.min() < -(1 << 31) or sums.max() > (1 << 31) - 1):
                raise ArithmeticFault("WMMA microtile exceeds signed accumulator range")
            c[destinations] = sums
    encoded = c.astype(storage_dtype(kind.accumulator), copy=False).tobytes()
    return RegisterImage(accumulator.fragment, encoded)
