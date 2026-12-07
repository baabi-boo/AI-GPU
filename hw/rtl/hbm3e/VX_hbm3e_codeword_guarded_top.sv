// SPDX-License-Identifier: Apache-2.0
//
// Opt-in normal guarded HBM path. One shared guard owns byte merging,
// same-beat ordering and client completions. The existing two-channel
// array owns the full-beat storage format, command timing and codec IO.
// This is not wired into the default native controller or a physical PHY.
module VX_hbm3e_codeword_guarded_top #(
    parameter integer ECC_FORMAT = 0,
    parameter integer CLIENTS = 3,
    parameter integer CLIENT_TAG_BITS = 8,
    parameter integer GUARD_DEPTH = 4
) (
    input  wire                      clk,
    input  wire                      reset,
    output wire [1:0]                storage_format,

    input  wire [CLIENTS-1:0]        req_valid,
    output wire [CLIENTS-1:0]        req_ready,
    input  wire [1:0]                req_op [CLIENTS],
    input  wire [24:0]               req_beat [CLIENTS],
    input  wire [CLIENT_TAG_BITS-1:0] req_tag [CLIENTS],
    input  wire [511:0]              req_data [CLIENTS],
    input  wire [63:0]               req_strobe [CLIENTS],
    output wire [CLIENTS-1:0]        rsp_valid,
    input  wire [CLIENTS-1:0]        rsp_ready,
    output wire [1:0]                rsp_op [CLIENTS],
    output wire [CLIENT_TAG_BITS-1:0] rsp_tag [CLIENTS],
    output wire [511:0]              rsp_data [CLIENTS],
    output wire [CLIENTS-1:0]        rsp_corrected,
    output wire [CLIENTS-1:0]        rsp_error,

    output wire [1:0]               phy_cmd_valid,
    input  wire [1:0]               phy_cmd_ready,
    output wire [2:0]               phy_cmd_op [2],
    output wire [2:0]               phy_cmd_bank [2],
    output wire [14:0]              phy_cmd_row [2],
    output wire [5:0]               phy_cmd_col [2],
    output wire [7:0]               phy_cmd_token [2],
    output wire [575:0]             phy_cmd_wcode [2],
    input  wire [1:0]               phy_cpl_valid,
    output wire [1:0]               phy_cpl_ready,
    input  wire [1:0]               phy_cpl_write,
    input  wire [7:0]               phy_cpl_token [2],
    input  wire [575:0]             phy_cpl_rcode [2],
    input  wire [1:0]               phy_cpl_error,
    output wire [1:0]               refresh_overdue,
    output wire [1:0]               phy_protocol_fault,
    output wire                     guard_protocol_fault
);
    wire native_req_valid, native_req_ready, native_req_write;
    wire [24:0] native_req_beat;
    wire [7:0] native_req_tag, native_rsp_tag;
    wire [511:0] native_req_data, native_rsp_data;
    wire native_rsp_valid, native_rsp_ready, native_rsp_write, native_rsp_corrected, native_rsp_error;
    // The array reports reserved format 3 when a configuration cannot
    // take native work. Do not admit even local operations in that mode.
    wire [CLIENTS-1:0] qualified_req_valid = storage_format == 2'd3 ? '0 : req_valid;

    VX_hbm3e_beat_guard #(
        .CLIENTS(CLIENTS), .ADDR_BITS(25), .DATA_BITS(512),
        .CLIENT_TAG_BITS(CLIENT_TAG_BITS), .NATIVE_TAG_BITS(8), .DEPTH(GUARD_DEPTH)
    ) u_guard (
        .clk, .reset,
        .req_valid(qualified_req_valid), .req_ready, .req_op, .req_beat, .req_tag, .req_data, .req_strobe,
        .rsp_valid, .rsp_ready, .rsp_op, .rsp_tag, .rsp_data, .rsp_corrected, .rsp_error,
        .native_req_valid, .native_req_ready, .native_req_write, .native_req_beat, .native_req_tag, .native_req_data,
        .native_rsp_valid, .native_rsp_ready, .native_rsp_write, .native_rsp_tag, .native_rsp_data,
        .native_rsp_corrected, .native_rsp_error, .protocol_fault(guard_protocol_fault)
    );

    VX_hbm3e_codeword_array #(.ECC_FORMAT(ECC_FORMAT)) u_array (
        .clk, .reset, .storage_format,
        .req_valid(native_req_valid), .req_ready(native_req_ready),
        .req_write(native_req_write), .req_addr(native_req_beat), .req_tag(native_req_tag), .req_wdata(native_req_data),
        .rsp_valid(native_rsp_valid), .rsp_ready(native_rsp_ready),
        .rsp_write(native_rsp_write), .rsp_tag(native_rsp_tag), .rsp_rdata(native_rsp_data),
        .rsp_corrected(native_rsp_corrected), .rsp_error(native_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col, .phy_cmd_token,
        .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_write, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error,
        .refresh_overdue, .phy_protocol_fault
    );
endmodule
