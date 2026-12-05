#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Opt-in, single-invocation, nominal replay of a trusted local Wave 15 executable."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
import sys
import tempfile
import time

from check_footer import InvalidReceipt, TARGETS, __file__ as VALIDATOR_FILE, nominal

VALID = "VALID_NOMINAL_FOOTER"
REJECT = "REJECTED"
STREAM_LIMIT = 1 << 20  # validator reads at most this many bytes from each raw stream
VALIDATOR_SHA256 = "68875f77b191767e484458241d93f1fa47d01988e8f5944d1f990bf134b95c17"


def sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for data in iter(lambda: stream.read(1 << 20), b""):
            digest.update(data)
    return digest.hexdigest()


def capture(exe_name: str, cwd: Path, out: Path, timeout: float, report: dict) -> None:
    """Drain distinct pipes through EOF (including inherited FDs), bounded by size/time."""
    deadline = time.monotonic() + timeout
    limit_hit = False
    with (out / "stdout.bin").open("xb") as so, (out / "stderr.bin").open("xb") as se:
        with subprocess.Popen([f"./{exe_name}"], cwd=cwd, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True) as proc:
            with selectors.DefaultSelector() as sel:
                sel.register(proc.stdout, selectors.EVENT_READ, so)
                sel.register(proc.stderr, selectors.EVENT_READ, se)
                while sel.get_map() and not limit_hit:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not (events := sel.select(remaining)):
                        report["timed_out"] = True
                        break
                    for key, _ in events:
                        dest = key.data
                        chunk = os.read(key.fd, min(65536, STREAM_LIMIT + 1 - dest.tell()))
                        if not chunk:
                            sel.unregister(key.fd)
                            continue
                        dest.write(chunk)
                        if dest.tell() > STREAM_LIMIT:
                            limit_hit = True
                            break
            if not (limit_hit or report["timed_out"]):
                try:
                    proc.wait(timeout=max(0, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    report["timed_out"] = True
            if limit_hit or report["timed_out"]:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
            report["child_returncode"] = proc.returncode
    if report["timed_out"]:
        raise InvalidReceipt("nominal executable or its output stream timed out")
    if limit_hit:
        raise InvalidReceipt("unexpectedly large output; captured a bounded prefix")
    report["stream_capture_complete"] = True


def execute(target: str, build_dir: Path, expected: str, out: Path, *, pin=False, timeout=120.0) -> dict:
    # Fresh, caller-owned location; never consume or overwrite stale success evidence.
    if target not in TARGETS or not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ValueError("unsupported target or invalid expected executable SHA-256")
    if not (math.isfinite(timeout) and 0 < timeout <= 120):
        raise ValueError("timeout must be positive and at most 120 seconds")
    base = build_dir.resolve(strict=True)
    out = out.absolute()
    # A future clean run can delete <build>/<target>; never put the receipt there.
    if out.resolve().is_relative_to(base):
        raise ValueError("put the new receipt outside the build directory")
    out.mkdir(mode=0o700, exist_ok=False)
    exe = base / target / f"sim_{target}"
    stdout, stderr = out / "stdout.bin", out / "stderr.bin"
    report = dict(schema="wave15.nominal-replay.v1", target=target, verdict=REJECT,
                  expected_executable_sha256=expected, source_executable=str(exe),
                  pin_counts=pin, timeout_seconds=timeout, child_returncode=None,
                  timed_out=False, stream_capture_complete=False, argv=[f"./{exe.name}"], cwd="fresh private replay directory")
    try:
        if Path(VALIDATOR_FILE).resolve() != Path(__file__).with_name("check_footer.py").resolve():
            raise InvalidReceipt("unexpected imported validator path")
        report["validator_sha256"] = sha(Path(VALIDATOR_FILE))
        if report["validator_sha256"] != VALIDATOR_SHA256:
            raise InvalidReceipt("unexpected footer validator revision")
        if not exe.is_file() or not os.access(exe, os.X_OK):
            raise InvalidReceipt("expected named executable is missing or not executable")
        with tempfile.TemporaryDirectory(prefix="child-", dir=out) as tmp:
            # Execute the exact bytes copied and checked, not a mutable source pathname.
            child = Path(tmp) / exe.name
            digest = hashlib.sha256()
            with exe.open("rb") as src, child.open("xb") as dst:
                for data in iter(lambda: src.read(1 << 20), b""):
                    dst.write(data)
                    digest.update(data)
            report["staged_executable_sha256"] = digest.hexdigest()
            if report["staged_executable_sha256"] != expected:
                raise InvalidReceipt("executable digest did not match pin; no child launched")
            child.chmod(stat.S_IRUSR | stat.S_IXUSR)
            capture(exe.name, Path(tmp), out, timeout, report)
        # Decode bytes explicitly: universal-newline conversion would hide lone CR.
        raw_out = stdout.read_bytes().decode("utf-8", "strict")
        raw_err = stderr.read_bytes().decode("utf-8", "strict")
        footer = nominal(target, raw_out, raw_err, report["child_returncode"], pin=pin)
        # Narrower than general parser: both of these exact harnesses are silent
        # except for a single stdout footer. New diagnostics deserve human review.
        if raw_err or len([line for line in raw_out.replace("\r\n", "\n").split("\n") if line.strip(" \t")]) != 1:
            raise InvalidReceipt("exact nominal bench emitted additional output")
        report.update(verdict=VALID, checks_passed=footer.checks_passed, cycles=footer.cycles,
                      sva_field="literal_zero_not_an_assertion_event_count")
    except (InvalidReceipt, OSError, UnicodeError) as error:
        report["error"] = str(error)
    report["streams"] = {
        key: {"file": path.name, "bytes": path.stat().st_size, "sha256": sha(path)}
        for key, path in (("stdout", stdout), ("stderr", stderr)) if path.exists()
    }
    # Absence of a finished receipt, nonzero CLI status, or any other schema/verdict
    # is not success. Publish JSON last after the byte streams are closed and hashed.
    tmp_receipt = out / ".receipt.pending"
    tmp_receipt.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp_receipt.replace(out / "receipt.json")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=sorted(TARGETS), required=True)
    parser.add_argument("--build-dir", type=Path, required=True)
    parser.add_argument("--binary-sha256", required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--pin-counts", action="store_true")
    parser.add_argument("--timeout", type=float, default=120)
    args = parser.parse_args()
    try:
        report = execute(args.target, args.build_dir, args.binary_sha256, args.out_dir,
                         pin=args.pin_counts, timeout=args.timeout)
    except (OSError, ValueError) as error:
        print(f"receipt not produced: {error}", file=sys.stderr)
        return 2
    print(f"{report['verdict']}: {args.out_dir / 'receipt.json'}")
    return 0 if report["verdict"] == VALID else 1


if __name__ == "__main__":
    raise SystemExit(main())
