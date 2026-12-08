#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Reversible opt-in splice for the real failed-source c8 guard client."""
import argparse
from hashlib import sha256
from pathlib import Path
import json

ANCESTOR = 'b44bb29ce5e8c641773af1c40ad57b1e82eff5a0ac4990686898d2b2b986f897'
OLD = 'VX_dxa_stock_failed_source_audit_revoke'
NEW = 'VX_dxa_stock_failed_source_window_maintenance'

PUBLIC = """    input wire p124_cmd_valid,
    output wire p124_cmd_ready,
    input wire [31:0] p124_cmd_tag,
    input wire p124_cmd_slot,
    input wire [31:0] p124_cmd_source_epoch,
    input wire [31:0] p124_cmd_group_epoch,
    input wire [31:0] p124_cmd_source_base,
    input wire [31:0] p124_cmd_source_end,
    output wire p124_result_valid,
    input wire p124_result_ready,
    output wire [31:0] p124_result_tag,
    output wire p124_result_slot,
    output wire [31:0] p124_result_source_epoch,
    output wire [31:0] p124_result_group_epoch,
    output wire [31:0] p124_result_source_base,
    output wire [31:0] p124_result_source_end,
    output wire [2:0] p124_result_status,
    output wire [1:0] p124_result_write_issued_mask,
    output wire [1:0] p124_result_write_paid_mask,
    output wire [1:0] p124_result_write_confirmed_mask,
    output wire [1:0] p124_result_read_issued_mask,
    output wire [1:0] p124_result_read_paid_mask,
    output wire [1:0] p124_result_verified_mask,
    output wire p124_busy,
    output wire p124_parked,
    output wire p124_fault,
    output wire p124_issue_safe,
    output wire p124_execution_safe,
"""

MOUNT = """
    // Authenticate the original selected windows and leases without the old
    // blanket no-PHY-completion condition: c8's accepted operation owes a
    // normal matching completion on that same physical controller.
    wire p124_bound = scope_live && lease_active && loan_adapter_active && loan_adapter_quarantined
                    && selected_group_epoch == lease_epoch && fill_lease_active[selected_slot]
                    && fill_lease_epoch[selected_slot] == selected_source_epoch && fill_quarantined[selected_slot]
                    && p122_disposed && snapshot_scope_active && snapshot_idle && snapshot_media_error
                    && snapshot_valid_mask == 0 && (&p121_abort_quiesced);
    wire p124_legacy_quiet = !(|req_valid[AUDIT_CLIENT:0]) && !(|guard_rsp_valid[AUDIT_CLIENT:0])
                           && !(|dxa_req_valid) && !(|dxa_rsp_valid) && !audit_active && !audit_guard_owed
                           && !audit_cmd_valid && !audit_rsp_valid && !bulk_aw_active && !(s_awvalid && s_awready)
                           && !(s_wvalid && s_wready) && !s_bvalid && !(|(fill_arm_valid & fill_arm_ready))
                           && !p121_legacy_effect && !route_joint_fire && !scope_reserve_fire;
    wire p124_hard_fault = p123_transport_fault || p123_fault || router_protocol_fault[MAINTENANCE_CLIENT];
    assign p124_execution_safe = p124_bound && p121_actual_scope && p124_legacy_quiet && !p124_hard_fault;
    assign p124_issue_safe = p124_execution_safe && !(|phy_cpl_valid);

    VX_dxa_failed_source_zero_maintenance_owner u_zero_maintenance (
        .clk, .reset, .busy(p124_busy), .parked(p124_parked), .protocol_fault(p124_fault),
        .revoke_result_paid(p123_result_valid && p123_result_ready),
        .revoke_result_slot(p123_result_slot), .revoke_result_source_epoch(p123_result_source_epoch),
        .revoke_result_group_epoch(p123_result_group_epoch), .revoke_result_source_base(p123_result_source_base),
        .revoke_result_source_end(p123_result_source_end), .revoke_result_before_mask(p123_result_before_mask),
        .revoke_result_after_mask(p123_result_after_mask), .revoke_result_status(p123_result_status),
        .cmd_valid(p124_cmd_valid), .cmd_ready(p124_cmd_ready), .cmd_tag(p124_cmd_tag), .cmd_slot(p124_cmd_slot),
        .cmd_source_epoch(p124_cmd_source_epoch), .cmd_group_epoch(p124_cmd_group_epoch),
        .cmd_source_base(p124_cmd_source_base), .cmd_source_end(p124_cmd_source_end),
        .scope_live, .scope_slot(selected_slot), .scope_source_epoch(selected_source_epoch),
        .scope_group_epoch(selected_group_epoch), .scope_source_base(selected_source_base), .scope_source_end(selected_source_end),
        .snapshot_disposed(p122_disposed), .snapshot_valid_mask,
        .audit_record_live(p123_audit_record_live), .audit_record_epoch(p123_audit_record_epoch),
        .audit_qualified(qualified_source), .audit_revoked(p123_revoked_source),
        .issue_safe(p124_issue_safe), .execution_safe(p124_execution_safe), .transport_fault(p124_hard_fault),
        .guard_req_valid(req_valid[MAINTENANCE_CLIENT]), .guard_req_ready(req_ready[MAINTENANCE_CLIENT]),
        .guard_req_op(req_op[MAINTENANCE_CLIENT]), .guard_req_beat(req_beat[MAINTENANCE_CLIENT]),
        .guard_req_tag(req_tag[MAINTENANCE_CLIENT]), .guard_req_data(req_data[MAINTENANCE_CLIENT]),
        .guard_req_strobe(req_strobe[MAINTENANCE_CLIENT]), .guard_rsp_valid(guard_rsp_valid[MAINTENANCE_CLIENT]),
        .guard_rsp_ready(guard_rsp_ready[MAINTENANCE_CLIENT]), .guard_rsp_op(rsp_op[MAINTENANCE_CLIENT]),
        .guard_rsp_tag(rsp_tag[MAINTENANCE_CLIENT]), .guard_rsp_data(rsp_data[MAINTENANCE_CLIENT]),
        .guard_rsp_corrected(rsp_corrected[MAINTENANCE_CLIENT]), .guard_rsp_error(rsp_error[MAINTENANCE_CLIENT]),
        .result_valid(p124_result_valid), .result_ready(p124_result_ready), .result_tag(p124_result_tag),
        .result_slot(p124_result_slot), .result_source_epoch(p124_result_source_epoch), .result_group_epoch(p124_result_group_epoch),
        .result_source_base(p124_result_source_base), .result_source_end(p124_result_source_end), .result_status(p124_result_status),
        .result_write_issued_mask(p124_result_write_issued_mask), .result_write_paid_mask(p124_result_write_paid_mask),
        .result_write_confirmed_mask(p124_result_write_confirmed_mask), .result_read_issued_mask(p124_result_read_issued_mask),
        .result_read_paid_mask(p124_result_read_paid_mask), .result_verified_mask(p124_result_verified_mask)
    );
`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        req_valid[MAINTENANCE_CLIENT] |-> req_data[MAINTENANCE_CLIENT] == 0
        && ((req_op[MAINTENANCE_CLIENT] == 2'd1 && (&req_strobe[MAINTENANCE_CLIENT]))
         || (req_op[MAINTENANCE_CLIENT] == 2'd0 && req_strobe[MAINTENANCE_CLIENT] == 0)));
    logic p124_p123_paid_witness_q;
    always_ff @(posedge clk) begin
        if (reset)
            p124_p123_paid_witness_q <= 1'b0;
        else if (p123_result_valid && p123_result_ready)
            p124_p123_paid_witness_q <= 1'b1;
    end
    // A current unsafe host command may be consumed only to give an unsafe
    // denial. Genuine command payment still needs older P123 authorization.
    assert property (@(posedge clk) disable iff (reset)
        p124_cmd_valid && p124_cmd_ready |-> p124_p123_paid_witness_q
        && !(p123_result_valid && p123_result_ready));
`endif

"""


