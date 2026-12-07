// SPDX-License-Identifier: Apache-2.0
//
// Passive verification wrapper for the immutable guarded codeword DUT.
// The native observation pins never drive the DUT or its modeled PHY.
module tb_hbm3e_codeword_guarded_rs_scrub_retry_top (
    input  wire                      clk,
    input  wire                      reset,
    output wire [1:0]                storage_format,

    input  wire [2:0]        req_valid,
    output wire [2:0]        req_ready,
    input  wire [1:0]                req_op [3],
    input  wire [24:0]               req_beat [3],
    input  wire [7:0] req_tag [3],
    input  wire [511:0]              req_data [3],
    input  wire [63:0]               req_strobe [3],
    output wire [2:0]        rsp_valid,
    input  wire [2:0]        rsp_ready,
    output wire [1:0]                rsp_op [3],
    output wire [7:0] rsp_tag [3],
    output wire [511:0]              rsp_data [3],
    output wire [2:0]        rsp_corrected,
    output wire [2:0]        rsp_error,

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
    output wire                     guard_protocol_fault,

    output wire         native_req_valid,
    output wire         native_req_ready,
    output wire         native_req_write,
    output wire [24:0]  native_req_beat,
    output wire [7:0]   native_req_tag,
    output wire         native_rsp_valid,
    output wire         native_rsp_ready,
    output wire         native_rsp_write,
    output wire [7:0]   native_rsp_tag,
    output wire         native_rsp_corrected,
    output wire         native_rsp_error
);
    VX_hbm3e_codeword_guarded_top #(
        .ECC_FORMAT(1), .CLIENTS(3), .CLIENT_TAG_BITS(8), .GUARD_DEPTH(4)
    ) u_guarded (
        .clk, .reset, .storage_format, .req_valid, .req_ready,
        .req_op, .req_beat, .req_tag, .req_data, .req_strobe,
        .rsp_valid, .rsp_ready, .rsp_op, .rsp_tag, .rsp_data,
        .rsp_corrected, .rsp_error, .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op,
        .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode,
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_write, .phy_cpl_token, .phy_cpl_rcode,
        .phy_cpl_error, .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault
    );

    assign native_req_valid = u_guarded.native_req_valid;
    assign native_req_ready = u_guarded.native_req_ready;
    assign native_req_write = u_guarded.native_req_write;
    assign native_req_beat = u_guarded.native_req_beat;
    assign native_req_tag = u_guarded.native_req_tag;
    assign native_rsp_valid = u_guarded.native_rsp_valid;
    assign native_rsp_ready = u_guarded.native_rsp_ready;
    assign native_rsp_write = u_guarded.native_rsp_write;
    assign native_rsp_tag = u_guarded.native_rsp_tag;
    assign native_rsp_corrected = u_guarded.native_rsp_corrected;
    assign native_rsp_error = u_guarded.native_rsp_error;
endmodule
