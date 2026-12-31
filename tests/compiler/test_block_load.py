# SPDX-License-Identifier: Apache-2.0
"""Descriptor geometry, per-program origins, physical layout and DCR allocation."""

from dataclasses import replace
from functools import lru_cache
from itertools import product
import struct
import unittest

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, rv64
from aigpu_cc.ir import ArithmeticFault, dumps, loads
from aigpu_cc.ir.dxa import BlockLoad, Descriptor, Register
from aigpu_cc.passes import CapacityError, optimize
from aigpu_cc.reference import evaluate
from aigpu_cc.rv64.audit import Inventory, category
from aigpu_cc.rv64.dxa import Binding, allocate, instruction


def mixed(seed=44):
    """Pitched source with cropped, empty, misaligned-to-cache-line and transposed tiles."""
    rng = np.random.default_rng(seed)
    builder = Builder("block_loads")
    supplied = {}
    outputs = []
    direct = {}
    for rank, kind in enumerate(("i8", "fp16", "bf16", "i32", "fp32"), 1):
        full = (9, 6, 3, 2, 3)[:rank]
        steps = (11, 70, 211, 448)[:rank - 1]
        tile = (7, 3, 2, 1, 2)[:rank]
        order = tuple(int(i) for i in rng.permutation(rank))
        positions = np.array([
            (0, 0, 0, 0, 0)[:rank],
            (3, 2, 1, 0, 1)[:rank],
            (8, 5, 2, 1, 2)[:rank],
            (9, 1, 1, 1, 0)[:rank],
            (1, 1, 0, 0, 1)[:rank],
        ], "i4")
        size = sum((n - 1) * step for n, step in zip(full, (1, *steps))) + 4
        data = Tensor.from_array(rng.integers(-100, 100, size=size), dtype=kind)
        origins = Tensor.from_array(positions, dtype="i32", layout="column")
        source = builder.input(f"x{rank}", data.type)
        issue = builder.input(f"indices{rank}", origins.type)
        supplied[source] = data
        supplied[issue] = origins
        node = builder.op("block_load", source, issue, sizes=full, steps=steps, tile=tile, order=order,
                          base_offset=3 * data.type.dtype.bytes)
        outputs.append(node)
        actual = data.array()
        # Scalar oracle in logical coordinates, independent of the vectorized interpreter.
        expected = np.zeros(builder.type(node).shape, actual.dtype)
        for item in np.ndindex(expected.shape):
            program, *index = item
            point = [int(positions[program, i]) + index[axis] for i, axis in enumerate(order)]
            if all(coord < maximum for coord, maximum in zip(point, full)):
                position = 3 + sum(a * b for a, b in zip(point, (1, *steps)))
                expected[item] = actual[position]
        direct[node] = Tensor.from_array(expected, builder.type(node))
    return builder.finish(*outputs), supplied, direct


def pressure():
    b = Builder("replacement")
    src = b.input("x", (48,), "u8")
    first = b.constant("a", Tensor.from_array([[0]], dtype="i32"))
    second = b.constant("b", Tensor.from_array([[1]], dtype="i32"))
    bases = list(range(20)) + [0, 12, 15, 19, 17]
    outputs = []
    for i, offset in enumerate(bases):
        origin = first if i < 20 else second
        outputs.append(b.op("block_load", src, origin, sizes=(20,), steps=(), tile=(12,),
                            order=(0,), base_offset=offset))
    value = Tensor.from_array(np.arange(48), dtype="u8")
    return b.finish(*outputs), {"x": value}


def ring_pressure(ranks):
    builder = Builder("ring_pressure")
    x = builder.input("x", (len(ranks),), "u8")
    origins = {}
    outputs = []
    for i, rank in enumerate(ranks):
        if rank not in origins:
            value = Tensor.from_array([[0] * rank], dtype="i32")
            origins[rank] = builder.constant(f"position{rank}", value)
        outputs.append(builder.op("block_load", x, origins[rank], sizes=(1,)*rank,
                                  steps=(1,)*(rank-1), tile=(1,)*rank, order=tuple(range(rank)),
                                  base_offset=i))
    return builder.finish(*outputs), {"x": Tensor.from_array(np.arange(len(ranks)) + 9, dtype="u8")}


