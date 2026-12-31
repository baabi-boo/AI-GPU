# SPDX-License-Identifier: Apache-2.0
"""Weight orientation, activation-aware fitting and source-to-device arithmetic gates."""

from dataclasses import replace
from itertools import product
import json
import unittest

import numpy as np

from aigpu_cc import ArithmeticFault, Builder, InvalidIR, Tensor, TensorType, loads, dumps, reference
from aigpu_cc import rv64, sparse
from aigpu_cc.passes import CapacityError
from aigpu_cc.simt import WarpPolicy


def trainable(dtype="fp16", *, sparse_weights=False):
    """A small basis admits exact refits on affine sequences of features."""
    b = Builder("projection")
    x = b.input("x", (4, 7), dtype)
    raw = np.array([[2, 1, 2, 3, 4, 5, 0], [7, 6, 5, 4, 1, 0, 3]])
    if sparse_weights:
        raw[:, 2:4] = 0
    weights = b.constant("w", Tensor.from_array(raw, dtype=dtype, layout="column"))
    z = b.op("copy", x, name="rows")
    result = b.op("matmul", z, weights, name="product", transpose_b=True)
    graph = b.finish(result)
    samples = tuple({"x": Tensor.from_array(np.arange(28).reshape(4, 7)+j, dtype=dtype)}
                    for j in (0, 3))
    return sparse.Projection.find(graph), samples


class MatrixView(unittest.TestCase):
    def test_all_orientations_and_post_ops(self):
        matrix = np.array([[1, 2, 0, 0, 3], [0, 2, 0, 3, 2], [0, 0, 1, -1, 0]])
        rows = np.arange(2*4*5).reshape(2, 4, 5)-10
        for right, ta, tb in product((False, True), repeat=3):
            left = rows if right else matrix
            other = matrix if right else rows
            left = left.swapaxes(-1, -2) if ta else left
            other = other if tb else other.swapaxes(-1, -2)
            active = left if right else other
            weight = other if right else left
            graph = Builder()
            # Deliberately collide with the default generated names.
            x = graph.input("sparse_values_0", active.shape, "i8", "column")
            w = graph.constant("sparse_masks_1", Tensor.from_array(weight, dtype="i8", layout="column"))
            bias = graph.constant("bias", Tensor.from_array(
                np.arange(3 if right else 4)-2, dtype="i32"))
            args = (x, w) if right else (w, x)
            op = graph.op("matmul", *args, bias, transpose_a=ta, transpose_b=tb,
                          activation="relu", name="fc")
            source = graph.finish(op)
            p = sparse.Projection.find(source, side="right" if right else "left")
            converted = p.compress()
            data = {x: Tensor.from_array(active, graph.type(x))}
            np.testing.assert_array_equal(p.matrix.array(), matrix)
            np.testing.assert_array_equal(p.vectors(data[x]).array(), rows)
            expected = reference.evaluate(source, data)
            self.assertEqual(reference.evaluate(converted.graph, data), expected)
            self.assertEqual(loads(dumps(converted.graph)), converted.graph)
            self.assertEqual(converted.graph.outputs, source.outputs)
            self.assertNotIn(w, converted.graph.values)
            self.assertEqual(converted.graph.values[op].inputs[:2], ("sparse_values_2", "sparse_masks_2"))
            self.assertEqual(converted.graph.values[op].options["transpose_out"], right)
            self.assertEqual(p.fixed(converted.packed.masks), replace(converted, mode="fixed"))

    def test_retain_existing_weight_users(self):
        p, feeds = trainable(sparse_weights=True)
        graph = replace(p.graph, outputs=("product", "w"))
        converted = sparse.Projection.find(graph).compress(layout="column")
        self.assertEqual(converted.bytes_saved, -converted.packed.geometry.nbytes)
        self.assertTrue(converted.describe()["weight_retained"])
        self.assertEqual(reference.evaluate(converted.graph, feeds[0]), reference.evaluate(graph, feeds[0]))
        report = rv64.assess_sparse(converted, feeds, policy=rv64.SparsePolicy(require_saving=True))
        self.assertFalse(report.passed)
        with self.assertRaisesRegex(CapacityError, "constant"):
            report.checked_graph()

    def test_invalid_projection(self):
        p, data = trainable()
        for kwargs in ({"side": "left"}, {"node": "rows"}, {"node": "absent"}, {"side": "both"}):
            with self.assertRaises(InvalidIR):
                sparse.Projection.find(p.graph, **kwargs)
        with self.assertRaises(InvalidIR):
            sparse.Projection.find(replace(p.graph, outputs=("w",)))
        with self.assertRaises(InvalidIR):
            p.fit((p.matrix,))
        with self.assertRaises(ArithmeticFault):
            p.compress()
        with self.assertRaisesRegex(InvalidIR, "exact"):
            replace(p.compress(mode="magnitude"), mode="exact")
        with self.assertRaises(InvalidIR):
            replace(p.fit((data[0]["x"],)), fit=None)


