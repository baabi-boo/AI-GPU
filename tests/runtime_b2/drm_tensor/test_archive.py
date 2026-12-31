# SPDX-License-Identifier: Apache-2.0
"""Round trips through sparse native images, typed metadata and page deltas."""

import copy
import struct
from zlib import crc32

import numpy as np

import aigpu_drm as d
from aigpu_drm.tensor import (
    Bundle, Change, Layout, Limits, Packing, PackingPlan, Scalar, Schema, Snapshot, Tensor,
)
from aigpu_drm.tensor import wire
from devices import Live, PAGE


class Placement(Live):
    def test_slabs(self):
        arrays = {
            "tokens": np.arange(128, dtype=np.int32),
            "matrix": np.arange(12, dtype="f8").reshape((3, 4))[:, ::-1],
            "bias": np.asarray(4.25, dtype="f4"),
            "mask": np.asarray([1, 0, 1], dtype="?"),
        }
        policy = Packing(alignment=16, slab=512)
        plan = PackingPlan.for_arrays(arrays, options=policy)
        self.assertEqual(tuple(plan.schema), ("bias", "mask", "matrix", "tokens"))
        self.assertEqual(plan.slabs[0].names, ("bias", "mask", "matrix"))
        self.assertEqual((plan.slabs[0].bytes, plan.slabs[1].bytes), (128, 512))
        self.assertEqual((plan.padding, plan.storage), (25, 2 * PAGE))
        packed = plan.pack(arrays)
        self.assertEqual(packed[0][4:16], bytes(12))
        self.assertEqual(packed[0][19:32], bytes(13))
        self.assertEqual(packed[0][32:], arrays["matrix"].tobytes())
        with Bundle.from_plan(self.lease, plan, arrays) as group:
            self.assertEqual(group.aliases("mask"), plan.slabs[0].names)
            self.assertEqual(group.aliases("tokens"), ("tokens",))
            self.assertEqual(group.schema, plan.schema)
            other = self.own(copy.copy(group))
            guards = group.versions()
            self.assertEqual(guards["mask"], guards["matrix"])
            with group.at("matrix") as weight, group.at("mask") as mask:
                self.assertFalse(weight.overlaps(mask))
                self.assertEqual(weight.info.object, mask.info.object)
                weight.write(arrays["matrix"] + 1)
            with self.assertRaises(d.DriverError):
                group.snapshot(expected={"mask": guards["mask"]})
            with group.snapshot(expected={"tokens": guards["tokens"]}) as snapshot:
                self.assertEqual(snapshot.info().objects, 2)
                self.assertEqual(snapshot.info().mappings, 2)
        arrays["matrix"] += 1
        with other.snapshot() as snapshot:
            for key, value in snapshot.arrays().items():
                np.testing.assert_array_equal(value, arrays[key])
            with self.assertRaises(ValueError):
                snapshot.arrays(max_bytes=500)
            with self.assertRaises(ValueError):
                snapshot.arrays(limits=Limits(span=12))
        with other.at("bias") as held:
            other.close()
            self.assertEqual(self.lease.memory().objects, 1)
            self.assertEqual(float(held.read()), 4.25)
        self.assertEqual(self.lease.memory().objects, 0)

    def test_sealed(self):
        values = {"a": np.arange(257, dtype=np.float32)}
        for mapped in (True, False):
            with Bundle.from_arrays(self.lease, values, options=Packing(seal=True, mapped=mapped)) as bundle:
                with bundle.at("a") as tensor:
                    self.assertFalse(tensor.writable())
                    self.assertTrue(tensor.info.sealed)
                    with self.assertRaises(d.DriverError):
                        tensor.write(values["a"])
                with bundle.snapshot() as checkpoint, checkpoint.restore(self.file) as group:
                    with group.at("a") as restored:
                        self.assertTrue(restored.info.sealed)
                        self.assertEqual(restored.info.address is not None, mapped)
                        np.testing.assert_array_equal(restored.inspect(), values["a"])

    def test_raw(self):
        types = {"weights": Layout((2, 4), Scalar.E4M3FN), "scale": Layout((), Scalar.BF16)}
        plan = PackingPlan(types)
        raw = {"weights": np.arange(8, dtype=np.uint8).reshape(2, 4),
               "scale": np.array(0x3f80, dtype=np.uint16)}
        with Bundle.from_plan(self.lease, plan, raw, bits=True) as bundle, bundle.snapshot() as state:
            encoded = state.encode()
        with Snapshot.decode(self.runtime, encoded) as snapshot:
            self.assertEqual(snapshot.schema, plan.schema)
            for name, value in snapshot.arrays(bits=True).items():
                np.testing.assert_array_equal(value, raw[name])

    def test_controls_and_rollback(self):
        values = {"a": np.arange(17, dtype=np.int32), "b": np.arange(32, dtype=np.float64)}
        plan = PackingPlan.for_arrays(values)
        with self.assertRaises(ValueError):
            Packing(alignment=3)
        with self.assertRaises(ValueError):
            PackingPlan.for_arrays(values, options=Packing(slab=64))
        with self.assertRaises(ValueError):
            PackingPlan.for_arrays(values, options=Packing(slab=256, storage=PAGE))
        with self.assertRaises(TypeError):
            plan.pack({**values, "b": values["b"].astype("i8")})
        with self.assertRaises(ValueError):
            plan.pack({**values, "b": values["b"][:-1]})
        with self.assertRaises(ValueError):
            plan.pack({"a": values["a"]})
        for name in ("", "x/y", "a\0b", "a"*64, "α"):
            with self.assertRaises(ValueError):
                PackingPlan.for_arrays({name: np.array(1.)})
        with self.assertRaises(ValueError):
            Schema({})
        with self.assertRaises(TypeError):
            Schema({"x": (1,)})
        with self.assertRaises(KeyError):
            _ = plan.schema["z"]
        with self.file.reserve(d.Quota(local_bytes=0, system_bytes=PAGE)) as lease:
            with self.assertRaises(d.DriverError):
                Bundle.from_arrays(lease, values, options=Packing(slab=256))
            self.assertEqual((lease.memory().objects, lease.memory().mappings), (0, 0))
            with self.assertRaises(ValueError):
                Bundle(lease, {"x": self.upload(values["a"])})
        self.board.audit()


