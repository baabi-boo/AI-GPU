# SPDX-License-Identifier: Apache-2.0
import math
import unittest

import numpy as np

from aigpu_serve.attention import attend, attend_batch
from aigpu_serve.cache import Cache
from aigpu_serve.errors import InvalidModel, InvalidRequest, NumericalError, ResourceLimit
from aigpu_serve.geometry import Geometry
from aigpu_serve.masks import Policy, alibi_slopes
from aigpu_serve.rotary import Rotary, RotaryConfig, yarn_scale


def dense(q, k, v, positions, policy, mask=None):
    """Loop oracle using separate Python floats for each allowed head/key pair."""
    n, heads, d = q.shape
    shape = n, heads, len(k)
    if mask is None:
        mask = np.ones(shape, bool)
    else:
        mask = np.broadcast_to(mask[:, None, :] if mask.ndim == 2 else mask, shape)
    out = np.zeros((n, heads, v.shape[2]), np.float64)
    sums = np.full((n, heads), -np.inf)
    evaluated = 0
    for i, pos in enumerate(positions):
        for h in range(heads):
            kv_head = h * k.shape[1] // heads
            pairs = []
            for j in range(len(k)):
                if j > pos and policy.causal:
                    continue
                distance = abs(int(pos) - j)
                if policy.window and distance >= policy.window and j >= policy.sink:
                    continue
                valid = mask[i, h, j]
                if mask.dtype.kind == "b" and not valid or valid == -math.inf:
                    continue
                score = math.fsum(float(a) * float(b) for a, b in zip(q[i, h], k[j, kv_head]))
                score *= policy.scale if policy.scale else 1 / math.sqrt(d)
                if policy.softcap:
                    score = policy.softcap * math.tanh(score / policy.softcap)
                if policy.slopes is not None:
                    score -= policy.slopes[h] * distance
                if mask.dtype.kind == "f":
                    score += float(valid)
                pairs.append((score, j))
            evaluated += len(pairs)
            if pairs:
                peak = max(x for x, _ in pairs)
                norm = math.fsum(math.exp(x - peak) for x, _ in pairs)
                for x, j in pairs:
                    out[i, h] += math.exp(x - peak) / norm * v[j, kv_head].astype("f8")
                sums[i, h] = peak + math.log(norm)
    return out, sums, evaluated


class PagedAttentionTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(8801)

    def random(self, *shape):
        return self.rng.normal(size=shape).astype(np.float32)

    def prepare(self, length, page=4, heads=2, d=5, width=3, dtype="f32"):
        cache = Cache(Geometry(1, heads, d, width, page, dtype), length * 2, vocab=50, context=length + 1)
        self.addCleanup(cache.close)
        cache.create("noise")
        cache.create("q")
        k = self.random(length, heads, d)
        v = self.random(length, heads, width)
        for i in range(0, length, page):
            a = k[i:i+page]
            b = v[i:i+page]
            with cache.begin({"noise": [2] * len(a), "q": [3] * len(a)}) as app:
                app.write("q", 0, a, b)
                app.write("noise", 0, -a, -b)
        return cache.view("q")

    def compare(self, q, view, pos, policy, mask=None, **kwargs):
        result = attend(q, view, 0, positions=pos, policy=policy, mask=mask, **kwargs)
        data = view.materialize(0)
        out, lse, pairs = dense(q, data.keys, data.values, pos, policy, mask)
        np.testing.assert_allclose(result.output, out, atol=1.e-6, rtol=1.e-6)
        np.testing.assert_allclose(result.logsumexp, lse, atol=2.e-10, rtol=1.e-11)
        self.assertEqual(result.cost.visible_pairs, pairs)
        self.assertEqual(result.empty.tolist(), np.isneginf(lse).tolist())
        self.assertLessEqual(result.cost.largest_score_tile, len(q) * q.shape[1] * view.geometry.page_size)
        return result

    def test_grouped(self):
        for page, heads, groups in ((1, 1, 3), (7, 2, 3), (4, 4, 1), (32, 2, 2)):
            view = self.prepare(19, page, heads)
            q = self.random(6, heads * groups, 5)
            pos = np.asarray([18, 2, 3, 3, 15, 0])
            policy = Policy(slopes=alibi_slopes(q.shape[1]), window=7, sink=2, softcap=2)
            for split in (1, 3, 30):
                self.compare(q, view, pos, policy, split=split, query_tile=3)

    def test_mask(self):
        q = self.random(6, 4, 5)
        pos = np.asarray([0, 1, 4, 8, 12, 14])
        view = self.prepare(15, 2)
        for causal in (True, False):
            policy = Policy(causal=causal, window=3, sink=8, scale=1.25)
            for shape in ((15,), (6, 15), (6, 4, 1), (6, 4, 15), (1, 1, 1)):
                bias = self.random(*shape)
                enabled = bias > -.3
                self.compare(q, view, pos, policy, enabled, split=3)
                bias[~enabled] = -np.inf
                self.compare(q, view, pos, policy, bias)
        result = attend(q, view, 0, mask=np.zeros((6, 15), bool), split=2)
        self.assertTrue(result.empty.all())
        self.assertFalse(result.output.any())

    def test_decode(self):
        q = self.random(1, 4, 5)
        for dtype in ("f16", "bf16", "f32", "i8"):
            view = self.prepare(65, page=8, dtype=dtype)
            seen = view.pool.stats().bytes_read
            policy = Policy(window=4, sink=1)
            result = attend(q, view, 0, policy=policy)
            self.assertEqual(view.pool.stats().bytes_read - seen, 5 * view.geometry.token_bytes)
            self.assertEqual(result.cost.key_vectors, 10)
            self.compare(q, view, [64], policy)
            self.assertEqual(result.cost.evaluated_pairs, 20)

    def test_extreme(self):
        view = self.prepare(8)
        q = self.random(3, 4, 5) * np.float32(1e30)
        out = self.compare(q, view, [0, 1, 7], Policy(), split=4)
        self.assertTrue(np.isfinite(out.output).all())
        self.compare(q, view, [1, 2, 6], Policy(softcap=.5))

    def test_packing(self):
        with Cache(Geometry(1, 1, 3, 2, 4, "f32"), 6, vocab=50, context=16) as cache:
            cache.create("a")
            cache.create("b")
            with cache.begin({"b": [0] * 4}) as start:
                start.write_batch(0, self.random(4, 1, 3), self.random(4, 1, 2))
            with cache.begin({"b": [2], "a": [3] * 5}) as app:
                app.write_batch(0, self.random(6, 1, 3), self.random(6, 1, 2))
                q = self.random(6, 4, 3)
                output, costs = attend_batch(q, app, 0)
                self.assertEqual(set(costs), {"a", "b"})
                b = attend(q[:1], app.view("b"), 0).output
                a = attend(q[1:], app.view("a"), 0).output
                np.testing.assert_array_equal(output, np.concatenate((b, a)))

    def test_additive_overflow(self):
        with Cache(Geometry(1, 1, 1, 1, 1), 1, vocab=10, context=1) as cache:
            cache.create("a")
            with cache.begin({"a": [0]}) as txn:
                txn.write("a", 0, np.ones((1, 1, 1)), np.full((1, 1, 1), 7.0))
            q = np.full((1, 1, 1), -1e308)
            with self.assertRaises(NumericalError):
                attend(q, cache.view("a"), 0, mask=np.array([-1e308]))
            result = attend(q, cache.view("a"), 0, mask=np.array([-np.inf]))
            self.assertTrue(result.empty.all())

    def test_output_limit(self):
        with Cache(Geometry(1, 1, 1, 1, 1), 4, vocab=10, context=1) as cache:
            for name in "abcd":
                cache.create(name)
            q = np.ones((4, 1, 1))
            with cache.begin({name: [1] for name in cache.names}) as txn:
                txn.write_batch(0, q, q)
                with self.assertRaises(ResourceLimit):
                    attend_batch(q, txn, 0, output_limit=12)
                self.assertEqual(cache.pool.bytes_read, 0)
                out, _ = attend_batch(q, txn, 0, output_limit=48)
                np.testing.assert_array_equal(q, out)

    def test_bad_inputs(self):
        view = self.prepare(8)
        for kwargs in ({"positions": [-1]}, {"positions": [8]}, {"positions": [1.5]},
                       {"policy": Policy(slopes=(1,))}, {"mask": np.zeros((1, 3, 8))},
                       {"mask": np.full(8, np.inf)}, {"mask": np.array([1])}):
            with self.assertRaises(InvalidRequest):
                attend(self.random(1, 4, 5), view, 0, **kwargs)
        for kwargs in ({"score_limit": 1}, {"output_limit": 2}):
            with self.assertRaises(ResourceLimit):
                attend(self.random(1, 4, 5), view, 0, **kwargs)
        with self.assertRaises(InvalidRequest):
            attend(self.random(1, 3, 5), view, 0)
        with self.assertRaises(NumericalError):
            attend(np.full((1, 2, 5), np.nan), view, 0)