def project(body):
    if sha256(body).hexdigest() != ANCESTOR:
        raise ValueError('exact P123 mounted ancestor changed')
    text = body.decode('utf-8')
    edits = []
    def put(before, after):
        nonlocal text
        if text.count(before) != 1:
            raise ValueError('nonunique P123 mount anchor: '+before)
        edits.append((before, after))
        text = text.replace(before, after, 1)
    put(f'module {OLD} import', f'module {NEW} import')
    put('localparam integer FOREGROUND_CLIENTS = 8,', 'localparam integer FOREGROUND_CLIENTS = 9,')
    a = '    output wire p123_result_valid,\n'
    put(a, PUBLIC + a)
    a = '    localparam integer AUDIT_CLIENT = 7;\n'
    put(a, a + '    localparam integer MAINTENANCE_CLIENT = 8;\n')
    a = "    assign rsp_op[AUDIT_CLIENT] = {1'b0, fg_rsp_write[AUDIT_CLIENT]};\n"
    put(a, a + "    assign rsp_op[MAINTENANCE_CLIENT] = {1'b0, fg_rsp_write[MAINTENANCE_CLIENT]};\n")
    a = '    VX_hbm3e_banked_guarded_rs_span_service #(\n'
    put(a, MOUNT + a)
    a = ".fg_req_write({1'b0, dxa_req_write, req_op[SCALAR_CLIENT] == 2'd1, 3'b001})"
    put(a, ".fg_req_write({req_op[MAINTENANCE_CLIENT] == 2'd1, 1'b0, dxa_req_write, req_op[SCALAR_CLIENT] == 2'd1, 3'b001})")
    inv = text
    for before, after in reversed(edits):
        if inv.count(after) != 1:
            raise ValueError('nonunique P124 inverse')
        inv = inv.replace(after, before, 1)
    if inv.encode('utf-8') != body:
        raise ValueError('P124 inverse differs from exact P123 before-state')
    return text.encode('utf-8'), len(edits)


def main():
    p = argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument('source',type=Path)
    p.add_argument('out',type=Path)
    a = p.parse_args()
    body, count = project(a.source.read_bytes())
    with a.out.open('xb') as f:
        f.write(body)
    print(json.dumps({'input':ANCESTOR,'output':sha256(body).hexdigest(),'edits':count,'inverse':True},sort_keys=True))


if __name__ == '__main__':
    main()
