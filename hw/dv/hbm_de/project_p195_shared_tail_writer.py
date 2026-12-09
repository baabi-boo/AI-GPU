#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Constrain an optional typed pair word within the original split writer."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN="4bac29bc9fd83285ab17354bb69538296c84ba134b19b23fddf25d7fe945e610"

def project(s):
    def edit(x,y):
        nonlocal s
        if s.count(x)!=1:raise ValueError(f"unbound P194 split writer role {x!r}")
        z=s.replace(x,y,1)
        if z.count(y)!=1 or z.replace(y,x,1)!=s:raise ValueError("non-reversible writer projection")
        s=z
    edit("    input wire [2:0] req_kind,\n",
         """    input wire [2:0] req_kind,
    input wire req_pair, req_half_hi,
    input wire [31:0] req_scope_epoch,
    input wire [63:0] req_scope_base, req_scope_first, req_scope_last,
""")
    edit("    output wire [2:0] taken_kind,\n",
         """    output wire [2:0] taken_kind,
    output wire taken_pair, taken_half_hi,
    output wire [31:0] taken_scope_epoch,
    output wire [63:0] taken_scope_last,
""")
    edit("    output wire [2:0] result_kind,\n",
         """    output wire [2:0] result_kind,
    output wire result_pair, result_half_hi,
    output wire [31:0] result_scope_epoch,
    output wire [63:0] result_scope_last,
""")
    edit("""    logic [2:0] kind_q;
    logic aw_paid_q, w_paid_q, taken_q;
    logic fault_q, bad_b_q;
    wire supported_kind = decode(req_kind) != fixed_write_t'('0);
    wire fixed_write_t saved = decode(kind_q);
""",
         """    logic [2:0] kind_q;
    logic aw_paid_q, w_paid_q, taken_q;
    logic fault_q, bad_b_q;
    logic pair_q, half_hi_q;
    logic [31:0] scope_epoch_q;
    logic [63:0] scope_last_q;
    fixed_write_t saved_q;
    wire pair_plan_valid;
    wire [15:0] pair_addr;
    wire [31:0] pair_data;
    wire [3:0] pair_strb;
    VX_dxa_v2_b2_qualified_tail_word_plan pair_plan (
        .scope_epoch(req_scope_epoch),.base_ticket(req_scope_base),.first_ticket(req_scope_first),
        .last_ticket(req_scope_last),.half_hi(req_half_hi),
        .plan_valid(pair_plan_valid),.word_addr(pair_addr),.word_data(pair_data),.word_strobe(pair_strb)
    );
    wire fixed_write_t decoded_legacy = decode(req_kind);
    wire fixed_write_t selected = (req_pair === 1'b1)
        ? fixed_write_t'{(pair_plan_valid === 1'b1) && (pair_strb === 4'hf),pair_addr,pair_data}
        : ((req_pair === 1'b0) ? decoded_legacy : '0);
    wire supported_kind = (selected.defined_kind === 1'b1);
""")
    edit("""    wire send_offer = live && state_q == SEND && saved.defined_kind;
    assign axil.awvalid = send_offer && !aw_paid_q;
    assign axil.awaddr = axil.awvalid ? saved.address : '0;
    assign axil.wvalid = send_offer && !w_paid_q;
    assign axil.wdata = axil.wvalid ? saved.data : '0;""",
         """    wire send_offer = live && state_q == SEND && saved_q.defined_kind;
    assign axil.awvalid = send_offer && !aw_paid_q;
    assign axil.awaddr = axil.awvalid ? saved_q.address : '0;
    assign axil.wvalid = send_offer && !w_paid_q;
    assign axil.wdata = axil.wvalid ? saved_q.data : '0;""")
    edit("    assign taken_kind = taken ? kind_q : '0;\n",
         """    assign taken_kind = taken && !pair_q ? kind_q : '0;
    assign taken_pair = taken && pair_q;
    assign taken_half_hi = taken_pair && half_hi_q;
    assign taken_scope_epoch = taken_pair ? scope_epoch_q : '0;
    assign taken_scope_last = taken_pair ? scope_last_q : '0;
""")
    edit("    assign result_kind = result_valid ? kind_q : '0;\n",
         """    assign result_kind = result_valid && !pair_q ? kind_q : '0;
    assign result_pair = result_valid && pair_q;
    assign result_half_hi = result_pair && half_hi_q;
    assign result_scope_epoch = result_pair ? scope_epoch_q : '0;
    assign result_scope_last = result_pair ? scope_last_q : '0;
""")
    edit("            kind_q <= '0;\n",
         "            {kind_q, pair_q, half_hi_q, scope_epoch_q, scope_last_q, saved_q} <= '0;\n")
    edit("                        kind_q <= req_kind;\n",
         """                        kind_q <= req_pair ? '0 : req_kind;
                        pair_q <= req_pair;
                        half_hi_q <= req_pair && req_half_hi;
                        scope_epoch_q <= req_pair ? req_scope_epoch : '0;
                        scope_last_q <= req_pair ? req_scope_last : '0;
                        saved_q <= selected;
""")
    edit("        result_valid && $stable({result_kind, result_bresp}));",
         """        result_valid && $stable({result_kind, result_bresp, result_pair, result_half_hi,
                                   result_scope_epoch,result_scope_last}));""")
    return s

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for n in ("source","out"):p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args();raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=PIN:raise ValueError("changed exact P194 transport writer role")
    with a.out.open("x") as f:f.write(project(raw.decode()))

if __name__=="__main__":
    main()
