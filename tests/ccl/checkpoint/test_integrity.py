# SPDX-License-Identifier: Apache-2.0

from dataclasses import replace
import os
import struct
from unittest.mock import patch
import zlib

import numpy as np

import aigpu_ccl.checkpoint as v
import aigpu_ccl.managed as m
from aigpu_ccl.checkpoint import catalog, frames, manifest
from vault_case import Local


class Integrity(Local):
    def test_header_corruption(self):
        _, _, _, item = self.publish()
        path = self.vault.path / "catalog.ags"
        raw = path.read_bytes()
        self.assertEqual(catalog.decode(raw).lookup(), item)
        damaged = bytearray(raw)
        damaged[-1] ^= 1
        for mutation in (b"", raw + b"X", raw[:-2], bytes(damaged)):
            path.write_bytes(mutation)
            with self.assertRaises(v.Corrupt):
                self.vault.audit()
        for offset in [0, catalog._HEADER.size, len(raw)-5]:
            damaged = bytearray(raw[:-4])
            damaged[offset:offset+8] = b"\0" * min(8, len(damaged)-offset)
            if offset == len(raw)-5:
                damaged[-1] = 1
            path.write_bytes(damaged + struct.pack("<I", zlib.crc32(damaged)))
            with self.assertRaises(v.Corrupt):
                self.vault.catalog()
        path.write_bytes(raw)
        self.assertEqual(self.vault.audit().catalog.lookup(), item)

    def test_manifest_corruption(self):
        _, _, _, item = self.publish()
        path = self.vault.path / item.manifest
        data = path.read_bytes()
        for mutation in (data[:-1], data[1:], b"\0" * len(data)):
            path.write_bytes(mutation)
            with self.assertRaises(v.Corrupt):
                self.vault.inspect()
        path.write_bytes(data)
        for key in ("logical", "bytes"):
            changed = replace(item, **{key: getattr(item, key) + 1})
            with self.assertRaises(v.Corrupt):
                manifest.decode(data, changed)
        damaged = bytearray(data)
        damaged[manifest._HEADER.size:manifest._HEADER.size + 4] = b"\xff"*4
        with self.assertRaises(v.Corrupt):
            manifest.decode(bytes(damaged), replace(item, checksum=zlib.crc32(damaged)))
        result = self.vault.inspect()
        self.assertEqual(result.encode(), data)
        with self.assertRaises(ValueError):
            replace(result, identity=b"X" * 32)
        with self.assertRaises(ValueError):
            replace(result, parts=result.parts[1:])
        with self.assertRaises(v.Corrupt):
            replace(result, parts=tuple(reversed(result.parts)))

    def test_shape_canonicalization(self):
        plan = m.Placement({"a": m.Field.split((4,), "f4", 0, (1, 3))})
        payload = plan.encode()
        self.assertEqual(manifest.placement(payload), plan)
        for candidate in (b"", payload[:-1], payload + b"\0", b"_bad" + payload[4:]):
            with self.assertRaises(v.Corrupt):
                manifest.placement(candidate)
        bad = bytearray(payload)
        bad[-16:-8] = bytes(8)
        with self.assertRaises(ValueError):
            manifest.placement(bytes(bad))
        bad = bytearray(payload)
        bad[10] = 9
        with self.assertRaises(v.Corrupt):
            manifest.placement(bytes(bad))

    def test_owner_damage_and_resume(self):
        values, plan, _, entry = self.publish()
        owner = list(entry.files())[-1]
        path = self.vault.path / owner
        data = path.read_bytes()
        for pos in (0, 57, len(data)-1):
            damaged = bytearray(data)
            damaged[pos] ^= 0xff
            path.write_bytes(damaged)
            with self.assertRaises(v.Corrupt):
                self.vault.audit()
        self.reject(lambda i: self.vault.restore(
            self.groups[i], plan, self.leases[i]), (v.Corrupt,))
        for board in self.boards:
            board.audit()
        self.reconnect()
        self.reject(lambda i: self.vault.verify(self.groups[i]), (v.Corrupt,))
        path.unlink()
        with self.assertRaises(v.Corrupt):
            self.vault.audit()
        path.write_bytes(data[:-1])
        with self.assertRaises(v.Corrupt):
            self.vault.audit()
        path.write_bytes(data)
        self.reconnect()
        self.check(plan, values, self.restore(plan))

    def test_owner_frame_table(self):
        _, _, _, entry = self.publish()
        current = self.vault.inspect()
        owner = list(entry.parts())[0]
        part = current.parts[owner]
        file = self.vault.path / catalog.filename(entry.nonce, owner)
        raw = file.read_bytes()
        overhead = current.encoding.overhead(part.logical)
        for size in (0, 4097):
            updated = bytearray(raw)
            struct.pack_into("<I", updated, frames._HEADER.size, size)
            file.write_bytes(updated)
            bad = replace(part, checksum=zlib.crc32(updated[:overhead]))
            with file.open("rb") as fd:
                reader = frames.Reader(fd.fileno(), bad, current.encoding, entry.nonce, owner)
                with self.assertRaises(v.Corrupt):
                    reader.audit()
        file.write_bytes(raw)
        bad = replace(part, digest=b"X" * 32)
        with file.open("rb") as fd:
            reader = frames.Reader(fd.fileno(), bad, current.encoding, entry.nonce, owner)
            with self.assertRaises(v.Corrupt):
                reader.audit()

    def test_bounded_decoder(self):
        text = bytes(8192)
        payload = zlib.compress(text)
        self.assertEqual(frames._decode(payload, len(text)), text)
        for candidate, size in [(payload, 1), (payload, len(text)+1), (payload[:-1], len(text)),
                                (payload*2, len(text)), (b"bad", len(text))]:
            with self.assertRaises(v.Corrupt):
                frames._decode(candidate, size)
        for frame in (0, 4095, 4097, 32 << 20, False):
            with self.assertRaises((TypeError, ValueError)):
                v.Encoding(frame)
        for level in [-1, 10, True]:
            with self.assertRaises((TypeError, ValueError)):
                v.Encoding(level=level)
        self.assertEqual(v.Encoding(4096).count(1 << 28), 65536)
        with self.assertRaises(ValueError):
            v.Encoding(4096).count((1 << 28) + 1)

    def test_short_io(self):
        pread, pwrite = os.pread, os.pwrite

        def read(fd, size, offset):
            return pread(fd, min(size, 337), offset)

        def write(fd, data, offset):
            return pwrite(fd, data[:227], offset)

        with patch.object(os, "pwrite", write):
            values, plan, _, _ = self.publish()
        with patch.object(os, "pread", read):
            self.assertGreater(self.vault.audit().frames, 1)
            self.check(plan, values, self.restore(plan))
        with patch.object(os, "pread", return_value=b""):
            with self.assertRaises(v.Corrupt):
                self.vault.audit()
        with patch.object(os, "pwrite", return_value=0):
            with self.assertRaises(OSError):
                frames._pwrite(None, np.ones(3, "u1"), 0)
