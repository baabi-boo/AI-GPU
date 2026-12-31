# SPDX-License-Identifier: Apache-2.0
"""Independent component arithmetic, with uncommon encodings and exact threshold ties."""

from fractions import Fraction
import math
import random
import struct
import unittest

import numpy as np

from aigpu_ccl.checkpoint import Rules, Tolerance
from aigpu_ccl.checkpoint.numerics import Arithmetic
from aigpu_drm.tensor import Scalar


def floating(scalar, word):
    if scalar == Scalar.BF16:
        return struct.unpack("<f", struct.pack("<I", word << 16))[0]
    if scalar in (Scalar.F16, Scalar.F32, Scalar.F64):
        return struct.unpack("<" + {2: "e", 4: "f", 8: "d"}[scalar.width],
                             word.to_bytes(scalar.width, "little"))[0]
    sign = -1 if word & 128 else 1
    index = word & 127
    if scalar == Scalar.E4M3FN:
        if index == 127:
            return math.nan
        mantissa, bias = 8, 7
    else:
        if index >= 124:
            return sign * math.inf if index == 124 else math.nan
        mantissa, bias = 4, 15
    power, remainder = divmod(index, mantissa)
    fraction = remainder / mantissa
    if power == 0:
        return math.ldexp(sign * fraction, 1 - bias)
    return math.ldexp(sign * (1 + fraction), power - bias)


class Numeric(unittest.TestCase):
    def test_raw_float8(self):
        for scalar in (Scalar.E4M3FN, Scalar.E5M2):
            op = Arithmetic(scalar, Tolerance(.25, .125, 2, equal_nan=True))
            decoded = [floating(scalar, i) for i in range(256)]
            finite = sorted(set(value for value in decoded if math.isfinite(value)))
            positions = {x: k for k, x in enumerate(finite)}
            for left, a in enumerate(decoded):
                for right, b in enumerate(decoded):
                    decision = op.check(left, right)
                    if math.isnan(a) or math.isnan(b):
                        accepted = math.isnan(a) and math.isnan(b)
                        self.assertTrue(decision.special)
                    elif not math.isfinite(a) or not math.isfinite(b):
                        accepted = a == b
                        self.assertTrue(decision.special)
                    else:
                        diff = abs(a - b)
                        distance = abs(positions[a] - positions[b])
                        accepted = diff <= .25 + .125 * abs(a) or distance <= 2
                        self.assertEqual(decision.ulps, distance)
                        self.assertEqual(decision.absolute / op.unit, diff)
                    self.assertEqual(decision.reason is None, accepted)

    def test_finite_reference(self):
        rng = random.Random(87484)
        for scalar in (Scalar.F16, Scalar.BF16, Scalar.F32, Scalar.F64):
            absolute = 1.e-20
            relative = .013
            math_op = Arithmetic(scalar, Tolerance(absolute, relative))
            width = scalar.width * 8
            for i in range(1300):
                first = rng.getrandbits(width)
                second = rng.getrandbits(width)
                x = floating(scalar, first)
                y = floating(scalar, second)
                decision = math_op.check(first, second)
                if not math.isfinite(x) or not math.isfinite(y):
                    self.assertTrue(decision.special)
                    self.assertEqual(decision.reason is None, x == y)
                    continue
                delta = abs(Fraction(x) - Fraction(y))
                bound = Fraction(absolute) + Fraction(relative) * abs(Fraction(x))
                self.assertEqual(decision.reason is None, delta <= bound)
                self.assertEqual(decision.absolute, delta * math_op.unit)
                self.assertEqual(decision.reference, abs(Fraction(x)) * math_op.unit)

    def test_finite_bound_extremes(self):
        maximum, sign = 0x7fefffffffffffff, 1 << 63
        subnormal = math.ulp(0.)
        one = 0x3ff0000000000000
        two = 0x4000000000000000

        def check(x, y, **options):
            return Arithmetic(Scalar.F64, Tolerance(**options)).check(x, y)

        # Finite extremes can overflow subtraction in binary64. The
        # exact relative bound still distinguishes 2 from its neighbor.
        self.assertIsNone(check(maximum, maximum | sign, relative=2.).reason)
        self.assertEqual(check(maximum, maximum | sign,
                               relative=math.nextafter(2., 0.)).reason, "tolerance")
        self.assertEqual(check(1, 2, relative=.75).reason, "tolerance")
        self.assertIsNone(check(1, 2, absolute=subnormal).reason)
        self.assertIsNone(check(1 | sign, 1, ulps=2).reason)
        self.assertEqual(check(1 | sign, 1, ulps=1).reason, "tolerance")
        self.assertEqual(check(one, two, relative=.5).reason, "tolerance")
        self.assertIsNone(check(two, one, relative=.5).reason)
        self.assertIsNone(check(one, two, relative=.75, absolute=.25).reason)
        self.assertEqual(check(one, two, relative=.75,
                               absolute=math.nextafter(.25, 0.)).reason, "tolerance")

    def test_special_edges(self):
        a = 0x7f800000
        sign = 1 << 31
        for allow in (False, True):
            policy = Tolerance(1.e308, 1.e308, 1 << 63, equal_nan=allow, signed_zero=allow)
            compare = Arithmetic(Scalar.F32, policy).check
            self.assertEqual(compare(0, sign).reason is not None, allow)
            self.assertIsNone(compare(a, a).reason)
            self.assertEqual(compare(a, a | sign).reason, "infinity")
            self.assertEqual(compare(a, 1).reason, "infinity")
            self.assertEqual(compare(a + 1, a).reason, "nan")
            self.assertEqual(compare(a + 1, a + 1).reason is None, allow)
            self.assertEqual(compare(a + 1, (a + 2) | sign).reason is None, allow)
        self.assertIsNone(Arithmetic(Scalar.F32, None).check(a + 1, a + 1).reason)

    def test_invalid_arguments(self):
        for magnitude in [True, np.bool_(True), np.nan, -1, math.inf, 1+0j, "0.5", Fraction(1, 10**400)]:
            with self.subTest(magnitude=magnitude):
                self.assertRaises((ValueError, TypeError), Tolerance, absolute=magnitude)
                self.assertRaises((ValueError, TypeError), Tolerance, relative=magnitude)
        for options in [dict(equal_nan=0), dict(signed_zero=1), dict(ulps=2**64), dict(ulps=True)]:
            self.assertRaises((ValueError, TypeError), Tolerance, **options)
        self.assertRaises(TypeError, Rules, 0)
        self.assertRaises(TypeError, Rules, fields={"x": .1})
        self.assertRaises(ValueError, Rules, samples=65)
        self.assertRaises(ValueError, Arithmetic, Scalar.I8, Tolerance())
