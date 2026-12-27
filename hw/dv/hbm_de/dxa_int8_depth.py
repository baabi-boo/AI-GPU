#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Generate or check the 4 x 1041 x 4 signed K reduction challenge. Host only."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct
import zlib

K = 1041
A_MAIN, A_LAST = (-128, 127, -128, 127), (-127, 125, -123, 121)
B_MAIN, B_LAST = (-128, 127, 127, -128), (-119, 117, 113, -111)
IDENTITY = (
    dict(slot=1, desc=114, install=0, write=155, read=135, close=0, epoch=367038513, prepare=0, destination=768),
    dict(slot=2, desc=36, install=181, write=98, read=85, close=136, epoch=367038514,
         prepare=506072043, destination=832),
)


def need(condition, detail):
    if not condition:
        raise ValueError(detail)


def digest(data):
    return sha256(data).hexdigest()


def operands():
    a = [[first] * (K - 1) + [last] for first, last in zip(A_MAIN, A_LAST, strict=True)]
    # Encode the slice number across two rows. A duplicate or skipped term changes the partial tile.
    for d in range(65):
        a[0][16*d + ((11*d + 3) % 16)] += 2 * (1 + d % 8)
        a[2][16*d + ((3*d + 9) % 16)] += 2 * (1 + d // 8)
    return struct.pack(f"<{4*K}b", *sum(a, [])), struct.pack(f"<{4*K}b", *(B_MAIN * (K - 1) + B_LAST))


def expected(d):
    """Closed form per slice. B is constant along K except in the final lane."""
    if d == 65:
        return tuple(x*y for x in A_LAST for y in B_LAST)
    changes = (2 * (1 + d % 8), 0, 2 * (1 + d // 8), 0)
    return tuple((16*x + change)*y for x, change in zip(A_MAIN, changes, strict=True) for y in B_MAIN)


def member(path, slot, d, a, b):
    raw = path.read_bytes()
    need(20 <= len(raw) <= 161 and len(raw) == slot["gzip_bytes"]
         and digest(raw) == slot["gzip_sha256"], f"member {d} changed")
    z = zlib.decompressobj(31)
    data = z.decompress(raw, 129)
    need(len(data) == 128 and z.eof and not z.unconsumed_tail and not z.unused_data
         and digest(data) == slot["input_sha256"], f"member {d} invalid")
    for offset, byte in enumerate(data):
        segment, lane = divmod(offset, 64)
        bank, k = divmod(lane, 8)
        step = 16*d + 8*segment + k
        want = 0
        if step < K:
            want = a[bank*K + step] if bank < 4 else b[4*step + bank - 4]
        need(byte == want, f"member {d}, byte {offset} differs from input")
    return digest(data)


def check(root, a, b, rounded_control):
    for key, raw in (("A", a), ("B", b)):
        need((root / (key + ".i8")).read_bytes() == raw, f"{key} differs from challenge")
    report = (root / "report.json").read_bytes()
    job = json.loads(report)
    need(job["format"] == "dxa-int8-gemm-v1" and job["shape"] == dict(m=4, k=K, n=4) and job["seed"] is None
         and job["operands"] == dict(a_sha256=digest(a), b_sha256=digest(b),
                                    a_bytes=len(a), b_bytes=len(b)), "wrong workload")
    need(job["outcome"] == "complete" and not job["partial"] and job["first_mismatch"] is None,
         "incomplete transfer")
    observed = job["observed"]
    need(job["plan"]["useful_tiles"] == observed["checked_tiles"] == 66
         and job["plan"]["padding_tiles"] == observed["checked_padding_tiles"] == 0
         and len(job["runs"]) == observed["starts"] == observed["confirmed_resets"]
         == observed["complete_pairs"] == job["plan"]["pairs"] == len({item["run_id"] for item in job["runs"]}) == 33,
         "missing or repeated pair")
    need(observed["read_errors"] == observed["corrections"] == 0
         and job["plan"]["useful_ops"] == observed["useful_ops"] == 33312
         and job["plan"]["padding_ops"] == observed["padding_ops"] == 480
         and observed["decoded_bytes"] == 8448, "wrong counters")
    for field in ("cycles", "phy_paid", "phy_reads", "phy_writes"):
        need(sum(run["events"]["SIM"][field] for run in job["runs"]) == observed[field], f"wrong {field}")
    submitted = 0
    partials, members = [], set()
    for i, run in enumerate(job["runs"], 1):
        path = root / "trace" / f"pair-{i:04d}"
        frame = (path / "stdout.bin").read_bytes()
        log = (path / "stderr.log").read_bytes()
        need(run["pair"] == i and run["exit_code"] == 0 and run["outcome"] == "complete"
             and len(frame) == run["stdout_bytes"] == 200 and digest(frame) == run["stdout_sha256"]
             and len(log) == run["stderr_bytes"] > 0 and digest(log) == run["stderr_sha256"]
             and struct.unpack_from("<8sHHI", frame) == (b"DXARSLT1", 1, 2, 92), f"bad frame {i}")
        for j, (slot, side) in enumerate(zip(run["slots"], ("first", "second"), strict=True)):
            d = 2*(i-1) + j
            need(slot["padding"] is False and slot["origin"] == dict(row=0, col=0, depth=16*d)
                 and slot["logical"] == dict(m=4, k=min(16, K-16*d), n=4), f"wrong depth {d}")
            prefix = struct.pack("<6B2xIIQH2x", *IDENTITY[j].values(), 64)
            need(slot["identity"] == IDENTITY[j] and frame[16+92*j:44+92*j] == prefix, f"bad identity {d}")
            members.add(member(path / (side + ".gz"), slot, d, a, b))
            submitted += slot["gzip_bytes"]
            raw = frame[44+92*j:108+92*j]
            need(digest(raw) == slot["payload_sha256"], f"payload changed at slice {d}")
            values = struct.unpack("<16i", raw)
            for cell, (got, want) in enumerate(zip(values, expected(d), strict=True)):
                need(got == want, f"slice {d}, cell {divmod(cell, 4)} expected {want}, observed {got}")
            partials.append(values)
    need(len(members) == len(set(partials)) == 66, "distinct slice coverage lost")
    need(submitted == observed["submitted_bytes"], "wrong submitted bytes")
    dense = (root / "C.i32le").read_bytes()
    values = struct.unpack("<16i", dense)
    need(len(dense) == job["output_bytes"] and digest(dense) == job["output_sha256"]
         and tuple(map(sum, zip(*partials, strict=True))) == values,
         "dense output disagrees with the paired payloads")
    need(len(set(values)) == 16 and min(values) < 0 < max(values)
         and all(2**24 < abs(v) < 2**31 and v % 2 for v in values), "numerical boundary lost")
    # Convert each final cell to IEEE binary32 once, then back to int. This
    # tests the sensitivity of exact checking, not a floating-point GEMM.
    rounded = struct.unpack("<16f", struct.pack("<16f", *values))
    need(all(x != y for x, y in zip(values, rounded, strict=True)), "insensitive rounding control")
    if rounded_control:
        with rounded_control.open("xb") as stream:
            stream.write(struct.pack("<16i", *map(int, rounded)))
    print(json.dumps(dict(scope="host-only check of recorded transfers", report_sha256=digest(report),
                          output_sha256=digest(dense), values=values, partial_cells=1056,
                          distinct_members=len(members), binary32_roundtrip_changes=16, observed=observed), indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("generate", "check"))
    parser.add_argument("dir", type=Path)
    parser.add_argument("--rounded-control", type=Path,
                        help="on successful check, write an intentionally wrong INT32 product at a new path")
    args = parser.parse_args()
    lhs, rhs = operands()
    if args.action == "generate":
        if args.rounded_control:
            parser.error("--rounded-control requires check")
        args.dir.mkdir(mode=0o700)
        (args.dir / "A.i8").write_bytes(lhs)
        (args.dir / "B.i8").write_bytes(rhs)
        print(f"host-only inputs A={digest(lhs)} B={digest(rhs)}")
    else:
        check(args.dir, lhs, rhs, args.rounded_control)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, IndexError, KeyError, zlib.error, struct.error) as error:
        raise SystemExit(f"depth challenge rejected: {error}") from error
