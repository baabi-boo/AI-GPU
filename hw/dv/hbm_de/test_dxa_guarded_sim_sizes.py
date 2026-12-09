#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify the bounded variable-size CLI against real stock reports and LSU bytes."""
import argparse
from dataclasses import dataclass
from pathlib import Path
import subprocess


@dataclass(frozen=True)
class Record:
    source: int
    width_log2: int
    extent: int
    shape: int | None = None
    origin: int = 0
    stride: int | None = None
    fill: int = 0
    expected: int | None = None

    @property
    def width(self):
        return 1 << self.width_log2

    @property
    def length(self):
        return self.extent * self.width

    def wire(self):
        # Construct canonical LE128 bytes independently of the production codec.
        data = bytearray(128)
        data[:8] = b"DXA2" + bytes((1, 1, self.width_log2, 0))
        data[8:16] = self.source.to_bytes(8, "little")
        data[16:18] = (self.shape if self.shape is not None else self.extent).to_bytes(2, "little")
        data[26:28] = self.extent.to_bytes(2, "little")
        data[36:40] = self.origin.to_bytes(4, "little", signed=True)
        data[56:62] = (self.stride if self.stride is not None else self.width).to_bytes(6, "little")
        data[86:94] = self.fill.to_bytes(8, "little")
        data[94:98] = (self.length if self.expected is None else self.expected).to_bytes(4, "little")
        return data

    def reference(self, base, data):
        out = []
        for i in range(self.origin, self.origin + self.extent):
            if 0 <= i < (self.extent if self.shape is None else self.shape):
                at = self.source - base + i * (self.width if self.stride is None else self.stride)
                assert 0 <= at <= len(data) - self.width
                out.append(data[at:at + self.width])
            else:
                out.append(self.fill.to_bytes(8, "little")[:self.width])
        return b"".join(out).hex()


class Proof:
    def __init__(self, executable, out):
        self.exe = executable.resolve(strict=True)
        self.out = out.resolve()
        self.out.mkdir()
        self.checks = 0
        self.runs = 0
        self.images = tuple(bytes((i * step + bias) & 255 for i in range(384))
                            for step, bias in ((19, 17), (29, 67)))
        for n, image in zip(("a", "b"), self.images, strict=True):
            self.file(f"{n}.payload", image)

    def check(self, condition, message):
        if not condition:
            raise AssertionError(message)
        self.checks += 1

    def file(self, name, data):
        path = self.out / name
        with path.open("xb") as stream:
            stream.write(data)
        return path

    def line(self, line, label, **want):
        parts = line.split()
        self.check(parts and parts[0] == label, f"{label} output missing: {line}")
        fields = dict(part.split("=", 1) for part in parts[1:])
        self.check(len(fields) == len(parts) - 1, f"{label} repeated field")
        for key, value in want.items():
            self.check(fields.get(key) == str(value), f"{label}.{key}: wanted {value}, got {fields.get(key)}")
        return fields

    def run(self, name, pair, status):
        files = [self.file(f"{name}-{part}.le128", record.wire())
                 for part, record in zip(("a", "b"), pair, strict=True)]
        args = [self.exe, files[0], self.out / "a.payload", files[1], self.out / "b.payload"]
        raw = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, timeout=60)
        self.file(f"{name}.stdout", raw.stdout)
        self.file(f"{name}.stderr", raw.stderr)
        self.runs += 1
        self.check(raw.returncode == status, f"{name} status {raw.returncode}, wanted {status}: {raw.stdout!r}")
        self.check(not raw.stderr, f"{name} unexpected stderr")
        return raw.stdout.decode("ascii").splitlines()

    def success(self, name, a, b):
        lines = self.run(name, (a, b), 0)
        self.check(len(lines) == 9, f"{name} missing complete result")
        # Stock destinations end the first 32-byte row after exactly four bytes.
        expected_lsu = sum(2 if rec.length <= 4 else 4 for rec in (a, b))
        s = self.line(lines[0], "SUMMARY", result="complete", meta_committed=4, meta_read=4,
                      meta_error=0, device_committed=4, device_error=0, completion_b=4,
                      lsu_rows=expected_lsu, staged=128, qualified=128, retired=128, live=0)
        self.check(0 < int(s["cycles"]) < 16_000 and int(s["device_read"]) >= 4,
                   f"{name} lacks bounded modeled device traffic")
        for slot, (rec, base, image) in enumerate(zip((a, b), (0x200, 0x480), self.images, strict=True)):
            idx = 1 + 4 * slot
            ident = {"slot": slot, "ticket": 64 * (slot + 1), "epoch": 292 + slot, "tag": 167}
            self.line(lines[idx], "INGEST", **ident, status=0, beats=2, staged=1)
            self.line(lines[idx + 1], "REPORT", **ident, success=1, b0=0, b1=0, publish=0,
                      publish_bytes=128, fetch_valid=1, fetch=0, beats=2, corrected=0, child=1,
                      mask=5, notified=5, outcome=0, status=0, codec=0,
                      bytes=f"{rec.length},0,{rec.length}", lease_fault=0)
            wanted = rec.reference(base, image)
            for cta in (0, 2):
                self.line(lines[idx + 2 + cta // 2], "READBACK", slot=slot, cta=cta, bytes=wanted)

    def malformed(self, name, record):
        lines = self.run(name, (Record(0x200, 2, 1), record), 2)
        self.check(len(lines) == 1, f"{name} did not fail before transport")
        self.line(lines[0], "SUMMARY", result="malformed-input", cycles=0, meta_write=0,
                  meta_read=0, device_write=0, device_read=0, completion_b=0, lsu_rows=0,
                  staged=0, qualified=0, retired=0, live=0)

    def bad_source_span(self):
        lines = self.run("source-one-byte-over", (Record(0x200, 2, 1), Record(0x5ff, 0, 2)), 3)
        self.check(len(lines) == 3, "stock rejection fabricated a report or readback")
        self.line(lines[0], "SUMMARY", result="rejected", meta_committed=4, meta_read=4,
                  device_write=0, device_read=0, completion_b=0, lsu_rows=0,
                  staged=64, qualified=0, retired=0, live=1)
        self.line(lines[1], "INGEST", slot=0, ticket=64, epoch=292, tag=167, status=0, beats=2, staged=1)
        self.line(lines[2], "INGEST", slot=1, ticket=128, epoch=293, tag=167, status=4, beats=2, staged=0)


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--simulator", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    opts = parser.parse_args()
    proof = Proof(opts.simulator, opts.out)
    proof.success("byte-and-max", Record(0x37f, 0, 1), Record(0x5dc, 2, 9))
    proof.success("word-and-two-halfwords", Record(0x203, 2, 1), Record(0x49d, 1, 2))
    proof.success("cross-row-with-oob-fill", Record(0x23f, 1, 6, shape=4, origin=-1, stride=3, fill=0x6d52),
                  Record(0x4dc, 0, 5))
    proof.success("byte-and-halfword-full-destination", Record(0x261, 0, 36), Record(0x5dc, 1, 18))
    proof.malformed("output-37", Record(0x480, 0, 37))
    proof.malformed("different-length-field", Record(0x486, 1, 4, expected=7))
    proof.malformed("unaligned-native-eight-byte-element", Record(0x480, 3, 1))
    proof.bad_source_span()
    print(f"PASS p171_guarded_sim_sizes checks={proof.checks} runs={proof.runs}")


if __name__ == "__main__":
    main()
