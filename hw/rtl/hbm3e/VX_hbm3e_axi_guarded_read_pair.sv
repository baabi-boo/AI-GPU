// SPDX-License-Identifier: Apache-2.0
//
// One AXI read port, two distinct live IDs. Each ID owns an unchanged
// two-credit read-ahead engine and its dedicated guard client until the
// last public R transfer. Same-ID AR waits, without ordering or merging
// across the independent lower clients. No shared tag translation.
//
// Mount/admission policy belongs to the parent. Once accepted, a burst
// can only use its original engine; protocol containment, byte-address
// validation and typed terminals are those of that engine.
module VX_hbm3e_axi_guarded_read_pair #(
    parameter integer AXI_ADDR_BITS = 48,
    parameter integer AXI_ID_BITS = 8,
    parameter integer GUARD_ADDR_BITS = 25,
    parameter integer GUARD_TAG_BITS = 8,
    parameter integer DATA_BITS = 512,
    localparam integer BEAT_BYTES = DATA_BITS / 8
) (
    input wire clk,
    input wire reset,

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
    output wire [DATA_BITS-1:0]      s_rdata,
    output wire                     s_rlast,
    output wire [1:0]               s_rresp,

    output wire [1:0]                    guard_req_valid,
    input  wire [1:0]                    guard_req_ready,
    output wire [1:0]                    guard_req_op [2],
    output wire [GUARD_ADDR_BITS-1:0]    guard_req_beat [2],
    output wire [GUARD_TAG_BITS-1:0]     guard_req_tag [2],
    output wire [DATA_BITS-1:0]          guard_req_data [2],
    output wire [BEAT_BYTES-1:0]         guard_req_strobe [2],
    input  wire [1:0]                    guard_rsp_valid,
    output wire [1:0]                    guard_rsp_ready,
    input  wire [1:0]                    guard_rsp_op [2],
    input  wire [GUARD_TAG_BITS-1:0]     guard_rsp_tag [2],
    input  wire [DATA_BITS-1:0]          guard_rsp_data [2],
    input  wire [1:0]                    guard_rsp_corrected,
    input  wire [1:0]                    guard_rsp_error,

    output wire [1:0]                    axi_protocol_fault,
    output wire                         read_drained,
    output wire [1:0]                    read_corrected_pulse
);
    logic [1:0] owner_q;
    logic [AXI_ID_BITS-1:0] owner_id_q [2];

    wire [1:0] leaf_arvalid, leaf_arready, leaf_rvalid, leaf_rready, leaf_rlast, leaf_read_drained;
    wire [AXI_ID_BITS-1:0] leaf_rid [2];
    wire [DATA_BITS-1:0] leaf_rdata [2];
    wire [1:0] leaf_rresp [2];

    // A free slot comes from pre-edge ownership, never prospective RLAST.
    // A closed engine with an unowned current return or sticky protocol
    // fault cannot receive a fresh grant. Selection otherwise does not
    // depend on the child READY; there is no READY-to-VALID path.
    wire live_id = (owner_q[0] && owner_id_q[0] == s_arid)
                || (owner_q[1] && owner_id_q[1] == s_arid);
    wire [1:0] ar_candidates = ~owner_q & ~axi_protocol_fault & ~guard_rsp_valid;
    logic ar_hold_q, ar_held_sel_q;
    wire ar_sel = ar_hold_q ? ar_held_sel_q : !ar_candidates[0];
    wire ar_path = !reset && (ar_hold_q || (!live_id && (|ar_candidates)));
    assign leaf_arvalid = ar_path && s_arvalid ? (ar_sel ? 2'b10 : 2'b01) : '0;
    assign s_arready = ar_path && leaf_arready[ar_sel];
    wire ar_fire = s_arvalid && s_arready;
    wire [1:0] owner_acquire = leaf_arvalid & leaf_arready;

    // If a private offer stalls, remember the grant, not a second copy
    // of the AXI packet. The host still owns its immutable AR tuple and
    // no work has been accepted. A broken child cannot silently redirect
    // that already exposed offer; coordinated reset is the escape.
    always_ff @(posedge clk) begin
        if (reset) begin
            ar_hold_q <= 1'b0;
            ar_held_sel_q <= 1'b0;
        end else if (ar_fire) begin
            ar_hold_q <= 1'b0;
        end else if (|(leaf_arvalid & ~leaf_arready)) begin
            ar_hold_q <= 1'b1;
            ar_held_sel_q <= ar_sel;
        end
    end

    // Borrow the selected engine's already stable head. Once exposed,
    // lock it on a stalled R edge. Every paid R beat rotates preference
    // to the other engine, not to a particular common ID or PHY lane.
    logic r_hold_q, r_held_sel_q, r_prefer_q;
    wire [1:0] r_eligible = owner_q & leaf_rvalid;
    wire r_sel = r_hold_q ? r_held_sel_q : (r_eligible[r_prefer_q] ? r_prefer_q : !r_prefer_q);
    assign s_rvalid = !reset && r_eligible[r_sel];
    assign s_rid = s_rvalid ? leaf_rid[r_sel] : '0;
    assign s_rdata = s_rvalid ? leaf_rdata[r_sel] : '0;
    assign s_rlast = s_rvalid && leaf_rlast[r_sel];
    assign s_rresp = s_rvalid ? leaf_rresp[r_sel] : '0;
    wire r_fire = s_rvalid && s_rready;
    assign leaf_rready = r_fire ? (r_sel ? 2'b10 : 2'b01) : '0;
    wire [1:0] owner_release = leaf_rready & leaf_rvalid & leaf_rlast;

    always_ff @(posedge clk) begin
        if (reset) begin
            r_hold_q <= 1'b0;
            r_held_sel_q <= 1'b0;
            r_prefer_q <= 1'b0;
        end else if (r_fire) begin
            r_hold_q <= 1'b0;
            r_prefer_q <= !r_sel;
        end else if (s_rvalid) begin
            r_hold_q <= 1'b1;
            r_held_sel_q <= r_sel;
        end
    end

    // A simultaneous AR and last R can act only on different slots. An
    // owner is never released by a native return, drain, or RVALID alone.
    always_ff @(posedge clk) begin
        if (reset)
            owner_q <= '0;
        else
            owner_q <= (owner_q & ~owner_release) | owner_acquire;
    end
    assign read_drained = !reset && (&leaf_read_drained) && !(|owner_q) && !ar_hold_q && !r_hold_q;

    for (genvar c = 0; c < 2; ++c) begin : g_read
        always_ff @(posedge clk) begin
            if (reset)
                owner_id_q[c] <= '0;
            else if (owner_acquire[c])
                owner_id_q[c] <= s_arid;
        end

        VX_hbm3e_axi_guarded_read_ahead #(
            .AXI_ADDR_BITS(AXI_ADDR_BITS), .AXI_ID_BITS(AXI_ID_BITS),
            .GUARD_ADDR_BITS(GUARD_ADDR_BITS), .GUARD_TAG_BITS(GUARD_TAG_BITS), .DATA_BITS(DATA_BITS)
        ) u_read (
            .clk, .reset,
            .s_arvalid(leaf_arvalid[c]), .s_arready(leaf_arready[c]),
            .s_araddr, .s_arid, .s_arlen, .s_arsize, .s_arburst, .s_arlock,
            .s_rvalid(leaf_rvalid[c]), .s_rready(leaf_rready[c]), .s_rid(leaf_rid[c]),
            .s_rdata(leaf_rdata[c]), .s_rlast(leaf_rlast[c]), .s_rresp(leaf_rresp[c]),
            .guard_req_valid(guard_req_valid[c]), .guard_req_ready(guard_req_ready[c]),
            .guard_req_op(guard_req_op[c]), .guard_req_beat(guard_req_beat[c]),
            .guard_req_tag(guard_req_tag[c]), .guard_req_data(guard_req_data[c]),
            .guard_req_strobe(guard_req_strobe[c]), .guard_rsp_valid(guard_rsp_valid[c]),
            .guard_rsp_ready(guard_rsp_ready[c]), .guard_rsp_op(guard_rsp_op[c]),
            .guard_rsp_tag(guard_rsp_tag[c]), .guard_rsp_data(guard_rsp_data[c]),
            .guard_rsp_corrected(guard_rsp_corrected[c]), .guard_rsp_error(guard_rsp_error[c]),
            .axi_protocol_fault(axi_protocol_fault[c]), .read_drained(leaf_read_drained[c]),
            .read_corrected_pulse(read_corrected_pulse[c])
        );
    end

