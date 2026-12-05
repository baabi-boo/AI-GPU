# SPDX-License-Identifier: Apache-2.0
"""Keep the readiness measurement fixture scoped to four temporary tests."""

import hashlib
from pathlib import Path
import unittest
from unittest import mock

import p06_frozen_packet_sources_test_fixture as frozen
import test_p06_qualified_warm_readiness_inputs as inputs


class ReadinessContractInputFixtureScopeTests(unittest.TestCase):
    def case(self, name):
        value = inputs.ContractInputTests(name)
        self.addCleanup(value.doCleanups)
        return value

    def test_only_four_marked_tests_select_warm_and_keep_current_inputs(self):
        marked = {
            name for name in unittest.defaultTestLoader.getTestCaseNames(inputs.ContractInputTests)
            if getattr(getattr(inputs.ContractInputTests, name), "_frozen_warm_measurement_fixture", False) is True
        }
        self.assertEqual(marked, {
            "test_frozen_proofs_sampling_and_all_69_measurements_are_bound_without_admission",
            "test_changed_caller_and_missing_measurement_do_not_hide_other_rows",
            "test_raising_semantic_proof_helper_preserves_frozen_measurement_checks",
            "test_helper_and_prerequisite_mismatches_remain_separate_from_measurements",
        })
        case = self.case("test_frozen_proofs_sampling_and_all_69_measurements_are_bound_without_admission")
        with mock.patch.object(frozen, "stage_inputs_for_synthetic_packet",
                               wraps=frozen.stage_inputs_for_synthetic_packet) as stage:
            case.setUp()
        stage.assert_called_once()
        self.assertEqual(stage.call_args.args[0], "warm")
        self.assertNotEqual(case.source, inputs.ROOT)
        self.assertEqual(inputs.readiness.ROOT, inputs.ROOT)

        measured = case.proof["measurement_sources"]
        self.assertEqual(len(measured), 69)
        for row in measured:
            with self.subTest(measured=row["path"]):
                body = (case.source / row["path"]).read_bytes()
                self.assertEqual((len(body), hashlib.sha256(body).hexdigest()),
                                 (row["size_bytes"], row["sha256"]))
        protected = {row["path"] for row in case.helpers + case.prerequisites}
        protected.add(inputs.readiness.qualification.warm.MANIFEST_PATH)
        self.assertIn("ci/gen_config.py", protected & {row["path"] for row in measured})
        for name in protected:
            with self.subTest(protected=name):
                self.assertEqual((case.source / name).read_bytes(), (inputs.ROOT / name).read_bytes())

    def test_unmarked_tests_keep_the_original_current_copy(self):
        for name in ("test_each_raw_proof_or_sampling_substitution_is_reported",
                     "test_readable_wrong_measurement_bytes_reach_the_projection_validator"):
            with self.subTest(test=name):
                case = self.case(name)
                with mock.patch.object(frozen, "stage_inputs_for_synthetic_packet",
                                       side_effect=AssertionError("unmarked test must keep current bytes")):
                    case.setUp()
                for row in case.proof["measurement_sources"]:
                    path = Path(row["path"])
                    self.assertEqual((case.source / path).read_bytes(), (inputs.ROOT / path).read_bytes())

    def test_marked_readiness_never_falls_back_if_loader_returns_no_data(self):
        case = self.case("test_frozen_proofs_sampling_and_all_69_measurements_are_bound_without_admission")
        with mock.patch.object(frozen, "stage_inputs_for_synthetic_packet", return_value=None):
            with self.assertRaisesRegex(ValueError, "synthetic warm readiness measurements were not staged"):
                case.setUp()
        self.assertFalse(case.source.exists())

    def test_measured_live_reader_divergence_refuses_before_staging(self):
        case = self.case("test_frozen_proofs_sampling_and_all_69_measurements_are_bound_without_admission")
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

        with mock.patch.object(frozen, "stage_inputs_for_synthetic_packet", side_effect=changed_reader):
            with self.assertRaisesRegex(
                    ValueError, "current helper differs from historical measurement input: ci/gen_config.py"):
                case.setUp()
        self.assertFalse(case.source.exists())


if __name__ == "__main__":
    unittest.main()
