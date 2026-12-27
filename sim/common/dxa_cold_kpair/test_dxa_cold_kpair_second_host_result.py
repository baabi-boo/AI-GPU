# SPDX-License-Identifier: Apache-2.0
"""Exact named P244 pin receipts, CPU oracle, envelope, and compiled-off replay."""
import argparse
import gzip
import json
from pathlib import Path
import runpy
import struct

PREFIX = b"DXA_COLD_KPAIR_"
FRAME_HEADER = struct.Struct("<8sHHI")
RECORD_HEADER = struct.Struct("<6BHIIQHH")


def need(condition, explanation):
    if not condition:
        raise RuntimeError(explanation)


def decode_frame(data):
    """Require canonical two-record framing, sizes, order and reserved zeros."""
    need(len(data) == 200, "not an exact 200-byte framed result")
    need(FRAME_HEADER.unpack_from(data) == (b"DXARSLT1", 1, 2, 92), "bad host envelope header")
    records = []
    for wanted_slot, offset in ((1, 16), (2, 108)):
        slot, desc, install, write, read, close, flags, epoch, prepare, dst, size, reserved = RECORD_HEADER.unpack_from(data, offset)
        need(slot == wanted_slot and not flags and not reserved and size == 64,
             "wrong host record order, format or payload size")
        records.append(dict(slot=slot, desc=desc, install=install, write=write, read=read, close=close, epoch=epoch,
                            prepare=prepare, dst=dst, data=data[offset+RECORD_HEADER.size:offset+92].hex()))
    return records


def get_sources(home):
    build_tools = runpy.run_path(str(home / "test_dxa_cold_kpair_sim.py"))
    oracle = runpy.run_path(str(home / "test_dxa_cold_kpair_second_result_write.py"))
    read = runpy.run_path(str(home / "test_dxa_cold_kpair_second_result_verify.py"))
    raw = runpy.run_path(str(home / "test_dxa_cold_kpair_raw.py"))
    return build_tools["h"], oracle["independent_i32"], oracle["encode_hbm_beat"], read["decode_clean_hbm_beat"], read["parse_events"], raw["cases_for"]


def verify_build(exe, path, on, sha, home, second_tmem=False, *, second_source=False):
    with exe.open("rb") as stream:
        need(stream.read(4) == b"\x7fELF", "expected native ELF")
    meta = json.loads(path.read_text())
    need((not second_tmem or on) and (not second_source or second_tmem),
         "source windows require native retirement; retirement requires native host-result support")
    roles = meta["ordered_rtl"]
    manifest = home / "product-rtl.json"
    guards = runpy.run_path(str(home / "test_dxa_cold_kpair_second_result_verify.py"))
    source_extra = guards["second_source_role_extra"](meta, manifest, sha, enabled=second_source)
    retire_extra = guards["second_tmem_role_extra"](meta, manifest, sha, enabled=second_tmem,
                                                   source_extra=source_extra)
    if not on:
        guards["inert_second_host_role"](meta, manifest, sha, retire_extra=retire_extra, source_extra=source_extra)
    names = {"verilator-version", "product-translate", "compile-dxa_cold_kpair_client",
             "compile-dxa_cold_kpair_sim_runner", "compile-dxa_cold_kpair_sim_main",
             "compile-dxa_hbm_phy_media", "compile-product-rtl", "model-members", "runtime-members", "link"}
    need(meta.get("second_host_result", False) is on and meta.get("second_result_write_close") is True
         and meta.get("second_result_verify") is True and meta["elf_sha256"] == sha(exe)
         and meta["manifest_sha256"] == sha(home / "product-rtl.json")
         and len(roles) == len(set(roles)) == 128 + retire_extra + source_extra and len(meta["actual_opens"]) == 134 + retire_extra + source_extra
         and any(role.endswith("/VX_dxa_v2_second_paid_host_result_owner.sv") for role in roles)
         and set(meta["commands"]) == names and all(x["exit_code"] == 0 for x in meta["commands"].values())
         and len(meta["source_head"]) == len(meta["source_tree"]) == 40, "wrong source, receipt or complete build closure")
    g, d = "-GENABLE_SECOND_HOST_RESULT", "-DAIGPU_DXA_SECOND_HOST_RESULT"
    compiler_stages = {
        "compile-dxa_cold_kpair_client", "compile-dxa_cold_kpair_sim_runner",
        "compile-dxa_cold_kpair_sim_main", "compile-dxa_hbm_phy_media",
    }
    for stage, entry in meta["commands"].items():
        switches = [arg for arg in entry["argv"] if arg.split("=", 1)[0] in {g, d}]
        expected = [g + "=1'b1"] if on and stage == "product-translate" else (
            [d + "=1"] if on and stage in compiler_stages else [])
        need(switches == expected, "compiled host-result flag disagrees with build receipt: " + stage)
    if on:
        expected_headers = {str(Path("sim/common/dxa_cold_kpair") / name): sha(home / name) for name in
                            ("dxa_cold_kpair_second_host_frame.h", "dxa_cold_kpair_sim_runner.h")}
        need(meta["second_host_egress_headers"] == expected_headers, "unbound second-host packet ABI")
    return meta


