# SPDX-License-Identifier: Apache-2.0
from dataclasses import replace
import random
import unittest

import numpy as np

from aigpu_serve.cache import Cache
from aigpu_serve.errors import (Closed, Conflict, InvalidRequest, NotFound, NumericalError,
                                 ResourceLimit, StateError)
from aigpu_serve.geometry import Capacity, Geometry, decode_bf16, encode_bf16, encode_symmetric
from aigpu_serve.pool import PagePool


def fixture(dtype="f32", page=4, count=8, prefix=4, **kwargs):
    geometry = Geometry(2, 2, 3, 2, page, dtype)
    return Cache(geometry, count, vocab=4096, context=128, prefix_pages=prefix, **kwargs)


def kv(ids, layer):
    """Different representations for keys, values, layers, heads and positions."""
    data = np.asarray(ids, np.float32).reshape(-1, 1, 1)
    keys = data + np.arange(6, dtype=np.float32).reshape(1, 2, 3) + layer * 32
    values = -data - np.arange(4, dtype=np.float32).reshape(1, 2, 2) - layer * 64
    return keys, values


def grow(cache, **batch):
    with cache.begin(batch) as app:
        for layer in range(cache.geometry.layers):
            packed = [token for name in app.names for token in app.ids(name)]
            k, v = kv(packed, layer)
            app.write_batch(layer, k, v)
            cache.audit()


def assert_matches(cache, name, reference):
    assert cache.ids(name) == tuple(reference)
    view = cache.view(name)
    for layer in range(cache.geometry.layers):
        keys, values = kv(reference, layer)
        tile = view.materialize(layer)
        np.testing.assert_array_equal(tile.keys, keys)
        np.testing.assert_array_equal(tile.values, values)


class GeometryTest(unittest.TestCase):
    def test_sizes(self):
        for fmt, amount in (("f32", 20), ("f16", 10), ("i8", 13), ("bf16", 10)):
            geom = Geometry(2, 3, 3, 2, 4, fmt)
            self.assertEqual(geom.token_bytes, 6 * amount)
            plan = Capacity.plan(geom, geom.resident(10) + 44, 11, guard_bytes=32)
            self.assertEqual((plan.pages, plan.max_sequences, plan.slack_bytes), (10, 3, 12))
            self.assertEqual(plan.batch_pages([4, 5]), 3)
            self.assertEqual(plan.fragmentation([4, 5])["fraction"], .25)
            self.assertEqual(plan.fragmentation([])["fraction"], 0)
            self.assertEqual(geom.as_record()["bytes_per_token"], geom.token_bytes)
            self.assertEqual(PagePool(geom, 10).resident_bytes, plan.resident_bytes)
            with self.assertRaises(ResourceLimit):
                Capacity.plan(geom, geom.resident(5), 11, requested=2)
            with self.assertRaises(ResourceLimit):
                PagePool(geom, 10, byte_limit=geom.resident(10) - 1)
        for bad in (0, -4, False, "1", 4.5):
            with self.assertRaises(InvalidRequest):
                Geometry(bad, 2, 3, 2)

    def test_planning_limits(self):
        geom = Geometry(1, 1, 1, 1, page_size=1)
        plan = Capacity.plan(geom, 1 << 30, 100)
        self.assertLessEqual(plan.pages, 1 << 20)
        self.assertEqual(plan.resident_bytes + plan.slack_bytes, 1 << 30)
        with self.assertRaises(InvalidRequest):
            Capacity.plan(geom, 1 << 30, 1 << 31)
        with self.assertRaises(InvalidRequest):
            Capacity.plan(geom, 1 << 30, 100, requested=1 << 21)

    def test_encoding(self):
        bits = np.array([0x3f808000, 0x3f818000, 0x80000000, 0x00008001], "<u4")
        words = encode_bf16(bits.view("<f4"))
        np.testing.assert_array_equal(words, [0x3f80, 0x3f82, 0x8000, 1])
        np.testing.assert_array_equal(decode_bf16(words).view("<u4"), words.astype("<u4") << 16)
        with self.assertRaises(InvalidRequest):
            encode_bf16(np.array([np.finfo("f4").max]))
        extreme = np.array([[np.finfo("f4").max]], "<f4")
        word, factor = encode_symmetric(extreme)
        self.assertTrue(np.isfinite(word * factor).all())
        data = np.array([[1, -1, .5], [127, .5, 1.5], [0, 0, 0]], np.float32)
        quant, scale = encode_symmetric(data)
        np.testing.assert_array_equal(quant, [[127, -127, 64], [127, 0, 2], [0, 0, 0]])
        np.testing.assert_allclose(scale.ravel(), [1/127, 1, 1])


