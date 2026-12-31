# SPDX-License-Identifier: Apache-2.0
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.aigpu_dbg import DebugError, Sanitizer, Trace, inspect_trace
from tools.aigpu_dbg.address_space import AddressSpace, Allocation
from tools.aigpu_dbg.cli import main
from tools.aigpu_dbg.races import Actor, Clocks, Detector
from tools.aigpu_dbg.sanitize import events, read_record
from test_trace import SAMPLE


class MemoryTests(unittest.TestCase):
    def test_lifetime(self):
        space = AddressSpace()
        area = Allocation("x", 16, 1024)
        first = space.add(area)
        self.assertEqual(list(space.gaps(0, 1050)), [(0, 16), (1040, 1050)])
        self.assertFalse(space.check(524, 8, write=True, initialize=True))
        self.assertFalse(space.check(524, 8, read=True))
        self.assertEqual(space.check(524, 12, read=True)[0].address, 532)
        self.assertEqual(space.initialized.blocks, 2)
        space.release("x")
        self.assertEqual(space.initialized.blocks, 0)
        self.assertEqual(space.check(530, 2, read=True)[0].reason, "use-after-free")
        self.assertGreater(space.add(area), first)
        self.assertEqual(space.check(524, 8, read=True)[0].reason, "uninitialized")

    def test_retired_overlap(self):
        space = AddressSpace()
        last = {}
        for name, offset, size in (("old", 0, 32), ("new", 8, 4), ("smaller", 0, 3),
                                   ("cross", 6, 10), ("tail", 20, 18), ("cover", 0, 38)):
            space.add(Allocation(name, 0x1000 + offset, size))
            self.assertFalse(space.check(0x1000 + offset, size, write=True))
            space.release(name)
            for i in range(size):
                last[offset + i] = (name, i)
            for i, expected in last.items():
                fault, = space.check(0x1000 + i, 1, read=True)
                self.assertEqual(fault.reason, "use-after-free")
                self.assertEqual((fault.allocation, fault.offset), expected)
            self.assertEqual(space.check(0x1000 + len(last), 1, read=True)[0].reason, "unmapped")

    def test_bounds(self):
        space = AddressSpace([Allocation("a", 100, 8, "r", initialized=True),
                              Allocation("b", 108, 8, "w")])
        self.assertEqual(space.check(106, 4, read=True)[0].reason, "out-of-bounds")
        self.assertEqual(space.check(108, 4, write=True, allocation="a")[0].offset, 8)
        self.assertEqual(space.check(100, 4, write=True)[0].reason, "write-forbidden")
        self.assertEqual(space.check(110, 2, read=True)[0].reason, "read-forbidden")
        self.assertEqual(space.check(101, 4, read=True, alignment=4)[0].reason, "misaligned")
        self.assertEqual(space.check(99, 1, read=True)[0].reason, "unmapped")
        self.assertEqual(space.check((1 << 64)-1, 2, read=True)[0].reason, "address-overflow")
        for base in (97, 100, 106, 109):
            with self.assertRaises(DebugError):
                space.add(Allocation("overlap", base, 5))

    def test_domains(self):
        a = Allocation("a", 0, 32, space="local", owner="0/0")
        b = Allocation("b", 0, 32, space="local", owner="0/1")
        space = AddressSpace([a, b])
        self.assertEqual(space.resolve(0, space="local", owner="0/1").name, "b")
        self.assertEqual(space.check(1, 1, write=True, allocation="a")[0].reason, "wrong-owner")

    def test_native_bounds(self):
        trace = Trace.parse(SAMPLE)
        result = inspect_trace(trace, [Allocation("input", 4096, 10)])
        self.assertEqual(result.coverage["read_bytes"], 8)
        self.assertEqual(result.findings[0].details["address"], 4104)
        self.assertEqual(result.counts["out-of-bounds"], 1)
        self.assertEqual(inspect_trace(trace, [Allocation("input", 4096, 12)]).total, 0)


