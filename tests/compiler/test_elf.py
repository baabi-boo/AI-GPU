# SPDX-License-Identifier: Apache-2.0
"""Offline ELF and library boundaries, independent of the Vortex cross toolchain."""

from contextlib import redirect_stderr
from dataclasses import replace
import hashlib
from io import StringIO
import json
import struct
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest

from aigpu_cc import Builder, Tensor, elf
from aigpu_cc.elf import archive, cli, encoding
from aigpu_cc.ir import InvalidIR
from aigpu_cc.rv64.elf import Contents, Entry, Segment, STARTUP, inspect_image, resolve


def example():
    # Export stages in a different order than both address and launch order.
    words = struct.pack("<IIII", 0x8067, 0x8067, 0x13, 0x8067)
    payload = words+bytes(48)+b"hello"+bytes(10)+b"abcd"
    funcs = []
    for index, size in ((2, 8), (1, 4)):
        body = words[4*index:4*index+size]
        funcs.append(Entry(f"aigpu_stage_{index}", STARTUP+4*index, size,
                           hashlib.sha256(body).hexdigest()))
    segments = (Segment(128, STARTUP, 16, 16, 5),
                Segment(256, STARTUP+64, 5, 5, 4),
                Segment(640, STARTUP+79, 4, 17, 6))
    return Contents(STARTUP+96, segments, payload, tuple(funcs))


FUNCTIONS = ("aigpu_stage_1", "aigpu_stage_2")
FIELDS = {".aigpu.alpha": b"abc", ".aigpu.bravo": b"xyz"}


def put(data, pos, fmt, *fields):
    buf = bytearray(data)
    struct.pack_into("<"+fmt, buf, pos, *fields)
    return bytes(buf)


