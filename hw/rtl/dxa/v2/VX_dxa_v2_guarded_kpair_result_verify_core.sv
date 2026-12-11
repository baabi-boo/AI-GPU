// SPDX-License-Identifier: Apache-2.0

// P162 optional post-write verify companion. The frozen P161 continues to
// drive clients 0..2 of the same stock backend. This block only observes its
// actual handshakes and drives the isolated fourth, read-only window client.
module VX_dxa_v2_guarded_kpair_result_verify_core
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;
#(
    parameter integer HBM_ADDR_WIDTH = 25,
    parameter integer GUARD_TAG_BITS = 8,
    parameter bit REVOKE_VERIFY_WINDOW = 1'b0,
    parameter bit TRACK_VERIFIED_WRITE_CLOSE = 1'b0,
    parameter bit ENABLE_HOST_RESULT = 1'b0,
    localparam integer WINDOW_BITS = HBM_ADDR_WIDTH + 7
) (
    input  wire clk,
    input  wire reset,
    input  wire old_transport_fault,
    input  wire p161_auth_valid, p161_auth_ready,
    input  wire [31:0] p161_auth_epoch,
    input  wire [63:0] p161_auth_base, p161_auth_end,
    input  wire p161_auth_rsp_valid, p161_auth_rsp_ready,
    input  wire [31:0] p161_auth_rsp_epoch,
    input  wire [7:0] p161_auth_rsp_tag,
    input  wire [1:0] p161_auth_rsp_status,
    input  wire p161_auth_rsp_cfg_paid,
    input  wire [1:0] p161_auth_rsp_cfg_status,
    input  wire p161_dest_grant_live,

    input  wire p161_export_cmd_valid, p161_export_cmd_ready,
    input  wire [31:0] p161_export_cmd_epoch,
    input  wire [TCU_V2_DESC_ID_W-1:0] p161_export_cmd_desc_id,
    input  wire [7:0] p161_export_cmd_tag,
    input  wire [63:0] p161_export_cmd_dst,
    input  wire p161_export_rsp_valid, p161_export_rsp_ready,
    input  wire [31:0] p161_export_rsp_epoch,
    input  wire [TCU_V2_DESC_ID_W-1:0] p161_export_rsp_desc_id,
    input  wire [7:0] p161_export_rsp_tag,
    input  wire [63:0] p161_export_rsp_dst,
    input  wire [2:0] p161_export_rsp_status,
    input  wire [6:0] p161_export_rsp_verified_bytes,
    input  wire p161_export_rsp_read_paid,
    input  wire [1:0] p161_export_rsp_read_status,
    input  wire p161_export_rsp_ld_paid,
    input  wire tmem_status_e p161_export_rsp_ld_status,
    input  wire [7:0] p161_export_rsp_ld_lane_mask,
    input  wire p161_export_rsp_ld_ecc_ce, p161_export_rsp_ld_ecc_ue,
    input  wire p161_export_rsp_write_paid,
    input  wire [2:0] p161_export_rsp_write_status,
    input  wire p161_export_rsp_write_error, p161_export_rsp_write_corrected,

    input  wire p161_guard_req_valid, p161_guard_req_ready,
    input  wire [1:0] p161_guard_req_op,
    input  wire [HBM_ADDR_WIDTH-1:0] p161_guard_req_beat,
    input  wire [GUARD_TAG_BITS-1:0] p161_guard_req_tag,
    input  wire [511:0] p161_guard_req_data,
    input  wire [63:0] p161_guard_req_strobe,
    input  wire p161_guard_rsp_valid, p161_guard_rsp_ready,
    input  wire [1:0] p161_guard_rsp_op,
    input  wire [GUARD_TAG_BITS-1:0] p161_guard_rsp_tag,
    input  wire [511:0] p161_guard_rsp_data,
    input  wire p161_guard_rsp_corrected, p161_guard_rsp_error,

    input  wire verify_cmd_valid,
    output wire verify_cmd_ready,
    input  wire [31:0] verify_cmd_epoch,
    input  wire [TCU_V2_DESC_ID_W-1:0] verify_cmd_desc_id,
    input  wire [7:0] verify_cmd_export_tag, verify_cmd_tag,
    input  wire [63:0] verify_cmd_dst,
    input  wire cfg_terminal_allow, read_terminal_allow,
    output wire verify_rsp_valid,
    input  wire verify_rsp_ready,
    output wire [31:0] verify_rsp_epoch,
    output wire [TCU_V2_DESC_ID_W-1:0] verify_rsp_desc_id,
    output wire [7:0] verify_rsp_export_tag, verify_rsp_tag,
    output wire [63:0] verify_rsp_dst,
    output wire [2:0] verify_rsp_status,
    output wire [6:0] verify_rsp_verified_bytes,
    output wire verify_rsp_cfg_paid,
    output wire [1:0] verify_rsp_cfg_status,
    output wire verify_rsp_read_paid,
    output wire [2:0] verify_rsp_read_status,
    output wire verify_rsp_read_error, verify_rsp_read_corrected,
    output wire busy, parked, protocol_fault,

    output wire guard_req_valid,
    input  wire guard_req_ready,
    output wire [1:0] guard_req_op,
    output wire [HBM_ADDR_WIDTH-1:0] guard_req_beat,
    output wire [GUARD_TAG_BITS-1:0] guard_req_tag,
    output wire [511:0] guard_req_data,
    output wire [63:0] guard_req_strobe,
    input  wire guard_rsp_valid,
    output wire guard_rsp_ready,
    input  wire [1:0] guard_rsp_op,
    input  wire [GUARD_TAG_BITS-1:0] guard_rsp_tag,
    input  wire [511:0] guard_rsp_data,
    input  wire guard_rsp_corrected, guard_rsp_error,
    input  wire actual_write_close_cfg_pay,
    input  wire [31:0] actual_write_close_epoch,
    input  wire [63:0] actual_write_close_base, actual_write_close_end,
    output wire write_close_seen,

    output wire host_result_valid,
    input  wire host_result_ready,
    output wire [31:0] host_result_epoch,
    output wire [TCU_V2_DESC_ID_W-1:0] host_result_desc_id,
    output wire [7:0] host_result_export_tag, host_result_verify_tag,
    output wire [63:0] host_result_dst,
    output wire [511:0] host_result_payload,
    output wire host_result_protocol_fault,
    // Passive native read-window CONFIG payments; never drive a grant.
    output wire actual_verify_cfg_pay,
    output wire [1:0] actual_verify_cfg_status,
    output wire [7:0] actual_verify_cfg_tag,
    output wire [31:0] actual_verify_cfg_epoch,
    output wire [63:0] actual_verify_cfg_base, actual_verify_cfg_end
);
    if (ENABLE_HOST_RESULT && !TRACK_VERIFIED_WRITE_CLOSE) begin : g_bad_host_result_scope
        initial $fatal(1, "host result requires the exact stock write authorization close");
    end
    wire dest_grant_live, witness_fault;
    wire [31:0] dest_grant_epoch;
    wire [63:0] dest_grant_base, dest_grant_end;
    wire cfg_valid, cfg_ready, cfg_enable, cfg_allow_read, cfg_allow_write;
    wire [WINDOW_BITS-1:0] cfg_window_base, cfg_window_end;
    wire [7:0] cfg_tag, cfg_rsp_tag;
    wire cfg_rsp_valid, cfg_rsp_ready;
    wire [1:0] cfg_rsp_status;
    wire client_req_valid, client_req_ready, client_rsp_valid, client_rsp_ready;
    wire [1:0] client_req_op, client_rsp_op;
    wire [HBM_ADDR_WIDTH-1:0] client_req_beat;
    wire [GUARD_TAG_BITS-1:0] client_req_tag, client_rsp_tag;
    wire [511:0] client_req_data, client_rsp_data;
    wire [63:0] client_req_strobe;
    wire [2:0] client_rsp_status;
    wire client_rsp_error, client_rsp_corrected, window_fault;

    // The first verifier owns both sides of this exact matching native
    // receipt. Its write-grant witness supplies the identity that covered the
    // installed read window; the primary write grant remains live at its read revoke.
    assign actual_verify_cfg_pay = reset===1'b0 && cfg_rsp_valid===1'b1 && cfg_rsp_ready===1'b1;
    assign actual_verify_cfg_status = actual_verify_cfg_pay ? cfg_rsp_status : '0;
    assign actual_verify_cfg_tag = actual_verify_cfg_pay ? cfg_rsp_tag : '0;
    assign actual_verify_cfg_epoch = actual_verify_cfg_pay ? dest_grant_epoch : '0;
    assign actual_verify_cfg_base = actual_verify_cfg_pay ? dest_grant_base : '0;
    assign actual_verify_cfg_end = actual_verify_cfg_pay ? dest_grant_end : '0;

    VX_dxa_v2_p161_write_authority_witness_core #(.HBM_ADDR_WIDTH(HBM_ADDR_WIDTH), .ALLOW_VERIFIED_CLOSE(TRACK_VERIFIED_WRITE_CLOSE)) u_witness (
        .clk, .reset, .independent_fault(old_transport_fault),
        .p161_auth_fire(p161_auth_valid && p161_auth_ready), .p161_auth_epoch, .p161_auth_base, .p161_auth_end,
        .p161_auth_report_fire(p161_auth_rsp_valid && p161_auth_rsp_ready),
        .p161_auth_report_epoch(p161_auth_rsp_epoch), .p161_auth_report_tag(p161_auth_rsp_tag),
        .p161_auth_report_status(p161_auth_rsp_status), .p161_auth_report_cfg_paid(p161_auth_rsp_cfg_paid),
        .p161_auth_report_cfg_status(p161_auth_rsp_cfg_status), .p161_grant_live(p161_dest_grant_live),
        .witnessed_grant_live(dest_grant_live), .witnessed_grant_epoch(dest_grant_epoch),
        .witnessed_grant_base(dest_grant_base), .witnessed_grant_end(dest_grant_end),
        .protocol_fault(witness_fault),
        .actual_close_cfg_pay(actual_write_close_cfg_pay),
        .actual_close_epoch(actual_write_close_epoch), .actual_close_base(actual_write_close_base),
        .actual_close_end(actual_write_close_end), .write_close_seen
    );

    VX_hbm3e_guarded_window_port #(.ADDR_BITS(HBM_ADDR_WIDTH), .CLIENT_TAG_BITS(GUARD_TAG_BITS)) u_window (
        .clk, .reset, .cfg_valid, .cfg_ready, .cfg_enable, .cfg_allow_read, .cfg_allow_write,
        .cfg_window_base, .cfg_window_end, .cfg_tag, .cfg_rsp_valid, .cfg_rsp_ready, .cfg_rsp_tag, .cfg_rsp_status,
        .client_req_valid, .client_req_ready, .client_req_op, .client_req_beat, .client_req_tag,
        .client_req_data, .client_req_strobe, .client_rsp_valid, .client_rsp_ready, .client_rsp_op,
        .client_rsp_tag, .client_rsp_data, .client_rsp_corrected, .client_rsp_error, .client_rsp_status,
        .guard_req_valid, .guard_req_ready, .guard_req_op, .guard_req_beat, .guard_req_tag,
        .guard_req_data, .guard_req_strobe, .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op,
        .guard_rsp_tag, .guard_rsp_data, .guard_rsp_corrected, .guard_rsp_error,
        .protocol_fault(window_fault)
    );

    VX_dxa_v2_guarded_kpair_result_verify_owner #(
        .HBM_ADDR_WIDTH(HBM_ADDR_WIDTH), .GUARD_TAG_BITS(GUARD_TAG_BITS),
        .REVOKE_VERIFY_WINDOW(REVOKE_VERIFY_WINDOW), .ENABLE_HOST_RESULT(ENABLE_HOST_RESULT)
    ) u_verify (
        .clk, .reset, .independent_fault(old_transport_fault || witness_fault || window_fault),
        .host_close_pay(actual_write_close_cfg_pay), .host_close_epoch(actual_write_close_epoch),
        .host_close_base(actual_write_close_base),
        .host_result_valid, .host_result_ready, .host_result_epoch, .host_result_desc_id,
        .host_result_export_tag, .host_result_verify_tag, .host_result_dst, .host_result_payload,
        .host_result_protocol_fault,
        .dest_grant_live, .dest_grant_epoch, .dest_grant_base, .dest_grant_end,
        .p161_cmd_fire(p161_export_cmd_valid && p161_export_cmd_ready),
        .p161_cmd_epoch(p161_export_cmd_epoch), .p161_cmd_desc_id(p161_export_cmd_desc_id),
        .p161_cmd_tag(p161_export_cmd_tag), .p161_cmd_dst(p161_export_cmd_dst),
        .p161_guard_req_fire(p161_guard_req_valid && p161_guard_req_ready),
        .p161_guard_req_op, .p161_guard_req_beat, .p161_guard_req_tag, .p161_guard_req_data, .p161_guard_req_strobe,
        .p161_guard_rsp_fire(p161_guard_rsp_valid && p161_guard_rsp_ready),
        .p161_guard_rsp_op, .p161_guard_rsp_tag, .p161_guard_rsp_data, .p161_guard_rsp_corrected, .p161_guard_rsp_error,
        .p161_result_fire(p161_export_rsp_valid && p161_export_rsp_ready),
        .p161_result_epoch(p161_export_rsp_epoch), .p161_result_desc_id(p161_export_rsp_desc_id),
        .p161_result_tag(p161_export_rsp_tag), .p161_result_dst(p161_export_rsp_dst),
        .p161_result_status(p161_export_rsp_status), .p161_result_verified_bytes(p161_export_rsp_verified_bytes),
        .p161_result_read_paid(p161_export_rsp_read_paid), .p161_result_read_status(p161_export_rsp_read_status),
        .p161_result_ld_paid(p161_export_rsp_ld_paid), .p161_result_ld_status(p161_export_rsp_ld_status),
        .p161_result_ld_lane_mask(p161_export_rsp_ld_lane_mask), .p161_result_ld_ecc_ce(p161_export_rsp_ld_ecc_ce),
        .p161_result_ld_ecc_ue(p161_export_rsp_ld_ecc_ue), .p161_result_write_paid(p161_export_rsp_write_paid),
        .p161_result_write_status(p161_export_rsp_write_status), .p161_result_write_error(p161_export_rsp_write_error),
        .p161_result_write_corrected(p161_export_rsp_write_corrected),
        .verify_cmd_valid, .verify_cmd_ready, .verify_cmd_epoch, .verify_cmd_desc_id,
        .verify_cmd_export_tag, .verify_cmd_tag, .verify_cmd_dst,
        .cfg_valid, .cfg_ready, .cfg_enable, .cfg_allow_read, .cfg_allow_write,
        .cfg_window_base, .cfg_window_end, .cfg_tag, .cfg_rsp_valid, .cfg_rsp_ready, .cfg_rsp_tag, .cfg_rsp_status,
        .cfg_terminal_allow,
        .client_req_valid, .client_req_ready, .client_req_op, .client_req_beat, .client_req_tag, .client_req_data,
        .client_req_strobe, .client_rsp_valid, .client_rsp_ready, .client_rsp_op, .client_rsp_tag,
        .client_rsp_data, .client_rsp_error, .client_rsp_corrected, .client_rsp_status, .read_terminal_allow,
        .verify_rsp_valid, .verify_rsp_ready, .verify_rsp_epoch, .verify_rsp_desc_id,
        .verify_rsp_export_tag, .verify_rsp_verify_tag(verify_rsp_tag), .verify_rsp_dst, .verify_rsp_status, .verify_rsp_verified_bytes,
        .verify_rsp_cfg_paid, .verify_rsp_cfg_status, .verify_rsp_read_paid, .verify_rsp_read_status,
        .verify_rsp_read_error, .verify_rsp_read_corrected, .busy, .parked, .protocol_fault
    );
endmodule
