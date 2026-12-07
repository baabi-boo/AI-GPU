// SPDX-License-Identifier: Apache-2.0
//
// Opt-in full-width guarded AXI port with a local configuration drain.
// Queue a replacement with old AXI debts live; forward it only after accepted AW/AR have
// received the actual upper B and final R handshakes. The old trusted
// grant remains available to those transactions while they run down.
//
// This does not cancel or classify externally queued, unaccepted offers;
// the caller must independently quiesce an upstream owner before changing
// owners. It is not an allocator, global fence, cache flush or timeout.
// Reset must flush this port, the bound beat guard and native/PHY together.
module VX_hbm3e_axi_guarded_window_drain #(
    parameter integer AXI_ADDR_BITS = 48,
    parameter integer AXI_ID_BITS = 8,
    parameter integer GUARD_ADDR_BITS = 25,
    parameter integer GUARD_TAG_BITS = 8,
    parameter integer CFG_TAG_BITS = 8,
    localparam integer WINDOW_BITS = GUARD_ADDR_BITS + 7
) (
    input wire                              clk,
    input wire                              reset,

    input  wire                             s_awvalid,
    output wire                             s_awready,
    input  wire   [AXI_ADDR_BITS-1:0]       s_awaddr,
    input  wire   [AXI_ID_BITS-1:0]         s_awid,
    input  wire   [7:0]                     s_awlen,
    input  wire   [2:0]                     s_awsize,
    input  wire   [1:0]                     s_awburst,
    input  wire                             s_awlock,
    input  wire                             s_wvalid,
    output wire                             s_wready,
    input  wire   [511:0]                 s_wdata,
    input  wire   [63:0]                  s_wstrb,
    input  wire                             s_wlast,
    output wire                             s_bvalid,
    input  wire                             s_bready,
    output wire   [AXI_ID_BITS-1:0]         s_bid,
    output wire   [1:0]                     s_bresp,
    input  wire                             s_arvalid,
    output wire                             s_arready,
    input  wire   [AXI_ADDR_BITS-1:0]       s_araddr,
    input  wire   [AXI_ID_BITS-1:0]         s_arid,
    input  wire   [7:0]                     s_arlen,
    input  wire   [2:0]                     s_arsize,
    input  wire   [1:0]                     s_arburst,
    input  wire                             s_arlock,
    output wire                             s_rvalid,
    input  wire                             s_rready,
    output wire   [AXI_ID_BITS-1:0]         s_rid,
    output wire   [511:0]                 s_rdata,
    output wire                             s_rlast,
    output wire   [1:0]                     s_rresp,

    // Same P31 trusted whole-beat serial configuration contract.
    input  wire                             cfg_valid,
    output wire                             cfg_ready,
    input  wire                             cfg_enable,
    input  wire                             cfg_allow_read,
    input  wire                             cfg_allow_write,
    input  wire   [WINDOW_BITS-1:0]         cfg_window_base,
    input  wire   [WINDOW_BITS-1:0]         cfg_window_end,
    input  wire   [CFG_TAG_BITS-1:0]        cfg_tag,
    output wire                             cfg_rsp_valid,
    input  wire                             cfg_rsp_ready,
    output wire   [CFG_TAG_BITS-1:0]        cfg_rsp_tag,
    output wire   [1:0]                     cfg_rsp_status,

    // Dedicated client of the unchanged shared guard, 512-bit data beats.
    output wire                             guard_req_valid,
    input  wire                             guard_req_ready,
    output wire   [1:0]                     guard_req_op,
    output wire   [GUARD_ADDR_BITS-1:0]     guard_req_beat,
    output wire   [GUARD_TAG_BITS-1:0]      guard_req_tag,
    output wire   [511:0]                   guard_req_data,
    output wire   [63:0]                    guard_req_strobe,
    input  wire                             guard_rsp_valid,
    output wire                             guard_rsp_ready,
    input  wire   [1:0]                     guard_rsp_op,
    input  wire   [GUARD_TAG_BITS-1:0]      guard_rsp_tag,
    input  wire   [511:0]                   guard_rsp_data,
    input  wire                             guard_rsp_corrected,
    input  wire                             guard_rsp_error,

    // Open is address admission policy; an old grant can still serve old
    // accepted traffic while this output is false during a drain.
    output wire                             window_open,
    output wire                             cfg_busy,
    output wire                             axi_write_pending,
    output wire                             axi_read_pending,
    output wire                             axi_protocol_fault,
    output wire                             window_protocol_fault,
    output logic                            drain_protocol_fault,

    // The actual private P31 result transfer into the AXI adapter. Its tag
    // is the original native client tag, not an upper AXI ID. AXI B/R debts
    // are independent and cannot be paid by this diagnostic.
    output wire                             window_result_valid,
    output wire   [1:0]                     window_result_op,
    output wire   [GUARD_TAG_BITS-1:0]      window_result_tag,
    output wire   [2:0]                     window_result_status,
    output wire                             window_result_corrected
);

    wire axi_awvalid, axi_awready, axi_arvalid, axi_arready, axi_wvalid, axi_wready;
    wire window_cfg_valid;
    wire window_cfg_ready;
    wire window_cfg_rsp_valid;
    wire window_cfg_rsp_ready;
    wire [CFG_TAG_BITS-1:0] window_cfg_rsp_tag;
    wire [1:0] window_cfg_rsp_status;

    wire client_req_valid;
    wire client_req_ready;
    wire [1:0] client_req_op;
    wire [GUARD_ADDR_BITS-1:0] client_req_beat;
    wire [GUARD_TAG_BITS-1:0] client_req_tag;
    wire [511:0] client_req_data;
    wire [63:0] client_req_strobe;
    wire client_rsp_valid;
    wire client_rsp_ready;
    wire [1:0] client_rsp_op;
    wire [GUARD_TAG_BITS-1:0] client_rsp_tag;
    wire [511:0] client_rsp_data;
    wire client_rsp_corrected;
    wire client_rsp_error;
    wire [2:0] client_rsp_status;

    localparam [1:0] INSTALLED = 2'd0, REVOKED = 2'd1;
    typedef enum logic [1:0] {CFG_IDLE, CFG_DRAIN, CFG_WAIT} cfg_state_t;
    cfg_state_t cfg_state_q;
    logic grant_installed_q;
    logic cfg_enable_q, cfg_allow_read_q, cfg_allow_write_q;
    logic [WINDOW_BITS-1:0] cfg_window_base_q, cfg_window_end_q;
    logic [CFG_TAG_BITS-1:0] cfg_tag_q;
    logic write_pending_q, read_pending_q;
    logic [AXI_ID_BITS-1:0] write_id_q, read_id_q;
    logic [8:0] write_beats_left_q;

    assign cfg_ready = !reset && cfg_state_q == CFG_IDLE;
    wire cfg_fire = cfg_valid && cfg_ready;
    assign cfg_busy = !reset && cfg_state_q != CFG_IDLE;

    // A real management offer wins both new address channels. Never show
    // a private queued address behind an occupied direction: the bound AXI
    // slave is already idle and ready whenever that direction has no debt.
    wire address_open = cfg_ready && grant_installed_q && !cfg_valid;
    wire write_address_open = address_open && !write_pending_q;
    wire read_address_open = address_open && !read_pending_q;
    assign window_open = address_open;
    assign s_awready = write_address_open && axi_awready;
    assign s_arready = read_address_open && axi_arready;
    assign axi_awvalid = write_address_open && s_awvalid;
    assign axi_arvalid = read_address_open && s_arvalid;

    // Only the W beats belonging to a truly accepted AW can reach the old
    // bridge. Count actual AWLEN+1 transfers to fence off a later burst's W
    // while B is held; leave all WLAST/legality decoding to that bridge.
    // Configuration does not change this gate or either B/R connection.
    wire write_data_open = !reset && write_pending_q && write_beats_left_q != 0;
    assign axi_wvalid = write_data_open && s_wvalid;
    assign s_wready = write_data_open && axi_wready;

    wire aw_fire = s_awvalid && s_awready;
    wire w_fire = s_wvalid && s_wready;
    wire b_fire = s_bvalid && s_bready;
    wire ar_fire = s_arvalid && s_arready;
    wire r_fire = s_rvalid && s_rready;
    wire b_terminal = b_fire && write_pending_q && write_beats_left_q == 0 && s_bid == write_id_q;
    wire r_owned = read_pending_q && s_rid == read_id_q;
    wire r_terminal = r_fire && r_owned && s_rlast;
    assign axi_write_pending = !reset && write_pending_q;
    assign axi_read_pending = !reset && read_pending_q;

    // No combinational anticipation of a final B/R: their accepted edges
    // must have cleared the registered host debts before P31 sees cfg.
    // A mismatched private reply cannot transfer to the caller or open
    // a grant. This exclusive binding does not recover a missing reply.
    assign window_cfg_valid = !reset && cfg_state_q == CFG_DRAIN
                            && !write_pending_q && !read_pending_q && write_beats_left_q == 0;
    wire window_cfg_fire = window_cfg_valid && window_cfg_ready;
    wire cfg_reply_kind = cfg_enable_q ? window_cfg_rsp_status != REVOKED : window_cfg_rsp_status == REVOKED;
    wire cfg_reply_owned = cfg_state_q == CFG_WAIT && window_cfg_rsp_tag == cfg_tag_q && cfg_reply_kind;
    assign cfg_rsp_valid = !reset && window_cfg_rsp_valid && cfg_reply_owned;
    assign cfg_rsp_tag = cfg_rsp_valid ? window_cfg_rsp_tag : '0;
    assign cfg_rsp_status = cfg_rsp_valid ? window_cfg_rsp_status : '0;
    assign window_cfg_rsp_ready = !reset && cfg_reply_owned && cfg_rsp_ready;
    wire cfg_rsp_fire = cfg_rsp_valid && cfg_rsp_ready;

    assign window_result_valid = client_rsp_valid && client_rsp_ready;
    assign window_result_op = window_result_valid ? client_rsp_op : '0;
    assign window_result_tag = window_result_valid ? client_rsp_tag : '0;
    assign window_result_status = window_result_valid ? client_rsp_status : '0;
    assign window_result_corrected = window_result_valid && client_rsp_corrected;


    VX_hbm3e_axi_guarded #(
        .AXI_ADDR_BITS(AXI_ADDR_BITS), .AXI_ID_BITS(AXI_ID_BITS), .GUARD_ADDR_BITS(GUARD_ADDR_BITS),
        .GUARD_TAG_BITS(GUARD_TAG_BITS), .DATA_BITS(512)
    ) u_axi (
        .clk, .reset, .s_awvalid(axi_awvalid), .s_awready(axi_awready), .s_awaddr, .s_awid, .s_awlen,
        .s_awsize, .s_awburst, .s_awlock, .s_wvalid(axi_wvalid), .s_wready(axi_wready), .s_wdata, .s_wstrb,
        .s_wlast, .s_bvalid, .s_bready, .s_bid, .s_bresp, .s_arvalid(axi_arvalid), .s_arready(axi_arready),
        .s_araddr, .s_arid, .s_arlen, .s_arsize, .s_arburst, .s_arlock, .s_rvalid, .s_rready, .s_rid,
        .s_rdata, .s_rlast, .s_rresp, .guard_req_valid(client_req_valid), .guard_req_ready(client_req_ready),
        .guard_req_op(client_req_op), .guard_req_beat(client_req_beat), .guard_req_tag(client_req_tag),
        .guard_req_data(client_req_data), .guard_req_strobe(client_req_strobe),
        .guard_rsp_valid(client_rsp_valid), .guard_rsp_ready(client_rsp_ready), .guard_rsp_op(client_rsp_op),
        .guard_rsp_tag(client_rsp_tag), .guard_rsp_data(client_rsp_data), .guard_rsp_error(client_rsp_error),
        .axi_protocol_fault
    );

    VX_hbm3e_guarded_window_port #(
        .ADDR_BITS(GUARD_ADDR_BITS), .CLIENT_TAG_BITS(GUARD_TAG_BITS), .CFG_TAG_BITS(CFG_TAG_BITS)
    ) u_window (
        .clk, .reset, .cfg_valid(window_cfg_valid), .cfg_ready(window_cfg_ready), .cfg_enable(cfg_enable_q),
        .cfg_allow_read(cfg_allow_read_q), .cfg_allow_write(cfg_allow_write_q),
        .cfg_window_base(cfg_window_base_q), .cfg_window_end(cfg_window_end_q), .cfg_tag(cfg_tag_q),
        .cfg_rsp_valid(window_cfg_rsp_valid), .cfg_rsp_ready(window_cfg_rsp_ready),
        .cfg_rsp_tag(window_cfg_rsp_tag), .cfg_rsp_status(window_cfg_rsp_status), .client_req_valid,
        .client_req_ready, .client_req_op, .client_req_beat, .client_req_tag, .client_req_data,
        .client_req_strobe, .client_rsp_valid, .client_rsp_ready, .client_rsp_op, .client_rsp_tag,
        .client_rsp_data, .client_rsp_corrected, .client_rsp_error, .client_rsp_status, .guard_req_valid,
        .guard_req_ready, .guard_req_op, .guard_req_beat, .guard_req_tag, .guard_req_data, .guard_req_strobe,
        .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op, .guard_rsp_tag, .guard_rsp_data,
        .guard_rsp_corrected, .guard_rsp_error, .protocol_fault(window_protocol_fault)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            write_pending_q <= 1'b0;
            read_pending_q <= 1'b0;
            write_id_q <= '0;
            read_id_q <= '0;
            write_beats_left_q <= '0;
            cfg_state_q <= CFG_IDLE;
            grant_installed_q <= 1'b0;
            {cfg_enable_q, cfg_allow_read_q, cfg_allow_write_q} <= '0;
            {cfg_window_base_q, cfg_window_end_q, cfg_tag_q} <= '0;
            drain_protocol_fault <= 1'b0;
        end else begin
            if ((b_fire && !b_terminal) || (r_fire && !r_owned)
                || (window_cfg_rsp_valid && !cfg_reply_owned))
                drain_protocol_fault <= 1'b1;

            if (b_terminal)
                write_pending_q <= 1'b0;
            if (w_fire)
                write_beats_left_q <= write_beats_left_q - 9'd1;
            if (aw_fire) begin
                write_pending_q <= 1'b1;
                write_id_q <= s_awid;
                write_beats_left_q <= {1'b0, s_awlen} + 9'd1;
            end

            if (r_terminal)
                read_pending_q <= 1'b0;
            if (ar_fire) begin
                read_pending_q <= 1'b1;
                read_id_q <= s_arid;
            end

            case (cfg_state_q)
                CFG_IDLE: if (cfg_fire) begin
                    cfg_enable_q <= cfg_enable;
                    cfg_allow_read_q <= cfg_allow_read;
                    cfg_allow_write_q <= cfg_allow_write;
                    cfg_window_base_q <= cfg_window_base;
                    cfg_window_end_q <= cfg_window_end;
                    cfg_tag_q <= cfg_tag;
                    grant_installed_q <= 1'b0;
                    cfg_state_q <= CFG_DRAIN;
                end
                CFG_DRAIN: if (window_cfg_fire)
                    cfg_state_q <= CFG_WAIT;
                CFG_WAIT: if (cfg_rsp_fire) begin
                    // P31 applies its actual grant on this same shared edge.
                    // The outer address gate can open only on the next cycle.
                    grant_installed_q <= cfg_rsp_status == INSTALLED;
                    cfg_state_q <= CFG_IDLE;
                end
                default: begin
                    grant_installed_q <= 1'b0;
                    cfg_state_q <= CFG_IDLE;
                    drain_protocol_fault <= 1'b1;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        (aw_fire == (axi_awvalid && axi_awready))
        && (ar_fire == (axi_arvalid && axi_arready))
        && (w_fire == (axi_wvalid && axi_wready)));
    assert property (@(posedge clk) disable iff (reset)
        (!axi_awvalid || axi_awready) && (!axi_arvalid || axi_arready));
    assert property (@(posedge clk) disable iff (reset)
        (cfg_fire || cfg_busy) |-> !aw_fire && !ar_fire && !axi_awvalid && !axi_arvalid);
    assert property (@(posedge clk) disable iff (reset)
        w_fire |-> write_pending_q && write_beats_left_q != 0);
    assert property (@(posedge clk) disable iff (reset)
        write_pending_q && !b_terminal |=> write_pending_q && $stable(write_id_q));
    assert property (@(posedge clk) disable iff (reset)
        read_pending_q && !r_terminal |=> read_pending_q && $stable(read_id_q));
    assert property (@(posedge clk) disable iff (reset)
        window_cfg_valid |-> !write_pending_q && !read_pending_q
                             && write_beats_left_q == 0 && !client_req_valid);
    assert property (@(posedge clk) disable iff (reset)
        window_cfg_valid && !window_cfg_ready |=> window_cfg_valid
        && $stable({cfg_enable_q, cfg_allow_read_q, cfg_allow_write_q, cfg_window_base_q, cfg_window_end_q, cfg_tag_q}));
    assert property (@(posedge clk) disable iff (reset)
        cfg_rsp_fire == (window_cfg_rsp_valid && window_cfg_rsp_ready));
    assert property (@(posedge clk) disable iff (reset)
        cfg_rsp_valid && !cfg_rsp_ready |=> cfg_rsp_valid && $stable({cfg_rsp_tag, cfg_rsp_status}));
    assert property (@(posedge clk) disable iff (reset)
        cfg_rsp_fire |=> grant_installed_q == ($past(cfg_rsp_status) == INSTALLED));
    assert property (@(posedge clk) disable iff (reset)
        $rose(grant_installed_q) |-> $past(cfg_rsp_fire && cfg_rsp_status == INSTALLED));
`endif
endmodule
