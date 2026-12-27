// SPDX-License-Identifier: Apache-2.0

// The source fence, debts and transfer come from the paired closer.
// The bounded and four-state fixtures script the verification events.
// The native fixture instead taps P239, P242 and the real C3 window.
module second_source_error_verification (
    input wire clk, reset, independent_fault,
`ifdef P248_REAL_VERIFY
    input wire row_begin, row_replay, return_alias,
    output wire row_paid, row_fault,
`endif
    input wire [3:0] verify_event,
    input wire selected, media_error, data_quiet, grant_live,
    input wire lease_live,
    input wire [31:0] lease_epoch, lease_prepare,
    input wire source_fence_valid,
    input wire [31:0] source_fence_epoch, source_fence_prepare,
    input wire [7:0] source_fence_tag,
    input wire [1:0] source_installed, source_revoked, source_cfg_owed, source_guard_owed,
    input wire source_revoke_take, source_revoke_active,
    input wire [1:0] source_revoke_known,
    output wire source_revoke_permit,
    output wire [31:0] source_revoke_epoch, source_revoke_prepare,
    output wire [7:0] source_revoke_tag,
    output wire [2:0] source_revoke_status,
    output wire source_revoke_fault_sample,
    output wire [3:0] verify_owed,
    output wire quarantined, protocol_fault, rsp_valid,
    input wire rsp_ready,
    output wire exact_receipt, rsp_cleanup_fault
);
    localparam logic [31:0] EPOCH = 32'h33, PREPARE = 32'h305;
    localparam logic [7:0] DESC = 8'h24, WRITE = 8'h62, READ = 8'h55;
    localparam logic [63:0] BASE = 64'h340, LIMIT = 64'h380;
    wire [31:0] rsp_epoch, rsp_prepare;
    wire [7:0] rsp_source_tag, rsp_desc, rsp_write_tag, rsp_read_tag;
    wire [63:0] rsp_destination;
    wire [1:0] rsp_op, rsp_installed, rsp_revoked, rsp_cfg_owed, rsp_guard_owed;
    wire [2:0] rsp_read_status;
    wire [3:0] rsp_verify_owed;
    wire rsp_data_fenced, rsp_read_revoked, rsp_write_grant_live, rsp_host_visible;
    wire rsp_tmem_live, rsp_reuse, rsp_reset_required, rsp_ownership_known;
`ifdef P248_REAL_VERIFY
    `include "second_source_error_native.svh"
