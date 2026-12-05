# SPDX-License-Identifier: Apache-2.0
"""Offline VC tests. Yosys invocations are intercepted; no solver is needed."""
from dataclasses import replace
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

import run_noc_coh_formal as runner
from w15_native_assertion_fixture import synthetic_native
import w15_vc_cover_sites as vc

VC = next(h for h in runner.FORMAL_HARNESS_SPECS if h.harness_id == "formal_noc_vc_credit")
# Independent expected names/frames in the original authored source order.
EXPECTED = (
    ("credit_empty_p0_vc0", 8), ("credit_full_after_tx_p0_vc0", 6),
    ("sim_send_return_mid_credit_p0_vc0", 6), ("raw_credit_underflow_p0_vc0", 6),
    ("raw_credit_overflow_p0_vc0", 6), ("age_escalation_grant", 6),
    ("age_last_requester_granted", 6), ("dual_output_valid_p0_p1_grant_p0_vc0", 6),
    ("output4_valid_with_swa_conflict_recorded", 6),
)
START = "Solving problem with 25 variables and 30 clauses.."
YES = "SAT solving finished - model found:"
NO = "SAT solving finished - no model found."


def transcript(terminals):
    lines = []
    for i, term in enumerate(terminals):
        lines.extend((f"W15_COVER_QUERY_BEGIN_{i}", START, term))
    return "\n".join([*lines, "W15_COVER_QUERY_END"])


def fixture(moved=False):
    """Construct fresh source ranges and lowered IDs without using the mapper."""
    original = Path(__file__).with_name("formal_noc_vc_credit.sv").read_text()
    rows = list(re.finditer(r"(?m)^[ \t]*cover[ \t]*\(([^;\n]+)\);[ \t]*$", original))
    assert len(rows) == len(EXPECTED)
    source = original[:rows[0].start()]
    if moved:
        source += '            // cover (1); should not count\n\n'
    order = list(range(9))
    if moved:
        order.reverse()
    native = {}
    declarations = []
    blocks = []
    en = "$otherE" if moved else "$enable"

    def point():
        return (source.count("\n") + 1, len(source.rsplit("\n", 1)[-1].encode("utf-8")) + 1)

    for j, n in enumerate(order):
        source += "            " if j % 2 == 0 else " /* unrelated gap */ "
        beg = point()
        pred = rows[n][1]
        if moved:
            pred = pred.replace("&&", "/* tokens unchanged */ &&\n                ")
        source += f"cover ({pred});"
        end = point()
        if moved or j % 2:
            source += "\n"
        a = "$A" + str(n + (80 if moved else 0))
        cell = "$site" + str(n + (40 if moved else 0))
        span = (*beg, *end)
        native[cell] = (*EXPECTED[n], a, en, list(span))
        declarations.append(f"  wire {a}\n")
        blocks.append(
            f'  attribute \\src "{vc.SOURCE}:{beg[0]}.{beg[1]}-{end[0]}.{end[1]}"\n'
            f"  cell $cover {cell}\n    connect \\EN {en}\n    connect \\A {a}\n  end\n"
        )
    source += original[rows[-1].end():]
    # Native query order must not be used as the key, even for same-line covers.
    blocks = blocks[3:] + blocks[:3]
    head = f"module \\{VC.top_module}\n" + f"  wire {en}\n" + "".join(declarations)
    return source, head, blocks, native


def execute(source, dumped, *, spec=VC, log=None, rc=0, timeout=False, assertion_ok=True):
    commands = []
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        sv_path = root / vc.SOURCE
        sv_path.parent.mkdir(parents=True)
        if source is not None:
            sv_path.write_text(source)
        il_path = root / spec.harness_id / f"{spec.harness_id}_cover.il"

        def fake(cmd, **_kwargs):
            script = cmd[-1]
            commands.append(script)
            rec = dict(command=script, returncode=0, elapsed_sec=0.01, timed_out=False, stderr="", stdout="")
            if "dump -o" in script:
                il_path.write_text(dumped)
            elif script.startswith("read_rtlil"):
                rec.update(stdout=log if log is not None else transcript([YES] * 9),
                           returncode=rc, timed_out=timeout)
            else:
                rec.update(stdout=synthetic_native(spec.assert_mode, spec.bmc_depth) if assertion_ok else "proof failed",
                           returncode=0 if assertion_ok else 1)
            return rec

        with patch.object(runner, "run_subprocess", fake):
            result = runner.run_formal_harness(spec, root, root, "yosys", "", "", 5, False, {})
    return result, commands


