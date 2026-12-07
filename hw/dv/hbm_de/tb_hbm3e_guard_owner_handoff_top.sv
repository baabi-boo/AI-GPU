// SPDX-License-Identifier: Apache-2.0
//
// Real size-3 AXI adapters on all three external requester ports. Only
// two foreground adapters see the explicit owner-switch mux.
module tb_hbm3e_guard_owner_handoff_top (
    input  wire            clk,
    input  wire            reset,
    input  wire [2:0]    s_awvalid,
    output wire [2:0]    s_awready,
    input  wire [47:0]   s_awaddr [3],
    input  wire [7:0]    s_awid [3],
    input  wire [7:0]    s_awlen [3],
    input  wire [2:0]    s_awsize [3],
    input  wire [1:0]    s_awburst [3],
    input  wire [2:0]    s_awlock,
    input  wire [2:0]    s_wvalid,
    output wire [2:0]    s_wready,
    input  wire [511:0]  s_wdata [3],
    input  wire [63:0]   s_wstrb [3],
    input  wire [2:0]    s_wlast,
    output wire [2:0]    s_bvalid,
    input  wire [2:0]    s_bready,
    output wire [7:0]    s_bid [3],
    output wire [1:0]    s_bresp [3],
    input  wire [2:0]    s_arvalid,
    output wire [2:0]    s_arready,
    input  wire [47:0]   s_araddr [3],
    input  wire [7:0]    s_arid [3],
    input  wire [7:0]    s_arlen [3],
    input  wire [2:0]    s_arsize [3],
    input  wire [1:0]    s_arburst [3],
    input  wire [2:0]    s_arlock,
    output wire [2:0]    s_rvalid,
    input  wire [2:0]    s_rready,
    output wire [7:0]    s_rid [3],
    output wire [511:0]  s_rdata [3],
    output wire [2:0]    s_rlast,
    output wire [1:0]    s_rresp [3],

    input  wire            switch_valid,
    output wire            switch_ready,
    input  wire            switch_target_owner,
    input  wire [7:0]      switch_tag,
    output wire            switch_rsp_valid,
    input  wire            switch_rsp_ready,
    output wire            switch_rsp_from_owner,
    output wire            switch_rsp_to_owner,
    output wire [7:0]      switch_rsp_tag,
    output wire            active_owner,
    output wire            protocol_fault,
    input  wire [1:0]      owner_rsp_allow,
    output wire [2:0]      axi_protocol_fault,
    output wire            guard_protocol_fault,

    output wire [2:0]      front_req_valid,
    output wire [2:0]      front_req_ready,
    output wire [1:0]      front_req_op [3],
    output wire [24:0]     front_req_beat [3],
    output wire [7:0]      front_req_tag [3],
    output wire [511:0]    front_req_data [3],
    output wire [63:0]     front_req_strobe [3],
    output wire [2:0]      front_rsp_valid,
    output wire [2:0]      front_rsp_ready,
    output wire [2:0]      adapter_rsp_valid,
    output wire [2:0]      adapter_rsp_ready,
    output wire [1:0]      front_rsp_op [3],
    output wire [7:0]      front_rsp_tag [3],
    output wire [511:0]    front_rsp_data [3],
    output wire [2:0]      front_rsp_corrected,
    output wire [2:0]      front_rsp_error,

    output wire [1:0]      guard_req_valid,
    output wire [1:0]      guard_req_ready,
    output wire [1:0]      guard_req_op [2],
    output wire [24:0]     guard_req_beat [2],
    output wire [7:0]      guard_req_tag [2],
    output wire [511:0]    guard_req_data [2],
    output wire [63:0]     guard_req_strobe [2],
    output wire [1:0]      guard_rsp_valid,
    output wire [1:0]      guard_rsp_ready,
    output wire [1:0]      guard_rsp_op [2],
    output wire [7:0]      guard_rsp_tag [2],
    output wire [511:0]    guard_rsp_data [2],
    output wire [1:0]      guard_rsp_corrected,
    output wire [1:0]      guard_rsp_error,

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
    output wire [1:0]   phy_protocol_fault,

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
    output wire         native_rsp_error
);
    // The only test backpressure: lower both ends of the owner response
    // channel together. An old AXI B remains a separate adapter buffer.
    for (genvar i = 0; i < 3; ++i) begin : g_requester
        wire response_pass;
        if (i < 2) begin : g_foreground
            assign response_pass = owner_rsp_allow[i];
        end else begin : g_independent
            assign response_pass = 1'b1;
        end
        assign front_rsp_ready[i] = adapter_rsp_ready[i] && response_pass;
        assign adapter_rsp_valid[i] = front_rsp_valid[i] && response_pass;
        VX_hbm3e_axi_u64_guarded u_axi (
            .clk, .reset,
            .s_awvalid(s_awvalid[i]), .s_awready(s_awready[i]), .s_awaddr(s_awaddr[i]),
            .s_awid(s_awid[i]), .s_awlen(s_awlen[i]), .s_awsize(s_awsize[i]),
            .s_awburst(s_awburst[i]), .s_awlock(s_awlock[i]), .s_wvalid(s_wvalid[i]),
            .s_wready(s_wready[i]), .s_wdata(s_wdata[i]), .s_wstrb(s_wstrb[i]),
            .s_wlast(s_wlast[i]), .s_bvalid(s_bvalid[i]), .s_bready(s_bready[i]),
            .s_bid(s_bid[i]), .s_bresp(s_bresp[i]), .s_arvalid(s_arvalid[i]),
            .s_arready(s_arready[i]), .s_araddr(s_araddr[i]), .s_arid(s_arid[i]),
            .s_arlen(s_arlen[i]), .s_arsize(s_arsize[i]), .s_arburst(s_arburst[i]),
            .s_arlock(s_arlock[i]), .s_rvalid(s_rvalid[i]), .s_rready(s_rready[i]),
            .s_rid(s_rid[i]), .s_rdata(s_rdata[i]), .s_rlast(s_rlast[i]),
            .s_rresp(s_rresp[i]),
            .guard_req_valid(front_req_valid[i]), .guard_req_ready(front_req_ready[i]),
            .guard_req_op(front_req_op[i]), .guard_req_beat(front_req_beat[i]),
            .guard_req_tag(front_req_tag[i]), .guard_req_data(front_req_data[i]), .guard_req_strobe(front_req_strobe[i]),
            .guard_rsp_valid(adapter_rsp_valid[i]), .guard_rsp_ready(adapter_rsp_ready[i]),
            .guard_rsp_op(front_rsp_op[i]), .guard_rsp_tag(front_rsp_tag[i]), .guard_rsp_data(front_rsp_data[i]),
            .guard_rsp_error(front_rsp_error[i]), .axi_protocol_fault(axi_protocol_fault[i])
        );
    end

    VX_hbm3e_guarded_owner_mux #(.CLIENT_TAG_BITS(8)) u_handoff (
        .clk, .reset, .switch_valid, .switch_ready, .switch_target_owner, .switch_tag,
        .switch_rsp_valid, .switch_rsp_ready, .switch_rsp_from_owner, .switch_rsp_to_owner, .switch_rsp_tag,
        .active_owner, .protocol_fault,
        .req_valid(front_req_valid[1:0]), .req_ready(front_req_ready[1:0]),
        .req_op(front_req_op[0:1]), .req_beat(front_req_beat[0:1]),
        .req_tag(front_req_tag[0:1]), .req_data(front_req_data[0:1]), .req_strobe(front_req_strobe[0:1]),
        .rsp_valid(front_rsp_valid[1:0]), .rsp_ready(front_rsp_ready[1:0]),
        .rsp_op(front_rsp_op[0:1]), .rsp_tag(front_rsp_tag[0:1]), .rsp_data(front_rsp_data[0:1]),
        .rsp_corrected(front_rsp_corrected[1:0]), .rsp_error(front_rsp_error[1:0]),
        .guard_req_valid(guard_req_valid[0]), .guard_req_ready(guard_req_ready[0]),
        .guard_req_op(guard_req_op[0]), .guard_req_beat(guard_req_beat[0]),
        .guard_req_tag(guard_req_tag[0]), .guard_req_data(guard_req_data[0]), .guard_req_strobe(guard_req_strobe[0]),
        .guard_rsp_valid(guard_rsp_valid[0]), .guard_rsp_ready(guard_rsp_ready[0]),
        .guard_rsp_op(guard_rsp_op[0]), .guard_rsp_tag(guard_rsp_tag[0]), .guard_rsp_data(guard_rsp_data[0]),
        .guard_rsp_corrected(guard_rsp_corrected[0]), .guard_rsp_error(guard_rsp_error[0])
    );

    // A separate actual client shares the same guard, native scheduler,
    // ECC/controller, and dual PHY; it never passes through u_handoff.
    assign guard_req_valid[1] = front_req_valid[2];
    assign front_req_ready[2] = guard_req_ready[1];
    assign guard_req_op[1] = front_req_op[2];
    assign guard_req_beat[1] = front_req_beat[2];
    assign guard_req_tag[1] = front_req_tag[2];
    assign guard_req_data[1] = front_req_data[2];
    assign guard_req_strobe[1] = front_req_strobe[2];
    assign front_rsp_valid[2] = guard_rsp_valid[1];
    assign guard_rsp_ready[1] = front_rsp_ready[2];
    assign front_rsp_op[2] = guard_rsp_op[1];
    assign front_rsp_tag[2] = guard_rsp_tag[1];
    assign front_rsp_data[2] = guard_rsp_data[1];
    assign front_rsp_error[2] = guard_rsp_error[1];
    assign front_rsp_corrected[2] = guard_rsp_corrected[1];

    VX_hbm3e_guarded_top #(.CLIENTS(2), .CLIENT_TAG_BITS(8), .NATIVE_TAG_BITS(8)) u_memory (
        .clk, .reset,
        .req_valid(guard_req_valid), .req_ready(guard_req_ready), .req_op(guard_req_op),
        .req_beat(guard_req_beat), .req_tag(guard_req_tag), .req_data(guard_req_data), .req_strobe(guard_req_strobe),
        .rsp_valid(guard_rsp_valid), .rsp_ready(guard_rsp_ready), .rsp_op(guard_rsp_op),
        .rsp_tag(guard_rsp_tag), .rsp_data(guard_rsp_data),
        .rsp_corrected(guard_rsp_corrected), .rsp_error(guard_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row,
        .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode,
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error,
        .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault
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
