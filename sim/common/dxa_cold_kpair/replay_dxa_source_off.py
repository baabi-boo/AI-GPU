#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compare 17 real SOURCE-OFF models with the published cold-pair evidence."""

import argparse
import fcntl
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys


HERE = Path(__file__).resolve().parent
REPLAY = runpy.run_path(str(HERE / "replay_dxa_cold_pair.py"))
ROOT = REPLAY["ROOT"]
REFERENCE = REPLAY["REFERENCE"]
EARLY, PAID = REFERENCE["EARLY"], REFERENCE["PAID"]
require, sha, load = (REPLAY[name] for name in ("require", "sha", "load"))
encode, digest, save = (REPLAY[name] for name in ("encode", "digest", "save"))
ELF, BUILD = REPLAY["ELF"], REPLAY["BUILD"]


FILE_PASS = {
    219: "P219_STOCK_COLD_CLIENT_FILE_PASS cases=2 valid_verify_bytes=64 crc_downstream_commands=0",
    224: "P224_SELECTABLE_CODEC_FILE_PASS success_profiles=3 rejected_blocks=3 invalid_cli=4",
    227: "P227_PAID_COLD_LEASE_CLOSE_FILE_PASS successful_receipts=3 rejected_inputs=3",
    228: "P228_PAID_COLD_SOURCE_CLOSE_FILE_PASS successful_receipts=3 rejected_inputs=3",
    230: "P230_PAID_SOURCE_BOOT_REARM_FILE_PASS successful_images=3 rejected_inputs=3",
    231: "P231_SECOND_STOCK_LEASE_FILE_PASS successful_leases=3 rejected_inputs=3",
    235: "P235_SECOND_IMPORT_FILE_PASS fresh=1 retired_tag_rejected=1 crc_failed=1",
    236: "P236_SECOND_READBACK_FILE_PASS rows=2 bytes=128 rejected_imports=2",
    237: "P237_SECOND_COMPUTE_FILE_PASS math_words=16 abort_paid=1 rejected_imports=2",
    238: "P238_SECOND_WRITEBACK_FILE_PASS full_banks=8 abort_paid=1 rejected_imports=2",
    239: "P239_SECOND_RESULT_READBACK_FILE_PASS bytes=64 abort_paid=1 rejected_imports=2",
    240: "P240_SECOND_RESULT_AUTH_FILE_PASS stock_cfg=1 second_writes=0 abort_paid=1 rejected_imports=2",
    241: "P241_SECOND_RESULT_WRITE_FILE_PASS committed=1 media_error_paid=1 protocol_drains=2 "
         "codeword_bits=576 abort_paid=1 rejected_imports=2",
}


def matched_cases(actual, expected):
    require(set(actual) == set(expected), "case population differs from the named predecessor")
    for key, row in expected.items():
        require(encode(actual[key]) == encode(row), f"typed case differs from the named predecessor: {key}")



def paid_comparisons(state, references):
    """Call only after verifying all five stages and the external state pin."""
    matches = {}
    for i, profile in enumerate(PAID):
        stage = REPLAY["STAGES"][i]
        require(stage.number == profile.number, "unexpected predecessor order")
        build = state["attempts"][state["accepted"][i]]["result"]
        run = Path(build["run"])
        proof = load(run / REPLAY["PROOF"])
        record = references[profile.key]
        require(len(proof["cases"]) == build["cases"] == record["count"]
                and build["raw_files"] == len(record["raw"]), "incomplete paid proof")
        if profile.number == 242:
            # The replay checked the complete argv at this exact path.
            # Relocate the archived example's run directory and nothing else.
            for name, prior in record["cases"].items():
                old_root = Path(prior["argv"][0]).parent
                expected = [str(run / Path(arg).relative_to(old_root)) if Path(arg).is_absolute() else arg
                            for arg in prior["argv"]]
                matched_cases({name: proof["cases"][name]}, {name: prior | {"argv": expected}})
        matches[profile.key] = {key: build[key] for key in
                                ("run", "elf_sha256", "build_sha256", "proof_sha256", "cases", "raw_files",
                                 "commands", "actual_opens")}
    return matches


def stage_for(profile):
    return REPLAY["Stage"](profile.number, "wave16-dxa-" + profile.target, "", None, None)


def inspect(folder, profile, source, reference):
    stage = stage_for(profile)
    run = REPLAY["unique_run"](folder, stage)
    log = REPLAY["regular"](folder / "make.log").read_text()
    labels = re.findall(rf"^{stage.name} .+ simulator: (.+)$", log, re.M)
    markers = [line for line in log.splitlines() if "_FILE_PASS" in line]
    require(labels == [str(run / ELF)] and markers == [FILE_PASS[profile.number]],
            "missing, changed or duplicate historical checker completion")
    if profile.number in (227, 228):
        path, expected = {
            227: ("close-budget.log", "P227_LEASE_CLOSE_BUDGET_PASS cycles=968 original_paid=1 close_paid=0 timeout=1"),
            228: ("source-budget.log", "P228_SOURCE_RETIRE_BUDGET_PASS cycles=987 lease_paid=1 source_paid=0 timeout=1"),
        }[profile.number]
        require(log.splitlines().count(expected) == 1 and REPLAY["regular"](run / path).read_text() == expected + "\n",
                "missing independent budget control")
    build = REPLAY["check_build"](run, stage, source)
    files = run / ("selectable-proof" if profile.number == 224 else "file-proof")
    REFERENCE["check_raw"](files, reference["raw"])
    proof = load(files / "receipt.json")
    matched_cases(proof["cases"], reference["cases"])
    expected = reference["extra"] | dict(elf_sha256=build["elf_sha256"], cases=reference["cases"])
    require(encode(proof) == encode(expected), f"wrong file proof for {profile.key}")
    return dict(run=str(run), elf_sha256=build["elf_sha256"], build_sha256=sha(run / BUILD),
                proof_sha256=sha(files / "receipt.json"), cases=len(proof["cases"]), raw_files=len(reference["raw"]),
                commands=len(build["commands"]), actual_opens=len(build["actual_opens"]),
                inventory=REPLAY["tree"](folder))


