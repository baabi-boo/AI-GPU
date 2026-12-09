#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bind former stock frontiers and actual receipt cuts to repeat admission."""
import argparse
from hashlib import sha256
from pathlib import Path

BANK_SHA = "1962428abb0f6b82eac5cfb99f186ca38625cb2375472997058c9a8504113c1f"
BOARD_SHA = "a2f2c8628616ecc2c43356339e0b7e50a10919c5b5242805a979d52bb4382274"

def one(s, a, b):
    if s.count(a) != 1:
        raise ValueError(f"unbound repeat role {a!r}")
    z = s.replace(a,b,1)
    if z.count(b) != 1 or z.replace(b,a,1) != s:
        raise ValueError("non-reversible repeat replacement")
    return z

def bank(s):
    s = one(s, "    input wire ingress_enabled,\n", """    // These monitor inputs originate at the already mounted ledger.
    input wire ledger_booked, ledger_drained_now, ledger_sealed_valid,
    input wire [31:0] ledger_booked_epoch, ledger_sealed_epoch,
    input wire [63:0] ledger_booked_base, ledger_last_ticket, ledger_sealed_end_ticket,
    output wire repeat_eligible, repeat_owned, repeat_page_permit,
    output wire repeat_released, repeat_failed, repeat_protocol_fault, repeat_transport_fault,
    input wire ingress_enabled,
""")
    s = one(s, """    wire binder_fault, old_page_booked, old_page_drained;
    wire [31:0] old_page_epoch;
""", """    wire binder_fault, cold_page_booked, cold_page_drained;
    wire [31:0] cold_page_epoch;
    wire repeat_first_activated, repeat_use_paid, true_repeat_take, first_activation_only_fire;
    wire repeat_result_paid, repeat_result_revoke, repeat_result_install;
    wire [3:0] repeat_result_status, repeat_result_mask;
    // Select the ledger only after the first genuine outer activation.
    // Neither selected old witness depends on public page_active during take.
    wire old_page_booked = repeat_first_activated ? ledger_booked : cold_page_booked;
    wire old_page_drained = repeat_first_activated ? ledger_drained_now : cold_page_drained;
    wire [31:0] old_page_epoch = repeat_first_activated ? ledger_booked_epoch : cold_page_epoch;
""")
    s = one(s, ".warm_seed_start_fire(warm_start_take),.independent_fault(original_fault),",
               ".warm_seed_start_fire(warm_start_take && !repeat_first_activated),.independent_fault(original_fault),")
    s = one(s, "        .dispatch_owed,.queue_busy(busy),.old_page_booked,.old_page_drained,.old_page_epoch,",
               """        .dispatch_owed,.queue_busy(busy),
        .old_page_booked(cold_page_booked),.old_page_drained(cold_page_drained),.old_page_epoch(cold_page_epoch),""")
    s = one(s, "        .rotate_valid,.rotate_ready,.rotate_from_epoch,.rotate_to_epoch,",
               """        .repeat_admit_gate(repeat_eligible),.repeat_activate_gate(repeat_use_paid),
        .true_repeat_take,.first_activation_only_fire,
        .rotate_valid,.rotate_ready,.rotate_from_epoch,.rotate_to_epoch,""")
    return one(s, "    "+chr(96)+"UNUSED_VAR(rotate_activate_fire)\n", """    VX_dxa_v2_b2_repeat_metadata_admission repeat_admission (
        .clk,.reset,.independent_fault(original_fault || binder_fault || rollover_fault),
        .first_activate_fire(first_activation_only_fire),
        .first_from_epoch(rotate_rsp_from_epoch),.first_to_epoch(rotate_rsp_to_epoch),
        .page_epoch,.read_window_open,
        .ledger_booked,.ledger_booked_epoch,.ledger_booked_base,.ledger_last_ticket,
        .ledger_drained_now,.ledger_sealed_valid,.ledger_sealed_epoch,.ledger_sealed_end_ticket,
        .staged_tail,.qualified_tail,.retired_tail,.slot_live,.dispatch_owed,.queue_busy(busy),
        .repeat_from_epoch(rotate_from_epoch),.repeat_to_epoch(rotate_to_epoch),
        .repeat_take(true_repeat_take),
        .repeat_rsp_valid(repeat_owned && rotate_rsp_valid),.repeat_rsp_ready(rotate_rsp_ready),
        .repeat_rsp_from_epoch(rotate_rsp_from_epoch),.repeat_rsp_to_epoch(rotate_rsp_to_epoch),
        .repeat_rsp_status(rotate_rsp_status),.repeat_rsp_paid_mask(rotate_rsp_paid_mask),
        .repeat_rsp_revoke_paid(rotate_rsp_revoke_paid),.repeat_rsp_install_paid(rotate_rsp_install_paid),
        .repeat_activate_fire(repeat_owned && rotate_activate_fire),
        .first_activated(repeat_first_activated),.repeat_admit(repeat_eligible),
        .repeat_owned,.repeat_activate_allowed(repeat_use_paid),.repeat_released,.repeat_failed,.repeat_page_permit,
        .result_paid(repeat_result_paid),.result_status(repeat_result_status),.result_paid_mask(repeat_result_mask),
        .result_revoke_paid(repeat_result_revoke),.result_install_paid(repeat_result_install),
        .protocol_fault(repeat_protocol_fault),.transport_fault(repeat_transport_fault)
    );
    UNUSED_MACRO ({repeat_result_paid,repeat_result_status,repeat_result_mask,
                   repeat_result_revoke,repeat_result_install})
""".replace("UNUSED_MACRO",chr(96)+"UNUSED_VAR"))

