// SPDX-License-Identifier: Apache-2.0
//
// Native capacity witness. Both selectable modes use real guard/controller
// handshakes. The test-only projections do not drive either product.
module tb_hbm3e_banked_guard_capacity_top #(
    parameter bit SHARED_CONTROL = 1'b0
) (
    input  wire         clk,
    input  wire         reset,
    output wire         shared_control,
    input  wire [3:0]   req_valid,
    output wire [3:0]   req_ready,
    input  wire [1:0]   req_op [4],
    input  wire [25:0]  req_beat [4],
    input  wire [7:0]   req_tag [4],
    input  wire [511:0] req_data [4],
    input  wire [63:0]  req_strobe [4],
    output wire [3:0]   rsp_valid,
    input  wire [3:0]   rsp_ready,
    output wire [1:0]   rsp_op [4],
    output wire [7:0]   rsp_tag [4],
    output wire [511:0] rsp_data [4],
    output wire [3:0]   rsp_corrected,
    output wire [3:0]   rsp_error,

    output wire [3:0]   phy_cmd_valid,
    input  wire [3:0]   phy_cmd_ready,
    output wire [2:0]   phy_cmd_op [4],
    output wire [2:0]   phy_cmd_bank [4],
    output wire [14:0]  phy_cmd_row [4],
    output wire [5:0]   phy_cmd_col [4],
    output wire [3:0]   phy_cmd_token [4],
    output wire [575:0] phy_cmd_wcode [4],
    input  wire [3:0]   phy_cpl_valid,
    output wire [3:0]   phy_cpl_ready,
    input  wire [3:0]   phy_cpl_token [4],
    input  wire [575:0] phy_cpl_rcode [4],
    input  wire [3:0]   phy_cpl_error,
    output wire [3:0]   refresh_overdue,
    output wire [3:0]   phy_protocol_fault,
    output wire         guard_protocol_fault,

    // Passive lane projections of actual guard-to-controller interfaces.
    output wire [3:0]   native_req_valid,
    output wire [3:0]   native_req_ready,
    output wire [3:0]   native_req_write,
    output wire [23:0]  native_req_local [4],
    output wire [7:0]   native_req_tag [4],
    output wire [511:0] native_req_data [4],
    output wire [3:0]   native_rsp_valid,
    output wire [3:0]   native_rsp_ready,
    output wire [3:0]   native_rsp_write,
    output wire [7:0]   native_rsp_tag [4],
    output wire [511:0] native_rsp_data [4],
    output wire [3:0]   native_rsp_corrected,
    output wire [3:0]   native_rsp_error
);
    assign shared_control = SHARED_CONTROL;

    if (SHARED_CONTROL) begin : g_shared
        VX_hbm3e_guarded_top #(.CLIENTS(4), .CHANNELS(4), .CHANNEL_SLOTS(1)) u_dut (
            .clk, .reset, .req_valid, .req_ready, .req_op, .req_beat, .req_tag, .req_data, .req_strobe,
            .rsp_valid, .rsp_ready, .rsp_op, .rsp_tag, .rsp_data, .rsp_corrected, .rsp_error,
            .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
            .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token,
            .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault
        );
        for (genvar l = 0; l < 4; ++l) begin : g_audit
            wire request_lane = u_dut.native_req_beat[1:0] == 2'(l);
            wire response_lane = u_dut.u_controller.rsp_channel == 2'(l);
            assign native_req_valid[l] = request_lane && u_dut.native_req_valid;
            assign native_req_ready[l] = request_lane && u_dut.native_req_ready;
            assign native_req_write[l] = u_dut.native_req_write;
            assign native_req_local[l] = u_dut.native_req_beat[25:2];
            assign native_req_tag[l] = u_dut.native_req_tag;
            assign native_req_data[l] = u_dut.native_req_data;
            assign native_rsp_valid[l] = response_lane && u_dut.native_rsp_valid;
            assign native_rsp_ready[l] = response_lane && u_dut.native_rsp_ready;
            assign native_rsp_write[l] = u_dut.native_rsp_write;
            assign native_rsp_tag[l] = u_dut.native_rsp_tag;
            assign native_rsp_data[l] = u_dut.native_rsp_data;
            assign native_rsp_corrected[l] = u_dut.native_rsp_corrected;
            assign native_rsp_error[l] = u_dut.native_rsp_error;
        end
    end else begin : g_banked
        wire product_guard_fault;
        wire [3:0] lane_guard_fault, router_fault;
        assign guard_protocol_fault = product_guard_fault || (|lane_guard_fault) || (|router_fault);
        VX_hbm3e_banked_guarded_top #(.CLIENTS(4), .CHANNELS(4), .CHANNEL_SLOTS(1)) u_dut (
            .clk, .reset, .req_valid, .req_ready, .req_op, .req_beat, .req_tag, .req_data, .req_strobe,
            .rsp_valid, .rsp_ready, .rsp_op, .rsp_tag, .rsp_data, .rsp_corrected, .rsp_error,
            .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
            .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token,
            .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue, .phy_protocol_fault,
            .guard_protocol_fault(product_guard_fault), .lane_guard_protocol_fault(lane_guard_fault),
            .router_protocol_fault(router_fault)
        );
        for (genvar l = 0; l < 4; ++l) begin : g_audit
            assign native_req_valid[l] = u_dut.g_lane[l].u_guarded.native_req_valid;
            assign native_req_ready[l] = u_dut.g_lane[l].u_guarded.native_req_ready;
            assign native_req_write[l] = u_dut.g_lane[l].u_guarded.native_req_write;
            assign native_req_local[l] = u_dut.g_lane[l].u_guarded.native_req_beat;
            assign native_req_tag[l] = u_dut.g_lane[l].u_guarded.native_req_tag;
            assign native_req_data[l] = u_dut.g_lane[l].u_guarded.native_req_data;
            assign native_rsp_valid[l] = u_dut.g_lane[l].u_guarded.native_rsp_valid;
            assign native_rsp_ready[l] = u_dut.g_lane[l].u_guarded.native_rsp_ready;
            assign native_rsp_write[l] = u_dut.g_lane[l].u_guarded.native_rsp_write;
            assign native_rsp_tag[l] = u_dut.g_lane[l].u_guarded.native_rsp_tag;
            assign native_rsp_data[l] = u_dut.g_lane[l].u_guarded.native_rsp_data;
            assign native_rsp_corrected[l] = u_dut.g_lane[l].u_guarded.native_rsp_corrected;
            assign native_rsp_error[l] = u_dut.g_lane[l].u_guarded.native_rsp_error;
        end
    end
endmodule