def off_plan(references):
    stages = tuple(stage_for(profile) for profile in EARLY)
    by_number = {profile.number: profile for profile in EARLY}

    def audit(folder, stage, source, previous):
        # Each earlier target builds its own ELF. There is no OFF binary
        # argument until P243. The journal still checks all earlier attempts.
        profile = by_number[stage.number]
        return inspect(folder, profile, source, references[profile.key])

    return REPLAY["ReplayPlan"]("dxa-source-off-v1", stages, audit)


def verify_paid(root, source, state_pin, references):
    require(sha(root / "state.json") == state_pin, "wrong paid replay state pin")
    chain = REPLAY["state_for"](root, source, True)
    require(len(chain["accepted"]) >= 5, "first replay the paid chain through P246")
    REPLAY["prefix"](root, chain, 5)
    require(sha(root / "state.json") == state_pin, "paid state changed during verification")
    return paid_comparisons(chain, references)


def comparison(paid, state, references):
    results = dict(paid)
    require(len(state["accepted"]) == len(EARLY), "missing earlier models")
    for p, index in zip(EARLY, state["accepted"], strict=True):
        results[p.key] = state["attempts"][index]["result"]
    require(set(results) == set(references)
            and len({r["elf_sha256"] for r in results.values()}) == len(results) == 17,
            "incomplete or aliased set of OFF models")
    for key, row in results.items():
        ref = references[key]
        require(row["actual_opens"] == 139 and row["commands"] == 10
                and row["cases"] == ref["count"] and row["raw_files"] == len(ref["raw"]),
                f"unexpected coverage: {key}")
    return dict(schema="dxa-source-off-comparison-v1", source=state["source"], profiles=results,
                historical_reference_sha256=digest(encode(references)), raw_files=374,
                typed_cases=129, published_typed_rows_compared=70,
                scope="17 freshly built or reverified SOURCE-OFF profiles. P246 ON is separate.")


def run(config, args, lock):
    source = REPLAY["identity"](config, args.verilator, args.profile)
    references = REFERENCE["references"]()
    plan = off_plan(references)
    chain = REPLAY["replay_root"](config, args.directory, True)
    require(args.off_directory and Path(args.off_directory) != chain, "use a separate OFF directory")
    paid = verify_paid(chain, source, args.state_sha256, references)
    root = REPLAY["replay_root"](config, args.off_directory,
                                 args.verify_only or bool(args.rebuild_from or args.off_state_sha256))
    if args.off_state_sha256:
        require(sha(root / "state.json") == args.off_state_sha256, "wrong OFF replay state pin")
    state = REPLAY["replay"](root, source, plan.stages[-1].name, args.rebuild_from,
                             args.verify_only, lock, plan=plan)
    if not args.verify_only:
        require(verify_paid(chain, source, args.state_sha256, references) == paid,
                "paid comparisons changed while building")
    require(REPLAY["identity"](config, args.verilator, args.profile) == source,
            "source, configuration or tools changed during comparison")
    receipt = comparison(paid, state, references)
    require(encode(load(root / "state.json")) == encode(state), "changed OFF state")
    pin = sha(root / "state.json")
    receipt.update(paid_state_sha256=args.state_sha256, off_state_sha256=pin)
    path = root / ("comparison-" + digest(encode(receipt)) + ".json")
    if path.exists() or args.verify_only:
        require(encode(load(path)) == encode(receipt), "comparison differs from retained receipt")
    else:
        save(path, receipt)
    print(f"DXA_SOURCE_OFF_VERIFIED profiles=17 cases=129 raw=374 published_typed=70 "
          f"receipt={path} receipt_sha256={sha(path)} off_state_sha256={pin}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verilator", type=Path, required=True)
    parser.add_argument("--profile", choices=REPLAY["BUILDER"]["COMPILE_LIMIT"], required=True)
    parser.add_argument("--directory", required=True, help="paid replay directory through P246 or later")
    parser.add_argument("--state-sha256", required=True, help="independent pin of the paid replay state")
    parser.add_argument("--off-directory", required=True)
    parser.add_argument("--off-state-sha256", help="check a previously retained OFF state pin")
    parser.add_argument("--rebuild-from", choices=[f"P{p.number}" for p in EARLY])
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    config = Path.cwd()
    require(all(p.is_absolute() and REPLAY["SAFE"].fullmatch(str(p)) for p in (config, ROOT, args.verilator))
            and not config.is_relative_to(ROOT), "use simple absolute out-of-tree paths")
    require(re.fullmatch("[0-9a-f]{64}", args.state_sha256), "a paid state SHA-256 is required")
    require(not args.verify_only or args.off_state_sha256, "verification requires the retained OFF state pin")
    lock = os.open(config, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run(config, args, lock)
    finally:
        os.close(lock)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, IndexError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(f"DXA SOURCE-OFF replay rejected: {error}")
