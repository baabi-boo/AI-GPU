# SPDX-License-Identifier: Apache-2.0
"""Admit bounded catalogs, reject damaged dependencies and migrate real archives."""

from dataclasses import replace
from io import BytesIO, RawIOBase
import os
import struct
from zlib import crc32

import aigpu_drm as d
import aigpu_drm.store as st
from aigpu_drm.store import catalog
from fixture import Case


class Integrity(Case):
    def test_catalog(self):
        store = self.create()
        original = self.fill(store, 3)
        data = catalog.encode(original)
        self.assertEqual(catalog.decode(data), original)
        self.assertEqual(data, (self.path / "catalog.agt").read_bytes())
        for offset in (0, len(data) // 2, len(data) - 1):
            damaged = bytearray(data)
            damaged[offset] ^= 8
            with self.assertRaises(st.Corrupt):
                catalog.decode(damaged)
        for raw in (b"", data[:-1], data + b"x"):
            with self.assertRaises(st.Corrupt):
                catalog.decode(raw)

        def changed(position, fmt, value):
            raw = bytearray(data)
            struct.pack_into(fmt, raw, position, value)
            struct.pack_into("<I", raw, len(raw) - 4, crc32(raw[:-4]))
            return raw

        for invalid in (changed(8, "<Q", 0), changed(24, "<H", 2), changed(28, "<I", 1027),
                        changed(32 + 58, "<H", 1), changed(32 + 120, "<B", 90),
                        changed(32 + 124 + 16, "<Q", 0)):
            with self.assertRaises(st.Corrupt):
                catalog.decode(invalid)

    def test_structure(self):
        s = self.create()
        source = self.fill(s, 2)
        a, b = source.entries
        for wrong in ((b,), (a, replace(b, number=3)), (a, replace(b, depth=0)),
                      (a, replace(b, expanded=b.bytes)), (a, replace(b, dependency=3)),
                      (a, replace(b, label=a.label)), (a, replace(b, generation=0)),
                      (replace(a, depth=1), b), (replace(a, expanded=a.bytes+1), b)):
            with self.assertRaises(ValueError):
                catalog.encode(replace(source, entries=wrong))
        with self.assertRaises(OverflowError):
            replace(source, generation=(1 << 64)-1).next_generation()
        for value in (dict(entries=1025), dict(entries=0), dict(max_deltas=1024), dict(bytes=0)):
            with self.assertRaises(ValueError):
                st.Policy(**value)
        with self.assertRaises(TypeError):
            st.Policy(entries=True)

    def test_payload_failures(self):
        store = self.create()
        source = self.fill(store, 3)
        entry = source.lookup(2)
        original = store.export(2)
        path = self.path / entry.filename
        bad = bytearray(original.archive)
        bad[100] ^= 1
        for data in (original.archive[:-1], bytes(bad), original.archive + b"\0",
                     original.archive[:-4] + b"\0" * 4):
            path.write_bytes(data)
            with self.assertRaises(st.Corrupt):
                store.read(3)
            with self.assertRaises(st.Corrupt):
                store.audit()
            self.check(store, 1)
        path.unlink()
        with self.assertRaises(st.Corrupt):
            store.read()
        os.mkfifo(path)
        with self.assertRaises(st.Corrupt):
            store.read()
        path.unlink()
        outside = self.root / "borrowed"
        outside.write_bytes(original.archive)
        path.symlink_to(outside)
        with self.assertRaises(OSError):
            store.read()
        path.unlink()
        path.write_bytes(original.archive)
        self.check(store)

    def test_expanded_damage(self):
        store = self.create()
        state = self.fill(store, 3)
        first, second, third = state.entries
        path = self.path / "catalog.agt"
        for changed in (replace(second, state=second.state ^ 1),
                        replace(second, expanded=second.expanded + 1),
                        replace(second, checksum=second.checksum ^ 1)):
            path.write_bytes(catalog.encode(replace(state, entries=(first, changed, third))))
            with self.assertRaises(st.Corrupt):
                store.audit()
        path.write_bytes(catalog.encode(state))
        stored = store.export()
        # Attach a valid delta to a different base, with the correct
        # length and envelope checksum for that delta.
        (self.path / second.filename).write_bytes(stored.archive)
        wrong = replace(third, number=2, generation=2, dependency=1, depth=1)
        path.write_bytes(catalog.encode(replace(state, entries=(first, wrong))))
        with self.assertRaisesRegex(st.Corrupt, "base"):
            store.read()

    def test_reclaim(self):
        s = self.create()
        self.fill(s, 2)
        reserved = ["r0000000000000001-g0000000000000003.agt", ".publishing-" + "0" * 32]
        for name in reserved:
            (self.path / name).write_bytes(b"test")
        other = self.path / "notes.agt"
        other.write_bytes(b"keep")
        link = self.path / (".publishing-" + "1" * 32)
        link.symlink_to(other)
        nested = self.path / "r0000000000000000-g0000000000000000.agt"
        nested.mkdir()
        self.assertEqual(s.audit().orphan_bytes, 8)
        candidates = s.collect()
        self.assertEqual([x.name for x in candidates], sorted(reserved))
        with self.assertRaises(st.Conflict):
            s.collect(remove=True, generation=1)
        self.assertEqual(s.collect(remove=True, generation=2), candidates)
        self.assertFalse(s.collect())
        self.assertTrue(link.is_symlink())
        self.assertTrue(nested.is_dir())
        self.assertEqual(other.read_bytes(), b"keep")
        self.check(s)


class Limited(BytesIO):
    """Binary stream which never accepts a whole checkpoint at once."""

    def read(self, size=-1):
        return super().read(min(size, 19))

    def write(self, data):
        return super().write(data[:23])


class Pack(Case):
    def test_interval(self):
        s = self.create()
        source = self.fill(s, 6)
        stream = Limited()
        sent = s.send(stream, first="epoch-2", last=4, generation=source.generation)
        self.assertEqual(sent.bytes, len(stream.getvalue()))
        self.assertEqual(sent.records, 3)
        self.assertEqual(sent.deltas, 2)
        self.assertEqual(sent.catalog.earliest, 2)
        self.assertFalse(sent.catalog.entries[0].incremental)
        self.assertTrue(source.lookup(2).incremental)
        self.assertEqual(s.catalog(), source)
        stream.seek(0)
        target = self.create(self.root / "target")
        self.assertEqual(sent, target.receive(stream))
        for revision in range(2, 5):
            self.check(target, revision)
        with self.assertRaises(st.Conflict):
            target.receive(stream)
        with self.image(5) as image:
            saved = target.append(image, expected=4)
            self.assertEqual(saved.catalog.generation, 7)
        self.check(target)
        with self.assertRaises(ValueError):
            s.send(BytesIO(), first=3, last=2)
        with self.assertRaises(st.Conflict):
            s.send(BytesIO(), generation=7)

    def test_truncation_and_resume(self):
        store = self.create()
        self.fill(store, 3)
        stream = BytesIO()
        report = store.send(stream)
        data = stream.getvalue()
        target = self.create(self.root / "receive")
        damaged = bytearray(data)
        damaged[-5] ^= 0x01
        for bad in (b"", data[:15], data[:-1], data + data, bytes(damaged),
                    data[:12] + b"xxxx" + data[16:]):
            with self.assertRaises(st.Corrupt):
                target.receive(BytesIO(bad))
            self.assertEqual(target.catalog().latest, 0)
        self.assertEqual(len(target.collect()), 3)
        stream = BytesIO(data + b"next")
        self.assertEqual(target.receive(stream, end=False), report)
        self.assertEqual(stream.read(), b"next")
        self.assertFalse(target.collect())
        self.assertEqual(target.audit().catalog, report.catalog)

    def test_policy(self):
        s = self.create()
        current = self.fill(s, 3)
        stream = BytesIO()
        s.send(stream)
        for i, policy in enumerate((st.Policy(bytes=current.retained_bytes - 1), st.Policy(entries=2),
                                    st.Policy(max_deltas=1))):
            target = self.create(self.root / f"s{i}", policy=policy)
            stream.seek(0)
            with self.assertRaises(st.Full):
                target.receive(stream)
            self.assertFalse(target.collect())
        limited = self.create(self.root / "restricted", limits=d.ImageLimits(encoded_bytes=32))
        with self.assertRaisesRegex(ValueError, "limits"):
            limited.receive(BytesIO(stream.getvalue()))
        fits = st.Policy(entries=3, max_deltas=2, bytes=current.retained_bytes)
        target = self.create(self.root / "compatible", policy=fits)
        stream.seek(0)
        report = target.receive(stream)
        self.assertEqual(report.catalog.policy, fits)
        self.assertEqual(target.catalog().entries, current.entries)

    def test_io_contract(self):
        class Unavailable(RawIOBase):
            def write(self, data):
                return None

            def read(self, size):
                return None

        s = self.create()
        with Unavailable() as unavailable:
            with self.assertRaises(OSError):
                s.receive(unavailable)
            self.fill(s, 1)
            with self.assertRaises(OSError):
                s.send(unavailable)
        with self.assertRaises(TypeError):
            s.receive(BytesIO(), end="no")
