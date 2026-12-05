# SPDX-License-Identifier: Apache-2.0
"""Run with unittest discovery; set W15_TEST_YOSYS to a Slang-enabled Yosys for the live canary."""

from dataclasses import replace
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

import run_noc_coh_formal as runner
from w15_native_assertion_fixture import synthetic_native


START = "Solving problem with 166849 variables and 454488 clauses.."
YES = "SAT solving finished - model found:"
NO = "SAT solving finished - no model found."
END = "W15_COVER_QUERY_END"
CELLS = """  cell $cover $one
    connect \\A \\a
    connect \\EN \\en
  end
  cell $cover $two
    connect \\EN \\en
    connect \\A \\b
  end
"""


def transcript(*terminals):
    lines = ["-- Running command `log W15_COVER_QUERY_BEGIN_0; sat ...' --"]
    for i, terminal in enumerate(terminals):
        lines.extend((f"W15_COVER_QUERY_BEGIN_{i}", START, terminal))
    return "\n".join([*lines, END, "End of script."])


def spec():
    return runner.FormalHarnessSpec(
        "canary", "sat_cover_canary", 3, 3, ("canary.sv",), include_dirs=(), defines=(),
        assert_mode="yosys_sat_seq", min_expected_covers=2,
    )


class CoverParserTests(unittest.TestCase):
    def test_exactly_one_real_terminal_per_query(self):
        self.assertEqual(runner.parse_sat_cover_results(transcript(YES, YES), 2), ["REACHED", "REACHED"])
        for negative in (NO, NO.upper()):
            with self.subTest(negative=negative):
                log = transcript(YES, negative).replace("\n", "\r\n")
                self.assertEqual(runner.parse_sat_cover_results(log, 2), ["REACHED", "NO_MODEL"])

    def test_closed_on_missing_reordered_duplicate_and_unframed_markers(self):
        clean = transcript(YES, NO)
        for bad in (
            "", clean.replace(END, ""), clean.replace("W15_COVER_QUERY_BEGIN_1", END),
            clean.replace("W15_COVER_QUERY_BEGIN_1", "W15_COVER_QUERY_BEGIN_0"),
            clean.replace("W15_COVER_QUERY_BEGIN_1", "W15_COVER_QUERY_BEGIN_2"),
            clean.replace("W15_COVER_QUERY_BEGIN_1", "W15_COVER_QUERY_BEGIN_01"),
            clean.replace("W15_COVER_QUERY_BEGIN_1", "W15_COVER_QUERY_BAD"),
            clean + "\n" + END, START + "\n" + clean, clean + "\n" + NO,
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                runner.parse_sat_cover_results(bad, 2)
        for wrong_count in (0, 1, 3):
            with self.subTest(expected=wrong_count), self.assertRaises(ValueError):
                runner.parse_sat_cover_results(clean, wrong_count)

    def test_closed_on_truncated_duplicate_ambiguous_or_unissued_sat_queries(self):
        for bad_chunk in (
            START, YES, YES + "\n" + START, START + "\n" + YES + "\n" + NO,
            START + "\n" + YES + "\n" + YES, START + "\n" + START + "\n" + YES,
            START + "\nSAT solving timed out.", START + "\nSAT proof finished - SUCCESS!",
            START + "\nSAT solving finished - model found: probably",
            START + "\n" + YES + "\nSAT solving finished - unknown",
            "Solving problem with unknown count\n" + YES,
        ):
            with self.subTest(bad=bad_chunk), self.assertRaises(ValueError):
                runner.parse_sat_cover_results("W15_COVER_QUERY_BEGIN_0\n" + bad_chunk + "\n" + END, 1)

    def test_rtlil_inventory_is_complete_unique_and_not_partly_parsed(self):
        ids = [("$one", "\\a", "\\en"), ("$two", "\\b", "\\en")]
        for data in (CELLS, CELLS.replace("\n", "\r\n")):
            self.assertEqual(runner.parse_sat_cover_cells(data), (2, ids, None))
        for bad in (
            CELLS.replace("$two", "$one"), CELLS.replace("$two", ""), CELLS.replace("$one", "$one extra"),
            CELLS.replace("\\A \\a", "\\EN \\a"), CELLS.replace("connect \\EN \\en", "connect \\EN"),
            CELLS.replace("\\A \\b", "\\A \\b [0]"), CELLS.replace("  end\n", "\n", 1),
        ):
            with self.subTest(bad=bad):
                total, cells, error = runner.parse_sat_cover_cells(bad)
                self.assertEqual(total, 2)
                self.assertEqual(cells, [])
                self.assertTrue(error)

    def mocked_harness(self, log="", *, rc=0, timeout=False, dumped=CELLS, old_dump=False, minimum=2):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dumped_at = root / "canary" / "canary_cover.il"
            if old_dump:
                dumped_at.parent.mkdir()
                dumped_at.write_text(CELLS)

            def fake(cmd, **_kwargs):
                script = cmd[-1]
                result = dict(command=script, returncode=0, elapsed_sec=0.01, timed_out=False, stderr="")
                if "dump -o" in script:
                    if dumped is not None:
                        dumped_at.write_text(dumped)
                    result["stdout"] = ""
                elif "read_rtlil" in script:
                    self.assertEqual(script.count("log W15_COVER_QUERY_BEGIN_"), 2)
                    self.assertTrue(script.endswith("log " + END))
                    result.update(stdout=log, returncode=rc, timed_out=timeout)
                else:
                    result["stdout"] = synthetic_native(spec().assert_mode, spec().bmc_depth)
                return result

            with patch.object(runner, "run_subprocess", fake):
                return runner.run_formal_harness(
                    replace(spec(), min_expected_covers=minimum), root, root, "yosys", "", "", 2, False, {},
                )

    def test_report_separates_witnesses_from_unsatisfiable_queries(self):
        for terminal, status, count, verdict in ((YES, "REACHED", 2, "PASS"), (NO, "NO_MODEL", 1, "FAIL")):
            result = self.mocked_harness(transcript(YES, terminal))
            self.assertEqual((result["verdict"], result["cover_verdict"]), (verdict, verdict))
            cover = result["cover"]
            self.assertEqual((cover["covers_reached"], cover["covers_total"]), (count, 2))
            self.assertEqual(cover["queries"], [
                {"index": 0, "cell": "$one", "status": "REACHED"},
                {"index": 1, "cell": "$two", "status": status},
            ])

    def test_failed_timed_out_and_incomplete_runs_cannot_credit_witnesses(self):
        valid = transcript(YES, YES)
        for log, args in ((valid, {"rc": 1}), (valid, {"timeout": True}), (valid.replace(END, ""), {})):
            with self.subTest(args=args, log=log):
                result = self.mocked_harness(log, **args)
                cover = result["cover"]
                self.assertEqual((result["verdict"], cover["covers_reached"], cover["covers_total"]), ("FAIL", 0, 2))
                self.assertEqual([q["status"] for q in cover["queries"]], ["UNKNOWN", "UNKNOWN"])
                self.assertTrue(cover["error"])

    def test_xy_cover_spec_includes_logged_post_reset_events_and_all_authored_sites(self):
        xy = next(h for h in runner.FORMAL_HARNESS_SPECS if h.harness_id == "formal_noc_xy_deadlock")
        self.assertGreaterEqual(xy.bmc_depth, 4)
        # Registered events first reach the sampled cover predicates at frame 5.
        self.assertGreaterEqual(xy.cover_depth, 5)
        # Check the complete straight-line inventory in the XY harness, not the
        # lower generic minimum shared by the other formal configurations.
        source = Path(__file__).with_name("formal_noc_xy_deadlock.sv").read_text()
        authored = len(re.findall(r"^\s*cover\s*\(", source, re.MULTILINE))
        self.assertEqual(authored, 12)
        self.assertEqual(xy.min_expected_covers, authored)
        # Even 11 model-bearing queries must not excuse one lost cover cell.
        truncated = "".join(
            f"  cell $cover $site{i}\n    connect \\A \\a\n    connect \\EN \\en\n  end\n"
            for i in range(authored - 1)
        )
        result = self.mocked_harness(dumped=truncated, minimum=xy.min_expected_covers)
        self.assertEqual(result["cover"]["covers_total"], 11)
        self.assertEqual(result["verdict"], "FAIL")
        self.assertNotIn("read_rtlil", result["cover"]["command"])

    def test_report_does_not_query_stale_incomplete_or_undersized_inventory(self):
        for args, total in (
            ({"dumped": None, "old_dump": True}, 0),
            ({"dumped": CELLS.replace("connect \\A \\b", "connect \\A \\b [0]")}, 2),
            ({"minimum": 3}, 2),
        ):
            with self.subTest(args=args):
                result = self.mocked_harness(transcript(YES, YES), **args)
                cover = result["cover"]
                self.assertEqual((result["verdict"], cover["covers_reached"], cover["covers_total"]), ("FAIL", 0, total))
                self.assertNotIn("read_rtlil", cover["command"])
                self.assertTrue(cover["error"])

    @unittest.skipUnless(os.environ.get("W15_TEST_YOSYS"), "set W15_TEST_YOSYS to a Slang-enabled Yosys")
    def test_live_harness_reachable_and_impossible_covers(self):
        yosys = os.environ["W15_TEST_YOSYS"]
        template = """module sat_cover_canary(input logic clk, input logic a, input logic b);
          always_ff @(posedge clk) begin
            assume (a);
            assert (a | b);
            cover (a & b);
            cover (%s);
          end
        endmodule
        """
        for expression, expected, verdict in (
            ("a & !b", ["REACHED", "REACHED"], "PASS"),
            ("!a & b", ["NO_MODEL", "REACHED"], "FAIL"),
        ):
            with self.subTest(expression=expression), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / "canary.sv").write_text(template % expression)
                # The canary uses a fresh repo root; supply the real runner's
                # tracked file list under that root, not a stale host include.
                project_root = Path(runner.__file__).resolve().parents[4]
                filelist = root / runner.CONFIG_FILELIST
                filelist.parent.mkdir(parents=True)
                filelist.write_bytes((project_root / runner.CONFIG_FILELIST).read_bytes())
                env = {**os.environ, "W15_FORMAL_CONFIG_DIR": str(root)}
                result = runner.run_formal_harness(spec(), root, root, yosys, "", "", 15, False, env)
                self.assertEqual(result["assertion_verdict"], "PASS", result.get("bmc"))
                cover = result["cover"]
                self.assertEqual((result["verdict"], result["cover_verdict"]), (verdict, verdict), cover)
                self.assertEqual(sorted(q["status"] for q in cover["queries"]), expected, cover)
                self.assertEqual((cover["covers_reached"], cover["covers_total"]), (expected.count("REACHED"), 2))


if __name__ == "__main__":
    unittest.main()
