# SPDX-License-Identifier: Apache-2.0
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import json
import random
import struct
from tempfile import TemporaryDirectory
import unittest
import zlib

from tools.aigpu_dbg import DebugError, Image
from tools.aigpu_dbg.binary import Cursor, inflate
from tools.aigpu_dbg.cli import main
from tools.aigpu_dbg.intervals import Interval, Index, Ranges
from tools.aigpu_dbg.symbols import SourceMap
from tools.aigpu_dbg.tmem import Allocations, Physical, Region, Snapshot, Word, locate, parity, port_pressure


class BinaryTests(unittest.TestCase):
    def test_leb(self):
        self.assertEqual(Cursor(bytes.fromhex("e58e26")).uleb(), 624485)
        self.assertEqual(Cursor(bytes.fromhex("9bf159")).sleb(), -624485)
        self.assertEqual(Cursor(b"\xff"*9+b"\x01").uleb(), (1 << 64)-1)
        for method in ("uleb", "sleb"):
            for data in (b"", b"\x80", b"\x80"*10, b"\xff"*9+b"\x02"):
                with self.assertRaises(DebugError):
                    getattr(Cursor(data), method)()

    def test_bounds(self):
        r = Cursor(b"abc\0def\0")
        self.assertEqual(r.string_at(4), "def")
        self.assertEqual(r.pos, 0)
        self.assertEqual(r.child(4).string(), "abc")
        self.assertEqual(r.string(), "def")
        with self.assertRaises(DebugError):
            r.u8()
        with self.assertRaises(DebugError):
            Cursor(b"AB").string()
        with self.assertRaises(DebugError):
            Cursor(b"\xf2\xff\xff\xff").initial_length()
        self.assertEqual(Cursor(b"\xff"*4 + (99).to_bytes(8,"little")).initial_length(), (99, 8))

    def test_compression(self):
        data = zlib.compress(b"01234567")
        self.assertEqual(inflate(data, 8, 16), b"01234567")
        for blob, size in ((data, 7), (data, 9), (data, 17), (data + data, 8), (data[:-1], 8)):
            with self.assertRaises(DebugError):
                inflate(blob, size, 16)

    def test_minimal(self):
        ident = b"\x7fELF\x01\x01\x01" + bytes(9)
        header = struct.pack("<HHIIIIIHHHHHH", 2, 243, 1, 0x1000, 52, 0, 0, 52, 32, 1, 0, 0, 0)
        load = struct.pack("<IIIIIIII", 1, 84, 0x1000, 0, 4, 8, 5, 4)
        elf = ident + header + load + bytes.fromhex("13000000")
        image = Image(elf)
        self.assertEqual(image.read(0x1000, 8), b"\x13"+bytes(7))
        self.assertEqual(image.segments[0].permissions, "r-x")
        self.assertEqual(image.symbols, ())
        with self.assertRaises(DebugError):
            image.read(0x1000, 4, permissions=2)
        for damaged in (elf[1:], elf[:-1], bytes(64), elf[:18]+bytes(2)+elf[20:], elf[:5]+b"\2"+elf[6:]):
            with self.assertRaises(DebugError):
                Image(damaged)

    def test_ranges(self):
        r = Ranges([(2, 5), (5, 6), (10, 12), (1, 4), (16, 18)])
        self.assertTrue(r.contains(1, 5))
        self.assertFalse(r.contains(4, 3))
        self.assertEqual(list(r.holes(3, 20)), [(6, 10), (12, 16), (18, 20)])
        rng = random.Random(92)
        spans = [Interval(i, i+rng.randint(1, 200), i) for i in range(300)]
        index = Index(spans)
        for _ in range(250):
            start = rng.randrange(500)
            stop = start + rng.randrange(1, 60)
            self.assertEqual(set(index.at(start)), {s for s in spans if s.contains(start)})
            self.assertEqual(set(index.overlapping(start,stop)),
                             {s for s in spans if s.start < stop and s.stop > start})

    def test_explicit_sources(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "file.c").write_text("int main(void) {}")
            mapping = SourceMap([("/build", root)])
            self.assertEqual(mapping.translate("/build/file.c"), root / "file.c")
            with self.assertRaises(DebugError):
                mapping.translate("/build/../other/file.c")
            with self.assertRaises(DebugError):
                mapping.translate("/other/file.c")


