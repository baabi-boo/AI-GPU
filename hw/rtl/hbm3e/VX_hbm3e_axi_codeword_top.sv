// SPDX-License-Identifier: Apache-2.0
//
// Opt-in AXI port on one guarded, statically encoded memory aperture. The
// media owner must first declare how the backing store was provisioned.
// Comparing that declaration is not format discovery and cannot transcode
// existing bytes. No stock binding or physical PHY is supplied here.
module VX_hbm3e_axi_codeword_top #(
    parameter integer ECC_FORMAT = 0,
    parameter integer AXI_ADDR_BITS = 48,
    parameter integer AXI_ID_BITS = 8
) (
    input  wire         clk,
    input  wire         reset,

    input  wire         media_format_valid,
    output wire         media_format_ready,
    input  wire [1:0]   media_format,
    output wire [1:0]   storage_format,
    output wire         media_open,
    output wire         media_format_fault,

    input  wire                     s_awvalid,
    output wire                     s_awready,
    input  wire [AXI_ADDR_BITS-1:0]  s_awaddr,
    input  wire [AXI_ID_BITS-1:0]    s_awid,
    input  wire [7:0]               s_awlen,
    input  wire [2:0]               s_awsize,
    input  wire [1:0]               s_awburst,
    input  wire                     s_awlock,

    input  wire                     s_wvalid,
    output wire                     s_wready,
    input  wire [511:0]      s_wdata,
    input  wire [63:0]     s_wstrb,
    input  wire                     s_wlast,

    output wire                     s_bvalid,
    input  wire                     s_bready,
    output wire [AXI_ID_BITS-1:0]    s_bid,
    output wire [1:0]               s_bresp,

    input  wire                     s_arvalid,
    output wire                     s_arready,
    input  wire [AXI_ADDR_BITS-1:0]  s_araddr,
    input  wire [AXI_ID_BITS-1:0]    s_arid,
    input  wire [7:0]               s_arlen,
    input  wire [2:0]               s_arsize,
    input  wire [1:0]               s_arburst,
    input  wire                     s_arlock,

    output wire                     s_rvalid,
    input  wire                     s_rready,
    output wire [AXI_ID_BITS-1:0]    s_rid,
    output wire [511:0]      s_rdata,
    output wire                     s_rlast,
    output wire [1:0]               s_rresp,

    output wire         axi_protocol_fault,
    output wire         axi_read_corrected_pulse,
    output wire         axi_rmw_corrected_pulse,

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
    localparam [1:0] SECDED_FORMAT = 2'd0, SYMBOL_FORMAT = 2'd1;
    localparam [1:0] READ = 2'd0, WRITE = 2'd1;
    typedef enum logic [1:0] { UNBOUND, OPEN, REJECTED } mount_state_t;
    mount_state_t mount_q;

    // This is a cold, one-shot handshake. It never opens the port on its
    // own acceptance edge, permits a live format change, or trusts an
    // unsupported configuration that happens to echo the declaration.
    // Reset must flush AXI, the guard and outstanding media completions
    // together; stored contents are neither invalidated nor rewritten.
    assign media_format_ready = !reset && mount_q == UNBOUND;
    assign media_open = !reset && mount_q == OPEN;
    assign media_format_fault = !reset && mount_q == REJECTED;
    wire format_fire = media_format_valid && media_format_ready;
    wire format_matches = (storage_format == SECDED_FORMAT || storage_format == SYMBOL_FORMAT)
                       && media_format == storage_format;

    always_ff @(posedge clk) begin
        if (reset)
            mount_q <= UNBOUND;
        else if (format_fire) begin
            if (format_matches)
                mount_q <= OPEN;
            else
                mount_q <= REJECTED;
        end
    end

    wire axi_awready, axi_wready, axi_arready;
    // Qualify both sides of each admission edge. AXI may complete malformed
    // requests or zero-strobe writes locally, with no guard traffic, so
    // suppressing only guard requests would not close the public port.
    assign s_awready = media_open && axi_awready;
    assign s_wready = media_open && axi_wready;
    assign s_arready = media_open && axi_arready;

    wire [0:0] guard_req_valid, guard_req_ready, guard_rsp_valid, guard_rsp_ready;
    wire [1:0] guard_req_op [1], guard_rsp_op [1];
    wire [24:0] guard_req_beat [1];
    wire [7:0] guard_req_tag [1], guard_rsp_tag [1];
    wire [511:0] guard_req_data [1], guard_rsp_data [1];
    wire [63:0] guard_req_strobe [1];
    wire [0:0] guard_rsp_corrected, guard_rsp_error;

    // A pulse is an actual successful corrected guard terminal for this
    // sole client, not a host R/B transfer or burst-wide success. WRITE
    // indicates correction during a successful masked write's old read.
    wire corrected_terminal = !reset && guard_rsp_valid[0] && guard_rsp_ready[0]
                           && guard_rsp_corrected[0] && !guard_rsp_error[0];
    assign axi_read_corrected_pulse = corrected_terminal && guard_rsp_op[0] == READ;
    assign axi_rmw_corrected_pulse = corrected_terminal && guard_rsp_op[0] == WRITE;

    VX_hbm3e_axi_guarded #(
        .AXI_ADDR_BITS(AXI_ADDR_BITS), .AXI_ID_BITS(AXI_ID_BITS),
        .GUARD_ADDR_BITS(25), .GUARD_TAG_BITS(8), .DATA_BITS(512)
    ) u_axi (
        .clk, .reset,
        .s_awvalid(media_open && s_awvalid), .s_awready(axi_awready),
        .s_awaddr, .s_awid, .s_awlen, .s_awsize, .s_awburst, .s_awlock,
        .s_wvalid(media_open && s_wvalid), .s_wready(axi_wready), .s_wdata, .s_wstrb, .s_wlast,
        .s_bvalid, .s_bready, .s_bid, .s_bresp,
        .s_arvalid(media_open && s_arvalid), .s_arready(axi_arready),
        .s_araddr, .s_arid, .s_arlen, .s_arsize, .s_arburst, .s_arlock,
        .s_rvalid, .s_rready, .s_rid, .s_rdata, .s_rlast, .s_rresp,
        .guard_req_valid(guard_req_valid[0]), .guard_req_ready(guard_req_ready[0]),
        .guard_req_op(guard_req_op[0]), .guard_req_beat(guard_req_beat[0]),
        .guard_req_tag(guard_req_tag[0]), .guard_req_data(guard_req_data[0]),
        .guard_req_strobe(guard_req_strobe[0]),
        .guard_rsp_valid(guard_rsp_valid[0]), .guard_rsp_ready(guard_rsp_ready[0]),
        .guard_rsp_op(guard_rsp_op[0]), .guard_rsp_tag(guard_rsp_tag[0]),
        .guard_rsp_data(guard_rsp_data[0]), .guard_rsp_error(guard_rsp_error[0]),
        .axi_protocol_fault
    );

    // The sole route to the two modeled media lanes; no AXI bypass can
    // reach a second controller or bypass the same-beat reservation.
    VX_hbm3e_codeword_guarded_top #(
        .ECC_FORMAT(ECC_FORMAT), .CLIENTS(1), .CLIENT_TAG_BITS(8), .GUARD_DEPTH(4)
    ) u_codeword_guarded (
        .clk, .reset, .storage_format,
        .req_valid(guard_req_valid), .req_ready(guard_req_ready), .req_op(guard_req_op),
        .req_beat(guard_req_beat), .req_tag(guard_req_tag), .req_data(guard_req_data),
        .req_strobe(guard_req_strobe),
        .rsp_valid(guard_rsp_valid), .rsp_ready(guard_rsp_ready), .rsp_op(guard_rsp_op),
        .rsp_tag(guard_rsp_tag), .rsp_data(guard_rsp_data), .rsp_corrected(guard_rsp_corrected),
        .rsp_error(guard_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row,
        .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode,
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_write, .phy_cpl_token, .phy_cpl_rcode,
        .phy_cpl_error, .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault
    );

`ifndef SYNTHESIS
    assert property (@(posedge clk) disable iff (reset)
        !media_open |-> !s_awready && !s_wready && !s_arready && !s_bvalid && !s_rvalid
        && !guard_req_valid[0]);
    assert property (@(posedge clk) disable iff (reset)
        format_fire && format_matches |=> media_open && !media_format_ready && !media_format_fault);
    assert property (@(posedge clk) disable iff (reset)
        format_fire && !format_matches |=> media_format_fault && !media_format_ready && !media_open);
    assert property (@(posedge clk) disable iff (reset)
        media_open |=> media_open);
    assert property (@(posedge clk) disable iff (reset)
        media_format_fault |=> media_format_fault);
    for (genvar lane = 0; lane < 2; ++lane) begin : g_media_closed_checks
        // Maintenance commands are independent of data admission.
        assert property (@(posedge clk) disable iff (reset)
            !media_open && phy_cmd_valid[lane] |-> phy_cmd_op[lane] != 3'd2 && phy_cmd_op[lane] != 3'd3);
    end
`endif
endmodule
