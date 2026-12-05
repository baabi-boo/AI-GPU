# SPDX-License-Identifier: Apache-2.0
"""Stock MOESI cover inventory and runner seam tests; never invokes native tools."""
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

import run_noc_coh_formal as runner
import w15_moesi_cover_sites as moesi
from w15_native_assertion_fixture import synthetic_native

SOURCE = Path(__file__).with_name("formal_moesi_invariants.sv").read_text(encoding="utf-8")
SPEC = next(s for s in runner.FORMAL_HARNESS_SPECS if s.harness_id == "formal_moesi_invariants")
YES = "SAT solving finished - model found:"
NO = "SAT solving finished - no model found."


def origin(source, match, group):
    """Independent byte-column calculation for the one-line authored fixture."""
    start, end = match.span(group)
    line = source.count("\n", 0, start) + 1
    offset = source.rfind("\n", 0, start) + 1
    lo = len(source[offset:start].encode("utf-8")) + 1
    hi = len(source[offset:end].encode("utf-8")) + 1
    return f'  attribute \\src "{moesi.SOURCE}:{line}.{lo}-{line}.{hi}"\n'


def fixture(source=SOURCE, order=None, prefix="$site"):
    """Synthetic lowered inventory only; dummy gates are not a hardware model."""
    spans = list(re.finditer(r"(cover \((.+)\);)", source))
    assert len(spans) == 13
    guard = re.search(r"if \((!reset && \(f_cyc_q >= 8'd2\))\) begin", source)
    assert guard
    lines = [f"module \\{moesi.TOP}\n", "  attribute \\init 1'0\n  wire $en\n"]
    pairs, covers = [], []

    def sample(src, name, d, q):
        return (src + f"  cell $dff {name}\n"
                "    parameter \\WIDTH 1\n    parameter \\CLK_POLARITY 1\n"
                f"    connect \\Q {q}\n    connect \\D {d}\n    connect \\CLK \\clk\n  end\n")

    def logic(src, name, y):
        return (src + f"  cell $logic_and {name}\n    parameter \\Y_WIDTH 1\n"
                f"    connect \\Y {y}\n    connect \\A 1'1\n    connect \\B 1'1\n  end\n")

    lines += [logic(origin(source, guard, 1), "$guardcell", "$guard"),
              "  cell $mux $guardmux\n    parameter \\WIDTH 1\n"
              "    connect \\A 1'0\n    connect \\B 1'1\n    connect \\S $guard\n    connect \\Y $g\n  end\n",
              sample(origin(source, spans[-1], 1), "$sampleEn", "$g", "$en")]
    for i, span in enumerate(spans):
        a = f"$a{i}"
        name = f"{prefix}{i}"
        lines += [f"  wire {a}\n",
                  sample(origin(source, span, 1), f"$sample{i}", f"$d{i}", a),
                  logic(origin(source, span, 2), f"$pred{i}", f"$d{i}")]
        covers.append(origin(source, span, 1) +
                      f"  attribute \\trg_on_gclk 1\n  cell $cover {name}\n"
                      f"    connect \\A {a}\n    connect \\EN $en\n  end\n")
        pairs.append((name, a, "$en"))
    order = range(13) if order is None else order
    return "".join(lines), [covers[i] for i in order], [pairs[i] for i in order]


def execute(source, model, terminals=None):
    """Inject all subprocesses, including the assertion proof and cover solve."""
    commands = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        sv = root / moesi.SOURCE
        sv.parent.mkdir(parents=True)
        if source is not None:
            sv.write_text(source, encoding="utf-8")
        target = root / SPEC.harness_id / (SPEC.harness_id + "_cover.il")

        def fake(cmd, **_kwargs):
            script = cmd[-1]
            commands.append(script)
            result = dict(command=script, returncode=0, elapsed_sec=0.01, timed_out=False, stderr="")
            if "dump -o" in script:
                target.write_text(model, encoding="utf-8")
                result["stdout"] = ""
            elif script.startswith("read_rtlil"):
                chunks = []
                for index, terminal in enumerate([YES] * 13 if terminals is None else terminals):
                    chunks.extend((f"W15_COVER_QUERY_BEGIN_{index}",
                                   "Solving problem with 15 variables and 20 clauses..", terminal))
                result["stdout"] = "\n".join([*chunks, "W15_COVER_QUERY_END", "End of script."])
            else:
                result["stdout"] = synthetic_native(SPEC.assert_mode, SPEC.bmc_depth)
            return result

        with patch.object(runner, "run_subprocess", fake):
            result = runner.run_formal_harness(SPEC, root, root, "yosys", "", "", 5, False, {})
    return result, commands


