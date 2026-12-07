// SPDX-License-Identifier: Apache-2.0
//
// Opt-in two-deep ordered DXA byte-read front end. Each slot owns an
// unchanged byte reader and an exclusive client of the same beat guard.
// The child owns aperture checks, beat splitting and little-endian stitch.
// An early narrow result stays in its child until it reaches the queue
// head and the host accepts it; there is no result reordering or copy.
//
// The trusted binder supplies two dedicated READ clients and coordinates
// reset with the guard/native/PHY. Both private client-local tags may be
// equal because lane identity comes from that exclusive binding. This is
// not an address grant, cache, timeout or protection from equal-tag replay.
module VX_dxa_v2_hbm_two_slot_read #(
    parameter integer ADDR_WIDTH = 48,
    parameter integer HBM_ADDR_WIDTH = 25,
    parameter integer HOST_TAG_BITS = 8,
    parameter integer GUARD_TAG_BITS = 8,
    parameter logic [GUARD_TAG_BITS-1:0] READ_TAG = GUARD_TAG_BITS'(8'hd0)
) (
    input  wire                                      clk,
    input  wire                                      reset,

    input  wire                                      req_valid,
    output wire                                      req_ready,
    input  wire [ADDR_WIDTH-1:0]                     req_addr,
    input  wire [1:0]                                req_size,
    input  wire [HOST_TAG_BITS-1:0]                  req_tag,

    output wire                                      rsp_valid,
    input  wire                                      rsp_ready,
    output wire [HOST_TAG_BITS-1:0]                  rsp_tag,
    output wire [63:0]                               rsp_data,
    output wire                                      rsp_corrected,
    output wire                                      rsp_error,

    output wire [1:0]                                guard_req_valid,
    input  wire [1:0]                                guard_req_ready,
    output wire [1:0][1:0]                           guard_req_op,
    output wire [1:0][HBM_ADDR_WIDTH-1:0]             guard_req_beat,
    output wire [1:0][GUARD_TAG_BITS-1:0]            guard_req_tag,
    output wire [1:0][511:0]                         guard_req_data,
    output wire [1:0][63:0]                          guard_req_strobe,
    input  wire [1:0]                                guard_rsp_valid,
    output wire [1:0]                                guard_rsp_ready,
    input  wire [1:0][1:0]                           guard_rsp_op,
    input  wire [1:0][GUARD_TAG_BITS-1:0]            guard_rsp_tag,
    input  wire [1:0][511:0]                         guard_rsp_data,
    input  wire [1:0]                                guard_rsp_corrected,
    input  wire [1:0]                                guard_rsp_error,

    output wire [1:0]                                slot_busy,
    output logic [1:0]                               guard_protocol_fault
);
    localparam [1:0] GUARD_READ = 2'd0;
    logic head_q, tail_q;
    logic [1:0] occupied_q, read_pending_q, read_poison_q;
    logic [1:0][HOST_TAG_BITS-1:0] host_tag_q;

    wire [1:0] child_req_valid, child_req_ready, child_rsp_valid, child_rsp_ready;
    wire [1:0] child_rsp_corrected, child_rsp_error;
    wire [1:0][63:0] child_rsp_data;
    wire [1:0] child_req_fire = child_req_valid & child_req_ready;
    wire [1:0] child_rsp_fire = child_rsp_valid & child_rsp_ready;
    wire [1:0] read_req_fire = guard_req_valid & guard_req_ready;
    wire [1:0] read_terminal_fire, untrusted_echo;

    // A truly free tail can accept even while the occupied head retires.
    // A full queue cannot recycle its retiring slot on the same edge.
    assign slot_busy = !reset ? occupied_q : '0;
    assign req_ready = !reset && !occupied_q[tail_q] && child_req_ready[tail_q];
    wire req_fire = req_valid && req_ready;
    assign rsp_valid = !reset && occupied_q[head_q] && child_rsp_valid[head_q];
    assign rsp_tag = rsp_valid ? host_tag_q[head_q] : '0;
    assign rsp_data = rsp_valid ? child_rsp_data[head_q] : '0;
    assign rsp_corrected = rsp_valid && child_rsp_corrected[head_q];
    assign rsp_error = rsp_valid && child_rsp_error[head_q];
    wire rsp_fire = rsp_valid && rsp_ready;

    for (genvar slot = 0; slot < 2; ++slot) begin : g_slot
        localparam logic SLOT = 1'(slot);
        wire hbm_req_valid, hbm_req_ready, hbm_rsp_valid, hbm_rsp_ready;

        assign child_req_valid[slot] = !reset && req_valid && tail_q == SLOT && !occupied_q[slot];
        assign child_rsp_ready[slot] = !reset && rsp_ready && head_q == SLOT && occupied_q[slot];

        assign guard_req_valid[slot] = !reset && occupied_q[slot] && !read_pending_q[slot] && hbm_req_valid;
        assign hbm_req_ready = !reset && occupied_q[slot] && !read_pending_q[slot] && guard_req_ready[slot];
        assign guard_req_op[slot] = GUARD_READ;
        assign guard_req_data[slot] = '0;
        assign guard_req_strobe[slot] = '0;

        // The bound beat guard returns a registered terminal strictly
        // after admission. A failed READ has neither data nor correction.
        // A wrong shape cannot be adopted as payment of the real debt.
        wire payload_ok = !guard_rsp_error[slot]
                       || (!guard_rsp_corrected[slot] && guard_rsp_data[slot] == 0);
        wire guard_match = read_pending_q[slot] && guard_rsp_op[slot] == GUARD_READ
                         && guard_rsp_tag[slot] == READ_TAG && payload_ok;
        assign guard_rsp_ready[slot] = !reset && (!guard_match || hbm_rsp_ready);
        assign hbm_rsp_valid = !reset && guard_rsp_valid[slot] && guard_match;
        wire echo_fire = guard_rsp_valid[slot] && guard_rsp_ready[slot];
        assign read_terminal_fire[slot] = echo_fire && guard_match;
        assign untrusted_echo[slot] = echo_fire && !guard_match;
        wire normalized_error = guard_rsp_error[slot] || read_poison_q[slot];
        wire [511:0] normalized_data = normalized_error ? '0 : guard_rsp_data[slot];

        VX_dxa_v2_hbm_read #(
            .ADDR_WIDTH(ADDR_WIDTH), .HBM_ADDR_WIDTH(HBM_ADDR_WIDTH), .HBM_DATA_BITS(512),
            .HBM_TAG_WIDTH(GUARD_TAG_BITS), .READ_TAG(READ_TAG)
        ) u_read (
            .clk, .reset,
            .dxa_req_valid(child_req_valid[slot]), .dxa_req_ready(child_req_ready[slot]),
            .dxa_req_addr(req_addr), .dxa_req_size(req_size),
            .dxa_rsp_valid(child_rsp_valid[slot]), .dxa_rsp_ready(child_rsp_ready[slot]),
            .dxa_rsp_data(child_rsp_data[slot]), .dxa_rsp_corrected(child_rsp_corrected[slot]),
            .dxa_rsp_error(child_rsp_error[slot]),
            .hbm_req_valid, .hbm_req_ready, .hbm_req_addr(guard_req_beat[slot]),
            .hbm_req_tag(guard_req_tag[slot]),
            .hbm_rsp_valid, .hbm_rsp_ready, .hbm_rsp_write(1'b0),
            .hbm_rsp_tag(guard_rsp_tag[slot]), .hbm_rsp_data(normalized_data),
            .hbm_rsp_corrected(guard_rsp_corrected[slot] && !normalized_error),
            .hbm_rsp_error(normalized_error)
        );

`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset)
            guard_req_valid[slot] && !guard_req_ready[slot] |=> guard_req_valid[slot]
            && $stable({guard_req_beat[slot], guard_req_tag[slot]}));
        assert property (@(posedge clk) disable iff (reset)
            read_terminal_fire[slot] |-> read_pending_q[slot] && hbm_rsp_ready && payload_ok);
        assert property (@(posedge clk) disable iff (reset)
            untrusted_echo[slot] && read_pending_q[slot] |=>
            read_pending_q[slot] && read_poison_q[slot]);
        assert property (@(posedge clk) disable iff (reset)
            child_rsp_fire[slot] |-> !read_pending_q[slot]);
`endif
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            head_q <= 1'b0;
            tail_q <= 1'b0;
            occupied_q <= '0;
            host_tag_q <= '0;
            read_pending_q <= '0;
            read_poison_q <= '0;
            guard_protocol_fault <= '0;
        end else begin
            if (req_fire)
                tail_q <= !tail_q;
            if (rsp_fire)
                head_q <= !head_q;

            guard_protocol_fault <= guard_protocol_fault | untrusted_echo;
            for (integer slot = 0; slot < 2; ++slot) begin
                if (child_req_fire[slot]) begin
                    occupied_q[slot] <= 1'b1;
                    host_tag_q[slot] <= req_tag;
                end else if (child_rsp_fire[slot]) begin
                    occupied_q[slot] <= 1'b0;
                end

                if (read_terminal_fire[slot]) begin
                    read_pending_q[slot] <= 1'b0;
                    read_poison_q[slot] <= 1'b0;
                end else begin
                    if (read_req_fire[slot])
                        read_pending_q[slot] <= 1'b1;
                    // Diagnose orphans, but poison only an already offered
                    // or truly outstanding physical request on this lane.
                    if (untrusted_echo[slot] && (guard_req_valid[slot] || read_pending_q[slot]))
                        read_poison_q[slot] <= 1'b1;
                end
            end
        end
    end

`ifndef SYNTHESIS
    initial begin
        if (ADDR_WIDTH < 6 || HBM_ADDR_WIDTH < 1 || HBM_ADDR_WIDTH > 25
            || HOST_TAG_BITS < 1 || GUARD_TAG_BITS < 1)
            $fatal(1, "VX_dxa_v2_hbm_two_slot_read: unsupported address or tag width");
    end
`endif

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        $onehot0(child_req_fire) && $onehot0(child_rsp_fire)
        && (req_fire == (|child_req_fire)) && (rsp_fire == (|child_rsp_fire)));
    assert property (@(posedge clk) disable iff (reset)
        (head_q == tail_q) == (occupied_q == 2'b00 || occupied_q == 2'b11));
    assert property (@(posedge clk) disable iff (reset)
        (|occupied_q) |-> occupied_q[head_q]);
    assert property (@(posedge clk) disable iff (reset)
        occupied_q == 2'b11 |-> !req_ready);
    assert property (@(posedge clk) disable iff (reset)
        req_fire && rsp_fire |-> head_q != tail_q);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid && $stable({rsp_tag, rsp_data, rsp_corrected, rsp_error}));
    assert property (@(posedge clk) disable iff (reset)
        rsp_error |-> rsp_data == 0 && !rsp_corrected);
`endif
endmodule
