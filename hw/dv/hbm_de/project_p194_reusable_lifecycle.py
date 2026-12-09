#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bind a reusable warm-tag plan to the existing protected lifecycle owners."""
import argparse
from hashlib import sha256
from pathlib import Path

CTL_PIN="3111387d78a1e22c90349bfc36509fe9f7dc5462d8ac71f78cf05813d5786fc7"
SEED_PIN="eef9181f45f69d96c47ea08e5b4492b41c398077e3ff7a8aa157568aab251f2a"

class Projection:
    def __init__(self,s): self.s=s
    def swap(self,a,b):
        if self.s.count(a)!=1: raise ValueError(f"unbound lifecycle source role {a!r}")
        z=self.s.replace(a,b,1)
        if z.count(b)!=1 or z.replace(b,a,1)!=self.s: raise ValueError("non-reversible lifecycle edit")
        self.s=z

def project_ctl(s):
    p=Projection(s);r=p.swap
    r("""    // Only the independent retained warm-generation owner admits a repeat.
    input  wire repeat_admit_gate,
    input  wire repeat_activate_gate,
    output wire true_repeat_take, first_activation_only_fire,
""","""    // The prospective owner has already captured an immutable allocation.
    // Select a tag plan from the exact old, actually activated generation.
    input  wire generation_offer,
    input  wire [7:0] old_generation,
    output wire first_activation_only_fire,
""")
    r("    output wire [31:0] seed_start_epoch,\n",
      """    output wire [31:0] seed_start_epoch, seed_start_old_epoch,
    output wire [7:0] seed_start_install_tag, seed_start_write_base,
""")
    r("    logic first_warm_paid_q, second_warm_paid_q;\n",
      """    logic [7:0] old_generation_q, revoke_tag_q, install_tag_q, write_base_q;
    wire plan_valid;
    wire [7:0] plan_revoke, plan_install, plan_write_base;
    VX_dxa_v2_b2_metadata_warm_tag_plan tags (
        .warm_ordinal(old_generation),.plan_valid,
        .revoke_cfg_tag(plan_revoke),.install_cfg_tag(plan_install),.write_tag_base(plan_write_base)
    );
""")
    r("""    wire [7:0] scoped_revoke_tag = first_warm_paid_q ? 8'hb5 : REVOKE_CFG_TAG;
    assign rd_cfg_tag = scoped_revoke_tag;""",
      """    // Before any owned rotate, the inactive address retains its original default.
    assign rd_cfg_tag = (old_generation_q === 8'd0) ? REVOKE_CFG_TAG : revoke_tag_q;""")
    r("(rd_cfg_rsp_tag === scoped_revoke_tag)","(rd_cfg_rsp_tag === revoke_tag_q)")
    r("    assign seed_start_epoch = seed_start_valid ? to_epoch_q : '0;\n",
      """    assign seed_start_epoch = seed_start_valid ? to_epoch_q : '0;
    assign seed_start_old_epoch = seed_start_valid ? from_epoch_q : '0;
    assign seed_start_install_tag = seed_start_valid ? install_tag_q : '0;
    assign seed_start_write_base = seed_start_valid ? write_base_q : '0;
""")
    r("""    wire allow_repeat = new_active && first_warm_paid_q && !second_warm_paid_q
                     && (repeat_admit_gate === 1'b1);
    assign rotate_ready = live && (old_active || allow_repeat) && admitted && rotate_shape && !fault_active;
    wire rotate_take = rotate_ready && (rotate_valid === 1'b1);
    assign true_repeat_take = rotate_take && allow_repeat;
""","""    assign rotate_ready = live && (old_active || new_active) && admitted && rotate_shape
        && (generation_offer === 1'b1) && (plan_valid === 1'b1) && !fault_active;
    wire rotate_take = rotate_ready && (rotate_valid === 1'b1);
""")
    r("""    assign first_activation_only_fire = base_activation_fire && !first_warm_paid_q;
    assign rotate_activate_fire = first_activation_only_fire ||
        (base_activation_fire && first_warm_paid_q && (repeat_activate_gate === 1'b1));
""","""    assign first_activation_only_fire = base_activation_fire && (old_generation_q === 8'd1);
    assign rotate_activate_fire = base_activation_fire;
""")
    r("            {first_warm_paid_q, second_warm_paid_q} <= '0;\n",
      "            {old_generation_q, revoke_tag_q, install_tag_q, write_base_q} <= '0;\n")
    r("""                ACTIVE_OLD: begin
                    if (fault_active) state_q <= PARK;
                    else if (rotate_take) begin
                        from_epoch_q <= page_epoch_q;
                        to_epoch_q <= rotate_to_epoch;
                        state_q <= DRAIN;
                    end
                end
""","""                ACTIVE_OLD, ACTIVE_NEXT: begin
                    if (fault_active) state_q <= PARK;
                    else if (rotate_take) begin
                        from_epoch_q <= page_epoch_q;
                        to_epoch_q <= rotate_to_epoch;
                        old_generation_q <= old_generation;
                        revoke_tag_q <= plan_revoke;
                        install_tag_q <= plan_install;
                        write_base_q <= plan_write_base;
                        {status_q, write_mask_q, drain_earned_q, close_scope_q,
                         revoke_paid_q, install_paid_q} <= '0;
                        state_q <= DRAIN;
                    end
                end
""")
    r("""                        if (first_warm_paid_q) second_warm_paid_q <= 1'b1;
                        else first_warm_paid_q <= 1'b1;
                        state_q <= ACTIVE_NEXT;
                    end else state_q <= PARK;
                end
                ACTIVE_NEXT: begin
                    if (fault_active) state_q <= PARK;
                    else if (true_repeat_take) begin
                        from_epoch_q <= page_epoch_q;
                        to_epoch_q <= rotate_to_epoch;
                        {status_q, write_mask_q, drain_earned_q, close_scope_q,
                         revoke_paid_q, install_paid_q} <= '0;
                        state_q <= DRAIN;
                    end
                end
                PARK: begin end""","""                        state_q <= ACTIVE_NEXT;
                    end else state_q <= PARK;
                end
                PARK: begin end""")
    r("        seed_start_valid && !seed_take |=> seed_start_valid && $stable(seed_start_epoch));",
      """        seed_start_valid && !seed_take |=> seed_start_valid
        && $stable({seed_start_old_epoch,seed_start_epoch,seed_start_install_tag,seed_start_write_base}));""")
    return p.s