def board(s):
    s = one(s, "    input wire fixture_hide_ledger_retire,\n", """    output wire repeat_eligible, repeat_owned, repeat_page_permit,
    output wire repeat_released, repeat_failed, repeat_protocol_fault, repeat_transport_fault,
    output wire [7:0] fixture_metadata_wr_req_tag, fixture_metadata_wr_rsp_tag,
    output wire [63:0] fixture_metadata_wr_strobe,
    output wire [2:0] fixture_metadata_wr_rsp_status,
    input wire fixture_hide_ledger_retire,
""")
    s = one(s, """        end else if ((reset === 1'b0) &&
                     (rotate_rsp_valid === 1'b1) && (rotate_rsp_ready === 1'b1) &&
                     (rotate_rsp_status === 4'd0)) begin""",
               """        end else if ((reset === 1'b0) && !warm_generation_q &&
                     u_banked.first_activation_only_fire) begin""")
    s = one(s, """    wire tick_scope = warm_generation_q
""", """    // The ledger samples actual ingress acceptance. Do not feed its
    // prospective combinational diagnostic back into that same READY.
    logic repeat_ingress_earned_q;
    always_ff @(posedge clk) begin
        if (reset === 1'b1) repeat_ingress_earned_q <= 1'b0;
        else if (reset === 1'b0) repeat_ingress_earned_q <= repeat_page_permit;
    end
    wire third_stage_scope = repeat_ingress_earned_q && !repeat_protocol_fault && !repeat_transport_fault
        && !ledger_protocol_fault && !ledger_transport_fault && !ledger_terminal_failed
        && (((staged_tail === 64'd256) && (stage_ticket === 64'd320)) ||
            ((staged_tail === 64'd320) && (stage_ticket === 64'd384)));
    wire normal_stage_scope = warm_generation_q
""")
    s = one(s, "    wire scoped_publish_ready;\n", """    wire tick_scope = (normal_stage_scope && !repeat_owned && !repeat_released) || third_stage_scope;
    wire scoped_publish_ready;

    // Sample the settled drain before using it for admission; live
    // identity, empty frontier and older debt still veto stale sampling.
    logic repeat_drained_sample_q;
    always_ff @(posedge clk) begin
        if (reset === 1'b1) repeat_drained_sample_q <= 1'b0;
        else if (reset === 1'b0)
            repeat_drained_sample_q <= ledger_drained && (ledger_booked_base === 64'd128)
                                     && (ledger_sealed_end_ticket === 64'd256);
    end
    wire repeat_drained_fence = repeat_drained_sample_q &&
        (ledger_booked_epoch === page_epoch) && (ledger_sealed_epoch === page_epoch) &&
        (staged_tail === 64'd256) && (qualified_tail === 64'd256) && (retired_tail === 64'd256) &&
        (slot_live === 2'b00) && !dispatch_owed && !queue_busy &&
        !ledger_protocol_fault && !ledger_transport_fault && !ledger_terminal_failed &&
        !src_axi_arvalid && !src_axi_rvalid && !ingress_report_valid &&
        !u_banked.host.stage_in_valid && !u_banked.host.queue.dispatch_valid && !raw_host_valid;
""")
    s = one(s, "    assign ledger_generation_fire =",
              """    assign fixture_metadata_wr_req_tag = u_banked.wr_req_tag;
    assign fixture_metadata_wr_rsp_tag = u_banked.wr_rsp_tag;
    assign fixture_metadata_wr_strobe = u_banked.wr_req_strobe;
    assign fixture_metadata_wr_rsp_status = u_banked.wr_rsp_status;
    assign ledger_generation_fire =""")
    return one(s, "        .page_active,.page_epoch,.ingest_page_epoch,\n",
                 """        .page_active,.page_epoch,.ingest_page_epoch,
        .ledger_booked,.ledger_booked_epoch,.ledger_booked_base,
        .ledger_last_ticket,.ledger_drained_now(repeat_drained_fence),
        .ledger_sealed_valid(ledger_sealed),.ledger_sealed_epoch,.ledger_sealed_end_ticket,
        .repeat_eligible,.repeat_owned,.repeat_page_permit,.repeat_released,.repeat_failed,
        .repeat_protocol_fault,.repeat_transport_fault,
""")

def main():
    p = argparse.ArgumentParser(allow_abbrev=False)
    for n in ("bank", "board", "out"):
        p.add_argument("--" + n, type=Path, required=True)
    a = p.parse_args()
    for f, h, action in ((a.bank, BANK_SHA, bank), (a.board, BOARD_SHA, board)):
        raw = f.read_bytes()
        if sha256(raw).hexdigest() != h:
            raise ValueError(f"changed exact incoming role {f.name}")
        text = action(raw.decode())
        with (a.out/f.name).open("x") as out:
            out.write(text)

if __name__ == "__main__":
    main()
