#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Reuse the original POST state machine with one captured, typed pair."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN="f2ade2ce68ded800bb274e7bbafd272e3fe9e59645b675940a0500a828949810"

class Projection:
    def __init__(self,s):self.s=s
    def edit(self,a,b):
        if self.s.count(a)!=1:raise ValueError(f"unbound scoped owner role {a!r}")
        z=self.s.replace(a,b,1)
        if b and (z.count(b)!=1 or z.replace(b,a,1)!=self.s):raise ValueError("non-reversible POST role")
        self.s=z
    def region(self,a,b,new):
        i=self.s.index(a);j=self.s.index(b,i+len(a))
        self.edit(self.s[i:j],new)

def project(s):
    p=Projection(s);r=p.edit
    p.region("module VX_dxa_v2_b2_warm_post_owner #(","    input  wire clk,",
             "module VX_dxa_v2_b2_scoped_post_owner (\n")
    r("    input  wire [63:0] staged_tail,",
      """    input  wire scope_checked, scope_live, lower_route_quiet,
    input  wire [63:0] scope_base, scope_first, scope_last,
    input  wire [63:0] staged_tail,""")
    r("    input  wire [31:0] post_page_epoch,",
      """    input  wire [31:0] post_page_epoch,
    input  wire [63:0] post_expected_end,""")
    r("    output wire [2:0] writer_req_kind,",
      """    output wire writer_req_half_hi,
    output wire [31:0] writer_req_epoch,
    output wire [63:0] writer_req_base, writer_req_first, writer_req_last,""")
    r("    input  wire [2:0] writer_taken_kind,",
      """    input  wire writer_taken_pair, writer_taken_half_hi,
    input  wire [31:0] writer_taken_epoch,
    input  wire [63:0] writer_taken_last,""")
    r("    input  wire [2:0] writer_result_kind,",
      """    input  wire writer_result_pair, writer_result_half_hi,
    input  wire [31:0] writer_result_epoch,
    input  wire [63:0] writer_result_last,""")
    r("    output wire warm_host_allow,",
      """    output wire warm_host_allow,
    output wire [31:0] granted_epoch,
    output wire [63:0] granted_first, granted_last,""")
    r("    assign warm_host_allow = live && host_allow_q;",
      """    assign warm_host_allow = live && host_allow_q;
    assign granted_epoch = warm_host_allow ? epoch_q : '0;
    assign granted_first = warm_host_allow ? first_q : '0;
    assign granted_last = warm_host_allow ? last_q : '0;""")
    r("    output wire [31:0] post_rsp_page_epoch,",
      """    output wire [31:0] post_rsp_page_epoch,
    output wire [63:0] post_rsp_base, post_rsp_last,""")
    p.region("    // Only the two explicitly mounted warm episodes share this controller.",
             "    localparam logic [1:0] OKAY","")
    r("    logic [31:0] epoch_q;","    logic [31:0] epoch_q;\n    logic [63:0] base_q, first_q, last_q;")
    p.region("    wire [2:0] kind =","    // A booking alone",
             """    wire [64:0] expected_first = {1'b0,scope_base} + 65'd64;
    wire [64:0] expected_last = {1'b0,scope_base} + 65'd128;
    wire complete_plan = known(^{scope_base,scope_first,scope_last}) &&
        (scope_base[6:0] === 7'd0) && (expected_first === {1'b0,scope_first}) &&
        (expected_last === {1'b0,scope_last});
    wire base_frontiers = (staged_tail === last_q) && (retired_tail === base_q)
        && (slot_live === 2'b11);
    wire old_qualified = qualified_tail === base_q;
    wire warm_qualified = qualified_tail === last_q;
    wire page_live = (page_active === 1'b1) && (scope_live === 1'b1);
    wire qual_ok = old_qualified || (hi_taken_q && warm_qualified);
    wire eligible_epoch = page_live && known(^post_page_epoch) && post_page_epoch != 32'd0
        && (post_page_epoch === page_epoch);
    wire fresh_frontiers = (staged_tail === scope_last) && (qualified_tail === scope_base)
        && (retired_tail === scope_base) && (slot_live === 2'b11)
        && (post_expected_end === scope_last);

""")
    r("    assign writer_req_kind = writer_req_valid ? kind : '0;",
      """    assign writer_req_half_hi = writer_req_valid && high_q;
    assign writer_req_epoch = writer_req_valid ? epoch_q : '0;
    assign writer_req_base = writer_req_valid ? base_q : '0;
    assign writer_req_first = writer_req_valid ? first_q : '0;
    assign writer_req_last = writer_req_valid ? last_q : '0;""")
    r("    wire taken_owned = (state_q === WAIT_TAKEN) && (writer_taken_kind === kind);",
      """    wire taken_owned = (state_q === WAIT_TAKEN) && (writer_taken_pair === 1'b1)
        && (writer_taken_half_hi === high_q) && (writer_taken_epoch === epoch_q)
        && (writer_taken_last === last_q);""")
    r("    wire result_owned = (state_q === WAIT_B) && (writer_result_kind === kind)",
      """    wire result_owned = (state_q === WAIT_B) && (writer_result_pair === 1'b1)
        && (writer_result_half_hi === high_q) && (writer_result_epoch === epoch_q)
        && (writer_result_last === last_q)""")
    r("        || (page_live && (page_epoch !== epoch_q)));",
      """        || (page_live && ((page_epoch !== epoch_q) || (scope_base !== base_q)
                       || (scope_first !== first_q) || (scope_last !== last_q))));""")
    r("        && base_frontiers && old_qualified && !fault_active;",
      """        && complete_plan && fresh_frontiers && (scope_checked === 1'b1)
        && (lower_route_quiet === 1'b1) && !fault_active;""")
    r("    assign post_rsp_page_epoch = post_rsp_valid ? epoch_q : '0;",
      """    assign post_rsp_page_epoch = post_rsp_valid ? epoch_q : '0;
    assign post_rsp_base = post_rsp_valid ? base_q : '0;
    assign post_rsp_last = post_rsp_valid ? last_q : '0;""")
    r("            {epoch_q, high_q, hi_taken_q, host_allow_q} <= '0;",
      "            {epoch_q, base_q, first_q, last_q, high_q, hi_taken_q, host_allow_q} <= '0;")
    r("                        epoch_q <= post_page_epoch;",
      """                        epoch_q <= post_page_epoch;
                        base_q <= scope_base;
                        first_q <= scope_first;
                        last_q <= scope_last;""")
    r("""        writer_req_valid && !req_take |=> writer_req_valid && $stable(writer_req_kind));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        writer_req_valid && (writer_req_kind == POST_HI) |-> paid_mask_q == 2'b01""",
      """        writer_req_valid && !req_take |=> writer_req_valid
        && $stable({writer_req_half_hi,writer_req_epoch,writer_req_base,writer_req_first,writer_req_last}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        writer_req_valid && writer_req_half_hi |-> paid_mask_q == 2'b01""")
    r("        && $stable({post_rsp_page_epoch,post_rsp_status,post_rsp_paid_mask,",
      "        && $stable({post_rsp_page_epoch,post_rsp_base,post_rsp_last,post_rsp_status,post_rsp_paid_mask,")
    return p.s

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for n in ("source","out"):p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args();raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=PIN:raise ValueError("changed exact P194 warm owner source")
    with a.out.open("x") as f:f.write(project(raw.decode()))

if __name__=="__main__":
    main()
