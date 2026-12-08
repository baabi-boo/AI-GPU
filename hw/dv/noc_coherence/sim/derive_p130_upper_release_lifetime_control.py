#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Reproduce one deliberately premature same-line reader release."""
import argparse
from hashlib import sha256
from pathlib import Path

CONTROLS = {
    "release-line-before-public-pay": (
        "VX_p2_upper_clean_release_core_guard.sv",
        "6871c47dca246bd060d3884aaf689c2696999ce299d6bc35b44c27bc3895b9ce",
        b"wire conflicts = stock_live[1-p] && core_req_in[p].addr[L2_PA_W-1:7] == stock_line[1-p];",
        b"wire conflicts = stock_transport[1-p] && core_req_in[p].addr[L2_PA_W-1:7] == stock_line[1-p];",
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
