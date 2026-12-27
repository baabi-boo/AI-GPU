#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Inert controls for the replay driver. No DUT or native proof is claimed."""

from contextlib import chdir, redirect_stdout
from io import StringIO
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

DATA = runpy.run_path(str(Path(__file__).resolve().parents[2] / "sim/common/dxa_cold_kpair/replay_dxa_cold_pair.py"))
G = DATA["main"].__globals__
STAGES = G["STAGES"]


class TestColdReplay(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.config = Path(scratch.name)
        self.root = self.config / "evidence"
        self.root.mkdir()
        self.source = dict(config=str(self.config), profile="strict", verilator="/verified/bin/verilator")
        stream = redirect_stdout(StringIO())
        stream.__enter__()
        self.addCleanup(stream.__exit__, None, None, None)

    def test_early_and_paid_product_commands_are_exact_prefixes(self):
        steps = (219, 224, 227, 228, 230, 231, 235, 236, 237, 238, 239, 240, 241,
                 242, 243, 244, 245, 246)
        names = ("HOST_RESULT PAID_LEASE_RETIRE PAID_SOURCE_RETIRE PAID_BOOT_REARM SECOND_STOCK_LEASE "
                 "SECOND_IMPORT SECOND_READBACK SECOND_COMPUTE SECOND_WRITEBACK SECOND_RESULT_READBACK "
                 "SECOND_RESULT_AUTH SECOND_RESULT_WRITE SECOND_RESULT_VERIFY SECOND_RESULT_WRITE_CLOSE "
                 "SECOND_HOST_RESULT SECOND_TMEM_LEASE_RETIRE SECOND_SOURCE_WINDOWS").split()
        for count, number in enumerate(steps):
            with self.subTest(number=number):
                rtl = [f"-GENABLE_{name}=1'b1" for name in names[:count]]
                host = ["-DAIGPU_DXA_" + name + "=1" for name in names[:count]]
                if count:
                    host[0] = "-DAIGPU_DXA_PAID_RESULT=1"
                    rtl.append("-GRAW_RECORD_PROFILE=3")
                    host.append("-DAIGPU_DXA_RAW_PROFILE=3")
                if number >= 235:
                    rtl.insert(5, "-GREQUIRE_IMPORT_WRITE_ORIGIN=1'b1")
                self.assertEqual(G["expected_switches"](number), (rtl, host))
                fields = G["expected_features"](number)
                self.assertEqual(sum(fields.values()), count + (number >= 235))
                self.assertEqual(len(fields), max(5, count + (number >= 235)))
        for unknown in (218, 223, 229, 234, 247):
            with self.assertRaisesRegex(ValueError, "unknown product"):
                G["expected_switches"](unknown)

    def test_exact_target_population_and_adjacent_off(self):
        self.assertEqual([len(stage.cases) for stage in STAGES], [9, 22, 21, 16, 8])
        self.assertEqual([stage.name for stage in STAGES], [f"P{i}" for i in range(242, 247)])
        for step in STAGES:
            argv = step.command(self.root, "/verilator", "strict", self.config)
            self.assertIn("-j1", argv)
            self.assertIn("W16_COLD_PROFILE=strict", argv)
            self.assertEqual(len(argv), 13 if step.off else 11)
            self.assertIn("W16_COLD_PYTHON=" + sys.executable, argv)
            self.assertEqual(argv[3:6], ["--no-builtin-rules", "-f", "Makefile"])
            if step.off:
                key = f"W16_{step.name}_{step.off}_OFF_"
                self.assertEqual(argv[-2:], [key + "BINARY=" + str(self.config / G["ELF"]),
                                              key + "RECEIPT=" + str(self.config / G["BUILD"])])
                with self.assertRaises(ValueError):
                    step.command(self.root, "/verilator", "strict", None)

    def test_empty_or_ambiguous_outputs_are_never_discovered(self):
        stage = STAGES[0]
        target = self.root / stage.target
        target.mkdir()
        with self.assertRaises(ValueError):
            G["find_result"](self.root, stage)
        exact = target / "run.123XyZ"
        exact.mkdir()
        log = self.root / "make.log"
        log.write_text(f"P242 test simulator: {exact / G['ELF']}\n")
        with self.assertRaises(ValueError):
            G["find_result"](self.root, stage)
        log.write_text(log.read_text() + "P242_ZERO_FILE_PASS checks=0\n")
        with self.assertRaises(ValueError):
            G["find_result"](self.root, stage)
        log.write_text(log.read_text().splitlines()[0] + "\n" + G["PASS_LINES"][242] + "\n")
        self.assertEqual(G["find_result"](self.root, stage), exact)
        (target / "run.012345").mkdir()
        with self.assertRaises(ValueError):
            G["find_result"](self.root, stage)

    def test_build_failure_marker_cannot_coexist_with_a_success(self):
        inspect = runpy.run_path(str(G["HERE"] / "test_dxa_cold_kpair_second_read_failure.py"))["inspect_build"]
        stage = STAGES[0]
        for kind in ("file", "link", "directory"):
            folder = self.root / kind
            run = folder / stage.target / "run.123456"
            run.mkdir(parents=True)
            marker = run / "build-failure.json"
            if kind == "link":
                marker.symlink_to("does-not-exist")
            elif kind == "file":
                marker.touch()
            else:
                marker.mkdir()
            with self.subTest(kind=kind, scope="journal"), self.assertRaisesRegex(ValueError, "failure marker"):
                G["unique_run"](folder, stage)
            with self.subTest(kind=kind, scope="standalone"), self.assertRaisesRegex(ValueError, "adjacent successful"):
                inspect(run / G["ELF"], run / G["BUILD"], None, True)

    def test_configuration_and_artifact_indirection(self):
        alias = self.config / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        for path in (alias, self.root / "sub", self.config / "..", self.config / "a b", Path("relative")):
            with self.assertRaises(ValueError):
                G["replay_root"](self.config, str(path), False)
        dep = self.root / "bin.d"
        dep.write_bytes(b"compiler dependency")
        inventory = G["tree"](self.root)
        dep.write_bytes(b"wrong!")
        self.assertNotEqual(G["tree"](self.root), inventory)
        (self.root / "other").symlink_to(dep)
        with self.assertRaises(ValueError):
            G["tree"](self.root)

    def test_duplicate_or_nonfinite_receipt(self):
        record = self.root / "data.json"
        for raw in (b"", b'{"cases":{},"cases":{}}', b"[1e999]", b"[NaN]"):
            record.write_bytes(raw)
            with self.assertRaises(ValueError):
                G["load"](record)

    def test_verification_cannot_create_empty_success(self):
        with self.assertRaises(ValueError):
            G["replay"](self.root, self.source, "P242", None, True)
        G["state_for"](self.root, self.source, False)
        with self.assertRaises(ValueError):
            G["replay"](self.root, self.source, "P242", None, True)
        with self.assertRaises(ValueError):
            G["replay"](self.root, self.source, "P243", "P243", False)

    def test_drift_cannot_reuse_even_failed_attempts(self):
        G["state_for"](self.root, self.source, False)
        for field in ("config", "verilator", "profile", "manifest_sha256", "tree", "input_sha256"):
            with self.assertRaises(ValueError):
                G["state_for"](self.root, self.source | {field: "changed"}, False)

    def test_refuse_unowned_prefix_or_indirect_attempt(self):
        state = G["state_for"](self.root, self.source, False)
        for bad in (dict(accepted=[0]), dict(accepted=[False]),
                    dict(attempts=[dict(stage="P242", directory="../P242.attempt-0001")])):
            G["save"](self.root / "state.json", state | bad)
            with self.assertRaises(ValueError):
                G["state_for"](self.root, self.source, False)

    def test_unpinned_resume_rejects_mistyped_attempt_measurements(self):
        # The OFF and paid plans share this prefix check. Never execute a new
        # stage if a retained zero exit has contradictory journal evidence.
        def make(argv, *, output, **_):
            output.write_bytes(b"retained stream")
            return 0, None

        def inspect(folder, *_):
            return dict(run=str(folder), cases=1, inventory=G["tree"](folder))

        with mock.patch.dict(G["BUILDER"], RUN_LOGGED=make), \
                mock.patch.dict(G, identity=lambda *_: self.source, inspect_run=inspect):
            G["replay"](self.root, self.source, "P242", None, False)
            path = self.root / "state.json"
            original = G["load"](path)
            accepted, = original["attempts"]
            for key, value in (("elapsed_ns", True), ("elapsed_ns", 0.5), ("elapsed_ns", 0),
                               ("start_ns", False), ("start_ns", -1), ("free_bytes", -1),
                               ("free_bytes_after", 0.25), ("exit_code", False)):
                with self.subTest(key=key, value=value):
                    G["save"](path, original | dict(attempts=[accepted | {key: value}]))
                    with self.assertRaisesRegex(ValueError, "unverified predecessor"):
                        G["replay"](self.root, self.source, "P242", None, True)
            G["save"](path, original)
            G["replay"](self.root, self.source, "P242", None, True)

    def test_interrupted_make_resumes_and_explicit_rebuild_invalidates_descendants(self):
        # Inject an inert command and auditor to exercise only the state machine.
        calls = []
        def fake_make(argv, *, cwd, output, env, timeout, pass_fds):
            name = output.parent.name
            calls.append(name)
            output.write_bytes(b"retained stream")
            if len(calls) == 2:
                return -15, "interrupted by signal 15"
            return 0, None

        def inspect(folder, stage, source, previous):
            return dict(run=str(folder), cases=1, inventory=G["tree"](folder))

        with mock.patch.dict(G["BUILDER"], RUN_LOGGED=fake_make), \
                mock.patch.dict(G, identity=lambda *_: self.source, inspect_run=inspect):
            with self.assertRaisesRegex(ValueError, "signal 15"):
                G["replay"](self.root, self.source, "P244", None, False)
            state = G["load"](self.root / "state.json")
            self.assertEqual(state["accepted"], [0])
            self.assertEqual(state["attempts"][1]["exit_code"], -15)
            G["replay"](self.root, self.source, "P244", None, False)
            self.assertEqual([s.split(".")[0] for s in calls], ["P242", "P243", "P243", "P244"])
            G["replay"](self.root, self.source, "P244", None, True)
            self.assertEqual(len(calls), 4)
            old = self.root / calls[2] / "make.log"
            old.write_bytes(b"tampered")
            with self.assertRaisesRegex(ValueError, "unverified predecessor"):
                G["replay"](self.root, self.source, "P245", None, False)
            self.assertEqual(len(calls), 4)
            G["replay"](self.root, self.source, "P244", "P243", False)
            self.assertEqual(G["load"](self.root / "state.json")["accepted"], [0, 4, 5])
            self.assertEqual(old.read_bytes(), b"tampered")

    def test_case_and_proof_fail_closed(self):
        with self.assertRaises(FileNotFoundError):
            G["check_cases"](self.root, STAGES[0], None)
        proof = self.root / G["PROOF"]
        proof.parent.mkdir()
        G["save"](proof, {"cases": {}})
        for stage in STAGES:
            with self.assertRaisesRegex(ValueError, "incomplete"):
                G["check_cases"](self.root, stage, None)

    def test_wrong_hash_pair_and_feature_rejected(self):
        build = self.root / G["BUILD"]
        exe = self.root / G["ELF"]
        exe.write_bytes(b"\x7fELF-test")
        exe.chmod(0o700)
        source = self.source | dict(head="A", tree="B", manifest_sha256="C", supervisor_sha256="D")
        good = dict(source_head="A", source_tree="B", manifest_sha256="C", supervisor_sha256="D",
                    resource_profile="strict", elf_sha256=G["sha"](exe))
        for key in good:
            G["save"](build, good | {key: "wrong"})
            with self.assertRaisesRegex(ValueError, "wrong model"):
                G["check_build"](self.root, STAGES[0], source)
        for stage in STAGES:
            switches = ("ENABLE_" + stage.feature.upper(), "AIGPU_DXA_" + stage.feature.upper())
            receipt = {"product-translate": {"argv": ["-G" + switches[0] + "=1'b1"]}}
            with self.assertRaises(ValueError):
                G["WINDOW"]["flags"](receipt, switches, False)
            receipt["product-translate"]["argv"].clear()
            with self.assertRaises(ValueError):
                G["WINDOW"]["flags"](receipt, switches, True)

    def test_stack_and_generated_class_order_are_distinct(self):
        split = G["BUILDER"]["HOST_ROLES"]["split_objects"]
        text = """VM_CLASSES_FAST += Vdut Vdut__1
VM_CLASSES_SLOW += Vdut__Slow
VM_SUPPORT_FAST += Vdut__Trace
VM_SUPPORT_SLOW += Vdut__Syms
VM_GLOBAL_FAST += verilated verilated_threads
VM_GLOBAL_SLOW +=
"""
        expected = {"model": ["obj/Vdut" + suffix + ".o"
                              for suffix in ("", "__1", "__Trace", "__Slow", "__Syms")],
                    "runtime": ["obj/verilated.o", "obj/verilated_threads.o"]}
        self.assertEqual(split(text, "Vdut"), expected)
        self.assertEqual(split(text.replace(" Vdut__1", " \\\n Vdut__1"), "Vdut"), expected)
        for bad in (text.replace("Vdut__1", "Vdut"), text.replace("Vdut__Syms", "verilated"),
                    text.replace("verilated_threads", "Vdut__Syms"), text.replace("VM_SUPPORT_SLOW", "IGNORED"),
                    text + "VM_GLOBAL_SLOW +=\n", text.replace("Vdut__Trace", "../Vdut__Trace")):
            with self.assertRaises(ValueError):
                split(bad, "Vdut")

    def test_command_success_requires_bounded_integral_stage_evidence(self):
        log = self.root / "command.log"
        log.write_bytes(b"complete\n")
        rec = dict(exit_code=0, timeout_seconds=230, elapsed_ns=230 * 10**9, argv=["test"],
                   disk_free_after=1, peak_child_kib_so_far=3, output_sha256=G["sha"](log))
        G["check_record"]("product-translate", rec, 230, log)
        for key, value in (("elapsed_ns", 230 * 10**9 + 1), ("elapsed_ns", True), ("elapsed_ns", 0),
                           ("disk_free_after", -1), ("peak_child_kib_so_far", False), ("exit_code", False),
                           ("timeout_seconds", 230.0), ("argv", []), ("argv", [1]), ("extra", "ignored")):
            with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, "command evidence"):
                G["check_record"]("product-translate", rec | {key: value}, 230, log)
        log.write_bytes(b"complete\nchanged")
        with self.assertRaisesRegex(ValueError, "command evidence"):
            G["check_record"]("product-translate", rec, 230, log)

    def test_canonical_verilator_is_checked_before_launch(self):
        ver = self.root / "bin/verilator"
        ver.parent.mkdir()
        ver.write_bytes(b"invalid wrapper")
        ver.chmod(0o700)
        with mock.patch.dict(G, checked=mock.Mock()) as env:
            with self.assertRaisesRegex(ValueError, "wrapper"):
                G["tool_version"](ver)
            env["checked"].assert_not_called()
            pins = G["BUILDER"]["HOST_ROLES"]["VERILATOR_INPUTS"]
            for name in pins:
                path = self.root / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_text("test component " + name)
            with mock.patch.dict(G, VERILATOR_WRAPPER=G["sha"](ver)):
                with self.assertRaisesRegex(ValueError, "wrong Verilator component"):
                    G["tool_version"](ver)
                env["checked"].assert_not_called()
                with mock.patch.dict(pins, {key: G["sha"](self.root / key) for key in pins}):
                    env["checked"].return_value = G["VERILATOR_VERSION"] + b"additional text"
                    with self.assertRaisesRegex(ValueError, "pinned Verilator"):
                        G["tool_version"](ver)
                    env["checked"].return_value = G["VERILATOR_VERSION"]
                    self.assertEqual(G["tool_version"](ver), G["VERILATOR_VERSION"].decode().strip())

    def test_published_files_are_independent_of_rehashed_receipts(self):
        reference = G["REFERENCE"]
        records = reference["references"]()
        self.assertEqual(len(records), 17)
        self.assertEqual(sum(len(row["raw"]) for row in records.values()), 374)
        self.assertEqual(sum(row["count"] for row in records.values()), 129)
        self.assertEqual(sum(len(row["cases"] or {}) for row in records.values()), 70)
        self.assertEqual([len(reference["paid_raw"](n)) for n in range(242, 247)], [28, 73, 45, 34, 18])
        path = self.root / "read.log"
        receipt = self.root / "receipt.json"
        path.write_bytes(b"paid=1")
        original = {path.name: G["sha"](path)}
        G["save"](receipt, original)
        reference["check_raw"](self.root, original)
        path.write_bytes(b"paid=0")
        G["save"](receipt, {path.name: G["sha"](path)})
        with self.assertRaisesRegex(ValueError, "historical raw file differs"):
            reference["check_raw"](self.root, original)
        path.unlink()
        with self.assertRaisesRegex(ValueError, "missing files"):
            reference["check_raw"](self.root, original)
        external = self.config / "substitute"
        external.write_bytes(b"paid=1")
        path.symlink_to(external)
        with self.assertRaisesRegex(ValueError, "indirect file"):
            reference["check_raw"](self.root, original)

    def test_exact_fixtures_and_signed_rows(self):
        left, right = G["fixtures"]()
        self.assertEqual(G["digest"](G["signed_result"](left)),
                         "fd84199615c120ae02c9829ecb852e5a5508cf5541d18a85fe96fc1c35b7759a")
        self.assertEqual(G["digest"](G["signed_result"](right)),
                         "fd33f80005932f629b26f49aa6edf3cf7326c8158472485adca85dd097630043")
        self.assertNotEqual(left, right)

    def test_serialized_state_pin_must_match_before_launch(self):
        G["state_for"](self.root, self.source, False)
        path = self.root / "state.json"
        pin = G["sha"](path)
        path.write_bytes(path.read_bytes() + b"\n")
        args = ["driver", "--verilator", self.source["verilator"], "--directory", str(self.root),
                "--state-sha256", pin]
        with chdir(self.config), mock.patch.object(sys, "argv", args), \
                mock.patch.dict(G, identity=lambda *_: self.source, execute=mock.Mock()):
            with self.assertRaisesRegex(ValueError, "externally pinned"):
                G["main"]()
            G["execute"].assert_not_called()

    def test_incomplete_and_unpaid_logs_are_not_proof(self):
        output, log = self.root / "trial.output", self.root / "trial.log"
        first, second = (G["signed_result"](v) for v in G["fixtures"]())
        output.write_bytes(first)
        log.write_bytes(b"DXA_COLD_KPAIR_SIM outcome=complete cycles=1 phy_paid=1 timed_out=0\n")
        record = {"argv": G["case_command"](STAGES[0], "fresh", self.root, None)}
        with self.assertRaisesRegex(ValueError, "incomplete native trace"):
            G["check_payload"]("fresh", record, 0, output, log, first, second)
        output.write_bytes(b"x")
        with self.assertRaisesRegex(ValueError, "wrong first result"):
            G["check_payload"]("fresh", record, 0, output, log, first, second)
        output.write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "wrong pre-startup refusal"):
            G["check_payload"]("compiled_off_refuses_source_windows", record, 1, output, log, first, second)

    def test_bounded_capture_retains_separate_logs_and_stops_on_signal(self):
        proof = runpy.run_path(str(G["HERE"] / "cold_pair_file_proof.py"))
        api = proof["FileProof"](self.root / "run", None)
        argv = [sys.executable, "-I", "-S", "-B", "-c"]
        result = api.invoke("limit", argv + ["import os; os.write(2, b'e'*65536); os.write(1, b'x'*65536)"])
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"x"*65536, b"e"*65536))
        for fd in (1, 2):
            with self.assertRaisesRegex(RuntimeError, "output limit"):
                api.invoke("excess" + str(fd), argv + [f"import os; os.write({fd}, b'x'*65537)"])
            self.assertFalse(proof["PROCESS"]["has_children"]())
        script = ("import os, signal, time; from pathlib import Path; "
                  f"assert os.getppid() == {os.getpid()}; os.kill(os.getppid(), signal.SIGTERM); "
                  "time.sleep(2); Path('survived').touch()")
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            api.invoke("interrupted", argv + [script])
        self.assertFalse((api.root / "survived").exists())
        self.assertFalse(proof["PROCESS"]["has_children"]())

    def test_retained_oracle_io_neither_launches_nor_rewrites(self):
        files = runpy.run_path(str(G["HERE"] / "cold_pair_file_proof.py"))
        command = [sys.executable, "-ISB", "-c", "import sys; print('record'); sys.exit(2)"]
        folder = self.root / "cases"
        live = files["FileProof"](folder, None)
        source = folder / "first.input"
        live.put(source, b"fixture")
        process = live.invoke("trial", command)
        self.assertEqual((process.returncode, process.stdout), (2, b"record\n"))
        live.receipt('{"measured":true}\n')
        saved = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in folder.iterdir()}
        records = {"cases": {"trial": {"argv": command, "exit_code": 2}}}
        kept = files["FileProof"](folder, records)
        with mock.patch.object(G["subprocess"], "Popen", side_effect=AssertionError("ran a retained program")):
            kept.put(source, b"fixture")
            self.assertEqual(kept.invoke("trial", command).stdout, process.stdout)
            kept.receipt('{"measured":true}\n')
            with self.assertRaisesRegex(ValueError, "recomputed file proof differs"):
                kept.put(source, b"changed")
            with self.assertRaisesRegex(ValueError, "recomputed file proof differs"):
                kept.receipt('{"measured":false}\n')
            with self.assertRaisesRegex(ValueError, "repeated file case"):
                kept.invoke("trial", command)
            for wrong in (dict(argv=command, exit_code=True), dict(argv=command + ["--wrong"], exit_code=2)):
                with self.assertRaisesRegex(ValueError, "retained command differs"):
                    files["FileProof"](folder, {"cases": {"trial": wrong}}).invoke("trial", command)
        self.assertEqual(saved, {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in folder.iterdir()})

    def test_retained_oracle_requires_each_startup_refusal(self):
        stage = STAGES[1]
        cases = set(stage.cases)
        check = mock.Mock(return_value=cases)
        with mock.patch.object(runpy, "run_path", return_value={"main": check}):
            with self.assertRaisesRegex(ValueError, "incomplete retained oracle"):
                G["replay_oracle"](self.root, stage, self.config, {})
            cases.update(("probe_without_close", "close_without_second_input", "binary_close_disabled"))
            G["replay_oracle"](self.root, stage, self.config, {})
        self.assertEqual(check.call_count, 2)
        self.assertEqual(check.call_args.kwargs, {"retained": {}})
        self.assertIn("--close-off-binary", check.call_args.args[0])

    def test_paid_write_requires_the_live_same_generation_and_drained_phy(self):
        def paid(**fields):
            return dict(paid="1", held="11", **fields)

        transfer = dict(epoch="367038514", prepare_id="506072043", desc="36")
        events = {
            "SIM": dict(media_idle="1", write_closed="1", undrained="0",
                        cycles="1907", phy_paid="43", phy_reads="35", phy_writes="8"),
            "LEASE_CLOSE": paid(epoch="367038513", status="0", prepare_id="506072042"),
            "SOURCE_CLOSE": paid(epoch="367038513", boot_id="367038513", lease_boundary_live="1"),
            "BOOT_REARM": paid(accepted="1", raw_paid="1", boot_id="367038514", raw_boot_id="367038514"),
            "SECOND_LEASE": paid(prepare_id="506072043", raw_prepare_id="506072043", status="0", raw_paid="1", live="1"),
            "SECOND_IMPORT": paid(accepted="1", epoch="367038514", lease_live="1", status="0"),
            "SECOND_RESULT_READBACK": dict(transfer),
            "SECOND_RESULT_WRITE": paid(**transfer, accepted="1", write_paid="1", dst="832", status="0",
                                        write_status="0", primary_commits="1", second_accepted="1", second_commits="1"),
        }
        G["paid_transfer"](events, "control")
        for role, field, wrong in (
                ("SIM", "undrained", "1"), ("SIM", "media_idle", "0"), ("SIM", "cycles", "1"),
                ("SIM", "phy_writes", "7"), ("SOURCE_CLOSE", "paid", "0"),
                ("BOOT_REARM", "raw_paid", "0"), ("SECOND_LEASE", "prepare_id", "506072042"),
                ("SECOND_RESULT_READBACK", "epoch", "0"), ("SECOND_RESULT_WRITE", "write_paid", "0")):
            with self.subTest(role=role, field=field), mock.patch.dict(events[role], {field: wrong}):
                with self.assertRaises(ValueError):
                    G["paid_transfer"](events, "unpaid")

    def test_rehashed_pair_cannot_skip_intermediate_payments(self):
        second = G["signed_result"](G["fixtures"]()[1])
        rows = G["gzip"].decompress(G["fixtures"]()[1]).hex()

        def record(**fields):
            return {k: str(v) for k, v in fields.items()}

        def paid(**fields):
            return record(accepted=1, paid=1, held=11, epoch=367038514, timeout=0, **fields)

        def result(**fields):
            return paid(desc=36, prepare_id=506072043, **fields)

        events = {
            "SIM": record(prepare_held=11, boot_held=11, verify_held=11, verified_bytes=64, commands=23,
                          cycles=1907, host_paid=16, phy_reads=35, phy_writes=8, phy_paid=43),
            "IMPORT": record(status=0, de_status=0, gzip_status=0, tmem_paid=3, rows=3),
            "SECOND_IMPORT": paid(tag=163, status=0, lease_live=1, tmem_paid=3, write_mask=65535),
            "SECOND_READBACK": paid(prepare_id=506072043, status=0, tag=64, stock_paid=3, corrected=0, rows=rows),
            "SECOND_WRITEBACK": paid(desc=36, status=0, st_paid=1, st_status=0, mask=255, tile=second.hex()),
            "SECOND_RESULT_READBACK": result(tag=82, status=0, ld_paid=1, ld_status=0, ce=0, ue=0, row=second.hex()),
            "SECOND_RESULT_AUTH": result(tag=181, status=0, cfg_paid=1, cfg_status=0),
            "SECOND_RESULT_WRITE": result(tag=98, dst=832, status=0, write_paid=1, write_status=0, primary_commits=1,
                                          second_accepted=1, second_commits=1, second_errors=0),
            "SECOND_RESULT_VERIFY": result(write_tag=98, read_tag=85, status=0, corrected=0),
        }
        argv = ["--second-result-verify"]
        check = G["paired_work"]
        check(events, "fresh", argv, 0, second)
        for role, field, bad in (
                ("IMPORT", "tmem_paid", "0"), ("SECOND_IMPORT", "tag", "35"),
                ("SECOND_IMPORT", "write_mask", "0"), ("SECOND_READBACK", "rows", "00"*128),
                ("SECOND_READBACK", "paid", "0"), ("SECOND_WRITEBACK", "st_paid", "0"),
                ("SECOND_WRITEBACK", "tile", "00"*64), ("SECOND_RESULT_AUTH", "cfg_paid", "0"),
                ("SECOND_RESULT_READBACK", "tag", "210"), ("SECOND_RESULT_WRITE", "timeout", "1"),
                ("SIM", "host_paid", "0"), ("SIM", "verified_bytes", "0")):
            with self.subTest(role=role, field=field), mock.patch.dict(events[role], {field: bad}):
                with self.assertRaises(ValueError):
                    check(events, "fresh", argv, 0, second)
        for missing in events.keys() - {"SIM"}:
            incomplete = events.copy()
            del incomplete[missing]
            with self.assertRaises(ValueError):
                check(incomplete, "fresh", argv, 0, second)
        with self.assertRaisesRegex(ValueError, "host trace"):
            check(events | {"SECOND_HOST": {"paid": "1"}}, "fresh", argv, 0, second)

        # A paid write error is one extra completion without a committed beat.
        events["SIM"].update(record(verified_bytes=0, commands=22, host_paid=15,
                                    phy_reads=34, phy_writes=7, phy_paid=42))
        events["SECOND_RESULT_WRITE"].update(record(status=1, write_status=5, second_commits=0, second_errors=1))
        events["SECOND_RESULT_VERIFY"] = record(accepted=0, paid=0)
        check(events, "write_media_error", argv + ["--fail-second-result-write"], 2, second)
        events["SIM"]["phy_paid"] = "41"
        with self.assertRaisesRegex(ValueError, "pair totals"):
            check(events, "write_media_error", argv + ["--fail-second-result-write"], 2, second)

    def test_oversized_retained_stream_rejected_at_first_read(self):
        path = self.root / "case.log"
        with path.open("wb") as stream:
            stream.truncate(65537)
        with self.assertRaisesRegex(ValueError, "oversized raw case"):
            G["raw_case"](path)

    def test_quarantine_is_an_optional_successor(self):
        self.assertEqual([step.number for step in G["SEQUENCE"]], [242, 243, 244, 245, 246, 247, 248])
        last = G["FAILURE"]
        for stage in (last, G["REVOKE"]):
            checker = runpy.run_path(str(G["HERE"] / f"test_dxa_cold_kpair_{stage.feature}.py"))
            self.assertEqual((checker["CASE_COUNT"], checker["INPUT_COUNT"]), G["DIAGNOSTICS"][stage.number])
        self.assertEqual(G["DIAGNOSTICS"], {247: (45, 6), 248: (50, 6)})
        self.assertEqual(G["PASS_LINES"][248],
                         "P248_SECOND_SOURCE_ERROR_REVOKE_FILE_PASS invocations=50 held=11 paid=1 tail=64 denied=128")
        with self.assertRaisesRegex(ValueError, "predecessor"):
            G["REVOKE"].command(self.root, "/verilator", "strict", None)
        self.assertEqual(G["REVOKE"].command(self.root, "/verilator", "strict", self.config)[-2:],
                         ["W16_P248_REVOKE_OFF_BINARY=" + str(self.config / G["ELF"]),
                          "W16_P248_REVOKE_OFF_RECEIPT=" + str(self.config / G["BUILD"])])
        self.assertEqual(G["PASS_LINES"][247],
                         "P247_SECOND_READ_FAILURE_FILE_PASS invocations=45 held=11 paid=1 tail=64 denied=128")
        build = dict(resource_profile="strict", commands={
            "verilator-version": {"argv": [self.source["verilator"], "--version"]},
            "product-translate": {"argv": ["arg"] * 14 + ["-I" + str(self.config / "hw")]}})
        G["selected_build"](build, self.source)
        for key, value in (("profile", "serial-extended"), ("config", "/elsewhere"),
                           ("verilator", "/other/bin/verilator")):
            with self.assertRaisesRegex(ValueError, "replay configuration"):
                G["selected_build"](build, self.source | {key: value})
        with self.assertRaisesRegex(ValueError, "predecessor"):
            last.command(self.root, "/verilator", "strict", None)
        self.assertEqual(last.command(self.root, "/verilator", "strict", self.config)[-2:],
                         ["W16_P247_FAILURE_OFF_BINARY=" + str(self.config / G["ELF"]),
                          "W16_P247_FAILURE_OFF_RECEIPT=" + str(self.config / G["BUILD"])])

    def test_diagnostic_siblings_cannot_share_a_profile_or_checker(self):
        # A success marker from either sibling must never qualify the other.
        build = dict(resource_profile="strict", commands={
            "verilator-version": {"argv": [self.source["verilator"], "--version"]},
            "product-translate": {"argv": ["arg"] * 14 + ["-I" + str(self.config / "hw")]}},
            second_read_failure=True)
        previous = self.config / "preceding"
        for stage, sibling in ((G["FAILURE"], G["REVOKE"]), (G["REVOKE"], G["FAILURE"])):
            options = {"second_source_error_revoke": True}
            good, wrong = (options, {}) if stage == G["REVOKE"] else ({}, options)
            with self.subTest(stage=stage.name), mock.patch.dict(
                    G, find_result=lambda *_: self.root, checked=mock.Mock()):
                for altered in (wrong, {"second_source_error_revoke": False},
                                {"second_source_error_revoke": 1}, good | {"second_read_failure": False}):
                    with mock.patch.dict(G, load=mock.Mock(return_value=build | altered)):
                        with self.assertRaisesRegex(ValueError, "wrong compiled revocation profile"):
                            G["inspect_run"](self.root, stage, self.source, previous)
                G["checked"].assert_not_called()
                label = sibling.name + "_" + sibling.feature.upper()
                count, _ = G["DIAGNOSTICS"][sibling.number]
                G["checked"].return_value = f"{label}_RETAINED_PASS cases={count} invocations=0\n".encode()
                with mock.patch.dict(G, load=mock.Mock(return_value=build | good)):
                    with self.assertRaisesRegex(ValueError, "missing retained diagnostic validation"):
                        G["inspect_run"](self.root, stage, self.source, previous)
                argv, = G["checked"].call_args.args
                self.assertEqual(argv[4].name, f"test_dxa_cold_kpair_{stage.feature}.py")
                self.assertIn("--verify-only", argv)
                self.assertEqual(argv[-6:-2], ["--" + stage.off.lower() + "-off-binary", previous / G["ELF"],
                                                "--" + stage.off.lower() + "-off-build-receipt", previous / G["BUILD"]])

    def test_interpreter_neighbours_cannot_override_make_tools(self):
        sibling = self.config / "bin"
        sibling.mkdir()
        for name in ("git", "python3", "ld", "as", "perl"):
            path = sibling / name
            path.write_text("#!/bin/sh\nexit 91\n")
            path.chmod(0o700)
        exact = str(sibling / "python3.12")
        with mock.patch.object(sys, "executable", exact):
            self.assertEqual(G["environment"]()["PATH"], "/usr/bin:/bin")
            for stage in G["SEQUENCE"]:
                argv = stage.command(self.root, "/verilator", "strict", self.config)
                self.assertIn("W16_COLD_PYTHON=" + exact, argv)

    def test_old_environment_does_not_leak(self):
        with mock.patch.dict(os.environ, MAKEFLAGS="--touch", CXX="/untrusted", VERILATOR_BIN="foreign"):
            for key in ("MAKEFLAGS", "CXX", "VERILATOR_BIN"):
                self.assertNotIn(key, G["environment"]())


if __name__ == "__main__":
    unittest.main()
