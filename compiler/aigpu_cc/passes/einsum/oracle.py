# SPDX-License-Identifier: Apache-2.0
"""Small exact arithmetic checks for floating contractions and their pullbacks."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from struct import Struct

from ...ir import ArithmeticFault, DType, InvalidIR, Tensor
from ...ir.types import integer

from .equation import Equation
from .routing import Routing


_CODECS = {
    DType.FP16: (Struct("<H"), 10, 5, 15),
    DType.BF16: (Struct("<H"), 7, 8, 127),
    DType.FP32: (Struct("<I"), 23, 8, 127),
}
_FP32 = _CODECS[DType.FP32][0]
_UNIT = 149


class _Coefficients:
    """Return the signed integer coefficient of 2**-149 at a physical address."""

    def __init__(self, tensor):
        codec, fraction, exponent, bias = _CODECS[tensor.type.dtype]
        self.read = codec.unpack_from
        self.stride = codec.size
        self.data = tensor.data
        self.fraction = fraction
        self.sign = fraction+exponent
        self.implicit = 1 << fraction
        self.terminal = (1 << exponent)-1
        self.offset = _UNIT-bias-fraction

    def __getitem__(self, index):
        (word,) = self.read(self.data, self.stride*index)
        exponent = (word >> self.fraction) & self.terminal
        if exponent == self.terminal:
            raise ArithmeticFault(f"nonfinite contraction operand at physical element {index}")
        mantissa = word & (self.implicit-1)
        if exponent:
            mantissa += self.implicit
        units = mantissa << (max(1, exponent)+self.offset)
        return -units if word >> self.sign else units


def _rounded(value, shift):
    """Directly round value / 2**shift to FP32, nearest even, including subnormals."""
    if not value:
        return 0
    sign = (value < 0) << 31
    n = abs(value)
    unit = max(n.bit_length()-1-shift-23, -_UNIT)
    discard = unit+shift
    mantissa = n >> discard
    if discard:
        tail = n-(mantissa << discard)
        half = 1 << (discard-1)
        if tail > half or tail == half and mantissa & 1:
            mantissa += 1
    if mantissa == 1 << 24:
        mantissa >>= 1
        unit += 1
    if mantissa < 1 << 23:
        return sign | mantissa
    exponent = unit+150
    if exponent >= 255:
        raise ArithmeticFault("exact contraction rounds outside finite FP32")
    return sign | (exponent << 23) | (mantissa-(1 << 23))


@dataclass(frozen=True, slots=True)
class Budget:
    """Coordinate work and mathematical accumulator space, separate from the compiled graph."""

    work: int = 1 << 22
    bytes: int = 64 << 20

    def __post_init__(self):
        integer(self.work, "oracle factor work", 1, 1 << 36)
        integer(self.bytes, "oracle logical payload", 1, 1 << 36)


@dataclass(frozen=True, slots=True)
class Charge:
    products: int
    factors: int
    work: int
    adjoints: int
    accumulator_bits: int
    bytes: int

    def admit(self, budget):
        if type(budget) is not Budget:
            raise InvalidIR("expected an oracle budget")
        if self.work > budget.work:
            raise InvalidIR(f"oracle factor work {self.work} exceeds {budget.work}")
        if self.bytes > budget.bytes:
            raise InvalidIR(f"oracle payload {self.bytes} exceeds {budget.bytes}")

    def describe(self):
        return asdict(self)


def charge(equation: Equation, *, gradients=False) -> Charge:
    """Bound one pass over unevaluated factors and optionally all input pullbacks.

    Each factor has fewer than 278 magnitude bits in units of 2**-149.
    An input adjoint may receive all products, even if the output has
    multiple dimensions. Its product substitutes the output seed for
    one factor and therefore has the same denominator.
    """
    if type(equation) is not Equation or type(gradients) is not bool:
        raise InvalidIR("expected an equation and a boolean gradient switch")
    products = equation.products
    factors = len(equation.terms)
    work = products*factors*(4 if gradients else 1)
    adjoints = sum(t.type.numel for t in equation.terms) if gradients else 0
    bits = 277*factors+(products-1).bit_length()+1
    scratch = (adjoints+3*factors+4)*((bits+7)//8)
    payload = scratch + equation.output.type.nbytes + 4*adjoints
    return Charge(products, factors, work, adjoints, bits, payload)


@dataclass(frozen=True, slots=True)
class Point:
    """Exact result numerator and sum of absolute products, before one rounding."""

    ordinal: int
    numerator: int
    mass: int
    shift: int

    @property
    def cancelled(self):
        return self.mass > 0 and not self.numerator

    @property
    def lost_bits(self):
        """Floor log2 of the absolute summation condition number, None at exact cancellation."""
        if not self.numerator:
            return None if self.mass else 0
        return (self.mass//abs(self.numerator)).bit_length()-1

    @property
    def word(self):
        return _rounded(self.numerator, self.shift)

    def describe(self):
        return {
            "ordinal": self.ordinal,
            "numerator": str(self.numerator),
            "mass": str(self.mass),
            "binary_exponent": -self.shift,
            "fp32_bits": f"{self.word:08x}",
            "cancelled": self.cancelled,
            "lost_bits": self.lost_bits,
        }


@dataclass(frozen=True, slots=True)
class Exact:
    output: Tensor
    gradients: tuple[Tensor, ...]
    charge: Charge
    cancellations: int
    worst: Point

    def describe(self):
        return {
            "output_sha256": self.output.digest(),
            "gradient_sha256": [value.digest() for value in self.gradients],
            "charge": self.charge.describe(),
            "cancellations": self.cancellations,
            "worst": self.worst.describe(),
        }


def _arguments(equation, args):
    if len(args) != len(equation.terms):
        raise InvalidIR("expected one tensor for each term")
    for index, (tensor, term) in enumerate(zip(args, equation.terms)):
        if type(tensor) is not Tensor or tensor.type != term.type:
            raise InvalidIR(f"tensor {index} does not match the equation")
    return tuple(_Coefficients(value) for value in args)


def _pullback(values, offsets, seed, adjoints):
    """Form every product-except-i exactly, including terms with zero factors."""
    prefixes = [seed]
    for value in values[:-1]:
        prefixes.append(prefixes[-1]*value)
    suffix = 1
    for i in reversed(range(len(values))):
        adjoints[i][offsets[i]] += prefixes[i]*suffix
        suffix *= values[i]


def _point(routing, ordinal, sources, adjoints=(), seed=0):
    total = mass = 0
    for offsets in routing.offsets(ordinal):
        values = [source[i] for source, i in zip(sources, offsets)]
        product = math.prod(values)
        total += product
        mass += abs(product)
        if adjoints:
            _pullback(values, offsets, seed, adjoints)
    return Point(ordinal, total, mass, _UNIT*len(sources))


def point(equation: Equation, *args: Tensor, ordinal: int, budget=Budget()) -> Point:
    """Investigate a single output without allocating a full output tensor."""
    routing = Routing(equation)
    size = charge(equation)
    n = equation.summands
    charge_one = Charge(n, size.factors, n*size.factors, 0, size.accumulator_bits,
                        size.bytes-equation.output.type.nbytes+4)
    charge_one.admit(budget)
    return _point(routing, ordinal, _arguments(equation, args))


def _pack(spec, values, shift):
    data = bytearray(spec.nbytes)
    for i, coefficient in enumerate(values):
        _FP32.pack_into(data, i*4, _rounded(coefficient, shift))
    return Tensor(spec, bytes(data))


def _more_cancelled(left: Point, right: Point):
    if left.cancelled:
        return not right.cancelled
    if right.cancelled or not left.mass:
        return False
    return not right.mass or left.mass*abs(right.numerator) > right.mass*abs(left.numerator)


def oracle(equation: Equation, *args: Tensor, seed: Tensor | None = None, budget=Budget()) -> Exact:
    """Evaluate the defining sum and optional vector-Jacobian product exactly.

    The physical input offsets index both the source and its gradient.
    Thus every repeat, singleton and ellipsis expansion contributes to
    the correct adjoint, without invoking the compiler or autodiff.
    """
    cost = charge(equation, gradients=seed is not None)
    cost.admit(budget)
    sources = _arguments(equation, args)
    spec = equation.output.type
    if seed is not None and (type(seed) is not Tensor or seed.type != spec):
        raise InvalidIR("cotangent must match the FP32 output type")
    routing = Routing(equation)
    weights = _Coefficients(seed) if seed is not None else None
    adjoints = tuple([0]*t.type.numel for t in equation.terms) if weights else ()
    worst = None
    cancellations = 0
    data = bytearray(spec.nbytes)
    for ordinal in range(spec.numel):
        value = _point(routing, ordinal, sources, adjoints, weights[ordinal] if weights else 0)
        _FP32.pack_into(data, ordinal*4, value.word)
        if worst is None or _more_cancelled(value, worst):
            worst = value
        cancellations += value.cancelled
    gradients = tuple(_pack(term.type.cast(DType.FP32), a, _UNIT*len(sources))
                      for term, a in zip(equation.terms, adjoints))
    return Exact(Tensor(spec, bytes(data)), gradients, cost, cancellations, worst)
