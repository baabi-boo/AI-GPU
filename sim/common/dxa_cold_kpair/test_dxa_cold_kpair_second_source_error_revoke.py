#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Replay P247 and check error-only source revocation against native, held and paid evidence."""

import argparse
import json
from pathlib import Path
import runpy

HOME = Path(__file__).resolve().parent
ROOT = HOME.parents[2]
PRIOR = runpy.run_path(str(HOME / "test_dxa_cold_kpair_second_read_failure.py"))
PREV = PRIOR["PREV"]
need, sha, number, regular = (PRIOR[k] for k in ("need", "sha", "number", "regular"))
receipt, bounded, equal, digest = (PRIOR[k] for k in ("receipt", "bounded", "equal", "digest"))
events, wire_event, command = (PRIOR[k] for k in ("events", "wire_event", "command"))
SUPERVISOR = PRIOR["SUPERVISOR"]
FRAME, WINDOWS, REPORT, INJECT = (PRIOR[k] for k in ("FRAME", "WINDOWS", "REPORT", "INJECT"))
REVOKE = "--second-source-error-revoke"
OPTIONS = {
    "cfg0": "--second-source-error-deny-cfg0-control",
    "cfg1": "--second-source-error-deny-cfg1-control",
    "report": "--second-source-error-deny-report-control",
    "final_fault": "--second-source-error-final-fault-control",
    "held_fault": "--second-source-error-held-fault-control",
}
DIAGNOSTIC = PRIOR["TERMINAL"]
TERMINAL = "SECOND_SOURCE_ERROR_REVOKE"
CASE_COUNT = 50
INPUT_COUNT = 6


def bind(on, on_record, off, off_record):
    """Verify the predecessor's complete typed failure suite without relaunching a model."""
    ident = PREV["source_ident"](ROOT)
    proof_path = off.parent / "file-proof/receipt.json"
    proof = receipt(proof_path)
    ancestor = regular(Path(proof["cases"]["prior_off_ordinary_first_on"]["argv"][0]))
    checked = PRIOR["verify_saved"](off, ancestor)
    need(equal(checked, proof) and (proof["source_head"], proof["source_tree"]) == ident,
         "P247 payment proof does not identify this candidate")
    enabled = PRIOR["inspect_build"](on, on_record, ident, True, revoke=True)
    disabled = checked["on"]
    need(off_record == off.parent / "build-receipt.json" and sha(off_record) == disabled["build_sha256"]
         and enabled["elf_sha256"] != disabled["elf_sha256"]
         and all(enabled[k] == disabled[k] for k in ("configured_sha256", "tool_sha256", "profile")),
         "expected adjacent sibling builds with independent models and the same configuration and tools")
    return dict(source_head=ident[0], source_tree=ident[1], on=enabled, off=disabled,
                on_elf_sha256=enabled["elf_sha256"], off_elf_sha256=disabled["elf_sha256"],
                on_build_sha256=enabled["build_sha256"], off_build_sha256=disabled["build_sha256"],
                predecessor_file_proof_sha256=sha(proof_path), supervisor_sha256=sha(SUPERVISOR),
                host_roles_sha256=PRIOR["HOST_SHA256"], checker_sha256=sha(Path(__file__).resolve()))


def physical_events(rows, command_cycle, withheld):
    """Predict each slot's exact post-mux take and paid REVOKED response, including order."""
    need(len(rows) == 4 and [r[1] for r in rows] == [0, 1, 0, 1]
         and [r[3] for r in rows] == [161, 193, 161, 193]
         and all(r[2:] == (0, r[3], 0, 1, 1, 0, 576, 768, 0) for r in rows[:2])
         and all(r[2:] == (1, r[3], 0, 0, 0, 0, 0, 0, 1) for r in rows[2:]),
         "wrong paired source installation")
    tags = [row[3] ^ 0x3d for row in rows[:2]]
    take = command_cycle + 1
    extra = [(take, i, 0, tag, 0, 0, 0, 0, 0, 0, 0) for i, tag in enumerate(tags)]
    # Both stock heads stall twice. Normally slot one pays first and
    # slot zero remains held through that edge and two additional stalls.
    stalls = [128 if withheld == 1 else 2 if withheld == 2 else 5, 128 if withheld == 2 else 2]
    for lane in (1, 0):
        if not (withheld & (1 << lane)):
            extra.append((take + 1 + stalls[lane], lane, 1, tags[lane], 1, 0, 0, 0, 0, 0, 4))
    return extra, stalls


