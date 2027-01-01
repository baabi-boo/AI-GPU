# SPDX-License-Identifier: Apache-2.0
"""Real input and output records for the standalone five-port experiment."""

import csv
import io
import subprocess
import sys
import unittest

CLIENT = sys.argv.pop()
BLOCK = bytes(range(64)).hex()
PREFIX = "router 3 2 4 8\n"
PACKET = f"packet 0 4 1 2 4 5 17 0 1 1 {BLOCK}\n"


class Router(unittest.TestCase):
    def invoke(self, records, *flags, status=0):
        result = subprocess.run(
            [CLIENT, *flags],
            input=records,
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )
        self.assertEqual(result.returncode, status, result.stderr)
        return list(csv.DictReader(io.StringIO(result.stdout))), result.stderr

    def test_one_hop(self):
        rows, report = self.invoke(PREFIX + PACKET, "--trace")
        self.assertEqual(
            [(r["edge"], r["kind"], r["port"]) for r in rows],
            [("0", "input", "4"), ("3", "launch", "1"), ("4", "output", "1"),
             ("4", "output", "4"), ("5", "input", "1")],
        )
        for field in ("header", "header_ecc", "data_ecc", "payload"):
            self.assertEqual(rows[0][field], rows[1][field])
            self.assertEqual(rows[0][field], rows[2][field])
        self.assertEqual(rows[2]["payload"], BLOCK)
        self.assertEqual(rows[3]["credits"], "2")
        self.assertEqual(rows[4]["credits"], "2")
        self.assertIn("cycles=6 alerts=0 drained=1", report)
        self.assertIn("edge 3 busy=0x200000 complete=0x200000", report)

    def test_reinject(self):
        first, _ = self.invoke(PREFIX + PACKET)
        header = first[0]["header"]
        parity = int(first[0]["header_ecc"])
        data = first[0]["data_ecc"]
        raw = f"raw 0 4 {header} {parity} {data} {BLOCK}\n"
        second, _ = self.invoke(PREFIX + raw)
        self.assertEqual(first, second)
        parity ^= 2
        if not parity:
            parity = 1
        altered = f"raw 0 4 {header} {parity} {data} {BLOCK}\n"
        rows, report = self.invoke(PREFIX + altered, status=2)
        self.assertEqual(rows[1]["header_ecc"], first[0]["header_ecc"])
        self.assertIn("ue=1", report)
        self.assertIn("drained=1 fault=0", report)

    def test_replication(self):
        records = PREFIX + "policy 0 2 3 4 3 64 1 0\n"
        records += f"packet 0 4 1 2 4 5 18 0x3f 2 1 {BLOCK}\n"
        rows, report = self.invoke(records)
        emitted = [r for r in rows if r["kind"] == "output" and r["header"]]
        self.assertEqual(len(emitted), 8)
        for row in emitted:
            children = (int(row["header"], 16) >> 6) & 65535
            self.assertEqual(children, [2, 36, 0, 9, 16][int(row["port"])])
        self.assertIn("branches=8", report)

    def test_credit_refunds(self):
        records = PREFIX + "hold 1 2 110\ndelay 1 7\n"
        records += f"packet 0 4 2 3 4 5 7 0 16 1 {BLOCK}\n"
        rows, report = self.invoke(records + "deadline 120\n", status=2)
        self.assertIn("drained=0", report)
        returns = [r for r in rows if r["kind"] == "input" and r["credits"] == "4"]
        self.assertEqual(returns[0]["edge"], "110")
        self.assertEqual(returns[0]["port"], "1")
        _, report = self.invoke(records + "deadline 150\n")
        self.assertIn("routed=16", report)
        self.assertIn("drained=1", report)

    def test_waiting_multicast(self):
        records = PREFIX + "deadline 24\n" + PACKET
        second = "packet {} 3 1 2 3 5 55 48 1 1 " + BLOCK + "\n"
        _, report = self.invoke(records + second.format(2), status=2)
        self.assertIn("buffered=0 active=1", report)
        _, report = self.invoke(records + second.format(3))
        self.assertIn("buffered=0 active=0", report)
        _, report = self.invoke(records + second.format(2) + "isolate 1\n")
        self.assertIn("cycles=11", report)
        self.assertIn("isolated=1 waiting=4 exclusive=5", report)
        self.assertIn("port 3 accepted=1 delayed=0 inhibited=4", report)

    def test_invalid_inputs(self):
        for text in [
            "", "router 3 2 6 8", "router 2 2 3 2", PREFIX + "deadline 0",
            PREFIX + "delay 1 0", PREFIX + "delay 1 1\ndelay 1 2",
            PREFIX + "isolate 1\n" + f"raw 0 4 0 0 0 {BLOCK}\n",
            PREFIX + "isolate 2", PREFIX + "isolate 1\nisolate 1",
            PREFIX + "hold 4 30 2", PREFIX + "hold 5 1 3",
            PREFIX + "policy 0 0 0 0 0 0 1 2", PREFIX + "packet 0",
            PREFIX + PACKET.replace("17 0", "17 65"),
            PREFIX + PACKET.replace("17 0", "17 0 0"),
            PREFIX + PACKET.replace(BLOCK, BLOCK[:-1]),
            PREFIX + PACKET + "deadline 1\ndeadline 3", PREFIX + "unknown",
        ]:
            with self.subTest(text=text):
                rows, report = self.invoke(text, status=1)
                self.assertEqual(rows, [])
                self.assertIn("router_replay", report)


if __name__ == "__main__":
    unittest.main()
