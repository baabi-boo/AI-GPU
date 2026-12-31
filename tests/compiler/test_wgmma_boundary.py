# SPDX-License-Identifier: Apache-2.0
"""Physical operand archives, raw dump import and mismatch localization."""

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest

from aigpu_cc import InvalidIR, wgmma as wg
from aigpu_cc.ir import dumps
from aigpu_cc.rv64.cli import main
from aigpu_cc.rv64x import MatrixType
import test_tile_cli
from test_wgmma import example, policy, program


def unit_tile():
    insn = wg.Instruction(MatrixType.I8, 8, False)
    # One input in linear layout with padding. Both x10 and x11
    # intentionally reference it.
    desc = wg.Descriptor(64, 24)
    matrix = (b"\1"*16 + b"\x80"*8)*8
    return wg.Boundary(insn, desc, desc, wg.LocalImage(64, matrix), wg.Registers.clear(insn), None)


def with_word(image, index, word):
    data = bytearray(image.local.data)
    struct.pack_into("<I", data, index*4, word)
    return replace(image, local=replace(image.local, data=bytes(data)))


class PhysicalWords(unittest.TestCase):
    def test_shared_inputs_and_gaps(self):
        issue = unit_tile()
        result = issue.execute()
        self.assertEqual(result.values, ((16,)*8,)*8)
        self.assertEqual(issue.describe()["unused_local_bytes"], 64)
        self.assertEqual(issue.describe()["unique_local_words"], 32)
        self.assertEqual(issue.describe()["local_reads"], 64)
        self.assertTrue(wg.verify(issue, result).exact)
        unrelated = with_word(issue, 4, 17)
        self.assertNotEqual(wg.digest(issue), wg.digest(unrelated))
        same = wg.compare(issue, unrelated)
        self.assertTrue(same.equal_operands)
        self.assertTrue(same.equal_results)
        self.assertEqual(same.reachable, ())

    def test_attribution(self):
        issue = unit_tile()
        changed = with_word(issue, 0, 0x01010102)
        diff = wg.compare(issue, changed)
        self.assertFalse(diff.equal_operands)
        self.assertFalse(diff.equal_results)
        self.assertEqual(len(diff.inputs), 2)
        self.assertEqual(len(diff.reachable), 15)
        self.assertEqual(len(diff.differences), 15)
        first = diff.describe(limit=1)["first_outputs"][0]
        self.assertEqual(first["actual"], "0x00000013")
        row = diff.explain(wg.Destination(2, 0))["deltas"]
        self.assertEqual(row[0]["changed_left"], [0])
        self.assertEqual(row[0]["changed_right"], [])
        self.assertTrue(row[1]["changed_accumulator"])
        self.assertFalse(diff.explain(wg.Destination(0, 3))["possible_change"])
        review = wg.verify(issue, changed.execute())
        self.assertFalse(review.exact)
        self.assertEqual(len(review.errors), 15)
        self.assertEqual(len(review.describe(limit=0)["mismatches"]), 0)
        self.assertEqual(review.describe(limit=2)["mismatches"][0]["row"], 0)
        with self.assertRaises(InvalidIR):
            review.describe(limit=257)

    def test_cancellation_and_carry(self):
        issue = unit_tile()
        zero = wg.LocalImage(0, bytes(128)+issue.local.data)
        issue = replace(issue, local=zero, a=wg.Descriptor(0, 0), b=wg.Descriptor(128, 24))
        changed = with_word(issue, 32, 0x80000000)
        diff = wg.compare(issue, changed)
        self.assertFalse(diff.equal_operands)
        self.assertEqual(len(diff.reachable), 8)
        self.assertTrue(diff.equal_results)
        bank = bytearray(wg.register_bytes(changed.prior))
        bank[-4] = 1
        moved = replace(changed, prior=wg.register_bank(bytes(bank), count=8))
        affected = wg.compare(changed, moved)
        self.assertEqual(affected.reachable, (wg.Destination(7, 7),))
        self.assertEqual(affected.differences[0].actual, 1)

    def test_packed_layout_equivalence(self):
        graph, inputs = example(13, 14, 21, smooth=True)
        frames = []
        for left, right, origin in (("block", "linear", 64), ("register", "block", 2048),
                                    ("linear", "block", 512)):
            p = program(graph, policy(16, left, right, 1, 3))
            image = wg.capture(p, inputs, warp=1, step=2)
            frame = wg.Boundary.from_capture(image, origin=origin)
            self.assertEqual(frame.execute(), image.result)
            self.assertEqual(wg.decode(wg.encode(frame), expected_sha256=wg.digest(frame)), frame)
            self.assertEqual(frame.local.stop, p.storage.local_bytes+origin)
            frames.append(frame)
        for actual in frames[1:]:
            report = wg.compare(frames[0], actual)
            self.assertTrue(report.equal_operands)
            self.assertTrue(report.equal_results)
            self.assertGreater(report.relocated, 0)

    def test_invalid_archives(self):
        frame = unit_tile()
        data = wg.encode(frame)
        raw = json.loads(data)
        for key, value in (("local_offset", 1), ("local_offset", 16384), ("x11", 0), ("x10", None),
                           ("format", 1), ("accumulators", ""), ("f24", "0"*256), ("new", True),
                           ("local", "deadbeef"), ("local", "z"*256), ("instruction", False)):
            with self.assertRaises(InvalidIR):
                wg.decode(json.dumps({**raw, key: value}))
        with self.assertRaises(InvalidIR):
            wg.decode(data, expected_sha256="a"*64)
        with self.assertRaises(InvalidIR):
            frame.local.word(65)
        with self.assertRaises(InvalidIR):
            wg.register_bank(b"123", count=1)
        with self.assertRaises(InvalidIR):
            wg.verify(frame, wg.Registers(0, ((0,)*8,)))
        with self.assertRaises(InvalidIR):
            wg.compare(frame, replace(frame, instruction=wg.Instruction(MatrixType.U8, 8, False)))