class PoolTest(unittest.TestCase):
    def test_lifetime(self):
        pool = PagePool(Geometry(2, 2, 3, 2, 2), 2)
        a, b = pool.acquire(2)
        with self.assertRaises(ResourceLimit):
            pool.acquire()
        pool.retain([a, a])
        with self.assertRaises(StateError):
            pool.release([a, b, b])
        self.assertEqual(pool.references(a), 3)
        with self.assertRaises(StateError):
            pool.append(a, 0, 0, *kv([1], 0))
        pool.release([a] * 3)
        c, = pool.acquire()
        self.assertEqual(c.slot, a.slot)
        with self.assertRaises(StateError):
            pool.read(a, 0, 0, 1)
        pool.append(c, 0, 1, *kv([8], 0))
        k, v = pool.read(c, 0, 0, 2)
        self.assertFalse(k.flags.writeable)
        self.assertFalse(v[0].any())
        pool.clone_into(c, b, 2)
        np.testing.assert_array_equal(pool.read(b, 0, 0, 2)[0], k)
        pool.audit([b, c])
        with self.assertRaises(StateError):
            pool.audit([b])
        pool.release([c, b])
        pool.audit([])

    def test_formats(self):
        rng = np.random.default_rng(42)
        for fmt, tol in (("f16", .002), ("f32", 0), ("bf16", .015), ("i8", .025)):
            pool = PagePool(Geometry(1, 4, 8, 12, 5, fmt), 2)
            a, b = pool.acquire(2)
            k = rng.normal(size=(5, 4, 8)).astype("f4")
            v = rng.normal(size=(5, 4, 12)).astype("f4")
            pool.append(a, 0, 0, k, v)
            snap = pool.snapshot(a, 4)
            self.assertEqual(snap.size, pool.geometry.page_bytes)
            pool.restore(b, snap)
            key, val = pool.read(b, 0, 0, 5)
            self.assertFalse(key[-1].any())
            np.testing.assert_allclose(val[:4], v[:4], atol=tol, rtol=0)
            np.testing.assert_allclose(key[:4], k[:4], atol=tol, rtol=0)
            self.assertEqual(pool.stats().bytes_written, 2 * snap.size)
            self.assertEqual(pool.stats().bytes_read, 2 * snap.size)
            pool.release([a, b])

    def test_atomic_pair(self):
        pool = PagePool(Geometry(2, 2, 3, 2, 2), 1)
        a, = pool.acquire()
        keys, values = kv([2], 0)
        for value, error in ((1e7, InvalidRequest), (np.nan, NumericalError)):
            with self.assertRaises(error):
                pool.append(a, 0, 0, keys, values * value)
            self.assertFalse(pool.read(a, 0, 0, 1)[0].any())