class Archives(Live):
    def setUp(self):
        super().setUp()
        self.lease.policy = d.FaultPolicy.SYSTEM
        self.array = np.arange(4 * PAGE, dtype="i4").reshape(64, 256)
        self.source = self.upload(self.array, domain=d.Domain.MANAGED)
        with self.source.storage() as storage, storage.map(d.Access.READ) as alias:
            view = Tensor(alias, self.source.layout.flip(0))
        mirror = self.own(view)
        sample = self.own(self.source[:, ::3])
        self.group = self.own(Bundle(self.lease, {"base": self.source, "mirror": mirror, "subset": sample}))
        self.checkpoint = self.own(self.group.snapshot())

    def test_roundtrip(self):
        encoded = self.checkpoint.encode()
        self.assertEqual(encoded[:8], b"AGTENSOR")
        self.assertEqual(self.checkpoint.info().objects, 1)
        self.assertEqual(self.checkpoint.info().mappings, 2)
        self.assertEqual(self.checkpoint.info().bindings, 3)
        self.assertEqual(self.checkpoint.info().logical_bytes, self.array.nbytes)
        self.assertGreater(self.checkpoint.schema.logical_bytes, 2*self.array.nbytes)
        with Snapshot.decode(self.runtime, memoryview(encoded)) as snapshot:
            second = self.own(copy.copy(snapshot))
            self.assertEqual(snapshot.encode(), encoded)
            self.assertEqual(snapshot.schema, self.group.schema)
            np.testing.assert_array_equal(snapshot.read("mirror"), self.array[::-1])
            np.testing.assert_array_equal(snapshot.read("subset"), self.array[:, ::3])
            with self.assertRaises(KeyError):
                snapshot.read("missing")
        self.assertTrue(snapshot.closed)
        options = d.Window(begin=32*PAGE, end=128*PAGE, high=True)
        with second.restore(self.file, storage=d.Storage.COLD, relocate=options,
                            policy=d.FaultPolicy.PREFER_SYSTEM) as group:
            self.assertEqual(group.schema, self.group.schema)
            self.assertEqual(group.aliases("base"), tuple(group))
            with group.lease() as lease:
                self.assertEqual(lease.memory().system_bytes, 0)
            with group.at("base") as base, group.at("mirror") as mirror, group.at("subset") as subset:
                self.assertTrue(base.overlaps(mirror))
                self.assertNotEqual(base.info.address, mirror.info.address)
                self.assertGreaterEqual(base.info.address, options.begin)
                self.assertEqual(base.info.address, subset.info.address)
                self.assertFalse(mirror.writable())
                np.testing.assert_array_equal(mirror.inspect(), self.array[::-1])
                base.write(self.array + 1)
                np.testing.assert_array_equal(mirror.read(), self.array[::-1] + 1)
            with group.snapshot() as after:
                with self.assertRaises(d.DriverError):
                    after.since(second)
        np.testing.assert_array_equal(second.read("base"), self.array)
        self.board.audit()

    def test_delta(self):
        with self.source[2, :4] as view:
            view.write(np.array([5, 12, 3, 1], dtype="i4"))
        with self.group.snapshot() as target, target.since(self.checkpoint) as update:
            self.assertEqual(update.info.content_changed, 1)
            self.assertEqual(update.info.base_checksum, self.checkpoint.info().checksum)
            self.assertEqual(update.info.result_checksum, target.info().checksum)
            self.assertLess(len(update.encode()), len(self.checkpoint.encode()))
            with Change.decode(self.runtime, update.encode()) as patch:
                with self.checkpoint.apply(patch) as result:
                    self.assertEqual(result.encode(), target.encode())
                    np.testing.assert_array_equal(result.read("base"), self.source.inspect())
                with self.assertRaises(d.DriverError):
                    target.apply(patch)
            with self.assertRaises(ValueError):
                Snapshot.decode(self.runtime, update.encode())
            with self.assertRaises(ValueError):
                Change.decode(self.runtime, target.encode())
            alternate = Schema({**target.schema, "base": target.schema["base"].flip()})
            with target.native() as native, Snapshot(alternate, native) as wrong:
                with self.assertRaisesRegex(ValueError, "different tensor layout"):
                    wrong.since(target)
                with self.assertRaises(ValueError):
                    wrong.apply(update)
        self.assertTrue(update.closed)

    def test_wire(self):
        code = self.checkpoint.encode()
        for size in (0, 8, wire.HEADER.size + 2, len(code)-1):
            with self.assertRaises(ValueError):
                Snapshot.decode(self.runtime, code[:size])
        for limits in (d.ImageLimits(bindings=2), d.ImageLimits(encoded_bytes=100)):
            with self.assertRaises(ValueError):
                Snapshot.decode(self.runtime, code, limits=limits)
        for offset in (0, 8, 9, 10, 12, 16, 20, len(code)-1, len(code)//2):
            changed = bytearray(code)
            changed[offset] ^= 1
            with self.assertRaises(ValueError):
                Snapshot.decode(self.runtime, changed)
        metadata = wire.HEADER.size
        name = metadata + wire.FIELD.size
        axis = name + len("base")

        def corrupt(offset, data):
            changed = bytearray(code)
            changed[offset:offset+len(data)] = data
            struct.pack_into("<I", changed, len(code)-4, crc32(changed[:-4]))
            return bytes(changed)

        for offset, data in (
            (metadata, b"\0"), (metadata + 1, b"\xff"), (metadata + 2, b"\x11"),
            (metadata + 3, b"\x01"), (metadata + 4, struct.pack("<Q", 1)),
            (metadata + 4, struct.pack("<Q", PAGE)), (name, b"/"), (name, b"zzzz"),
            (name, b"_"), (name, b"\xff"), (axis, bytes(4)), (axis + 4, struct.pack("<q", -4)),
            (10, struct.pack("<H", 2)),
        ):
            with self.subTest(offset=offset, data=data), self.assertRaises(ValueError):
                Snapshot.decode(self.runtime, corrupt(offset, data))
        # Outer CRC alone cannot authorize a malformed native archive.
        with self.assertRaises(d.DriverError):
            Snapshot.decode(self.runtime, corrupt(len(code)-5, bytes([code[-5] ^ 1])))

    def test_bindings_and_guards(self):
        with self.assertRaises(ValueError):
            self.group.snapshot(expected={"base": 0})
        with self.assertRaises(KeyError):
            self.group.snapshot(expected={"missing": 17})
        with self.group.at("mirror") as alias, alias.storage() as owner:
            with owner.slice(4, 32) as part, Tensor(part, Layout((8,), "i4")) as piece:
                with Bundle(self.lease, {"piece": piece}) as subset, self.assertRaises(d.DriverError):
                    subset.snapshot()
                with Bundle(self.lease, {"piece": piece, "base": self.source}) as complete:
                    with complete.snapshot() as image:
                        np.testing.assert_array_equal(image.read("piece"), self.array[0, 1:9])
                        layout = Schema({"piece": Layout((4,), "f8"), "base": self.source.layout})
                        with image.native() as raw, self.assertRaises(ValueError):
                            Snapshot(layout, raw)
