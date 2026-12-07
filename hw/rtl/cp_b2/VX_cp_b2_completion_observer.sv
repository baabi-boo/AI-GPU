// SPDX-License-Identifier: Apache-2.0
// Passive tap for the dedicated, serial VX_cp_completion write port only.
module VX_cp_b2_completion_observer #(
    parameter int SOURCES = 2,
    parameter int WRITER_FIFO_DEPTH = 2 * SOURCES,
    parameter int QID_W = 6,
    parameter int GEN_W = 8,
    parameter int AXI_ID_W = 6
) (
    input wire clk,
    input wire reset,
    input wire retire_evt [SOURCES],
    input wire retire_ready [SOURCES],
    input wire [QID_W-1:0] retire_qid [SOURCES],
    input wire [GEN_W-1:0] retire_gen [SOURCES],
    input wire [63:0] retire_seqnum [SOURCES],
    input wire [63:0] cmpl_addr [SOURCES],

    input wire awvalid,
    input wire awready,
    input wire [63:0] awaddr,
    input wire [AXI_ID_W-1:0] awid,
    input wire [7:0] awlen,
    input wire [2:0] awsize,
    input wire [1:0] awburst,
    input wire wvalid,
    input wire wready,
    input wire [511:0] wdata,
    input wire [63:0] wstrb,
    input wire wlast,
    input wire bvalid,
    input wire bready,
    input wire [AXI_ID_W-1:0] bid,
    input wire [1:0] bresp,

    // Latest terminal receipt per source. No sink backpressure or event FIFO.
    output logic [SOURCES-1:0] watermark_valid,
    output logic [SOURCES-1:0] watermark_update,
    output wire [SOURCES-1:0] watermark_ok,
    output logic [QID_W-1:0] watermark_qid [SOURCES],
    output logic [GEN_W-1:0] watermark_gen [SOURCES],
    output logic [63:0] watermark_seqnum [SOURCES],
    output logic [1:0] watermark_first_bresp [SOURCES],
    output logic [1:0] watermark_second_bresp [SOURCES],
    output logic observer_fault
);
    // The writer's accepted debt is at most its FIFO plus one active pair.
    // First-valid shadows are not debt: the stock writer hasn't enqueued
    // those retirements yet and can accept at most one per clock.
    localparam int CAPACITY = WRITER_FIFO_DEPTH + 1;
    localparam int SRC_W = (SOURCES > 1) ? $clog2(SOURCES) : 1;
    localparam int PTR_W = (CAPACITY > 1) ? $clog2(CAPACITY) : 1;
    localparam int COUNT_W = $clog2(CAPACITY + 1);
    typedef struct packed {
        logic [QID_W-1:0] qid;
        logic [GEN_W-1:0] gen;
        logic [63:0] seqnum;
        logic [63:0] base;
    } metadata_t;
    typedef struct packed {
        logic [SRC_W-1:0] source;
        metadata_t meta;
    } record_t;
    logic [SOURCES-1:0] shadow_valid;
    metadata_t shadow [SOURCES];
    record_t records [CAPACITY];
    logic [PTR_W-1:0] wr_ptr, rd_ptr;
    logic [COUNT_W-1:0] used;
    wire empty = (used == 0);
    wire full = (used == COUNT_W'(CAPACITY));
    record_t front;
    assign front = records[rd_ptr];

    function automatic logic [PTR_W-1:0] bump(input logic [PTR_W-1:0] ptr);
        return (ptr == PTR_W'(CAPACITY - 1)) ? '0 : ptr + 1'b1;
    endfunction

    typedef enum logic [2:0] {
        FIRST_AW, FIRST_W, FIRST_B, SECOND_AW, SECOND_W, SECOND_B
    } phase_t;
    phase_t phase;
    logic [AXI_ID_W-1:0] awid_r;
    logic [1:0] first_bresp;
    wire aw_fire = awvalid && awready;
    wire w_fire = wvalid && wready;
    wire b_fire = bvalid && bready;
    wire pop = (phase == SECOND_B) && b_fire;
    wire [63:0] expected_addr = front.meta.base + ((phase == SECOND_AW) ? 64'd64 : 64'd0);

    logic push, retire_fault, bus_fault;
    logic [SRC_W-1:0] accepted_source;
    always_comb begin
        push = 1'b0;
        accepted_source = '0;
        retire_fault = 1'b0;
        for (int i = 0; i < SOURCES; ++i) begin
            if (shadow_valid[i] && !retire_evt[i])
                retire_fault = 1'b1;
            if (retire_ready[i]) begin
                if (!retire_evt[i] || !shadow_valid[i] || push) begin
                    retire_fault = 1'b1;
                end else begin
                    push = 1'b1;
                    accepted_source = SRC_W'(i);
                end
            end
        end
    end

    always_comb begin
        bus_fault = 1'b0;
        if (aw_fire) begin
            // Both lines must be wholly inside a non-wrapping address range.
            if (empty || (phase != FIRST_AW && phase != SECOND_AW) ||
                front.meta.base[5:0] != 6'd0 || front.meta.base[63:6] == '1 ||
                awaddr != expected_addr || awlen != 8'd0 || awsize != 3'd6 || awburst != 2'b01 ||
                (phase == SECOND_AW && awid != awid_r))
                bus_fault = 1'b1;
        end
        if (w_fire && (empty || (phase != FIRST_W && phase != SECOND_W) ||
                       wdata != {448'd0, front.meta.seqnum} || wstrb != '1 || !wlast))
            bus_fault = 1'b1;
        if (b_fire && (empty || (phase != FIRST_B && phase != SECOND_B) || bid != awid_r))
            bus_fault = 1'b1;
    end
    wire fault_now = retire_fault || bus_fault || (push && full && !pop);

    for (genvar i = 0; i < SOURCES; ++i) begin : g_watermark
        assign watermark_ok[i] = watermark_valid[i] &&
            watermark_first_bresp[i] == 2'b00 && watermark_second_bresp[i] == 2'b00;
`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset)
            watermark_update[i] |-> watermark_valid[i] && !observer_fault &&
              $past(pop && !fault_now && !observer_fault && front.source == SRC_W'(i)));
        assert property (@(posedge clk) disable iff (reset)
            watermark_valid[i] && !watermark_update[i] && $past(watermark_valid[i]) |->
              $stable({watermark_qid[i], watermark_gen[i], watermark_seqnum[i],
                       watermark_first_bresp[i], watermark_second_bresp[i]}));
`endif
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            shadow_valid <= '0;
            wr_ptr <= '0;
            rd_ptr <= '0;
            used <= '0;
            phase <= FIRST_AW;
            awid_r <= '0;
            first_bresp <= '0;
            observer_fault <= 1'b0;
            watermark_valid <= '0;
            watermark_update <= '0;
            for (int i = 0; i < SOURCES; ++i) begin
                shadow[i] <= '0;
                watermark_qid[i] <= '0;
                watermark_gen[i] <= '0;
                watermark_seqnum[i] <= '0;
                watermark_first_bresp[i] <= '0;
                watermark_second_bresp[i] <= '0;
            end
        end else begin
            watermark_update <= '0;
            if (!observer_fault) begin
                if (fault_now) begin
                    // Keep forensic fields but withdraw their validity. The
                    // writer continues independently; only coordinated reset
                    // can restore stream correlation.
                    observer_fault <= 1'b1;
                    watermark_valid <= '0;
                end else begin
                    for (int i = 0; i < SOURCES; ++i) begin
                        if (retire_evt[i] && !shadow_valid[i]) begin
                            shadow_valid[i] <= 1'b1;
                            shadow[i] <= '{qid: retire_qid[i], gen: retire_gen[i],
                                           seqnum: retire_seqnum[i], base: cmpl_addr[i]};
                        end
                    end
                    if (push) begin
                        records[wr_ptr] <= '{source: accepted_source, meta: shadow[accepted_source]};
                        wr_ptr <= bump(wr_ptr);
                        shadow_valid[accepted_source] <= 1'b0;
                    end
                    if (pop)
                        rd_ptr <= bump(rd_ptr);
                    case ({push, pop})
                        2'b10: used <= used + 1'b1;
                        2'b01: used <= used - 1'b1;
                        default: ;
                    endcase

                    case (phase)
                        FIRST_AW: if (aw_fire) begin
                            awid_r <= awid;
                            phase <= FIRST_W;
                        end
                        FIRST_W: if (w_fire)
                            phase <= FIRST_B;
                        FIRST_B: if (b_fire) begin
                            first_bresp <= bresp;
                            phase <= SECOND_AW;
                        end
                        SECOND_AW: if (aw_fire)
                            phase <= SECOND_W;
                        SECOND_W: if (w_fire)
                            phase <= SECOND_B;
                        SECOND_B: if (pop) begin
                            watermark_valid[front.source] <= 1'b1;
                            watermark_update[front.source] <= 1'b1;
                            watermark_qid[front.source] <= front.meta.qid;
                            watermark_gen[front.source] <= front.meta.gen;
                            watermark_seqnum[front.source] <= front.meta.seqnum;
                            watermark_first_bresp[front.source] <= first_bresp;
                            watermark_second_bresp[front.source] <= bresp;
                            phase <= FIRST_AW;
                        end
                        default: phase <= FIRST_AW;
                    endcase
                end
            end
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset) used <= COUNT_W'(CAPACITY));
    assert property (@(posedge clk) disable iff (reset) phase != FIRST_AW |-> !empty);
    assert property (@(posedge clk) disable iff (reset)
        observer_fault |-> !(|watermark_valid) && !(|watermark_update));
    assert property (@(posedge clk) disable iff (reset) observer_fault |=> observer_fault);
`endif
endmodule