class Calibration(unittest.TestCase):
    def test_exhaustive_masks_against_independent_dense_products(self):
        rng = np.random.default_rng(83)
        x = rng.integers(-12, 13, (9, 11))
        w = rng.integers(-40, 41, (7, 11))
        fit = sparse.calibrate(Tensor.from_array(w, dtype="i8"), (Tensor.from_array(x, dtype="i8"),))
        target = 0.
        for output, row in enumerate(w):
            for group in range(3):
                cols = slice(4*group, 4*group+4)
                block = row[cols]

                def objective(pattern):
                    retained = np.zeros(len(block))
                    indices = [i for i in range(len(block)) if pattern & (1 << i)]
                    retained[indices] = block[indices]
                    errors = x[:, cols] @ (block-retained)
                    return np.sum(errors**2)

                best = min(sparse.alternatives(len(block)), key=objective)
                self.assertEqual(fit.packed.masks.array()[output, group], best)
                target += objective(best)
        self.assertEqual(fit.selected_error, target)
        self.assertLessEqual(fit.fitted_error, fit.magnitude_error)
        self.assertEqual(fit.refitted_groups, 0)

    def test_refits_rescore_storage_precision(self):
        rng = np.random.default_rng(934)
        for dtype in ("fp16", "bf16", "u8", "i8"):
            low = 0 if dtype == "u8" else -127
            w = Tensor.from_array(rng.integers(low, 120, size=(3, 7)), dtype=dtype)
            sample = Tensor.from_array(rng.integers(low, 120, size=(1, 11, 7)), dtype=dtype)
            fit = sparse.calibrate(w, (sample,), policy=sparse.FitPolicy(True, .00001))
            d = w.array().astype(np.float64)-fit.packed.unpack().array()
            errors = []
            for begin in (0, 4):
                part = slice(begin, begin+4)
                errors.extend(np.square(sample.array()[0, :, part] @ d[:, part].T).ravel())
            self.assertAlmostEqual(fit.fitted_error, sum(errors), delta=1.e-5)
            self.assertLessEqual(fit.fitted_error, fit.selected_error)
            self.assertLessEqual(fit.selected_error, fit.magnitude_error)

    def test_selected_and_refitted(self):
        for dtype in ("fp16", "bf16", "u8", "i8"):
            p, samples = trainable(dtype)
            first, second = (data["x"] for data in samples)
            fitted = p.fit((first,), policy=sparse.FitPolicy(refit=True))
            self.assertEqual(fitted.fit.local_rms, 0.)
            self.assertEqual(fitted.fit.refitted_groups, 2)
            self.assertGreater(fitted.fit.selected_error, 0)
            self.assertEqual(fitted.bytes_saved, 2 if dtype.endswith("8") else 8)
            self.assertEqual(reference.evaluate(fitted.graph, {"x": second}),
                             reference.evaluate(p.graph, {"x": second}))

    def test_rank_deficient_cases_and_ties(self):
        source = Tensor.from_array([[1., 3., 7., -1., 0.]], dtype="fp16")
        policy = sparse.FitPolicy(True)
        zero = Tensor.splat(TensorType((3, 5), "fp16"), 0)
        result = sparse.calibrate(source, (zero,), policy=policy)
        self.assertEqual(result.refitted_groups, 0)
        self.assertEqual(result.packed.masks.data, bytes([3, 3]))
        repeated = Tensor.splat(zero.type, 1)
        fitted = sparse.calibrate(source, (repeated,), policy=policy)
        self.assertEqual(fitted.fitted_error, 0.)
        self.assertEqual(fitted.packed.unpack().array().sum(), 10.)

    def test_limits(self):
        p, feeds = trainable()
        t = feeds[0]["x"]
        for policy in (sparse.FitPolicy(max_vectors=3), sparse.FitPolicy(max_elements=41),
                       sparse.FitPolicy(max_work=10)):
            with self.assertRaises(InvalidIR):
                p.fit((t,), policy=policy)
        for bad in ({"ridge": .2}, {"ridge": np.inf, "refit": True}, {"refit": 1}):
            with self.assertRaises(InvalidIR):
                sparse.FitPolicy(**bad)
        with self.assertRaises(ArithmeticFault):
            sparse.calibrate(p.matrix, (Tensor.splat(t.type, np.inf),))


