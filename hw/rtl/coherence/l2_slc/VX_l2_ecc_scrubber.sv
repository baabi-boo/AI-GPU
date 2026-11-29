// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_ecc_scrubber #(
    parameter int NUM_SETS   = VX_l2_moesi_pkg::L2_SIM_SETS,
    parameter int NUM_WAYS   = VX_l2_moesi_pkg::L2_SIM_WAYS,
    parameter int NUM_BANKS  = VX_l2_moesi_pkg::L2_SIM_BANKS,
    parameter int CODE_BITS  = 8 * VX_l2_moesi_pkg::L2_ECC_CODE_W,
    parameter int SET_W      = (NUM_SETS > 1) ? $clog2(NUM_SETS) : 1,
    parameter int WAY_W      = (NUM_WAYS > 1) ? $clog2(NUM_WAYS) : 1,
    parameter int SCRUB_INTERVAL = 4
) (
    input  logic                                    clk,
    input  logic                                    reset,
    input  logic                                    scrub_en,
    // Arbiter request port
    output logic                                    scrub_req_valid,
    input  logic                                    scrub_req_ready,
    output logic                                    scrub_req_write,
    output logic [SET_W-1:0]                        scrub_req_set,
    output logic [WAY_W-1:0]                        scrub_req_way,
    output logic [7:0]                              scrub_req_word_en,
    output logic [CODE_BITS-1:0]                    scrub_req_wdata_cw,
    // Bank response routed back from data bank when bank_rsp_was_scrub=1
    input  logic [NUM_BANKS-1:0]                    bank_rsp_valid,
    input  logic [NUM_BANKS-1:0]                    bank_rsp_was_write,
    input  logic [NUM_BANKS-1:0]                    bank_rsp_was_scrub,
    input  logic [NUM_BANKS-1:0][SET_W-1:0]         bank_rsp_set,
    input  logic [NUM_BANKS-1:0][WAY_W-1:0]         bank_rsp_way,
    input  logic [NUM_BANKS-1:0][CODE_BITS-1:0]     bank_rsp_rdata_cw,
    // Demand-path ECC events to unify slice telemetry counters
    input  logic                                    demand_ecc_valid,
    input  logic                                    demand_ecc_ce,
    input  logic                                    demand_ecc_ue,
    input  logic [7:0]                              demand_ecc_syndrome,
    input  logic [SET_W-1:0]                        demand_ecc_set,
    input  logic [WAY_W-1:0]                        demand_ecc_way,
    // Aggregated slice ECC telemetry
    output VX_l2_moesi_pkg::l2_ecc_status_t         ecc_status_out
);
    import VX_l2_moesi_pkg::*;

    `STATIC_ASSERT((NUM_SETS >= 1) && `IS_POW2(NUM_SETS), ("VX_l2_ecc_scrubber: NUM_SETS must be pow2"))
    `STATIC_ASSERT((NUM_WAYS >= 1), ("VX_l2_ecc_scrubber: NUM_WAYS must be >= 1"))
    `STATIC_ASSERT((NUM_BANKS >= 1), ("VX_l2_ecc_scrubber: NUM_BANKS must be >= 1"))
    `STATIC_ASSERT((CODE_BITS == 576), ("VX_l2_ecc_scrubber: CODE_BITS must be 576"))
    `STATIC_ASSERT((SCRUB_INTERVAL >= 1), ("VX_l2_ecc_scrubber: SCRUB_INTERVAL must be >= 1"))

    // -------------------------------------------------------------------------
    // Patrol Scrubber FSM (Strict Single Outstanding Scrub Transaction Guard)
    // -------------------------------------------------------------------------
    typedef enum logic [2:0] {
        SCRUB_IDLE      = 3'd0,
        SCRUB_RD_REQ    = 3'd1,
        SCRUB_RD_WAIT   = 3'd2,
        SCRUB_EVAL      = 3'd3,
        SCRUB_WB_REQ    = 3'd4,
        SCRUB_WB_WAIT   = 3'd5
    } scrub_state_e;

    scrub_state_e             state_r;
    logic [SET_W-1:0]         cur_set_r;
    logic [WAY_W-1:0]         cur_way_r;
    logic [15:0]              interval_cnt_r;
    logic [CODE_BITS-1:0]     eval_cw_r;
    logic [SET_W-1:0]         eval_set_r;
    logic [WAY_W-1:0]         eval_way_r;
    logic [7:0]               wb_word_mask_r;
    logic [CODE_BITS-1:0]     wb_cw_r;

    // -------------------------------------------------------------------------
    // Extract Scrub Read/Write Responses From Multi-Bank Data Array
    // -------------------------------------------------------------------------
    logic                 scrub_rd_rsp_hit;
    logic                 scrub_wr_rsp_hit;
    logic [SET_W-1:0]     scrub_rsp_set;
    logic [WAY_W-1:0]     scrub_rsp_way;
    logic [CODE_BITS-1:0] scrub_rsp_cw;

    always_comb begin
        scrub_rd_rsp_hit = 1'b0;
        scrub_wr_rsp_hit = 1'b0;
        scrub_rsp_set    = '0;
        scrub_rsp_way    = '0;
        scrub_rsp_cw     = '0;
        for (int b = 0; b < NUM_BANKS; ++b) begin
            if (bank_rsp_valid[b] && bank_rsp_was_scrub[b]) begin
                if (bank_rsp_was_write[b]) begin
                    scrub_wr_rsp_hit = 1'b1;
                end else begin
                    scrub_rd_rsp_hit = 1'b1;
                    scrub_rsp_set    = bank_rsp_set[b];
                    scrub_rsp_way    = bank_rsp_way[b];
                    scrub_rsp_cw     = bank_rsp_rdata_cw[b];
                end
            end
        end
    end

    // -------------------------------------------------------------------------
    // Dedicated Patrol SECDED Decoder (Validates Scrubbed 8x72b Sector)
    // -------------------------------------------------------------------------
    logic                 dec_valid_out;
    logic [511:0]         dec_data_unused;
    logic [CODE_BITS-1:0] dec_corrected_cw;
    logic [7:0]           dec_ce_vec;
    logic [7:0]           dec_ue_vec;
    logic                 dec_any_ce;
    logic                 dec_any_ue;
    logic [7:0]           dec_first_syn;

    VX_l2_ecc_dec #(
        .NUM_WORDS (8),
        .OUT_REG   (1'b0)
    ) u_scrub_ecc_dec (
        .clk                (clk),
        .reset              (reset),
        .valid_in           (state_r == SCRUB_EVAL),
        .codeword_in        (eval_cw_r),
        .valid_out          (dec_valid_out),
        .data_out           (dec_data_unused),
        .corrected_cw_out   (dec_corrected_cw),
        .ce_vec_out         (dec_ce_vec),
        .ue_vec_out         (dec_ue_vec),
        .any_ce_out         (dec_any_ce),
        .any_ue_out         (dec_any_ue),
        .first_syndrome_out (dec_first_syn)
    );
    `UNUSED_VAR (dec_valid_out)
    `UNUSED_VAR (dec_data_unused)
    `UNUSED_VAR (dec_ue_vec)

    // -------------------------------------------------------------------------
    // Patrol Walker & Telemetry Registers
    // -------------------------------------------------------------------------
    l2_ecc_status_t ecc_status_r;

    // Next set/way walker
    logic [SET_W-1:0] next_set;
    logic [WAY_W-1:0] next_way;

    always_comb begin
        if (cur_way_r == WAY_W'(NUM_WAYS - 1)) begin
            next_way = '0;
            if (cur_set_r == SET_W'(NUM_SETS - 1)) begin
                next_set = '0;
            end else begin
                next_set = cur_set_r + SET_W'(1);
            end
        end else begin
            next_way = cur_way_r + WAY_W'(1);
            next_set = cur_set_r;
        end
    end

    // Drive arbiter outputs cleanly from registered FSM state
    always_comb begin
        scrub_req_valid    = 1'b0;
        scrub_req_write    = 1'b0;
        scrub_req_set      = cur_set_r;
        scrub_req_way      = cur_way_r;
        scrub_req_word_en  = 8'hFF;
        scrub_req_wdata_cw = '0;

        if (state_r == SCRUB_RD_REQ) begin
            scrub_req_valid   = scrub_en;
            scrub_req_write   = 1'b0;
            scrub_req_set     = cur_set_r;
            scrub_req_way     = cur_way_r;
            scrub_req_word_en = 8'hFF;
        end else if (state_r == SCRUB_WB_REQ) begin
            scrub_req_valid    = 1'b1;
            scrub_req_write    = 1'b1;
            scrub_req_set      = eval_set_r;
            scrub_req_way      = eval_way_r;
            scrub_req_word_en  = wb_word_mask_r;
            scrub_req_wdata_cw = wb_cw_r;
        end
    end

    logic scrub_ce_event;
    logic scrub_ue_event;
    assign scrub_ce_event = (state_r == SCRUB_EVAL) && dec_any_ce && !dec_any_ue;
    assign scrub_ue_event = (state_r == SCRUB_EVAL) && dec_any_ue;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_r        <= SCRUB_IDLE;
            cur_set_r      <= '0;
            cur_way_r      <= '0;
            interval_cnt_r <= '0;
            eval_cw_r      <= '0;
            eval_set_r     <= '0;
            eval_way_r     <= '0;
            wb_word_mask_r <= 8'h00;
            wb_cw_r        <= '0;
            ecc_status_r   <= '0;
        end else begin
            // Track active scrub cycles whenever scrubber is enabled
            if (scrub_en) begin
                ecc_status_r.scrub_cycles <= ecc_status_r.scrub_cycles + 32'd1;
            end

            // Unified CE/UE latch & counter updates (demand accesses + patrol scrub)
            if (demand_ecc_valid && (demand_ecc_ce || demand_ecc_ue)) begin
                if (demand_ecc_ce) begin
                    ecc_status_r.ce_detected <= 1'b1;
                    ecc_status_r.ce_total    <= ecc_status_r.ce_total + 32'd1;
                end
                if (demand_ecc_ue) begin
                    ecc_status_r.ue_detected <= 1'b1;
                    ecc_status_r.ue_total    <= ecc_status_r.ue_total + 32'd1;
                end
                ecc_status_r.last_syndrome <= demand_ecc_syndrome;
                ecc_status_r.last_set      <= {{(16-SET_W){1'b0}}, demand_ecc_set};
                ecc_status_r.last_way      <= {{(4-WAY_W){1'b0}}, demand_ecc_way};
            end else if (scrub_ce_event || scrub_ue_event) begin
                if (scrub_ce_event) begin
                    ecc_status_r.ce_detected <= 1'b1;
                    ecc_status_r.ce_total    <= ecc_status_r.ce_total + 32'd1;
                end
                if (scrub_ue_event) begin
                    ecc_status_r.ue_detected <= 1'b1;
                    ecc_status_r.ue_total    <= ecc_status_r.ue_total + 32'd1;
                end
                ecc_status_r.last_syndrome <= dec_first_syn;
                ecc_status_r.last_set      <= {{(16-SET_W){1'b0}}, eval_set_r};
                ecc_status_r.last_way      <= {{(4-WAY_W){1'b0}}, eval_way_r};
            end

            case (state_r)
                SCRUB_IDLE: begin
                    if (!scrub_en) begin
                        interval_cnt_r <= 16'd0;
                    end else if (interval_cnt_r >= 16'(SCRUB_INTERVAL - 1)) begin
                        interval_cnt_r <= 16'd0;
                        state_r        <= SCRUB_RD_REQ;
                    end else begin
                        interval_cnt_r <= interval_cnt_r + 16'd1;
                    end
                end

                SCRUB_RD_REQ: begin
                    if (!scrub_en) begin
                        state_r <= SCRUB_IDLE;
                    end else if (scrub_req_valid && scrub_req_ready) begin
                        state_r <= SCRUB_RD_WAIT;
                    end
                end

                SCRUB_RD_WAIT: begin
                    if (scrub_rd_rsp_hit) begin
                        eval_cw_r  <= scrub_rsp_cw;
                        eval_set_r <= scrub_rsp_set;
                        eval_way_r <= scrub_rsp_way;
                        state_r    <= SCRUB_EVAL;
                    end
                end

                SCRUB_EVAL: begin
                    if (dec_any_ce && !dec_any_ue) begin
                        wb_word_mask_r <= dec_ce_vec;
                        wb_cw_r        <= dec_corrected_cw;
                        state_r        <= SCRUB_WB_REQ;
                    end else begin
                        cur_set_r <= next_set;
                        cur_way_r <= next_way;
                        state_r   <= SCRUB_IDLE;
                    end
                end

                SCRUB_WB_REQ: begin
                    if (scrub_req_valid && scrub_req_ready) begin
                        state_r <= SCRUB_WB_WAIT;
                    end
                end

                SCRUB_WB_WAIT: begin
                    if (scrub_wr_rsp_hit) begin
                        cur_set_r <= next_set;
                        cur_way_r <= next_way;
                        state_r   <= SCRUB_IDLE;
                    end
                end

                default: begin
                    state_r <= SCRUB_IDLE;
                end
            endcase
        end
    end

    assign ecc_status_out = ecc_status_r;

endmodule
