# SPDX-License-Identifier: Apache-2.0
"""Require distinct paid native W revoke after P242 and preserve P242-only output."""
import argparse
import gzip
import json
from pathlib import Path
import re
import runpy


def need(condition, explanation):
    if not condition:
        raise RuntimeError(explanation)


def main(argv=None, *, retained=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--build-receipt", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--close-off-binary", type=Path)
    parser.add_argument("--close-off-build-receipt", type=Path)
    args = parser.parse_args(argv)
    exe, build_path = (p.resolve(strict=True) for p in (args.binary, args.build_receipt))
    need(bool(args.close_off_binary) == bool(args.close_off_build_receipt),
         "the independent disabled binary and same-source build receipt must be provided together")
    home = Path(__file__).parent
    helpers = runpy.run_path(str(home / "test_dxa_cold_kpair_sim.py"))
    writer = runpy.run_path(str(home / "test_dxa_cold_kpair_second_result_write.py"))
    verifier = runpy.run_path(str(home / "test_dxa_cold_kpair_second_result_verify.py"))
    sha, parse_events = helpers["h"], verifier["parse_events"]
    manifest = home / "product-rtl.json"
    entries = json.loads(manifest.read_text())
    role_names = [name for name, _ in entries]
    role_hashes = {name: digest for name, digest in entries}

    def build_receipt(path, program, enabled):
        data = json.loads(path.read_text())
        names = {"verilator-version", "product-translate", "compile-dxa_cold_kpair_client",
                 "compile-dxa_cold_kpair_sim_runner", "compile-dxa_cold_kpair_sim_main",
                 "compile-dxa_hbm_phy_media", "compile-product-rtl", "model-members", "runtime-members", "link"}
        commands = data["commands"]
        source_extra = verifier["second_source_role_extra"](data, manifest, sha)
        retire_extra = verifier["second_tmem_role_extra"](data, manifest, sha, source_extra=source_extra)
        host_extra = verifier["inert_second_host_role"](data, manifest, sha, retire_extra=retire_extra,
                                                       source_extra=source_extra)
        marker = "-GENABLE_SECOND_RESULT_WRITE_CLOSE=1'b1"
        host_marker = "-DAIGPU_DXA_SECOND_RESULT_WRITE_CLOSE=1"
        need(data.get("second_result_write_close", False) is enabled
             and all(data.get(key) is True for key in
                     ("second_result_write", "second_result_auth", "second_result_verify",
                      "second_stock_lease", "require_import_write_origin"))
             and data["result_egress"] is True and data["raw_profile"] == 3 and not data["second_slot"]
             and re.fullmatch(r"[a-f0-9]{40}", data["source_head"])
             and re.fullmatch(r"[a-f0-9]{40}", data["source_tree"])
             and data["elf_sha256"] == sha(program) and data["manifest_sha256"] == sha(manifest)
             and data["ordered_rtl"] == role_names and len(role_names) == len(set(role_names)) == 127 + host_extra + retire_extra + source_extra
             and len(data["actual_opens"]) == 133 + host_extra + retire_extra + source_extra and set(commands) == names
             and all(command["exit_code"] == 0 for command in commands.values())
             and (marker in commands["product-translate"]["argv"]) is enabled
             and all((host_marker in commands["compile-" + name]["argv"]) is enabled
                     for name in ("dxa_cold_kpair_sim_runner", "dxa_cold_kpair_sim_main")),
             "wrong exact product implementation or flags in native build receipt")
        for name, digest in role_hashes.items():
            observed = [got for role, got in data["actual_opens"].items() if role.endswith("/" + name)]
            need(observed == [digest], "source custody mismatch for actual RTL role " + name)
        with program.open("rb") as stream:
            need(stream.read(4) == b"\x7fELF", "mounted product must be a native ELF")
        return data

    build = build_receipt(build_path, exe, True)
    off_exe = off_path = None
    if args.close_off_binary:
        off_exe, off_path = (p.resolve(strict=True) for p in (args.close_off_binary, args.close_off_build_receipt))
        off = build_receipt(off_path, off_exe, False)
        need(all(off[key] == build[key] for key in ("source_head", "source_tree", "cpp_roles", "ordered_rtl")),
             "enable-off binary is not independent compilation of the exact same source")

    out = args.output.resolve()
    proof_io = runpy.run_path(str(Path(__file__).with_name("cold_pair_file_proof.py")))["FileProof"](out, retained)
    original = runpy.run_path(str(home / "test_dxa_cold_kpair_raw.py"))["cases_for"]("lz4")[0]
    changed = bytes(byte ^ ((69 * i + 157) & 255) for i, byte in enumerate(original))
    first_frame, second_frame = gzip.compress(original, mtime=0), gzip.compress(changed, mtime=0)
    crc_fail = bytearray(second_frame)
    crc_fail[-8] ^= 1
    first = writer["independent_i32"](gzip.decompress(first_frame))
    second = writer["independent_i32"](gzip.decompress(second_frame))
    need(len(first) == len(second) == 64 and first != second, "different independent original and second results")
    first_path = out / "first.input"
    proof_io.put(first_path, first_frame)
    cases = {}
    close_labels = {"SECOND_WRITE_CLOSE_INSTALL", "SECOND_WRITE_CLOSE_REVOKE", "SECOND_RESULT_WRITE_CLOSE"}

    def run_case(label, frame, flags, expected_exit, program=exe):
        src, log, output = (out / (label + suffix) for suffix in (".input", ".log", ".output"))
        proof_io.put(src, frame)
        argv = [str(program), "--binary-result", "--codec", "gzip", "--second-gzip-input",
                str(src), *flags, str(first_path)]
        result = proof_io.invoke(label, argv)
        need((result.returncode,result.stdout) == (expected_exit, first if expected_exit == 0 else b""),
             label + ": wrong outcome or leaked/changed an original-only binary response")
        events = parse_events(result.stderr)
        cases[label] = dict(elf_sha256=sha(program), input_sha256=sha(src), stdout_sha256=sha(output),
                            stderr_sha256=sha(log), exit_code=expected_exit, events=events, argv=argv)
        return events, result.stdout, result.stderr

    verify_flags = ["--second-result-verify", "--audit-second-write-pins", "--audit-second-verify-pins"]
    close_flags = ["--second-result-write-close", "--audit-second-write-pins", "--audit-second-verify-pins"]
    good_install = dict(paid="1", status="0", tag="181", enable="1", read="0", write="1", base="832", end="896")
    good_revoke = dict(paid="1", status="1", tag="136", enable="0", read="0", write="0", base="0", end="0")
    empty_cfg = {key: "0" for key in good_install}
    for label, frame, exit_code, controls in (
        ("fresh", second_frame, 0, []),
        ("read_media_error", second_frame, 2, ["--fail-second-result-read"]),
        ("write_media_error", second_frame, 2, ["--fail-second-result-write"]),
        ("stale_verify_tag", second_frame, 1, ["--second-verify-stale-tag-control"]),
        ("compute_abort", second_frame, 2, ["--second-compute-abort-control"]),
        ("retired_import_tag", second_frame, 1, ["--second-retired-tag-control"]),
        ("bad_crc", crc_fail, 2, []),
    ):
        predecessor, predecessor_stdout, predecessor_stderr = run_case("p242_" + label, frame, verify_flags + controls, exit_code)
        need(not (close_labels & predecessor.keys()), label + ": close disabled at runtime changed the P242 interface")
        if off_exe:
            _, stdout, stderr = run_case("disabled_" + label, frame, verify_flags + controls, exit_code, off_exe)
            need((stdout, stderr) == (predecessor_stdout, predecessor_stderr),
                 label + ": actual close-disabled binary changed P242 behavior/log/timing")
        actual, _, _ = run_case(label, frame, close_flags + controls, exit_code)
        install, revoke, report = (actual[key] for key in ("SECOND_WRITE_CLOSE_INSTALL", "SECOND_WRITE_CLOSE_REVOKE",
                                                          "SECOND_RESULT_WRITE_CLOSE"))
        without_close = {key: value for key, value in actual.items() if key not in close_labels}
        if label != "fresh":
            needs_install = label in {"read_media_error", "write_media_error", "stale_verify_tag"}
            need(install == (good_install if needs_install else empty_cfg) and revoke == empty_cfg
                 and report and all(v == "0" for v in report.values()) and without_close == predecessor,
                 label + ": a failed or blocked predecessor acquired WRITE close authority")
            continue

        original_report = predecessor["PAYLOAD"]
        verify = predecessor["SECOND_RESULT_VERIFY"]
        need(original_report["paid"] == "1" and actual["PAYLOAD"] == original_report
             and verify["verified_bytes"] == "64" and verify["status"] == "0" and verify["data"] == second.hex()
             and predecessor["SECOND_VERIFY_REVOKE"] ==
                 dict(paid="1",status="1",tag="117",enable="0",read="0",write="0",base="0",end="0"),
             "closed result must come from paid distinct P242 and must leave the first real host packet unchanged")
        identity = dict(epoch=verify["epoch"],prepare_id=verify["prepare_id"],desc=verify["desc"],install_tag="181",
                        write_tag=verify["write_tag"],read_tag=verify["read_tag"],close_tag="136",base="832",end="896")
        cost = dict(phy_reads="0",phy_writes="0",phy_paid="0",host_packets="0")
        need(install == good_install and revoke == good_revoke and 0 <= int(report["maintenance"])
             and report == dict(accepted="1",paid="1",held="11",status="0",cfg_paid="1",cfg_status="1",
                  fenced="1",closed="1",allocation_live="1",fault_retired="0",probe="0",timeout="0",
                  maintenance=report["maintenance"],**identity,**cost),
             "close paid anything other than the exact bound second WRITE disable")
        totals, prev = actual["SIM"], predecessor["SIM"]
        need(int(totals["cycles"]) > int(prev["cycles"]) and int(totals["cycles"]) < 20_000
             and int(totals["commands"]) == int(prev["commands"]) + 1
             and int(totals["host_paid"]) == int(prev["host_paid"]) + 1
             and {k:v for k,v in totals.items() if k not in {"cycles","commands","host_paid"}} ==
                 {k:v for k,v in prev.items() if k not in {"cycles","commands","host_paid"}}
             and {k:v for k,v in without_close.items() if k!="SIM"} ==
                 {k:v for k,v in predecessor.items() if k!="SIM"},
             "one close must not cause new data-plane work, another host packet, or other report changes")

    fault, _, _ = run_case("booked_protocol_fault", second_frame, close_flags + ["--second-write-close-probe-control"], 1)
    fresh = cases["fresh"]["events"]
    fault_report = fault["SECOND_RESULT_WRITE_CLOSE"]
    need(fault["SECOND_WRITE_CLOSE_INSTALL"] == fresh["SECOND_WRITE_CLOSE_INSTALL"]
         and fault["SECOND_WRITE_CLOSE_REVOKE"] == fresh["SECOND_WRITE_CLOSE_REVOKE"]
         and fault_report == dict(fresh["SECOND_RESULT_WRITE_CLOSE"],status="2",fault_retired="1",probe="1",
                                  maintenance=fault_report["maintenance"])
         and fault["SIM"]["outcome"] == "protocol_fault" and fault["SIM"]["undrained"] == "0"
         and fault["SIM"]["timed_out"] == "0" and fault["SIM"]["media_idle"] == "1"
         and all(fault["SIM"][key] == fresh["SIM"][key] for key in ("commands","host_paid","phy_reads","phy_writes","phy_paid"))
         and fault["PAYLOAD"] == fresh["PAYLOAD"] and fault["SECOND_RESULT_VERIFY"] == fresh["SECOND_RESULT_VERIFY"],
         "accepted close fault must retire the real owed disable once, not invent success or undrained traffic")

    rejections = {}

    def reject_new_flags(program, flags, name):
        argv = [str(program), "--binary-result", "--codec", "gzip", *flags, str(first_path)]
        proc = proof_io.invoke(name, argv, group="cli_rejections")
        rejections[name] = dict(argv=argv, exit_code=proc.returncode,
                                stdout_sha256=sha(out / (name + ".output")),
                                stderr_sha256=sha(out / (name + ".log")))
        need(proc.returncode == 1 and not proc.stdout and b"DXA_COLD_KPAIR_SIM " not in proc.stderr,
             "invalid/disabled close flags must be rejected before a simulator run")

    reject_new_flags(exe, ["--second-write-close-probe-control"], "probe_without_close")
    reject_new_flags(exe, ["--second-result-write-close"], "close_without_second_input")
    if off_exe:
        reject_new_flags(off_exe,["--second-gzip-input",str(out/"fresh.input"),"--second-result-write-close"],"binary_close_disabled")

    receipt = dict(source_head=build["source_head"],source_tree=build["source_tree"],elf_sha256=sha(exe),
                   first_input_sha256=sha(first_path),first_cpu_bytes=first.hex(),second_cpu_bytes=second.hex(),
                   build_receipt_sha256=sha(build_path),actual_close_off_compared=bool(off_exe),
                   cases=cases,cli_rejections=rejections)
    if off_exe:
        receipt.update(close_off_elf_sha256=sha(off_exe),close_off_build_receipt_sha256=sha(off_path))
    proof_io.receipt(json.dumps(receipt,indent=2,sort_keys=True)+"\n")
    if retained is not None:
        return proof_io.seen
    print("P243_SECOND_RESULT_WRITE_CLOSE_FILE_PASS actual_revoke=1 paid_diagnostic=1 data_delta=0 host_delta=0 "
          "negative_predecessors=6 compile_disabled=" + str(int(bool(off_exe))))


if __name__ == "__main__":
    main()
