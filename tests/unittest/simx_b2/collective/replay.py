# SPDX-License-Identifier: Apache-2.0
"""Independent operands, aggregate results and grants on the collective bus."""

import csv
from io import StringIO
from pathlib import Path
import struct
import subprocess
import sys
import unittest


def packet(fmt, lanes):
    return struct.pack("<" + fmt * len(lanes), *lanes).hex()


def bf16(numbers):
    return b"".join(struct.pack("<f", n)[2:] for n in numbers).hex()


class Replay(unittest.TestCase):
    controls = "forest 3 4 1 3 1 512 10000"

    def invoke(self, records, trace=False, expect=0):
        command = [self.program] + (["--trace"] if trace else [])
        completed = subprocess.run(command, input="\n".join(records), capture_output=True,
                                   text=True, timeout=15, check=False)
        self.assertEqual(completed.returncode, expect, completed.stderr)
        return list(csv.DictReader(StringIO(completed.stdout))), completed.stderr

    def gradients(self):
        lines = [self.controls]
        groups = [
            ("fp32", "add", "f", 16, sum),
            ("fp16", "min", "e", 32, min),
            ("bf16", "max", "", 32, max),
            ("i32", "min", "i", 16, min),
            ("i64", "add", "q", 8, sum),
        ]
        for group, (dtype, op, fmt, width, reduce) in enumerate(groups):
            lines.append(f"group {group} allreduce {dtype} {op} {group} 2 0xfff 0")
            data = [[(j % 8 - 5) * (n - 7) for j in range(width)] for n in range(12)]
            for site, local in enumerate(data):
                encoded = bf16(local) if not fmt else packet(fmt, local)
                lines.append(f"site {site} {encoded}")
            expected = [reduce(column) for column in zip(*data)]
            encoded = bf16(expected) if not fmt else packet(fmt, expected)
            lines.append(f"check bytes {encoded}")
        return lines

    def test_aggregate(self):
        workload = self.gradients()
        rows, summary = self.invoke(workload)
        self.assertEqual(len(rows), 5)
        self.assertEqual({record["check"] for record in rows}, {"match"})
        self.assertEqual({record["completed"] for record in rows}, {"4095"})
        grants, trace = self.invoke(workload, trace=True)
        self.assertTrue(trace.endswith(summary))
        self.assertIn("copies=110 ", summary)
        cycles = [int(grant["cycle"]) for grant in grants]
        self.assertEqual(sorted(set(cycles)), cycles)
        for group, root in enumerate(rows):
            batch = [event for event in grants if int(event["header"], 16) >> 27 & 7 == group]
            self.assertEqual(sum(int(e["targets"]).bit_count() for e in batch), 22)
            result = [e for e in batch if e["source"] == root["root"]]
            self.assertEqual(len(result), 1)
            self.assertEqual(result[0]["payload"], root["payload"])
            self.assertEqual(result[0]["cycle"], root["root_cycle"])
            for event in batch:
                self.assertTrue(int(event["header"], 16) >> 51 & 1)

    def test_distribution(self):
        payload = bytes(range(64)).hex()
        records = [
            self.controls, "group 6 broadcast i32 xor 2 2 0x44 0",
            "site 2 " + payload, "check bytes " + payload,
            "group 3 barrier i64 add 1 3 0x1f 0", "check bytes 0d" + "00"*63,
            "group 5 scatter i32 xor 9 2 0x201 13", "site 0 " + "ff"*64,
            "site 9 " + payload, "check bytes cbcac9c8" + "00"*60,
        ]
        rows, _ = self.invoke(records)
        self.assertEqual([r["group"] for r in rows], ["6", "3", "5"])
        grants, _ = self.invoke(records, trace=True)
        self.assertEqual({int(e["source"]) for e in grants}, {0, 1, 2, 3, 4, 9})
        self.assertEqual(sum(int(e["targets"]).bit_count() for e in grants), 10)

    def test_status(self):
        records = [self.controls, "group 1 barrier i32 add 7 2 0xabc 0", "check none"]
        rows, _ = self.invoke(records)
        self.assertEqual(rows[0]["check"], "unchecked")
        rows, _ = self.invoke([*records[:-1], "check bytes " + "00"*64], expect=2)
        self.assertEqual(rows[0]["check"], "mismatch")
        records[0] = self.controls.replace("512", "1")
        rows, _ = self.invoke(records, expect=2)
        self.assertNotEqual(rows[0]["expired"], "0")
        records[0] = self.controls.replace("10000", "1")
        _, summary = self.invoke(records, expect=1)
        self.assertIn("deadline", summary)

    def test_invalid(self):
        head = "group 0 allreduce i32 add 0 2 3 0"
        value = "site 0 " + "00"*64
        pair = [head, value, value.replace("site 0", "site 1"), "check none"]
        for problem in (
                [], [head], [head, value, value], [head, "site 17 00"],
                [head.replace("i32", "fp8")], [head[:-1]+"1"],
                [head.replace("2 3", "2 2")], [*pair, *pair], [*pair, "tail"],
                [*pair[:-1], "check bytes 00"], [*pair[:-1], "check float"]):
            with self.subTest(problem=problem):
                rows, _ = self.invoke([self.controls, *problem], expect=1)
                self.assertEqual(rows, [])


if __name__ == "__main__":
    Replay.program = Path(sys.argv.pop(1)).resolve()
    unittest.main()