`else
    wire install = verify_event == 3;
    wire [2:0] status = media_error ? 3'd5 : 3'd0;
    wire observer_fault = independent_fault;
    wire observer_quiet = data_quiet;
`endif

    VX_dxa_v2_second_read_failure_owner #(
        .ENABLE_FAILURE(1'b1), .ENABLE_SOURCE_REVOKE(1'b1)
    ) observer (
        .clk, .reset, .independent_fault(observer_fault), .source_fence_valid, .source_fence_epoch,
        .source_fence_prepare, .source_fence_tag, .source_installed, .source_revoked,
        .source_cfg_owed, .source_guard_owed, .data_quiet(observer_quiet), .lease_live, .lease_epoch, .lease_prepare,
        .write_grant_live(grant_live), .write_grant_epoch(EPOCH), .write_grant_base(BASE), .write_grant_end(LIMIT),
        .host_valid(1'b0), .reuse_witness(1'b0),
        .source_revoke_take, .source_revoke_active, .source_revoke_known,
        .source_revoke_permit, .source_revoke_epoch, .source_revoke_prepare, .source_revoke_tag, .source_revoke_status,
        .source_revoke_fault_sample,
        .write_pay(verify_event == 1), .write_epoch(EPOCH), .write_prepare(PREPARE), .write_desc(DESC),
        .write_tag(WRITE), .write_destination(BASE), .write_status(2'd0), .write_paid(1'b1), .write_window_status(3'd0),
        .cmd_enable(selected), .cmd_epoch(EPOCH), .cmd_prepare(PREPARE),
        .cmd_desc(DESC), .cmd_write_tag(WRITE), .cmd_read_tag(READ),
`ifdef P248_REAL_VERIFY
        .cmd_take(verify_cmd && verify_ready),
        .cfg_take(cfg_valid && cfg_ready), .cfg_enable, .cfg_allow_read, .cfg_allow_write,
        .cfg_base, .cfg_end, .cfg_tag, .cfg_pay(cfg_rsp_valid && cfg_rsp_ready), .cfg_rsp_tag, .cfg_rsp_status,
        .read_take(read_valid && read_ready), .read_op, .read_beat, .read_tag,
        .guard_take(guard_req_valid && guard_req_ready), .guard_op(guard_req_op), .guard_beat(guard_req_beat),
        .guard_tag(physical_tag), .guard_pay(fabric_valid && guard_rsp_ready), .guard_rsp_tag(response_tag),
        .guard_rsp_op(2'd0), .guard_rsp_error(media_error), .guard_rsp_corrected(1'b0),
        .guard_rsp_zero(fabric_data === '0),
        .read_pay(read_rsp_valid && read_rsp_ready), .read_rsp_op, .read_rsp_tag, .read_rsp_status,
        .read_rsp_error, .read_rsp_corrected, .read_rsp_zero(read_rsp_payload === '0),
        .verify_pay(verify_valid && verify_accept), .verify_epoch, .verify_prepare, .verify_desc,
        .verify_write_tag, .verify_read_tag, .verify_destination, .verify_status,
        .verify_install_paid, .verify_read_paid, .verify_revoke_paid, .verify_read_status, .verify_corrected,
        .verify_empty({verify_bytes,verify_payload} === '0), .verify_full(verify_bytes === 7'd64),
`else
        .cmd_take(verify_event == 2),
        .cfg_take(install || verify_event == 9), .cfg_enable(install), .cfg_allow_read(install), .cfg_allow_write(1'b0),
        .cfg_base(install ? BASE[31:0] : '0), .cfg_end(install ? LIMIT[31:0] : '0),
        .cfg_tag(install ? 8'h15 : 8'h75), .cfg_pay(verify_event == 4 || verify_event == 10),
        .cfg_rsp_tag(verify_event == 4 ? 8'h15 : 8'h75), .cfg_rsp_status(verify_event == 4 ? 2'd0 : 2'd1),
        .read_take(verify_event == 5), .read_op(2'd0), .read_beat(25'd13), .read_tag(READ),
        .guard_take(verify_event == 6), .guard_op(2'd0), .guard_beat(25'd13), .guard_tag(8'hd3),
        .guard_pay(verify_event == 7), .guard_rsp_tag(8'hd3), .guard_rsp_op(2'd0),
        .guard_rsp_error(media_error), .guard_rsp_corrected(1'b0), .guard_rsp_zero(media_error),
        .read_pay(verify_event == 8), .read_rsp_op(2'd0), .read_rsp_tag(READ), .read_rsp_status(status),
        .read_rsp_error(media_error), .read_rsp_corrected(1'b0), .read_rsp_zero(media_error),
        .verify_pay(verify_event == 11), .verify_epoch(EPOCH), .verify_prepare(PREPARE), .verify_desc(DESC),
        .verify_write_tag(WRITE), .verify_read_tag(READ), .verify_destination(BASE), .verify_status({1'b0,media_error}),
        .verify_install_paid(1'b1), .verify_read_paid(1'b1), .verify_revoke_paid(1'b1),
        .verify_read_status(status), .verify_corrected(1'b0), .verify_empty(media_error), .verify_full(!media_error),
`endif
        .verify_owed, .quarantined, .protocol_fault, .rsp_valid, .rsp_ready,
        .rsp_epoch, .rsp_prepare, .rsp_source_tag, .rsp_desc, .rsp_write_tag, .rsp_read_tag, .rsp_destination,
        .rsp_op, .rsp_read_status, .rsp_installed, .rsp_revoked, .rsp_cfg_owed, .rsp_guard_owed, .rsp_verify_owed,
        .rsp_data_fenced, .rsp_read_revoked, .rsp_write_grant_live, .rsp_host_visible, .rsp_tmem_live,
        .rsp_reuse, .rsp_reset_required, .rsp_ownership_known, .rsp_cleanup_fault
    );

    assign exact_receipt = rsp_valid
        && {rsp_epoch,rsp_prepare,rsp_source_tag,rsp_desc,rsp_write_tag,rsp_read_tag,rsp_destination}
            === {EPOCH,PREPARE,8'h72,DESC,WRITE,READ,BASE}
        && {rsp_op,rsp_read_status,rsp_installed,rsp_revoked,rsp_cfg_owed,rsp_guard_owed,rsp_verify_owed}
            === {2'd0,3'd5,2'b11,10'd0}
        && {rsp_data_fenced,rsp_read_revoked,rsp_write_grant_live,rsp_host_visible,rsp_tmem_live,
            rsp_reuse,rsp_reset_required,rsp_ownership_known,rsp_cleanup_fault} === 9'b111010110;
endmodule
