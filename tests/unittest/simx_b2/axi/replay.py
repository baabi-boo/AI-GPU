# SPDX-License-Identifier: Apache-2.0
"""AXI script, diagnostics and independently predicted byte ownership."""

import csv
import io
import subprocess
import sys
import unittest

PROGRAM = sys.argv.pop(1)
SERVICE = "service 6 7 1 4 128 1 1\n"


def replay(script, *options):
    return subprocess.run([PROGRAM, *options], input=script, capture_output=True, text=True,
                          timeout=15, check=False)


class Replay(unittest.TestCase):
    def rows(self, result):
        records = list(csv.DictReader(io.StringIO(result.stdout)))
        for row in records:
            self.assertNotIn(None, row)
            self.assertNotIn(None, row.values())
        return records

    def test_masked_pages_and_traces(self):
        script = SERVICE + """grant 0 0 5 0 8192 rw
        barrier
        masked 0 0 8 4093 8 001020304050 110011
        barrier
        read 0 0 9 4093 6
        """
        result = replay(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = self.rows(result)
        self.assertEqual([r["kind"] for r in rows], ["config", "write", "write", "read", "read"])
        self.assertEqual([r["address"] for r in rows[1:]], ["4032", "4096"] * 2)
        self.assertEqual("".join(row["bytes"] for row in rows), "001000004050")
        for record in rows:
            times = [int(record[key]) for key in ("sent", "admitted", "retired", "received")]
            self.assertTrue(all(a < b for a, b in zip(times, times[1:])))
        self.assertIn("cycles=179 native_reads=4 native_writes=2 success=1", result.stderr)
        bus, native = replay(script, "--bus"), replay(script, "--trace")
        for trace in (bus, native):
            self.assertEqual(trace.returncode, 0, trace.stderr)
            self.assertEqual(trace.stderr, result.stderr)
            cycles = [int(row["cycle"]) for row in self.rows(trace)]
            self.assertEqual(cycles, sorted(cycles))
        accepted = [r for r in self.rows(bus) if r["transfer"] == "1"]
        self.assertEqual([r["event"] for r in accepted], [
            "config", "receipt", "aw", "w", "window_write", "b", "aw", "w", "window_write", "b",
            "ar", "window_read", "r", "ar", "window_read", "r"])
        self.assertEqual([int(r["strobe"]) for r in accepted if r["event"] == "w"], [3 << 61, 6])
        self.assertTrue(any(r["event"] == "aw" and r["transfer"] == "0" for r in self.rows(bus)))
        requests = [r["kind"] for r in self.rows(native)
                    if r["event"] == "request" and r["transfer"] == "1"]
        self.assertEqual(requests, ["read", "write"] * 2 + ["read", "read"])

    def test_rows_across_pages(self):
        commands = [SERVICE, "grant 0 0 99 0 16384 rw", "grant 1 0 2 16384 32768 rw",
                    "hold 0 50", "barrier", "burst 0 b 3", "pause 1 b 0 130"]
        expected = [bytearray(5200), bytearray(5200)]
        for row in range(19):
            for owner in range(2):
                base = 269 * row
                values = bytes((j + row * 3 + owner * 13) % 256 for j in range(237))
                address = 16384 * owner + 56 + base
                commands.append(f"write {owner} {row} 233 {address} {2 * row} {values.hex()}")
                expected[owner][base:base + len(values)] = values
        commands += ["barrier", "burst 1 r 5", "pause 0 r 0 75",
                     "read 0 0 2 56 5200", "read 1 0 2 16440 5200"]
        result = replay("\n".join(commands))
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = self.rows(result)
        for port in (0, 1):
            pieces = [r for r in rows if r["kind"] == "read" and int(r["port"]) == port]
            self.assertEqual("".join(r["bytes"] for r in pieces), expected[port].hex())
            for row in pieces:
                first = int(row["address"])
                beats = int(row["beats"])
                self.assertLessEqual(beats, 5 if port else 64)
                self.assertEqual(first // 4096, (first + beats * 64 - 1) // 4096)
                self.assertEqual(row["status"].split("/"), ["ok"] * beats)

    def test_management_and_fail_closed(self):
        script = SERVICE + """grant 0 0 254 64 1024 rw
        grant 1 0 254 128 512 r
        grant 0 1 254 64 1024 r
        grant 1 1 254 128 512 r
        barrier
        write 1 0 3 128 0 01
        read 0 9 244 63 2
        barrier
        grant 0 0 1 0 0 -
        grant 1 1 1 0 64 -
        revoke 0 1 42
        """
        result = replay(script)
        self.assertEqual(result.returncode, 2, result.stderr)
        rows = self.rows(result)
        self.assertEqual([r["status"] for r in rows], [
            "installed", "conflict", "installed", "installed", "slave/ok", "slave",
            "geometry", "permissions", "revoked"])
        bus = self.rows(replay(script, "--bus"))
        self.assertEqual({r["status"] for r in bus if r["event"].startswith("window_")},
                         {"outside", "permission", "ok"})
        self.assertIn("native_reads=1 native_writes=0", result.stderr)

    def test_partial_commit(self):
        payload = bytes(i + 1 for i in range(192))
        script = SERVICE + f"""fault 64 0 write
        grant 1 0 1 0 256 w
        barrier
        write 1 0 2 0 0 {payload.hex()}
        barrier
        grant 1 0 3 0 256 r
        barrier
        read 1 0 4 0 192
        """
        result = replay(script)
        self.assertEqual(result.returncode, 2, result.stderr)
        rows = self.rows(result)
        self.assertEqual([r["status"] for r in rows], ["installed", "slave", "installed", "ok/ok/ok"])
        self.assertEqual(bytes.fromhex(rows[-1]["bytes"]), payload[:64] + bytes(128))
        self.assertIn("native_reads=3 native_writes=2", result.stderr)

    def test_invalid(self):
        for bad in ("", "barrier", "grant 0 0 0 0 32 rr", "revoke 2 0 2", "read 0 0 0 0 0",
                    "read 0 0 1 2147483647 2", "grant 0 0 256 0 64 rw", "write 0 0 0 0 0 abzz",
                    "masked 0 0 0 0 0 13 -", "hold 0 0\nrevoke 1 0 3", "pause 0 wrong 0 1",
                    "revoke 0 2 1\nrevoke 0 1 1", "burst 1 r 65\nrevoke 0 0 3",
                    "burst 1 b 1\nburst 1 b 1", "read 0 0 2 0 400000000",
                    "layout 1 8 4 8 15 6 3 8\nrevoke 1 0 0", "revoke 1 0 0\nbarrier"):
            with self.subTest(bad=bad):
                result = replay(bad)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(result.stdout, "")
        self.assertEqual(replay("", "--bad").returncode, 1)
        timeout = replay("deadline 20\nread 0 0 0 0 1")
        self.assertEqual(timeout.returncode, 1)
        self.assertIn("deadline", timeout.stderr)


if __name__ == "__main__":
    unittest.main()
