# SPDX-License-Identifier: Apache-2.0
from dataclasses import replace
from pathlib import Path
import random
from tempfile import TemporaryDirectory
import unittest
import zlib

from cold_fixture import fixture
from sw.tools.dxa_int8_gemm.dxa_gemm.tiles import gzip_member
from tools.aigpu_prof import ProfileError
from tools.aigpu_prof.__main__ import main
from tools.aigpu_prof.deflate import inspect
from tools.aigpu_prof.dxa_stream import Exchange, Stream, TileData, capture
from tools.aigpu_prof.records import read_json


class Deflate(unittest.TestCase):
    def test_all_encoders(self):
        rng = random.Random(247)
        seen = set()
        for length in range(129):
            raw = rng.randbytes(length).ljust(128, b"\x00")
            for encoding in ("stored", "fixed", "tail"):
                member = gzip_member(raw, encoding)
                inspected = inspect(member)
                self.assertEqual(inspected.image, raw)
                self.assertEqual(zlib.decompress(member, wbits=31), raw)
                self.assertEqual(inspected.copy_bits + inspected.literal_bits + inspected.framing_bits,
                                 len(member) * 8)
                seen.add(inspected.layout)
                for block in inspected.blocks:
                    self.assertEqual(block.end_byte - block.start_byte,
                                     block.literal_bytes + sum(ref.length for ref in block.copies))
                    for ref in block.copies:
                        self.assertGreaterEqual(ref.output, ref.distance)
                        for address in range(ref.output, ref.output + ref.length):
                            self.assertEqual(raw[address], raw[address - ref.distance])
        self.assertEqual(seen, {("stored",), ("stored", "fixed"), ("fixed",)})

    def test_periodic_strings(self):
        rng = random.Random(2)
        for length in range(1, 65):
            block = rng.randbytes(length)
            data = (block * 128)[:128]
            result = inspect(gzip_member(data, "fixed"))
            self.assertEqual(result.image, data)
            self.assertTrue(result.references)
            if length < 32:
                self.assertGreater(max(c.overlap for c in result.references), 0)

    def test_invalid_wrapper_or_truncated_copy(self):
        data = gzip_member(bytes(128), "fixed")
        for index in (0, 10, 11, -8, -1):
            changed = bytearray(data)
            changed[index] ^= 1
            with self.subTest(index=index), self.assertRaises(ProfileError):
                inspect(bytes(changed))
        for end in range(10, len(data) - 8):
            with self.subTest(end=end), self.assertRaises(ProfileError):
                inspect(data[:end] + data[-8:])
        for prefix in (b"\x05", b"\x07", b"\x01\x80\x00\x00\x00"):
            with self.assertRaises(ProfileError):
                inspect(data[:10] + prefix + data[11:])
        with self.assertRaises(ProfileError):
            inspect(data[:-8] + b"\x00" + data[-8:])


class StreamInspection(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)

    def test_complete(self):
        fixture(self.path, m=4, k=16, n=8)
        folder = self.path / "traces" / "pair-0001"
        raw = Stream.load(folder)
        report = capture(Exchange.parse(raw, "host"))
        self.assertEqual(report.kind, "dxa-stream")
        self.assertEqual(report.outcome, "complete")
        self.assertEqual(report.index()["first.checked_cells"].value, 16)
        self.assertEqual(report.index()["second.checked_cells"].value, 16)
        self.assertEqual(report.index()["first.literal_bits"].value, 1024)
        self.assertEqual(report.index()["first.framing_bits"].value, 184)
        self.assertNotIn("committed_ops", report.index())
        out = self.path / "stream.json"
        self.assertEqual(main(["dxa-stream", str(folder), "--instrumentation", "host",
                               "--format", "json", "-o", str(out)]), 0)
        self.assertEqual(read_json(out)["source_sha256"], report.source_sha256)
        with self.assertRaises(ProfileError):
            Exchange.parse(raw, "windows")

    def test_no_frame_when_failed(self):
        fixture(self.path, fail=1)
        raw = Stream.load(self.path / "traces" / "pair-0001")
        report = capture(Exchange.parse(raw, "host"))
        self.assertEqual(report.outcome, "device_failure")
        self.assertEqual(report.index()["first.checked_cells"].value, 0)
        self.assertEqual(report.index()["second.checked_cells"].value, 16)
        with self.assertRaises(ProfileError):
            Exchange.parse(replace(raw, stdout=b"\x00"), "host")

    def test_wrong_frame_and_wrong_receipts(self):
        fixture(self.path)
        raw = Stream.load(self.path / "traces" / "pair-0001")
        changed = bytearray(raw.stdout)
        changed[44] ^= 1
        with self.assertRaisesRegex(ProfileError, r"slot 1 cell \[0,0\]"):
            Exchange.parse(replace(raw, stdout=bytes(changed)), "host")
        with self.assertRaisesRegex(ProfileError, "SECOND_READBACK"):
            Exchange.parse(replace(raw, stderr=raw.stderr.replace(b"tag=64 ", b"tag=67 ")), "host")
        with self.assertRaises(ProfileError):
            Exchange.parse(replace(raw, stdout=b""), "host")

    def test_exact_signed_data_and_cancellation(self):
        tile = bytearray(128)
        tile[0] = 128
        tile[1] = 127
        tile[32] = 127
        tile[33] = 128
        tile[64] = 128
        tile[96] = 128
        product = TileData.decode(bytes(tile)).products[0]
        self.assertEqual(product.result, -16128)
        self.assertEqual(product.cancelled, 32768)
        self.assertEqual(product.terms[:2], (-16256, -16256))
        self.assertEqual(product.terms[8], 16384)


if __name__ == "__main__":
    unittest.main()