class BatchTest(unittest.TestCase):
    def test_fork(self):
        with fixture() as cache:
            cache.create("a")
            grow(cache, a=range(7))
            cache.fork("a", "b", 6)
            self.assertEqual(cache.stats().saved_pages, 2)
            self.assertEqual(cache.demand("b", 4), 2)
            grow(cache, b=[10, 11, 12, 13], a=[20])
            assert_matches(cache, "a", list(range(7)) + [20])
            assert_matches(cache, "b", list(range(6)) + [10, 11, 12, 13])
            self.assertEqual(cache.stats().page_pool.copied_pages, 2)
            self.assertEqual(cache.stats().saved_pages, 1)
            cache.truncate("b", 2)
            grow(cache, b=[30])
            assert_matches(cache, "a", list(range(7)) + [20])
            assert_matches(cache, "b", [0, 1, 30])
            cache.audit()

    def test_views(self):
        with fixture() as cache:
            cache.create("a")
            grow(cache, a=range(12))
            view = cache.view("a")
            tiles = list(view.tiles(1, start=2, stop=10))
            self.assertEqual([t.count for t in tiles], [2, 4, 2])
            self.assertEqual(tiles[1].slice(5, 8).start, 5)
            requested = [9, 1, 2, 1, 3, 4, 5, 11]
            k, v = view.gather(1, requested)
            expected_k, expected_v = kv(requested, 1)
            np.testing.assert_array_equal(k, expected_k)
            np.testing.assert_array_equal(v, expected_v)
            self.assertEqual(view.materialize(0, start=5, stop=5).count, 0)
            with self.assertRaises(ResourceLimit):
                view.materialize(0, byte_limit=1)
            stream = view.tiles(0)
            next(stream)
            cache.truncate("a", 7)
            with self.assertRaises(StateError):
                next(stream)
            with self.assertRaises(StateError):
                view.materialize(0)
            cache.release("a")
            cache.create("a")
            with self.assertRaises(StateError):
                view.table(0)

    def test_transaction(self):
        with fixture() as cache:
            cache.create("a")
            cache.create("b")
            grow(cache, a=[3])
            view = cache.view("a")
            with self.assertRaisesRegex(StateError, "incomplete"):
                with cache.begin({"a": [8, 9, 10, 11], "b": [5]}) as txn:
                    self.assertEqual(txn.positions("a").tolist(), [1, 2, 3, 4])
                    self.assertEqual(txn.pending()["a"], (0, 1))
                    txn.write("a", 0, *kv(txn.ids("a"), 0))
                    with self.assertRaises(StateError):
                        txn.write("a", 0, *kv([0] * 4, 0))
                    with self.assertRaises(Conflict):
                        cache.fork("a", "c")
                    with self.assertRaises(Conflict):
                        cache.release("a")
                    with self.assertRaises(Conflict):
                        cache.begin({"a": [0]})
                    with self.assertRaises(NotFound):
                        txn.view("unknown")
                    with self.assertRaises(StateError):
                        txn.view("a").materialize(1)
                    self.assertEqual(txn.view("a").materialize(0).count, 5)
                    self.assertEqual(view.materialize(0).count, 1)
                    self.assertEqual(cache.stats().reserved_pages, 2)
                    cache.audit()
            self.assertFalse(txn.open)
            with self.assertRaises(StateError):
                txn.commit()
            self.assertEqual(view.materialize(0).count, 1)
            self.assertEqual(cache.stats().rollbacks, 1)
            self.assertEqual(cache.pool.available, 7)
            grow(cache, a=[21, 22, 23, 24], b=[18])
            assert_matches(cache, "a", [3, 21, 22, 23, 24])
            assert_matches(cache, "b", [18])

    def test_reservations(self):
        with fixture(count=2, prefix=1, max_sequences=2) as cache:
            cache.create("one")
            cache.create("two")
            with self.assertRaises(ResourceLimit):
                cache.create("three")
            with self.assertRaises(ResourceLimit):
                cache.begin({"one": [0] * 5, "two": [1]})
            with self.assertRaises(InvalidRequest):
                cache.begin({"one": [], "two": [1]})
            self.assertEqual(cache.pool.available, 2)
            grow(cache, one=range(6))
            with self.assertRaises(ResourceLimit):
                cache.begin({"one": [4], "two": [9]})
            self.assertEqual(cache.ids("one"), tuple(range(6)))
            with self.assertRaises(RuntimeError):
                with cache.begin({"one": [7]}):
                    raise RuntimeError("backend stopped")
            cache.audit()
            pending = cache.begin({"one": [8]})
        self.assertFalse(pending.open)
        with self.assertRaises(Closed):
            cache.create("three")
        cache.close()

    def test_reentrant_preparation(self):
        cache = fixture()
        cache.create("a")
        cache.create("b")
        def reenter():
            cache.begin({"b": [1]})
            yield 2
        def release():
            cache.release("a")
            yield 3
        def close():
            cache.close()
            yield 4
        for operation in (reenter, release, close):
            with self.assertRaises(Conflict):
                cache.begin({"a": operation()})
            with self.assertRaises(Conflict):
                cache.create("c", operation())
            cache.audit()
            self.assertEqual(cache.names, ("a", "b"))
            self.assertEqual(cache.pool.available, cache.pool.total)
        grow(cache, a=[1])
        cache.close()

    def test_spill(self):
        for fmt in ("f32", "f16", "bf16", "i8"):
            with fixture(dtype=fmt) as cache:
                cache.create("a", namespace="test")
                grow(cache, a=list(range(9)))
                cache.truncate("a", 7)
                reference = cache.view("a").materialize(1)
                with self.assertRaises(ResourceLimit):
                    cache.spill("a", byte_limit=10)
                image = cache.spill("a")
                self.assertEqual(image.nbytes, cache.geometry.resident(2))
                self.assertFalse(image.pages[-1].keys[:, 3:].any())
                self.assertEqual(cache.pool.available, 8)
                with self.assertRaises(InvalidRequest):
                    cache.restore("b", image, namespace="another")
                with self.assertRaises(InvalidRequest):
                    cache.restore("b", replace(image, pages=()))
                cache.restore("b", image)
                result = cache.view("b").materialize(1)
                np.testing.assert_array_equal(reference.keys, result.keys)
                np.testing.assert_array_equal(reference.values, result.values)
                if fmt == "i8":
                    image.pages[1].key_scales.fill(0)
                    with self.assertRaises(InvalidRequest):
                        cache.restore("c", image)
                    cache.audit()


