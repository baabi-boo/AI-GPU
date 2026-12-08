// SPDX-License-Identifier: Apache-2.0
//
// Public handshake harness for four physical RS codeword lanes. Projections
// are passive: no synthetic response, ownership bit, or READY is driven
// inside the router, guard, codec, scheduler, or serialized channel.
module tb_hbm3e_banked_guarded_rs_codeword_top (
    input  wire clk, reset,
    input  wire media_format_valid,
    output wire media_format_ready,
    input  wire [1:0] media_format,
    output wire [1:0] storage_format,
    output wire media_open, media_format_fault,

    input wire [5:0] req_valid,
    output wire [5:0] req_ready,
    input wire [1:0] req_op [6],
    input wire [25:0] req_beat [6],
    input wire [7:0] req_tag [6],
    input wire [511:0] req_data [6],
    input wire [63:0] req_strobe [6],
    output wire [5:0] rsp_valid,
    input wire [5:0] rsp_ready,
    output wire [1:0] rsp_op [6],
    output wire [7:0] rsp_tag [6],
    output wire [511:0] rsp_data [6],
    output wire [5:0] rsp_corrected, rsp_error,

    output wire [3:0] phy_cmd_valid,
    input wire [3:0] phy_cmd_ready,
    output wire [2:0] phy_cmd_op [4], phy_cmd_bank [4],
    output wire [14:0] phy_cmd_row [4],
    output wire [5:0] phy_cmd_col [4],
    output wire [7:0] phy_cmd_token [4],
    output wire [575:0] phy_cmd_wcode [4],
    input wire [3:0] phy_cpl_valid,
    output wire [3:0] phy_cpl_ready,
    input wire [3:0] phy_cpl_write,
    input wire [7:0] phy_cpl_token [4],
    input wire [575:0] phy_cpl_rcode [4],
    input wire [3:0] phy_cpl_error,
    output wire [3:0] refresh_overdue, phy_protocol_fault, lane_guard_protocol_fault,
    output wire [5:0] router_protocol_fault,
    output wire guard_protocol_fault,

    output wire [5:0] guard_fire [4],
    output wire [1:0] guard_op [4][6],
    output wire [23:0] guard_beat [4][6],
    output wire [7:0] guard_tag [4][6],
    output wire [3:0] native_req_valid, native_req_ready, native_req_write,
    output wire [23:0] native_req_beat [4],
    output wire [7:0] native_req_tag [4],
    output wire [511:0] native_req_data [4],
    output wire [3:0] native_rsp_valid, native_rsp_ready, native_rsp_write,
    output wire [7:0] native_rsp_tag [4],
    output wire [511:0] native_rsp_data [4],
    output wire [3:0] native_rsp_corrected, native_rsp_error
);
    VX_hbm3e_banked_guarded_rs_codeword_top #(.CLIENTS(6), .CLIENT_TAG_BITS(8), .GUARD_DEPTH(4)) u_dut (
        .clk, .reset, .media_format_valid, .media_format_ready, .media_format,
        .storage_format, .media_open, .media_format_fault,
        .req_valid, .req_ready, .req_op, .req_beat, .req_tag, .req_data, .req_strobe,
        .rsp_valid, .rsp_ready, .rsp_op, .rsp_tag, .rsp_data, .rsp_corrected, .rsp_error,
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
        .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_write,
        .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue, .phy_protocol_fault,
        .lane_guard_protocol_fault, .router_protocol_fault, .guard_protocol_fault
    );
    for (genvar lane = 0; lane < 4; ++lane) begin : g_audit
        assign guard_fire[lane] = u_dut.g_lane[lane].u_guard.req_valid & u_dut.g_lane[lane].u_guard.req_ready;
        for (genvar c = 0; c < 6; ++c) begin : g_client
            assign guard_op[lane][c] = u_dut.g_lane[lane].u_guard.req_op[c];
            assign guard_beat[lane][c] = u_dut.g_lane[lane].u_guard.req_beat[c];
            assign guard_tag[lane][c] = u_dut.g_lane[lane].u_guard.req_tag[c];
        end
        assign native_req_valid[lane] = u_dut.g_lane[lane].native_req_valid;
        assign native_req_ready[lane] = u_dut.g_lane[lane].native_req_ready;
        assign native_req_write[lane] = u_dut.g_lane[lane].native_req_write;
        assign native_req_beat[lane] = u_dut.g_lane[lane].native_req_beat;
        assign native_req_tag[lane] = u_dut.g_lane[lane].native_req_tag;
        assign native_req_data[lane] = u_dut.g_lane[lane].native_req_data;
        assign native_rsp_valid[lane] = u_dut.g_lane[lane].native_rsp_valid;
        assign native_rsp_ready[lane] = u_dut.g_lane[lane].native_rsp_ready;
        assign native_rsp_write[lane] = u_dut.g_lane[lane].native_rsp_write;
        assign native_rsp_tag[lane] = u_dut.g_lane[lane].native_rsp_tag;
        assign native_rsp_data[lane] = u_dut.g_lane[lane].native_rsp_data;
        assign native_rsp_corrected[lane] = u_dut.g_lane[lane].native_rsp_corrected;
        assign native_rsp_error[lane] = u_dut.g_lane[lane].native_rsp_error;
    end
endmodule