class MoesiCoverSitesTests(unittest.TestCase):
    def test_all_original_spans_and_reordered_native_pins_stay_at_six(self):
        self.assertEqual((SPEC.bmc_depth, SPEC.cover_depth, SPEC.min_expected_covers), (10, 6, 10))
        order = [2, 5, 11, 9, 1, 4, 6, 3, 8, 10, 0, 12, 7]
        header, covers, pins = fixture(order=order, prefix="$rename.v2:")
        il = header + "".join(covers) + "end\n"
        bound = moesi.map_sites(SOURCE, il, pins)
        self.assertEqual(len(bound), 13)
        self.assertEqual([b.span[0] for b in bound.values()], [792 + i for i in order])
        self.assertEqual([b.span for b in bound.values()], [b.site.original_span for b in bound.values()])
        self.assertEqual([(b.A, b.EN) for b in bound.values()], [(a, en) for _, a, en in pins])

        result, commands = execute(SOURCE, il)
        self.assertEqual((result["assertion_verdict"], result["cover_verdict"], result["verdict"]),
                         ("PASS", "PASS", "PASS"))
        self.assertNotIn("cover_depth_mode", result)
        self.assertIn("-tempinduct-baseonly -maxsteps 10 -set-assumes -prove-asserts -verify", commands[0])
        self.assertEqual(commands[2].split("; ")[1:],
                         [
                             "chformal -cover -remove",
                             *[part for i, (_, a, en) in enumerate(pins) for part in (
                                 f"log W15_COVER_QUERY_BEGIN_{i}",
                                 f"sat -set-assumes -set-at 6 {en} 1 -set-at 6 {a} 1 -seq 6")],
                             "log W15_COVER_QUERY_END",
                         ])
        self.assertEqual(result["cover"]["queries"], [
            {"index": i, "cell": name, "status": "REACHED"} for i, (name, _, _) in enumerate(pins)
        ])

    def test_source_movement_requires_same_tokens_and_current_native_byte_spans(self):
        needle = "cover (dir_upd_valid && (dir_upd_entry.state == DIR_ST_I));"
        source = "// moved\n" + SOURCE.replace(needle, "/* ä */ " + needle, 1)
        header, covers, pins = fixture(source)
        il = header + "".join(covers) + "end\n"
        b = moesi.map_sites(source, il.replace("\n", "\r\n"), pins)["$site0"]
        self.assertEqual(b.span[:2], (793, 13 + len("/* ä */ ".encode("utf-8"))))
        stale, cells, _ = fixture()
        result, cmds = execute(source, stale + "".join(cells) + "end\n")
        self.assert_inventory_failed(result, cmds)

    def assert_inventory_failed(self, result, commands):
        self.assertEqual((result["assertion_verdict"], result["cover_verdict"], result["verdict"]),
                         ("PASS", "FAIL", "FAIL"))
        self.assertTrue(result["cover"]["error"])
        self.assertEqual(result["cover"]["queries"], [])
        self.assertEqual(result["cover"]["covers_reached"], 0)
        self.assertEqual(len(commands), 2)  # No native cover query was issued.

    def test_rejects_missing_changed_duplicate_out_of_guard_or_unmatched_source(self):
        needle = "cover (dir_upd_valid && (dir_upd_entry.state == DIR_ST_I));"
        header, covers, _ = fixture()
        il = header + "".join(covers) + "end\n"
        for index, source in enumerate((
            None, SOURCE.replace(needle, ""), SOURCE.replace(needle, needle + "\n" + needle),
            SOURCE.replace(needle, "cover (dir_upd_valid && (dir_upd_entry.state == DIR_ST_M));"),
            SOURCE.replace(needle, needle.replace("&&", "& &")),
            SOURCE.replace(needle, needle.replace("cover (", "cover property (")),
            SOURCE.replace(needle, "if (other_guard) " + needle),
            SOURCE.replace(needle, needle.replace("dir_upd_valid", "renamed_valid")),
            SOURCE.replace("f_cyc_q >= 8'd2", "f_cyc_q >= 8'd3"),
        )):
            with self.subTest(case=index):
                self.assert_inventory_failed(*execute(source, il))

    def test_rejects_missing_foreign_duplicate_and_wrong_native_pins(self):
        header, covers, _ = fixture()
        all_covers = "".join(covers)
        il = header + all_covers + "end\n"
        src0, src1 = [c.splitlines()[0] for c in covers[:2]]
        for case, corrupted in (
            ("twelve with old discovery floor met", il.replace(covers[-1], "")),
            ("foreign same count", il.replace(covers[0], covers[0].replace(src0, src0.replace(moesi.SOURCE, "foreign.sv")))),
            ("foreign duplicate", il.replace(covers[0], covers[0].replace(src0, src1))),
            ("duplicated source attribute", il.replace(covers[0], src0 + "\n" + covers[0])),
            ("same count shifted origin", il.replace(covers[0], covers[0].replace("792.13-", "793.13-"))),
            ("extra", il.replace(covers[0], covers[0] + covers[0].replace("$site0", "$new"))),
            ("A aliases other A", il.replace(covers[0], covers[0].replace("\\A $a0", "\\A $a1"))),
            ("A aliases EN", il.replace(covers[0], covers[0].replace("\\A $a0", "\\A $en"))),
            ("unsupported scalar token", il.replace(covers[0], covers[0].replace("\\A $a0", "\\A $a0;"))),
            ("all A still distinct but swapped", header + all_covers.replace("\\A $a0\n", "\\A $a1\n", 1)
             .replace("cell $cover $site1\n    connect \\A $a1\n",
                      "cell $cover $site1\n    connect \\A $a0\n") + "end\n"),
            ("wide A", il.replace("  wire $a0\n", "  wire width 2 $a0\n")),
            ("unbound A", il.replace("  wire $a0\n", "")),
            ("wrong A sampling edge", il.replace("parameter \\CLK_POLARITY 1", "parameter \\CLK_POLARITY 0")),
            ("wrong D source", il.replace("connect \\D $d0\n", "connect \\D $d1\n")),
            ("wrong EN initialization", il.replace("attribute \\init 1'0", "attribute \\init 1'1")),
            ("stale enable guard", il.replace("connect \\S $guard", "connect \\S $d0")),
            ("detached cover monitor", il.replace("attribute \\trg_on_gclk 1", "attribute \\trg_on_gclk 0", 1)),
            ("foreign top", il.replace(moesi.TOP, "some_other_top")),
        ):
            with self.subTest(case=case):
                self.assert_inventory_failed(*execute(SOURCE, corrupted))

    def test_four_of_thirteen_are_not_gate_success(self):
        header, covers, _ = fixture()
        outcomes = [NO] * 9 + [YES] * 4
        result, commands = execute(SOURCE, header + "".join(covers) + "end\n", outcomes)
        self.assertEqual(len(commands), 3)
        self.assertEqual((result["assertion_verdict"], result["cover_verdict"], result["verdict"]),
                         ("PASS", "FAIL", "FAIL"))
        self.assertEqual((result["cover"]["covers_reached"], result["cover"]["covers_total"]), (4, 13))
        self.assertEqual([q["status"] for q in result["cover"]["queries"]], ["NO_MODEL"] * 9 + ["REACHED"] * 4)


if __name__ == "__main__":
    unittest.main()
