#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Draft P121 mount over exact opt-in P120 stock without source re-admission."""
import argparse
from hashlib import sha256
from pathlib import Path
import json

OLD = 'VX_dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile_failure_discard'
NEW = OLD + '_abort_tombstone'
TILE = 'VX_dxa_v2_rv64_guarded_role_pair_tile_failure_discard'
SHA = 'eab57a66a77ce9ff5c328678b760da2b3f8550cf9e6641d9d5806e82c9f388eb'

PUBLIC = """    output wire p121_result_valid,
    input wire p121_result_ready,
    output wire [31:0] p121_result_group_epoch,
    output wire [1:0][31:0] p121_result_seq,
    output wire [1:0][BAR_ADDR_W-1:0] p121_result_slot,
    output wire [1:0] p121_result_phase,
    output wire [1:0][31:0] p121_result_bytes,
    output wire [1:0] p121_result_status,
    output wire p121_group_book,
    output wire [1:0] p121_discard_result_fire,
    output wire p121_abort_commit,
    output wire [1:0] p121_abort_quiesced,
    output wire p121_abort_ack_fire,
    output wire p121_fault,
"""
ABORT = """
    // These ticket fields already come from actual paid original stock
    // group/role provenance. Booking on the first genuine P120 ticket adds
    // no new authority and cannot stand in for either actual discard receipt.
    logic p121_group_seen_q, p121_group_offer_q;
    wire p121_group_ready, p121_configuration_ok, p121_owner_parked, p121_owner_fault;
    wire p121_group_pending = p121_group_offer_q;
    assign p121_group_book = p121_group_pending && p121_group_ready;
    logic [1:0] p121_result_offer_q;
    wire [1:0] p121_old_result_valid = p120_result_valid & {2{p121_group_seen_q}}
                                   & (p120_result_allow | p121_result_offer_q);
    wire [1:0] p121_old_result_ready;
    assign p121_discard_result_fire = p121_old_result_valid & p121_old_result_ready;

    wire p121_abort_valid, p121_abort_armed, p121_abort_permit, p121_actual_scope;
    // Authenticate the exact paid c6 modeled media error separately from a
    // synthetic GMEM-shaped failure caused by a malformed transport echo.
    wire p121_source_fenced = scope_live && loan_adapter_active && loan_adapter_quarantined
                           && selected_group_epoch == lease_epoch && fill_lease_active[selected_slot]
                           && fill_lease_epoch[selected_slot] == selected_source_epoch
                           && snapshot_scope_active && snapshot_idle && snapshot_media_error
                           && !snapshot_protocol_fault && !(|dxa_req_valid) && !(|dxa_rsp_valid)
                           && !(|req_valid[6:4]) && !(|guard_rsp_valid[6:4])
                           && !(|phy_cpl_valid);
    wire [31:0] p121_abort_epoch;
    wire [1:0][31:0] p121_abort_seq;
    wire [1:0][BAR_ADDR_W-1:0] p121_abort_slot;
    wire [1:0] p121_abort_phase;
    wire [2:0] p121_abort_role_mask;
    wire p121_legacy_effect = group_retire_fire || loan_release_valid || (|fill_release_fire)
                           || scope_clear_fire || (|legacy_txbar_valid) || (|member_txbar_applied);
    wire p121_transport_fault = p120_provenance_fault || (|p120_owner_fault)
                              || tile_protocol_fault || group_protocol_fault
                              || (|member_protocol_fault) || (|mailbox_protocol_fault)
                              || (|control_protocol_fault) || (|drain_protocol_fault)
                              || (|island_protocol_fault) || (|aperture_protocol_fault)
                              || projector_protocol_fault || service_lease_protocol_fault
                              || publish_protocol_fault || fetch_protocol_fault
                              || payload_guard_protocol_fault || receiver_protocol_fault
                              || dispatch_protocol_fault || common_transport_fault
                              || selector_protocol_fault || loan_adapter_protocol_fault || snapshot_protocol_fault
                              || (|dxa_route_fault) || (|router_protocol_fault[6:4])
                              || (|phy_protocol_fault) || (|lane_guard_protocol_fault)
                              || (|refresh_overdue);
    logic p121_ack_owed_q, p121_ack_hold_q, p121_no_legacy_q, p121_binding_fault_q;
    logic [31:0] p121_ack_epoch_q;
    logic [1:0][31:0] p121_ack_seq_q;
    logic [1:0][BAR_ADDR_W-1:0] p121_ack_slot_q;
    logic [1:0] p121_ack_phase_q;
    wire p121_ack_ready, p121_owner_busy;
    `UNUSED_VAR (p121_owner_busy)
    assign p121_abort_ack_fire = p121_ack_hold_q && p121_ack_ready;
    assign p121_fault = p121_owner_fault || p121_owner_parked || p121_binding_fault_q
                     || !p121_configuration_ok;

    always_ff @(posedge clk) begin
        if (reset) begin
            p121_group_seen_q <= 1'b0;
            p121_group_offer_q <= 1'b0;
            p121_result_offer_q <= '0;
            p121_ack_owed_q <= 1'b0;
            p121_ack_hold_q <= 1'b0;
            p121_no_legacy_q <= 1'b0;
            p121_binding_fault_q <= 1'b0;
            p121_ack_epoch_q <= '0;
            p121_ack_seq_q <= '0;
            p121_ack_slot_q <= '0;
            p121_ack_phase_q <= '0;
        end else begin
            p121_group_seen_q <= p121_group_seen_q || p121_group_book;
            if (p121_group_book)
                p121_group_offer_q <= 1'b0;
            else if (!p121_group_seen_q && (|p120_ticket_fire))
                p121_group_offer_q <= 1'b1;
            p121_result_offer_q <= p121_old_result_valid & ~p121_old_result_ready;
            if (p121_abort_commit && (p121_ack_hold_q || p121_ack_owed_q))
                p121_binding_fault_q <= 1'b1;
            if (p121_abort_commit) begin
                p121_ack_owed_q <= 1'b1;
                p121_ack_epoch_q <= p121_abort_epoch;
                p121_ack_seq_q <= p121_abort_seq;
                p121_ack_slot_q <= p121_abort_slot;
                p121_ack_phase_q <= p121_abort_phase;
                p121_no_legacy_q <= !p121_legacy_effect;
            end else if (p121_ack_owed_q && (&p121_abort_quiesced)) begin
                p121_ack_hold_q <= 1'b1;
                p121_ack_owed_q <= 1'b0;
                p121_no_legacy_q <= p121_no_legacy_q && !p121_legacy_effect;
            end
            if (p121_abort_ack_fire)
                p121_ack_hold_q <= 1'b0;
        end
    end

    VX_dxa_stock_abort_retire_owner #(
        .BAR_ADDR_WIDTH(BAR_ADDR_W), .RESERVED_BAR_SLOT(BAR_SLOT)
    ) u_abort_owner (
        .clk, .reset, .configuration_ok(p121_configuration_ok), .busy(p121_owner_busy),
        .parked(p121_owner_parked), .protocol_fault(p121_owner_fault),
        .failure_valid(p121_group_pending), .failure_ready(p121_group_ready),
        .failure_group_epoch(ticket_epoch), .failure_member_seq(ticket_seq), .failure_bar_slot(BAR_SLOT),
        .failure_bar_phase(ticket_phase), .failure_group_succeeded(1'b0),
        .failure_member_projected(2'b11), .failure_member_kind({2{3'd3}}),
        .failure_member_status({2{8'h03}}), .failure_member_bytes(ticket_bytes),
        .discard_result_valid(p121_old_result_valid), .discard_result_ready(p121_old_result_ready),
        .discard_result_group_epoch(p120_result_group_epoch), .discard_result_role(p120_result_role),
        .discard_result_member_seq(p120_result_member_seq), .discard_result_bar_slot(p120_result_bar_slot),
        .discard_result_bar_phase(p120_result_bar_phase), .discard_result_member_bytes(p120_result_member_bytes),
        .discard_result_status(p120_result_status),
        .endpoint_safe(lane_sealed & {2{p121_actual_scope && p121_source_fenced}}),
        .endpoint_group_epoch({2{lease_epoch}}), .endpoint_member_seq(lease_member_seq),
        .endpoint_bar_slot(BAR_SLOT), .endpoint_bar_phase(ticket_phase),
        .transport_fault(p121_transport_fault || p121_binding_fault_q),
        .abort_valid(p121_abort_valid), .abort_ready(p121_abort_armed && p121_abort_permit && p121_source_fenced),
        .abort_permit(p121_abort_permit), .abort_group_epoch(p121_abort_epoch),
        .abort_member_seq(p121_abort_seq), .abort_bar_slot(p121_abort_slot), .abort_bar_phase(p121_abort_phase),
        .abort_role_mask(p121_abort_role_mask),
        .abort_ack_valid(p121_ack_hold_q), .abort_ack_ready(p121_ack_ready),
        .abort_ack_group_epoch(p121_ack_epoch_q), .abort_ack_member_seq(p121_ack_seq_q),
        .abort_ack_bar_slot(p121_ack_slot_q), .abort_ack_bar_phase(p121_ack_phase_q),
        .abort_ack_applied_mask(3'b101), .abort_ack_status(2'd0),
        .abort_ack_no_legacy_effects(p121_no_legacy_q),
        .result_valid(p121_result_valid), .result_ready(p121_result_ready),
        .result_group_epoch(p121_result_group_epoch), .result_member_seq(p121_result_seq),
        .result_bar_slot(p121_result_slot), .result_bar_phase(p121_result_phase),
        .result_member_bytes(p121_result_bytes), .result_status(p121_result_status)
    );

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        $rose(p121_group_pending) |-> $past(|p120_ticket_fire));
    assert property (@(posedge clk) disable iff (reset)
        p121_group_pending && !p121_group_ready |=> p121_group_pending
        && $stable({ticket_epoch,ticket_seq,ticket_phase,ticket_bytes}));
    assert property (@(posedge clk) disable iff (reset)
        p121_abort_commit |-> p121_abort_valid && p121_abort_armed && p121_abort_permit
        && p121_actual_scope && p121_source_fenced && !p121_legacy_effect && !p121_ack_owed_q && !p121_ack_hold_q);
    assert property (@(posedge clk) disable iff (reset)
        $rose(p121_ack_hold_q) |-> $past(p121_ack_owed_q && (&p121_abort_quiesced)));
    assert property (@(posedge clk) disable iff (reset)
        p121_ack_hold_q && !p121_ack_ready |=> p121_ack_hold_q
        && $stable({p121_ack_epoch_q,p121_ack_seq_q,p121_ack_slot_q,p121_ack_phase_q,p121_no_legacy_q}));
    assert property (@(posedge clk) disable iff (reset)
        p121_ack_hold_q |-> (&p121_abort_quiesced) && group_quarantined
        && lease_active && !group_retire_fire && !loan_release_valid && !scope_clear_fire);
`endif

"""