class Codec(unittest.TestCase):
    def setUp(self):
        self.image = example()
        self.raw = encoding.emit(self.image, b"{}", FIELDS)
        self.directory = elf.Directory(self.raw)
        self.headers, = struct.unpack_from("<Q", self.raw, 40)

    def test_interop_layout(self):
        table = self.directory
        self.assertEqual(self.raw[:7], b"\x7fELF\2\1\1")
        self.assertEqual(struct.unpack_from("<HH", self.raw, 16), (2, 243))
        self.assertEqual(struct.unpack_from("<Q", self.raw, 24), (STARTUP,))
        self.assertEqual(struct.unpack_from("<H", self.raw, 56), (3,))
        for i, reference in enumerate(self.image.segments):
            kind, flags, pos, addr, phys, size, memory, align = struct.unpack_from(
                "<IIQQQQQQ", self.raw, 64+56*i)
            self.assertEqual((kind, flags, addr, phys), (1, reference.flags, reference.address, reference.address))
            self.assertEqual((size, memory, align), (reference.file_bytes, reference.memory_bytes, 64))
            self.assertEqual(pos % 64, addr % 64)
            self.assertEqual(self.raw[pos:pos+size], self.image.payload[addr-STARTUP:addr-STARTUP+size])
        for name, value in ((".text", self.image.payload[:16]), (".rodata", b"hello"),
                            (".data", b"abcd"), *FIELDS.items()):
            self.assertEqual(table.read(name), value)
        bss = table.regions[".bss.2"]
        self.assertEqual((bss.address, bss.file_bytes, bss.size), (STARTUP+83, 0, 13))
        self.assertTrue(bss.loadable)
        self.assertFalse(bss.executable)
        self.assertEqual(table.metadata(encoding.NOTE), b"{}")
        with self.assertRaises(TypeError):
            table.regions[".text"] = bss
        with self.assertRaises(InvalidIR):
            table.read(".bss.2")
        with self.assertRaises(InvalidIR):
            table.read(".text", limit=15)
        with self.assertRaises(InvalidIR):
            table.metadata(".text")

    def test_symbol_order_and_loader(self):
        image = resolve(self.raw, FUNCTIONS)
        self.assertEqual(image.payload, self.image.payload)
        self.assertEqual(image.exports, self.image.exports)
        self.assertEqual(image.end, self.image.end)
        names = b"aigpu_stage_2aigpu_stage_1"
        body = struct.pack("<QQ", STARTUP, STARTUP+96)+image.payload
        entries = [(0, 13, 0, STARTUP+8), (13, 13, 0, STARTUP+4)]
        footer = b"\x02\0\0\0VXSYMTAB"
        expected = body+names+b"".join(struct.pack("<IHHQ", *line) for line in entries)+footer
        self.assertEqual(image.flatten(), expected)
        checked = inspect_image(self.raw, expected, FUNCTIONS)
        self.assertEqual(checked.entry_points, (STARTUP+4, STARTUP+8))
        padded = checked.loader_bytes(expected)
        count = (-(len(body)+len(names))) % 8
        self.assertEqual(padded[:len(body)], body)
        self.assertEqual(padded[len(body):len(body)+count], bytes(count))
        self.assertEqual(padded[len(body)+count:-44], names)
        self.assertEqual(padded[-44:-12], b"".join(
            struct.pack("<IHHQ", i+count, n, zero, pc) for i, n, zero, pc in entries))
        self.assertEqual(padded[-12:], footer)
        for i in (8, 17, len(body), len(body)+len(names), len(expected)-1):
            with self.assertRaises(InvalidIR):
                inspect_image(self.raw, put(expected, i, "B", expected[i]^1), FUNCTIONS)
        with self.assertRaises(InvalidIR):
            resolve(self.raw, FUNCTIONS[:1])
        with self.assertRaises(InvalidIR):
            resolve(self.raw, FUNCTIONS[::-1])

    def test_note_boundaries(self):
        for n in range(1, 21):
            text = bytes(range(n))
            packet = encoding.note(text)
            self.assertEqual(encoding.read_note(packet), text)
            self.assertEqual(len(packet) % 4, 0)
            self.assertEqual(struct.unpack_from("<III", packet), (6, n, 0xa1000001))
            self.assertEqual(packet[12:20], b"AIGPU\0\0\0")
            for pos in (0, 8, 12, 19):
                with self.assertRaises(InvalidIR):
                    encoding.read_note(put(packet, pos, "B", packet[pos]^1))
            with self.assertRaises(InvalidIR):
                encoding.read_note(packet[:-1])
            with self.assertRaises(InvalidIR):
                encoding.read_note(packet+b"\0")
        with self.assertRaises(InvalidIR):
            encoding.note(b"")

    def test_invalid_extents(self):
        first = self.headers+64
        key, = struct.unpack_from("<I", self.raw, first)
        row = self.headers+64*self.directory.regions[".aigpu.bravo"].index
        previous = self.directory.regions[".aigpu.alpha"]
        for pos, fmt, value in ((0, "B", 0), (16, "H", 3), (48, "I", 2), (56, "H", 0),
                                (60, "H", 65535), (62, "H", 0), (self.headers, "I", 1),
                                (first, "I", 0), (first+4, "I", 44), (row, "I", key),
                                (row+24, "Q", previous.offset), (row+32, "Q", len(self.raw)),
                                (row+48, "Q", 3)):
            with self.subTest(pos=pos), self.assertRaises(InvalidIR):
                elf.Directory(put(self.raw, pos, fmt, value))
        for data in (b"", self.raw[:64], self.raw[:-8], self.raw+b"extra"):
            with self.assertRaises(InvalidIR):
                elf.Directory(data)

    def test_invalid_symbols(self):
        table = self.directory.regions[".symtab"]
        # Null, startup, CTA, two end symbols, then function and launch alias.
        pos = table.offset + 6*24
        readonly = self.directory.regions[".rodata"].index
        for delta, fmt, val in ((4, "B", 0), (6, "H", readonly), (8, "Q", STARTUP+4), (16, "Q", 4)):
            with self.assertRaises(InvalidIR):
                resolve(put(self.raw, pos+delta, fmt, val), FUNCTIONS)
        first, second = self.image.exports
        wrong = replace(self.image, exports=(replace(first, pc=STARTUP+64), second))
        with self.assertRaises(InvalidIR):
            encoding.emit(wrong, b"{}", {})
        for fields in ({"malformed": b""}, {".aigpu.a": 9}, {f".aigpu.{i}": b"a" for i in range(33)}):
            with self.assertRaises(InvalidIR):
                encoding.emit(self.image, b"{}", fields)
        with self.assertRaisesRegex(InvalidIR, "compiler note"):
            elf.Program(self.raw)


class Archive(unittest.TestCase):
    def test_members(self):
        files = [("one", b"\1\2\3"), ("two", b"\xff\xff")]
        raw = b"".join(archive._emit(files))
        self.assertEqual(raw[:8], b"!<arch>\n")
        self.assertEqual(raw[8:24], b"one/            ")
        self.assertEqual(raw[48:68], b"100644  3         \x60\n")
        self.assertEqual(raw[68:72], b"\1\2\3\n")
        self.assertEqual(archive._archive_hash(files), hashlib.sha256(raw).hexdigest())
        cursor = archive._Cursor(raw)
        self.assertEqual(cursor.get("one", 3), files[0][1])
        with self.assertRaises(InvalidIR):
            cursor.finish()
        self.assertEqual(cursor.get("two", 2), files[1][1])
        cursor.finish()
        with self.assertRaises(InvalidIR):
            cursor.get("three", 1)
        for pos in (0, 8, 24, 37, 56, 65, 66, 67, 71):
            with self.assertRaises(InvalidIR):
                archive._Cursor(put(raw, pos, "B", 120)).get("one", 3)
        with self.assertRaises(InvalidIR):
            archive._Cursor(raw).get("one", 2)
        with self.assertRaises(InvalidIR):
            archive._Cursor(raw[:70]).get("one", 3)

    def test_index(self):
        digest = "a"*64
        entry = elf.Entry("fast", "k000.elf", 16, digest, digest, digest)
        doc = {"format": archive.FORMAT, "identity_sha256": digest}

        def encode(items):
            return json.dumps({**doc, "entries": [i.describe() for i in items]}).encode()

        self.assertEqual(archive._entries(encode([entry])), (entry,))
        for entries in ([], [entry, entry], [replace(entry, alias=".bad")],
                        [replace(entry, member="wrong")], [replace(entry, bytes=True)],
                        [replace(entry, module_sha256="1")]):
            with self.assertRaises(InvalidIR):
                archive._entries(encode(entries))
        for payload in (b"{}", b"1", b"broken"):
            with self.assertRaises(InvalidIR):
                elf.Library.decode(b"".join(archive._emit([("aigpu.idx", payload)])))
        with self.assertRaises(InvalidIR):
            elf.Library({})
        with self.assertRaises(InvalidIR):
            elf.Library.from_files({})


