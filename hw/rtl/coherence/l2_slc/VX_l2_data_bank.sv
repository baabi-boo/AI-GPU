// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_data_bank #(
    parameter int NUM_SETS   = VX_l2_moesi_pkg::L2_SIM_SETS,
    parameter int NUM_WAYS   = VX_l2_moesi_pkg::L2_SIM_WAYS,
    parameter int NUM_BANKS  = VX_l2_moesi_pkg::L2_SIM_BANKS,
    parameter int CODE_BITS  = 8 * VX_l2_moesi_pkg::L2_ECC_CODE_W, // 576 bits per 64B sector
    parameter int SET_W      = (NUM_SETS > 1) ? $clog2(NUM_SETS) : 1,
    parameter int WAY_W      = (NUM_WAYS > 1) ? $clog2(NUM_WAYS) : 1,
    parameter int BANK_W     = (NUM_BANKS > 1) ? $clog2(NUM_BANKS) : 1
) (
    input  logic                                    clk,
    input  logic                                    reset,
    // Per-bank granted command interface (from bank arbiter)
    input  logic [NUM_BANKS-1:0]                    bank_req_valid,
    input  logic [NUM_BANKS-1:0]                    bank_req_write,
    input  logic [NUM_BANKS-1:0]                    bank_req_is_scrub,
    input  logic [NUM_BANKS-1:0][SET_W-1:0]         bank_req_set,
    input  logic [NUM_BANKS-1:0][WAY_W-1:0]         bank_req_way,
    input  logic [NUM_BANKS-1:0][7:0]               bank_req_word_en,
    input  logic [NUM_BANKS-1:0][CODE_BITS-1:0]     bank_req_wdata_cw,
    // Registered 1-cycle bank read/ack outputs
    output logic [NUM_BANKS-1:0]                    bank_rsp_valid,
    output logic [NUM_BANKS-1:0]                    bank_rsp_was_write,
    output logic [NUM_BANKS-1:0]                    bank_rsp_was_scrub,
    output logic [NUM_BANKS-1:0][SET_W-1:0]         bank_rsp_set,
    output logic [NUM_BANKS-1:0][WAY_W-1:0]         bank_rsp_way,
    output logic [NUM_BANKS-1:0][CODE_BITS-1:0]     bank_rsp_rdata_cw
);
    import VX_l2_moesi_pkg::*;

    `STATIC_ASSERT((NUM_SETS >= 1) && `IS_POW2(NUM_SETS), ("VX_l2_data_bank: NUM_SETS must be pow2"))
    `STATIC_ASSERT((NUM_WAYS >= 1), ("VX_l2_data_bank: NUM_WAYS must be >= 1"))
    `STATIC_ASSERT((NUM_BANKS >= 1) && `IS_POW2(NUM_BANKS), ("VX_l2_data_bank: NUM_BANKS must be pow2"))
    `STATIC_ASSERT((CODE_BITS == 576), ("VX_l2_data_bank: CODE_BITS must be 576 (8x72b)"))
    `STATIC_ASSERT((NUM_SETS >= NUM_BANKS), ("VX_l2_data_bank: NUM_SETS must be >= NUM_BANKS"))

    localparam int SETS_PER_BANK = NUM_SETS / NUM_BANKS;
    localparam int BANK_SET_W    = (SETS_PER_BANK > 1) ? $clog2(SETS_PER_BANK) : 1;
    localparam int BANK_DEPTH    = SETS_PER_BANK * NUM_WAYS;
    localparam int BANK_ADDR_W   = (BANK_DEPTH > 1) ? $clog2(BANK_DEPTH) : 1;
    localparam int ECC_WORD_W    = L2_ECC_CODE_W; // 72

    localparam logic [CODE_BITS-1:0] ZERO_CW = {CODE_BITS{1'b0}};

    // -------------------------------------------------------------------------
    // Per-Bank 72-bit Word-Enable Single-Port SRAM Arrays + Power-Gating &
    // Scrub-Safe Bypass Tracking
    // -------------------------------------------------------------------------
    logic [NUM_BANKS-1:0][31:0] bank_rd_cnt_r;
    logic [NUM_BANKS-1:0][31:0] bank_wr_cnt_r;
    logic [NUM_BANKS-1:0][31:0] bank_scrub_rd_cnt_r;
    logic [NUM_BANKS-1:0][31:0] bank_scrub_wr_cnt_r;
    logic [NUM_BANKS-1:0][31:0] bank_idle_cnt_r;
    logic [NUM_BANKS-1:0][31:0] bank_partial_wr_cnt_r;

    for (genvar b = 0; b < NUM_BANKS; ++b) begin : g_banks
        logic [BANK_SET_W-1:0]  local_set;
        logic [BANK_ADDR_W-1:0] bank_addr;
        logic                   do_read;
        logic                   do_write;
        logic [7:0]             wr_word_mask;
        logic [CODE_BITS-1:0]   ram_rdata;
        logic                   is_partial_wr;
        logic [15:0]            idle_streak_r;
        logic                   bank_low_power_r;

        if (SETS_PER_BANK > 1) begin : g_multi_set
            assign local_set = bank_req_set[b][SET_W-1:BANK_W];
            assign bank_addr = {local_set, bank_req_way[b]};
        end else begin : g_single_set
            assign local_set = '0;
            assign bank_addr = bank_req_way[b];
        end

        assign do_write      = bank_req_valid[b] && bank_req_write[b];
        assign do_read       = bank_req_valid[b] && !bank_req_write[b];
        assign wr_word_mask  = bank_req_word_en[b];
        assign is_partial_wr = do_write && (wr_word_mask != 8'hFF);

        // 8 parallel 72-bit codeword lanes per bank for atomic word-granular RMW & scrub writes
        VX_sp_ram #(
            .DATAW       (CODE_BITS),
            .SIZE        (BANK_DEPTH),
            .WRENW       (8),
            .OUT_REG     (1),
            .LUTRAM      (0),
            .RDW_MODE    ("W"),
            .RESET_RAM   (1),
            .INIT_ENABLE (1),
            .INIT_VALUE  (ZERO_CW)
        ) u_bank_sram (
            .clk   (clk),
            .reset (reset),
            .read  (do_read),
            .write (do_write),
            .wren  (wr_word_mask),
            .addr  (bank_addr),
            .wdata (bank_req_wdata_cw[b]),
            .rdata (ram_rdata)
        );

        // Registered 1-cycle response alignment + per-bank activity/power counters
        logic             rsp_valid_r;
        logic             rsp_was_write_r;
        logic             rsp_was_scrub_r;
        logic [SET_W-1:0] rsp_set_r;
        logic [WAY_W-1:0] rsp_way_r;
        logic [7:0]       rsp_word_en_r;

        always_ff @(posedge clk) begin
            if (reset) begin
                rsp_valid_r              <= 1'b0;
                rsp_was_write_r          <= 1'b0;
                rsp_was_scrub_r          <= 1'b0;
                rsp_set_r                <= '0;
                rsp_way_r                <= '0;
                rsp_word_en_r            <= 8'h00;
                idle_streak_r            <= 16'd0;
                bank_low_power_r         <= 1'b0;
                bank_rd_cnt_r[b]         <= 32'd0;
                bank_wr_cnt_r[b]         <= 32'd0;
                bank_scrub_rd_cnt_r[b]   <= 32'd0;
                bank_scrub_wr_cnt_r[b]   <= 32'd0;
                bank_idle_cnt_r[b]       <= 32'd0;
                bank_partial_wr_cnt_r[b] <= 32'd0;
            end else begin
                rsp_valid_r <= bank_req_valid[b];
                if (bank_req_valid[b]) begin
                    rsp_was_write_r <= bank_req_write[b];
                    rsp_was_scrub_r <= bank_req_is_scrub[b];
                    rsp_set_r       <= bank_req_set[b];
                    rsp_way_r       <= bank_req_way[b];
                    rsp_word_en_r   <= bank_req_word_en[b];
                    idle_streak_r   <= 16'd0;
                    bank_low_power_r <= 1'b0;

                    if (bank_req_is_scrub[b]) begin
                        if (bank_req_write[b]) begin
                            bank_scrub_wr_cnt_r[b] <= bank_scrub_wr_cnt_r[b] + 32'd1;
                        end else begin
                            bank_scrub_rd_cnt_r[b] <= bank_scrub_rd_cnt_r[b] + 32'd1;
                        end
                    end else begin
                        if (bank_req_write[b]) begin
                            bank_wr_cnt_r[b] <= bank_wr_cnt_r[b] + 32'd1;
                        end else begin
                            bank_rd_cnt_r[b] <= bank_rd_cnt_r[b] + 32'd1;
                        end
                    end
                    if (is_partial_wr) begin
                        bank_partial_wr_cnt_r[b] <= bank_partial_wr_cnt_r[b] + 32'd1;
                    end
                end else begin
                    bank_idle_cnt_r[b] <= bank_idle_cnt_r[b] + 32'd1;
                    if (idle_streak_r < 16'd64) begin
                        idle_streak_r <= idle_streak_r + 16'd1;
                    end else begin
                        bank_low_power_r <= 1'b1;
                    end
                end
            end
        end

        assign bank_rsp_valid[b]     = rsp_valid_r;
        assign bank_rsp_was_write[b] = rsp_was_write_r;
        assign bank_rsp_was_scrub[b] = rsp_was_scrub_r;
        assign bank_rsp_set[b]       = rsp_set_r;
        assign bank_rsp_way[b]       = rsp_way_r;
        assign bank_rsp_rdata_cw[b]  = ram_rdata;

        `UNUSED_VAR (local_set)
        `UNUSED_VAR (rsp_word_en_r)
        `UNUSED_VAR (bank_low_power_r)
    end

    `UNUSED_VAR (ECC_WORD_W)
    `UNUSED_VAR (bank_rd_cnt_r)
    `UNUSED_VAR (bank_wr_cnt_r)
    `UNUSED_VAR (bank_scrub_rd_cnt_r)
    `UNUSED_VAR (bank_scrub_wr_cnt_r)
    `UNUSED_VAR (bank_idle_cnt_r)
    `UNUSED_VAR (bank_partial_wr_cnt_r)

endmodule