class FromDisk(unittest.TestCase):
    invoke = test_tile_cli.Commands.invoke

    def test_unpack_replay_and_import(self):
        graph, inputs = example()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            graph_path = root / "source.json"
            graph_path.write_bytes(dumps(graph))
            for key, tensor in inputs.items():
                (root / f"{key}.bin").write_bytes(tensor.data)
            image = root / "original.json"
            result = root / "observed.bin"
            imported = root / "from_dumps.json"
            args = ("wgmma", "registers", graph_path, "--inputs", root, "--acc-registers", 8,
                    "--a-source", "register", "--local-origin", 512)
            trace = json.loads(self.invoke(*args, "--issue-output", image))
            self.invoke(*args, expected=1)
            frame = wg.decode(image.read_bytes())
            self.assertEqual(wg.digest(frame), trace["issue_sha256"])
            issue = ("wgmma", "issue", image, "--sha256", wg.digest(frame))
            output = json.loads(self.invoke(*issue, "-o", result, "--lane", 6, "--fpr", 2))
            self.assertEqual(output["expected"], trace["result"])
            self.assertEqual(len(output["trace"]), 2)
            self.invoke(*issue, "--lane", 1, expected=1)
            self.invoke(*issue, "--limit", 2, expected=1)
            self.invoke(*issue, "-o", result, expected=1)
            for key, data in (("prior", wg.register_bytes(frame.prior)), ("f24", wg.register_bytes(frame.registers)),
                              ("local", frame.local.data)):
                (root / key).write_bytes(data)
            self.invoke("wgmma", "pack-issue", "--word", hex(frame.instruction.word),
                        "--x11", hex(frame.b.word), "--local-offset", frame.local.base,
                        "--local", root / "local", "--prior", root / "prior",
                        "--f24", root / "f24", "-o", imported)
            self.assertEqual(image.read_bytes(), imported.read_bytes())
            compare = json.loads(self.invoke("wgmma", "difference", image, imported, "--lane", 1, "--fpr", 3))
            self.assertTrue(compare["equal_operands"])
            self.assertFalse(compare["destination"]["possible_change"])
            self.assertTrue(json.loads(self.invoke(*issue, "--observed", result))["verification"]["exact"])
            altered = bytearray(result.read_bytes())
            altered[8] ^= 1
            result.write_bytes(altered)
            output = StringIO()
            with redirect_stdout(output), redirect_stderr(StringIO()):
                status = main([*map(str, issue), "--observed", str(result), "-o", str(root / "unexpected")])
            self.assertEqual(status, 1)
            self.assertFalse((root / "unexpected").exists())
            self.assertEqual(json.loads(output.getvalue())["verification"]["affected_lanes"], [2])


if __name__ == "__main__":
    unittest.main()
