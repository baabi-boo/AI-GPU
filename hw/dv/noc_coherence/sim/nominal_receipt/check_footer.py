# SPDX-License-Identifier: Apache-2.0
"""Fixture-tested prototype: single-target, nominal P2/router receipts only."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass


class InvalidReceipt(ValueError):
    """No verifiable nominal PASS can be reported."""


# expected harness tag, expected elaborated top, observed snapshot pass/cycle counts
TARGETS = {
    "p2_sva_integration": ("tb_p2_sva_integration", "VX_p2_coh_sva_wrap", (64, 1218)),
    "noc_router": ("tb_noc_router", "VX_noc_router_top", (3531, 4)),
}
POS = r"([1-9][0-9]{0,19})"
FIELDS = rf"CHECKS_PASSED={POS} CHECKS_FAILED=0 SVA_FAILURES=0 cycles={POS}"
# Nominal successful harnesses print only their own footer; tolerate plain
# untagged simulator chatter before it, but don't ignore malformed competing messages.
RESERVED = re.compile(r"\[tb_|checks_(?:passed|failed)|sva_failures|\bcycles\s*=", re.I | re.ASCII)
ERR = re.compile(r"%Error\b|%Error[-:]|\$error\b|\$fatal\b|\bAssertion failed\b|\bFAIL:|\bWATCHDOG_ALERT\b|\bP2_SVA_CANARY_ARMED\b", re.I | re.ASCII)


@dataclass(frozen=True)
class Footer:
    target: str
    checks_passed: int
    cycles: int


def require(condition: bool, why: str) -> None:
    if not condition:
        raise InvalidReceipt(why)


def as_lines(stream: str) -> list[str]:
    require(type(stream) is str, "stream is not text")
    # Honor LF/CRLF only, not ordinals recognized by splitlines() or terminal escapes.
    stream = stream.replace("\r\n", "\n")
    require(all(c == "\n" or c == "\t" or c.isprintable() for c in stream), "control character in stream")
    return [line for line in stream.split("\n") if line.strip(" \t")]


def nominal(target: str, stdout: str, stderr: str, returncode: int, *, pin: bool = False) -> Footer:
    """Pass *actual* binary streams and exit code; do not feed combined CI/build logs."""
    require(type(target) is str and target in TARGETS, "unknown target")
    require(type(returncode) is int and returncode == 0, "nominal process did not exit zero")
    tag, _, baseline = TARGETS[target]
    out, err = as_lines(stdout), as_lines(stderr)
    require(not any(ERR.search(line) for line in out + err), "error, failure, or canary diagnostic")
    require(not any(RESERVED.search(line) for line in err), "misplaced harness or summary in stderr")
    candidates = [i for i, line in enumerate(out) if RESERVED.search(line)]
    require(len(candidates) == 1, "expected exactly one stdout footer candidate")
    i = candidates[0]
    require(i == len(out) - 1, "footer was not the last nonblank line")
    m = re.fullmatch(rf"\[{re.escape(tag)}\] {FIELDS}", out[i], re.ASCII)
    if not m:
        raise InvalidReceipt("wrong harness ID, malformed footer, or nonzero failure counter")
    checks, cycles = map(int, m.groups())
    # C++ uses signed int for checks and unsigned long long for cycles on the host.
    require(checks <= 2**31 - 1 and cycles <= 2**64 - 1, "counter out of range")
    require(not pin or (checks, cycles) == baseline, "count differs from the selected snapshot")
    return Footer(target, checks, cycles)


def equal_field(obj: dict, key: str, value) -> None:
    require(key in obj and type(obj[key]) is type(value) and obj[key] == value, f"missing/mismatched {key}")


def verify_record(obj: dict, expected: str, raw_stdout: str, raw_stderr: str, rc: int, *, pin: bool = False) -> Footer:
    """Check one '--test TARGET' sim_results.json against independently captured binary output."""
    footer = nominal(expected, raw_stdout, raw_stderr, rc, pin=pin)
    require(type(obj) is dict, "expected report object")
    for k, val in (("schema_version", 1), ("lint_only", False), ("overall_verdict", "PASS"),
                   ("total_checks_passed", footer.checks_passed), ("total_checks_failed", 0), ("total_sva_failures", 0)):
        equal_field(obj, k, val)
    rows = obj.get("targets")
    require(type(rows) is list and len(rows) == 1 and type(rows[0]) is dict, "expected one target record")
    row = rows[0]
    for k, val in (("target", expected), ("top", TARGETS[expected][1]), ("mode", "sim"),
                   ("assertions_enabled", True), ("returncode", 0), ("verdict", "PASS"),
                   ("checks_passed", footer.checks_passed), ("checks_failed", 0), ("sva_failures", 0),
                   ("stdout_lines", as_lines(raw_stdout))):
        equal_field(row, k, val)
    return footer


def read_json(text: str) -> dict:
    """Reject duplicate object keys instead of silently accepting the last verdict."""
    def no_duplicates(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, f"duplicate JSON key {key}")
            result[key] = value
        return result
    def no_nonfinite(constant):
        raise InvalidReceipt(f"not a JSON number: {constant}")

    try:
        obj = json.loads(text, object_pairs_hook=no_duplicates, parse_constant=no_nonfinite)
    except json.JSONDecodeError as e:
        raise InvalidReceipt("invalid JSON") from e
    require(type(obj) is dict, "expected JSON object")
    return obj
