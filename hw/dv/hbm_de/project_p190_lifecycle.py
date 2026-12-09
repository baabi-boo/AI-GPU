#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Extend the exact optional protected-page lifecycle by one admitted repeat."""
import argparse
from hashlib import sha256
from pathlib import Path

CONTROLLER_SHA = "13a80f0827901dab8b3f9e3c0870257d275d715ab014d798da291b23af9f43d4"
SEED_SHA = "e847baf51196071260a56ed601b2dbc174b4a76298091e380775470f7418420a"

def replace(s, a, b):
    if s.count(a) != 1:
        raise ValueError(f"unbound repeat role {a!r}")
    z = s.replace(a, b, 1)
    if z.count(b) != 1 or z.replace(b, a, 1) != s:
        raise ValueError("non-reversible replacement")
    return z

def controller(s):
    s = replace(s, "    input  wire rotate_valid,\n", """    // Only the independent retained warm-generation owner admits a repeat.
    input  wire repeat_admit_gate,
    input  wire repeat_activate_gate,
    output wire true_repeat_take, first_activation_only_fire,
    input  wire rotate_valid,
""")
    s = replace(s, "    logic [3:0] status_q, write_mask_q;\n",
                   "    logic [3:0] status_q, write_mask_q;\n    logic first_warm_paid_q, second_warm_paid_q;\n")
    s = replace(s, """    assign rd_cfg_tag = REVOKE_CFG_TAG;
""", """    wire [7:0] scoped_revoke_tag = first_warm_paid_q ? 8'hb5 : REVOKE_CFG_TAG;
    assign rd_cfg_tag = scoped_revoke_tag;
""")
    s = replace(s, "&& (rd_cfg_rsp_tag === REVOKE_CFG_TAG)", "&& (rd_cfg_rsp_tag === scoped_revoke_tag)")
    s = replace(s, """    assign rotate_ready = live && old_active && admitted && rotate_shape && !fault_active;
    wire rotate_take = rotate_ready && (rotate_valid === 1'b1);
""", """    wire allow_repeat = new_active && first_warm_paid_q && !second_warm_paid_q
                     && (repeat_admit_gate === 1'b1);
    assign rotate_ready = live && (old_active || allow_repeat) && admitted && rotate_shape && !fault_active;
    wire rotate_take = rotate_ready && (rotate_valid === 1'b1);
    assign true_repeat_take = rotate_take && allow_repeat;
""")
    s = replace(s, """    assign rotate_activate_fire = report_pay && (status_q === OK) && revoke_paid_q
        && install_paid_q && (write_mask_q === 4'hf) && open_known && old_drained && !fault_active;
""", """    wire base_activation_fire = report_pay && (status_q === OK) && revoke_paid_q
        && install_paid_q && (write_mask_q === 4'hf) && open_known && old_drained && !fault_active;
    assign first_activation_only_fire = base_activation_fire && !first_warm_paid_q;
    assign rotate_activate_fire = first_activation_only_fire ||
        (base_activation_fire && first_warm_paid_q && (repeat_activate_gate === 1'b1));
""")
    s = replace(s, """            {cfg_refused_q, seed_refused_q, protocol_q, transport_q} <= '0;
""", """            {cfg_refused_q, seed_refused_q, protocol_q, transport_q} <= '0;
            {first_warm_paid_q, second_warm_paid_q} <= '0;
""")
    s = replace(s, """                        page_epoch_q <= to_epoch_q;
                        state_q <= ACTIVE_NEXT;""", """                        page_epoch_q <= to_epoch_q;
                        if (first_warm_paid_q) second_warm_paid_q <= 1'b1;
                        else first_warm_paid_q <= 1'b1;
                        state_q <= ACTIVE_NEXT;""")
    return replace(s, """                ACTIVE_NEXT: if (fault_active) state_q <= PARK;
""", """                ACTIVE_NEXT: begin
                    if (fault_active) state_q <= PARK;
                    else if (true_repeat_take) begin
                        from_epoch_q <= page_epoch_q;
                        to_epoch_q <= rotate_to_epoch;
                        {status_q, write_mask_q, drain_earned_q, close_scope_q,
                         revoke_paid_q, install_paid_q} <= '0;
                        state_q <= DRAIN;
                    end
                end
""")

def seed(s):
    s = replace(s, "    logic warmed_q;", "    logic [1:0] warmed_q;")
    s = replace(s, """    wire [7:0] scoped_read_tag = warmed_q ? 8'hb4 : RD_CFG_TAG;
    wire [7:0] scoped_write_base = warmed_q ? 8'hc0 : WR_TAG_BASE;
""", """    wire [7:0] scoped_read_tag = (warmed_q == 2'd2) ? 8'hb6
                                                               : ((warmed_q == 2'd1) ? 8'hb4 : RD_CFG_TAG);
    wire [7:0] scoped_write_base = (warmed_q == 2'd2) ? 8'hd0
                                                               : ((warmed_q == 2'd1) ? 8'hc0 : WR_TAG_BASE);
""")
    s = replace(s, "(state_q == ACTIVE) && !warmed_q &&", "(state_q == ACTIVE) && (warmed_q < 2'd2) &&")
    s = replace(s, "            warmed_q <= 1'b0;", "            warmed_q <= 2'd0;")
    return replace(s, "                        warmed_q <= 1'b1;", "                        warmed_q <= warmed_q + 2'd1;")

def main():
    p = argparse.ArgumentParser(allow_abbrev=False)
    for n in ("controller", "seed", "out"):
        p.add_argument("--" + n, type=Path, required=True)
    a = p.parse_args()
    for f, pin, transform in ((a.controller, CONTROLLER_SHA, controller), (a.seed, SEED_SHA, seed)):
        raw = f.read_bytes()
        if sha256(raw).hexdigest() != pin:
            raise ValueError(f"changed pinned parent {f.name}")
        with (a.out / f.name).open("x") as out:
            out.write(transform(raw.decode()))

if __name__ == "__main__":
    main()
