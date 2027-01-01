# SPDX-License-Identifier: Apache-2.0
"""Seam invariance across reusable launches and resumable state."""

from dataclasses import replace
import hashlib
import unittest

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, TensorType, reference, rv64, scan
from aigpu_cc.passes import CapacityError


def workload(s, total):
    batch, channels = s.batch, s.channels
    spec = TensorType((batch, total, channels), s.dtype)
    rng = np.random.default_rng(137)
    values = rng.integers(0 if s.dtype.value == "u8" else -9, 10, spec.shape)
    if s.dtype.floating:
        values = rng.normal(size=spec.shape)
        values[:, ::19] *= 1.e3
    flags = rng.random((batch, total, 1)) < .05
    flags[0, :] = False
    carry = Tensor.from_array(np.arange(batch*channels).reshape(s.carry.shape), s.carry)
    return Tensor.from_array(values, spec), Tensor.from_array(flags), carry


def full(s, data):
    x, h, seed = data
    b = Builder("full")
    for name, value in zip(("values", "heads", "carry"), data, strict=True):
        b.input(name, value.type.shape, value.type.dtype)
    nodes = [b.op("segmented_sum", "values", "heads", "carry", axis=1, name=kind,
                  reverse=s.reverse, exclusive=kind == "exclusive") for kind in s.graph.outputs]
    plan = rv64.lower(b.finish(*nodes), s.options())
    return rv64.replay_scheduled(plan, {"values": x, "heads": h, "carry": seed}).outputs


def check_stream(case, s, total, launch=None):
    data = workload(s, total)
    values, flags, initial = data
    whole = full(s, data)
    cursor = s.initial(total, initial)
    case.assertEqual(s.record_bytes, len(cursor.checkpoint()))
    while not cursor.finished:
        # No caller-owned prior window is required to resume.
        saved = cursor.checkpoint()
        cursor = s.restore(saved, expected_sha256=cursor.digest())
        span = cursor.next_interval()
        request = cursor.prepare(span.first, span.extract(values), span.extract(flags))
        result = request.simulate()
        if launch is not None:
            case.assertEqual(launch(request), result)
        for name, value in whole.items():
            case.assertEqual(span.extract(value), getattr(result, name))
        case.assertEqual(saved, cursor.checkpoint())
        cursor = result.cursor
    case.assertEqual(cursor.windows, (total+s.width-1)//s.width)
    at = 0 if s.reverse else -1
    check = whole["inclusive"].array()[:, at]
    case.assertEqual(Tensor.from_array(check, s.carry), cursor.carry)
    with case.assertRaises(InvalidIR):
        cursor.next_interval()
    return cursor


class Streaming(unittest.TestCase):
    def test_seams(self):
        for dtype, chunk, n in (("fp16", 1, 67), ("bf16", 2, 47), ("i8", 4, 128),
                                ("i32", 8, 155), ("u8", 2, 1), ("fp32", 4, 157)):
            for reverse in (False, True):
                with self.subTest(dtype=dtype, reverse=reverse):
                    s = scan.Stream(2, 16*chunk, 3, dtype, chunk, reverse, both=dtype != "i8")
                    check_stream(self, s, n)

    def test_continuation(self):
        s = scan.Stream(1, 8, 2)
        a = s.initial(23)
        x, h, _ = workload(s, 8)
        request = a.prepare(0, x, h)
        b = request.simulate().cursor
        c = b.prepare(8, x, h).simulate().cursor
        self.assertNotEqual(c.chain, b.chain)
        self.assertEqual(s.restore(b.checkpoint(), expected_sha256=b.digest()), b)
        with self.assertRaises(InvalidIR):
            s.restore(b.checkpoint(), expected_sha256=c.digest())
        data = b.checkpoint()[:-1]
        with self.assertRaises(InvalidIR):
            s.restore(data, expected_sha256=hashlib.sha256(data).hexdigest())
        with self.assertRaises(InvalidIR):
            replace(s, reverse=True).restore(c.checkpoint(), expected_sha256=c.digest())
        with self.assertRaises(InvalidIR):
            replace(c, consumed=15)
        wrong = replace(a, chain=c.chain)
        with self.assertRaises(InvalidIR):
            s.restore(wrong.checkpoint(), expected_sha256=wrong.digest())

    def test_padding_and_admission(self):
        s = scan.Stream(3, 16, 2, "i8", 2, both=True)
        self.assertEqual(s.io_bytes, (1+2+2*8)*3*16+3*2*4)
        with self.assertRaises(CapacityError):
            replace(s, max_io_bytes=s.io_bytes-1)
        with self.assertRaises(InvalidIR):
            replace(s, width=24)
        with self.assertRaises(InvalidIR):
            s.initial(0)
        with self.assertRaises(InvalidIR):
            s.initial(2, Tensor.splat(s.values, 1))
        x, h, _ = workload(s, 7)
        cursor = s.initial(7)
        with self.assertRaises(InvalidIR):
            cursor.prepare(2, x, h)
        with self.assertRaises(InvalidIR):
            cursor.prepare(0, x, x)
        request = cursor.prepare(0, x, h)
        with self.assertRaises(InvalidIR):
            replace(request, heads=Tensor.splat(s.heads, True))
        with self.assertRaises(InvalidIR):
            request.simulate(limits=reference.Limits(max_work=10))
        with self.assertRaises(InvalidIR):
            request.execute(None, None)
        with self.assertRaises(InvalidIR):
            s.check_module(request)
        self.assertFalse(cursor.finished)

    def test_integer_overflow(self):
        s = scan.Stream(1, 8, 1, "i32", both=True)
        start = Tensor.splat(s.carry, 2**31-4)
        cursor = s.initial(8, start)
        x = Tensor.splat(s.values, 1)
        head = Tensor.splat(s.heads, False)
        with self.assertRaises(scan.Overflow):
            cursor.prepare(0, x, head).simulate()
        ok = cursor.prepare(0, x, Tensor.splat(s.heads, True)).simulate()
        self.assertTrue(ok.cursor.finished)
        self.assertEqual(ok.cursor.carry, Tensor.splat(s.carry, 1))


if __name__ == "__main__":
    unittest.main()