class RotaryTest(unittest.TestCase):
    def test_complex(self):
        rng = np.random.default_rng(12)
        pos = np.array([124, 77, 124, 0, 3, 9, 127, 4])
        for interleaved in (False, True):
            cfg = RotaryConfig(8, interleaved=interleaved)
            op = Rotary(cfg, 128, chunk=8, byte_limit=8 * 8 * 4 * 2)
            q = rng.normal(size=(8, 4, 12)).astype(np.float32)
            k = rng.normal(size=(8, 2, 10)).astype(np.float32)
            a, b = op.pair(q, k, pos, query_offset=2, key_offset=1)
            for result, x, start in ((a, q, 2), (b, k, 1)):
                np.testing.assert_array_equal(result[:, :, :start], x[:, :, :start])
                np.testing.assert_array_equal(result[:, :, start+8:], x[:, :, start+8:])
                for i in range(4):
                    first, second = ((start+2*i, start+2*i+1) if interleaved else (start+i, start+i+4))
                    phases = np.exp(1j * pos[:, None] / 10000 ** (i / 4))
                    target = (x[:, :, first] + 1j * x[:, :, second]) * phases
                    actual = result[:, :, first] + 1j * result[:, :, second]
                    np.testing.assert_allclose(actual, target, atol=4e-7, rtol=2e-7)
            self.assertLessEqual(op.resident_bytes, 512)
            op.angles([124])
            self.assertEqual(op.hits, 1)
            op.clear()
            self.assertEqual(op.resident_bytes, 0)

    def test_frequencies(self):
        raw = RotaryConfig(32).frequencies()
        np.testing.assert_allclose(RotaryConfig(32, kind="linear", factor=4).frequencies(), raw / 4)
        one = RotaryConfig(32, kind="dynamic", factor=2, original=4)
        np.testing.assert_array_equal(one.frequencies(3), raw)
        np.testing.assert_allclose(one.frequencies(8)[-1], raw[-1] / 3)
        yarn = RotaryConfig(32, kind="yarn", factor=4)
        self.assertAlmostEqual(yarn.magnitude, yarn_scale(4))
        self.assertAlmostEqual(yarn.frequencies()[0], raw[0])
        self.assertAlmostEqual(yarn.frequencies()[-1], raw[-1] / 4)
        self.assertAlmostEqual(yarn.logit_multiplier, 1.)
        params = dict(rope_type="llama3", low_freq_factor=1, high_freq_factor=4,
                      original_max_position_embeddings=2048, factor=8)
        llama = RotaryConfig.from_config({"rope_scaling": params}, 32)
        for base, result in zip(raw, llama.frequencies()):
            length = 2 * math.pi / base
            if length <= 512:
                expected = base
            elif length >= 2048:
                expected = base / 8
            else:
                t = (2048 / length - 1) / 3
                expected = base * t + base / 8 * (1 - t)
            self.assertAlmostEqual(result, expected)

    def test_invalid(self):
        for kwargs in ({"width": 5}, {"width": 4, "factor": 2}, {"width": 8, "beta_slow": 40}):
            with self.assertRaises(InvalidRequest):
                RotaryConfig(**kwargs)
        with self.assertRaises(InvalidModel):
            RotaryConfig.from_config({"rope_scaling": {"type": "llama3"}}, 16)
        with self.assertRaises(ResourceLimit):
            Rotary(RotaryConfig(8), 12, byte_limit=31)
        with self.assertRaises(InvalidRequest):
            Rotary(RotaryConfig(8), 12).apply(np.ones((1, 3, 2)), [2])
