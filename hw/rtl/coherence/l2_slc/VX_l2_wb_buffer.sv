// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_wb_buffer #(
    parameter int WB_DEPTH = VX_l2_moesi_pkg::L2_SIM_WB_DEPTH
) (
    input  logic                                    clk,
    input  logic                                    reset,
    // Enqueue dirty victim sector
    input  logic                                    enq_valid,
    output logic                                    enq_ready,
    input  logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] enq_txn_id,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     enq_addr,
    input  logic [VX_l2_moesi_pkg::L2_SECTOR_BITS-1:0] enq_data,
    input  logic [2:0]                              enq_mig_part_id,
    input  logic                                    enq_poison,
    // Address-match snoop/hit forwarding for in-flight evicted lines
    input  logic                                    snoop_valid,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     snoop_addr,
    output logic                                    snoop_hit,
    output logic [VX_l2_moesi_pkg::L2_SECTOR_BITS-1:0] snoop_data,
    output logic                                    snoop_poison,
    // Backing memory drain interface (p2_backing_mem_req_t)
    output VX_p2_coh_bridge_pkg::p2_backing_mem_req_t wb_mem_req,
    input  logic                                    wb_mem_req_ready,
    // Status & telemetry
    output logic                                    wb_full,
    output logic                                    wb_empty,
    output logic [$clog2(WB_DEPTH):0]               wb_occ_count,
    output logic [31:0]                             wb_count_out
);
    import VX_l2_moesi_pkg::*;
    import VX_p2_coh_bridge_pkg::*;

    localparam int PTR_W = (WB_DEPTH > 1) ? $clog2(WB_DEPTH) : 1;
    localparam int OCC_W = $clog2(WB_DEPTH) + 1;

    `STATIC_ASSERT((WB_DEPTH >= 1) && `IS_POW2(WB_DEPTH),
                   ("VX_l2_wb_buffer: WB_DEPTH must be a power of 2"))

    typedef struct packed {
        logic                      valid;
        logic [L2_TXN_ID_W-1:0]    txn_id;
        logic [L2_PA_W-1:0]        addr;
        logic [L2_SECTOR_BITS-1:0] data;
        logic [2:0]                mig_part_id;
        logic                      poison;
    } wb_entry_t;

    // -------------------------------------------------------------------------
    // Circular Writeback Queue + Associative Address Snoop CAM
    // -------------------------------------------------------------------------
    wb_entry_t [WB_DEPTH-1:0] entries_r;
    logic [PTR_W-1:0]         head_ptr_r;
    logic [PTR_W-1:0]         tail_ptr_r;
    logic [OCC_W-1:0]         occ_cnt_r;
    logic [31:0]              wb_drain_cnt_r;
    logic [31:0]              wb_snoop_hit_cnt_r;

    logic do_enq;
    logic do_drain;

    `UNUSED_VAR (snoop_addr[5:0])

    assign wb_empty     = (occ_cnt_r == '0);
    assign wb_full      = (occ_cnt_r == OCC_W'(WB_DEPTH));
    assign wb_occ_count = occ_cnt_r;
    assign wb_count_out = wb_drain_cnt_r;

    // Allow enqueue when not full, or simultaneously draining head while enqueuing
    assign enq_ready = (~wb_full) || (wb_mem_req.valid && wb_mem_req_ready);
    assign do_enq    = enq_valid && enq_ready;
    assign do_drain  = wb_mem_req.valid && wb_mem_req_ready;

    // Drive oldest pending dirty line to backing memory
    always_comb begin
        wb_mem_req = '0;
        if (!wb_empty && entries_r[head_ptr_r].valid) begin
            wb_mem_req.valid       = 1'b1;
            wb_mem_req.is_write    = 1'b1;
            wb_mem_req.txn_id      = entries_r[head_ptr_r].txn_id;
            wb_mem_req.addr        = entries_r[head_ptr_r].addr;
            wb_mem_req.wdata       = entries_r[head_ptr_r].data;
            wb_mem_req.wstrb       = {64{1'b1}};
            wb_mem_req.mig_part_id = entries_r[head_ptr_r].mig_part_id;
            wb_mem_req.poison      = entries_r[head_ptr_r].poison;
        end
    end

    // -------------------------------------------------------------------------
    // Snoop Hit Forwarding (64B Sector Aligned Match, Youngest Entry Priority)
    // -------------------------------------------------------------------------
    logic [WB_DEPTH-1:0] snoop_match_vec;
    for (genvar i = 0; i < WB_DEPTH; ++i) begin : g_wb_snoop
        assign snoop_match_vec[i] = snoop_valid && entries_r[i].valid &&
                                    (entries_r[i].addr[L2_PA_W-1:6] == snoop_addr[L2_PA_W-1:6]);
    end

    always_comb begin
        snoop_hit    = 1'b0;
        snoop_data   = '0;
        snoop_poison = 1'b0;
        for (int offset = 0; offset < WB_DEPTH; ++offset) begin
            logic [PTR_W-1:0] idx;
            idx = head_ptr_r + PTR_W'(offset);
            if (snoop_match_vec[idx]) begin
                snoop_hit    = 1'b1;
                snoop_data   = entries_r[idx].data;
                snoop_poison = entries_r[idx].poison;
            end
        end
    end

    // -------------------------------------------------------------------------
    // Sequential Enqueue / Drain State Machine
    // -------------------------------------------------------------------------
    always_ff @(posedge clk) begin
        if (reset) begin
            for (int i = 0; i < WB_DEPTH; ++i) begin
                entries_r[i] <= '0;
            end
            head_ptr_r         <= '0;
            tail_ptr_r         <= '0;
            occ_cnt_r          <= '0;
            wb_drain_cnt_r     <= 32'd0;
            wb_snoop_hit_cnt_r <= 32'd0;
        end else begin
            if (snoop_hit) begin
                wb_snoop_hit_cnt_r <= wb_snoop_hit_cnt_r + 32'd1;
            end

            if (do_drain) begin
                entries_r[head_ptr_r].valid <= 1'b0;
                head_ptr_r                  <= head_ptr_r + PTR_W'(1);
                wb_drain_cnt_r              <= wb_drain_cnt_r + 32'd1;
            end

            if (do_enq) begin
                entries_r[tail_ptr_r].valid       <= 1'b1;
                entries_r[tail_ptr_r].txn_id      <= enq_txn_id;
                entries_r[tail_ptr_r].addr        <= enq_addr;
                entries_r[tail_ptr_r].data        <= enq_data;
                entries_r[tail_ptr_r].mig_part_id <= enq_mig_part_id;
                entries_r[tail_ptr_r].poison      <= enq_poison;
                tail_ptr_r                        <= tail_ptr_r + PTR_W'(1);
            end

            case ({do_enq, do_drain})
                2'b10:   occ_cnt_r <= occ_cnt_r + OCC_W'(1);
                2'b01:   occ_cnt_r <= occ_cnt_r - OCC_W'(1);
                default: occ_cnt_r <= occ_cnt_r;
            endcase
        end
    end

    `UNUSED_VAR (wb_snoop_hit_cnt_r)

endmodule
