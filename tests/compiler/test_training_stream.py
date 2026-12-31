# SPDX-License-Identifier: Apache-2.0
"""Dataset alignment, execution evidence and learned model exports."""

import hashlib
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, rv64, training as tr
from aigpu_cc.frontend import read_checkpoint, write_checkpoint
from aigpu_cc.ir import TensorType
from aigpu_cc.ir.codec import encode_json
from aigpu_cc.reference import evaluate
from aigpu_cc.training.data import signature
from test_training import feed, init, linear
from test_training_simx import fit


def dataset(program, count=7):
    values = np.arange(count)
    return {
        "samples": Tensor.from_array(np.stack((values, -values), axis=1), dtype="fp16"),
        "target": Tensor.from_array(values[:, None], dtype="fp32"),
        "penalty": Tensor.splat(program.batch_types["penalty"], 0.),
    }


def make_bank():
    p, start, _ = fit()
    return p, start, tr.Dataset(p, dataset(p), shared=["penalty"])


class Sampling(unittest.TestCase):
    def test_wrap_and_drop(self):
        for tail, expected in (
            ("drop", [[0, 1], [2, 3], [0, 1], [2, 3]]),
            ("wrap", [[0, 1], [2, 3], [4, 0], [1, 2]]),
        ):
            policy = tr.Sampling(tail=tail)
            rows = list(policy.indices(5, 2, batches=4))
            self.assertEqual([item.tolist() for item in rows], expected)
            self.assertFalse(rows[0].flags.writeable)

    def test_seeded_random_access(self):
        for tail in ("drop", "wrap"):
            policy = tr.Sampling(275, tail)
            rows = np.asarray(list(policy.indices(13, 4, batches=25)))
            for i in (0, 3, 13, 19, 24):
                rest = np.asarray(list(policy.indices(13, 4, attempt=i, batches=25-i)))
                np.testing.assert_array_equal(rest, rows[i:])
            if tail == "wrap":
                for i in range(7):
                    one = rows.flatten()[13*i:13*(i+1)]
                    np.testing.assert_array_equal(np.sort(one), np.arange(13))

    def test_shard_load_alignment(self):
        p, state, d = make_bank()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "dataset"
            write_checkpoint(path, d.data, max_shard_bytes=32)
            with self.assertRaisesRegex(InvalidIR, "exceed"):
                tr.Dataset.read(p, path, shared=d.shared, max_bytes=d.nbytes-1)
            clone = tr.Dataset.read(p, path, shared=d.shared, max_bytes=d.nbytes)
            self.assertEqual(d, clone)
        stream = d.batches(state, 5, sampling=tr.Sampling(7, "wrap"))
        for inputs, rows in zip(stream, stream.indices(), strict=True):
            self.assertIs(inputs["penalty"], d.data["penalty"])
            np.testing.assert_array_equal(inputs["samples"].array()[:, 0], rows)
            np.testing.assert_array_equal(inputs["target"].array()[:, 0], rows)

    def test_layout_and_opaque_words(self):
        b = Builder()
        x = b.input("x", (2, 3), "bf16", "column")
        w = b.input("w", (2, 3))
        loss = tr.regression(b, x, w)
        p = tr.Program(b.finish(loss), tr.Recipe(loss, [tr.Group(w, tr.Schedule(.1))]))
        words = np.array([[1, 2, 3], [0x7f81, 0xff82, 0x8000], [6, 5, 4]], dtype="<u2")
        spec = TensorType((3, 3), "bf16", "column")
        bank = tr.Dataset(p, {"x": Tensor(spec, words.T.tobytes())})
        gathered = bank.gather([2, 1])["x"]
        self.assertEqual(gathered.type, b.type(x))
        self.assertEqual(gathered.data, words[[2, 1]].T.tobytes())

    def test_cursor_mismatch(self):
        p, state, d = make_bank()
        stream = d.batches(state, 4)
        after = p.run(state, next(iter(stream))).state
        with TemporaryDirectory() as root:
            dest = Path(root) / "train"
            with self.assertRaisesRegex(InvalidIR, "cursor"):
                tr.train(p, after, stream, tr.Reference(), dest)
            self.assertFalse(dest.exists())

    def test_dataset_errors(self):
        p, state, d = make_bank()
        for indices in ([1], [1, -1], [1, 7], [0., 1.], [[0, 1]]):
            with self.assertRaises(InvalidIR):
                d.gather(indices)
        for operation in (
            lambda: tr.Dataset(p, d.data),
            lambda: tr.Dataset(p, d.data, shared=["typo"]),
            lambda: tr.Dataset(p, d.data, shared=d.shared, max_bytes=d.nbytes-1),
            lambda: tr.Dataset(p, dataset(p, 1), shared=d.shared),
            lambda: d.batches(state, 0), lambda: tr.Sampling(-1), lambda: tr.Sampling(None, "pad"),
        ):
            with self.assertRaises(InvalidIR):
                operation()