def project(body):
    if sha256(body).hexdigest()!=SHA:
        raise ValueError('exact P120 stock top source changed')
    text=body.decode('utf-8')
    edits=[]
    def put(before,after):
        nonlocal text
        if text.count(before)!=1:
            raise ValueError('wrong exact stock top anchor: '+before)
        text=text.replace(before,after,1)
        edits.append((before,after))
    put(f'module {OLD} import',f'module {NEW} import')
    a='    output wire [1:0] p120_result_valid,\n'
    put(a,PUBLIC+a)
    put('    input wire [1:0] p120_result_ready,\n',
        '    input wire [1:0] p120_result_allow,\n')
    put('            .result_ready(p120_result_ready[r]),\n',
        '            .result_ready(p121_old_result_ready[r]),\n')
    a=f'    {TILE} #(\n'
    put(a,ABORT+f'    {TILE}_abort_tombstone #(\n')
    a='        .p120_lower_control_ok,\n'
    put(a,a+'''        .abort_exec_valid(p121_abort_valid),
        .abort_exec_ready(p121_abort_armed),
        .abort_exec_permit(p121_abort_permit && p121_source_fenced),
        .abort_exec_epoch(p121_abort_epoch),
        .abort_exec_seq(p121_abort_seq),
        .abort_exec_slot(p121_abort_slot),
        .abort_exec_phase(p121_abort_phase),
        .abort_exec_role_mask(p121_abort_role_mask),
        .abort_exec_commit(p121_abort_commit),
        .abort_exec_quiesced(p121_abort_quiesced),
        .abort_exec_current_scope_ok(p121_actual_scope),
''')
    inverse=text
    for before,after in reversed(edits):
        if inverse.count(after)!=1:
            raise ValueError('wrong inverse top anchor')
        inverse=inverse.replace(after,before,1)
    if inverse.encode('utf-8')!=body:
        raise ValueError('inverse changed captured top source')
    return text.encode('utf-8'),len(edits)

def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument('source',type=Path)
    p.add_argument('out',type=Path)
    args=p.parse_args()
    body,n=project(args.source.read_bytes())
    with args.out.open('xb') as f:
        f.write(body)
    print(json.dumps({'input':SHA,'output':sha256(body).hexdigest(),'edits':n,'inverse_verified':True},
                     sort_keys=True))

if __name__=='__main__':
    main()
