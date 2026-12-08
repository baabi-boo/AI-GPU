#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Reproduce one deliberately premature home release."""
import argparse
from hashlib import sha256
from pathlib import Path

CONTROLS = {
    "release-home-on-issue": (
        "VX_p2_upper_clean_core_guard.sv",
        "e863ab00d3572bddd1700880222f6eb9e10c47fae4b11061591d6ce7f275a18e",
        b"assign stock_transport[p] = state_q == OFFER_SOC || state_q == WAIT_SOC;",
        b"assign stock_transport[p] = state_q == OFFER_SOC;",
    ),
}

def project(kind, data):
    _,digest,before,after=CONTROLS[kind]
    if sha256(data).hexdigest()!=digest or data.count(before)!=1 or after in data:
        raise ValueError("expected one exact candidate role")
    bad=data.replace(before,after,1)
    if bad.count(after)!=1 or bad.replace(after,before,1)!=data:
        raise ValueError("causal mutation changed unrelated bytes")
    return bad

def main():
    parser=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    parser.add_argument("kind",choices=CONTROLS)
    parser.add_argument("source",type=Path)
    parser.add_argument("out",type=Path)
    a=parser.parse_args()
    if a.source.name!=CONTROLS[a.kind][0] or a.out.name!=CONTROLS[a.kind][0]:
        raise ValueError("incorrect candidate mutation role")
    code=project(a.kind,a.source.read_bytes())
    with a.out.open("xb") as f:
        f.write(code)
    print(sha256(code).hexdigest())

if __name__=="__main__":
    main()
