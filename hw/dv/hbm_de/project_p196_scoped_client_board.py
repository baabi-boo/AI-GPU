#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Expose the independently observed exact paid scope witnesses to C++."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN="80c4fedd21cbedd800c19088c89990fc635fefd6a9ca6c4e825d8c058bf2829a"

def project(s):
    a="    input wire fourth_post_valid, fourth_post_rsp_ready,"
    assert s.count(a)==1
    s=s.replace(a,"    output wire scoped_actual_previous_routes_quiet, scoped_actual_original_activate,\n    output wire scoped_actual_original_nonreusable,\n"+a,1)
    a="    VX_dxa_v2_b2_generation_window_allocator #(.MAX_GENERATIONS(4)) allocator ("
    assert s.count(a)==1
    return s.replace(a,"""    // Passive witnesses: neither changes any original interface.
    assign scoped_actual_previous_routes_quiet = old_routes_quiet;
    assign scoped_actual_original_activate = u_banked.rotate_activate_fire;
    assign scoped_actual_original_nonreusable = fourth_route &&
        (u_banked.host.queue.retire_valid === 1'b1) &&
        (u_banked.host.queue.retire_reusable === 1'b0) &&
        (u_banked.host.queue.retire_ticket === host_ticket) &&
        (u_banked.host.queue.retire_epoch === host_epoch);
"""+a,1)

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for n in ("source","out"):p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args();raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=PIN:raise ValueError("changed exact P195 scoped POST board")
    with a.out.open("x") as f:f.write(project(raw.decode()))

if __name__=="__main__":
    main()
