# SPDX-License-Identifier: Apache-2.0
"""Memory effects, alias proofs, predicates, collision order and clipped DXA windows."""

from itertools import product
import unittest

import numpy as np

import aigpu_triton as gpu
import aigpu_triton.language as tl
from aigpu_cc import ArithmeticFault, DType, InvalidIR, Tensor, TensorType, rv64
from test_examples import grid, matmul, product as product_data, vector_copy


@gpu.jit
def dynamic(x, y, z):
    i = tl.arange(0, 8)
    keep = tl.load(x+i) > 0
    values = tl.load(y+i, mask=keep, other=tl.where(keep, 999, 7))
    tl.store(z+i, tl.where(keep, values.to(tl.int32), 512), mask=keep)
    tl.store(x+i, values)


@gpu.jit
def inplace(x):
    start = 4*tl.program_id(0)
    a = x + start
    b = tl.arange(0, 4) + a
    value = tl.load(b)
    tl.store(b, value+1)
    tl.store(a, tl.load(b[-1]) + (b[1]-a))


@gpu.jit
def updates(x, values, previous, enabled, mode: tl.constexpr):
    i = 4*tl.program_id(0) + tl.arange(0, 4)
    ptr = x + ((i*i + i + 1) % 5)
    update = tl.load(values+i)
    mask = tl.load(enabled+i)
    if mode == "add":
        old = tl.atomic_add(ptr, update, mask)
    elif mode == "min":
        old = tl.atomic_min(ptr, update, mask)
    elif mode == "max":
        old = tl.atomic_max(ptr, update, mask)
    elif mode == "swap":
        old = tl.atomic_xchg(ptr, update, mask)
    else:
        old = tl.atomic_cas(ptr, 0, update, mask)
    tl.store(previous+i, old)


@gpu.jit
def tiled(x, y, dx: tl.constexpr, origin: tl.constexpr, pitch: tl.constexpr,
          padding: tl.constexpr):
    pointer = tl.make_block_ptr(x+1, (3, 5), (pitch, 1),
                                (tl.program_id(0), origin), (2, 4), (1, 0))
    values = tl.load(pointer, boundary_check=(0, 1), padding_option=padding, dxa=dx)
    tl.store(y + tl.program_id(0)*8 + tl.arange(0, 8), values.reshape(-1))


class Accesses(unittest.TestCase):
    def test_predicates_and_narrowing(self):
        x = np.array([-1, 0, 2, 4, -3, 7, 9, -1], "i4")
        y = np.arange(8, dtype="i1")
        z = np.full(8, -8, dtype="i1")
        report = dynamic[1](x, y, z, launch=gpu.Reference())
        np.testing.assert_array_equal(report.outputs["x"].array(), np.where(x>0, y, 7))
        np.testing.assert_array_equal(report.outputs["z"].array(), np.where(x>0, y, -8))
        self.assertTrue(report.compilation.effects[1].dynamic_predicate)
        self.assertTrue(report.compilation.effects[2].dynamic_predicate)
        np.testing.assert_array_equal(z, [-8]*8)

    def test_pointer_aliases(self):
        values = np.arange(12, dtype="i4")
        expected = values + 1
        expected[::4] = values[3::4] + 2
        result = inplace[3](values, launch=gpu.Reference(writeback=True))
        self.assertEqual(result.compilation.output_names, ("x",))
        np.testing.assert_array_equal(values, expected)
        with self.assertRaisesRegex(gpu.MemoryConflict, "aliases"):
            vector_copy[1](values[:5], values[4:9], 5, launch=gpu.Reference(writeback=True))
        values.flags.writeable = False
        with self.assertRaisesRegex(gpu.LanguageError, "writable"):
            inplace[3](values, launch=gpu.Reference(writeback=True))

    def test_ordered_atomic_updates(self):
        rng = np.random.default_rng(411)
        for kind, mode in product(("i4", "f4"), ("add", "min", "max", "swap", "cas")):
            if mode == "cas" and kind == "f4":
                continue
            x = np.array([9, 0, -3, 0, 0], kind)
            values = rng.integers(-8, 8, 20).astype(kind)
            mask = rng.integers(0, 2, 20).astype(bool)
            expected = x.copy()
            previous = np.zeros_like(values)
            for i, value in enumerate(values):
                if not mask[i]:
                    continue
                index = (i*i+i+1) % 5
                old = previous[i] = expected[index]
                expected[index] = {
                    "add": old+value, "max": max(old, value), "min": min(old, value),
                    "swap": value, "cas": value if old == 0 else old,
                }[mode]
            report = updates[5](x, values, np.empty_like(values), mask, mode, launch=gpu.Reference())
            np.testing.assert_array_equal(report.outputs["x"].array(), expected)
            np.testing.assert_array_equal(report.outputs["previous"].array(), previous)

    def test_atomic_inactive_overflow(self):
        x = np.full(5, 2**31-1, dtype="i4")
        values = np.ones(8, dtype="i4")
        enabled = np.zeros(8, dtype=bool)
        result = updates[2](x, values, np.empty_like(values), enabled, "add", launch=gpu.Reference())
        np.testing.assert_array_equal(result.outputs["x"].array(), x)
        enabled[3] = True
        with self.assertRaises(ArithmeticFault):
            updates[2](x, values, np.empty_like(values), enabled, "add",
                       launch=gpu.Reference(writeback=True))
        np.testing.assert_array_equal(x, np.full(5, 2**31-1, dtype="i4"))

    def test_more_than_one_operand_group(self):
        program = gpu.from_source("""
            def many(x, previous):
                lane = tl.arange(0, 65)
                old = tl.atomic_xchg(x + lane*0, lane)
                tl.store(previous + lane, old)
        """)
        report = program[1](np.array([-1], "i4"), TensorType((65,), "i32"), launch=gpu.Reference())
        np.testing.assert_array_equal(report.outputs["previous"].array(), np.arange(-1, 64))
        np.testing.assert_array_equal(report.outputs["x"].array(), [64])
        plan = rv64.lower(report.compilation.graph)
        self.assertTrue(all(len(stage.operation.inputs) <= 64 for stage in plan.stages))

    def test_static_conflicts(self):
        cases = {
            "tl.store(x+i, 0)": "overlapping",
            "tl.store(x+i*0+pid, 0)": "overlapping",
            "tl.store(x+pid, tl.load(x+(1-pid)))": "load by another program",
            "tl.store(x+pid, 0)\n    tl.load(x+(1-pid))": "another program's store",
            "tl.store(x+pid, 0)\n    tl.store(x+(1-pid), 1)": "another program's store",
            "tl.atomic_add(x, 1)\n    tl.load(x)": "atomic",
            "tl.load(x)\n    tl.atomic_add(x, 1)": "atomic",
            "tl.store(x + pid*4 + i + 1, 0)": "outside",
            "tl.store(x+i*4, 0, mask=tl.load(x+i)>0)": "outside",
            "tl.store(x+tl.load(x+i), 1)": "statically known",
            "tl.load(tl.make_block_ptr(x, (7,), (1,), (6,), (2,), (0,)))": "unchecked",
        }
        for expression, reason in cases.items():
            prefix = "def test(x):\n    i = tl.arange(0,4)\n    pid = tl.program_id(0)\n    "
            with self.subTest(expression=expression), self.assertRaisesRegex(gpu.Diagnostic, reason):
                gpu.from_source(prefix + expression).compile(2, TensorType((8,), "i32"))


