// SPDX-License-Identifier: Apache-2.0
//
// Opt-in trusted, two-port AXI aperture. The coordinator exclusively owns
// both configuration inputs; each AXI drain retains its own host B/R debts.
// Both data ports reach one registered guard in the same physical address
// space. The PHY interface is external, with the existing matched-token
// contract; use one coordinated reset. There is no extra data path, memory
// allocator, default attachment, global access-control or replay guarantee.
module VX_hbm3e_axi_window_pair_top #(
    parameter integer AXI_ADDR_BITS = 48,
    parameter integer AXI_ID_BITS = 8,
    parameter integer CFG_TAG_BITS = 8,
    localparam integer GUARD_ADDR_BITS = 25,
    localparam integer GUARD_TAG_BITS = 8,
    localparam integer WINDOW_BITS = GUARD_ADDR_BITS + 7
) (
    input wire                                     clk,
    input wire                                     reset,

    // Packed port dimension: port 0 is the least significant element.
    input  wire [1:0]                              s_awvalid,
    output wire [1:0]                              s_awready,
    input  wire [1:0][AXI_ADDR_BITS-1:0]          s_awaddr,
    input  wire [1:0][AXI_ID_BITS-1:0]            s_awid,
    input  wire [1:0][7:0]                       s_awlen,
    input  wire [1:0][2:0]                       s_awsize,
    input  wire [1:0][1:0]                       s_awburst,
    input  wire [1:0]                              s_awlock,
    input  wire [1:0]                              s_wvalid,
    output wire [1:0]                              s_wready,
    input  wire [1:0][511:0]                     s_wdata,
    input  wire [1:0][63:0]                      s_wstrb,
    input  wire [1:0]                              s_wlast,
    output wire [1:0]                              s_bvalid,
    input  wire [1:0]                              s_bready,
    output wire [1:0][AXI_ID_BITS-1:0]            s_bid,
    output wire [1:0][1:0]                       s_bresp,
    input  wire [1:0]                              s_arvalid,
    output wire [1:0]                              s_arready,
    input  wire [1:0][AXI_ADDR_BITS-1:0]          s_araddr,
    input  wire [1:0][AXI_ID_BITS-1:0]            s_arid,
    input  wire [1:0][7:0]                       s_arlen,
    input  wire [1:0][2:0]                       s_arsize,
    input  wire [1:0][1:0]                       s_arburst,
    input  wire [1:0]                              s_arlock,
    output wire [1:0]                              s_rvalid,
    input  wire [1:0]                              s_rready,
    output wire [1:0][AXI_ID_BITS-1:0]            s_rid,
    output wire [1:0][511:0]                     s_rdata,
    output wire [1:0]                              s_rlast,
    output wire [1:0][1:0]                       s_rresp,

    // One trusted configuration proposal and its actual held receipt.
    input  wire                                   cfg_valid,
    output wire                                   cfg_ready,
    input  wire                                   cfg_target,
    input  wire                                   cfg_enable,
    input  wire                                   cfg_allow_read,
    input  wire                                   cfg_allow_write,
    input  wire [WINDOW_BITS-1:0]                  cfg_window_base,
    input  wire [WINDOW_BITS-1:0]                  cfg_window_end,
    input  wire [CFG_TAG_BITS-1:0]                 cfg_tag,
    output wire                                   cfg_rsp_valid,
    input  wire                                   cfg_rsp_ready,
    output wire                                   cfg_rsp_target,
    output wire [CFG_TAG_BITS-1:0]                 cfg_rsp_tag,
    output wire [2:0]                             cfg_rsp_status,
    output wire                                   cfg_busy,

    // Mirrors are committed permissions, not instantaneous AXI readiness.
    output wire [1:0]                             grant_active,
    output wire [1:0]                             grant_read,
    output wire [1:0]                             grant_write,
    output wire [1:0][WINDOW_BITS-1:0]            grant_window_base,
    output wire [1:0][WINDOW_BITS-1:0]            grant_window_end,
    output wire                                   coordinator_fault,
    output wire [1:0]                             axi_protocol_fault,
    output wire [1:0]                             window_protocol_fault,
    output wire [1:0]                             drain_protocol_fault,
    output wire                                   guard_protocol_fault,

    // The two existing native-controller PHY lanes, not an HBM PHY model.
    output wire [1:0]                             phy_cmd_valid,
    input  wire [1:0]                             phy_cmd_ready,
    output wire [2:0]                             phy_cmd_op [2],
    output wire [2:0]                             phy_cmd_bank [2],
    output wire [14:0]                            phy_cmd_row [2],
    output wire [5:0]                             phy_cmd_col [2],
    output wire [5:0]                             phy_cmd_token [2],
    output wire [575:0]                           phy_cmd_wcode [2],
    input  wire [1:0]                             phy_cpl_valid,
    output wire [1:0]                             phy_cpl_ready,
    input  wire [5:0]                             phy_cpl_token [2],
    input  wire [575:0]                           phy_cpl_rcode [2],
    input  wire [1:0]                             phy_cpl_error,
    output wire [1:0]                             refresh_overdue,
    output wire [1:0]                             phy_protocol_fault
);
    // Preserve access to the full fixed 2 GiB byte aperture. The frozen AXI
    // adapter rejects addresses above it; the tag namespaces stay separate.
    if (AXI_ADDR_BITS < GUARD_ADDR_BITS + 6 || AXI_ADDR_BITS > 64
        || AXI_ID_BITS < 1 || CFG_TAG_BITS < 1) begin : g_bad_geometry
        initial $fatal(1, "VX_hbm3e_axi_window_pair_top: unsupported AXI or configuration geometry");
    end

    wire [1:0] port_cfg_valid, port_cfg_ready, port_cfg_enable, port_cfg_allow_read, port_cfg_allow_write;
    wire [1:0][WINDOW_BITS-1:0] port_cfg_window_base, port_cfg_window_end;
    wire [1:0][CFG_TAG_BITS-1:0] port_cfg_tag, port_cfg_rsp_tag;
    wire [1:0] port_cfg_rsp_valid, port_cfg_rsp_ready;
    wire [1:0][1:0] port_cfg_rsp_status;

    VX_hbm3e_axi_window_pair_cfg #(
        .GUARD_ADDR_BITS(GUARD_ADDR_BITS), .CFG_TAG_BITS(CFG_TAG_BITS)
    ) u_cfg (
        .clk, .reset,
        .cfg_valid, .cfg_ready, .cfg_target, .cfg_enable, .cfg_allow_read, .cfg_allow_write,
        .cfg_window_base, .cfg_window_end, .cfg_tag,
        .cfg_rsp_valid, .cfg_rsp_ready, .cfg_rsp_target, .cfg_rsp_tag, .cfg_rsp_status,
        .port_cfg_valid, .port_cfg_ready, .port_cfg_enable, .port_cfg_allow_read, .port_cfg_allow_write,
        .port_cfg_window_base, .port_cfg_window_end, .port_cfg_tag,
        .port_cfg_rsp_valid, .port_cfg_rsp_ready, .port_cfg_rsp_tag, .port_cfg_rsp_status,
        .cfg_busy, .grant_active, .grant_read, .grant_write, .grant_window_base, .grant_window_end,
        .protocol_fault(coordinator_fault)
    );

    wire [1:0] guard_req_valid, guard_req_ready, guard_rsp_valid, guard_rsp_ready;
    wire [1:0] guard_req_op [2], guard_rsp_op [2];
    wire [GUARD_ADDR_BITS-1:0] guard_req_beat [2];
    wire [GUARD_TAG_BITS-1:0] guard_req_tag [2], guard_rsp_tag [2];
    wire [511:0] guard_req_data [2], guard_rsp_data [2];
    wire [63:0] guard_req_strobe [2];
    wire [1:0] guard_rsp_corrected, guard_rsp_error;

    wire [1:0] window_open, port_busy, axi_write_pending, axi_read_pending;
    wire [1:0] window_result_valid, window_result_corrected;
    wire [1:0] window_result_op [2];
    wire [GUARD_TAG_BITS-1:0] window_result_tag [2];
    wire [2:0] window_result_status [2];

    for (genvar i = 0; i < 2; ++i) begin : g_port
        VX_hbm3e_axi_guarded_window_drain #(
            .AXI_ADDR_BITS(AXI_ADDR_BITS), .AXI_ID_BITS(AXI_ID_BITS),
            .GUARD_ADDR_BITS(GUARD_ADDR_BITS), .GUARD_TAG_BITS(GUARD_TAG_BITS),
            .CFG_TAG_BITS(CFG_TAG_BITS)
        ) u_drain (
            .clk, .reset,
            .s_awvalid(s_awvalid[i]), .s_awready(s_awready[i]), .s_awaddr(s_awaddr[i]),
            .s_awid(s_awid[i]), .s_awlen(s_awlen[i]), .s_awsize(s_awsize[i]),
            .s_awburst(s_awburst[i]), .s_awlock(s_awlock[i]),
            .s_wvalid(s_wvalid[i]), .s_wready(s_wready[i]), .s_wdata(s_wdata[i]),
            .s_wstrb(s_wstrb[i]), .s_wlast(s_wlast[i]),
            .s_bvalid(s_bvalid[i]), .s_bready(s_bready[i]), .s_bid(s_bid[i]), .s_bresp(s_bresp[i]),
            .s_arvalid(s_arvalid[i]), .s_arready(s_arready[i]), .s_araddr(s_araddr[i]),
            .s_arid(s_arid[i]), .s_arlen(s_arlen[i]), .s_arsize(s_arsize[i]),
            .s_arburst(s_arburst[i]), .s_arlock(s_arlock[i]),
            .s_rvalid(s_rvalid[i]), .s_rready(s_rready[i]), .s_rid(s_rid[i]),
            .s_rdata(s_rdata[i]), .s_rlast(s_rlast[i]), .s_rresp(s_rresp[i]),
            .cfg_valid(port_cfg_valid[i]), .cfg_ready(port_cfg_ready[i]), .cfg_enable(port_cfg_enable[i]),
            .cfg_allow_read(port_cfg_allow_read[i]), .cfg_allow_write(port_cfg_allow_write[i]),
            .cfg_window_base(port_cfg_window_base[i]), .cfg_window_end(port_cfg_window_end[i]),
            .cfg_tag(port_cfg_tag[i]), .cfg_rsp_valid(port_cfg_rsp_valid[i]),
            .cfg_rsp_ready(port_cfg_rsp_ready[i]), .cfg_rsp_tag(port_cfg_rsp_tag[i]),
            .cfg_rsp_status(port_cfg_rsp_status[i]),
            .guard_req_valid(guard_req_valid[i]), .guard_req_ready(guard_req_ready[i]),
            .guard_req_op(guard_req_op[i]), .guard_req_beat(guard_req_beat[i]), .guard_req_tag(guard_req_tag[i]),
            .guard_req_data(guard_req_data[i]), .guard_req_strobe(guard_req_strobe[i]),
            .guard_rsp_valid(guard_rsp_valid[i]), .guard_rsp_ready(guard_rsp_ready[i]),
            .guard_rsp_op(guard_rsp_op[i]), .guard_rsp_tag(guard_rsp_tag[i]), .guard_rsp_data(guard_rsp_data[i]),
            .guard_rsp_corrected(guard_rsp_corrected[i]), .guard_rsp_error(guard_rsp_error[i]),
            .window_open(window_open[i]), .cfg_busy(port_busy[i]),
            .axi_write_pending(axi_write_pending[i]), .axi_read_pending(axi_read_pending[i]),
            .axi_protocol_fault(axi_protocol_fault[i]), .window_protocol_fault(window_protocol_fault[i]),
            .drain_protocol_fault(drain_protocol_fault[i]),
            .window_result_valid(window_result_valid[i]), .window_result_op(window_result_op[i]),
            .window_result_tag(window_result_tag[i]), .window_result_status(window_result_status[i]),
            .window_result_corrected(window_result_corrected[i])
        );
        // These child outputs do not direct traffic or add a public control
        // seam. The actual per-port AXI and configuration receipts are above.
        wire [18:0] _unused_window_observation = {
            window_open[i], port_busy[i], axi_write_pending[i], axi_read_pending[i],
            window_result_valid[i], window_result_op[i], window_result_tag[i],
            window_result_status[i], window_result_corrected[i]
        };
    end

    VX_hbm3e_guarded_top #(
        .CLIENTS(2), .CHANNELS(2), .BANKS(8), .GROUPS(4), .ROW_BITS(15), .COL_BITS(6), .DATA_BITS(512),
        .CLIENT_TAG_BITS(GUARD_TAG_BITS), .NATIVE_TAG_BITS(8),
        .GUARD_DEPTH(8), .CHANNEL_SLOTS(8), .PHY_GENERATION_BITS(3)
    ) u_memory (
        .clk, .reset,
        .req_valid(guard_req_valid), .req_ready(guard_req_ready), .req_op(guard_req_op), .req_beat(guard_req_beat),
        .req_tag(guard_req_tag), .req_data(guard_req_data), .req_strobe(guard_req_strobe),
        .rsp_valid(guard_rsp_valid), .rsp_ready(guard_rsp_ready), .rsp_op(guard_rsp_op),
        .rsp_tag(guard_rsp_tag), .rsp_data(guard_rsp_data), .rsp_corrected(guard_rsp_corrected),
        .rsp_error(guard_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
        .phy_cmd_token, .phy_cmd_wcode,
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error,
        .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault
    );
endmodule