def project_seed(s):
    p=Projection(s);r=p.swap
    r("    input  wire [31:0] warm_start_epoch,\n",
      """    input  wire [31:0] warm_start_epoch, warm_start_old_epoch,
    input  wire [7:0] warm_start_install_tag, warm_start_write_base,
""")
    r("    logic [1:0] warmed_q;\n",
      """    logic warm_tags_q;
    logic [7:0] warm_install_q, warm_write_base_q;
""")
    r("""    wire [7:0] scoped_read_tag = (warmed_q == 2'd2) ? 8'hb6
                                                               : ((warmed_q == 2'd1) ? 8'hb4 : RD_CFG_TAG);
    wire [7:0] scoped_write_base = (warmed_q == 2'd2) ? 8'hd0
                                                               : ((warmed_q == 2'd1) ? 8'hc0 : WR_TAG_BASE);""",
      """    wire [7:0] scoped_read_tag = warm_tags_q ? warm_install_q : RD_CFG_TAG;
    wire [7:0] scoped_write_base = warm_tags_q ? warm_write_base_q : WR_TAG_BASE;""")
    r("(state_q == ACTIVE) && (warmed_q < 2'd2) && (warm_close_scope === 1'b1)",
      "(state_q == ACTIVE) && (warm_close_scope === 1'b1)")
    r("        && known(^warm_start_epoch) && (warm_start_epoch > epoch_q);",
      """        && (warm_start_old_epoch === epoch_q) && known(^warm_start_epoch)
        && (warm_start_epoch > epoch_q)
        && known(^{warm_start_install_tag,warm_start_write_base})
        && (warm_start_install_tag != scoped_read_tag) && (warm_start_install_tag != WR_CFG_TAG)
        && (warm_start_write_base > scoped_write_base) && (warm_start_write_base[3:0] === 4'd0);""")
    r("            warmed_q <= 2'd0;\n","            {warm_tags_q, warm_install_q, warm_write_base_q} <= '0;\n")
    r("                        warmed_q <= warmed_q + 2'd1;\n",
      """                        warm_tags_q <= 1'b1;
                        warm_install_q <= warm_start_install_tag;
                        warm_write_base_q <= warm_start_write_base;
""")
    return p.s

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for n in ("controller","seed","out"):p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args()
    for f,pin,project in ((a.controller,CTL_PIN,project_ctl),(a.seed,SEED_PIN,project_seed)):
        raw=f.read_bytes()
        if sha256(raw).hexdigest()!=pin:raise ValueError("changed exact P193 lifecycle role")
        with (a.out/f.name).open("x") as o:o.write(project(raw.decode()))

if __name__=="__main__":
    main()