def terminal(before, after, variant):
    """Derive the entire result from the independently paid P247 trace, never the new status row."""
    need(variant in {"paid", *OPTIONS}, "unknown source revoke case")
    baseline = events(before)
    diag, total = baseline[DIAGNOSTIC], baseline["SIM"]
    source, cfg = baseline["SECOND_SOURCE"], baseline["SECOND_SOURCE_CFG"]
    cmd = number(total["cycles"]) + 1
    need(total["outcome"] == "device_failure" and number(total["commands"]) == 24
         and number(total["host_paid"]) == 17 and number(diag["paid_cycle"]) + 65 == cmd
         and all(number(diag[k]) == v for k, v in dict(
             paid=1, timeout=0, quiet_tail_samples=64, read_status=5, installed=3, revoked=0,
             cleanup_fault=0, ownership_known=1, write_grant_live=1, tmem_live=1, reset_required=1).items())
         and all(number(source[k]) == v for k, v in dict(
             raw_installed=3, raw_revoked=0, fault=0, close_cmd=0, close_paid=0, ack=0, closed=0).items()),
         "expected an intact paid P247 read error and complete pre-transfer tail")
    withheld = {"cfg0": 1, "cfg1": 2}.get(variant, 0)
    blocked = bool(withheld) or variant == "report"
    collateral = variant in {"final_fault", "held_fault"}
    rows = PREV["trace_rows"](cfg, 11)
    extra, stalls = physical_events(rows, cmd, withheld)
    cfg.update(count=len(rows) + len(extra), trace=cfg["trace"] + "," +
               ",".join(":".join(map(str, row)) for row in extra))
    source.update(raw_revoked=3 ^ withheld, fault=int(collateral))
    offer = 0 if withheld else extra[-1][0] + 1
    held = 0 if withheld else 128 if blocked else 11
    paid = 0 if blocked else offer + held
    tail = 0 if blocked else 64
    last = cmd + 1 + 128 if withheld else offer + held - 1 if blocked else paid + tail
    total.update(outcome="protocol_fault" if (blocked or collateral) else "device_failure",
                 cycles=last, commands=25, host_paid=17 + int(bool(paid)),
                 undrained=int(blocked), timed_out=int(blocked))
    fields = dict(epoch=number(diag["epoch"]), prepare_id=number(diag["prepare_id"]),
                  source_tag=number(diag["source_tag"]), install_tag=rows[0][3] | rows[1][3] << 8,
                  revoke_tag=extra[0][3] | extra[1][3] << 8, read_status=5, cmd_cycle=cmd, booked=3,
                  cfg_owed=withheld, known=3, revoked=3 ^ withheld, cleanup_fault=int(variant == "final_fault"),
                  protocol_fault=int(collateral), cfg_held0=stalls[0], cfg_held1=stalls[1], offer_cycle=offer,
                  held=held, paid_cycle=paid, paid=int(bool(paid)), timeout=int(blocked), quiet_tail_samples=tail)
    desired = before.splitlines(keepends=True)
    for role in ("SIM", "SECOND_SOURCE", "SECOND_SOURCE_CFG"):
        desired[list(baseline).index(role)] = wire_event(role, baseline[role])
    position = list(baseline).index(DIAGNOSTIC) + 1
    fault = {}
    if collateral:
        cycle = offer - 1 if variant == "final_fault" else offer + 1
        fault = dict(replay_cycle=cycle, replay_tag=number(baseline["SECOND_RESULT_READBACK"]["tag"]),
                     row_fault_cycle=cycle + 1, owner_fault_cycle=cycle + 2, late=1,
                     write_grant_live=0, write_revoked=0, tmem_live=1, reuse=0)
        desired.insert(position, wire_event(DIAGNOSTIC + "_FAULT", fault))
        position += 1
    desired.insert(position, wire_event(TERMINAL, fields))
    need(after == b"".join(desired), variant + ": source payment, diagnostic or inherited trace differs")
    return dict(terminal=fields, fault=fault, native=extra)


def challenge(before, after, variant, proof):
    """Mutate every typed field and each native lane in memory. No substitute model evidence."""
    records = events(after)
    rejected = []

    def expect(label, changed):
        need(changed != after, "ineffective trace perturbation")
        try:
            terminal(before, changed, variant)
        except ValueError as error:
            need(str(error) == variant + ": source payment, diagnostic or inherited trace differs",
                 label + ": fixture rejected for the wrong reason")
            rejected.append(label)
        else:
            raise ValueError("accepted contradictory " + label)

    for role in (TERMINAL, DIAGNOSTIC + "_FAULT"):
        if role not in records:
            continue
        fields = records[role]
        row = wire_event(role, fields)
        for key, value in fields.items():
            alternate = wire_event(role, {**fields, key: number(value) ^ 1})
            expect(role + "." + key, after.replace(row, alternate, 1))
        expect(role + ".missing", after.replace(row, b"", 1))
        expect(role + ".duplicate", after.replace(row, row + row, 1))
    for index, native in enumerate(proof["native"]):
        old = ":".join(map(str, native)).encode()
        altered = [*native]
        altered[3] ^= 0x80
        expect(f"native_tag_{index}", after.replace(old, ":".join(map(str, altered)).encode(), 1))
    return rejected


