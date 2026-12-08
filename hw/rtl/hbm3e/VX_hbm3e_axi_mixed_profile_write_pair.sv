// SPDX-License-Identifier: Apache-2.0
//
// Bounded mixed-profile AXI writer: one original live AW per profile,
// with two different full IDs. Profile 0 is the original bulk port,
// profile 1 the original aligned u64 port. SIZE=3 selects scalar; all
// other values reach the original bulk validator. This leaf does not
// recheck address geometry, WLAST, strobes or response status.
//
// Public W has no ID. Actual AW order selects the real writer until all
// its declared W records have transferred. Each original B is separate
// from that W order and remains owed to its own full ID until public B.
// The attached same-clock engines return B strictly after their final W
// handshake, including locally rejected packets.
module VX_hbm3e_axi_mixed_profile_write_pair #(
    parameter integer AXI_ADDR_BITS = 48,
    parameter integer AXI_ID_BITS = 8
) (
    input wire clk,
    input wire reset,
    // Parent's registered mount and independent admission policy.
    // A later change cannot cancel an exposed AW or any older W/B.
    input wire fresh_allow,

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

    // Request payloads fan out unchanged; only the owned port receives
    // VALID. Original B response payloads and flow control are per port.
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

    output wire [1:0] write_owned,
    output wire w_head_valid,
    output wire w_head_profile,
    output wire write_fault_now,
    output logic write_protocol_fault
);
    localparam logic [2:0] SCALAR_SIZE = 3'd3;
    if (AXI_ADDR_BITS < 32 || AXI_ADDR_BITS > 64 || AXI_ID_BITS < 1) begin : g_bad_geometry
        initial $fatal(1, "AXI mixed write pair: unsupported port width");
    end

    assign {m_awaddr, m_awid, m_awlen, m_awsize, m_awburst, m_awlock} =
           {s_awaddr, s_awid, s_awlen, s_awsize, s_awburst, s_awlock};
    assign {m_wdata, m_wstrb, m_wlast} = {s_wdata, s_wstrb, s_wlast};

    logic [1:0] write_owned_q;
    logic [1:0][AXI_ID_BITS-1:0] write_id_q;
    logic [1:0][8:0] write_remaining_q;
    assign write_owned = reset ? '0 : write_owned_q;

    // The genuine two-entry data order FIFO books on original AW and
    // pops only after the counted final W, never on WLAST or B. An AW
    // whose W finished can still own its ID and B while the peer uses W.
    logic [1:0] w_order_q;
    logic w_head_q, w_tail_q;
    logic [1:0] w_depth_q;

    logic aw_hold_q, aw_held_profile_q;
    wire aw_profile = aw_hold_q ? aw_held_profile_q : s_awsize == SCALAR_SIZE;
    wire duplicate_awid = (write_owned_q[0] && write_id_q[0] == s_awid)
                       || (write_owned_q[1] && write_id_q[1] == s_awid);
    wire aw_has_space = !write_owned_q[aw_profile] && !duplicate_awid && w_depth_q < 2'd2;
    wire aw_path = !reset && (aw_hold_q || (fresh_allow && aw_has_space
                 && !write_fault_now && !write_protocol_fault));
    assign m_awvalid = aw_path && s_awvalid ? (aw_profile ? 2'b10 : 2'b01) : '0;
    assign s_awready = aw_path && m_awready[aw_profile];
    wire aw_fire = s_awvalid && s_awready;
    wire [1:0] aw_take = aw_fire ? (aw_profile ? 2'b10 : 2'b01) : '0;

    wire head_profile = w_order_q[w_head_q];
    assign w_head_valid = !reset && w_depth_q != 0 && write_owned_q[head_profile]
                       && write_remaining_q[head_profile] != 0;
    assign w_head_profile = w_head_valid && head_profile;
    // Refuse even a real scalar engine's early-W slot before actual AW;
    // a younger AW does not get W while any older record is still owed.
    assign m_wvalid = w_head_valid && s_wvalid ? (head_profile ? 2'b10 : 2'b01) : '0;
    assign s_wready = w_head_valid && m_wready[head_profile];
    wire w_fire = s_wvalid && s_wready;
    wire w_pop = w_fire && write_remaining_q[head_profile] == 9'd1;
    wire [1:0] w_take = w_fire ? (head_profile ? 2'b10 : 2'b01) : '0;

    // Validate against old registered ownership, not a prospective AW or
    // final W edge. An early B with the right numeric ID is still unowned.
    // Refused heads stay refused, even after the old AW/W later transfers.
    wire [1:0] b_match;
    assign b_match[0] = write_owned_q[0] && write_remaining_q[0] == 0 && m_bid[0] == write_id_q[0];
    assign b_match[1] = write_owned_q[1] && write_remaining_q[1] == 0 && m_bid[1] == write_id_q[1];
    logic [1:0] bad_b_head_q;
    wire [1:0] b_eligible = m_bvalid & b_match & ~bad_b_head_q;
    logic b_hold_q, b_held_profile_q, b_prefer_q;
    wire b_profile = b_hold_q ? b_held_profile_q : (b_eligible[b_prefer_q] ? b_prefer_q : !b_prefer_q);
    assign s_bvalid = !reset && b_eligible[b_profile];
    assign s_bid = s_bvalid ? m_bid[b_profile] : '0;
    assign s_bresp = s_bvalid ? m_bresp[b_profile] : '0;
    wire b_fire = s_bvalid && s_bready;
    wire [1:0] b_take = b_fire ? (b_profile ? 2'b10 : 2'b01) : '0;
    assign m_bready = b_take;

    // On a stalled valid B the exact original engine holds its head.
    // A broken held head (outside that contract) fails closed too. An
    // unrelated bad B does not affect a correctly held or payable peer.
    wire [1:0] broken_b_hold = b_hold_q && !b_eligible[b_held_profile_q]
                             ? (b_held_profile_q ? 2'b10 : 2'b01) : '0;
    wire [1:0] bad_b_now = (m_bvalid & ~b_match) | broken_b_hold;
    assign write_fault_now = !reset && (|bad_b_now);

    always_ff @(posedge clk) begin
        if (reset) begin
            aw_hold_q <= 1'b0;
            aw_held_profile_q <= 1'b0;
            b_hold_q <= 1'b0;
            b_held_profile_q <= 1'b0;
            b_prefer_q <= 1'b0;
            bad_b_head_q <= '0;
            write_protocol_fault <= 1'b0;
        end else begin
            if (aw_fire)
                aw_hold_q <= 1'b0;
            else if (|(m_awvalid & ~m_awready)) begin
                aw_hold_q <= 1'b1;
                aw_held_profile_q <= aw_profile;
            end

            if (b_fire) begin
                b_hold_q <= 1'b0;
                b_prefer_q <= !b_profile;
            end else if (s_bvalid) begin
                b_hold_q <= 1'b1;
                b_held_profile_q <= b_profile;
            end

            bad_b_head_q <= bad_b_head_q | bad_b_now;
            if (write_fault_now)
                write_protocol_fault <= 1'b1;
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            write_owned_q <= '0;
            write_id_q <= '0;
            write_remaining_q <= '0;
            w_order_q <= '0;
            w_head_q <= 1'b0;
            w_tail_q <= 1'b0;
            w_depth_q <= '0;
        end else begin
            // Independent old-live B and pre-edge-free AW may pay
            // together on different profiles; no same edge reuse.
            write_owned_q <= (write_owned_q & ~b_take) | aw_take;
            for (integer p = 0; p < 2; ++p) begin
                if (aw_take[p]) begin
                    write_id_q[p] <= s_awid;
                    write_remaining_q[p] <= {1'b0, s_awlen} + 9'd1;
                end else if (w_take[p])
                    write_remaining_q[p] <= write_remaining_q[p] - 9'd1;
            end
            if (aw_fire) begin
                w_order_q[w_tail_q] <= aw_profile;
                w_tail_q <= !w_tail_q;
            end
            if (w_pop)
                w_head_q <= !w_head_q;
            case ({aw_fire, w_pop})
                2'b10: w_depth_q <= w_depth_q + 2'd1;
                2'b01: w_depth_q <= w_depth_q - 2'd1;
                default: ;
            endcase
        end
    end

`ifndef SYNTHESIS
    wire [1:0] w_pending = {write_owned_q[1] && write_remaining_q[1] != 0,
                            write_owned_q[0] && write_remaining_q[0] != 0};
    assert property (@(posedge clk) disable iff (reset)
        $onehot0(m_awvalid) && $onehot0(m_wvalid) && $onehot0(m_bready)
        && (aw_fire == (|(m_awvalid & m_awready)))
        && (w_fire == (|(m_wvalid & m_wready))) && (b_fire == (|(m_bvalid & m_bready))));
    assert property (@(posedge clk) disable iff (reset)
        !fresh_allow && !aw_hold_q |-> !s_awready && m_awvalid == 0);
    assert property (@(posedge clk) disable iff (reset)
        (|(m_awvalid & ~m_awready)) |=>
        $stable({m_awvalid, m_awaddr, m_awid, m_awlen, m_awsize, m_awburst, m_awlock}));
    assert property (@(posedge clk) disable iff (reset)
        (|(m_wvalid & ~m_wready)) |=> $stable({m_wvalid, m_wdata, m_wstrb, m_wlast}));
    assert property (@(posedge clk) disable iff (reset)
        s_bvalid && !s_bready |=> s_bvalid && $stable({b_profile, s_bid, s_bresp}));
    assert property (@(posedge clk) disable iff (reset)
        aw_fire |-> aw_has_space && !duplicate_awid && !(|(aw_take & b_take)));
    assert property (@(posedge clk) disable iff (reset)
        (&write_owned_q) |-> write_id_q[0] != write_id_q[1]);
    assert property (@(posedge clk) disable iff (reset)
        w_depth_q == (2'(w_pending[0]) + 2'(w_pending[1])));
    assert property (@(posedge clk) disable iff (reset)
        w_depth_q != 0 |-> w_head_valid && w_pending[head_profile]);
    assert property (@(posedge clk) disable iff (reset)
        w_depth_q == 2'd2 |-> w_order_q[0] != w_order_q[1]);
    assert property (@(posedge clk) disable iff (reset)
        !w_head_valid |-> !s_wready && m_wvalid == 0);
    assert property (@(posedge clk) disable iff (reset)
        b_fire |-> b_match[b_profile] && !(|(b_take & (bad_b_head_q | bad_b_now))));
    assert property (@(posedge clk) disable iff (reset)
        (m_bready & (bad_b_head_q | bad_b_now)) == 0);
    assert property (@(posedge clk) disable iff (reset)
        write_fault_now |=> write_protocol_fault);
`endif
endmodule
