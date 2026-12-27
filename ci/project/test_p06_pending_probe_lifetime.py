# SPDX-License-Identifier: Apache-2.0
"""Exercise the live lifetime admission path with host-only simulated processes."""

from contextlib import ExitStack
import copy
import hashlib
import json
from pathlib import Path
import shlex
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import baseline_packet_io as packet
import p06_managed_preflight_build as build
from p06_managed_preflight_build_fixture import generate
import p06_native_lifetime_probe as lifetime
import p06_pending_probe as probe
from test_p06_native_lifetime_runner import LifetimeHarness, ROOT
from test_p06_pending_probe import ProbeHarness


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def tokens(value):
    if type(value) is dict:
        return 1 + max(0, len(value) - 1) + sum(2 + tokens(item) for item in value.values())
    if type(value) is list:
        return 1 + max(0, len(value) - 1) + sum(map(tokens, value))
    return int(type(value) is str)


class ProductionScaleHarness(LifetimeHarness):
    """Use production Make stamps and full transcripts, without building a model."""

    validate_records = staticmethod(build.validate_records)
    validate_build = staticmethod(build.validate_build_commands)

    def populate(self, generated):
        self.generated = generated
        self.transform_output = self.build_output
        source = self.paths["source"]
        names = set(self.source_names) | set(lifetime.HELPERS) | set(probe.preflight.SOURCE_FILES) | set(probe.SOURCE_FILES)
        for name in names:
            target = source / name
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((ROOT / name).read_bytes())
        for number in range(1522 - len(names)):
            name = "additional-source-" + str(number)
            (source / name).write_text(name)
            names.add(name)
        self.source_names = sorted(names)
        self.helpers = probe.hash_artifacts(source, lifetime.HELPERS)
        probe.preflight.loaded_helpers.return_value = self.helpers
        # The source fixture is immutable. Avoid regenerating the same 1,522
        # descriptors at each of the 76 simulated producer stability checks.
        probe.preflight.source_snapshot.side_effect = None
        probe.preflight.source_snapshot.return_value = self.source_snapshot(source)
        build.validate_records.side_effect = self.validate_records
        build.validate_build_commands.side_effect = self.validate_build
        self.tool_paths["g++"].chmod(0o700)

    def command(self, *args, **kwargs):
        result = super().command(*args, **kwargs)
        return dict(result, limitations=list(lifetime.PROCESS_LIMITATIONS))

    def build_output(self, name, text):
        if not name.endswith(("-backend", "-application")):
            return text
        variant, stage = name.rsplit("-", 1)
        data = self.generated[variant.split("-")[1]]
        root = self.paths["work"] / variant
        source = self.paths["source"]

        def relocate(body):
            return (body.replace(str(data["source"]), str(source)).replace(str(data["build"]), str(root))
                    .replace(data["compiler"], str(self.tool_paths["g++"])).replace(data["make"], str(self.tool_paths["make"])))

        runtime = root / "sw/runtime"
        (runtime / "simx_rt_config.stamp").write_text(relocate(data["stamps"][0]))
        (runtime / "simx_config.stamp").write_text(relocate(data["stamps"][1]))
        (root / build.BACKEND_LINK_STAMP).write_text(relocate(data["backend_linker"]))
        if stage == "backend":
            return relocate(data["text"])
        stamp = relocate(data["stamps"][2])
        (root / probe.preflight.APP / "config.stamp").write_text(stamp)
        _, host, linker = stamp.splitlines()
        return shlex.join([str(self.tool_paths["g++"]), *shlex.split(host),
            *(str(source / item) for item in build.APP_SOURCES), str(runtime / "libvortex.so"),
            *shlex.split(linker), "-o", "ai_counter_preflight"]) + "\n"


class LifetimeAdmissionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stack = ExitStack()
        cls.addClassCleanup(stack.close)
        directory = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="pending-lifetime-")))
        cls.directory = directory
        generated = generate(directory)["formats"]
        cls.fixture = stack.enter_context(ProductionScaleHarness())
        cls.fixture.populate(generated)
        cls.report = cls.fixture.run()
        if cls.report["outcome"] != "pass":
            raise AssertionError(cls.report["reason"])
        cls.path = cls.fixture.paths["output"] / "report.json"
        cls.original = cls.path.read_bytes()
        cls.pin = sha256(cls.original)
        cls.revision = cls.fixture.args.expected_revision

    def read(self, body, **options):
        path = self.directory / "input.json"
        path.write_bytes(body)
        args = dict(expected_revision=self.revision, lifetime_report_sha256=sha256(body))
        return probe.admit_report(path, **dict(args, **options))

    def execute(self, *, change_text=lambda name, text: text):
        harness = ProbeHarness(None)
        harness.calls, harness.results = [], {}
        harness.change_text = change_text
        harness.after_command = lambda name: None
        harness.libraries = self.report["variants"][0]["expected_loaded_libraries"]
        args = probe.argument_parser().parse_args([
            "--source-dir", str(self.fixture.paths["source"]), "--build-dir", str(self.fixture.paths["work"] / "simx-fp16"),
            "--managed-report", str(self.path), "--lifetime-report-sha256", self.pin,
            "--output-dir", str(self.directory / self._testMethodName),
            "--expected-revision", self.revision, "--host-bin", str(self.fixture.paths["tools"])])
        with (mock.patch.object(probe, "ROOT", self.fixture.paths["source"]),
              mock.patch.object(probe, "collect_source", return_value=self.fixture.checkout),
              mock.patch.object(probe.shutil, "disk_usage", return_value=SimpleNamespace(free=15 * 1024**3)),
              mock.patch.object(probe, "available_memory_bytes", return_value=4 * 1024**3),
              mock.patch.object(probe, "run_bounded", side_effect=harness.command)):
            result = probe.execute(args)
        self.assertEqual(result, json.loads((args.output_dir / "report.json").read_bytes()))
        return result

    def test_large_production_reader_selects_only_explicit_completed_lifetime(self):
        for key, count in (("processes", 171648), ("retained_files", 20352), ("retained_sources", 18264)):
            self.assertEqual(tokens(self.report[key]), count, key)
        wrapped = tokens({"value": self.report})
        self.assertGreater(wrapped, packet.MAX_JSON_TOKENS)
        self.assertLess(wrapped, probe.LIFETIME_REPORT_MAX_JSON_TOKENS)
        with self.assertRaisesRegex(ValueError, "structure exceeds"):
            probe.managed_json(self.path)
        with self.assertRaisesRegex(ValueError, "structure exceeds"):
            probe.admit_report(self.path, expected_revision=self.revision)
        with self.assertRaisesRegex(ValueError, "completed managed lifetime"):
            probe.admit_report(self.path, expected_revision=self.revision, dependency_receipt_sha256=self.pin)
        managed, dependency = self.read(self.original)
        self.assertIs(dependency, False)
        self.assertEqual(managed, self.report)

    def test_both_simulated_controls_require_the_live_provenance_checks(self):
        before = self.fixture.lifetime_verify.call_count
        result = self.execute()
        self.assertEqual(result["outcome"], "pass", result["reason"])
        self.assertEqual(self.fixture.lifetime_verify.call_count - before, 4)
        self.assertIs(result["native_probe_passed"], True)
        self.assertIs(result["zero_mutation_rejected"], True)
        self.assertEqual(result["products"][1]["observation"]["expected_failure"], probe.ZERO_FAILURE)
        self.assertEqual(result["lifetime_report_sha256"], self.pin)
        self.assertEqual(result["managed_contract_id"], probe.MANAGED_CONTRACT_ID)
        self.assertEqual(result["inputs_before"], result["inputs_after"])
        self.assertEqual(len(result["inputs_before"]["managed_snapshots"]), 1696 + 35)
        self.assertNotIn("dependency_receipt_sha256", result)

    def test_wrong_zero_diagnostic_remains_a_failure(self):
        result = self.execute(change_text=lambda _, text: text.replace(probe.ZERO_FAILURE, "FAILED pending_reads unrelated"))
        self.assertEqual(result["outcome"], "fail", result["reason"])
        self.assertIn("always-zero probe did not fail", result["reason"])
        self.assertIs(result["native_probe_passed"], False)
        self.assertIs(result["zero_mutation_rejected"], False)

    def test_exact_wrapped_token_limit_and_one_more(self):
        maximum = probe.LIFETIME_REPORT_MAX_JSON_TOKENS
        self.assertEqual(maximum, 300000)
        # Exact production ceiling reaches mode selection. One extra comma
        # in the array must fail at the parser, before any contract checks.
        for extra in (0, 1):
            value = {"x": [0] * (maximum - 6 + extra)}
            self.assertEqual(tokens({"value": value}), maximum + extra)
            with self.assertRaisesRegex(ValueError, "structure exceeds" if extra else "completed managed lifetime"):
                self.read(json.dumps(value).encode())
        # Also put the complete valid report exactly on its wrapped boundary.
        count = tokens({"value": self.report})
        with mock.patch.object(probe, "LIFETIME_REPORT_MAX_JSON_TOKENS", count):
            self.assertEqual(self.read(self.original)[0], self.report)
        with mock.patch.object(probe, "LIFETIME_REPORT_MAX_JSON_TOKENS", count - 1):
            with self.assertRaisesRegex(ValueError, "structure exceeds"):
                self.read(self.original)

    def test_pins_and_revision_are_external_and_modes_are_mutually_exclusive(self):
        for options in ({"lifetime_report_sha256": "A" * 64}, {"lifetime_report_sha256": "b" * 64},
                        {"lifetime_report_sha256": True}, {"expected_revision": "b" * 40},
                        {"expected_revision": "a" * 39}, {"dependency_receipt_sha256": "a" * 64}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.read(self.original, **options)
        with self.assertRaisesRegex(ValueError, "bytes differ from caller pin"):
            self.read(self.original + b" ", lifetime_report_sha256=self.pin)

    def test_malformed_and_truncated_input_with_matching_byte_digest(self):
        for body in (self.original[:-10], b'{"x":1,"x":2}', b'{"x":"\xff"}', b'{"x":NaN}', b'{"x":1e9999}',
                     b'{"x":' + b"1" * 1025 + b"}", b"[" * 64 + b"]" * 64, b'{},"other":{}', b""):
            with self.subTest(size=len(body)), self.assertRaises(ValueError):
                self.read(body)
        with mock.patch.object(probe, "MAX_JSON_BYTES", len(self.original) - 1):
            with self.assertRaisesRegex(ValueError, "byte limit"):
                self.read(self.original)
        link = self.directory / "symlink.json"
        link.symlink_to(self.path)
        with self.assertRaisesRegex(ValueError, "regular file"):
            probe.admit_report(link, expected_revision=self.revision, lifetime_report_sha256=self.pin)

    def test_wrong_contract_incomplete_or_claimed_reports_cannot_select_the_route(self):
        for key, value in (("contract_id", "p06-managed-counter-preflight-v1"), ("contract_sha256", "0" * 64),
                           ("native_lifetime_passed", 1), ("native_execution", "not_run"), ("qualified", True),
                           ("source_stable", False), ("schema_version", True), ("failures", ["unexpected"]),
                           ("completed_counts", dict(self.report["completed_counts"], launches=132.0)),
                           ("processes", self.report["processes"][:-1]), ("variants", self.report["variants"][::-1]),
                           ("retained_sources", self.report["retained_sources"][1:]),
                           ("retained_files", self.report["retained_files"][1:]),
                           ("commands", self.report["commands"][:-1])):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.read(json.dumps(dict(self.report, **{key: value})).encode())

    def test_process_counts_recomputed_from_observations(self):
        changed = copy.deepcopy(self.report)
        changed["processes"][0]["observation"]["warm"]["operations"][0]["checked"] -= 1
        with self.assertRaisesRegex(ValueError, "observed lifetime population"):
            self.read(json.dumps(changed).encode())

    def test_missing_lifetime_flag_or_incomplete_build_evidence_is_rejected(self):
        changed = copy.deepcopy(self.report)
        process = next(row for row in changed["commands"] if row["native_process"])
        process["argv"].remove("--lifetime")
        with self.assertRaisesRegex(ValueError, "lifetime process command"):
            self.read(json.dumps(changed).encode())
        changed = copy.deepcopy(self.report)
        missing = changed["variants"][0]["retained_builds"][1]["files"].pop()
        changed["retained_files"].remove(missing)
        with self.assertRaisesRegex(ValueError, "retained builds"):
            self.read(json.dumps(changed).encode())

    def test_command_and_header_provenance_are_required_even_with_a_new_pin(self):
        for parent, key in ((self.report, "interpreter"), (self.report, "payload_limits"),
                            (self.report["variants"][1], "header_macros"),
                            (self.report["variants"][0], "expected_expanded_header_macros"),
                            (self.report["commands"][0], "argv"), (self.report["commands"][7], "cwd"),
                            (self.report["commands"][12], "environment")):
            with self.subTest(key=key), mock.patch.dict(parent, {key: None}), self.assertRaises(ValueError):
                self.read(json.dumps(self.report).encode())

    def _repin_command(self, name, modify):
        changed = copy.deepcopy(self.report)
        modify(next(row for row in changed["commands"] if row["id"] == name))
        body = json.dumps(changed).encode()
        self.addCleanup(self.path.write_bytes, self.original)
        self.path.write_bytes(body)
        self.pin = sha256(body)
        result = self.execute()
        self.assertEqual(result["outcome"], "blocked", result["reason"])
        self.assertIn(name + " command", result["reason"])
        self.assertEqual(result["commands"], [])

    def test_repin_cannot_replace_the_version_tool(self):
        self._repin_command("version-gpp", lambda row: row.update(argv=["/usr/bin/true", "ignored"]))

    def test_repin_cannot_redirect_a_secondary_build(self):
        self._repin_command("simx-bf16-backend", lambda row: row.update(cwd="/tmp"))

    def test_repin_cannot_append_an_extra_header_flag(self):
        self._repin_command("simx-fp16-runtime-header", lambda row: row["argv"].append("-DXLEN=32"))

    def _replace_model_after_admission(self, fmt):
        target = self.fixture.paths["work"] / ("simx-" + fmt) / "sw/runtime/libsimx.so"
        self.addCleanup(target.write_bytes, target.read_bytes())
        original = probe.probe_flags

        def change(*args, **kwargs):
            result = original(*args, **kwargs)
            target.write_bytes(b"model changed during admission")
            return result

        with mock.patch.object(probe, "probe_flags", side_effect=change):
            result = self.execute()
        self.assertEqual(result["outcome"], "blocked", result["reason"])
        self.assertIn("lifetime model products changed after admission", result["reason"])
        self.assertEqual(result["commands"], [])

    def test_selected_model_cannot_change_between_validation_and_first_snapshot(self):
        self._replace_model_after_admission("fp16")

    def test_other_model_cannot_change_between_validation_and_first_snapshot(self):
        self._replace_model_after_admission("bf16")

    def test_altered_retained_input_blocks_before_any_command(self):
        target = self.path.parent / self.report["retained_sources"][0]["path"]
        original = target.read_bytes()
        self.addCleanup(target.write_bytes, original)
        target.write_bytes(bytes([original[0] ^ 1]) + original[1:])
        result = self.execute()
        self.assertEqual(result["outcome"], "blocked", result["reason"])
        self.assertIn("retained lifetime bytes", result["reason"])
        self.assertEqual(result["commands"], [])

    def test_replacement_after_admission_blocks_before_any_command(self):
        original = probe.probe_flags

        def change(*args, **kwargs):
            self.path.write_bytes(self.original + b" ")
            return original(*args, **kwargs)

        self.addCleanup(self.path.write_bytes, self.original)
        with mock.patch.object(probe, "probe_flags", side_effect=change):
            result = self.execute()
        self.assertEqual(result["outcome"], "blocked", result["reason"])
        self.assertIn("lifetime report changed after admission", result["reason"])
        self.assertEqual(result["commands"], [])


if __name__ == "__main__":
    unittest.main()