class RaceTests(unittest.TestCase):
    def setUp(self):
        self.a, self.b, self.c = [Actor(0, 0, lane) for lane in range(3)]
        self.engine = Detector()

    def access(self, who, address=256, size=4, *, write=True, atomic=False):
        return self.engine.access(who, address, size, read=not write, write=write, atomic=atomic)

    def test_conflict(self):
        self.assertFalse(self.access(self.a))
        self.assertFalse(self.access(self.b, 260))
        race, = self.access(self.c, 254, write=False)
        self.assertEqual((race.address, race.size), (256, 2))
        self.assertEqual(race.category, "read-write")
        self.assertEqual(race.earlier.actor, self.a)
        self.assertEqual(self.access(self.b, 256)[0].category, "write-write")

    def test_transitive_signal(self):
        self.access(self.a)
        self.engine.clocks.signal(self.a, "a")
        self.engine.clocks.wait(self.b, "a")
        self.engine.clocks.signal(self.b, "b")
        self.engine.clocks.wait(self.c, "b")
        self.assertFalse(self.access(self.c))
        self.engine.clocks.retire("b")
        with self.assertRaises(DebugError):
            self.engine.clocks.wait(self.a, "b")

    def test_unordered_third(self):
        self.access(self.a)
        self.engine.clocks.barrier([self.a, self.b])
        self.assertFalse(self.access(self.b, write=False))
        race, = self.access(self.c, write=False)
        self.assertEqual(race.earlier.actor, self.a)

    def test_atomic(self):
        self.access(self.a, atomic=True)
        self.assertFalse(self.access(self.b, atomic=True))
        self.assertEqual({r.category for r in self.access(self.c)}, {"mixed-atomic"})
        self.engine.discard("global")
        self.assertEqual((self.engine.samples, self.engine.bytes), (0, 0))

    def test_limits(self):
        clocks = Clocks(max_components=2)
        with self.assertRaises(DebugError):
            clocks.barrier([self.a, self.b])
        self.engine = Detector(byte_budget=2)
        with self.assertRaises(DebugError):
            self.access(self.a)


class EventTests(unittest.TestCase):
    def events(self):
        return [
            dict(event="alloc", name="x", base="0x1000", size=16),
            dict(event="write", actor="0/0/1", address=4096, size=8, pc=8),
            dict(event="read", actor="0/0/0", address=4100, size=4),
            dict(event="signal", actor="0/0/1", token="copy"),
            dict(event="wait", actor="0/0/0", token="copy"),
            dict(event="retire", token="copy"),
            dict(event="read", actor="0/0/0", address=4100, size=4),
            dict(event="barrier", actors=["0/0/0", "0/0/1"]),
            dict(event="update", actor="0/0/0", address=4096, size=4, atomic=True),
            dict(event="value", actor="0/0/0", dtype="f32", bits="0x7fc00001"),
            dict(event="value", dtype="f16", bits="0xfc00"),
            dict(event="value", dtype="bf16", bits="0x0001"),
            dict(event="free", name="x"),
            dict(event="free", name="x"),
            dict(event="read", actor="0/0/0", address=4096, size=4),
        ]

    def test_stream(self):
        report = Sanitizer(limit=2, subnormals=True).run(enumerate(self.events(), 1))
        self.assertEqual(report.counts, {"possible-race": 1, "nan": 1, "infinity": 1,
                                         "subnormal": 1, "invalid-free": 1, "use-after-free": 1})
        self.assertEqual(report.as_record()["omitted"], 4)
        self.assertEqual(report.coverage["synchronization"], 4)

    def test_cli(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"events.jsonl"
            path.write_text("\n".join(map(json.dumps, self.events())))
            self.assertEqual(len(list(events(path))), 15)
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(main(["sanitize", str(path)]), 1)
            self.assertEqual(json.loads(output.getvalue())["total"], 5)
            path.write_text(SAMPLE)
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(main(["sanitize", str(path), "--format", "simx"]), 0)
            self.assertEqual(json.loads(output.getvalue())["coverage"]["accesses"], 2)

    def test_rejections(self):
        for raw in ('{"a":1,"a":2}', '{"x":NaN}', 'null', '[1]', '{'):
            with self.assertRaises(DebugError):
                read_record(raw)
        for bad in ({"event": "unknown"}, {"event": "read"}, {"event": "wait", "actor":"0/0/0", "token":"x"},
                    {"event":"barrier","actors":[]}, {"event":"read","actor":"0/0/1","address":True,"size":4}):
            with self.subTest(bad=bad), self.assertRaises(DebugError):
                Sanitizer().consume(bad, 1)
        report = Sanitizer(races=False).run([(1,self.events()[0])], leaks=True)
        self.assertEqual(report.counts["live-allocation"], 1)
