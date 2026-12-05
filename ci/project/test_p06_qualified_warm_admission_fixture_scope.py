# SPDX-License-Identifier: Apache-2.0
"""The explicit warm test fixture is distinct from live source projection."""

import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import p06_frozen_packet_sources_test_fixture as frozen
import test_p06_counter_qualification_admission as counter_tests
from test_p06_qualified_warm_admission import WarmAdmissionInputs, ROOT, admission, contract


class WarmAdmissionFixtureScopeTests(unittest.TestCase):
    def test_explicit_warm_validates_its_rows_and_keeps_current_reader_roles(self):
        with tempfile.TemporaryDirectory(prefix="explicit-warm-fixture-") as directory:
            with mock.patch.object(counter_tests, "source_body",
                                   side_effect=AssertionError("explicit warm fixture must not read mixed inputs")), \
                    mock.patch.object(frozen, "stage_inputs_for_synthetic_packet",
                                      wraps=frozen.stage_inputs_for_synthetic_packet) as stage:
                inputs = WarmAdmissionInputs(directory, synthetic_profile="warm")
            self.assertEqual([call.args[0] for call in stage.call_args_list], ["warm", "counter"])
            measured = inputs.warm_proof["measurement_sources"]
            older = {row["path"]: row for row in inputs.proof["measurement_sources"]}
            self.assertEqual(len(measured), 69)
            self.assertEqual({r["path"] for r in measured if r != older[r["path"]]},
                             {contract.CHANGED_SOURCE})
            for row in measured:
                with self.subTest(measurement=row["path"]):
                    body = (inputs.source / row["path"]).read_bytes()
                    self.assertEqual((len(body), hashlib.sha256(body).hexdigest()),
                                     (row["size_bytes"], row["sha256"]))
            protected = {row["path"] for row in inputs.helpers + admission.prerequisite_input_rows(inputs.warm_proof)}
            self.assertIn("ci/gen_config.py", protected & older.keys())
            self.assertIn(contract.historical.SOURCE_PROOF_PATH, protected)
            self.assertIn(contract.SOURCE_PROOF_PATH, protected)
            for name in protected:
                with self.subTest(protected=name):
                    self.assertEqual((inputs.source / name).read_bytes(), (ROOT / name).read_bytes())

    def test_default_warm_keeps_inherited_and_live_warm_copies(self):
        with tempfile.TemporaryDirectory(prefix="default-warm-fixture-") as directory:
            with mock.patch.object(frozen, "stage_inputs_for_synthetic_packet",
                                   side_effect=AssertionError("default warm fixture must not freeze inputs")):
                inputs = WarmAdmissionInputs(directory)
                for row in inputs.warm_proof["measurement_sources"]:
                    name = row["path"]
                    with self.subTest(path=name):
                        self.assertEqual((inputs.source / name).read_bytes(), (ROOT / name).read_bytes())

    def test_explicit_warm_never_falls_back_if_loader_returns_no_data(self):
        with tempfile.TemporaryDirectory(prefix="warm-missing-stage-") as directory:
            with mock.patch.object(frozen, "stage_inputs_for_synthetic_packet", return_value=None):
                with self.assertRaisesRegex(ValueError, "synthetic warm measurements were not staged"):
                    WarmAdmissionInputs(directory, synthetic_profile="warm")
            self.assertFalse((Path(directory) / "source").exists())

    def test_rejects_wrong_profile_and_different_measured_helper_before_staging(self):
        for profile in ("counter", "", False, 1):
            with self.subTest(profile=profile):
                with tempfile.TemporaryDirectory(prefix="wrong-warm-profile-") as directory:
                    with self.assertRaisesRegex(ValueError, "explicit synthetic warm admission profile"):
                        WarmAdmissionInputs(directory, synthetic_profile=profile)
                    self.assertFalse((Path(directory) / "source").exists())

        helper = "ci/gen_config.py"
        real_stage = frozen.stage_inputs_for_synthetic_packet

        def changed_reader(profile, measured, protected, read_current):
            self.assertEqual(profile, "warm")
            self.assertIn(helper, protected)
            self.assertIn(helper, {row["path"] for row in measured})

            def read_modified(name):
                body = read_current(name)
                return body + b"\nchanged\n" if name == helper else body

            return real_stage(profile, measured, protected, read_modified)

        with tempfile.TemporaryDirectory(prefix="wrong-warm-helper-") as directory:
            with mock.patch.object(frozen, "stage_inputs_for_synthetic_packet", side_effect=changed_reader):
                with self.assertRaisesRegex(
                        ValueError, "current helper differs from historical measurement input: ci/gen_config.py"):
                    WarmAdmissionInputs(directory, synthetic_profile="warm")
            self.assertFalse((Path(directory) / "source").exists())


if __name__ == "__main__":
    unittest.main()
