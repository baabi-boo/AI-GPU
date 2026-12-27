# SPDX-License-Identifier: Apache-2.0
"""Verify a second guarded read against gzip, CPU I32 and paid native pins."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import runpy


PREFIX = "DXA_COLD_KPAIR_"


def need(condition, explanation):
    if not condition:
        raise RuntimeError(explanation)


def decode_clean_hbm_beat(codeword):
    """Decode an independent little-endian extended Hamming reference."""
    if len(codeword) != 72:
        raise ValueError("expected eight complete 72-bit codewords")
    data = bytearray()
    for pos in range(0, 72, 9):
        encoded = int.from_bytes(codeword[pos:pos + 9], "little")
        ones = [bit + 1 for bit in range(71) if (encoded >> bit) & 1]
        syndrome = 0
        for bit in ones:
            syndrome ^= bit
        if syndrome or encoded.bit_count() % 2:
            raise ValueError("raw PHY return is not a clean SECDED word")
        bits = [bit - 1 for bit in range(1, 72) if bit & (bit - 1)]
        decoded = sum(((encoded >> src) & 1) << dst for dst, src in enumerate(bits))
        data.extend(decoded.to_bytes(8, "little"))
    return bytes(data)


def parse_events(stderr):
    events = {}
    for row in stderr.decode("ascii").splitlines():
        label, *values = row.split()
        need(label.startswith(PREFIX) and label not in events, "unexpected or duplicate simulator event: " + label)
        fields = [value.split("=", 1) for value in values]
        need(fields and len(fields) == len(dict(fields)), "duplicate simulator field: " + label)
        events[label] = dict(fields)
    return {k[len(PREFIX):]: v for k, v in events.items()}


def no_event_fields(event, schema, exceptions=None):
    exceptions = exceptions or {}
    return event.keys() == schema.keys() and all(value == exceptions.get(key, "0") for key, value in event.items())




SECOND_SOURCE_ROLES = tuple("hw/rtl/dxa/v2/" + role + ".sv" for role in (
    "VX_dxa_v2_second_source_guard_namespace",
    "VX_dxa_v2_second_source_window_install_owner",
    "VX_dxa_v2_second_source_window_pair",
    "VX_dxa_v2_second_source_window_close_owner",
))
SECOND_SOURCE_TOP = "hw/rtl/dxa/v2/VX_dxa_v2_guarded_cold_kpair_tile.sv"
# Path-roster hashes (one LF-terminated relative path per role) pin all
# 133 order positions, independent of the content hashes in this source's
# manifest. Older profiles remain governed by their smaller exact rules.
SECOND_SOURCE_ORDER_SHA256 = "18069fc48c17dcc51c1492de76fe66b905925928f312508c0446a00f1d3ede28"
SECOND_SOURCE_IMPLICIT = (
    "hw/rtl/VX_scope.vh",
    "hw/rtl/VX_platform.vh",
    "hw/unittest/verilator.vlt.in",
)
SECOND_SOURCE_HOST_STAGES = {
    "compile-dxa_cold_kpair_client", "compile-dxa_cold_kpair_sim_runner",
    "compile-dxa_cold_kpair_sim_main", "compile-dxa_hbm_phy_media",
}
SECOND_SOURCE_BUILD_STAGES = SECOND_SOURCE_HOST_STAGES | {
    "verilator-version", "product-translate", "compile-product-rtl", "model-members",
    "runtime-members", "link",
}
SECOND_SOURCE_HEADER = "dxa_cold_kpair_second_source_evidence.h"


def second_source_role_extra(build, manifest, sha, *, enabled=False):
    """Match only the exact later product closure, not a count or suffix hint.

    No legacy command-line replay opts in. The P246 checker can request an
    enabled build explicitly while still proving its separate disabled peer.
    """
    g, d = "-GENABLE_SECOND_SOURCE_WINDOWS", "-DAIGPU_DXA_SECOND_SOURCE_WINDOWS"
    stages = build["commands"]
    need(type(enabled) is bool and build.get("second_source_windows", False) is enabled
         and ("second_source_windows" in build) is enabled
         and ("second_source_evidence_header" in build) is enabled,
         "wrong compiled second-source-window receipt, not a runtime feature switch")
    for stage, command in stages.items():
        argv = command["argv"]
        symbols = {g[2:], d[2:]}
        need(not any(arg.split("=", 1)[0] in symbols or
                     arg.startswith(tuple("+define+" + n for n in symbols)) for arg in argv),
             "nonliteral or detached compiled source-window switch: " + stage)
        switches = [arg for arg in argv if arg.split("=", 1)[0] in {g, d}]
        expected = [g + "=1'b1"] if enabled and stage == "product-translate" else (
            [d + "=1"] if enabled and stage in SECOND_SOURCE_HOST_STAGES else [])
        need(switches == expected, "wrong or duplicate compiled source-window switch: " + stage)
    roles = build["ordered_rtl"]
    roster = json.loads(manifest.read_text())
    names = [name for name, _ in roster]
    if not any(n in roles or n in names for n in SECOND_SOURCE_ROLES):
        need(not enabled and len(roles) != 133 and len(names) != 133,
             "missing second-source roles from the exact product closure")
        return 0
    need(set(stages) == SECOND_SOURCE_BUILD_STAGES and all(c["exit_code"] == 0 for c in stages.values())
         and len(roles) == len(set(roles)) == 133 and roles == names
         and tuple(roles[-5:]) == (*SECOND_SOURCE_ROLES, SECOND_SOURCE_TOP)
         and hashlib.sha256("".join(n + "\n" for n in roles).encode("ascii")).hexdigest() == SECOND_SOURCE_ORDER_SHA256
         and build["manifest_sha256"] == sha(manifest),
         "expected exact ordered 133-role second-source product manifest")
    source = manifest.resolve(strict=True).parents[3]
    opened = build["actual_opens"]
    expected_opens = {str(source / n): digest for n, digest in roster}
    for n in SECOND_SOURCE_IMPLICIT:
        p = source / n
        expected_opens[str(p)] = sha(p)
    argv = stages["product-translate"]["argv"]
    ver = Path(argv[0])
    need(ver.is_absolute() and ver.name == "verilator" and ver.resolve(strict=True) == ver
         and argv[-133:] == [str(source / n) for n in roles],
         "literal frontend inputs must be the canonical exact opened source roles")
    share = (ver.parent / "../share/verilator").resolve(strict=True)
    tools = (ver.with_name("verilator_bin"), share / "include/verilated_std.sv",
             share / "include/verilated_std_waiver.vlt")
    for p in tools:
        need(p.resolve(strict=True) == p, "noncanonical Verilator role in receipt")
        expected_opens[str(p)] = sha(p)
    need(len(opened) == len(expected_opens) == 139 and opened == expected_opens,
         "actual opens must equal the 133 role hashes plus exactly the six expected tool/source roles")
    if enabled:
        need(all(build.get(k) is True for k in ("second_result_verify", "second_result_write_close",
                                               "second_host_result", "second_tmem_lease_retire")),
             "second-source windows require the complete earlier mounted chain")
        header = manifest.with_name(SECOND_SOURCE_HEADER)
        need(build["second_source_evidence_header"] ==
             {"sim/common/dxa_cold_kpair/" + SECOND_SOURCE_HEADER: sha(header)},
             "unbound actual second-source evidence ABI")
    return len(SECOND_SOURCE_ROLES)

def second_tmem_role_extra(build, manifest, sha, *, enabled=False, source_extra=0):
    """A later retirement role is either absent or the exact ordered extension."""
    rtl = "hw/rtl/dxa/v2/"
    close = rtl + "VX_dxa_v2_second_guarded_result_write_close_owner.sv"
    host = rtl + "VX_dxa_v2_second_paid_host_result_owner.sv"
    retire = rtl + "VX_dxa_v2_second_paid_tmem_lease_retire_owner.sv"
    top = rtl + "VX_dxa_v2_guarded_cold_kpair_tile.sv"
    short_g = "-GENABLE_SECOND_TMEM_LEASE_RETIRE"
    short_d = "-DAIGPU_DXA_SECOND_TMEM_LEASE_RETIRE"
    host_compiles = {
        "compile-dxa_cold_kpair_client", "compile-dxa_cold_kpair_sim_runner",
        "compile-dxa_cold_kpair_sim_main", "compile-dxa_hbm_phy_media",
    }
    commands = build["commands"]
    need(build.get("second_tmem_lease_retire", False) is enabled
         and ("second_tmem_evidence_header" in build) is enabled
         and (not enabled or host_compiles <= commands.keys() and "product-translate" in commands),
         "wrong native retirement receipt/ABI scope")
    for stage, command in commands.items():
        switches = [arg for arg in command["argv"] if arg.split("=", 1)[0] in {short_g, short_d}]
        expected = []
        if enabled and stage == "product-translate":
            expected = [short_g + "=1'b1"]
        elif enabled and stage in host_compiles:
            expected = [short_d + "=1"]
        need(switches == expected, "wrong or duplicate native retirement feature switch for " + stage)
    roles = build["ordered_rtl"]
    if retire not in roles:
        need(not enabled, "missing enabled retirement source role")
        return 0
    roster = json.loads(manifest.read_text())
    tail = [close, host, retire, *(SECOND_SOURCE_ROLES if source_extra else ()), top]
    need(source_extra in (0, 4) and len(roles) == len(set(roles)) == 129 + source_extra
         and len(build["actual_opens"]) == 135 + source_extra
         and roles[-len(tail):] == tail and roles == [name for name, _ in roster]
         and build["manifest_sha256"] == sha(manifest),
         "retirement role must be the exact ordered product-manifest extension")
    need(all([got for opened, got in build["actual_opens"].items() if opened.endswith("/" + name)] == [want]
             for name, want in roster), "actual opened role bytes differ from the retirement product manifest")
    if enabled:
        h = manifest.with_name("dxa_cold_kpair_second_tmem_evidence.h")
        expected = {"sim/common/dxa_cold_kpair/" + h.name: sha(h)}
        need(build["second_tmem_evidence_header"] == expected, "unbound exact native retirement evidence header")
    return 1


def inert_second_host_role(build, manifest, sha, *, retire_extra=0, source_extra=0):
    rtl = "hw/rtl/dxa/v2/"
    host = rtl + "VX_dxa_v2_second_paid_host_result_owner.sv"
    close = rtl + "VX_dxa_v2_second_guarded_result_write_close_owner.sv"
    top = rtl + "VX_dxa_v2_guarded_cold_kpair_tile.sv"
    switches = {"-GENABLE_SECOND_HOST_RESULT", "-DAIGPU_DXA_SECOND_HOST_RESULT"}
    need(build.get("second_host_result", False) is False and "second_host_egress_headers" not in build
         and not any(arg.split("=", 1)[0] in switches for step in build["commands"].values() for arg in step["argv"]),
         "predecessor checker requires compiled-out second host output")
    roles = build["ordered_rtl"]
    if host not in roles:
        return 0
    roster = json.loads(manifest.read_text())
    tail = [close, host] + ([rtl + "VX_dxa_v2_second_paid_tmem_lease_retire_owner.sv"] if retire_extra else [])
    tail += [*(SECOND_SOURCE_ROLES if source_extra else ()), top]
    need(source_extra in (0, 4) and roles.count(host) == 1 and roles[-len(tail):] == tail
         and roles == [name for name, _ in roster] and build["manifest_sha256"] == sha(manifest),
         "optional inert host role must be the exact ordered product-manifest extension")
    need(all([got for opened, got in build["actual_opens"].items() if opened.endswith("/" + name)] == [want]
             for name, want in roster), "actual opened role bytes differ from the host-inert product manifest")
    return 1


def main(argv=None, *, retained=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--build-receipt", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--verify-off-binary", type=Path,
                        help="optional independent P241-mode binary for byte-exact disabled replay")
    args = parser.parse_args(argv)
    exe, build_path = map(lambda p: p.resolve(strict=True), (args.binary, args.build_receipt))
    home = Path(__file__).parent
    expected = runpy.run_path(str(home / "test_dxa_cold_kpair_second_result_write.py"))
    helpers = runpy.run_path(str(home / "test_dxa_cold_kpair_sim.py"))
    independent_i32, encode = expected["independent_i32"], expected["encode_hbm_beat"]
    sha = helpers["h"]
    build = json.loads(build_path.read_text())
    roles = build["ordered_rtl"]
    stages = {"verilator-version", "product-translate", "compile-dxa_cold_kpair_client",
              "compile-dxa_cold_kpair_sim_runner", "compile-dxa_cold_kpair_sim_main",
              "compile-dxa_hbm_phy_media", "compile-product-rtl", "model-members", "runtime-members", "link"}
    # A later optional write-close role remains inert in the P242 profile.
    close_roles = [role for role in roles if role.endswith("/VX_dxa_v2_second_guarded_result_write_close_owner.sv")]
    manifest = home / "product-rtl.json"
    source_extra = second_source_role_extra(build, manifest, sha)
    retire_extra = second_tmem_role_extra(build, manifest, sha, source_extra=source_extra)
    host_extra = inert_second_host_role(build, manifest, sha, retire_extra=retire_extra, source_extra=source_extra)
    close_switches = {"-GENABLE_SECOND_RESULT_WRITE_CLOSE", "-DAIGPU_DXA_SECOND_RESULT_WRITE_CLOSE"}
    need(not any(arg.split("=", 1)[0] in close_switches
                 for cmd in build["commands"].values() for arg in cmd["argv"]),
         "verification requires compiled-out result write close")
    need(len(close_roles) <= 1 and not build.get("second_result_write_close")
         and build.get("second_result_verify") is True and build.get("second_result_write") is True
         and build["elf_sha256"] == sha(exe) and len(roles) == len(set(roles)) == 126 + len(close_roles) + host_extra + retire_extra + source_extra
         and any(x.endswith("/VX_dxa_v2_second_verify_lane_handoff.sv") for x in roles)
         and any(x.endswith("/VX_dxa_v2_second_guarded_result_verify_owner.sv") for x in roles)
         and len(build["actual_opens"]) == 132 + len(close_roles) + host_extra + retire_extra + source_extra and len(build["source_head"]) == len(build["source_tree"]) == 40
         and set(build["commands"]) == stages and all(stage["exit_code"] == 0 for stage in build["commands"].values()),
         "build receipt does not bind this exact verification model and executable")
    with exe.open("rb") as stream:
        need(stream.read(4) == b"\x7fELF", "expected a native ELF from the mounted build")
    out = args.output.resolve()
    proof_io = runpy.run_path(str(Path(__file__).with_name("cold_pair_file_proof.py")))["FileProof"](out, retained)
    original = runpy.run_path(str(home / "test_dxa_cold_kpair_raw.py"))["cases_for"]("lz4")[0]
    changed_rows = bytes(byte ^ ((69 * i + 157) & 255) for i, byte in enumerate(original))
    original_frame = gzip.compress(original, mtime=0)
    next_frame = gzip.compress(changed_rows, mtime=0)
    bad_crc = bytearray(next_frame)
    bad_crc[-8] ^= 1
    operands = gzip.decompress(next_frame)
    first, second = independent_i32(gzip.decompress(original_frame)), independent_i32(operands)
    reference_codeword = encode(second)
    need(first != second and decode_clean_hbm_beat(reference_codeword) == second,
         "the independent CPU outputs and their raw witness must be discriminating")
    first_input = out / "first.input"
    proof_io.put(first_input, original_frame)
    cases = {}

    def run_case(label, frame, flags, expected_exit, program=exe):
        src, log, data = (out / (label + suffix) for suffix in (".input", ".log", ".output"))
        proof_io.put(src, frame)
        argv = [str(program), "--binary-result", "--codec", "gzip", "--second-gzip-input", str(src),
                *flags, str(first_input)]
        process = proof_io.invoke(label, argv)
        need((process.returncode, process.stdout) == (expected_exit, first if expected_exit == 0 else b""),
             label + ": expected only the original computed host packet, or no payload on failure")
        cases[label] = dict(exit_code=expected_exit, input_sha256=sha(src), status_sha256=sha(log),
                            stdout_sha256=sha(data), events=parse_events(process.stderr), argv=argv)
        return cases[label]["events"], process.stderr, process.stdout

    write_flags = ["--second-result-write", "--audit-second-write-pins"]
    verify_flags = ["--second-result-verify", "--audit-second-verify-pins", "--audit-second-write-pins"]
    prior, prior_stderr, prior_stdout = run_case("verify_disabled", next_frame, write_flags, 0)
    first_report = dict(paid="1", held="11", epoch="367038513", descriptor="114", dst="768",
                        export_tag="155", verify_tag="135")
    need(prior["PAYLOAD"] == first_report and prior["SECOND_RESULT_WRITE_PHY"]["paid_reads"] == "0"
         and prior["SECOND_RESULT_WRITE"]["second_commits"] == "1"
         and not any(key.startswith("SECOND_VERIFY_") or key == "SECOND_RESULT_VERIFY" for key in prior),
         "second guarded WRITE without verification must retain its old public behavior")
    if args.verify_off_binary:
        off = args.verify_off_binary.resolve(strict=True)
        _, stderr, stdout = run_case("separate_verify_off", next_frame, write_flags, 0, off)
        need((stderr, stdout) == (prior_stderr, prior_stdout),
             "independently built verify-off CLI output changed")

    for case, frame, exit_code, extra in (
        ("fresh", next_frame, 0, []),
        ("read_media_error", next_frame, 2, ["--fail-second-result-read"]),
        ("write_media_error", next_frame, 2, ["--fail-second-result-write"]),
        ("stale_verify_tag", next_frame, 1, ["--second-verify-stale-tag-control"]),
        ("abort", next_frame, 2, ["--second-compute-abort-control"]),
        ("retired_import_tag", next_frame, 1, ["--second-retired-tag-control"]),
        ("bad_crc", bad_crc, 2, []),
    ):
        events, _, _ = run_case(case, frame, [*verify_flags, *extra], exit_code)
        totals, write, write_phy, scope = (events[label] for label in
            ("SIM", "SECOND_RESULT_WRITE", "SECOND_RESULT_WRITE_PHY", "SECOND_RESULT_VERIFY"))
        install, revoke, pins = (events[label] for label in
            ("SECOND_VERIFY_INSTALL", "SECOND_VERIFY_REVOKE", "SECOND_VERIFY_PHY"))
        earlier_paid = case in ("fresh", "read_media_error", "write_media_error", "stale_verify_tag")
        write_committed = earlier_paid and case != "write_media_error"
        read_ran = case in ("fresh", "read_media_error")
        read_error = case == "read_media_error"
        prior_total = prior["SIM"]
        expected_reads = int(prior_total["phy_reads"]) + int(read_ran)
        expected_paid = int(prior_total["phy_paid"]) + int(read_ran) - int(not earlier_paid)
        # The known retired import is refused before the second-generation reads.
        if case == "retired_import_tag":
            expected_reads, expected_paid = 13, 20
            need((totals["commands"], totals["host_paid"], totals["undrained"]) == ("16", "9", "1"),
                 "retired import changed the earlier refusal boundary")
        need(events["PAYLOAD"] == first_report and totals["media_idle"] == totals["write_closed"] == "1"
             and totals["timed_out"] == "0" and 0 < int(totals["cycles"]) < 20_000
             and int(totals["phy_reads"]) == expected_reads
             and int(totals["phy_writes"]) == int(prior_total["phy_writes"]) - int(not write_committed)
             and int(totals["phy_paid"]) == expected_paid
             and totals["outcome"] == ("complete" if exit_code == 0 else "device_failure" if exit_code == 2 else "protocol_fault"),
             case + ": prior host delivery, modeled PHY footprint or typed outcome changed")
        if earlier_paid:
            row = events["SECOND_RESULT_READBACK"]
            need(events["SECOND_READBACK"]["rows"] == operands.hex() and row == prior["SECOND_RESULT_READBACK"]
                 and row["row"] == second.hex() and row["epoch"] != first_report["epoch"]
                 and events["SECOND_RESULT_AUTH"] == prior["SECOND_RESULT_AUTH"],
                 case + ": independent CPU row, paid stock LD and paid grant do not agree")
            want = dict(prior["SECOND_RESULT_WRITE"])
            if not write_committed:
                want.update(status="1", write_status="5", second_commits="0", second_errors="1")
            # This legacy diagnostic is the slot-wide paid error count.
            # The read-only error does not change the successful stock WRITE receipt.
            if read_error:
                want["second_errors"] = "1"
            need(write == want and write_phy["beat"] == "13" and write_phy["paid_writes"] == "1"
                 and write_phy["paid_reads"] == str(int(read_ran)) and write_phy["codeword"] == reference_codeword.hex()
                 and write_phy["injected_write_errors"] == str(int(not write_committed))
                 and totals["undrained"] == "0" and int(totals["commands"]) == int(prior_total["commands"]) + int(read_ran)
                 and int(totals["host_paid"]) == int(prior_total["host_paid"]) + int(read_ran),
                 case + ": wrong exact receipt, write codeword, local traffic or command/response count")
        else:
            need(no_event_fields(write, prior["SECOND_RESULT_WRITE"], {"primary_commits": "1"})
                 and no_event_fields(write_phy, prior["SECOND_RESULT_WRITE_PHY"], {"codeword": ""})
                 and no_event_fields(events["SECOND_RESULT_READBACK"], prior["SECOND_RESULT_READBACK"], {"row": ""})
                 and no_event_fields(events["SECOND_RESULT_AUTH"], prior["SECOND_RESULT_AUTH"]),
                 case + ": rejected or canceled input reached second destination work")
        if case == "abort":
            need(events["SECOND_WRITEBACK_CANCEL"] == dict(epoch=events["SECOND_READBACK"]["epoch"], desc="36",
                 status="2", held="11", abort_accepted="1", fault_canceled="0", native_commits="0")
                 and totals["undrained"] == "0" and totals["commands"] == "19" and totals["host_paid"] == "12",
                 "explicit cancellation no longer pays exactly once with no native compute")
        if not read_ran:
            good = cases["fresh"]["events"]
            need(no_event_fields(install, good["SECOND_VERIFY_INSTALL"]) and no_event_fields(revoke, good["SECOND_VERIFY_REVOKE"])
                 and no_event_fields(pins, good["SECOND_VERIFY_PHY"], {"committed_writes": str(int(write_committed)), "codeword": ""})
                 and no_event_fields(scope, good["SECOND_RESULT_VERIFY"], {"alias_denied": str(int(case == "stale_verify_tag")), "data": ""}),
                 case + ": a control incorrectly launched or certified the second READ")
            continue

        need(install == dict(paid="1",status="0",tag="21",enable="1",read="1",write="0",base="832",end="896")
             and revoke == dict(paid="1",status="1",tag="117",enable="0",read="0",write="0",base="0",end="0"),
             case + ": native configuration paid the wrong tag, permissions, geometry or status")
        need(scope == dict(accepted="1",paid="1",held="11",epoch=write["epoch"],prepare_id=write["prepare_id"],
             desc=write["desc"],write_tag=write["tag"],read_tag="85",dst="832",status=str(int(read_error)),
             cfg_install_paid="1",read_paid="1",cfg_revoke_paid="1",read_status="5" if read_error else "0",
             corrected="0",verified_bytes="0" if read_error else "64",timeout="0",alias_denied="0",fault_retired="0",
             data="" if read_error else second.hex()), case + ": invalid typed read terminal")
        need(pins == dict(issued="1", paid="1",beat="13",lane="1",bank="0",row="0",column="6",
             token=pins["token"],return_token=pins["token"],read_error=str(int(read_error)),accepted_reads="1",
             paid_reads="1",committed_writes="1",injected_read_errors=str(int(read_error)),
             codeword=(bytes(72) if read_error else reference_codeword).hex()) and 0 <= int(pins["token"]) < 64,
             case + ": exact accepted/read paid PHY command or encoded return disagrees")
        if not read_error:
            need(decode_clean_hbm_beat(bytes.fromhex(pins["codeword"])) == second,
                 "the 64 paid read bytes differ from the independent signed I32 calculation")

    normal, stderr, _ = run_case("normal", next_frame, ["--second-result-verify"], 0)
    need(normal["SECOND_RESULT_VERIFY"] == cases["fresh"]["events"]["SECOND_RESULT_VERIFY"]
         and normal["PAYLOAD"] == first_report and b"SECOND_VERIFY_PHY " not in stderr
         and b"SECOND_RESULT_WRITE_PHY " not in stderr and b"SECOND_VERIFY_INSTALL " not in stderr,
         "ordinary file verification leaked the optional raw PHY audit")
    proof_io.receipt(json.dumps(dict(source_head=build["source_head"], source_tree=build["source_tree"], elf_sha256=sha(exe),
        build_receipt_sha256=sha(build_path), first_input_sha256=sha(first_input),
        first_cpu_bytes=first.hex(), second_cpu_bytes=second.hex(), independent_second_codeword=reference_codeword.hex(),
        cases=cases), sort_keys=True, indent=2) + "\n")
    if retained is not None:
        return proof_io.seen
    print("P242_SECOND_RESULT_VERIFY_FILE_PASS paid_read=1 paid_media_error=1 no_second_host=1 scope_controls=5")


if __name__ == "__main__":
    main()