`ifndef SYNTHESIS
    assert property (@(posedge clk) disable iff (reset)
        $onehot0(owner_acquire) && ((|owner_acquire) == ar_fire));
    assert property (@(posedge clk) disable iff (reset)
        $onehot0(leaf_rready) && ((|(leaf_rready & leaf_rvalid)) == r_fire));
    assert property (@(posedge clk) disable iff (reset)
        !(|(owner_acquire & owner_q)) && !(|(owner_acquire & owner_release)));
    assert property (@(posedge clk) disable iff (reset) ar_fire |-> !live_id);
    assert property (@(posedge clk) disable iff (reset)
        (&owner_q) |-> owner_id_q[0] != owner_id_q[1]);
    assert property (@(posedge clk) disable iff (reset)
        s_rvalid |-> owner_q[r_sel] && s_rid == owner_id_q[r_sel]);
    assert property (@(posedge clk) disable iff (reset)
        !r_fire |=> $stable(r_prefer_q));
    assert property (@(posedge clk) disable iff (reset)
        r_fire |=> r_prefer_q == !$past(r_sel));
    assert property (@(posedge clk) disable iff (reset)
        s_rvalid && !s_rready |=> s_rvalid
        && $stable({r_sel, s_rid, s_rdata, s_rresp, s_rlast}));
    assert property (@(posedge clk) disable iff (reset)
        (|(leaf_arvalid & ~leaf_arready)) |=> $stable({ar_sel, leaf_arvalid})
        && $stable({s_arid, s_araddr, s_arlen, s_arsize, s_arburst, s_arlock}));
`endif
endmodule