def exercise(run, name, on, off, paths, predecessor):
    """Require exact inactive replays of four already checked P247 invocations per input pair."""
    directory = off.parent / "file-proof"
    original = [str(directory / path.name) for path in paths]
    remap = dict(zip(original, map(str, paths)))
    base, commands = {}, {}
    for label, case, status in (
        ("success", "success", 0), ("legacy", "on_result_read_media_error", 2),
        ("paid", "paid", 2), ("denied", "denied", 1),
    ):
        prior = name + "_" + case
        row = predecessor["cases"][prior]
        argv = row["argv"]
        need(argv[0] == str(off) and row["exit_code"] == status and all(argv.count(p) == 1 for p in original),
             prior + ": wrong predecessor command or inputs")
        args = [remap.get(arg, arg) for arg in argv[1:]]
        expected = tuple(bounded(directory / (prior + suffix), 65536) for suffix in (".output", ".log"))
        need(all(digest(stream) == row[key] for stream, key in zip(expected, ("stdout_sha256", "stderr_sha256"))),
             prior + ": changed raw streams")
        for profile, exe in (("off", off), ("inactive", on)):
            result = run(f"{name}_{profile}_{label}", [str(exe), *args], status)
            need(result == expected, prior + ": inactive build changed stdout or trace")
        base[label] = expected
        commands[label] = [str(on), *args[:-1], REVOKE, args[-1]]
    PRIOR["terminal"](base["legacy"][1], base["paid"][1], False)
    PRIOR["terminal"](base["legacy"][1], base["denied"][1], True)
    success = run(name + "_success", commands["success"], 0)
    need(success == base["success"], name + ": active feature changed a healthy frame or status")
    evidence = {"healthy_frame_sha256": digest(success[0])}
    argv = commands["paid"]
    variants = ("paid", "cfg0", "cfg1", "report")
    if name == "prior":
        variants += ("final_fault", "held_fault")
    for variant in variants:
        selected = argv if variant == "paid" else [*argv[:-1], OPTIONS[variant], argv[-1]]
        output, observed = run(f"{name}_{variant}", selected, 2 if variant == "paid" else 1)
        need(not output, variant + ": failed pair emitted a frame")
        audit = terminal(base["paid"][1], observed, variant)
        audit["rejected"] = challenge(base["paid"][1], observed, variant, audit)
        evidence[variant] = audit
        if variant == "paid":
            compact = run(name + "_compact", [arg for arg in argv if arg not in PRIOR["AUDITS"]], 2)
            optional = ("SECOND_RESULT_WRITE_PHY", "SECOND_VERIFY_INSTALL", "SECOND_VERIFY_REVOKE",
                        "SECOND_VERIFY_PHY", "SECOND_HOST_DATA")
            omitted = tuple(PRIOR["PREFIX"] + role.encode() + b" " for role in optional)
            want = b"".join(row for row in observed.splitlines(keepends=True) if not row.startswith(omitted))
            need(compact == (b"", want), name + ": compact mode lost a non-optional diagnostic")
    return evidence


def refuse(run, on, off, first, second):
    usage = PREV["USAGE"]
    missing = b"source error revoke requires an enabled, uncontested second read failure report\n"
    pairing = b"second read failure reporting requires paired source windows and framed results\n"
    control = b"source error control requires source error revoke and an injected second read error\n"
    for label, exe, other, options, expected in (
        ("off_revoke", off, second, [WINDOWS, REPORT, INJECT, REVOKE], usage),
        ("off_probe", off, second, [WINDOWS, REPORT, INJECT, OPTIONS["final_fault"]], usage),
        ("needs_payment", on, second, [WINDOWS, INJECT, REVOKE], missing),
        ("needs_pair", on, None, [REPORT, REVOKE], pairing),
        ("needs_error", on, second, [WINDOWS, REPORT, REVOKE, OPTIONS["report"]], control),
        ("two_controls", on, second, [WINDOWS, REPORT, INJECT, REVOKE, OPTIONS["cfg0"], OPTIONS["cfg1"]], usage),
    ):
        got = run("invalid_" + label, command(exe, first, other, FRAME, options), 1)
        need(got == (b"", expected), label + ": wrong startup rejection")