def main(argv=None, *, retained=None):
    p = argparse.ArgumentParser(description=__doc__)
    for role in ("binary", "build-receipt", "host-off-binary", "host-off-build-receipt", "output"):
        p.add_argument("--" + role, type=Path, required=True)
    args = p.parse_args(argv)
    home = Path(__file__).resolve().parent
    sha, i32, encode, decode, parse, raw_cases = get_sources(home)
    on, on_receipt, off, off_receipt = (x.resolve(strict=True) for x in (
        args.binary, args.build_receipt, args.host_off_binary, args.host_off_build_receipt))
    active, disabled = verify_build(on, on_receipt, True, sha, home), verify_build(off, off_receipt, False, sha, home)
    need(on != off and sha(on) != sha(off) and
         all(active[k] == disabled[k] for k in ("source_head", "source_tree", "manifest_sha256", "ordered_rtl", "cpp_roles")),
         "an exact independently compiled feature-off sibling is required")
    out = args.output.resolve()
    proof_io = runpy.run_path(str(Path(__file__).with_name("cold_pair_file_proof.py")))["FileProof"](out, retained)
    first_input = out / "first.input"
    second_input = out / "second.input"
    bad_input = out / "bad-crc.input"
    first_operand = raw_cases("lz4")[0]
    second_operand = bytes(byte ^ ((69*i+157) & 255) for i, byte in enumerate(first_operand))
    proof_io.put(first_input, gzip.compress(first_operand, mtime=0))
    proof_io.put(second_input, gzip.compress(second_operand, mtime=0))
    bad = bytearray(second_input.read_bytes())
    bad[-8] ^= 1
    proof_io.put(bad_input, bad)
    first_cpu, second_cpu = (i32(gzip.decompress(path.read_bytes())) for path in (first_input, second_input))
    need(first_cpu != second_cpu and decode(encode(second_cpu)) == second_cpu, "fixture doesn't distinguish both independent results")
    cases = {}

    def run(name, bin_path, mode, opts, status, payload=None, source=None, diagnostics=True):
        argv = [str(bin_path), *mode, "--codec", "gzip"]
        if source:
            argv.extend(("--second-gzip-input", str(source)))
        argv.extend((*opts, str(first_input)))
        trial = proof_io.invoke(name, argv, code_field="code")
        log, output = out / (name + ".log"), out / (name + ".output")
        need(trial.returncode == status and (payload is None or trial.stdout == payload),
             name + ": wrong process outcome or binary stdout")
        cases[name] = dict(argv=argv, code=trial.returncode, stdout_sha256=sha(output), stderr_sha256=sha(log),
                           frames_sha256=[sha(first_input)] + ([sha(source)] if source else []))
        return trial, (parse(trial.stdout if not mode else trial.stderr) if diagnostics else {})

    old_flags = ["--second-result-write-close", "--audit-second-verify-pins", "--audit-second-write-pins"]
    for name, mode, opts, source in (
        ("ordinary", [], [], None),
        ("first_only", ["--binary-result"], [], None),
        ("prior_close", ["--binary-result"], old_flags, second_input),
    ):
        legacy_payload = first_cpu if mode else None
        a, events = run(name + "_on", on, mode, opts, 0, legacy_payload, source)
        b, _ = run(name + "_off", off, mode, opts, 0, legacy_payload, source)
        need((a.stdout, a.stderr) == (b.stdout, b.stderr) and "SECOND_HOST" not in events,
             name + ": previously released CLI/packet bytes changed")
        if name == "prior_close":
            baseline = events

    legacy = dict(paid="1", held="11", epoch="367038513", descriptor="114", dst="768", export_tag="155", verify_tag="135")
    need(baseline["PAYLOAD"] == legacy, "prior compiled-off original host identity")
    source_total = baseline["SIM"]

    flags = ["--second-result-host", "--audit-second-host-pins", "--audit-second-verify-pins", "--audit-second-write-pins"]
    for name, extra, mode, source, status in (
        ("framed", [], ["--framed-results"], second_input, 0),
        ("raw_first", [], ["--binary-result"], second_input, 0),
        ("ordinary_host", [], [], second_input, 0),
        ("late_held_fault", ["--second-host-held-fault-control"], ["--framed-results"], second_input, 1),
        ("stale_host_tag", ["--second-host-stale-tag-control"], ["--framed-results"], second_input, 1),
        ("paid_write_close_fault", ["--second-write-close-probe-control"], ["--framed-results"], second_input, 1),
        ("stale_verify_tag", ["--second-verify-stale-tag-control"], ["--framed-results"], second_input, 1),
        ("failed_read", ["--fail-second-result-read"], ["--framed-results"], second_input, 2),
        ("failed_write", ["--fail-second-result-write"], ["--framed-results"], second_input, 2),
        ("canceled", ["--second-compute-abort-control"], ["--framed-results"], second_input, 2),
        ("retired_import", ["--second-retired-tag-control"], ["--framed-results"], second_input, 1),
        ("bad_crc", [], ["--framed-results"], bad_input, 2),
    ):
        # The ordinary selected endpoint logs a typed event, not a binary
        # write. Omit its raw-host debug flag to prove the audit stays optional.
        used_flags = [flag for flag in flags if mode or flag != "--audit-second-host-pins"]
        trial, events = run(name, on, mode, [*used_flags, *extra], status,
                            first_cpu if name=="raw_first" else b"" if status else None, source)
        if not mode:
            need(trial.stdout.startswith(PREFIX) and "SECOND_HOST_DATA" not in events,
                 "selected ordinary host mode did not retain stdout diagnostics")
        else:
            need(events["PAYLOAD"] == legacy, name + ": first paid result identity changed")
        totals, host, close, verify, phy = (events[key] for key in (
            "SIM", "SECOND_HOST", "SECOND_RESULT_WRITE_CLOSE", "SECOND_RESULT_VERIFY", "SECOND_VERIFY_PHY"))
        cases[name].update(host=host, total=totals, write_close=close)
        clean_egress=name in ("framed", "raw_first", "ordinary_host")
        late=name=="late_held_fault"
        stale=name=="stale_host_tag"
        if clean_egress or late or stale:
            row = events["SECOND_RESULT_READBACK"]
            read_revoke, write_revoke = events["SECOND_VERIFY_REVOKE"], events["SECOND_WRITE_CLOSE_REVOKE"]
            need(verify == baseline["SECOND_RESULT_VERIFY"] and close == baseline["SECOND_RESULT_WRITE_CLOSE"]
                 and read_revoke == baseline["SECOND_VERIFY_REVOKE"] and write_revoke == baseline["SECOND_WRITE_CLOSE_REVOKE"]
                 and (read_revoke["paid"], read_revoke["status"], read_revoke["tag"]) == ("1", "1", "117")
                 and (write_revoke["paid"], write_revoke["status"], write_revoke["tag"]) == ("1", "1", "136")
                 and all(payment[bit]=="0" for payment in (read_revoke,write_revoke)
                         for bit in ("enable","read","write","base","end"))
                 and close["paid"] == close["closed"] == close["allocation_live"] == "1" and close["host_packets"] == "0",
                 name + ": actual paid read and write revokes plus typed logical report must precede any second egress")
            need(row["row"]==second_cpu.hex() and verify["data"]==second_cpu.hex()
                 and phy["issued"] == phy["paid"] == "1" and phy["beat"]=="13" and phy["token"]==phy["return_token"]
                 and decode(bytes.fromhex(phy["codeword"]))==second_cpu and phy["codeword"]==encode(second_cpu).hex()
                 and events["SECOND_RESULT_WRITE_PHY"]["codeword"]==phy["codeword"],
                 name + ": second delivered bytes didn't originate from the authentic returned HBM codeword")
            counters = ("phy_reads","phy_writes","phy_paid")
            need(all(totals[key]==source_total[key] and host[key]=="0" for key in counters)
                 and int(totals["commands"])==int(source_total["commands"])+int(not stale)
                 and int(totals["host_paid"])==int(source_total["host_paid"])+int(not stale)
                 and totals["undrained"]=="0" and totals["timed_out"]=="0" and totals["media_idle"]=="1"
                 and totals["outcome"]==("protocol_fault" if late or stale else "complete"),
                 name + ": egress must add no native data work, second retirement or undrained debt")
            identity = dict(epoch=close["epoch"],prepare_id=close["prepare_id"],desc=close["desc"],dst=close["base"],
                            install_tag=close["install_tag"],write_tag=close["write_tag"],read_tag=close["read_tag"],
                            close_tag=close["close_tag"])
            if stale:
                identity = {key:"0" for key in identity}
            need(host == dict(accepted=str(int(not stale)),visible=str(int(not stale)),paid=str(int(not stale)),
                 held="0" if stale else "11",**identity,read_revoke_paid="1",write_revoke_paid="1",write_close_paid="1",
                 allocation_live="1",phy_reads="0",phy_writes="0",phy_paid="0",replay_blocked="0" if stale else "4",
                 alias_denied=str(int(stale)),probe=str(int(late)),fault_retired=str(int(late)),timeout="0"),
                 name + ": held/paid/fault terminal or exact identity mismatched")
            if mode:
                data = "" if stale else second_cpu.hex()
                need(events["SECOND_HOST_DATA"] == dict(visible=data, paid=data),
                     name + ": stable pin data and accepted pin data must match independently")
            if name=="framed":
                records=decode_frame(trial.stdout)
                need(records == [dict(slot=1,desc=int(legacy["descriptor"]),install=0,write=int(legacy["export_tag"]),
                                      read=int(legacy["verify_tag"]),close=0,epoch=int(legacy["epoch"]),prepare=0,
                                      dst=768,data=first_cpu.hex()),
                                 dict(slot=2,desc=int(identity["desc"]),install=int(identity["install_tag"]),
                                      write=int(identity["write_tag"]),read=int(identity["read_tag"]),close=int(identity["close_tag"]),
                                      epoch=int(identity["epoch"]),prepare=int(identity["prepare_id"]),dst=832,data=second_cpu.hex())],
                     "two-frame order/metadata or independently decoded result bytes differ")
                cases[name]["frames"]=records
        else:
            need(all(value=="0" for value in host.values()) and events["SECOND_HOST_DATA"] == dict(visible="",paid=""),
                 name + ": predecessor failure produced a host command or leaked second data")
            if name=="paid_write_close_fault":
                need((close["paid"],close["status"],close["cfg_paid"],close["closed"],close["fault_retired"],
                      totals["undrained"]) == ("1","2","1","1","1","0"),
                     "a physically paid but unhealthy write revoke must not authorize a packet")
            if name=="failed_read":
                need((verify["paid"],verify["status"],verify["read_status"],phy["read_error"],close["paid"])==("1","1","5","1","0"),
                     "real read-media failure precedes a denied second write close")
            if name=="failed_write":
                write=events["SECOND_RESULT_WRITE"]
                need((write["paid"],write["status"],write["write_status"],verify["paid"])==("1","1","5","0"),
                     "real write-media failure cannot arm verification or host delivery")
            if name=="canceled":
                cancel=events["SECOND_WRITEBACK_CANCEL"]
                need(cancel["native_commits"]=="0" and cancel["abort_accepted"]=="1" and cancel["held"]=="11",
                     "actual exact compute cancellation was not paid")

    run("compiled_off_refuses_egress", off, ["--binary-result"], ["--second-result-host"], 1, b"",
        second_input, diagnostics=False)
    run("framing_requires_egress", on, ["--framed-results"], ["--second-result-write-close"], 1, b"",
        second_input, diagnostics=False)
    run("modes_are_exclusive", on, ["--binary-result","--framed-results"], ["--second-result-host"], 1, b"",
        second_input, diagnostics=False)
    proof_io.receipt(json.dumps(dict(source_head=active["source_head"], source_tree=active["source_tree"],
        on_elf_sha256=sha(on), off_elf_sha256=sha(off), on_receipt_sha256=sha(on_receipt), off_receipt_sha256=sha(off_receipt),
        independent_first_bytes=first_cpu.hex(), independent_second_bytes=second_cpu.hex(), cases=cases),
        indent=2,sort_keys=True) + "\n")
    if retained is not None:
        return proof_io.seen
    print("P244_SECOND_HOST_FILE_PASS first_raw_bytes=64 second_bytes=64 frame_bytes=200 paid_late_drain=1 extra_native=0 live_lease=1 off_replays=3")


if __name__ == "__main__":
    main()
