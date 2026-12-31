# SPDX-License-Identifier: Apache-2.0
"""Synthetic packet tests supplemented by the independent native trace target."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import gzip
import json
import unittest

from tools.aigpu_dbg import Bank, DebugError, Options, Session, Trace, compare
from tools.aigpu_dbg.access import decode_access, operation, transactions
from tools.aigpu_dbg.cli import main
from tools.aigpu_dbg.commands import execute
from tools.aigpu_dbg.registers import abi_name, canonical, interpret
from tools.aigpu_dbg.selection import Selection, Test
from tools.aigpu_dbg.simx import lane_mask, lanes, read_trace, records
from tools.aigpu_dbg.symbols import hotspots, stage_costs


def op(uid, pc, cycle, value=8, load=False, warp=0):
    name, unit, code = ("LW", "LSU", 0x52283) if load else ("ADDI", "ALU", 0x800293)
    tag = f" (#{uid})\n"
    meta = f"cid=0, wid={warp}, cta_id=0, tmask=1010, PC=0x{pc:x}"
    core = "cluster0-socket0-core0"

    def stage(delta, label):
        return f"TRACE {cycle+delta}: {core}-pipeline {label}: {meta}, wb=1, rd=x5, rs0=x10, ex={unit}" + tag

    text = stage(0, "schedule")
    text += f"DEBUG Fetch: code=0x{code:x}, {meta}" + tag
    text += f"DEBUG Instr: {name} x5, x10, 0x0 [fu_lock,fu_unlock]" + tag
    text += stage(1, "decode")
    text += "DEBUG Src0 Reg: x10={0x1000, -, 0x1000, -}" + tag
    text += stage(2, "issue") + stage(3, "operands") + stage(4, "dispatch")
    if load:
        text += f"TRACE {cycle+5}: {core}-lsu mem-req: op=LD, mask=1010, addr={{0x1000, , 0x1008, }}, tag=0x0, cid=0" + tag
    return text + stage(6, "commit") + f"DEBUG Dest Reg: x5={{{value}, -, {value+2}, -}}" + tag


LAUNCH = "DEBUG *** dispatch CTA warp: cid=0, wid=0, cta_id=0, rank=0/1, tmask=1111, PC=0x100, blockIdx=(2,3), mscratch=0x9000\n"
A = op(0, 256, 5)
B = op(1, 260, 15, 12, True)
C = op(2, 264, 25, 16)
END = "PASSED\nPERF: instrs=3, cycles=32, IPC=0.094\n"
SAMPLE = LAUNCH + A + B + C + END


class TraceTests(unittest.TestCase):
    def setUp(self):
        self.trace = Trace.parse(SAMPLE, strict=True)

    def test_decode(self):
        item = self.trace.unique(1)
        self.assertEqual(list(lanes(lane_mask("1010"))), [0, 2])
        self.assertEqual(item.requests[0].addresses, (4096, None, 4104, None))
        self.assertEqual(item.launch.block, (2, 3))
        self.assertEqual(item.latency, 6)
        self.assertEqual(item.value("x5", 2), 14)
        self.assertIsNone(item.value("x5", 3))
        self.assertEqual(item.value("x10", 0, write=False), 4096)

    def test_selection(self):
        items = list(Selection(partial=True, reads="a0", writes="t0", lane=0).select(self.trace))
        self.assertEqual(len(items), 3)
        self.assertEqual(list(Selection(lane=1).select(self.trace)), [])
        self.assertEqual(len(list(Selection(start=10, stop=24).select(self.trace))), 1)
        self.assertTrue(Test.parse("src:a0[0]==0x1000").matches(items[1]))
        self.assertTrue(Test.parse("t0[2]:u8&2").matches(items[0]))
        self.assertFalse(Test.parse("t0[1]==0").matches(items[0]))
        self.assertTrue(Test.parse("x5[2]:i8 >= -42").matches(items[2]))
        for value in ("x34[0]=10", "zero[2]:i8==128", "x300[2]>1", "x0+1"):
            with self.assertRaises(DebugError):
                Test.parse(value)

    def test_summary(self):
        self.assertTrue(self.trace.passed)
        self.assertEqual(self.trace.summary.completed, 3)
        self.assertEqual(self.trace.summary.occupancy, .5)
        self.assertEqual(self.trace.group("unit")["LSU"].count, 1)
        self.assertEqual(self.trace.group("operation")["ADDI"].active_lanes, 4)
        self.assertEqual(len(hotspots(self.trace)), 3)
        self.assertEqual(sum(e["elapsed"] for e in stage_costs(self.trace)), 18)

    def test_missing(self):
        trace = Trace.parse(A.split("TRACE 11")[0] + "FAILED\n")
        self.assertEqual(trace.stalled()[0].pc, 256)
        self.assertFalse(trace.passed)
        self.assertFalse(trace.summary.completed)
        self.assertIsNone(trace.summary.mean_latency)
        orphan = "DEBUG Dest Reg: x2={0x0} (#66)\n"
        self.assertEqual(len(Trace.parse(orphan + A).issues), 1)
        for text in ("only metadata", A + orphan, A.replace("PC=0x100", "PC=2", 1)):
            with self.assertRaises(DebugError):
                Trace.parse(text, strict=True)

    def test_malformed(self):
        for bad in ("DEBUG Dest Reg: x1={0x1} (#x)", "DEBUG Fetch: code=0 (#1)",
                    "TRACE 5: core-pipeline commit: cid=1, cid=2 (#1)",
                    "TRACE x: core-pipeline schedule: xx",
                    "TRACE 3: core-lsu mem-req: mask=11, addr={1}, op=LD, tag=1, cid=1 (#1)",
                    "PERF: instrs=1", "DEBUG Dest Reg: x2={0xZZ} (#2)"):
            with self.subTest(bad=bad), self.assertRaises(DebugError):
                list(records([bad]))
        with self.assertRaises(DebugError):
            list(records(A.splitlines(), limit=2))

    def test_split_packets(self):
        commit = next(line for line in A.splitlines() if "pipeline commit" in line)
        dest = A.splitlines()[-1]
        split = A[:A.index(commit)] + "\n".join([
            commit.replace("1010", "1000"), dest.replace("10, -}", "-, -}"),
            commit.replace("1010", "0010").replace("TRACE 11:", "TRACE 12:"),
            dest.replace("{8, -", "{-, -")])
        trace = Trace.parse(split, strict=True)
        item = trace.unique(0)
        bank = Bank(trace, 0, 0)
        self.assertEqual(bank.sample("x5", 0, cycle=11).value, 8)
        self.assertIsNone(bank.sample("x5", 2, cycle=11))
        self.assertEqual(bank.sample("x5", 2, cycle=12).value, 10)
        self.assertTrue(item.complete)
        self.assertEqual(item.finish, 12)
        self.assertEqual(len(item.commits), 2)

    def test_ignore_foreign_lanes(self):
        for dest in ("{8, 9, 10, -}", "{8, -, -, -}"):
            malformed = A.replace("{8, -, 10, -}", dest)
            with self.assertRaisesRegex(DebugError, "matching commit"):
                Trace.parse(malformed, strict=True)
            trace = Trace.parse(malformed)
            self.assertEqual(len(trace.issues), 1)
            self.assertIsNone(trace.unique(0).value("x5", 0))
            self.assertIsNone(Bank(trace, 0, 0).sample("x5", 1, cycle=11))

    def test_relaunch(self):
        trace = Trace.parse(LAUNCH + A + LAUNCH + op(0, 256, 15, 2))
        with self.assertRaises(DebugError):
            trace.unique(0)
        self.assertEqual(Bank(trace, 0, 0).sample("x5", 0).value, 2)
        self.assertEqual(Bank(trace, 0, 0, dispatch=0).sample("t0", 0).value, 8)
        self.assertEqual(trace.get("0/0/1").start, 15)

    def test_memory(self):
        self.assertEqual(next(self.trace.memory(4100, 4110))[2], (2,))
        grouped = list(transactions(self.trace.unique(1), line_bytes=64))
        self.assertEqual(grouped[0]["distinct_bytes"], 8)
        self.assertEqual(grouped[0]["lanes"], [0, 2])
        self.assertEqual(decode_access(0x00002003), operation("LW"))
        self.assertEqual(decode_access(0x00003023), operation("C.SDSP"))
        self.assertTrue(operation("AMOADD.W.AQ").atomic)
        self.assertTrue(decode_access(0x0000202f).atomic)
        self.assertIsNone(decode_access(0x13))

    def test_gzip(self):
        with TemporaryDirectory() as tmp:
            f = Path(tmp) / "trace"
            f.write_bytes(gzip.compress(A.encode()))
            self.assertEqual(Trace.open(f).unique(0).start, 5)
            f.write_bytes(f.read_bytes()[:-4])
            with self.assertRaises(DebugError):
                list(read_trace(f))
            f.write_bytes(bytes.fromhex("1f8b08000000000000ff07"))
            with redirect_stderr(StringIO()) as errors:
                self.assertEqual(main(["summary", str(f)]), 2)
            self.assertIn("reading", errors.getvalue())


class DifferenceTests(unittest.TestCase):
    def test_time(self):
        left, right = Trace.parse(A), Trace.parse(op(0, 256, 9))
        self.assertTrue(compare(left, right).same)
        timed = compare(left, right, Options(timing=True))
        self.assertEqual(timed.first.details[0].field, "cycle.schedule")
        self.assertTrue(compare(left, right, Options(timing=True, cycle_slack=4)).same)

    def test_gap(self):
        delta = compare(Trace.parse(A+B+C), Trace.parse(A+C))
        self.assertEqual((delta.matched, delta.different), (2, 1))
        self.assertEqual(delta.first.left.pc, 260)
        self.assertIsNone(delta.first.right)
        self.assertEqual(delta.first.before[0].pc, 256)
        self.assertEqual(delta.first.after[0].pc, 264)

    def test_lane(self):
        field, = compare(Trace.parse(A), Trace.parse(A.replace("10, -}", "11, -}"))).first.details
        self.assertEqual((field.field, field.lane, field.register), ("Dest", 2, "x5"))
        self.assertEqual((field.left, field.right), ([10], [11]))

    def test_identity(self):
        left = Trace.parse(A+B)
        right = Trace.parse(op(7, 256, 5) + op(8, 260, 15, 12, True))
        self.assertTrue(compare(left, right).same)
        diff = compare(left, right, Options(compare_uuid=True, limit=1))
        self.assertTrue(diff.as_record()["truncated"])
        self.assertEqual(diff.different, 2)

    def test_per_warp(self):
        other = op(4, 300, 6, warp=1)
        self.assertTrue(compare(Trace.parse(A + other), Trace.parse(other + A)).same)
        self.assertFalse(compare(Trace.parse(A + END), Trace.parse(A + "FAILED\n")).same)


class CursorTests(unittest.TestCase):
    def setUp(self):
        self.session = Session(Trace.parse(SAMPLE))

    def cmd(self, command):
        return execute(self.session, command)

    def test_commands(self):
        for command in ("summary", "where", "list", "warp 0 0 2", "select 0/0/0", "uuid 1",
                        "cycle 16 decode", "back", "step 1 commit", "memory 4096 64",
                        "lines 8", "registers t0", "warp-registers x5", "history x5 0",
                        "find partial if=t0[0]>=8", "hot pc 2", "stages", "slice", "help"):
            with self.subTest(command=command):
                self.assertTrue(self.cmd(command))
        self.assertEqual(self.session.item.pc, 260)
        self.assertEqual(self.session.cycle, 21)

    def test_breakpoints(self):
        self.cmd("bookmark start")
        self.cmd("break writes=t0 if=x5[2]>10")
        self.cmd("disable 1")
        self.assertFalse(self.cmd("breaks")[0]["enabled"])
        self.cmd("enable 1")
        self.cmd("continue")
        self.assertEqual(self.session.stage, "commit")
        self.assertEqual(self.session.registers(["x5"])[0]["values"][0]["value"], "0x000000000000000c")
        self.cmd("continue")
        self.cmd("reverse")
        self.assertEqual(self.session.item.pc, 260)
        self.cmd("restore start")
        self.cmd("until 0x108")
        self.assertEqual(len(self.session.breakpoints), 1)
        self.cmd("delete 1")
        self.assertEqual(len(self.session.breakpoints), 0)
        with self.assertRaises(DebugError):
            self.cmd("until 3")
        self.assertFalse(self.session.breakpoints)

    def test_reject(self):
        for cmd in ("", "back", "stage", "line", "cycle 5000", "break if=x5=6", "find not=known",
                    "where wrong", "restore X", "continue", "step 1 foo", "warp 3 5 7", "find '"):
            with self.subTest(cmd=cmd), self.assertRaises(DebugError):
                self.cmd(cmd)

    def test_lane_history(self):
        bank = self.session.bank
        self.assertIsNone(bank.sample("x5", 0, cycle=10))
        self.assertEqual(bank.sample("t0", 0, cycle=11).value, 8)
        self.assertEqual(bank.sample("a0", 2, include_reads=True).value, 4096)
        self.assertIsNone(bank.sample("a0", 2))
        self.assertEqual(len(bank.watch("x5", mask=4)), 3)
        self.assertEqual(len(bank.history("t0", 2).between(0, 1000)), 3)
        self.assertEqual(bank.sample("zero", 1).value, 0)
        self.assertEqual(abi_name("$x2"), "sp")
        self.assertEqual(canonical("fp"), "x8")

    def test_values(self):
        self.assertEqual(interpret(0xff807f01, "i8[]", bits=32), [1, 127, -128, -1])
        self.assertEqual(interpret(0x3f80, "bf16"), 1.0)
        self.assertEqual(interpret(0x7c00, "f16"), "+Inf")
        self.assertEqual(interpret(0xff800000, "f32"), "-Inf")
        self.assertEqual(interpret(0x7ff8000000000000, "f64"), "NaN")

    def test_cli(self):
        with TemporaryDirectory() as tmp:
            f = Path(tmp) / "input"
            f.write_text(SAMPLE)
            out = Path(tmp) / "result"
            self.assertEqual(main(["-o", str(out), "summary", str(f)]), 0)
            self.assertEqual(json.loads(out.read_text())["summary"]["count"], 3)
            with redirect_stderr(StringIO()):
                self.assertEqual(main(["-o", str(out), "summary", str(f)]), 2)
            for command in (["debug", str(f), "-c", "until operation=LW", "-c", "lines"],
                            ["find", str(f), "lane=0"], ["hot", str(f)], ["diff", str(f), str(f)]):
                with redirect_stdout(StringIO()) as output:
                    self.assertEqual(main(command), 0)
                self.assertTrue(json.loads(output.getvalue()))
