#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive an optional cadence owner with a bounded programmable arm window."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

STOCK="VX_hbm3e_rs_background_span_owner"
PRODUCT="VX_hbm3e_rs_background_programmable_span_owner"
STOCK_SHA="6b1940a152d0888145217726703563fc9062bacdf502adc9dda930336a09386a"
LEASE_SHA="833bfa254d7491038f38ab1eb6ef64aa2ecc1770dbfd42f6d65c30da6ae9bfdb"


def require(ok,msg):
    if not ok:
        raise ValueError(msg)


def transform(raw, lease_raw):
    require(sha256(raw).hexdigest()==STOCK_SHA,"stock cadence is not frozen P150")
    require(sha256(lease_raw).hexdigest()==LEASE_SHA,"unqualified window lease source")
    original=raw.decode("ascii")
    rtl=original
    edits=[]
    def replace(old,new):
        nonlocal rtl
        require(rtl.count(old)==1 and (not new or new not in rtl),"unbound projection edit")
        edits.append((old,new))
        rtl=rtl.replace(old,new,1)
    replace("module "+STOCK+" #(","module "+PRODUCT+" #(")
    replace("""    parameter logic [32:0] WINDOW_BASE = 33'h0_0000_0240,
    parameter logic [32:0] WINDOW_END = 33'h0_0000_0300,""", """    parameter logic [32:0] APERTURE_BASE = 33'h0_0000_2440,
    parameter logic [32:0] APERTURE_END = 33'h0_0000_2500,
    parameter logic [26:0] LEASE_MAX_BEATS = 27'd256,""")
    replace("""    input  wire [31:0]    arm_epoch,
""", """    input  wire [31:0]    arm_epoch,
    input  wire [32:0]    arm_start_addr,
    input  wire [32:0]    arm_end_addr,
""")
    a=original.index("    localparam logic [32:0] PHYSICAL_END")
    b=original.index("    localparam logic [2:0] SPAN_DONE",a)
    replace(original[a:b],"""    localparam bit TIMING_OK = MAX_LANE_CYCLES != 0 && LANE_GAP_CYCLES != 0;
    if (!TIMING_OK) begin : g_bad_lane_pacing
        initial $fatal(1, "programmable patrol cadence requires nonzero lane pacing");
    end

    wire candidate_scope_ok, scope_live, lease_protocol_fault;
    wire [31:0] epoch_q;
    wire [32:0] lease_start, lease_end;
    wire [26:0] lease_beats;
    wire [3:0] lease_mask;

""")
    replace("    logic [31:0] epoch_q, period_q, delay_q;","    logic [31:0] period_q, delay_q;")
    replace("""    wire arm_exact = known_bit(^{arm_epoch, arm_period_cycles, arm_rounds})
        && (arm_epoch > epoch_q) && arm_period_cycles != 0 && arm_rounds != 0""",
        """    wire arm_exact = candidate_scope_ok && known_bit(^{arm_period_cycles, arm_rounds})
        && arm_period_cycles != 0 && arm_rounds != 0""")
    replace("""    assign span_run_start_addr = WINDOW_BASE;
    assign span_run_end_addr = WINDOW_END;
    assign span_run_max_attempts = WINDOW_BEATS;""",
        """    assign span_run_start_addr = lease_start;
    assign span_run_end_addr = lease_end;
    assign span_run_max_attempts = lease_beats;""")
    a=original.index("    // The full fixed budget")
    b=original.index("    // This path is independent",a)
    checks=original[a:b]
    patched=checks.replace("full fixed budget","full admitted window budget")
    for old,new in (("WINDOW_BASE","lease_start"),("WINDOW_END","lease_end"),("WINDOW_BEATS","lease_beats"),("TARGET_MASK","lease_mask")):
        patched=patched.replace(old,new)
    replace(checks,patched)
    replace("""    wire bad_scope = (fabric_protocol_fault !== 1'b0) || (active_state && !format_open);""",
        """    wire bad_scope = (fabric_protocol_fault !== 1'b0) || lease_protocol_fault
        || (active_state && (!format_open || !scope_live));""")
    replace("""    assign arm_ready = live && GEOMETRY_OK && state_q == IDLE && format_open && arm_exact && !fault_active;""",
        """    assign arm_ready = live && TIMING_OK && state_q == IDLE && format_open && arm_exact && !fault_active;""")
    anchor="    wire arm_take = arm_ready && (arm_valid === 1'b1);\n"
    replace(anchor,anchor+"""
    // Finish is earned only by the old cadence's real transition to IDLE.
    // Keep the lease throughout a hard park, including any accepted debt.
    wire scope_finished = !fault_active &&
        ((state_q == DELAY && (disable_take || disable_q)) ||
         (state_q == WAIT_RESULT && round_take &&
          (disable_take || disable_q || span_rsp_status != SPAN_DONE || round_q == rounds_q)));
    wire debt_after_edge = (state_q == OFFER && (offer_held_q || span_run_valid)) ||
        (state_q == WAIT_RESULT && !round_take);
    VX_hbm3e_rs_patrol_window_lease #(
        .APERTURE_BASE(APERTURE_BASE), .APERTURE_END(APERTURE_END), .MAX_BEATS(LEASE_MAX_BEATS)
    ) u_lease (
        .clk, .reset, .candidate_epoch(arm_epoch), .candidate_start(arm_start_addr),
        .candidate_end(arm_end_addr), .candidate_ok(candidate_scope_ok),
        .scope_accept(arm_take), .scope_finish(scope_finished), .finish_epoch(epoch_q),
        .finish_debt_left(debt_after_edge), .scope_live, .scope_epoch(epoch_q),
        .scope_start(lease_start), .scope_end(lease_end), .scope_beats(lease_beats),
        .scope_target_mask(lease_mask), .protocol_fault(lease_protocol_fault)
    );
""")
    # Delete each original epoch write while preserving surrounding byte anchors.
    replace("            state_q <= IDLE;\n            epoch_q <= '0;\n            period_q <= '0;","            state_q <= IDLE;\n            period_q <= '0;")
    replace("                IDLE: if (arm_take) begin\n                    epoch_q <= arm_epoch;\n                    period_q <= arm_period_cycles;",
            "                IDLE: if (arm_take) begin\n                    period_q <= arm_period_cycles;")
    restored=rtl
    for old,new in reversed(edits):
        require(restored.count(new)==1,"ambiguous inverse")
        restored=restored.replace(new,old,1)
    require(restored==original,"inverse does not recover original cadence")
    return rtl.encode("ascii"),len(edits)


def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("--stock",type=Path,required=True)
    p.add_argument("--lease",type=Path,required=True)
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out-dir",type=Path)
    mode.add_argument("--check",action="store_true")
    a=p.parse_args()
    rtl,count=transform(a.stock.read_bytes(),a.lease.read_bytes())
    name=PRODUCT+".sv"
    if a.out_dir is not None:
        a.out_dir.mkdir(exist_ok=False)
        with (a.out_dir/name).open("xb") as f:
            f.write(rtl)
    print(json.dumps({"artifact":name,"source_sha256":STOCK_SHA,"lease_sha256":LEASE_SHA,
                      "sha256":sha256(rtl).hexdigest(),"edits":count,"inverse_verified":True},sort_keys=True))


if __name__=="__main__":
    main()