class Qualification(unittest.TestCase):
    def test_holdout_gate_and_reconstruction(self):
        p, samples = trainable()
        opts = rv64.Options(block=8, sparse=WarpPolicy(staging="direct"))
        kwargs = dict(fit=sparse.FitPolicy(True), options=opts, validation=samples[1:])
        result = rv64.select_sparse(p, samples[:1], **kwargs)
        self.assertTrue(result.passed)
        self.assertEqual(len(result.validation), 1)
        self.assertEqual(result.checked_graph(), result.conversion.graph)
        self.assertTrue(result.validation[0].scheduled[0].exact)
        self.assertEqual(result.training[0].matrices, 1)
        replay = rv64.verify_sparse(p, samples[:1], expected_sha256=result.digest(), **kwargs)
        self.assertEqual(replay.digest(), result.digest())
        with self.assertRaisesRegex(InvalidIR, "digest"):
            rv64.verify_sparse(p, samples[:1], expected_sha256="0"*64, **kwargs)
        with self.assertRaisesRegex(InvalidIR, "also occurs"):
            rv64.select_sparse(p, samples, **kwargs)
        with self.assertRaisesRegex(CapacityError, "input corpus"):
            rv64.select_sparse(p, samples, policy=rv64.SparsePolicy(max_input_bytes=50))

    def test_reject_bad_holdout_despite_perfect_fit(self):
        p, samples = trainable()
        data = {"x": Tensor.from_array(np.eye(4, 7), dtype="fp16")}
        result = rv64.select_sparse(p, samples[:1], fit=sparse.FitPolicy(True), validation=(data,))
        self.assertTrue(result.training[0].passed)
        self.assertFalse(result.validation[0].passed)
        self.assertFalse(result.passed)
        with self.assertRaises(rv64.Mismatch):
            result.checked_graph()
        record = json.loads(json.dumps(result.describe()))
        self.assertFalse(record["validation"][0]["converted_tensor_ir"][0]["passed"])
        self.assertIn("candidate_sha256", record["validation"][0]["scheduled_host_replay"][0])

    def test_absolute_tolerance_does_not_relax_integer_results(self):
        for dtype in ("i8", "fp16"):
            p, samples = trainable(dtype)
            choice = p.compress(mode="magnitude")
            result = rv64.assess_sparse(choice, samples, policy=rv64.SparsePolicy(rv64.Tolerance(atol=1e8)))
            self.assertEqual(result.passed, dtype == "fp16")