class Segment(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "run"
        self.p, self.state, self.batch = fit()

    def train(self, batches, **options):
        return tr.train(self.p, self.state, batches, tr.Reference(), self.out, **options)

    def replay(self, batches, digest, **options):
        return tr.replay(self.p, self.state, batches, self.out,
                         expected_sha256=digest, **options)

    def test_replay_and_gates(self):
        batches = [self.batch]*4
        segment = self.train(batches)
        self.assertEqual(self.replay(batches, segment.digest), segment)
        self.assertEqual(segment.record()["cost"], segment.cost.describe())
        progress = segment.progress
        self.assertEqual(progress.updates, 2)
        self.assertEqual(progress.best.step, 2)
        self.assertAlmostEqual(progress.losses[0], 1.)
        self.assertTrue(tr.Criteria(2, 0, 1., .05, .91, require_boundary=True).check(progress).passed)
        fail = tr.Criteria(3, 0, .5, .12, .8, 0.).check(progress)
        self.assertEqual(len(fail.violations), 5)
        with self.assertRaisesRegex(ArithmeticError, "unavailable"):
            fail.require()
        with self.assertRaises(FileExistsError):
            self.train(batches)

    def test_missing_measurement_and_dropped_prefix(self):
        after = self.p.run(self.state, self.batch).state
        batches = [self.batch]*2
        result = tr.train(self.p, after, batches, tr.Reference(), self.out)
        progress = result.progress
        self.assertEqual(progress.updates, 1)
        self.assertIsNone(progress.windows[0].loss)
        self.assertEqual(progress.losses, ())
        verdict = tr.Criteria(min_loss_drop=.0, max_last_loss=2., require_boundary=True).check(progress)
        self.assertEqual(len(verdict.violations), 3)
        invalid = {**self.batch, "penalty": Tensor.splat(self.batch["penalty"].type, math.inf)}
        bad = tr.train(self.p, after, [invalid], tr.Reference(), self.out / "discarded")
        self.assertEqual(bad.progress.discarded, 2)
        self.assertEqual(bad.progress.skipped, 1)

    def test_stream_resume_matches_single_segment(self):
        _, _, bank = make_bank()
        policy = tr.Sampling(55, "wrap")
        running = bank.batches(self.state, 6, sampling=policy)
        straight = self.train(running)
        self.assertEqual(self.replay(running, straight.digest).state, straight.state)
        first = tr.train(self.p, self.state, bank.batches(self.state, 3, sampling=policy),
                         tr.Reference(), Path(self.tmp.name) / "first")
        resumed = self.p.read(Path(self.tmp.name) / "first/final")
        second = tr.train(self.p, resumed, bank.batches(resumed, 3, sampling=policy),
                          tr.Reference(), Path(self.tmp.name) / "second")
        self.assertEqual(resumed, first.state)
        self.assertEqual(second.state, straight.state)

    def test_history_mismatch(self):
        segment = self.train([self.batch])
        with self.assertRaisesRegex(InvalidIR, "pinned"):
            self.replay([self.batch], "f"*64)
        altered = {**self.batch, "penalty": Tensor.splat(self.batch["penalty"].type, .5)}
        with self.assertRaisesRegex(InvalidIR, "attempt 0"):
            self.replay([altered], segment.digest)
        data = segment.record()
        data["history"][0]["transition"]["loss"] = 4.
        corrupted = encode_json(data)
        (self.out / "training.json").write_bytes(corrupted)
        with self.assertRaisesRegex(InvalidIR, "attempt 0"):
            self.replay([self.batch], hashlib.sha256(corrupted).hexdigest())

    def test_state_mismatch_and_extra_files(self):
        segment = self.train([self.batch])
        (self.out / "final").rename(Path(self.tmp.name) / "prior")
        self.state.write(self.out / "final")
        with self.assertRaisesRegex(InvalidIR, "pinned"):
            self.replay([self.batch], segment.digest)
        (self.out / "other").write_text("unexpected")
        with self.assertRaisesRegex(InvalidIR, "unexpected"):
            self.replay([self.batch], segment.digest)

    def test_preflight_before_execution(self):
        cost = tr.RunBudget().admit(self.p, 3)
        good = [self.batch]*3
        for data, budget in (
            (good, tr.RunBudget(max_attempts=2)), (good, tr.RunBudget(max_batch_bytes=cost.batch_bytes-1)),
            (good, tr.RunBudget(max_work=cost.work-1)), (good, tr.RunBudget(max_manifest_bytes=1)),
            ([self.batch, {}], tr.RunBudget()), ([], tr.RunBudget()),
        ):
            with patch.object(tr.Reference, "execute", side_effect=AssertionError), self.assertRaises(InvalidIR):
                self.train(data, budget=budget)
            self.assertFalse(self.out.exists())

    def test_failure_has_no_completion(self):
        with patch.object(tr.Reference, "execute", side_effect=ArithmeticError), self.assertRaises(ArithmeticError):
            self.train([self.batch])
        self.assertTrue(self.out.exists())
        self.assertFalse((self.out / "training.json").exists())
        with self.assertRaisesRegex(InvalidIR, "incomplete"):
            self.replay([self.batch], "0"*64)
        with self.assertRaisesRegex(InvalidIR, "native"):
            self.replay([self.batch], "0"*64, compare=rv64.Tolerance())

    def test_bad_bounds(self):
        for options in (dict(max_skips=-1), dict(max_gradient_norm=math.inf),
                        dict(min_loss_drop=math.nan), dict(require_boundary=1)):
            with self.assertRaises(InvalidIR):
                tr.Criteria(**options)


class Model(unittest.TestCase):
    def test_freeze_mixed_and_export_master(self):
        p, state, batch = fit()
        state = p.run(p.run(state, batch).state, batch).state
        inference = tr.freeze(p, state, outputs="prediction")
        self.assertEqual([i.name for i in inference.inputs], ["samples"])
        y = evaluate(inference, {"samples": batch["samples"]})
        self.assertEqual(y["prediction"], p.run(state, batch).outputs["prediction"])
        with TemporaryDirectory() as tmp:
            for master in (False, True):
                path = Path(tmp) / str(master)
                tr.export_weights(state, path, masters=master)
                value = state.slots["weights"]["master" if master else "parameter"]
                stored = read_checkpoint(signature({"weights": value.type}), path)
                self.assertEqual(stored["weights"], value)
        with self.assertRaisesRegex(InvalidIR, "public"):
            tr.freeze(p, state, outputs="weights")

    def test_warm_start_copies_masters(self):
        p = linear(shape=(2, 2), dtype="fp16", rate=.0001)
        destination = linear(tr.AdamW(), dtype="fp32", shape=(2, 2), layout="column")
        a = init(p, np.full((2, 2), 1.))
        state = p.run(a, feed(p, np.ones((2, 2)))).state
        result = tr.warm_start(destination, state)
        rounded = tr.warm_start(destination, state, masters=False)
        master = state.slots["weight"]["master"]
        np.testing.assert_array_equal(result.parameters["weight"].array(), master.array())
        self.assertNotEqual(result, rounded)
        self.assertEqual(result.clock.steps, 0)
        self.assertEqual(result.slots["weight"]["mean"].array().sum(), 0.)
        with self.assertRaisesRegex(InvalidIR, "partition"):
            tr.warm_start(p, state, bindings={})
        reset = tr.warm_start(p, state, bindings={}, fresh=a.parameters)
        self.assertEqual(reset, a)

    def test_checkpoint_averaging(self):
        p = linear(tr.Lion(), shape=())
        states = [init(p, value) for value in (1.e25, .75, -1.e25)]
        result = tr.average(p, states)
        self.assertEqual(float(result.parameters["weight"].array()), .25)
        other = tr.average(p, states, weights=[0., .1, 0.])
        self.assertEqual(other, states[1])
        for weights in ([1.], [0., 0., 0.], [1., 1., -1.], [math.inf]*3):
            with self.assertRaises(InvalidIR):
                tr.average(p, states, weights=weights)
        with self.assertRaisesRegex(InvalidIR, "byte"):
            tr.average(p, states, max_bytes=p.state_bytes*2)

    def test_chunked_drift(self):
        p = linear(tr.AdamW(), dtype="bf16", shape=(2, 3), layout="column")
        first = init(p, [[1., 0., 3.], [1., 2., 3.]])
        second = init(p, [[1., -0., 7.], [1., 2., 3.]])
        diffs = tr.changes(first, second, include_optimizer=True, chunk=2)
        self.assertEqual(len(diffs), 4)
        for item in diffs[:2]:
            self.assertEqual(item.maximum_index, (0, 2))
            self.assertEqual((item.before, item.after, item.l2), (3., 7., 4.))
            self.assertEqual((item.different_words, item.different_values), (2, 1))
            self.assertAlmostEqual(item.relative_l2, 4./math.sqrt(24.))
            self.assertGreater(item.cosine, 0.)
        self.assertIsNone(diffs[-1].relative_l2)
        self.assertIsNone(diffs[-1].cosine)