class TensorMemoryTests(unittest.TestCase):
    def test_swizzle(self):
        for mode, mask in ((0,0),(32,7),(64,15),(128,31)):
            for row in (0, 3, 13, 16, 31, 65, 127):
                for col in range(512):
                    p = locate(row,col,mode)
                    self.assertEqual(p.logical(mode), (row,col))
                    self.assertEqual(p.bank, (row & mask) ^ (col % 32))
                    self.assertEqual(p.half, (col // 32) % 2)
                    self.assertEqual(p.word, 8*row + col//64)
        self.assertEqual(locate(127,511).offset, 262140)

    def test_allocation(self):
        region = Region(2,64,64,32,128,True)
        table = Allocations([region])
        self.assertEqual(table.mask, 0b111100)
        self.assertIs(table.owner(0,191),region)
        self.assertIsNone(table.owner(32,70))
        self.assertEqual(region.physical(7,3,buffer=1),locate(7,131,128))
        with self.assertRaises(DebugError):
            table.add(Region(3,160,32,128))
        self.assertEqual(len(list(table.candidates(32,32))),12)
        table.release(2)
        self.assertEqual(len(list(table.candidates(64,128,double_buffer=True))),13)
        for values in [(0,31,32,32), (0,0,36,64), (16,0,32,64), (0,480,64,64), (0,0,32,1)]:
            with self.assertRaises(DebugError):
                Region(*values)

    def test_ecc(self):
        original = 0x123456789abcdef0
        self.assertEqual(parity(0), 0)
        self.assertEqual(parity(1), 7)
        code = original | (parity(original) << 64)
        for i in range(72):
            changed = code ^ (1 << i)
            word = Word(changed & ((1 << 64)-1), changed >> 64)
            self.assertEqual(word.error_bit,i)
            self.assertEqual(word.corrected,original)
            for j in range(i):
                changed_twice = changed ^ (1 << j)
                raw = Word(changed_twice & ((1 << 64)-1), changed_twice >> 64)
                self.assertEqual(raw.status,"uncorrectable")
                self.assertIsNone(raw.corrected)

    def test_missing_and_partial(self):
        tile = Snapshot()
        self.assertIsNone(tile.cell(0,0).value)
        tile.record(0,0,0xaabbccdd,byte_enable=3,cycle=120)
        self.assertIsNone(tile.cell(0,0).value)
        tile.record(0,0,0x11223344,byte_enable=12,cycle=121)
        self.assertEqual(tile.cell(0,0).value,0x1122ccdd)
        self.assertIsNone(tile.cell(0,32).value)
        with self.assertRaises(DebugError):
            tile.record(0,0,0,cycle=119)
        with self.assertRaises(DebugError):
            tile.to_bytes("banks")

    def test_dump(self):
        raw = random.Random(3).randbytes(262144)
        tile = Snapshot.from_bytes(raw,layout="logical",swizzle=128)
        banks = tile.to_bytes("banks")
        restored = Snapshot.from_bytes(banks,swizzle=128)
        self.assertEqual(restored.to_bytes("logical"),raw)
        checked = bytearray(restored.to_bytes("ecc"))
        checked[0] ^= 16
        decoded = Snapshot.from_bytes(checked,layout="ecc",swizzle=128)
        self.assertEqual(decoded.to_bytes("banks"),banks)
        self.assertEqual(next(decoded.faults())["bit"], 4)
        checked[0] ^= 1
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "ecc"
            path.write_bytes(checked)
            with redirect_stdout(StringIO()) as stream:
                self.assertEqual(main(["tmem",str(path),"--layout","ecc"]),1)
            output = json.loads(stream.getvalue())
            self.assertIsNone(output["cells"][0][0]["value"])
            self.assertEqual(output["status"]["uncorrectable"],1)

    def test_pressure(self):
        requests = [(0,0,False), (0,32,False), (1,0,False), (2,0,False), (2,0,True)]
        entry, = port_pressure(requests)
        self.assertEqual((entry["read_words"],entry["passes"]),(3,2))
        self.assertEqual(len(list(port_pressure(requests,swizzle=32))),3)