class Blocks(unittest.TestCase):
    def test_dxa_or_gather(self):
        x = np.arange(33, dtype="f4")
        target = TensorType((4, 2, 4), "fp32")
        for origin, pitch, pad in product((-1, 0, 3, 7), (4, 7), ("", "nan", "zero")):
            expected = np.full(target.shape, np.nan if pad == "nan" else 0., dtype="f4")
            for program, row, col in np.ndindex(target.shape):
                if program + row < 3 and 0 <= origin + col < 5:
                    expected[program, row, col] = x[1 + (program+row)*pitch + origin + col]
            eligible = origin >= 0 and pad != "nan"
            for dx in (None, False, True):
                if dx and not eligible:
                    with self.assertRaisesRegex(gpu.Diagnostic, "DXA"):
                        tiled.compile(4, x, target, dx, origin, pitch, pad)
                    continue
                result = tiled[4](x, target, dx, origin, pitch, pad, launch=gpu.Reference())
                np.testing.assert_array_equal(result.outputs["y"].array(), expected)
                self.assertEqual(len(result.compilation.transfers), int(eligible and dx is not False))
                if eligible and dx is not False:
                    self.assertTrue(any(node.kind == "block_load" for node in result.compilation.graph.nodes))
                else:
                    self.assertTrue(result.compilation.effects[0].unavailable)

    def test_physical_addresses(self):
        args, _ = product_data(kind="f2")
        variant = matmul.compile(grid, *args)
        for item in variant.transfers:
            tensor = Tensor.from_array(args[0 if item.name == "a" else 1])
            for p in range(item.programs):
                window = gpu.Window(item, p, 0x10F0, 8, 32)
                profile = window.describe()
                self.assertEqual(sum(r.nbytes for r in window.runs()), profile["active_bytes"])
                self.assertEqual(item.descriptor.tile_bytes, window.active_bytes + profile["zero_bytes"])
                replay = item.replay(p, tensor)
                for coords in np.ndindex(item.shape):
                    scalar = window.element(coords)
                    if scalar["zero_filled"]:
                        expected = 0
                    else:
                        offset = scalar["argument_byte_offset"]
                        self.assertEqual(offset + window.base, scalar["address"])
                        expected = tensor.array().reshape(-1)[offset//2]
                    self.assertEqual(replay.array()[coords], expected)

    def test_noncanonical_layout(self):
        source = Tensor.from_array(np.arange(36).reshape(6, 6), dtype=DType.BF16, layout="column")
        target = TensorType((4, 2, 4), "bf16", "column")
        report = tiled[4](source, target, True, 3, 6, "zero", launch=gpu.Reference())
        transfer = report.compilation.transfers[0]
        blocks = np.stack([transfer.replay(i, source).array() for i in range(4)])
        # Stores are issued in physical order, independent of the declared destination layout.
        self.assertEqual(report.outputs["y"].data, Tensor.from_array(blocks, dtype="bf16").data)
        self.assertEqual(report.outputs["y"].type, target)
        with self.assertRaises(InvalidIR):
            gpu.Window(transfer, 4)
        with self.assertRaises(InvalidIR):
            gpu.Window(transfer, 0, line_bytes=47)
        with self.assertRaises(InvalidIR):
            gpu.Window(transfer, 1).element((3, 0))