class PrefixTest(unittest.TestCase):
    def test_namespaces(self):
        with fixture() as cache:
            cache.create("a", namespace="model/1")
            grow(cache, a=range(10))
            cache.release("a", publish=True)
            self.assertEqual(cache.stats().prefix.pages, 2)
            self.assertEqual(cache.create("b", range(10), namespace="model/2"), 0)
            self.assertEqual(cache.create("c", range(8), namespace="model/1"), 4)
            self.assertEqual(cache.create("d", range(8), namespace="model/1", leave=0), 8)
            self.assertEqual(cache.match(range(9), namespace="model/1"), 8)
            self.assertEqual(cache.forget("model/2"), 0)
            self.assertEqual(cache.forget("model/1"), 2)
            self.assertEqual(cache.pool.available, 6)
            self.assertEqual(cache.stats().prefix.hits, 2)
            self.assertGreater(cache.stats().prefix.reuse, 0)
            grow(cache, c=[40])
            assert_matches(cache, "c", [0, 1, 2, 3, 40])
            assert_matches(cache, "d", range(8))

    def test_published_tail_at_capacity(self):
        with fixture(count=1, prefix=1) as cache:
            cache.create("a")
            grow(cache, a=[0, 1, 2, 3])
            cache.publish("a")
            cache.truncate("a", 3)
            grow(cache, a=[9])
            assert_matches(cache, "a", [0, 1, 2, 9])
            self.assertEqual(cache.stats().prefix.pages, 0)
            self.assertEqual(cache.stats().page_pool.copied_pages, 0)

    def test_lru(self):
        with fixture(page=1, count=8, prefix=3) as cache:
            cache.create("a")
            grow(cache, a=[0, 1])
            cache.release("a", publish=True)
            for token in (2, 1, 3):
                n = cache.create("b", [0, token], leave=0)
                if n != 2:
                    grow(cache, b=[token])
                cache.release("b", publish=True)
                cache.audit()
            self.assertEqual(cache.match([0, 1, 9]), 2)
            self.assertEqual(cache.match([0, 2, 9]), 1)
            self.assertEqual(cache.match([0, 3, 9]), 2)
            cache.create("pinned", [0, 1], leave=0)
            for _ in range(80):
                cache.publish("pinned")
            cache.create("big")
            grow(cache, big=range(6))
            self.assertEqual(cache.stats().reclaimable, 0)
            assert_matches(cache, "pinned", [0, 1])
            cache.audit()

    def test_random_lifetimes(self):
        rng = random.Random(21)
        reference = {}
        with fixture(count=18, prefix=8, clear_on_release=False) as cache:
            for _ in range(600):
                op = rng.randrange(9)
                name = str(rng.randrange(6))
                seq = reference.get(name)
                if seq is None:
                    prompt = tuple(rng.randrange(8) for _ in range(rng.randrange(1, 22)))
                    n = cache.create(name, prompt)
                    reference[name] = list(prompt[:n])
                elif op <= 3:
                    ids = [rng.randrange(8) for _ in range(rng.randrange(1, 10))]
                    try:
                        grow(cache, **{name: ids})
                    except ResourceLimit:
                        pass
                    else:
                        seq.extend(ids)
                elif op == 4:
                    cache.publish(name)
                elif op == 5:
                    n = rng.randint(0, len(seq))
                    cache.truncate(name, n)
                    del seq[n:]
                elif op == 6 and len(reference) < 6:
                    new = next(str(i) for i in range(6) if str(i) not in cache)
                    cache.fork(name, new)
                    reference[new] = seq.copy()
                elif op == 7:
                    cache.release(name, publish=True)
                    del reference[name]
                else:
                    image = cache.spill(name)
                    del reference[name]
                    try:
                        cache.restore(name, image)
                    except ResourceLimit:
                        pass
                    else:
                        reference[name] = seq
                cache.audit()
                for key, ids in reference.items():
                    assert_matches(cache, key, ids)
