# SPDX-License-Identifier: Apache-2.0
"""Inert P247 evidence tests. No model is built, linked or executed."""

from pathlib import Path
import runpy
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
CHECK = runpy.run_path(str(ROOT / "sim/common/dxa_cold_kpair/test_dxa_cold_kpair_second_read_failure.py"))
MODEL = CHECK["MODEL"]


class TestColdFailureIntegrity(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.ver = self.root / "bin/verilator"
        self.commands = {"verilator-version": [str(self.ver), "--version"]}

    def test_file_driver_requires_the_observed_cross_lane_schedule(self):
        check = CHECK["PREV"]["file_cfg_schedule"]
        summary = dict(install_cmd=100, install_paid=119, install_held=11, close_cmd=310, close_paid=329,
                       close_held=11, ack=331, quiet_tail_samples=4, fault=0, timeout=0)
        rows = [(101, 0, 0, 161), (101, 1, 0, 193), (104, 0, 1, 161), (107, 1, 1, 193),
                (311, 0, 0, 156), (311, 1, 0, 252), (314, 1, 1, 252), (317, 0, 1, 156)]
        error = summary | dict(close_cmd=0, close_paid=0, close_held=0, ack=0, quiet_tail_samples=0)
        for failed, state, trace in ((False, summary, rows), (True, error, rows[:4])):
            check(state, trace, failed=failed, cycles=335)
            for i in range(2, len(trace), 4):
                a, b = trace[i:i+2]
                # These changes leave every response after its own request
                # and before the typed payment, with the right per-lane tag.
                for replacement in ([(a[0], *b[1:]), (b[0], *a[1:])], [(a[0]+1, *a[1:]), b]):
                    with self.subTest(failed=failed, replacement=replacement), \
                            self.assertRaisesRegex(ValueError, "file driver CFG"):
                        check(state, trace[:i] + replacement + trace[i+2:], failed=failed, cycles=335)
            for key in ("install_paid", "install_held", "close_held"):
                with self.assertRaisesRegex(ValueError, "file driver"):
                    check(state | {key: state[key]+1}, trace, failed=failed, cycles=335)
        for ack, cycles in ((330, 334), (332, 336), (331, 336)):
            with self.assertRaisesRegex(ValueError, "file driver close ACK"):
                check(summary | {"ack": ack}, rows, failed=False, cycles=cycles)

    def test_guard_slots_and_serializer_bound_the_trace(self):
        check = CHECK["PREV"]["exact_guard"]
        # The last seven bytes of beat 10 require three fragments. All
        # three still target beat 10. Permit a reply on one port with
        # an admission on the other, and cross-beat reply inversion.
        beats = [9]*8 + [10]*10
        issued = [103+24*i for i in range(18)]
        paid = [c+24 for c in issued]
        paid[7:9] = [311, 310]
        tags = [130, 129, 132, 131, 134, 133, 136, 135, 138, 137,
                140, 139, 142, 141, 144, 143, 146, 145]
        last = paid[-1]+3
        def replay(takes=issued, responses=paid, addresses=beats, tokens=tags, end=last):
            rows = []
            for i, (req, rsp, beat, tag) in enumerate(zip(takes, responses, addresses, tokens, strict=True)):
                rows.extend([(req, i%2, 0, tag, beat), (rsp, i%2, 1, tag, 0)])
            current = [set(tokens[0::2]), set(tokens[1::2])]
            return check(sorted(rows), [{208}, {208}], current, [33, 65, 28, 124], 95, last+4, last+9,
                         consume=100, last_byte=end, size=127)

        self.assertEqual(replay(), (103, {9, 10}))
        for error, change in [
                ("before slot", dict(takes=[102]+issued[1:])),
                ("multiple admissions", dict(takes=[103, 103]+issued[2:])),
                ("lane edge", dict(takes=issued[:2]+[paid[0]]+issued[3:])),
                ("before slot", dict(takes=issued[:2]+[paid[0]+4]+issued[3:])),
                ("ordered retirement", dict(responses=paid[:7]+[315]+paid[8:])),
                ("native issue", dict(responses=[issued[0]+3]+paid[1:])),
                ("two stock", dict(responses=[134, 134]+paid[2:])),
                ("same-beat", dict(responses=[140, 138]+paid[2:])),
                ("same-beat", dict(responses=[138, 139]+paid[2:])),
                ("last byte", dict(end=last-1)),
                ("beat sequence", dict(addresses=[10]+beats[1:])),
                ("parity class", dict(tokens=tags[:-1]+[147]))]:
            with self.subTest(error=error, change=change), self.assertRaisesRegex(ValueError, error):
                replay(**change)

    def test_exact_tool_inputs_and_version(self):
        table = CHECK["HOST_ROLES"]
        self.ver.parent.mkdir()
        self.ver.write_bytes(b"test wrapper, never executed")
        self.ver.chmod(0o700)
        tools = {}
        for key in table["VERILATOR_INPUTS"]:
            path = self.root / key
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text(key)
            tools[key] = CHECK["sha"](path)
        self.assertEqual(len(tools), 3)
        pin = CHECK["pinned_frontend"]
        version = table["VERILATOR_VERSION"]
        with mock.patch.dict(table, VERILATOR_INPUTS=tools, VERILATOR_WRAPPER=CHECK["sha"](self.ver)):
            self.assertEqual(pin(self.ver, version), {str(self.root / key): sha for key, sha in tools.items()})
            for bad in (b"Verilator 5.050 wrong\n", version + b"extra\n", version.rstrip()):
                with self.assertRaisesRegex(ValueError, "exact version"):
                    pin(self.ver, bad)
            for key in tools:
                path = self.root / key
                path.write_text("changed")
                with self.assertRaisesRegex(ValueError, "pinned Verilator input"):
                    pin(self.ver, version)
                path.write_text(key)
            self.ver.write_bytes(b"other wrapper")
            with self.assertRaisesRegex(ValueError, "pinned Verilator wrapper"):
                pin(self.ver, version)

    def test_elapsed_is_typed_and_bounded(self):
        for limit in (CHECK["CASE_LIMIT"], 180, 230, *CHECK["PROFILES"].values()):
            upper = limit * 1_000_000_000
            for value in (1, upper):
                self.assertTrue(CHECK["within_limit"](value, limit))
            for value in (True, 1.0, None, -1, 0, upper + 1):
                self.assertFalse(CHECK["within_limit"](value, limit))

    def test_file_offsets_and_short_final_feeder_reads(self):
        for first, start in ((True, 0x25F), (False, 0x240)):
            for size in range(1, 162):
                count, addr = 0, start
                while addr < start + size:
                    addr += next(width for width in (8, 4, 2, 1)
                                 if not addr % width and addr + width <= start + size)
                    count += 1
                self.assertEqual(CHECK["feeder_reads"](size, first), count, (first, size))
            for size in (0, 162):
                with self.assertRaisesRegex(ValueError, "invalid gzip frame span"):
                    CHECK["feeder_reads"](size, first)

    def test_translation_and_split_transcripts_exclude_rehashed_errors(self):
        roles = CHECK["HOST_ROLES"]
        report = ("- V e r i l a t i o n   R e p o r t: Verilator 5.050 2026-07-01 rev v5.050\n"
                  "- Verilator: Built from 1.001 MB sources in 3 modules, into 2.000 MB in 1 C++ files needing 1.000 MB\n"
                  "- Verilator: Walltime 1.009 s (elab=0.111, cvt=0.222, bld=0.000); cpu 1.000 s on 1 threads; "
                  "allocated 1.011 MB\n")
        roles["_translation_report"](report, 1)
        for bad in ("", "fatal error\n" + report, report + "%Warning\n", report.replace("rev v5", "rev other"),
                    report.replace("1 C++", "2 C++")):
            with self.assertRaisesRegex(ValueError, "translation report"):
                roles["_translation_report"](bad, 1)

        obj, include = self.root / "obj", self.root / "include"
        units = {"model": ["obj/test.o"], "runtime": ["obj/verilated.o"]}
        common = " ".join(roles["_SPLIT_OPTIONS"])
        base = f"-I. -MMD -I{include} -I{include}/vltstd {common}"
        commands = [f"/usr/bin/g++ -O0 {base} -MF test.d -MT test.o -c -o test.o test.cpp",
                    f"/usr/bin/g++ -Os {base} -MF verilated.d -MT verilated.o -c -o verilated.o {include}/verilated.cpp",
                    "rm libverilated.verilator_deplist.tmp test__ALL.verilator_deplist.tmp"]
        lines = "\n".join(commands)
        check = roles["_split_log"]
        check(lines, obj, "test", include, units)
        check(f"make: Entering directory '{obj}'\n{lines}\nmake: Leaving directory '{obj}'", obj, "test", include, units)
        for bad in ("", "fatal error", lines + "\nmore", lines.replace("-O0", "-O1"),
                    lines.replace("/usr/bin/g++", "other"), lines.replace("-c", "-DBYPASS -c"),
                    lines.replace("test.cpp", "verilated.cpp"), "\n".join(commands[::-1])):
            with self.assertRaises(ValueError):
                check(bad, obj, "test", include, units)

    def test_crossed_archives_and_dependency_aliases(self):
        obj = self.root / "obj"
        obj.mkdir()
        model = (MODEL, MODEL + "__Syms__Slow")
        runtime = ("verilated", "verilated_threads")
        classes = obj / (MODEL + "_classes.mk")
        classes.write_text(f"VM_CLASSES_FAST += {model[0]}\nVM_SUPPORT_FAST +=\nVM_CLASSES_SLOW +=\n"
                           f"VM_SUPPORT_SLOW += {model[1]}\nVM_GLOBAL_FAST += {' '.join(runtime)}\nVM_GLOBAL_SLOW +=\n")
        for name in model + runtime:
            # Distinct, tiny relocatables. No model is built or run.
            source = name + ".cpp"
            if name in runtime:
                source = str(self.root / "share/verilator/include" / source)
            cpp = obj / source
            cpp.parent.mkdir(parents=True, exist_ok=True)
            cpp.write_text(f"int {name}() {{ return 0; }}\n")
            subprocess.run(["/usr/bin/g++", "-c", cpp, "-o", obj / (name + ".o")], check=True)
            (obj / (name + ".d")).write_text(f"{name}.o: {source}\n")

        def archive(label, roles):
            path = "obj/" + (MODEL + "__ALL.a" if label == "model" else "libverilated.a")
            (self.root / path).unlink(missing_ok=True)
            cmd = ["/usr/bin/ar", "t", path]
            self.commands[label + "-members"] = cmd
            subprocess.run([cmd[0], "rcT", path, *("obj/" + name + ".o" for name in roles)],
                           cwd=self.root, check=True)
            (self.root / (label + "-members.log")).write_bytes(subprocess.check_output(cmd, cwd=self.root))

        check = CHECK["inspect_archives"]
        archive("model", model)
        archive("runtime", runtime)
        members = check(self.root, self.commands)
        self.assertEqual(len(members), 4)
        for role in CHECK["SOURCES"]:
            cpp = self.root / role.name
            cpp.write_text(f"int {role.stem}() {{ return 0; }}\n")
            subprocess.run(["/usr/bin/g++", "-c", cpp, "-o", cpp.with_suffix(".o")], check=True)

        def inputs():
            return CHECK["HOST_ROLES"]["compiler_inputs"](self.root, MODEL, members)

        original = inputs()
        self.assertEqual(len(original), 12)
        for name in (MODEL + ".cpp", "verilated.cpp"):
            parent = obj if name.startswith(MODEL) else self.root / "share/verilator/include"
            source = parent / name
            saved = source.read_bytes()
            source.unlink()
            with self.assertRaises((FileNotFoundError, ValueError)):
                check(self.root, self.commands)
            source.write_bytes(saved)
        caller = self.root / "dxa_cold_kpair_sim_runner.o"
        untouched = caller.read_bytes()
        for bad in (b"", (self.root / "dxa_hbm_phy_media.o").read_bytes(), (obj / (MODEL + ".o")).read_bytes()):
            caller.write_bytes(bad)
            with self.assertRaises(ValueError):
                inputs()
        caller.write_bytes(untouched)
        one, two = [obj / (name + ".o") for name in model]
        first, second = one.read_bytes(), two.read_bytes()
        one.write_bytes(second)
        two.write_bytes(first)
        with self.assertRaisesRegex(ValueError, "file symbol"):
            inputs()
        one.write_bytes(first)
        two.write_bytes(second)
        failure = self.root / "build-failure.json"
        failure.write_text("{}")
        with self.assertRaisesRegex(ValueError, "residual build failure"):
            inputs()
        failure.unlink()
        self.assertEqual(inputs(), original)
        baseline = CHECK["linkage_digest"](self.root, members)
        with (obj / (MODEL + ".o")).open("ab") as stream:
            stream.write(b"changed object")
        self.assertEqual(check(self.root, self.commands), members)
        self.assertNotEqual(CHECK["linkage_digest"](self.root, members), baseline)
        self.assertNotEqual(inputs(), original)
        for bad in (runtime[:1], runtime[::-1], runtime + model[1:]):
            archive("runtime", bad)
            with self.assertRaisesRegex(ValueError, "runtime archive members"):
                check(self.root, self.commands)
        archive("runtime", runtime)
        archive("model", (model[0], runtime[0]))
        with self.assertRaisesRegex(ValueError, "model archive members"):
            check(self.root, self.commands)
        archive("model", model)
        dep = obj / (MODEL + ".d")
        for text in (f"other.o: {MODEL}.cpp", f"{MODEL}.o: elsewhere/{MODEL}.cpp",
                     f"{MODEL}.o: {MODEL}.cpp\nother.o: other.cpp"):
            dep.write_text(text)
            with self.assertRaisesRegex(ValueError, "dependency ownership"):
                check(self.root, self.commands)
        dep.write_text(f"{MODEL}.o: {MODEL}.cpp")
        runtime_dep = obj / "verilated.d"
        content = runtime_dep.read_bytes()
        runtime_dep.write_text("verilated.o: verilated.cpp")
        with self.assertRaisesRegex(ValueError, "dependency ownership"):
            check(self.root, self.commands)
        runtime_dep.write_bytes(content)
        alias = obj / (model[1] + ".o")
        for bad in (b"\x7fELF", Path("/usr/bin/true").read_bytes(), (obj / (MODEL + ".o")).read_bytes()):
            alias.write_bytes(bad)
            with self.assertRaisesRegex(ValueError, "linked object|relocatable"):
                check(self.root, self.commands)
        alias.unlink()
        alias.hardlink_to(obj / (MODEL + ".o"))
        with self.assertRaisesRegex(ValueError, "aliased linked object"):
            check(self.root, self.commands)


if __name__ == "__main__":
    unittest.main()
