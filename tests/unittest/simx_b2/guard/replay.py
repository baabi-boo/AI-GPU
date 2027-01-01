# SPDX-License-Identifier: Apache-2.0
"""Independent byte-level oracles for guarded HBM replay."""

import csv
import io
import subprocess
import sys
import unittest

PROGRAM = sys.argv.pop(1)
HEADER = "guard 3 8 8\nservice 12 8 1 3 128 2 1\n"
SINGLE = "01" + "00" * 71


def run(text, *options):
    return subprocess.run(
        [PROGRAM, *options], text=True, input=text, capture_output=True, check=False, timeout=15
    )


def parse(result):
    return list(csv.DictReader(io.StringIO(result.stdout)))


class Replay(unittest.TestCase):
    def test_interleaved_records(self):
        commands = [HEADER, "credits 1 2", "pause 1 0 80"]
        expected = bytearray(1152)
        for row in range(17):
            for owner in range(3):
                base = 51 + row * 63 + owner * 21
                data = bytes((row * 13 + owner * 11 + i) % 256 for i in range(21))
                mask = "".join("1" if (i + owner) % 4 else "0" for i in range(len(data)))
                commands.append(f"masked {owner} {row} {hex(base)} {data.hex()} {mask}")
                for offset, byte in enumerate(data):
                    if mask[offset] == "1":
                        expected[base + offset] = byte
        commands.extend(("barrier", "read 0 0 0 1152", "read 2 0 58 71"))
        script = "\n".join(commands)
        result = run(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("phase=1 begin=", result.stderr)
        lines = parse(result)
        self.assertTrue(all(line["status"] == "ok" for line in lines))
        for client, wanted in (("0", expected), ("2", expected[58:129])):
            fragments = [r for r in lines if r["client"] == client and r["phase"] == "1"]
            self.assertEqual("".join(r["bytes"] for r in fragments), wanted.hex())
            count = 0
            for record in fragments:
                self.assertEqual(int(record["offset"]), count)
                count += int(record["length"])
                self.assertLess(int(record["submitted"]), int(record["admitted"]))
                self.assertLess(int(record["admitted"]), int(record["retired"]))
                self.assertLess(int(record["retired"]), int(record["received"]))
        trace = run(script, "--trace")
        self.assertEqual(trace.returncode, 0, trace.stderr)
        self.assertEqual(trace.stderr, result.stderr)
        cycles = [int(record["cycle"]) for record in parse(trace)]
        self.assertEqual(cycles, sorted(cycles))

    def test_local_and_corrected(self):
        text = HEADER + f"""fault 0 0 stored {SINGLE}
        masked 0 0 42 02ff 00
        fence 0
        scrub 0 0 45 1
        fence 0
        write 0 0 63 ff09
        fence 0
        read 0 0 62 4
        """
        result = run(text)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("scrub_rewrites=1 local=1", result.stderr)
        lines = parse(result)
        self.assertEqual(lines[1]["status"], "corrected")
        self.assertEqual([r["bytes"] for r in lines[-2:]], ["00ff", "0900"])
        self.assertEqual(lines[2]["address"], "63")
        self.assertEqual(lines[3]["address"], "64")
        self.assertGreaterEqual(int(lines[4]["submitted"]), int(lines[3]["received"]))

    def test_failed_merge_and_read_fragment(self):
        result = run(HEADER + """
        fault 0 0 read
        fault 64 1 read
        write 0 0 63 0a0307
        barrier
        read 0 0 63 3
        """)
        self.assertEqual(result.returncode, 2, result.stderr)
        lines = parse(result)
        self.assertEqual([r["status"] for r in lines], ["error", "ok", "ok", "error"])
        self.assertEqual([r["bytes"] for r in lines], ["", "", "00", "0000"])

    def test_preflight(self):
        valid = "read 0 0 64 1"
        for bad in (
            "read 3 0 0 2", "read 0 0 0 0", "read 0 0 0 2 extra",
            "masked 1 0 0 7f 2", "masked 1 0 0 7f 10", "write 1 0 0 f",
            "write 0 0 0 fg", "pause 0 7 6", "fence 0", "barrier",
            "invalid 0 0 0", "credits 0 0", "credits 0 1\ncredits 0 1",
            "read 0 0 0 67108864", "read 0 0 0x7fffffff 2",
            "deadline 2\nread 0 2 0 1", "guard 1 1 1",
        ):
            with self.subTest(bad=bad):
                result = run(HEADER + valid + "\n" + bad)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(result.stdout, "")
        self.assertEqual(run(valid).returncode, 1)
        self.assertEqual(run(HEADER + valid, "--wrong").returncode, 1)


if __name__ == "__main__":
    unittest.main()