class BlockLoads(unittest.TestCase):
    def test_cp_ring_capacity(self):
        boundary, _ = ring_pressure([5]*44 + [2])
        plan = rv64.lower(boundary)
        self.assertEqual(sum(len(s.dxa.words) + 2 for s in plan.stages), 1024)
        for ranks in ([5]*44 + [3], [5]*48):
            graph, _ = ring_pressure(ranks)
            with self.assertRaisesRegex(CapacityError, "CP ring.*serial"):
                rv64.lower(graph)
            serial = rv64.lower(graph, rv64.Options(mode="serial"))
            self.assertEqual(len(serial.batches), len(ranks))

    def test_interpreter(self):
        graph, supplied, direct = mixed()
        rebuilt = loads(dumps(graph))
        self.assertEqual(rebuilt, graph)
        self.assertEqual(evaluate(rebuilt, supplied), direct)
        frozen = graph.specialize(supplied)
        optimized = optimize(frozen).graph
        self.assertEqual(len(optimized.nodes), 5)
        self.assertEqual(evaluate(optimized, {}), direct)
        supplied["indices3"] = Tensor.splat(supplied["indices3"].type, -1)
        with self.assertRaisesRegex(ArithmeticFault, "nonnegative"):
            evaluate(rebuilt, supplied)

    def test_payload_preserved(self):
        bits = np.array([0x7f81, 0x8000, 0x7fc1, 0x42, 0xffff], dtype="<u2")
        b = Builder()
        x = b.input("x", (5,), "bf16")
        ids = b.constant("index", Tensor.from_array([[0], [1], [2**31 - 1]], dtype="i32"))
        y = b.op("block_load", x, ids, sizes=(5,), steps=(), tile=(6,), order=(0,))
        data = Tensor(b.type(x), bits.tobytes())
        result = evaluate(b.finish(y), {x: data})[y]
        expected = np.zeros((3, 6), dtype="<u2")
        expected[0, :5] = bits
        expected[1, :4] = bits[1:]
        self.assertEqual(result.data, expected.tobytes())

    def test_rejected(self):
        b = Builder()
        x = b.input("x", (60,), "fp32")
        origins = b.input("origin", (7, 2), "i32")
        default = dict(sizes=(8, 6), steps=(10,), tile=(8, 8), order=(1, 0))
        for overwrite in (dict(steps=(0,)), dict(tile=(256, 256)), dict(order=(0, 0)),
                          dict(base_offset=3), dict(base_offset=24), dict(sizes=(12, 6)),
                          dict(tile=(2, 0)), dict(steps=(3, 2)), dict(order=(1, 2))):
            with self.subTest(overwrite=overwrite), self.assertRaises(InvalidIR):
                b.op("block_load", x, origins, **{**default, **overwrite})
        for bad in (b.input("float", (2, 2), "fp32"), b.input("wrong", (7, 1), "i32"),
                    b.input("vector", (2,), "i32")):
            with self.assertRaisesRegex(InvalidIR, "origins"):
                b.op("block_load", x, bad, **default)
        with self.assertRaisesRegex(InvalidIR, "flat"):
            b.op("block_load", origins, origins, **default)

    def test_descriptor_identity(self):
        for rank, width in product(range(1, 6), (1, 2, 4, 8)):
            d = Descriptor((10,)*rank, (width*11, width*111, width*1111, width*11111)[:rank-1],
                           (3,)*rank, width)
            for slot in (0, 7, 15):
                base = (1 << 38) + 256
                words = d.encode(base, slot)
                self.assertEqual(len(words), (7, 10, 14, 17, 21)[rank - 1])
                self.assertEqual(Descriptor.decode(words), (d, base, slot))
                for broken in (words[:-1], words[::-1], words[1:] + (words[0],),
                               (*words[:-1], replace(words[-1], value=1))):
                    with self.assertRaises(InvalidIR):
                        Descriptor.decode(broken)
            load = BlockLoad(d, tuple(reversed(range(rank))), 0)
            self.assertEqual(load.local_steps, tuple(reversed([3**i for i in range(rank)])))
            points = list(d.offsets((9,)*rank))
            self.assertEqual(points[0], d.storage_bytes - width)
            self.assertEqual(points[1:], [None]*(len(points)-1))
        with self.assertRaises(InvalidIR):
            Register(0, 0)
        with self.assertRaises(InvalidIR):
            d.encode(1, 16)
        with self.assertRaises(InvalidIR):
            d.encode(1, 0)
        with self.assertRaises(InvalidIR):
            d.encode((1 << 48) - 8, 0)

    def test_launch_extension(self):
        graph, _, _ = mixed()
        for mode in ("grouped", "serial"):
            plan = rv64.lower(graph, rv64.Options(block=24, max_blocks=2, mode=mode))
            packet = plan.descriptor()
            self.assertEqual(struct.unpack_from("<I", packet, 20)[0], 2 + (mode == "serial"))
            offset = 24 + 20*len(plan.stages)
            self.assertEqual(struct.unpack_from("<I", packet, offset)[0], 5)
            offset += 4
            source = rv64.emit_source(plan)
            self.assertEqual(source.count(b"ready.expect_tx(1)"), 5)
            self.assertEqual(source.count(b"overlaps && get_sub_group_id()"), 5)
            self.assertEqual(source.count(b"ready.arrive_and_wait()"), 10)
            for stage in plan.stages:
                issue = stage.dxa
                self.assertEqual(stage.items, 24*issue.programs)
                self.assertEqual(stage.thread_work(0), 3)
                self.assertEqual(stage.thread_work(47), 2)
                self.assertEqual(stage.local_bytes % 8, 0)
                size = 16 + 8*len(issue.words)
                self.assertEqual(packet[offset:offset+size], issue.record(stage.ordinal))
                offset += size
                self.assertIn(f"vx_dxa_issue_{issue.rank}d_wg(".encode(), source)
                with self.assertRaisesRegex(InvalidIR, "DXA"):
                    replace(stage, local_bytes=0)
            self.assertEqual(offset, len(packet))

    def test_inventory(self):
        for rank in range(1, 6):
            word = instruction(rank)
            self.assertEqual(category(word), "dxa")
            stats = Inventory("example", (("dxa", 1),), 0, 0, 0, 0, 0, dxa_sites=((0x100, word),))
            stats.check_dxa(rank)
            for wrong in (None, 1 if rank > 2 else 5):
                with self.assertRaisesRegex(InvalidIR, "unexpected DXA"):
                    stats.check_dxa(wrong)
            with self.assertRaisesRegex(InvalidIR, "missing"):
                replace(stats, dxa_sites=()).check_dxa(rank)

    def test_replacement_is_optimal(self):
        desc = Descriptor((10,), (), (1,), 1)
        values = tuple(Binding(desc, i) for i in range(3))
        for sequence in product(range(3), repeat=6):
            @lru_cache(None)
            def optimum(index, held):
                if index == len(sequence):
                    return 0
                key = sequence[index]
                if key in held:
                    return optimum(index + 1, held)
                choices = [held] if len(held) < 2 else [held - {k} for k in held]
                return 1 + min(optimum(index+1, remain | {key}) for remain in choices)

            requests = tuple(values[k] for k in sequence)
            allocated = allocate(requests, slots=2)
            self.assertEqual(sum(item.update for item in allocated), optimum(0, frozenset()))
            table = {}
            for request, item in zip(requests, allocated):
                if item.update:
                    table[item.slot] = request
                self.assertEqual(table[item.slot], request)
        graph, values = pressure()
        plan = rv64.lower(graph, rv64.Options(schedules=("source",)))
        self.assertEqual(sum(bool(s.dxa.words) for s in plan.stages), 20)
        self.assertEqual(len(evaluate(graph, values)), 25)