def collect(on, off, out, bound, saved=None):
    directory = off.parent / "file-proof"
    predecessor_file = directory / "receipt.json"
    predecessor = receipt(predecessor_file)
    need(sha(predecessor_file) == bound["predecessor_file_proof_sha256"], "P247 proof changed")
    if saved is None:
        supervisor = runpy.run_path(str(SUPERVISOR))
        need(sha(SUPERVISOR) == bound["supervisor_sha256"], "changed supervisor")
    inputs, cases, evidence = {}, {}, {}

    def run(name, argv, status):
        need(name not in cases, "duplicate case name")
        if saved is None:
            try:
                return PRIOR["run_case"](supervisor, cases, out, name, argv, status)
            except Exception as exc:
                failure = dict(argv=argv, reason=str(exc), completed=cases)
                (out / "failure.json").write_text(json.dumps(failure, indent=2) + "\n")
                raise
        elapsed = saved["cases"][name]["elapsed_ns"]
        need(PRIOR["within_limit"](elapsed, PRIOR["CASE_LIMIT"]), "invalid retained case duration")
        stdout = bounded(out / (name + ".output"), 65536)
        stderr = bounded(out / (name + ".log"), 65536)
        cases[name] = dict(argv=argv, exit_code=status, elapsed_ns=elapsed,
                           stdout_sha256=digest(stdout), stderr_sha256=digest(stderr))
        need(equal(cases[name], saved["cases"][name]) and (not status or not stdout),
             name + ": retained command, status or raw streams changed")
        return stdout, stderr

    for name in ("prior", "fresh", "compressed"):
        paths = []
        for slot in ("first", "second"):
            path = out / f"{name}_{slot}.input"
            data = bounded(directory / path.name, 161)
            need(digest(data) == predecessor["inputs"][path.name], "changed P247 fixture")
            if saved is None:
                with path.open("xb") as stream:
                    stream.write(data)
            else:
                need(bounded(path, 161) == data, "changed retained fixture")
            inputs[path.name] = digest(data)
            paths.append(path)
        evidence[name] = exercise(run, name, on, off, paths, predecessor)
    refuse(run, on, off, *paths)
    need(len(cases) == CASE_COUNT and len(inputs) == len(set(inputs.values())) == INPUT_COUNT,
         "incomplete invocations or duplicated input")
    need(all(sha(out / k) == value for k, value in inputs.items()), "fixture changed during replay")
    need(all(sha(out / (case + ext)) == row[key] for case, row in cases.items()
             for ext, key in ((".output", "stdout_sha256"), (".log", "stderr_sha256"))), "changed raw stream")
    names = set(inputs) | {case + ext for case in cases for ext in (".output", ".log")}
    if saved is not None:
        names.add("receipt.json")
    need({p.name for p in out.iterdir()} == names, "unexpected proof files")
    return dict(**bound, seed=predecessor["seed"], inputs=inputs, cases=cases, evidence=evidence)


def verify_saved(on, off):
    out = on.parent / "file-proof"
    bound = bind(on, on.parent / "build-receipt.json", off, off.parent / "build-receipt.json")
    saved = receipt(out / "receipt.json")
    checked = collect(on, off, out, bound, saved)
    need(equal(checked, saved), "changed retained proof or command inventory")
    return checked


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for arg in ("binary", "build-receipt", "revoke-off-binary", "revoke-off-build-receipt", "output"):
        parser.add_argument("--" + arg, type=Path, required=True)
    parser.add_argument("--verify-only", action="store_true", help="audit retained results without launches")
    args = parser.parse_args()
    on, on_record, off, off_record, out = (p.absolute() for p in (
        args.binary, args.build_receipt, args.revoke_off_binary, args.revoke_off_build_receipt, args.output))
    need(out == on.parent / "file-proof" and not out.is_relative_to(ROOT)
         and on_record == on.parent / "build-receipt.json" and off_record == off.parent / "build-receipt.json",
         "expected adjacent build receipts and file-proof")
    if args.verify_only:
        proof = verify_saved(on, off)
        print(f"P248_SECOND_SOURCE_ERROR_REVOKE_RETAINED_PASS cases={len(proof['cases'])} invocations=0")
        return
    bound = bind(on, on_record, off, off_record)
    out.mkdir()
    proof = collect(on, off, out, bound)
    need(equal(bound, bind(on, on_record, off, off_record)), "source, build or P247 proof changed")
    with (out / "receipt.json").open("x") as stream:
        stream.write(json.dumps(proof, sort_keys=True, indent=2) + "\n")
    print(f"P248_SECOND_SOURCE_ERROR_REVOKE_FILE_PASS invocations={len(proof['cases'])} held=11 paid=1 tail=64 denied=128")


if __name__ == "__main__":
    main()
