// SPDX-License-Identifier: Apache-2.0
//
// Real two-slot readers feeding independent clients of one shared legacy
// SECDED beat guard and dual-channel controller. Every extra output is passive.
module tb_dxa_v2_hbm_two_slot_read_top (
    input  wire         clk,
    input  wire         reset,
    input  wire         req_valid,
    output wire         req_ready,
    input  wire [47:0]  req_addr,
    input  wire [1:0]   req_size,
    input  wire [7:0]   req_tag,
    output wire         rsp_valid,
    input  wire         rsp_ready,
    output wire [7:0]   rsp_tag,
    output wire [63:0]  rsp_data,
    output wire         rsp_corrected,
    output wire         rsp_error,
    output wire [1:0]   slot_busy,
    output wire [1:0]   guard_protocol_fault,
    output wire         backend_guard_protocol_fault,

    output wire [1:0]   child_req_valid,
    output wire [1:0]   child_req_ready,
    output wire [47:0]  child_req_addr [2],
    output wire [1:0]   child_req_size [2],
    output wire [1:0]   child_rsp_valid,
    output wire [1:0]   child_rsp_ready,
    output wire [63:0]  child_rsp_data [2],
    output wire [1:0]   child_rsp_corrected,
    output wire [1:0]   child_rsp_error,

    output wire [1:0]   guard_req_valid,
    output wire [1:0]   guard_req_ready,
    output wire [1:0]   guard_req_op [2],
    output wire [24:0]  guard_req_beat [2],
    output wire [7:0]   guard_req_tag [2],
    output wire [511:0] guard_req_data [2],
    output wire [63:0]  guard_req_strobe [2],
    output wire [1:0]   guard_rsp_valid,
    output wire [1:0]   guard_rsp_ready,
    output wire [1:0]   guard_rsp_op [2],
    output wire [7:0]   guard_rsp_tag [2],
    output wire [511:0] guard_rsp_data [2],
    output wire [1:0]   guard_rsp_corrected,
    output wire [1:0]   guard_rsp_error,

    output wire         native_req_valid,
    output wire         native_req_ready,
    output wire         native_req_write,
    output wire [24:0]  native_req_beat,
    output wire [7:0]   native_req_tag,
    output wire [511:0] native_req_data,
    output wire         native_rsp_valid,
    output wire         native_rsp_ready,
    output wire         native_rsp_write,
    output wire [7:0]   native_rsp_tag,
    output wire [511:0] native_rsp_data,
    output wire         native_rsp_corrected,
    output wire         native_rsp_error,

    output wire [1:0]   phy_cmd_valid,
    input  wire [1:0]   phy_cmd_ready,
    output wire [2:0]   phy_cmd_op [2],
    output wire [2:0]   phy_cmd_bank [2],
    output wire [14:0]  phy_cmd_row [2],
    output wire [5:0]   phy_cmd_col [2],
    output wire [5:0]   phy_cmd_token [2],
    output wire [575:0] phy_cmd_wcode [2],
    input  wire [1:0]   phy_cpl_valid,
    output wire [1:0]   phy_cpl_ready,
    input  wire [5:0]   phy_cpl_token [2],
    input  wire [575:0] phy_cpl_rcode [2],
    input  wire [1:0]   phy_cpl_error,
    output wire [1:0]   refresh_overdue,
    output wire [1:0]   phy_protocol_fault
);
    wire [1:0][1:0] req_ops, rsp_ops;
    wire [1:0][24:0] req_beats;
    wire [1:0][7:0] req_tags, rsp_tags;
    wire [1:0][511:0] req_data, rsp_data_full;
    wire [1:0][63:0] req_strobes;

    VX_dxa_v2_hbm_two_slot_read #(
        .ADDR_WIDTH(48), .HBM_ADDR_WIDTH(25), .HOST_TAG_BITS(8),
        .GUARD_TAG_BITS(8), .READ_TAG(8'hd0)
    ) u_dut (
        .clk, .reset, .req_valid, .req_ready, .req_addr, .req_size, .req_tag,
        .rsp_valid, .rsp_ready, .rsp_tag, .rsp_data, .rsp_corrected, .rsp_error,
        .guard_req_valid, .guard_req_ready, .guard_req_op(req_ops),
        .guard_req_beat(req_beats), .guard_req_tag(req_tags),
        .guard_req_data(req_data), .guard_req_strobe(req_strobes),
        .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op(rsp_ops),
        .guard_rsp_tag(rsp_tags), .guard_rsp_data(rsp_data_full),
        .guard_rsp_corrected, .guard_rsp_error, .slot_busy, .guard_protocol_fault
    );

    for (genvar p = 0; p < 2; ++p) begin : g_monitor
        assign guard_req_op[p] = req_ops[p];
        assign guard_req_beat[p] = req_beats[p];
        assign guard_req_tag[p] = req_tags[p];
        assign guard_req_data[p] = req_data[p];
        assign guard_req_strobe[p] = req_strobes[p];
        assign rsp_ops[p] = guard_rsp_op[p];
        assign rsp_tags[p] = guard_rsp_tag[p];
        assign rsp_data_full[p] = guard_rsp_data[p];

        assign child_req_valid[p] = u_dut.g_slot[p].u_read.dxa_req_valid;
        assign child_req_ready[p] = u_dut.g_slot[p].u_read.dxa_req_ready;
        assign child_req_addr[p] = u_dut.g_slot[p].u_read.dxa_req_addr;
        assign child_req_size[p] = u_dut.g_slot[p].u_read.dxa_req_size;
        assign child_rsp_valid[p] = u_dut.g_slot[p].u_read.dxa_rsp_valid;
        assign child_rsp_ready[p] = u_dut.g_slot[p].u_read.dxa_rsp_ready;
        assign child_rsp_data[p] = u_dut.g_slot[p].u_read.dxa_rsp_data;
        assign child_rsp_corrected[p] = u_dut.g_slot[p].u_read.dxa_rsp_corrected;
        assign child_rsp_error[p] = u_dut.g_slot[p].u_read.dxa_rsp_error;
    end

    VX_hbm3e_guarded_top #(.CLIENTS(2), .CLIENT_TAG_BITS(8)) u_memory (
        .clk, .reset, .req_valid(guard_req_valid), .req_ready(guard_req_ready),
        .req_op(guard_req_op), .req_beat(guard_req_beat), .req_tag(guard_req_tag),
        .req_data(guard_req_data), .req_strobe(guard_req_strobe),
        .rsp_valid(guard_rsp_valid), .rsp_ready(guard_rsp_ready),
        .rsp_op(guard_rsp_op), .rsp_tag(guard_rsp_tag), .rsp_data(guard_rsp_data),
        .rsp_corrected(guard_rsp_corrected), .rsp_error(guard_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row,
        .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready,
        .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue,
        .phy_protocol_fault, .guard_protocol_fault(backend_guard_protocol_fault)
    );

    assign native_req_valid = u_memory.native_req_valid;
    assign native_req_ready = u_memory.native_req_ready;
    assign native_req_write = u_memory.native_req_write;
    assign native_req_beat = u_memory.native_req_beat;
    assign native_req_tag = u_memory.native_req_tag;
    assign native_req_data = u_memory.native_req_data;
    assign native_rsp_valid = u_memory.native_rsp_valid;
    assign native_rsp_ready = u_memory.native_rsp_ready;
    assign native_rsp_write = u_memory.native_rsp_write;
    assign native_rsp_tag = u_memory.native_rsp_tag;
    assign native_rsp_data = u_memory.native_rsp_data;
    assign native_rsp_corrected = u_memory.native_rsp_corrected;
    assign native_rsp_error = u_memory.native_rsp_error;
endmodule
