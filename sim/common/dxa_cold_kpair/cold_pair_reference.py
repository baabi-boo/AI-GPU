# SPDX-License-Identifier: Apache-2.0
"""Reconstruct historical file digests from the original named public evidence."""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[3]
EVIDENCE = ROOT / "docs/project/evidence/b2-wave-16"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(path):
    require(path.resolve(strict=True) == path and path.is_file(), f"indirect file in historical comparison: {path}")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def load(path):
    require(path.resolve(strict=True) == path and path.is_file(), f"indirect public evidence: {path}")
    return json.loads(path.read_bytes())


@dataclass(frozen=True)
class Profile:
    number: int
    key: str
    target: str
    document: str
    section: str = ""

    @property
    def published(self):
        return EVIDENCE / ("w16-dxa-" + self.document + ".json")


# P234 qualified the write origin separately. The documented "second"
# comparison is the earlier P231 stock-lease model, then P235 adds both.
EARLY = (
    Profile(219, "default", "guarded-cold-host-sim-check", "cold-kpair-host-sim"),
    Profile(224, "selectable", "guarded-cold-selectable-codec", "selectable-cold-codec-record"),
    Profile(227, "lease", "guarded-cold-paid-lease-retire", "cold-paid-result-lease-retire"),
    Profile(228, "source", "guarded-cold-paid-source-retire", "cold-paid-source-retirement"),
    Profile(230, "boot", "guarded-cold-paid-boot-rearm", "cold-paid-boot-rearm"),
    Profile(231, "second", "guarded-cold-second-stock-lease", "cold-second-stock-lease"),
    Profile(235, "import", "guarded-cold-second-import", "cold-second-import", "import"),
    Profile(236, "readback", "second-import-readback", "cold-second-import-readback", "readback"),
    Profile(237, "compute", "second-compute", "cold-second-native-compute", "compute"),
    Profile(238, "writeback", "second-result-writeback", "cold-second-result-writeback", "writeback"),
    Profile(239, "resultrow", "second-result-readback", "cold-second-result-readback", "result_readback"),
    Profile(240, "auth", "second-result-auth", "cold-second-result-auth", "result_authorization"),
    Profile(241, "write", "second-guarded-result-write", "cold-second-guarded-result-write", "guarded_result_write"),
)

# The final four are rechecked directly in the accepted P246 chain.
PAID = (
    Profile(242, "verify", "", "cold-second-guarded-result-verify", "result_verification"),
    Profile(243, "close", "", "cold-second-guarded-result-write-close", "result_write_window_close"),
    Profile(244, "host", "", "cold-second-paid-host-result", "paid_host_result"),
    Profile(245, "retire", "", "cold-second-tmem-lease-retire", "tmem_lease_retirement"),
)
PROFILES = EARLY + PAID


def historical(profile):
    """Recover published raw file digests. Only P219–242 expose full typed rows."""
    original = load(profile.published)
    record = original["named_second_" + profile.section] if profile.section else original
    n = profile.number
    if n >= 243:
        return record["raw_file_sha256" if n == 243 else "raw_sha256"], None, {}
    key = "selectable_cases" if n == 224 else "integrated_cases" if 227 <= n <= 231 else "cases"
    cases = record[key]
    raw, extra = {}, {}
    for name, case in cases.items():
        if n == 219:
            raw[name + ".gz"] = case["input_sha256"]
            raw[name + ".log"] = case["stdout_sha256"]
        else:
            raw[name + ".input"] = case["input_sha256"]
            raw[name + ".log"] = case["status_sha256"]
            if n == 224:
                raw[name + ".result"] = case["output_sha256"]
            else:
                raw[name + ".output"] = case["stdout_sha256" if n == 242 else "payload_sha256"]
    if n == 219:
        extra["source_input_sha256"] = sha(ROOT / "hw/dv/hbm_de/p159_gzip_kpair_fixture.hpp")
    if n == 224:
        extra["invalid_cli_invocations"] = record["invalid_cli_invocations"]
        require(len(record["invalid_cli_invocations"]) == 4, "incomplete selectable CLI controls")
        for name, case in record["invalid_cli_invocations"].items():
            raw[name + ".log"] = case["stderr_sha256"]
    if n >= 235:
        raw["first.input"] = record["original_input_sha256"]
        extra["original_input_sha256" if n == 236 else "first_input_sha256"] = raw["first.input"]
    if n == 241:
        raw["normal.output"] = extra["normal_payload_sha256"] = record["normal_payload_sha256"]
        raw["normal.log"] = extra["normal_status_sha256"] = record["normal_status_sha256"]
    return raw, cases, extra


def references():
    index = load(EVIDENCE / "w16-dxa-cold-second-source-windows.json")["mounted_compatibility"]
    require(set(index) == {p.key for p in PROFILES} and len(index) == 17, "changed OFF inventory")
    result = {}
    for profile in PROFILES:
        raw, cases, extra = historical(profile)
        item = index[profile.key]
        require(len(raw) == item["raw_files"] and all(re.fullmatch(r"[a-z0-9_.-]+", name)
                and re.fullmatch(r"[0-9a-f]{64}", value) for name, value in raw.items()),
                f"published file list changed at {profile.key}")
        require(item["cases"] > 0 and (cases is None or len(cases) == item["cases"]),
                f"published case list changed at {profile.key}")
        result[profile.key] = dict(raw=raw, cases=cases, extra=extra, count=item["cases"],
                                   document_sha256=sha(profile.published))
    require(sum(row["count"] for row in result.values()) == 129
            and sum(len(row["cases"] or {}) for row in result.values()) == 70
            and sum(len(row["raw"]) for row in result.values()) == 374, "incomplete OFF reference")
    return result


def check_raw(directory, expected):
    names = {p.name for p in directory.iterdir()}
    require(names == set(expected) | {"receipt.json"}, f"unexpected or missing files in {directory}")
    for name, value in sorted(expected.items()):
        require(sha(directory / name) == value, f"historical raw file differs: {directory / name}")


def paid_raw(number):
    if number == 246:
        proof = load(EVIDENCE / "w16-dxa-cold-second-source-windows.json")["named_paired_second_source_windows"]
        require(proof["cases"] == 8 and proof["raw_files"] == len(proof["raw_sha256"]) == 18,
                "missing P246 reference")
        return proof["raw_sha256"]
    profile, = (p for p in PAID if p.number == number)
    return historical(profile)[0]
