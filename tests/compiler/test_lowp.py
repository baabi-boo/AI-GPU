# SPDX-License-Identifier: Apache-2.0
"""Microscale codebooks, bit-level permutations, reference and lowering checks."""

from dataclasses import replace
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import unittest

import numpy as np

from aigpu_cc import ArithmeticFault, Builder, InvalidIR, Tensor, TensorType, dumps, loads, lowp, rv64
from aigpu_cc.ir import infer
from aigpu_cc.lowp import Blocks, Dot, Element, Format, Packed, Scale
from aigpu_cc.lowp.bits import LANES, choose_factors, encode_scaled, pack_codes, unpack_codes
from aigpu_cc.lowp.windows import Plane, Source, Window, windows
from aigpu_cc.reference import evaluate, Limits
from test_scaled_simx import inventory, validation


def scalar_bits(number):
    return struct.pack("<f", number)


def expected(element, code):
    e, m, bias, largest = {
        "e2m1": (2, 1, 1, 7), "e2m3": (2, 3, 1, 31), "e3m2": (3, 2, 3, 31),
        "e4m3": (4, 3, 7, 126), "e5m2": (5, 2, 15, 123),
    }[element.value]
    sign = code >> (e + m)
    raw = code % (2**(e+m))
    if raw > largest:
        return None
    whole, fraction = divmod(raw, 2**m)
    magnitude = ((whole > 0) + fraction / 2**m) * 2**((whole or 1)-bias)
    return -magnitude if sign else magnitude


