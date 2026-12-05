// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_bank_arbiter #(
    parameter int NUM_SETS     = VX_l2_moesi_pkg::L2_SIM_SETS,
    parameter int NUM_WAYS     = VX_l2_moesi_pkg::L2_SIM_WAYS,
    parameter int NUM_BANKS    = VX_l2_moesi_pkg::L2_SIM_BANKS,
    parameter int CODE_BITS    = 8 * VX_l2_moesi_pkg::L2_ECC_CODE_W,
    parameter int SET_W        = (NUM_SETS > 1) ? $clog2(NUM_SETS) : 1,
    parameter int WAY_W        = (NUM_WAYS > 1) ? $clog2(NUM_WAYS) : 1,
    parameter int BANK_W       = (NUM_BANKS > 1) ? $clog2(NUM_BANKS) : 1,
    parameter int STARVE_LIMIT = 16
) (
    input  logic                                    clk,
    input  logic                                    reset,
    // Client 0 (Highest priority): Atomic RMW completion writeback
    input  logic                                    amo_wr_valid,
    output logic                                    amo_wr_ready,
    input  logic [SET_W-1:0]                        amo_wr_set,
    input  logic [WAY_W-1:0]                        amo_wr_way,
    input  logic [7:0]                              amo_wr_word_en,
    input  logic [CODE_BITS-1:0]                    amo_wr_cw,
    // Client 1: Demand read/write/fill/amo-read
    input  logic                                    demand_valid,
    output logic                                    demand_ready,
    input  logic                                    demand_write,
    input  logic [SET_W-1:0]                        demand_set,
    input  logic [WAY_W-1:0]                        demand_way,
    input  logic [7:0]                              demand_word_en,
    input  logic [CODE_BITS-1:0]                    demand_wdata_cw,
    // Client 2: Writeback victim read
    input  logic                                    wb_rd_valid,
    output logic                                    wb_rd_ready,
    input  logic [SET_W-1:0]                        wb_rd_set,
    input  logic [WAY_W-1:0]                        wb_rd_way,
    // Client 3 (Lowest priority, starvation-guarded): Background ECC scrubber
    input  logic                                    scrub_valid,
    output logic                                    scrub_ready,
    input  logic                                    scrub_write,
    input  logic [SET_W-1:0]                        scrub_set,
    input  logic [WAY_W-1:0]                        scrub_way,
    input  logic [7:0]                              scrub_word_en,
    input  logic [CODE_BITS-1:0]                    scrub_wdata_cw,
    // Per-bank granted requests out to VX_l2_data_bank
    output logic [NUM_BANKS-1:0]                    bank_req_valid,
    output logic [NUM_BANKS-1:0]                    bank_req_write,
    output logic [NUM_BANKS-1:0]                    bank_req_is_scrub,
    output logic [NUM_BANKS-1:0][SET_W-1:0]         bank_req_set,
    output logic [NUM_BANKS-1:0][WAY_W-1:0]         bank_req_way,
    output logic [NUM_BANKS-1:0][7:0]               bank_req_word_en,
    output logic [NUM_BANKS-1:0][CODE_BITS-1:0]     bank_req_wdata_cw,
    // Bank conflict & arbitration telemetry
    output logic [31:0]                             bank_conflict_cnt_out
);
    `STATIC_ASSERT((NUM_BANKS >= 1) && `IS_POW2(NUM_BANKS), ("VX_l2_bank_arbiter: NUM_BANKS must be pow2"))
    `STATIC_ASSERT((STARVE_LIMIT >= 2), ("VX_l2_bank_arbiter: STARVE_LIMIT must be >= 2"))

    localparam int AGE_W = $clog2(STARVE_LIMIT + 1);

    // -------------------------------------------------------------------------
    // Target Bank Decode per Client (Low-Order Set Interleaving)
    // -------------------------------------------------------------------------
    logic [BANK_W-1:0] amo_bank;
    logic [BANK_W-1:0] demand_bank;
    logic [BANK_W-1:0] wb_bank;
    logic [BANK_W-1:0] scrub_bank;

    if (NUM_BANKS == 1) begin : g_single_bank
        assign amo_bank    = '0;
        assign demand_bank = '0;
        assign wb_bank     = '0;
        assign scrub_bank  = '0;
    end else begin : g_multi_bank
        assign amo_bank    = amo_wr_set[BANK_W-1:0];
        assign demand_bank = demand_set[BANK_W-1:0];
        assign wb_bank     = wb_rd_set[BANK_W-1:0];
        assign scrub_bank  = scrub_set[BANK_W-1:0];
    end

    // -------------------------------------------------------------------------
    // Per-Bank Anti-Starvation Counters for Demand, WB Drain & Patrol Scrub
    // -------------------------------------------------------------------------
    logic [NUM_BANKS-1:0][AGE_W-1:0] demand_wait_age_r;
    logic [NUM_BANKS-1:0][AGE_W-1:0] wb_wait_age_r;
    logic [NUM_BANKS-1:0][AGE_W-1:0] scrub_wait_age_r;
    logic [NUM_BANKS-1:0]            demand_starved;
    logic [NUM_BANKS-1:0]            wb_starved;
    logic [NUM_BANKS-1:0]            scrub_starved;

    logic [NUM_BANKS-1:0]            amo_grant_per_bank;
    logic [NUM_BANKS-1:0]            demand_grant_per_bank;
    logic [NUM_BANKS-1:0]            wb_grant_per_bank;
    logic [NUM_BANKS-1:0]            scrub_grant_per_bank;

    logic [NUM_BANKS-1:0][31:0]      bank_grant_cnt_r;
    logic [NUM_BANKS-1:0][31:0]      bank_stall_cnt_r;

    for (genvar b = 0; b < NUM_BANKS; ++b) begin : g_bank_arb
        logic req_amo_b;
        logic req_demand_b;
        logic req_wb_b;
        logic req_scrub_b;
        logic multi_req_b;

        assign req_amo_b    = amo_wr_valid && (amo_bank == BANK_W'(b));
        assign req_demand_b = demand_valid && (demand_bank == BANK_W'(b));
        assign req_wb_b     = wb_rd_valid  && (wb_bank == BANK_W'(b));
        assign req_scrub_b  = scrub_valid  && (scrub_bank == BANK_W'(b));
        assign multi_req_b  = ($countones({req_amo_b, req_demand_b, req_wb_b, req_scrub_b}) > 1);

        assign demand_starved[b] = (demand_wait_age_r[b] >= AGE_W'(STARVE_LIMIT));
        assign wb_starved[b]     = (wb_wait_age_r[b] >= AGE_W'(STARVE_LIMIT));
        assign scrub_starved[b]  = (scrub_wait_age_r[b] >= AGE_W'(STARVE_LIMIT));

        // Priority order:
        // 1. Atomic RMW completion writeback (always highest to close RMW hazard window)
        // 2. Anti-starvation escalation (Demand -> WB -> Scrub) when age threshold hits
        // 3. Normal strict priority: Demand > WB Drain > Patrol Scrub
        always_comb begin
            amo_grant_per_bank[b]    = 1'b0;
            demand_grant_per_bank[b] = 1'b0;
            wb_grant_per_bank[b]     = 1'b0;
            scrub_grant_per_bank[b]  = 1'b0;
            bank_req_valid[b]        = 1'b0;
            bank_req_write[b]        = 1'b0;
            bank_req_is_scrub[b]     = 1'b0;
            bank_req_set[b]          = '0;
            bank_req_way[b]          = '0;
            bank_req_word_en[b]      = 8'h00;
            bank_req_wdata_cw[b]     = '0;

            if (req_amo_b) begin
                amo_grant_per_bank[b] = 1'b1;
                bank_req_valid[b]     = 1'b1;
                bank_req_write[b]     = 1'b1;
                bank_req_is_scrub[b]  = 1'b0;
                bank_req_set[b]       = amo_wr_set;
                bank_req_way[b]       = amo_wr_way;
                bank_req_word_en[b]   = amo_wr_word_en;
                bank_req_wdata_cw[b]  = amo_wr_cw;
            end else if (req_demand_b && demand_starved[b]) begin
                demand_grant_per_bank[b] = 1'b1;
                bank_req_valid[b]        = 1'b1;
                bank_req_write[b]        = demand_write;
                bank_req_is_scrub[b]     = 1'b0;
                bank_req_set[b]          = demand_set;
                bank_req_way[b]          = demand_way;
                bank_req_word_en[b]      = demand_word_en;
                bank_req_wdata_cw[b]     = demand_wdata_cw;
            end else if (req_wb_b && wb_starved[b]) begin
                wb_grant_per_bank[b] = 1'b1;
                bank_req_valid[b]    = 1'b1;
                bank_req_write[b]    = 1'b0;
                bank_req_is_scrub[b] = 1'b0;
                bank_req_set[b]      = wb_rd_set;
                bank_req_way[b]      = wb_rd_way;
                bank_req_word_en[b]  = 8'hFF;
            end else if (req_scrub_b && scrub_starved[b]) begin
                scrub_grant_per_bank[b] = 1'b1;
                bank_req_valid[b]       = 1'b1;
                bank_req_write[b]       = scrub_write;
                bank_req_is_scrub[b]    = 1'b1;
                bank_req_set[b]         = scrub_set;
                bank_req_way[b]         = scrub_way;
                bank_req_word_en[b]     = scrub_word_en;
                bank_req_wdata_cw[b]    = scrub_wdata_cw;
            end else if (req_demand_b) begin
                demand_grant_per_bank[b] = 1'b1;
                bank_req_valid[b]        = 1'b1;
                bank_req_write[b]        = demand_write;
                bank_req_is_scrub[b]     = 1'b0;
                bank_req_set[b]          = demand_set;
                bank_req_way[b]          = demand_way;
                bank_req_word_en[b]      = demand_word_en;
                bank_req_wdata_cw[b]     = demand_wdata_cw;
            end else if (req_wb_b) begin
                wb_grant_per_bank[b] = 1'b1;
                bank_req_valid[b]    = 1'b1;
                bank_req_write[b]    = 1'b0;
                bank_req_is_scrub[b] = 1'b0;
                bank_req_set[b]      = wb_rd_set;
                bank_req_way[b]      = wb_rd_way;
                bank_req_word_en[b]  = 8'hFF;
            end else if (req_scrub_b) begin
                scrub_grant_per_bank[b] = 1'b1;
                bank_req_valid[b]       = 1'b1;
                bank_req_write[b]       = scrub_write;
                bank_req_is_scrub[b]    = 1'b1;
                bank_req_set[b]         = scrub_set;
                bank_req_way[b]         = scrub_way;
                bank_req_word_en[b]     = scrub_word_en;
                bank_req_wdata_cw[b]    = scrub_wdata_cw;
            end
        end

        always_ff @(posedge clk) begin
            if (reset) begin
                demand_wait_age_r[b] <= '0;
                wb_wait_age_r[b]     <= '0;
                scrub_wait_age_r[b]  <= '0;
                bank_grant_cnt_r[b]  <= 32'd0;
                bank_stall_cnt_r[b]  <= 32'd0;
            end else begin
                if (demand_grant_per_bank[b] || !req_demand_b) begin
                    demand_wait_age_r[b] <= '0;
                end else if (!demand_starved[b]) begin
                    demand_wait_age_r[b] <= demand_wait_age_r[b] + AGE_W'(1);
                end

                if (wb_grant_per_bank[b] || !req_wb_b) begin
                    wb_wait_age_r[b] <= '0;
                end else if (!wb_starved[b]) begin
                    wb_wait_age_r[b] <= wb_wait_age_r[b] + AGE_W'(1);
                end

                if (scrub_grant_per_bank[b] || !req_scrub_b) begin
                    scrub_wait_age_r[b] <= '0;
                end else if (!scrub_starved[b]) begin
                    scrub_wait_age_r[b] <= scrub_wait_age_r[b] + AGE_W'(1);
                end

                if (bank_req_valid[b]) begin
                    bank_grant_cnt_r[b] <= bank_grant_cnt_r[b] + 32'd1;
                end
                if (multi_req_b) begin
                    bank_stall_cnt_r[b] <= bank_stall_cnt_r[b] + 32'd1;
                end
            end
        end
    end

    assign amo_wr_ready = amo_wr_valid && (|amo_grant_per_bank);
    assign demand_ready = demand_valid && (|demand_grant_per_bank);
    assign wb_rd_ready  = wb_rd_valid  && (|wb_grant_per_bank);
    assign scrub_ready  = scrub_valid  && (|scrub_grant_per_bank);

    // -------------------------------------------------------------------------
    // Global Conflict Counter
    // -------------------------------------------------------------------------
    logic [31:0] conflict_cnt_r;
    logic        any_conflict;

    assign any_conflict = (amo_wr_valid && !amo_wr_ready) ||
                          (demand_valid && !demand_ready) ||
                          (wb_rd_valid  && !wb_rd_ready)  ||
                          (scrub_valid  && !scrub_ready);

    always_ff @(posedge clk) begin
        if (reset) begin
            conflict_cnt_r <= 32'd0;
        end else if (any_conflict) begin
            conflict_cnt_r <= conflict_cnt_r + 32'd1;
        end
    end

    assign bank_conflict_cnt_out = conflict_cnt_r;

    `UNUSED_VAR (bank_grant_cnt_r)
    `UNUSED_VAR (bank_stall_cnt_r)

endmodule
