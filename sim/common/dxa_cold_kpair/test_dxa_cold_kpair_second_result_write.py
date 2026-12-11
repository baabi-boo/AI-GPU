# SPDX-License-Identifier: Apache-2.0
"""Check a separate actual second HBM write and media-error settlement."""
import argparse
import gzip
import json
from pathlib import Path
import runpy
import struct
import subprocess


def independent_i32(tile):
    signed = struct.unpack("128b", tile)
    return struct.pack("<16i", *(sum(
        signed[64 * k_slice + 8 * row + k] * signed[64 * k_slice + 8 * (4 + col) + k]
        for k_slice in range(2) for k in range(8)
    ) for row in range(4) for col in range(4)))


def encode_hbm_beat(data):
    # Independent extended-Hamming(72,64) reference, eight little-endian
    # words. This consumes only the test input, never the RTL row or status.
    if len(data) != 64:
        raise ValueError("expected one complete HBM beat")
    encoded = bytearray()
    for off in range(0, 64, 8):
        word = int.from_bytes(data[off:off + 8], "little")
        bits = [0] * 72
        for bit, pos in enumerate(p for p in range(1, 72) if p & (p - 1)):
            bits[pos - 1] = (word >> bit) & 1
        for parity in (1, 2, 4, 8, 16, 32, 64):
            bits[parity - 1] = sum(bits[p - 1] for p in range(1, 72) if p & parity) % 2
        bits[71] = sum(bits[:71]) % 2
        encoded.extend(sum(value << idx for idx, value in enumerate(bits)).to_bytes(9, "little"))
    return bytes(encoded)


