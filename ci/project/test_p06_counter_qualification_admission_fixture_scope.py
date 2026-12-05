# SPDX-License-Identifier: Apache-2.0
"""Explicit temporary counter profiles cannot change live read sources."""

import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import p06_frozen_packet_sources_test_fixture as frozen
from test_p06_counter_qualification_admission import AdmissionInputs, ROOT, contract, source_body


class CounterAdmissionFixtureScopeTests(unittest.TestCase):
    def test_explicit_counter_stages_pinned_measurements_and_current_roles(self):
        with tempfile.TemporaryDirectory(prefix="explicit-counter-fixture-") as directory:
            inputs = AdmissionInputs(directory, synthetic_profile="counter")
            measured = inputs.proof["measurement_sources"]
            self.assertEqual(len(measured), 69)
            for row in measured:
                with self.subTest(path=row["path"]):
                    body = (inputs.source / row["path"]).read_bytes()
                    self.assertEqual(len(body), row["size_bytes"])
                    self.assertEqual(hashlib.sha256(body).hexdigest(), row["sha256"])

            helper_names = {row["path"] for row in inputs.helpers}
            prerequisite_names = {
                contract.SOURCE_PROOF_PATH, inputs.proof["diagnostics"]["public_source_inventory"]["path"]
            }
            self.assertIn("ci/gen_config.py", helper_names & {row["path"] for row in measured})
            for name in helper_names | prerequisite_names:
                with self.subTest(protected=name):
                    self.assertEqual((inputs.source / name).read_bytes(), (ROOT / name).read_bytes())

    def test_default_constructor_keeps_the_existing_mixed_source_reader(self):
        with tempfile.TemporaryDirectory(prefix="default-counter-fixture-") as directory:
            with mock.patch.object(frozen, "stage_inputs_for_synthetic_packet",
                                   side_effect=AssertionError("default fixture must not freeze measurement inputs")):
                inputs = AdmissionInputs(directory)
                for row in inputs.proof["measurement_sources"]:
                    name = row["path"]
                    with self.subTest(path=name):
                        self.assertEqual((inputs.source / name).read_bytes(), source_body(name))

    def test_opt_in_rejects_wrong_profile_and_changed_measured_reader(self):
        for profile in ("warm", "", False, 1):
            with self.subTest(profile=profile):
                with tempfile.TemporaryDirectory(prefix="wrong-counter-fixture-profile-") as directory:
                    with self.assertRaisesRegex(ValueError, "explicit synthetic counter admission profile"):
                        AdmissionInputs(directory, synthetic_profile=profile)
                    self.assertFalse((Path(directory) / "source").exists())

        helper = "ci/gen_config.py"
        real_stage = frozen.stage_inputs_for_synthetic_packet

        def with_changed_reader(profile, measured, protected, read_current):
            self.assertEqual(profile, "counter")
            self.assertIn(helper, protected)
            self.assertIn(helper, {row["path"] for row in measured})
            return real_stage(profile, measured, protected,
                              lambda name: read_current(name) + b"\nchanged\n" if name == helper else read_current(name))

        with tempfile.TemporaryDirectory(prefix="wrong-counter-fixture-reader-") as directory:
            with mock.patch.object(frozen, "stage_inputs_for_synthetic_packet", side_effect=with_changed_reader):
                with self.assertRaisesRegex(ValueError, "current helper differs from historical measurement input: ci/gen_config.py"):
                    AdmissionInputs(directory, synthetic_profile="counter")
            self.assertFalse((Path(directory) / "source").exists())


if __name__ == "__main__":
    unittest.main()