class Codebooks(unittest.TestCase):
    def test_static_inference_without_numpy(self):
        source = Path(__file__).resolve().parents[2]/"compiler"
        code = """
from aigpu_cc import Builder, dumps, loads
b = Builder()
x = b.input("x", (3, 35), "fp16")
s = b.op("block_scale", x, format="mxfp8")
v = b.op("block_quantize", x, s, format="mxfp8")
y = b.op("dot_scaled", v, s, v, s, lhs_format="mxfp8", rhs_format="mxfp8",
         length=35, transpose_b=True)
g = loads(dumps(b.finish(y)))
print(g.types[y].shape)
"""
        result = subprocess.run([sys.executable, "-S", "-B", "-c", code],
                                env={**os.environ, "PYTHONPATH": str(source)},
                                check=True, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.stdout.strip(), "(3, 3)")

    def test_every_element(self):
        for element in Element:
            field = element.encoding
            values = []
            codes = []
            for code in range(2**field.bits):
                value = expected(element, code)
                if value is None:
                    with self.assertRaises(ArithmeticFault):
                        element.decode(code)
                    with self.assertRaises(ArithmeticFault):
                        unpack_codes(np.array([code], "u1"), element, 1)
                else:
                    self.assertEqual(scalar_bits(element.decode(code)), scalar_bits(value))
                    self.assertEqual(element.encode(value), code)
                    codes.append(code)
                    values.append(value)
            self.assertEqual(field.subnormals, 2**field.fraction-1)
            self.assertEqual(field.maximum, max(values))
            self.assertEqual(field.smallest, min(v for v in values if v > 0))
            shape = (len(codes),)
            actual = encode_scaled(np.array(values, "f4"), np.ones(shape), element)
            np.testing.assert_array_equal(actual, codes)

    def test_midpoint_ties_and_neighbors(self):
        for kind in Format:
            values, scales, codes = [], [], []
            element = kind.element
            for scale in (kind.scale.decode(kind.scale.neutral), kind.scale.decode(6), .09375):
                for i, midpoint in enumerate(element.midpoints):
                    tie = np.float32(midpoint * scale)
                    if tie == 0 or float(tie) != midpoint * scale:
                        continue
                    for x, index in ((np.nextafter(tie, np.float32(0)), i),
                                     (tie, i + (i & 1)),
                                     (np.nextafter(tie, np.float32(np.inf)), i+1)):
                        for sign in (1., -1.):
                            values.append(float(x)*sign)
                            scales.append(scale)
                            codes.append(index + (sign < 0) * element.encoding.sign)
            quantized = encode_scaled(np.array(values, dtype="f4"), np.array(scales), element)
            np.testing.assert_array_equal(quantized, codes)
            for x, scale, code in zip(values, scales, codes, strict=True):
                self.assertEqual(element.encode(x, scale), code)

    def test_explicit_zero_scale(self):
        x = Tensor.from_array([-0., 0., -0.], dtype="fp32")
        scale = Tensor.from_array([0], dtype="u8")
        result = lowp.pack(x, "nvfp4", scales=scale)
        self.assertEqual(result.values.data, bytes([8, 8]))
        self.assertEqual(result.unpack(), x)
        for i in range(3):
            sample = result.sample((i,))
            self.assertEqual(Element.E2M1.encode(sample.value, sample.scale), sample.code)

    def test_required_scales(self):
        x = Tensor.from_array([1., 2.], dtype="fp32")
        with self.assertRaisesRegex(InvalidIR, "explicit"):
            lowp.block_quantize(x, None, "mxfp4")
        self.assertEqual(lowp.pack(x, "mxfp4").scales, lowp.block_scale(x, "mxfp4"))

    def test_scales(self):
        for kind in Format:
            scale = kind.scale
            maximum = kind.element.encoding.maximum
            self.assertEqual(kind.choose(0), scale.neutral)
            self.assertEqual(kind.describe()["element_bits"], kind.bits)
            self.assertEqual(kind.group % kind.cluster, 0)
            self.assertEqual(kind.group_bytes, kind.group * kind.bits // 8)
            for code in range(256):
                if code > scale.highest:
                    with self.assertRaises(ArithmeticFault):
                        scale.decode(code)
                    continue
                value = 2.**(code-127) if scale is Scale.E8M0 else expected(Element.E4M3, code)
                self.assertEqual(scale.decode(code), value)
                if 0 < value * maximum <= np.finfo("f4").max.item():
                    self.assertEqual(kind.choose(value*maximum), code)
            maxima = np.array([0, 2.**-149, .125, .9375, 19., 1.3e27, np.finfo("f4").max], "f4")
            expected_values = [kind.choose(float(x)) for x in maxima]
            np.testing.assert_array_equal(choose_factors(maxima, kind), expected_values)

    def test_packing_against_unbounded_integer(self):
        rng = np.random.default_rng(29)
        for element in Element:
            field = element.encoding
            for length in range(1, 74):
                data = rng.integers(0, field.largest+1, size=(3, length), dtype="u1")
                data |= rng.integers(0, 2, size=data.shape, dtype="u1") * field.sign
                payload = pack_codes(data, element)
                for row in range(3):
                    target = sum(int(x) << (i*field.bits) for i, x in enumerate(data[row]))
                    self.assertEqual(int.from_bytes(bytes(payload[row]), "little"), target)
                restored = unpack_codes(payload, element, length)
                np.testing.assert_array_equal(restored, data)
                if length * field.bits % 8:
                    payload[-1, -1] |= 128
                    with self.assertRaisesRegex(ArithmeticFault, "padding"):
                        unpack_codes(payload, element, length)

    def test_nonfinite_and_subnormal(self):
        for kind in Format:
            largest = np.finfo("f4").max.item()
            code = kind.element.encode(largest, kind.scale.decode(kind.scale.highest))
            self.assertTrue(math.isfinite(kind.element.decode(code, kind.scale.decode(kind.scale.highest))))
            for value in (float("inf"), float("-inf"), float("nan"), 2.**129):
                with self.assertRaises(ArithmeticFault):
                    kind.element.encode(value)
                with self.assertRaises(ArithmeticFault):
                    kind.choose(value)
            for value in (1., -2.):
                with self.assertRaises(ArithmeticFault):
                    kind.element.encode(value, 0)
            with self.assertRaises(InvalidIR):
                kind.element.decode(-1)
            self.assertEqual(kind.element.encode(-0., 0.), kind.element.encoding.sign)
        self.assertEqual(Scale.E8M0.decode(0), 2.**-127)
        with self.assertRaises(ArithmeticFault):
            Element.E5M2.decode(123, 2.**127)
        with self.assertRaises(InvalidIR):
            Format.parse("fp32")
        with self.assertRaises(ArithmeticFault):
            choose_factors(np.array([np.nan], "f4"), Format.MXFP8)


class Conversion(unittest.TestCase):
    def test_axis_and_column_storage(self):
        rng = np.random.default_rng(17)
        for kind in Format:
            for shape in ((37,), (17, 5), (2, 33, 3), (2, 3, 2, 5)):
                for axis in range(len(shape)):
                    layout = "column" if len(shape) > 1 else "row"
                    data = rng.normal(size=shape)
                    data.flat[0] = -0.
                    source = Tensor.from_array(data, dtype="bf16", layout=layout)
                    p = lowp.pack(source, kind, axis)
                    self.assertEqual(p.scales, lowp.block_scale(source, kind, axis))
                    self.assertEqual(p.values, lowp.block_quantize(source, p.scales, kind, axis))
                    self.assertEqual(p.blocks.nbytes, len(p.scales.data) + len(p.values.data))
                    self.assertEqual(len(p.digest()), 64)
                    pair = Packed.wrap(Tensor.from_array(p.values.array(), layout=layout),
                                       Tensor.from_array(p.scales.array(), layout=layout),
                                       kind, axis, shape[axis])
                    pair.check()
                    self.assertEqual(p.unpack(), pair.unpack())
                    unpacked = pair.unpack().array()
                    original = source.array()
                    for point in np.ndindex(shape):
                        result = pair.sample(point)
                        value = float(original[point])
                        self.assertEqual(kind.element.encode(value, result.scale), result.code)
                        self.assertEqual(scalar_bits(result.value), unpacked[point].tobytes())

    def test_long_lines_and_strided_tiles(self):
        rng = np.random.default_rng(2)
        for shape, axis in (((2, 65563), 1), ((19, 19, 1024), 0), ((65537,), 0)):
            source = Tensor.from_array(rng.normal(size=shape), dtype="fp16")
            packed = lowp.pack(source, Format.MXFP6_E2M3, axis)
            total = 0
            y = packed.unpack().array()
            for tile in windows(packed.blocks):
                self.assertLessEqual(tile.rows*tile.width, LANES)
                total += tile.rows*tile.width
                pos = tile.coordinates(tile.rows-1, tile.width-1)
                self.assertEqual(y[pos], packed.sample(pos).value)
            self.assertEqual(total, math.prod(shape))

    def test_invalid(self):
        valid = Blocks((5, 6), "mxfp4")
        with self.assertRaises(InvalidIR):
            Blocks((), "mxfp4")
        with self.assertRaises(InvalidIR):
            valid.locate((1,))
        with self.assertRaises(InvalidIR):
            valid.locate((1, 6))
        with self.assertRaises(InvalidIR):
            Blocks.from_values(TensorType((2, 2), "u8"), "mxfp6_e2m3")
        with self.assertRaises(InvalidIR):
            Blocks.from_values(TensorType((2, 2), "u8"), "mxfp4", length=2)
        with self.assertRaises(InvalidIR):
            Packed(valid, Tensor.splat(valid.scales, 0), Tensor.splat(valid.scales, 1))
        with self.assertRaises(InvalidIR):
            Window(valid, 0, 1, 1, 6)
        with self.assertRaises(InvalidIR):
            Window(Blocks((65537,), "mxfp4"), 0, 1, 0, 65537)
        tile, = tuple(windows(valid))
        other = Blocks((5, 7), "mxfp4")
        source = Source(other, Tensor.splat(TensorType(other.shape, "fp32"), 0.))
        with self.assertRaises(InvalidIR):
            source.read(tile)
        with self.assertRaises(InvalidIR):
            Plane(other, scales=True).read(tile)
        source = Tensor.splat(TensorType(valid.shape, "fp32"), 1.)
        with self.assertRaises(ArithmeticFault):
            lowp.pack(source, "nvfp4", scales=Tensor.splat(valid.scales, 0))
        with self.assertRaises(ArithmeticFault):
            lowp.pack(source, "mxfp4", scales=Tensor.splat(valid.scales, 255))
        with self.assertRaises(ArithmeticFault):
            lowp.pack(Tensor.splat(source.type, math.inf), "nvfp4")

    def test_exact_byte_count(self):
        for kind in Format:
            for width in range(1, 140):
                blocks = Blocks((width, 3, 4), kind, 0)
                self.assertEqual(blocks.tail_mask, 255 >> (blocks.width*8 - width*kind.bits))
                self.assertEqual(blocks.width, math.ceil(width * kind.bits / 8))
                self.assertEqual(blocks.values.shape, (blocks.width, 3, 4))
                self.assertEqual(blocks.scales.shape, (3, 4, math.ceil(width / kind.group)))


class Matrix(unittest.TestCase):
    def test_inference_and_output(self):
        b = Builder()
        x = b.input("x", (3, 5), "fp16")
        scale = b.op("block_scale", x, format="mxfp4")
        raw = b.op("block_quantize", x, scale, format="mxfp4")
        self.assertEqual(b.type(raw), TensorType((3, 3), "u8"))
        self.assertEqual(b.type(scale), TensorType((3, 1), "u8"))
        config = {"lhs_format": "mxfp4", "rhs_format": "mxfp4", "transpose_b": True, "length": 5}
        value = b.op("dot_scaled", raw, scale, raw, scale, **config)
        self.assertEqual(b.type(value), TensorType((3, 3), "fp32"))
        args = b.type(raw), b.type(scale), b.type(raw), b.type(scale)
        self.assertEqual(Dot.infer(*args, **config).attributes(), {"transpose_a": False, **config})
        for key, bad in (("length", 7), ("lhs_format", "e2m1"), ("rhs_format", 1),
                         ("transpose_a", 1), ("unknown", None)):
            with self.assertRaises(InvalidIR):
                infer("dot_scaled", args, {**config, key: bad})
        with self.assertRaises(InvalidIR):
            infer("dot_scaled", args, {k: v for k, v in config.items() if k != "length"})
        with self.assertRaises(InvalidIR):
            infer("block_dequantize", args[:2], {"format": "mxfp4", "length": 4})
        with self.assertRaises(InvalidIR):
            infer("block_scale", args[:1], {"format": "mxfp4"})
        graph = b.finish(value)
        data = {"x": Tensor.splat(b.type(x), 2.)}
        with self.assertRaisesRegex(InvalidIR, "work"):
            evaluate(graph, data, limits=Limits(max_work=256))
        actual = evaluate(graph, data)[value]
        np.testing.assert_array_equal(actual.array(), np.full((3, 3), 20.))

    def test_batches_and_tails(self):
        rng = np.random.default_rng(6)
        for a, c in zip(Format, reversed(tuple(Format))):
            for shape in ((2, 1, 3, 5), (5, 32, 128), (35, 77)):
                k = shape[-1]
                m = shape[-2]
                n = 34
                x = rng.normal(size=shape).astype("f4")
                y = rng.normal(size=(1, k, n)).astype("f4")
                if x.ndim == 4:
                    y = np.concatenate([y, y, y])
                left = lowp.pack(Tensor.from_array(x), a)
                right = lowp.pack(Tensor.from_array(y), c, -2)
                dot = Dot(left.blocks, right.blocks)
                self.assertEqual(dot.rows, m)
                self.assertEqual(dot.cols, n)
                expected_values = np.zeros(dot.output.shape, dtype="f4")
                xf = left.unpack().array()
                yf = right.unpack().array()
                for i in range(k):
                    expected_values += xf[..., :, i, None] * yf[..., None, i, :]
                answer = lowp.product(left, right)
                self.assertEqual(answer.data, expected_values.tobytes())
                again = lowp.dot_scaled(left.values, left.scales, right.values, right.scales,
                                        **dot.attributes())
                self.assertEqual(again, answer)
                with self.assertRaisesRegex(InvalidIR, "products"):
                    lowp.product(left, right, max_products=1)

    def test_overflow(self):
        values = Tensor.splat(TensorType((2, 2), "fp32"), 1.e25)
        p = lowp.pack(values, "mxfp8")
        with self.assertRaisesRegex(ArithmeticFault, "scaled dot"):
            lowp.product(p, p)
        with self.assertRaises(InvalidIR):
            Dot(p.blocks, replace(p.blocks, shape=(3, 3)))
        with self.assertRaises(InvalidIR):
            Dot(p.blocks, Blocks((2,), "nvfp4"))
        with self.assertRaises(InvalidIR):
            Dot(p.blocks, Blocks((2, 3, 5), "nvfp4", 0))

    def test_roundtrip_and_emit(self):
        for graph, args in (inventory(), validation()):
            decoded = loads(dumps(graph))
            self.assertEqual(graph, decoded)
            values = evaluate(decoded, args)
            self.assertEqual(set(values), set(graph.outputs))
            plan = rv64.lower(decoded)
            source = rv64.emit_source(plan).decode()
            self.assertIn('#include "lowp.hpp"', source)
            self.assertIn("lowp::Codec", source)
            self.assertNotIn("asm volatile", source)
            self.assertTrue(all(s.wmma is None and s.tile is None for s in plan.stages))
