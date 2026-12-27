#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check an externally pinned W16 ledger-gate packet without granting approval.

The historical --validate-evidence mode is a schema check. This opt-in
reader also binds a clean candidate, an independent test plan, measured
populations, retained bytes and a separately pinned review of the summary.
It neither runs those tests nor authenticates the supplier of the pins.
"""

import argparse
import codecs
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import b2_program_tracker as tracker  # noqa: E402
import b2_wave_gates as legacy  # noqa: E402
from baseline_packet_io import PacketReader, load_json_bytes  # noqa: E402

LEDGER = "docs/project/b2_program_ledger.json"
MACHINE = {"verilator_lint_clean", "rtlsim_unit_pass", "sva_zero_failures", "yosys_synth_clean"}
REVIEW = "pro_rtl_review"
EXPECTED = MACHINE | {REVIEW}
INVALID_NAMES = {"pending", "unknown", "none", "null", "advisory", "na", "tbd", "unassigned", "self"}
NO_REVIEW = {"not_reviewed", "not-reviewed", "not reviewed", "review pending", "pending review"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return sha256(data).hexdigest()


def pin(value):
    require(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) and int(value, 16),
            "expected a nonzero lowercase SHA-256")
    return value


def named(value):
    return (isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._@+-]{0,127}", value)
            and "replace_with" not in value.lower() and value.lower() not in NO_REVIEW
            and not INVALID_NAMES.intersection(re.split(r"[^a-z0-9]", value.lower())))


def positive(value):
    return type(value) is int and 0 < value < 2**63


def text(value):
    # JSON escape sequences can represent lone surrogates even in UTF-8 JSON.
    if not isinstance(value, str) or "\0" in value:
        return False
    value.encode("utf-8", errors="strict")
    return True


def record(reader, name, expected):
    data = reader.read_bytes(name, 2 << 20)
    require(digest(data) == pin(expected), f"wrong digest for {name}")
    obj = load_json_bytes(data, name)
    require(isinstance(obj, dict) and type(obj.get("schema_version")) is int and obj["schema_version"] == 1,
            f"expected schema version 1 in {name}")
    return obj


def candidate(root, revision):
    require(isinstance(revision, str) and re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", revision),
            "a full lowercase candidate commit is required")
    # Read the committed ledger, never an alternate local JSON file.
    git = tracker._git_output
    require(not git(root, "status", "--porcelain=v1", "--untracked-files=all", "--ignore-submodules=none"),
            "use the exact clean candidate checkout")
    require(git(root, "ls-tree", "HEAD", "--", LEDGER).startswith(b"100644 blob "),
            "missing regular ledger in candidate tree")
    index = tracker.git_paths(root, "ls-files", "-v", "-z")
    require(index and all(item.startswith("H ") for item in index), "unexpected index flags in candidate")
    raw = git(root, "show", "HEAD:" + LEDGER)
    ledger = load_json_bytes(raw, LEDGER)
    boundary = ledger.get("evidence_boundary", {})
    allowed, forbidden = boundary.get("allowed_levels"), boundary.get("forbidden_levels")
    require(all(isinstance(levels, list) and all(isinstance(k, str) for k in levels)
                for levels in (allowed, forbidden)) and "rtl_verified" in allowed and "rtl_verified" not in forbidden,
            "committed ledger does not allow the RTL evidence level")
    require(isinstance(ledger, dict) and type(ledger.get("schema_version")) is int and
            not tracker.validate_ledger(ledger), "invalid committed ADR-007 ledger")
    revisions = tracker.resolve_comparison(root, ledger["base_commit"])
    require(revisions.head == revision, "candidate commit is not the clean HEAD")
    tree = git(root, "rev-parse", "--verify", "HEAD^{tree}").decode("ascii").strip()
    policy = ledger.get("orchestration", {})
    require(policy.get("independent_review_required_per_wave") is True and
            policy.get("reviewer_model_tier") == "pro", "expected the independent pro review policy")
    wave = next((w for w in ledger["waves"] if w["id"] == "W16"), None)
    require(wave is not None and isinstance(wave["required_gates"], list) and
            sorted(wave["required_gates"]) == sorted(EXPECTED), "unsupported W16 gate population")
    return (dict(schema_version=1, wave_id="W16", source_commit=revision, source_tree=tree,
                 ledger_sha256=digest(raw)), ledger, wave["status"])


def bind(obj, common, extra, role):
    require(set(obj) == set(common) | set(extra.split()), f"unexpected or missing fields in {role}")
    require(all(obj[k] == v for k, v in common.items()), f"wrong source or plan in {role}")


def has_visible_text(value):
    return any(c.isprintable() and not c.isspace() for c in value)


def transcript(data):
    # Validate the full transcript without retaining a second 128 MiB string.
    decoder = codecs.getincrementaldecoder("utf-8")()
    visible = False
    try:
        for offset in range(0, len(data), 65536):
            end = offset + 65536
            chunk = decoder.decode(data[offset:end], final=end >= len(data))
            if "\0" in chunk:
                return False
            visible = visible or has_visible_text(chunk)
    except UnicodeDecodeError:
        return False
    return visible


def measured(reader, common, gate, expected, identity):
    require(isinstance(expected, dict) and expected and all(
        k.strip() == k and 0 < len(k) <= 512 and k.isprintable() and positive(v) for k, v in expected.items()),
            f"empty or invalid planned population for {gate}")
    row = record(reader, gate + ".json", identity)
    bind(row, common, "gate argv cwd configuration tool_sha256 log_sha256 exit_code elapsed_ns failures skipped counts", gate)
    require(row["gate"] == gate and positive(row["elapsed_ns"]) and
            all(type(row[k]) is int and row[k] == 0 for k in ("exit_code", "failures", "skipped")),
            f"failed, skipped or unmeasured gate {gate}")
    args = row["argv"]
    require(isinstance(args, list) and args and all(text(s) for s in args) and args[0].strip()
            and text(row["cwd"]) and Path(row["cwd"]).is_absolute()
            and text(row["configuration"]) and row["configuration"].strip(), f"missing invocation for {gate}")
    pin(row["tool_sha256"])
    counts = row["counts"]
    require(isinstance(counts, dict) and counts == expected and all(positive(n) for n in counts.values()),
            f"gate {gate} did not cover its independently planned population")
    log = reader.read_bytes(gate + ".log", 128 << 20)
    require(digest(log) == pin(row["log_sha256"]), f"stale log for {gate}")
    require(transcript(log), f"expected a nonempty UTF-8 text log for {gate}")


def verify(root, directory, *, revision, plan_sha256, summary_sha256, review_sha256):
    require(directory.is_absolute() and directory.resolve(strict=True) == directory and
            not directory.is_relative_to(root.resolve(strict=True)), "use an absolute external evidence directory")
    base, ledger, status = candidate(root, revision)
    with PacketReader(directory) as reader:
        plan = record(reader, "plan.json", plan_sha256)
        bind(plan, base, "implementers populations", "test plan")
        authors = plan["implementers"]
        require(isinstance(authors, list) and authors and all(named(x) for x in authors) and
                len({x.lower() for x in authors}) == len(authors), "need distinct implementer identities")
        require(isinstance(plan["populations"], dict) and set(plan["populations"]) == MACHINE,
                "need every W16 machine gate in the external plan")
        common = dict(base, plan_sha256=plan_sha256)
        summary = record(reader, "summary.json", summary_sha256)
        bind(summary, common, "adr status evidence_level foundry_signoff fpga_measured silicon_measured "
             "physical_gates_unwaived preserved_blockers generated_utc reviewer gates loc_metrics notes", "summary")
        errors = legacy.validate_wave_evidence(summary, ledger)
        require(not errors, "invalid summary: " + ", ".join(errors))
        require(summary["status"] == "complete" and summary["evidence_level"] == "rtl_verified" and
                summary["preserved_blockers"] == {"P01-A03": "blocked", "P07-P11": "not_started"},
                "expected a proposed W16 RTL completion without changing blockers")
        require(text(summary["generated_utc"]) and text(summary["notes"])
                and summary["loc_metrics"] == {}, "expected UTC date, text notes and separate tracker metrics")
        timestamp = datetime.strptime(summary["generated_utc"], "%Y-%m-%dT%H:%M:%SZ")
        require(timestamp.strftime("%Y-%m-%dT%H:%M:%SZ") == summary["generated_utc"], "invalid UTC timestamp")
        require(named(summary["reviewer"]) and summary["reviewer"].lower() not in {x.lower() for x in authors},
                "need a named reviewer independent of the implementers")
        gates = summary["gates"]
        require(set(gates) == EXPECTED and gates[REVIEW] == {"outcome": "pass"},
                "missing or unexpected ledger gate or review")
        for gate in sorted(MACHINE):
            entry = gates[gate]
            require(set(entry) == {"outcome", "record_sha256"} and entry["outcome"] == "pass",
                    f"missing measured evidence for {gate}")
            measured(reader, common, gate, plan["populations"][gate], entry["record_sha256"])

        review = record(reader, "review.json", review_sha256)
        bind(review, base, "gate tier independent decision reviewer unresolved_findings report_sha256 summary_sha256",
             "independent review")
        require(review["summary_sha256"] == summary_sha256, "reviewed summary differs from the selected summary")
        require(review["gate"] == REVIEW and review["tier"] == "pro" and review["independent"] is True and
                review["decision"] == "approved" and review["reviewer"] == summary["reviewer"] and
                type(review["unresolved_findings"]) is int and review["unresolved_findings"] == 0,
                "expected a completed independent pro review of this candidate")
        report = reader.read_bytes("review.md", 2 << 20)
        require(digest(report) == pin(review["report_sha256"]), "stale review report")
        body = report.decode("utf-8-sig").strip()
        marker = body.lower().removesuffix(".")
        require(text(body) and has_visible_text(body) and marker not in INVALID_NAMES | NO_REVIEW
                and not re.fullmatch(r"replace_with_[a-z0-9_]+", marker), "missing or placeholder review report")
        reader.recheck()
        require(candidate(root, revision) == (base, ledger, status), "candidate changed while checking evidence")
        return dict(base, ok=True, scope="W16 ledger packet integrity only", ledger_status=status,
                    plan_sha256=plan_sha256, summary_sha256=summary_sha256, review_sha256=review_sha256,
                    inventory=reader.inventory(), tests_executed=False, reviewer_authenticated=False,
                    publication_authorized=False, wave_status_changed=False)


class Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            raise argparse.ArgumentError(self, "must be supplied exactly once")
        setattr(namespace, self.dest, values)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--directory", type=Path, required=True, action=Once)
    parser.add_argument("--revision", required=True, action=Once)
    for name in ("plan", "summary", "review"):
        parser.add_argument(f"--{name}-sha256", required=True, action=Once)
    args = parser.parse_args()
    try:
        result = verify(legacy.REPO_ROOT, **vars(args))
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError) as error:
        result = dict(ok=False, error=str(error), publication_authorized=False)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
