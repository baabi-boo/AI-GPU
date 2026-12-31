# SPDX-License-Identifier: Apache-2.0
"""Exercise the bounded simulation driver as a stream consumer."""

import csv
import io
import subprocess
import sys
import unittest

PROGRAM = sys.argv.pop(1)
DATA = bytes(range(64)).hex()
OTHER = bytes(range(64, 128)).hex()
ZERO = bytes(64).hex()
CODE = bytes(72).hex()


def run(source, *options):
    return subprocess.run(
        [PROGRAM, *options],
        input=source,
        text=True,
        capture_output=True,
        check=False,
        timeout=10,
    )


def rows(result):
    return list(csv.DictReader(io.StringIO(result.stdout)))


class Commands(unittest.TestCase):
    def test_spans(self):
        source = f"""
        # A single-channel, three-slot profile.
        layout 1 4 2 3 15 6 3 8
        service 10 14 4 2 8 1 0
        deadline 400
        pause 0 80
        image 0x40 {DATA.upper()}
        code 128 {CODE}
        read 0 1 64
        read 1 2 128
        write 1 1 192 {OTHER}
        fence
        read 2 1 192
        """
        result = run(source)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = rows(result)
        self.assertEqual([r["bytes"] for r in output], [DATA, ZERO, ZERO, OTHER])
        self.assertEqual([r["tag"] for r in output], ["1", "2", "1", "1"])
        self.assertEqual([r["index"] for r in output], ["0", "1", "2", "3"])
        self.assertGreaterEqual(int(output[0]["received"]), 80)
        self.assertGreaterEqual(
            int(output[-1]["sent"]), max(int(r["received"]) for r in output[:-1])
        )
        traced = run(source, "--trace")
        self.assertEqual(traced.returncode, 0, traced.stderr)
        self.assertEqual(traced.stderr, result.stderr)
        events = rows(traced)
        requests = [r for r in events if r["event"] == "request" and r["transfer"] == "1"]
        self.assertEqual([r["beat"] for r in requests], ["1", "2", "3", "3"])
        self.assertEqual([r["cycle"] for r in requests], [r["admitted"] for r in output])
        self.assertTrue(any(r["status"] == "duplicate" for r in events))
        writes = [r for r in events if r["event"] == "command" and r["kind"] == "write"]
        self.assertEqual(len(writes[-1]["bytes"]), 144)
        self.assertEqual(writes[-1]["column"], "3")

    def test_persistent_correction(self):
        source = f"""image 0 {DATA}
        fault 0 0 transient 03{CODE[2:]}
        fault 0 1 stored 02{CODE[2:]}
        read 0 0 0
        read 0 0 0
        read 0 0 0
        """
        result = run(source)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("corrected=2 failed=1", result.stderr)
        output = rows(result)
        self.assertEqual([r["status"] for r in output], ["error", "corrected", "corrected"])
        self.assertEqual([r["bytes"] for r in output], [ZERO, DATA, DATA])

    def test_service_errors(self):
        workload = f"""
        fault 0 0 write
        fault 0 1 read
        write 0 4 0 {DATA}
        read 0 4 0
        read 0 4 0
        """
        self.assertEqual(run("", "--unknown").returncode, 1)
        result = run(workload)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("failed=3", result.stderr)
        result = run("service 2 2 1 4 1 2 1\r\n" + workload)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual([r["status"] for r in rows(result)], ["error", "ok", "error"])
        self.assertEqual(run("service 2 2 1 4 1 2 1\nread 0 0 0").returncode, 0)
        self.assertEqual(run("#" * 4096 + "\nread 0 1 0").returncode, 2)

    def test_malformed(self):
        for bad in (
            "", "##", "read", "read 1 -1 0", "read 0 4294967296 0",
            "read 0 1 0x", "read 0 1 10", "read 0 1 0x10000000000000000",
            "read 0 1 1z", "read 0 1 0 extra", "read 0 1 0\0", "#" * 4097,
            "fence\nread 0 1 0", "read 0 1 0\nfence", "bad 0 1 0",
            "deadline 10\ndeadline 30\nread 0 1 0",
            "service 1 1 1 1 1 1 2\nread 0 1 0",
            "service 1 1 1 1 1 1 0\nservice 1 1 1 1 1 1 1\nread 0 1 0",
            "pause 0 0\nread 0 1 0", "read 0 1 0\nlayout 1 4 2 3 15 6 3 8",
            "fault 0 0 bogus\nread 0 1 0", "read 0 0 0\nwrite 0 2 64 aa",
            "deadline 1\nread 0 1 0", f"image 0 zz{DATA[2:]}\nread 0 1 0",
        ):
            with self.subTest(command=bad[:80]):
                result = run(bad)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("hbm_replay", result.stderr)
                self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
