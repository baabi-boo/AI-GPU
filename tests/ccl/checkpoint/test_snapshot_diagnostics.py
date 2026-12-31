# SPDX-License-Identifier: Apache-2.0
"""Compare live publications across reordered, repartitioned and absent ranks."""

from fractions import Fraction
import json
from unittest.mock import patch

import numpy as np

import aigpu_ccl.checkpoint as v
import aigpu_ccl.managed as m
from aigpu_ccl.checkpoint import frames
from aigpu_drm.tensor import Scalar
from managed_case import schema
from vault_case import Local


def counters(report):
    return {field.name: field for field in report.fields}


class Diagnostics(Local):
    def image(self, values, size, vault, *, plan=None, axes=None, bits=False):
        self.start(size)
        if plan is None:
            plan = m.Placement.partition(schema(values), size, axes, root=size-1)
        self.save(plan, self.distribute(plan, values, bits=bits), vault=vault)
        return vault.snapshot()

    def pair(self, before, after):
        right = v.Vault.create(self.path / "right")
        return self.image(before, 2, self.vault), self.image(after, 3, right)

    def test_changes_and_field_rules(self):
        large = np.finfo(np.float64).max
        a = {
            "first": np.array([[1., 4.], [0., large]], "f8"),
            "second": np.array([-1, -2, 3], "i8"),
            "third": np.array(-0., "f4"),
            "label": np.array([False, False], "?"),
        }
        b = {
            "first": np.array([[1.5, 2.], [1., -large]], "f8"),
            "second": np.array([1, -2, 3], "i8"),
            "third": np.array(0., "f4"),
            "label": np.array([False, True], "?"),
        }
        left, right = self.pair(a, b)
        opts = {"third": v.Tolerance(signed_zero=True), "second": None}
        rules = v.Rules(v.Tolerance(relative=.5), fields=opts)
        opts["third"] = None
        result = left.compare(right, rules=rules)
        self.assertFalse(result.equal)
        self.assertFalse(result.passed)
        self.assertEqual(result.changed, 7)
        self.assertEqual(result.failures, 5)
        self.assertEqual(result.bytes, sum(sum(x != y for x, y in zip(
            a[key].tobytes(), b[key].tobytes(), strict=True)) for key in a))
        reports = counters(result)
        first = reports["first"]
        self.assertEqual(first.failures, 2)
        self.assertEqual(first.changed, 4)
        self.assertEqual(first.first, (1, 0))
        self.assertEqual(first.last, (1, 1))
        self.assertEqual(first.relative, Fraction(2))
        self.assertEqual(first.from_zero, 1)
        self.assertEqual(first.absolute, 2 * Fraction(large))
        self.assertEqual(first.samples[0].relative, None)
        self.assertEqual(first.samples[1].left, "7fefffffffffffff")
        self.assertEqual(first.samples[1].right, "ffefffffffffffff")
        self.assertEqual(first.samples[1].ulps, 2 * 0x7fefffffffffffff)
        self.assertEqual(first.samples[1].absolute, first.absolute)
        self.assertEqual(reports["second"].absolute, 2)
        self.assertEqual(reports["second"].relative, 2)
        self.assertIsNone(reports["second"].ulps)
        self.assertEqual(reports["third"].opposite_zeros, 1)
        self.assertEqual(reports["third"].samples[0].reason, "zero-sign")
        self.assertEqual(reports["third"].first, ())
        self.assertEqual(reports["label"].samples[0].reason, "bits")
        self.assertIsNone(reports["label"].absolute)
        record = result.as_dict()
        self.assertEqual(json.loads(result.json()), record)
        self.assertEqual(record["fields"][0]["absolute"]["numerator"], first.absolute)
        self.assertEqual(record["fields"][3]["first"], [])
        self.assertEqual(record["left"]["nonce"], left.entry.nonce.hex())
        self.assertEqual(record["right"]["ranks"], 3)
        self.assertEqual(record["io"], sum(i.bytes + j.bytes for i, j in result.reads))

    def test_special_equal_and_different(self):
        before = {"key": np.array([0x7fc00102, 0xff800000, 0], "<u4").view("<f4")}
        after = {"key": np.array([0x7fc00103, 0xff800000, 0x80000000], "<u4").view("<f4")}
        left, right = self.pair(before, after)
        strict = v.Rules(v.Tolerance())
        relaxed = v.Rules(v.Tolerance(equal_nan=True))
        equal = left.compare(left, rules=strict)
        self.assertTrue(equal.equal)
        self.assertFalse(equal.passed)
        self.assertEqual(equal.fields[0].nonfinite, 2)
        self.assertEqual(equal.fields[0].samples[0].reason, "nan")
        self.assertEqual(equal.fields[0].samples[0].left, "7fc00102")
        self.assertIsNone(equal.fields[0].samples[0].absolute)
        result = left.compare(right, rules=relaxed)
        self.assertFalse(result.equal)
        self.assertTrue(result.passed)
        self.assertEqual(result.fields[0].samples, ())
        self.assertEqual(result.fields[0].opposite_zeros, 1)
        self.assertEqual(left.compare(right).failures, 2)
        required = v.Rules(v.Tolerance(equal_nan=True), fields={"key": None})
        self.assertEqual(left.compare(right, rules=required).failures, 2)

    def test_raw_encodings(self):
        rng = np.random.default_rng(314)
        first, second, kinds = {}, {}, {}
        for index, scalar in enumerate(Scalar):
            name = f"x_{index:02}"
            dtype = scalar.bits
            width = scalar.width
            a = np.frombuffer(rng.bytes(24 * width), dtype).copy()
            b = a.copy()
            b.view(np.uint8)[3 * width] ^= 3
            b.view(np.uint8)[4 * width - 1] ^= 128
            b.view(np.uint8)[5 * width] ^= 9
            first[name], second[name] = a, b
            kinds[name] = scalar
        plan = m.Placement({key: m.Field.balanced((24,), kind, 2) for key, kind in kinds.items()})
        rev = plan.permute((1, 0))
        left = self.image(first, 2, self.vault, plan=plan, bits=True)
        right = self.image(second, 2, v.Vault.create(self.path / "other"), plan=rev, bits=True)
        report = left.compare(right)
        self.assertEqual(report.failures, 2 * len(Scalar))
        for field in report.fields:
            self.assertEqual(field.bytes, 3 if kinds[field.name].width > 1 else 2)
            self.assertEqual(field.first, (3,))
            self.assertEqual(field.last, (5,))
            self.assertEqual(field.failures, 2)
        self.assertRaisesRegex(ValueError, "exact bits", left.compare, right,
                               rules=v.Rules(fields={"x_00": v.Tolerance()}))
        self.assertRaisesRegex(ValueError, "no checkpoint", left.compare, right,
                               rules=v.Rules(fields={"missing": None}))

    def test_global_sample_order_and_tiles(self):
        shape = (34, 491)
        before = np.zeros(shape, "c16")
        after = np.ones_like(before) + 2j
        after[0, 2] = 2j
        after[8, 33] = 0j
        after[8, 34] = np.inf
        left, right = self.pair({"z": before}, {"z": after})
        placements = [
            m.Placement({"z": m.Field.owner(shape, "c16", 4, root=2)}),
            m.Placement({"z": m.Field.balanced(shape, "c16", 5, axis=1)}).permute((4, 2, 0, 1, 3)),
            m.Placement({"z": m.Field.balanced(shape, "c16", 6)}).permute((4, 2, 0, 1, 5, 3)),
        ]
        observed = []
        for layout in placements:
            report = left.compare(right, placement=layout, rules=v.Rules(v.Tolerance(), samples=7))
            self.assertEqual(report.reads, tuple(zip(
                self.vault.estimate(layout), right.vault.estimate(layout), strict=True)))
            field, = report.fields
            self.assertEqual(field.elements, after.size)
            self.assertEqual(field.failures, after.size - 1)
            self.assertEqual(field.failed_components, 2 * after.size - 4)
            self.assertEqual(field.nonfinite, 1)
            self.assertEqual(field.absolute, 2)
            self.assertEqual(field.first, (0, 0))
            self.assertEqual(field.last, (33, 490))
            self.assertEqual([item.position for item in field.samples], [(0, k) for k in range(7)])
            self.assertEqual([item.component for item in field.samples], [0, 0, 1, 0, 0, 0, 0])
            observed.append(field)
        self.assertEqual(observed, [observed[0]] * len(observed))
        quiet = left.compare(right, rules=v.Rules(samples=0))
        self.assertEqual(quiet.fields[0].samples, ())
        self.assertEqual(quiet.fields[0].first, (0, 0))

    def test_budget_and_damage(self):
        data = {"x": np.arange(333, dtype="u8")}
        left, right = self.pair(data, data)
        peak = left.compare(right).arrays
        self.assertTrue(left.compare(right, budget=m.Budget(arrays=peak)).passed)
        with patch.object(frames.Reader, "read", side_effect=AssertionError("read before admission")):
            self.assertRaisesRegex(ValueError, "logical array bytes", left.compare, right,
                                   budget=m.Budget(arrays=peak - 1))
        self.assertRaises(TypeError, left.compare, self.vault)
        self.assertRaises(TypeError, left.compare, right, rules=v.Tolerance())
        changed = right.vault.path / list(right.entry.files())[1]
        region = changed.read_bytes()
        changed.write_bytes(region[:-1] + bytes((region[-1] ^ 1,)))
        self.assertRaises(v.Corrupt, left.compare, right)

    def test_legacy_bit_comparison(self):
        values, plan, _, _ = self.publish()
        values["gain"][1] = 0.
        values["dense"][7, 0] += 1.
        self.save(plan, self.distribute(plan, values), expected=1)
        recorded = self.vault.compare(1)
        result = self.vault.snapshot(1).compare(self.vault.snapshot())
        self.assertEqual((recorded.changed, recorded.bytes), (result.changed, result.bytes))
        for first, second in zip(recorded.fields, result.fields, strict=True):
            self.assertEqual(first.changed, second.failures)
            self.assertEqual((first.first, first.last), (second.first, second.last))

    def test_wrong_schema(self):
        left, right = self.pair({"x": np.arange(2, dtype="u8")}, {"x": np.arange(2, dtype="i8")})
        self.assertRaises(ValueError, left.compare, right)
