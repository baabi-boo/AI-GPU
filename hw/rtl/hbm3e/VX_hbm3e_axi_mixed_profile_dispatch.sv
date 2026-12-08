// SPDX-License-Identifier: Apache-2.0
//
// One host port for the existing bulk and scalar AXI subsets. Profile 0
// is the original bulk port (two distinct read IDs), profile 1 the
// original aligned u64 port (one read ID). SIZE=3 selects scalar;
// every other size reaches the original bulk validator. This leaf
// neither validates address geometry nor fabricates AXI responses.
//
// Both attached engines are same-clock, registered AXI responders. They
// keep a stalled response stable and emit exactly ARLEN+1 read beats,
// even for a locally rejected burst. They consume exactly AWLEN+1
// write records before their original B; malformed W remains their job.
module VX_hbm3e_axi_mixed_profile_dispatch #(
    parameter integer AXI_ADDR_BITS = 48,
    parameter integer AXI_ID_BITS = 8
) (
    input wire clk,
    input wire reset,
    input wire media_open,

    input wire                     s_awvalid,
    output wire                    s_awready,
    input wire [AXI_ADDR_BITS-1:0]  s_awaddr,
    input wire [AXI_ID_BITS-1:0]    s_awid,
    input wire [7:0]               s_awlen,
    input wire [2:0]               s_awsize,
    input wire [1:0]               s_awburst,
    input wire                     s_awlock,

    input wire                     s_wvalid,
    output wire                    s_wready,
    input wire [511:0]             s_wdata,
    input wire [63:0]              s_wstrb,
    input wire                     s_wlast,

    output wire                    s_bvalid,
    input wire                     s_bready,
    output wire [AXI_ID_BITS-1:0]   s_bid,
    output wire [1:0]              s_bresp,

    input wire                     s_arvalid,
    output wire                    s_arready,
    input wire [AXI_ADDR_BITS-1:0]  s_araddr,
    input wire [AXI_ID_BITS-1:0]    s_arid,
    input wire [7:0]               s_arlen,
    input wire [2:0]               s_arsize,
    input wire [1:0]               s_arburst,
    input wire                     s_arlock,

    output wire                    s_rvalid,
    input wire                     s_rready,
    output wire [AXI_ID_BITS-1:0]   s_rid,
    output wire [511:0]            s_rdata,
    output wire                    s_rlast,
    output wire [1:0]              s_rresp,

    // Request payloads broadcast unchanged; only the selected original
    // engine receives VALID. Response controls and payloads are per port.
    output wire [1:0]              m_awvalid,
    input wire [1:0]               m_awready,
    output wire [AXI_ADDR_BITS-1:0] m_awaddr,
    output wire [AXI_ID_BITS-1:0]   m_awid,
    output wire [7:0]              m_awlen,
    output wire [2:0]              m_awsize,
    output wire [1:0]              m_awburst,
    output wire                    m_awlock,

    output wire [1:0]              m_wvalid,
    input wire [1:0]               m_wready,
    output wire [511:0]            m_wdata,
    output wire [63:0]             m_wstrb,
    output wire                    m_wlast,

    input wire [1:0]                    m_bvalid,
    output wire [1:0]                   m_bready,
    input wire [1:0][AXI_ID_BITS-1:0]    m_bid,
    input wire [1:0][1:0]               m_bresp,

    output wire [1:0]              m_arvalid,
    input wire [1:0]               m_arready,
    output wire [AXI_ADDR_BITS-1:0] m_araddr,
    output wire [AXI_ID_BITS-1:0]   m_arid,
    output wire [7:0]              m_arlen,
    output wire [2:0]              m_arsize,
    output wire [1:0]              m_arburst,
    output wire                    m_arlock,

    input wire [1:0]                    m_rvalid,
    output wire [1:0]                   m_rready,
    input wire [1:0][AXI_ID_BITS-1:0]    m_rid,
    input wire [1:0][511:0]             m_rdata,
    input wire [1:0]                    m_rlast,
    input wire [1:0][1:0]               m_rresp,

    output wire write_owned,
    output wire write_profile,
    output wire [2:0] read_owned,
    output logic dispatch_protocol_fault
);
    localparam logic [2:0] SCALAR_SIZE = 3'd3;
    localparam logic [1:0] SCALAR_SLOT = 2'd2;
    if (AXI_ADDR_BITS < 32 || AXI_ADDR_BITS > 64 || AXI_ID_BITS < 1) begin : g_bad_geometry
        initial $fatal(1, "AXI mixed profile dispatch: unsupported port width");
    end

    assign {m_awaddr, m_awid, m_awlen, m_awsize, m_awburst, m_awlock} =
           {s_awaddr, s_awid, s_awlen, s_awsize, s_awburst, s_awlock};
    assign {m_wdata, m_wstrb, m_wlast} = {s_wdata, s_wstrb, s_wlast};
    assign {m_araddr, m_arid, m_arlen, m_arsize, m_arburst, m_arlock} =
           {s_araddr, s_arid, s_arlen, s_arsize, s_arburst, s_arlock};

    logic mount_seen_q;
    logic [1:0] bad_b_head_q, bad_r_head_q;
    wire fault_now;
    wire fresh_allow = media_open && !dispatch_protocol_fault && !fault_now;

    // Hold the routing grant if a private address offer stalls, not a
    // second copy of its packet. The original AXI producer still owns
    // the immutable payload until the joint public/private handshake.
    logic aw_hold_q, aw_held_profile_q;
    logic write_owned_q, write_profile_q;
    logic [AXI_ID_BITS-1:0] write_id_q;
    logic [8:0] write_remaining_q;
    wire aw_profile = aw_hold_q ? aw_held_profile_q : s_awsize == SCALAR_SIZE;
    wire aw_path = !reset && !write_owned_q && (aw_hold_q || fresh_allow);
    assign m_awvalid = aw_path && s_awvalid ? (aw_profile ? 2'b10 : 2'b01) : '0;
    assign s_awready = aw_path && m_awready[aw_profile];
    wire aw_fire = s_awvalid && s_awready;

    // No W has an ID: before a real AW, not even the scalar engine's
    // natural early-W slot may capture it. Forward every declared W
    // record unchanged, including zero strobe or wrong WLAST. Only the
    // original engine may classify or drain a malformed write packet.
    wire w_path = !reset && write_owned_q && write_remaining_q != 0;
    assign m_wvalid = w_path && s_wvalid ? (write_profile_q ? 2'b10 : 2'b01) : '0;
    assign s_wready = w_path && m_wready[write_profile_q];
    wire w_fire = s_wvalid && s_wready;
    wire b_expected = write_owned_q && write_remaining_q == 0;
    wire [1:0] b_match;
    assign b_match[0] = b_expected && !write_profile_q && m_bid[0] == write_id_q;
    assign b_match[1] = b_expected && write_profile_q && m_bid[1] == write_id_q;
    assign s_bvalid = !reset && b_match[write_profile_q]
                   && m_bvalid[write_profile_q] && !bad_b_head_q[write_profile_q];
    assign s_bid = s_bvalid ? m_bid[write_profile_q] : '0;
    assign s_bresp = s_bvalid ? m_bresp[write_profile_q] : '0;
    wire b_fire = s_bvalid && s_bready;
    assign m_bready = b_fire ? (write_profile_q ? 2'b10 : 2'b01) : '0;
    assign write_owned = !reset && write_owned_q;
    assign write_profile = write_owned && write_profile_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            aw_hold_q <= 1'b0;
            aw_held_profile_q <= 1'b0;
            write_owned_q <= 1'b0;
            write_profile_q <= 1'b0;
            write_id_q <= '0;
            write_remaining_q <= '0;
        end else if (aw_fire) begin
            aw_hold_q <= 1'b0;
            write_owned_q <= 1'b1;
            write_profile_q <= aw_profile;
            write_id_q <= s_awid;
            write_remaining_q <= {1'b0, s_awlen} + 9'd1;
        end else begin
            if (|(m_awvalid & ~m_awready)) begin
                aw_hold_q <= 1'b1;
                aw_held_profile_q <= aw_profile;
            end
            if (w_fire)
                write_remaining_q <= write_remaining_q - 9'd1;
            if (b_fire)
                write_owned_q <= 1'b0;
        end
    end

    // Fixed reservations mirror the real ports, not speculative ready:
    // slots 0/1 bulk, slot 2 scalar. The full numeric RID is unique across
    // the public port regardless of profile, including local-error trains.
    logic [2:0] read_owned_q;
    logic [2:0][AXI_ID_BITS-1:0] read_id_q;
    logic [2:0][8:0] read_remaining_q;
    logic ar_hold_q;
    logic [1:0] ar_held_slot_q;
    wire ar_is_scalar = s_arsize == SCALAR_SIZE;
    wire [1:0] ar_candidate = ar_is_scalar ? SCALAR_SLOT : {1'b0, read_owned_q[0]};
    wire ar_has_slot = ar_is_scalar ? !read_owned_q[2] : !(&read_owned_q[1:0]);
    wire ar_duplicate = (read_owned_q[0] && read_id_q[0] == s_arid)
                     || (read_owned_q[1] && read_id_q[1] == s_arid)
                     || (read_owned_q[2] && read_id_q[2] == s_arid);
    wire [1:0] ar_slot = ar_hold_q ? ar_held_slot_q : ar_candidate;
    wire ar_profile = ar_slot == SCALAR_SLOT;
    wire ar_path = !reset && (ar_hold_q || (fresh_allow && ar_has_slot && !ar_duplicate));
    assign m_arvalid = ar_path && s_arvalid ? (ar_profile ? 2'b10 : 2'b01) : '0;
    assign s_arready = ar_path && m_arready[ar_profile];
    wire ar_fire = s_arvalid && s_arready;
    wire [2:0] read_acquire = ar_fire ? (3'b001 << ar_slot) : '0;

    always_ff @(posedge clk) begin
        if (reset) begin
            ar_hold_q <= 1'b0;
            ar_held_slot_q <= '0;
        end else if (ar_fire) begin
            ar_hold_q <= 1'b0;
        end else if (|(m_arvalid & ~m_arready)) begin
            ar_hold_q <= 1'b1;
            ar_held_slot_q <= ar_slot;
        end
    end

    // The old engine's R is delivered only from its exact live RID and
    // with the expected LAST position. A bad head is not accepted on
    // either side and does not spend a count or release a reservation.
    // Borrow the actual response head; a lock preserves it through READY
    // stalls even if another original port becomes eligible meanwhile.
    wire [2:0] r_id_match, r_shape_match;
    for (genvar s = 0; s < 3; ++s) begin : g_read
        localparam integer PORT = (s == 2) ? 1 : 0;
        assign r_id_match[s] = read_owned_q[s] && m_rid[PORT] == read_id_q[s];
        assign r_shape_match[s] = r_id_match[s] && read_remaining_q[s] != 0
                               && m_rlast[PORT] == (read_remaining_q[s] == 9'd1);
    end
    wire [1:0] r_good_head = {r_shape_match[2], (^r_id_match[1:0]) && (|r_shape_match[1:0])};
    wire [1:0] r_eligible = m_rvalid & r_good_head & ~bad_r_head_q;
    logic r_hold_q, r_prefer_q;
    logic [1:0] r_held_slot_q;
    wire r_candidate_profile = r_eligible[r_prefer_q] ? r_prefer_q : !r_prefer_q;
    wire [1:0] r_candidate_slot = r_candidate_profile ? SCALAR_SLOT : {1'b0, r_id_match[1]};
    wire [1:0] r_slot = r_hold_q ? r_held_slot_q : r_candidate_slot;
    wire r_profile = r_slot == SCALAR_SLOT;
    wire r_exact = r_eligible[r_profile] && r_shape_match[r_slot];
    assign s_rvalid = !reset && r_exact;
    assign s_rid = s_rvalid ? m_rid[r_profile] : '0;
    assign s_rdata = s_rvalid ? m_rdata[r_profile] : '0;
    assign s_rlast = s_rvalid && m_rlast[r_profile];
    assign s_rresp = s_rvalid ? m_rresp[r_profile] : '0;
    wire r_fire = s_rvalid && s_rready;
    assign m_rready = r_fire ? (r_profile ? 2'b10 : 2'b01) : '0;
    wire [2:0] read_pay = r_fire ? (3'b001 << r_slot) : '0;
    wire [2:0] read_release = s_rlast ? read_pay : '0;

    assign read_owned = !reset ? read_owned_q : '0;
    always_ff @(posedge clk) begin
        if (reset) begin
            r_hold_q <= 1'b0;
            r_prefer_q <= 1'b0;
            r_held_slot_q <= '0;
            read_owned_q <= '0;
            read_id_q <= '0;
            read_remaining_q <= '0;
        end else begin
            if (r_fire) begin
                r_hold_q <= 1'b0;
                r_prefer_q <= !r_profile;
            end else if (s_rvalid) begin
                r_hold_q <= 1'b1;
                r_held_slot_q <= r_slot;
            end
            // A same-edge AR and final R can concern different old free
            // and owned slots only; never reuse a just-retiring full RID.
            read_owned_q <= (read_owned_q & ~read_release) | read_acquire;
            for (integer s = 0; s < 3; ++s) begin
                if (read_acquire[s]) begin
                    read_id_q[s] <= s_arid;
                    read_remaining_q[s] <= {1'b0, s_arlen} + 9'd1;
                end else if (read_pay[s]) begin
                    read_remaining_q[s] <= read_remaining_q[s] - 9'd1;
                end
            end
        end
    end

    // A head refused on its first bad observation cannot later become
    // payable merely because another old W or a held AR took. Park only
    // that response direction/profile until coordinated reset. An unrelated
    // bad head cannot cancel an already held older address or good peer.
    // Neither this nor the full ID checks authenticate an equal-tag replay.
    wire [1:0] bad_b_now = m_bvalid & ~b_match;
    wire [1:0] broken_r_hold = r_hold_q && !r_exact ? (r_profile ? 2'b10 : 2'b01) : 2'b00;
    wire [1:0] bad_r_now = (m_rvalid & ~r_good_head) | broken_r_hold;
    assign fault_now = !reset && ((mount_seen_q && !media_open) || (|bad_b_now) || (|bad_r_now));
    always_ff @(posedge clk) begin
        if (reset) begin
            mount_seen_q <= 1'b0;
            bad_b_head_q <= '0;
            bad_r_head_q <= '0;
            dispatch_protocol_fault <= 1'b0;
        end else begin
            if (media_open)
                mount_seen_q <= 1'b1;
            bad_b_head_q <= bad_b_head_q | bad_b_now;
            bad_r_head_q <= bad_r_head_q | bad_r_now;
            if (fault_now)
                dispatch_protocol_fault <= 1'b1;
        end
    end

`ifndef SYNTHESIS
    assert property (@(posedge clk) disable iff (reset)
        $onehot0(m_awvalid) && $onehot0(m_wvalid) && $onehot0(m_arvalid)
        && $onehot0(m_bready) && $onehot0(m_rready));
    assert property (@(posedge clk) disable iff (reset)
        (aw_fire == (|(m_awvalid & m_awready))) && (w_fire == (|(m_wvalid & m_wready)))
        && (b_fire == (|(m_bvalid & m_bready))) && (ar_fire == (|(m_arvalid & m_arready)))
        && (r_fire == (|(m_rvalid & m_rready))));
    assert property (@(posedge clk) disable iff (reset)
        !media_open && !mount_seen_q |-> !s_awready && !s_arready && !s_wready
        && m_awvalid == 0 && m_arvalid == 0 && m_wvalid == 0);
    assert property (@(posedge clk) disable iff (reset)
        (|(m_awvalid & ~m_awready)) |=>
        $stable({m_awvalid, m_awaddr, m_awid, m_awlen, m_awsize, m_awburst, m_awlock}));
    assert property (@(posedge clk) disable iff (reset)
        (|(m_arvalid & ~m_arready)) |=>
        $stable({m_arvalid, m_araddr, m_arid, m_arlen, m_arsize, m_arburst, m_arlock}));
    assert property (@(posedge clk) disable iff (reset)
        (|(m_wvalid & ~m_wready)) |=> $stable({m_wvalid, m_wdata, m_wstrb, m_wlast}));
    assert property (@(posedge clk) disable iff (reset)
        !write_owned |-> !s_wready && m_wvalid == 0);
    assert property (@(posedge clk) disable iff (reset)
        write_owned && !b_fire |=> write_owned && $stable({write_profile_q, write_id_q}));
    assert property (@(posedge clk) disable iff (reset)
        b_fire |-> write_remaining_q == 0 && s_bid == write_id_q && !aw_fire);
    assert property (@(posedge clk) disable iff (reset)
        s_bvalid && !s_bready |=> s_bvalid && $stable({s_bid, s_bresp}));
    assert property (@(posedge clk) disable iff (reset)
        s_rvalid && !s_rready |=> s_rvalid && $stable({r_slot, s_rid, s_rdata, s_rlast, s_rresp}));
    assert property (@(posedge clk) disable iff (reset)
        ar_fire |-> !ar_duplicate && !(|(read_acquire & read_owned_q)));
    assert property (@(posedge clk) disable iff (reset)
        !(|(read_acquire & read_pay)));
    assert property (@(posedge clk) disable iff (reset)
        r_fire |-> read_owned_q[r_slot] && s_rid == read_id_q[r_slot]
        && s_rlast == (read_remaining_q[r_slot] == 9'd1));
    assert property (@(posedge clk) disable iff (reset)
        !r_fire |=> $stable(r_prefer_q));
    assert property (@(posedge clk) disable iff (reset)
        r_fire |=> r_prefer_q == !$past(r_profile));
    assert property (@(posedge clk) disable iff (reset)
        (m_bready & bad_b_head_q) == 0 && (m_rready & bad_r_head_q) == 0);
    assert property (@(posedge clk) disable iff (reset)
        (m_bready & bad_b_now) == 0 && (m_rready & bad_r_now) == 0);
    assert property (@(posedge clk) disable iff (reset)
        fault_now |=> dispatch_protocol_fault);
`endif
endmodule