class Dispatch(unittest.TestCase):
    def setUp(self):
        b = Builder()
        q = b.input("query", (2, 3), layout="column")
        self.graph = b.finish(b.op("neg", q, name="answer"))
        self.inputs = {"query": Tensor.splat(b.type(q), 1.)}

    def test_signature_and_case_identity(self):
        sig = elf.Signature.of(self.graph)
        sig.check(self.inputs)
        self.assertEqual(sig.input_bytes, 24)
        self.assertEqual(sig.output_bytes, 24)
        self.assertEqual(sig.describe()["inputs"]["query"]["layout"], "column")
        feed = dict(self.inputs)
        entry = elf.Case("default", feed, 2)
        feed.clear()
        self.assertEqual(entry.nbytes, sig.input_bytes)
        self.assertEqual(entry.digest(), elf.Case("other", self.inputs).digest())
        with self.assertRaises(TypeError):
            entry.inputs["x"] = self.inputs["query"]
        for data in ({"wrong": self.inputs["query"]}, {}, {"query": 7}, [1]):
            with self.assertRaises(InvalidIR):
                sig.check(data)
        with self.assertRaises(InvalidIR):
            elf.Signature(sig.inputs*2, sig.outputs)
        with self.assertRaises(InvalidIR):
            elf.Signature((), ())
        with self.assertRaises(InvalidIR):
            elf.Case("name", self.inputs, weight=True)
        with self.assertRaises(InvalidIR):
            elf.Case("name", {"query": None})

    def test_constraints(self):
        size = elf.Footprint(900, 600, 640, 128, 256, 64, 32, 16, 2, 2, 4, 12, 0, 0, 8, 300)
        hard = elf.Constraints()
        self.assertEqual(size.buffer_bytes, 320)
        self.assertEqual(size.describe()["upload_bytes"], 960)
        for field in hard.describe():
            n = getattr(size, field)
            replace(hard, **{field: n}).check(size)
            fail = replace(hard, **{field: n-1})
            self.assertTrue(fail.violations(size)[0].startswith(field))
            with self.assertRaises(InvalidIR):
                fail.check(size)
        for key in ("work", "arena_bytes", "launches", "block_threads"):
            with self.assertRaises(InvalidIR):
                replace(size, **{key: 0})

    def test_requests(self):
        settings = ["alpha", "beta"]
        req = elf.Request.for_graph(self.graph, aliases=settings, priorities=["work", "local_bytes"])
        settings.clear()
        self.assertEqual(req.describe()["allowed_aliases"], ("alpha", "beta"))
        for params in ({"priorities": ["work", "work"]}, {"priorities": []},
                       {"priorities": ["unknown"]}, {"aliases": []}, {"aliases": ["a", "a"]},
                       {"graph_sha256": "ABC"}, {"constraints": 3}):
            with self.assertRaises(InvalidIR):
                replace(req, **params)
        for key in ("invocations", "work", "input_bytes", "evidence_bytes"):
            with self.assertRaises(InvalidIR):
                replace(elf.Budget(), **{key: 0})

    def test_cli_rejects_invalid_arguments(self):
        with TemporaryDirectory() as temp, redirect_stderr(StringIO()):
            path = str(Path(temp)/"output")
            self.assertEqual(cli.main(["pack", "--program", "a", "b", "--program", "a", "d",
                                       "-o", path]), 1)
            self.assertEqual(cli.main(["inspect", path, "--timeout", "0"]), 1)
            with self.assertRaises(SystemExit):
                cli.main(["select", path, "--like", "alpha", "--like", "beta"])
            with self.assertRaises(SystemExit):
                cli.main(["image", path, "--section", "name", "--format", "vxbin", "-o", path])
            self.assertFalse(Path(path).exists())
        for pairs in ([("bad", "1")], [("launches", "2"), ("launches", "3")], [("work", "-1")]):
            with self.assertRaises(InvalidIR):
                cli._settings(elf.Constraints, pairs)


if __name__ == "__main__":
    unittest.main()
