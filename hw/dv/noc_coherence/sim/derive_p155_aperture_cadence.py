#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive multi-aperture cadence from frozen P153 without copying stock RTL."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

OLD="VX_hbm3e_rs_background_programmable_span_owner"
NEW="VX_hbm3e_rs_background_partitioned_span_owner"
P153="7dc6ea36650ae9fd0e77c4e5fd4deeb161718d14d7fc9b101fb0b31b80fced9a"
P155="ed44af2b6ddb9aa8d673ed78892c544b144be3183dbbc12299856beca9867705"

def sha(x):return sha256(x).hexdigest()

def transform(raw,selector):
    if sha(raw)!=P153 or sha(selector)!=P155:
        raise ValueError("expected exact cadence and aperture selector")
    t=raw.decode("ascii")
    edits=[
        ("module "+OLD+" #(","module "+NEW+" #("),
        ("""    parameter logic [32:0] APERTURE_BASE = 33'h0_0000_2440,
    parameter logic [32:0] APERTURE_END = 33'h0_0000_2500,
    parameter logic [26:0] LEASE_MAX_BEATS = 27'd256,""",
         """    parameter logic [1:0] APERTURE_ENABLE = 2'b11,
    parameter logic [1:0][32:0] APERTURE_BASE = {33'h0_0000_2480,33'h0_0000_2440},
    parameter logic [1:0][32:0] APERTURE_END = {33'h0_0000_2500,33'h0_0000_2480},
    parameter logic [1:0][26:0] APERTURE_MAX_BEATS = {27'd2,27'd1},"""),
        ("    output wire           protocol_fault,","    output wire           protocol_fault,\n"
         "    output wire           aperture_configuration_ok,\n"
         "    output wire [1:0]     scope_aperture_mask,"),
        ("""    VX_hbm3e_rs_patrol_window_lease #(
        .APERTURE_BASE(APERTURE_BASE), .APERTURE_END(APERTURE_END), .MAX_BEATS(LEASE_MAX_BEATS)
    ) u_lease (""",
         """    VX_hbm3e_rs_patrol_aperture_select #(
        .APERTURE_ENABLE(APERTURE_ENABLE), .APERTURE_BASE(APERTURE_BASE),
        .APERTURE_END(APERTURE_END), .APERTURE_MAX_BEATS(APERTURE_MAX_BEATS)
    ) u_lease ("""),
        ("""        .scope_target_mask(lease_mask), .protocol_fault(lease_protocol_fault)""",
         """        .scope_target_mask(lease_mask), .protocol_fault(lease_protocol_fault),
        .configuration_ok(aperture_configuration_ok), .scope_aperture_mask"""),
    ]
    for a,b in edits:
        if t.count(a)!=1:raise ValueError("exact cadence anchor drift")
        t=t.replace(a,b,1)
    back=t
    for a,b in reversed(edits):
        if back.count(b)!=1:raise ValueError("ambiguous cadence inverse")
        back=back.replace(b,a,1)
    if back.encode("ascii")!=raw:raise ValueError("exact cadence inverse failed")
    return t.encode("ascii"),len(edits)

def main():
    cli=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    for opt in ("cadence","selector","out-dir"):
        cli.add_argument("--"+opt,type=Path,required=True)
    a=cli.parse_args()
    body,count=transform(a.cadence.read_bytes(),a.selector.read_bytes())
    a.out_dir.mkdir(exist_ok=False)
    name=NEW+".sv"
    (a.out_dir/name).write_bytes(body)
    print(json.dumps({"artifact":name,"derived_sha256":sha(body),"stock_cadence_sha256":P153,
                      "selector_sha256":P155,"edit_sites":count,"inverse_verified":True},sort_keys=True))

if __name__=="__main__": main()
