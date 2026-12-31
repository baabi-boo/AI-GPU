# SPDX-License-Identifier: Apache-2.0
"""Optional native stream exercise. Does not produce a build receipt or matrix job report."""

from argparse import ArgumentParser
from pathlib import Path
import subprocess

from sw.tools.dxa_int8_gemm.dxa_gemm.reference import check_dense, generate
from sw.tools.dxa_int8_gemm.dxa_gemm.tiles import Reduction, Shape, gzip_member, pack
from sw.tools.dxa_int8_gemm.dxa_gemm.wire import decode_frame
from tools.aigpu_prof.dxa_stream import Exchange, Stream, capture
from tools.aigpu_prof.records import check, json_bytes, publish
from tools.aigpu_prof.report import html_report


def exercise(model, out, shape, encoding, failure):
    mode = "failed" if failure else "success"
    name = f"{encoding}-{shape.m}x{shape.k}x{shape.n}-{mode}"
    root = out / name
    root.mkdir()
    a, b = generate(shape, 123)
    publish(root / "A.i8", a)
    publish(root / "B.i8", b)
    traces = root / "traces"
    traces.mkdir()
    pair = traces / "pair-0001"
    pair.mkdir()
    tiles = tuple(shape.plan())
    check(shape.pairs == 1, "this stream exercise expects a single pair")
    for member, tile in zip(("first.gz", "second.gz"), tiles, strict=True):
        publish(pair / member, gzip_member(pack(shape, a, b, tile), encoding))
    command = [model, "--framed-results", "--codec", "gzip", "--second-gzip-input", "second.gz",
               "--second-source-windows", "--second-read-failure", "--second-source-error-revoke",
               "--audit-second-host-pins", "--audit-second-verify-pins", "--audit-second-write-pins"]
    if failure:
        command.append("--fail-second-result-read")
    proc = subprocess.run([*command, "first.gz"], cwd=pair, capture_output=True, timeout=45)
    publish(pair / "stdout.bin", proc.stdout)
    publish(pair / "stderr.log", proc.stderr)
    check(proc.returncode == (2 if failure else 0), f"unexpected model exit {proc.returncode}, see {pair}")
    exchange = Exchange.parse(Stream.load(pair), "error-revoke")
    report = capture(exchange)
    check(exchange.failed == failure, "stream outcome differs from requested exercise")
    if not failure:
        reduction = Reduction(shape)
        for tile, values in zip(tiles, decode_frame(proc.stdout), strict=True):
            reduction.add(tile, values)
        result = reduction.finish()
        check_dense(shape, a, b, result)
        publish(root / "C.i32le", result)
    publish(root / "profile.json", json_bytes(report.as_record(), pretty=True))
    publish(root / "profile.html", html_report(report))
    print(f"Direct stream {name} checked, {exchange.cycles} cycles, {len(proc.stdout)} frame bytes", flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(mode=0o700)
    for dims in ((4, 16, 8), (3, 7, 3), (4, 23, 4)):
        for encoding in ("stored", "fixed", "tail"):
            for failed in (False, True):
                exercise(args.model.resolve(), args.out, Shape(*dims), encoding, failed)


if __name__ == "__main__":
    main()
