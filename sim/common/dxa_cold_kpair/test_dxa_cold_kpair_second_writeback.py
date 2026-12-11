# SPDX-License-Identifier: Apache-2.0
"""Check second native stock store and exact cancellation before the writer starts."""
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
    first_file = out / "first.input"
    first_file.write_bytes(gzip.compress(original, mtime=0))
    clean = gzip.compress(second_rows, mtime=0)
    corrupt = bytearray(clean)
    corrupt[-8] ^= 1
    cases = {}
    for name, frame, expected_exit, extra in (
        ("fresh", clean, 0, []),
        ("abort", clean, 2, ["--second-compute-abort-control"]),
        ("retired_tag", clean, 1, ["--second-retired-tag-control"]),
        ("bad_crc", corrupt, 2, []),
    ):
        source, log, payload = (out / (name + suffix) for suffix in (".input", ".log", ".output"))
        source.write_bytes(frame)
        cmd = [str(exe), "--binary-result", "--codec", "gzip", "--second-gzip-input",
               str(source), "--second-writeback", *extra, str(first_file)]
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
        need((totals["write_closed"], totals["phy_writes"], totals["media_idle"], totals["timed_out"]) ==
             ("1", "7", "1", "0") and prior["paid"] == "1", name + ": original paid path changed")
        canceled = None
        if name in ("fresh", "abort"):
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
            need((totals["outcome"], totals["undrained"], totals["commands"], totals["host_paid"]) ==
                 ("complete" if name == "fresh" else "device_failure", "0", "19", "12"),
                 name + ": missing public acceptance or exact terminal payment")
        else:
            need(all(value == ("" if key == "tile" else "0") for key, value in proof.items()),
                 name + ": rejected import reached compute")
        cases[name] = dict(input_sha256=h(source), status_sha256=h(log), payload_sha256=h(payload),
                           outcome=totals, readback=readback, second_writeback=proof, canceled=canceled, first_result=prior,
                           exit_code=expected_exit)
    need(cases["abort"]["outcome"]["phy_reads"] == cases["fresh"]["outcome"]["phy_reads"],
         "cancel changed the paid source or result media traffic")
    (out / "receipt.json").write_text(json.dumps(dict(elf_sha256=h(exe), first_input_sha256=h(first_file),
        cases=cases), sort_keys=True, indent=2) + "\n")
    print("P238_SECOND_WRITEBACK_FILE_PASS full_banks=8 abort_paid=1 rejected_imports=2")


if __name__ == "__main__":
    main()
