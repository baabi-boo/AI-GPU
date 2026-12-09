#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Rearm the same scoped POST owner after independently completed handoff."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN="cef117d44dd065d1f10301013354f98bbccf16cbe4f885b9647911e132f07e85"

def project(s):
    def one(a,b):
        nonlocal s
        if s.count(a)!=1:raise ValueError(f"unbound P197 original scoped owner role {a!r}")
        z=s.replace(a,b,1)
        if z.count(b)!=1 or z.replace(b,a,1)!=s:raise ValueError("non-reversible scoped rearm")
        s=z
    one("    input  wire scope_checked, scope_live, lower_route_quiet,",
        """    input  wire scope_checked, scope_live, lower_route_quiet,
    input  wire arm_required, rearm_eligible,
    output wire scope_armed, scope_fresh_allowed, rearm_fire,""")
    one("    output wire [63:0] granted_first, granted_last,",
        "    output wire [63:0] granted_base, granted_first, granted_last,")
    one("    logic [63:0] base_q, first_q, last_q;",
        """    logic [63:0] base_q, first_q, last_q;
    logic arm_valid_q;
    logic [31:0] arm_epoch_q;
    logic [63:0] arm_base_q, arm_first_q, arm_last_q;""")
    one("    assign post_ready = live && (state_q === IDLE) && eligible_epoch",
        """    assign scope_armed = live && arm_valid_q && (arm_epoch_q === page_epoch)
        && (arm_base_q === scope_base) && (arm_first_q === scope_first) && (arm_last_q === scope_last);
    assign scope_fresh_allowed = scope_armed && page_live && !fault_active;
    // Only a completed, paid old episode can consume an exact independent
    // candidate. Never borrow producer READY or clear material sticky faults.
    assign rearm_fire = live && (state_q === DONE) && host_allow_q && !fault_active
        && (rearm_eligible === 1'b1) && page_live && known(^page_epoch) && complete_plan
        && (paid_mask_q === 2'b11) && (status_q === OK)
        && (lo_bresp_q === OKAY) && (hi_bresp_q === OKAY) && (page_epoch > epoch_q)
        && (scope_base === last_q) && (writer_taken === 1'b0) && (writer_result_valid === 1'b0);
    assign post_ready = live && (state_q === IDLE) && eligible_epoch
        && ((arm_required === 1'b0) || ((arm_required === 1'b1) && scope_armed))""")
    one("    assign granted_first = warm_host_allow ? first_q : '0;",
        """    assign granted_base = warm_host_allow ? base_q : '0;
    assign granted_first = warm_host_allow ? first_q : '0;""")
    one("            {epoch_q, base_q, first_q, last_q, high_q, hi_taken_q, host_allow_q} <= '0;",
        """            {epoch_q, base_q, first_q, last_q, high_q, hi_taken_q, host_allow_q} <= '0;
            {arm_valid_q, arm_epoch_q, arm_base_q, arm_first_q, arm_last_q} <= '0;""")
    one("                DONE: if (fault_active) state_q <= PARK;",
        """                DONE: begin
                    if (fault_active) state_q <= PARK;
                    else if (rearm_fire) begin
                        // Completed old result has already paid. Reuse only
                        // local per-episode history, not faults or the route.
                        {epoch_q, base_q, first_q, last_q, high_q, hi_taken_q, host_allow_q} <= '0;
                        {paid_mask_q, lo_bresp_q, hi_bresp_q, status_q} <= '0;
                        arm_valid_q <= 1'b1;
                        arm_epoch_q <= page_epoch;
                        arm_base_q <= scope_base;
                        arm_first_q <= scope_first;
                        arm_last_q <= scope_last;
                        state_q <= IDLE;
                    end
                end""")
    one("        !(result_pay) |=> $stable({paid_mask_q,lo_bresp_q,hi_bresp_q}));",
        "        !(result_pay || rearm_fire) |=> $stable({paid_mask_q,lo_bresp_q,hi_bresp_q}));")
    one("        warm_host_allow |=> warm_host_allow);",
        """        warm_host_allow && !rearm_fire |=> warm_host_allow);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        rearm_fire |-> !writer_req_valid && !post_rsp_valid && !post_take);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        rearm_fire |=> !warm_host_allow && (paid_mask_q === 2'b00)
        && (lo_bresp_q === 2'b00) && (hi_bresp_q === 2'b00)
        && $stable({protocol_q,transport_q}));""")
    return s

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for n in ("source","out"):p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args();raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=PIN:raise ValueError("changed exact P197 original scoped owner")
    with a.out.open("x") as f:f.write(project(raw.decode()))

if __name__=="__main__":
    main()
