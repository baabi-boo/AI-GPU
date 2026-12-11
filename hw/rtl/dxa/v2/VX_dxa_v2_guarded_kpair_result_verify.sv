// SPDX-License-Identifier: Apache-2.0

// P162 optional post-write verify companion. The frozen P161 continues to
// drive clients 0..2 of the same stock backend. This block only observes its
// actual handshakes and drives the isolated fourth, read-only window client.
module VX_dxa_v2_guarded_kpair_result_verify
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;
#(
    parameter integer HBM_ADDR_WIDTH = 25,
    parameter integer GUARD_TAG_BITS = 8,
    parameter bit REVOKE_VERIFY_WINDOW = 1'b0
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
    input  wire guard_rsp_corrected, guard_rsp_error
);
    wire unused_read_cfg_pay;
    wire [1:0] unused_read_cfg_status;
    wire [7:0] unused_read_cfg_tag;
    wire [31:0] unused_read_cfg_epoch;
    wire [63:0] unused_read_cfg_base, unused_read_cfg_end;
    wire unused_write_close_seen;
    wire unused_host_valid, unused_host_fault;
    wire [31:0] unused_host_epoch;
    wire [TCU_V2_DESC_ID_W-1:0] unused_host_desc;
    wire [7:0] unused_host_export_tag, unused_host_verify_tag;
    wire [63:0] unused_host_dst;
    wire [511:0] unused_host_payload;
    VX_dxa_v2_guarded_kpair_result_verify_core #(.HBM_ADDR_WIDTH(HBM_ADDR_WIDTH), .GUARD_TAG_BITS(GUARD_TAG_BITS), .REVOKE_VERIFY_WINDOW(REVOKE_VERIFY_WINDOW)) core (
        .clk, .reset, .old_transport_fault, .p161_auth_valid,
        .p161_auth_ready, .p161_auth_epoch, .p161_auth_base, .p161_auth_end,
        .p161_auth_rsp_valid, .p161_auth_rsp_ready, .p161_auth_rsp_epoch, .p161_auth_rsp_tag,
        .p161_auth_rsp_status, .p161_auth_rsp_cfg_paid, .p161_auth_rsp_cfg_status, .p161_dest_grant_live,
        .p161_export_cmd_valid, .p161_export_cmd_ready, .p161_export_cmd_epoch, .p161_export_cmd_desc_id,
        .p161_export_cmd_tag, .p161_export_cmd_dst, .p161_export_rsp_valid, .p161_export_rsp_ready,
        .p161_export_rsp_epoch, .p161_export_rsp_desc_id, .p161_export_rsp_tag, .p161_export_rsp_dst,
        .p161_export_rsp_status, .p161_export_rsp_verified_bytes, .p161_export_rsp_read_paid, .p161_export_rsp_read_status,
        .p161_export_rsp_ld_paid, .p161_export_rsp_ld_status, .p161_export_rsp_ld_lane_mask, .p161_export_rsp_ld_ecc_ce,
        .p161_export_rsp_ld_ecc_ue, .p161_export_rsp_write_paid, .p161_export_rsp_write_status, .p161_export_rsp_write_error,
        .p161_export_rsp_write_corrected, .p161_guard_req_valid, .p161_guard_req_ready, .p161_guard_req_op,
        .p161_guard_req_beat, .p161_guard_req_tag, .p161_guard_req_data, .p161_guard_req_strobe,
        .p161_guard_rsp_valid, .p161_guard_rsp_ready, .p161_guard_rsp_op, .p161_guard_rsp_tag,
        .p161_guard_rsp_data, .p161_guard_rsp_corrected, .p161_guard_rsp_error, .verify_cmd_valid,
        .verify_cmd_ready, .verify_cmd_epoch, .verify_cmd_desc_id, .verify_cmd_export_tag,
        .verify_cmd_tag, .verify_cmd_dst, .cfg_terminal_allow, .read_terminal_allow,
        .verify_rsp_valid, .verify_rsp_ready, .verify_rsp_epoch, .verify_rsp_desc_id,
        .verify_rsp_export_tag, .verify_rsp_tag, .verify_rsp_dst, .verify_rsp_status,
        .verify_rsp_verified_bytes, .verify_rsp_cfg_paid, .verify_rsp_cfg_status, .verify_rsp_read_paid,
        .verify_rsp_read_status, .verify_rsp_read_error, .verify_rsp_read_corrected, .busy,
        .parked, .protocol_fault, .guard_req_valid, .guard_req_ready,
        .guard_req_op, .guard_req_beat, .guard_req_tag, .guard_req_data,
        .guard_req_strobe, .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op,
        .guard_rsp_tag, .guard_rsp_data, .guard_rsp_corrected, .guard_rsp_error,
        .actual_write_close_cfg_pay(1'b0), .actual_write_close_epoch(32'b0), .actual_write_close_base(64'b0), .actual_write_close_end(64'b0),
        .actual_verify_cfg_pay(unused_read_cfg_pay), .actual_verify_cfg_status(unused_read_cfg_status),
        .actual_verify_cfg_tag(unused_read_cfg_tag), .actual_verify_cfg_epoch(unused_read_cfg_epoch),
        .actual_verify_cfg_base(unused_read_cfg_base), .actual_verify_cfg_end(unused_read_cfg_end),
        .write_close_seen(unused_write_close_seen),
        .host_result_valid(unused_host_valid), .host_result_ready(1'b0),
        .host_result_epoch(unused_host_epoch), .host_result_desc_id(unused_host_desc),
        .host_result_export_tag(unused_host_export_tag), .host_result_verify_tag(unused_host_verify_tag),
        .host_result_dst(unused_host_dst), .host_result_payload(unused_host_payload),
        .host_result_protocol_fault(unused_host_fault)
    );
endmodule
