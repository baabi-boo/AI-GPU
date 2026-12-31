# SPDX-License-Identifier: Apache-2.0
"""Exact value comparisons, CLI reports and bounded file exports."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
import subprocess
import sys

import numpy as np

import aigpu_drm.store as st
import aigpu_drm.tensor as t
from aigpu_drm.store.cli import main
from fixture import Case, values


class Values(Case):
    def test_metadata_and_bits(self):
        store = self.create()
        for i in range(2):
            fields = {"x": values(i), "z": np.array(complex(1.0, 1.0 + i)),
                      "signed_zero": np.array([(-1.)**i * 0.], np.float32),
                      "nan": np.array([0x7fc00132 + i], np.uint32).view(np.float32)}
            with t.Bundle.from_arrays(self.lease, fields) as group:
                store.capture(group)
        report = store.compare(1)
        self.assertEqual(report.changed, tuple(sorted(fields)))
        self.assertTrue(report.matching_metadata)
        self.assertFalse(report.matching_values)
        by_name = {row.name: row for row in report.fields}
        self.assertEqual(by_name["x"].different_values, 1)
        self.assertEqual(by_name["x"].different_bytes, 1)
        self.assertEqual(by_name["x"].first, (3, 4))
        self.assertEqual(by_name["signed_zero"].first, (0,))
        self.assertEqual(by_name["nan"].different_bytes, 1)
        self.assertEqual(by_name["z"].first, ())
        self.assertEqual(by_name["z"].after.aliases, tuple(sorted(fields)))
        self.assertEqual(report.compared_bytes, sum(a.nbytes for a in fields.values()))
        self.assertFalse(store.compare(1, 1).changed)
        self.assertEqual(store.compare(1, names="x").changed, ("x",))
        for bad in ([], ["x", "x"]):
            with self.assertRaises(ValueError):
                store.compare(1, names=bad)
        with self.assertRaises(KeyError):
            store.compare(1, names="unknown")
        with self.assertRaises(ValueError):
            store.compare(1, max_bytes=8)

    def test_optional_float_bits(self):
        store = self.create()
        plan = t.PackingPlan({"state": t.Layout((4,), t.Scalar.BF16)})
        raw = np.array([0, 0x8000, 0x7fc1, 0x7f80], dtype="<u2")
        for index in range(2):
            raw[2] += index
            with t.Bundle.from_plan(self.lease, plan, {"state": raw}, bits=True) as bundle:
                store.capture(bundle)
        diff = store.compare(1)
        self.assertEqual(diff.fields[0].first, (2,))
        with store.read() as snapshot:
            np.testing.assert_array_equal(snapshot.read("state", bits=True), raw)

    def test_unequal_shapes(self):
        s = self.create()
        for key, n in (("old", 1), ("new", 2)):
            fields = {"x": np.ones((n, 2), np.float32), key: np.arange(n), "z": np.array(17)}
            with t.Bundle.from_arrays(self.lease, fields) as group:
                s.capture(group)
        diff = s.compare(1)
        self.assertEqual(diff.changed, ("new", "old", "x", "z"))
        self.assertIsNone(diff.fields[0].before)
        self.assertIsNone(diff.fields[1].after)
        self.assertIsNone(diff.fields[2].different_values)
        self.assertTrue(diff.fields[3].matching_values)
        self.assertTrue(diff.fields[3].metadata_changed)
        self.assertEqual(diff.compared_bytes, 8)

    def test_reversed_alias(self):
        s = self.create()
        data = values(1)
        with t.Tensor.from_array(self.lease, data) as full, full[::-1] as backward:
            with t.Bundle(self.lease, {"a": full, "b": backward}) as group:
                s.capture(group, label="one")
                full.write(values(2))
                s.capture(group)
        diff = s.compare("one")
        first, second = diff.fields
        self.assertEqual(first.first, (3, 4))
        self.assertEqual(second.first, (8, 4))
        self.assertEqual(first.before.aliases, ("a", "b"))
        self.assertEqual(diff.compared_bytes, 2 * data.nbytes)


class Commands(Case):
    def invoke(self, *parts, root=None, expected=0):
        out, err = StringIO(), StringIO()
        argv = ["--library", str(self.runtime.path), str(root or self.path), *map(str, parts)]
        with redirect_stdout(out), redirect_stderr(err):
            result = main(argv)
        self.assertEqual(result, expected, (argv, out.getvalue(), err.getvalue()))
        if result:
            self.assertFalse(out.getvalue())
            return json.loads(err.getvalue())
        self.assertFalse(err.getvalue())
        return json.loads(out.getvalue())

    def test_commands(self):
        base = self.root / "base"
        delta = self.root / "delta"
        with self.image(1) as a, self.image(2) as b, b.since(a) as changes:
            base.write_bytes(a.encode())
            delta.write_bytes(changes.encode())
        self.assertEqual(self.invoke("create")["generation"], 0)
        self.assertEqual(self.invoke("append", base, "--expected", 0, "--full",
                                     "--label", "v1")["catalog"]["generation"], 1)
        self.assertIn("conflict", self.invoke("apply", delta, "--expected", 2, expected=3))
        self.invoke("apply", delta, "--expected", 1, "--label", "v2")
        self.assertEqual(self.invoke("show", "@v2")["fields"]["x"]["layout"]["shape"], [12, 256])
        self.assertEqual(self.invoke("audit")["pages"], 6)
        self.assertEqual(self.invoke("compare", "@v1", "2", "--field", "x")["changed"], ["x"])
        restored = self.root / "restored"
        self.invoke("export", restored, "@v1")
        self.assertEqual(restored.read_bytes(), base.read_bytes())
        stored = self.root / "as-stored"
        self.invoke("export", stored, "--stored")
        self.assertEqual(stored.read_bytes(), delta.read_bytes())
        self.invoke("export", restored, expected=1)
        self.assertEqual(restored.read_bytes(), base.read_bytes())
        self.invoke("export", self.path / "reserved", expected=1)
        self.assertFalse((self.path / "reserved").exists())
        packed = self.root / "packed"
        self.assertEqual(self.invoke("pack", packed, "--first", "@v2")["records"], 1)
        other = self.root / "imported"
        self.invoke("create", root=other)
        self.invoke("receive", packed, root=other)
        self.check(st.Store(self.runtime, other))
        self.invoke("resize", "--entries", 3, "--max-deltas", 3, "--bytes", 100000, "--generation", 2)
        self.invoke("compact", "2", "--generation", 3)
        self.assertEqual(self.invoke("list")["catalog"]["generation"], 4)
        self.assertEqual(self.invoke("collect")["orphans"], [])
        self.invoke("collect", "--remove", expected=1)
        self.assertEqual(self.invoke("collect", "--remove", "--generation", 4)["bytes"], 0)
        self.invoke("append", delta, "--expected", 2, expected=1)
        self.invoke("export", self.root / "missing", "@v1", expected=1)
        self.assertFalse((self.root / "missing").exists())

    def test_shell_entrypoint(self):
        store = self.create()
        self.fill(store, 2)
        cmd = [sys.executable, "-B", "-W", "error", "-m", "aigpu_drm.store",
               "--library", str(self.runtime.path), str(self.path), "list"]
        run = subprocess.run(cmd, capture_output=True, check=True, text=True, timeout=45,
                             env={**os.environ, "OPENBLAS_NUM_THREADS": "1"})
        self.assertFalse(run.stderr)
        self.assertEqual(json.loads(run.stdout)["catalog"]["generation"], 2)