class VcCoverTests(unittest.TestCase):
    def test_each_label_uses_its_actual_pins_and_own_exact_frame_after_reordering(self):
        self.assertEqual((VC.bmc_depth, VC.cover_depth, VC.min_expected_covers), (6, 6, 9))
        for moved in (False, True):
            source, head, blocks, native = fixture(moved)
            result, commands = execute(source, head + "".join(blocks) + "end\n")
            self.assertEqual((result["verdict"], result["assertion_verdict"], result["cover_verdict"]),
                             ("PASS", "PASS", "PASS"), result)
            self.assertEqual(result["cover_depth_mode"], "per_site_exact")
            self.assertEqual((result["bmc"]["steps_checked"], result["cover"]["covers_reached"]), (6, 9))
            self.assertIn("-tempinduct-baseonly -maxsteps 6 -set-assumes -prove-asserts -verify", commands[0])
            queries = result["cover"]["queries"]
            self.assertEqual(len(queries), 9)
            self.assertEqual({q["cell"] for q in queries}, set(native))
            expected_cmds = []
            for q in queries:
                label, depth, a, en, span = native[q["cell"]]
                self.assertEqual((q["label"], q["frame"], q["A"], q["EN"], q["span"], q["source"]),
                                 (label, depth, a, en, span, vc.SOURCE))
                self.assertEqual(q["status"], "REACHED")
                expected_cmds += [f"log W15_COVER_QUERY_BEGIN_{q['index']}",
                                  f"sat -set-assumes -set-at {depth} {en} 1 -set-at {depth} {a} 1 -seq {depth}"]
            self.assertEqual(commands[2].split("; ")[1:],
                             ["chformal -cover -remove", *expected_cmds, "log W15_COVER_QUERY_END"])

    def test_rejects_missing_changed_duplicate_or_unsupported_source_before_issuing_sat(self):
        s, head, blocks, _ = fixture()
        needle = "cover (cred_empty[0][0]);"
        for malformed in (
            None, s.replace(needle, ""), s.replace(needle, needle + needle),
            s.replace(needle, needle + "cover (1);"), s.replace(needle, "cover (cred_empty[0][1]);"),
            s.replace(needle, "cover property (cred_empty[0][0]);"),
            s.replace("cover (cred_full[0][0] &&", "cover (cred_full[0][0] & &"),
        ):
            with self.subTest(missing=malformed is None):
                result, commands = execute(malformed, head + "".join(blocks) + "end\n")
                self.assertEqual(result["verdict"], "FAIL")
                self.assertTrue(result["cover"]["error"])
                self.assertEqual(result["cover"]["queries"], [])
                self.assertEqual(result["cover"]["covers_reached"], 0)
                self.assertEqual(len(commands), 2)

    def test_rejects_incomplete_duplicate_or_foreign_native_bindings_before_issuing_sat(self):
        source, head, blocks, _ = fixture()
        first = blocks[0]
        origin = first.splitlines(keepends=True)[0]
        # First block is site 3 after synthetic reordering.
        for case, header, cells in (
            ("missing", head, blocks[:-1]),
            ("extra", head, [*blocks, first.replace("$site3", "$extra")]),
            ("reused span", head, [first.replace(origin, blocks[1].splitlines(True)[0]), *blocks[1:]]),
            ("duplicate origin", head, [origin + first, *blocks[1:]]),
            ("foreign", head, [first.replace(vc.SOURCE, "other.sv"), *blocks[1:]]),
            ("wrong column", head, [re.sub(r"([0-9]+)\.[0-9]+-", r"\1.9999-", first), *blocks[1:]]),
            ("missing origin", head, [first[len(origin):], *blocks[1:]]),
            ("aliased A/EN", head, [first.replace("\\A $A3", "\\A $enable"), *blocks[1:]]),
            ("aliased pair", head, [first.replace("\\A $A3", "\\A $A4"), *blocks[1:]]),
            ("vector", head.replace("wire $A3", "wire width 2 $A3"), blocks),
            ("undeclared", head.replace("  wire $A3\n", ""), blocks),
            ("constant", head, [first.replace("\\A $A3", "\\A 1'1"), *blocks[1:]]),
            ("hierarchy", head.replace(VC.top_module, "other_module"), blocks),
        ):
            with self.subTest(case=case):
                result, commands = execute(source, header + "".join(cells) + "end\n")
                self.assertEqual(result["verdict"], "FAIL")
                self.assertEqual(result["cover"]["queries"], [])
                self.assertTrue(result["cover"]["error"])
                self.assertEqual(result["cover"]["covers_total"], len(cells))
                self.assertEqual(len(commands), 2)

    def test_no_model_timeout_and_incomplete_or_failed_batch_are_not_passes(self):
        source, head, blocks, _ = fixture()
        il = head + "".join(blocks) + "end\n"
        good = transcript([YES] * 9)
        result, _ = execute(source, il, log=transcript([NO] + [YES] * 8))
        self.assertEqual((result["verdict"], result["cover"]["covers_reached"]), ("FAIL", 8))
        self.assertEqual(result["cover"]["queries"][0]["status"], "NO_MODEL")
        self.assertEqual(result["cover"]["queries"][0]["label"], "raw_credit_underflow_p0_vc0")
        for options in ({"rc": 1}, {"timeout": True}, {"log": good.replace("W15_COVER_QUERY_END", "")}):
            result, _ = execute(source, il, **options)
            self.assertEqual((result["verdict"], result["cover"]["covers_reached"]), ("FAIL", 0))
            self.assertTrue(all(q["status"] == "UNKNOWN" for q in result["cover"]["queries"]))
            self.assertEqual(len(result["cover"]["queries"]), 9)
        result, _ = execute(source, il, assertion_ok=False)
        self.assertEqual((result["verdict"], result["assertion_verdict"], result["cover_verdict"]),
                         ("FAIL", "FAIL", "PASS"))

    def test_non_vc_default_does_not_use_vc_labels_frames_or_source(self):
        spec = replace(VC, harness_id="other", top_module="other", min_expected_covers=1, cover_depth=3)
        il = "  cell $cover $one\n    connect \\A \\a\n    connect \\EN \\en\n  end\n"
        result, commands = execute(None, il, spec=spec, log=transcript([YES]))
        self.assertEqual(result["verdict"], "PASS")
        self.assertNotIn("cover_depth_mode", result)
        self.assertEqual(result["cover"]["queries"], [{"index": 0, "cell": "$one", "status": "REACHED"}])
        self.assertEqual(commands[2].split("; ")[1:], [
            "chformal -cover -remove", "log W15_COVER_QUERY_BEGIN_0",
            "sat -set-assumes -set-at 3 \\en 1 -set-at 3 \\a 1 -seq 3", "log W15_COVER_QUERY_END",
        ])


if __name__ == "__main__":
    unittest.main()