def need(condition, explanation):
    if not condition:
        raise RuntimeError(explanation)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--binary", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    exe = a.binary.resolve(strict=True)
    out = a.output.resolve()
    out.mkdir()
    home = Path(__file__).parent
    helper = runpy.run_path(str(home / "test_dxa_cold_kpair_sim.py"))
    original = runpy.run_path(str(home / "test_dxa_cold_kpair_raw.py"))["cases_for"]("lz4")[0]
    h, fields = helper["h"], helper["fields"]
    second_rows = bytes(value ^ ((69 * i + 157) & 255) for i, value in enumerate(original))
    first, second = independent_i32(original), independent_i32(second_rows)
    need(first != second, "second result must not equal the original result")
    expected_code = encode_hbm_beat(second).hex()
    need(len(expected_code) == 144 and expected_code != encode_hbm_beat(first).hex(), "distinct physical codewords")
    first_file = out / "first.input"
    first_file.write_bytes(gzip.compress(original, mtime=0))
    clean = gzip.compress(second_rows, mtime=0)
    corrupt = bytearray(clean)
    corrupt[-8] ^= 1
    cases = {}
    for name, frame, expected_exit, extra in (
        ("fresh", clean, 0, []),
        ("write_error", clean, 2, ["--fail-second-result-write"]),
        ("fault_before_offer", clean, 1, ["--second-write-probe-before-offer"]),
        ("fault_after_phy", clean, 1, ["--second-write-probe-after-phy"]),
        ("abort", clean, 2, ["--second-compute-abort-control"]),
        ("retired_tag", clean, 1, ["--second-retired-tag-control"]),
        ("bad_crc", corrupt, 2, []),
    ):
        source, log, payload = (out / (name + suffix) for suffix in (".input", ".log", ".output"))
        source.write_bytes(frame)
        cmd = [str(exe), "--binary-result", "--codec", "gzip", "--second-gzip-input",
               str(source), "--second-result-write", "--audit-second-write-pins", *extra, str(first_file)]
        run = subprocess.run(cmd, cwd=out, capture_output=True, check=False, timeout=90)
        log.write_bytes(run.stderr)
        payload.write_bytes(run.stdout)
        need((run.returncode, run.stdout) == (expected_exit, first if name == "fresh" else b""),
             name + ": status or binary stdout does not match the contract")
        raw = run.stderr.decode().splitlines()

        def event(label):
            prefix = "DXA_COLD_KPAIR_" + label
            match, = (x for x in raw if x.startswith(prefix + " "))
            return fields(match, prefix)

        totals, proof, prior = event("SIM"), event("SECOND_WRITEBACK"), event("PAYLOAD")
        readback = event("SECOND_READBACK")
        row = event("SECOND_RESULT_READBACK")
        authority = event("SECOND_RESULT_AUTH")
        write = event("SECOND_RESULT_WRITE")
        phy = event("SECOND_RESULT_WRITE_PHY")
        accepted = name in ("fresh", "write_error", "fault_before_offer", "fault_after_phy")
        issued = accepted and name != "fault_before_offer"
        committed = name in ("fresh", "fault_after_phy")
        probe = name.startswith("fault_")
        need((totals["write_closed"], totals["phy_writes"], totals["media_idle"], totals["timed_out"]) ==
             ("1", "8" if committed else "7", "1", "0") and prior["paid"] == "1", name + ": original paid path changed")
        if accepted or name == "abort":
            want = {"accepted": "1", "paid": "1", "held": "11", "epoch": readback["epoch"],
                    "desc": "36", "status": "0", "st_paid": "1", "st_status": "0", "mask": "255",
                    "timeout": "0", "tile": second.hex()}
            need(readback["paid"] == "1" and readback["rows"] == second_rows.hex()
                 and readback["epoch"] != prior["epoch"], name + ": required exact readback/epoch")
            if name == "abort":
                canceled = event("SECOND_WRITEBACK_CANCEL")
                need(canceled == {"epoch": readback["epoch"], "desc": "36", "status": "2",
                     "held": "11", "abort_accepted": "1", "fault_canceled": "0", "native_commits": "0"},
                     "aborted compute did not pay an isolated exact cancellation")
                want = {key: "0" for key in want}
                want.update(accepted="1", tile="")
            need(proof == want, name + ": unexpected typed second-compute receipt")
            expected_totals = {
                "fresh": ("complete", "0", "22", "15"),
                "write_error": ("device_failure", "0", "22", "15"),
                "fault_before_offer": ("protocol_fault", "0", "22", "15"),
                "fault_after_phy": ("protocol_fault", "0", "22", "15"),
                "abort": ("device_failure", "0", "19", "12"),
            }[name]
            need((totals["outcome"], totals["undrained"], totals["commands"], totals["host_paid"]) ==
                 expected_totals, name + ": missing public acceptance or exact terminal payment")
        else:
            need(all(value == ("" if key == "tile" else "0") for key, value in proof.items()),
                 name + ": rejected import reached compute")
        if accepted:
            need(row == dict(accepted="1",paid="1",held="11",epoch=readback["epoch"],
                  prepare_id=readback["prepare_id"],desc="36",tag="82",status="0",ld_paid="1",
                  ld_status="0",ce="0",ue="0",timeout="0",row=second.hex()),
                  "actual stock result row did not match independent I32 reference")
        else:
            need(all(v == ("" if k=="row" else "0") for k,v in row.items()),
                 name + ": failed/canceled path reached result-row readback")
        if accepted:
            need(authority == dict(accepted="1",paid="1",held="11",epoch=row["epoch"],prepare_id=row["prepare_id"],
                 desc=row["desc"],tag="181",status="0",cfg_paid="1",cfg_status="0",timeout="0"),
                 "distinct second destination configuration did not pay")
        else:
            need(all(v=="0" for v in authority.values()), name + ": forbidden path installed a second destination")
        if accepted:
            need(write == dict(accepted="1",paid="1",held="11",epoch=row["epoch"],prepare_id=row["prepare_id"],
                 desc=row["desc"],tag="98",dst="832",status="2" if probe else ("0" if committed else "1"),
                 write_paid=str(int(issued)),write_status="5" if name == "write_error" else "0",timeout="0",primary_commits="1",
                 second_accepted=str(int(issued)),second_commits=str(int(committed)),
                 second_errors="1" if name=="write_error" else "0"),
                 name + ": bad typed write or actual modeled media footprint")
        else:
            need(all(v==("1" if k=="primary_commits" else "0") for k,v in write.items()),
                 name + ": forbidden path launched an actual second HBM write")
        need(phy == dict(beat="13" if issued else "0",captured=str(int(issued)),
             paid_writes=str(int(issued)),paid_reads="0",injected_write_errors=str(int(name=="write_error")),
             scope_probe=str(int(probe)),fault_retired=str(int(probe)),
             codeword=expected_code if issued else ""),
             name + ": paid PHY pins or all 576 write-codeword bits differ from independent reference")
        cases[name] = dict(input_sha256=h(source), status_sha256=h(log), payload_sha256=h(payload),
                           outcome=totals, readback=readback, second_writeback=proof, result_row=row, second_destination=authority, second_guarded_write=write, second_write_phy=phy, first_result=prior,
                           exit_code=expected_exit)
    # Without the explicit pin-audit switch the public file CLI preserves its
    # ordinary interface: no raw physical codeword in normal diagnostics.
    normal = subprocess.run([str(exe), "--binary-result", "--codec", "gzip", "--second-gzip-input",
            str(out / "fresh.input"), "--second-result-write", str(first_file)],
            cwd=out, capture_output=True, check=False, timeout=90)
    (out / "normal.output").write_bytes(normal.stdout)
    (out / "normal.log").write_bytes(normal.stderr)
    need(normal.returncode == 0 and normal.stdout == first and
         b"DXA_COLD_KPAIR_SECOND_RESULT_WRITE_PHY " not in normal.stderr,
         "ordinary interface exposed raw second-result PHY evidence")
    need(cases["abort"]["outcome"]["phy_reads"] == cases["fresh"]["outcome"]["phy_reads"],
         "cancel changed the paid source or result media traffic")
    (out / "receipt.json").write_text(json.dumps(dict(elf_sha256=h(exe), first_input_sha256=h(first_file),
        normal_payload_sha256=h(out / "normal.output"), normal_status_sha256=h(out / "normal.log"),
        cases=cases), sort_keys=True, indent=2) + "\n")
    print("P241_SECOND_RESULT_WRITE_FILE_PASS committed=1 media_error_paid=1 protocol_drains=2 codeword_bits=576 abort_paid=1 rejected_imports=2")


if __name__ == "__main__":
    main()
