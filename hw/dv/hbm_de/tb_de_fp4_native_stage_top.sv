// SPDX-License-Identifier: Apache-2.0
// Test-only attachment of all AF4S clients to the exact shared HBM path.
module tb_de_fp4_native_stage_top (
    input  wire clk,
    input  wire reset,
    input  wire cmd_valid,
    output wire cmd_ready,
    input  wire [30:0] cmd_source_base,
    input  wire [31:0] cmd_input_bytes,
    input  wire [15:0] cmd_blocks,
    input  wire [30:0] cmd_weight_base,
    input  wire [30:0] cmd_scale_base,
    output wire rsp_valid,
    input  wire rsp_ready,
    output wire [3:0] rsp_error,
    output wire [15:0] rsp_blocks,
    output wire [31:0] rsp_weight_bytes,
    output wire [31:0] rsp_scale_bytes,
    output wire rsp_source_corrected,
    output wire [2:0] guard_accept,
    output wire [1:0] phy_cmd_valid,
    input  wire [1:0] phy_cmd_ready,
    output wire [2:0] phy_cmd_op [2],
    output wire [2:0] phy_cmd_bank [2],
    output wire [14:0] phy_cmd_row [2],
    output wire [5:0] phy_cmd_col [2],
    output wire [5:0] phy_cmd_token [2],
    output wire [575:0] phy_cmd_wcode [2],
    input  wire [1:0] phy_cpl_valid,
    output wire [1:0] phy_cpl_ready,
    input  wire [5:0] phy_cpl_token [2],
    input  wire [575:0] phy_cpl_rcode [2],
    input  wire [1:0] phy_cpl_error,
    output wire [1:0] refresh_overdue,
    output wire [1:0] phy_protocol_fault,
    output wire guard_protocol_fault
);
    wire [2:0] req_valid, req_ready, rsp_valid_client, rsp_ready_client, rsp_corrected, rsp_error_client;
    wire [1:0] req_op [3], rsp_op [3];
    wire [24:0] req_beat [3];
    wire [7:0] req_tag [3], rsp_tag [3];
    wire [511:0] req_data [3], rsp_data [3];
    wire [63:0] req_strobe [3];
    assign guard_accept = req_valid & req_ready;

    VX_de_fp4_native_stage u_load (
        .clk, .reset, .cmd_valid, .cmd_ready, .cmd_source_base, .cmd_input_bytes, .cmd_blocks,
        .cmd_weight_base, .cmd_scale_base, .rsp_valid, .rsp_ready, .rsp_error,
        .rsp_blocks, .rsp_weight_bytes, .rsp_scale_bytes, .rsp_source_corrected,
        .guard_req_valid(req_valid), .guard_req_ready(req_ready), .guard_req_op(req_op), .guard_req_beat(req_beat),
        .guard_req_tag(req_tag), .guard_req_data(req_data), .guard_req_strobe(req_strobe),
        .guard_rsp_valid(rsp_valid_client), .guard_rsp_ready(rsp_ready_client), .guard_rsp_op(rsp_op),
        .guard_rsp_tag(rsp_tag), .guard_rsp_data(rsp_data), .guard_rsp_corrected(rsp_corrected),
        .guard_rsp_error(rsp_error_client)
    );

    VX_hbm3e_guarded_top u_hbm (
        .clk, .reset, .req_valid, .req_ready, .req_op, .req_beat, .req_tag, .req_data, .req_strobe,
        .rsp_valid(rsp_valid_client), .rsp_ready(rsp_ready_client), .rsp_op, .rsp_tag, .rsp_data, .rsp_corrected,
        .rsp_error(rsp_error_client), .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row,
        .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token,
        .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault
    );
endmodule
