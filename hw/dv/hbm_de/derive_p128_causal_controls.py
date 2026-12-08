#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Generate one deliberately incorrect condition in an exact P128 role."""
import argparse
from hashlib import sha256
from pathlib import Path

CONTROLS = {
    "held-prior": (
        "VX_dxa_stock_failed_pair_receipt_detachment.sv",
        "b838ca530b7924818456ddb59a7e640570df196797d3090a7935bb6f0d2a6998",
        b".prior_paid(p127_result_valid && p127_result_ready),",
        b".prior_paid(p127_result_valid),",
    ),
    "retain-raw-valid": (
        "VX_dxa_rv64_guarded_pair_detach_receipts.sv",
        "42e1f9b3062633cd9bdd060b675f7f9da05f323513dbf5616fa34f2f410e00a2",
        b"        end else if (detach_pair_take) begin\n            captured_raw_q <= 1'b0;",
        b"        end else if (detach_pair_take) begin\n            captured_raw_q <= 1'b1;",
    ),
}

def project(mode, raw):
    _, pin, before, after = CONTROLS[mode]
    if sha256(raw).hexdigest()!=pin or raw.count(before)!=1 or after in raw:
        raise ValueError("not the exact qualified P128 source role")
    out=raw.replace(before,after,1)
    if out.count(after)!=1 or out.replace(after,before,1)!=raw:
        raise ValueError("single control fails to reverse")
    return out

def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument("mode",choices=CONTROLS)
    p.add_argument("source",type=Path)
    p.add_argument("output",type=Path)
    a=p.parse_args()
    name=CONTROLS[a.mode][0]
    if a.source.name!=name or a.output.name!=name:
        raise ValueError("unexpected input or output module role")
    out=project(a.mode,a.source.read_bytes())
    with a.output.open("xb") as f:
        f.write(out)
    print(sha256(out).hexdigest())
if __name__=="__main__":
    main()
