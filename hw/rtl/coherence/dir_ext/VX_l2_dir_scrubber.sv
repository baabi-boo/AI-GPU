// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_dir_scrubber #(
    parameter int SF_SETS         = VX_l2_moesi_pkg::L2_SIM_SF_SETS,
    parameter int SF_WAYS         = VX_l2_moesi_pkg::L2_SIM_SF_WAYS,
    parameter int SCRUB_INTERVAL  = 16,
    parameter int LOCKOUT_ENTRIES = 8
) (
    input  logic                                    clk,
    input  logic                                    reset,
    input  logic                                    scrub_en,
    input  logic                                    dir_pipeline_busy,
    input  logic [7:0]                              scrub_period_cfg,
    // Active transient-line lockout tracking (prevents scrubbing in-flight lines)
    input  logic                                    lockout_alloc_valid,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     lockout_alloc_addr,
    input  logic                                    lockout_retire_valid,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     lockout_retire_addr,
    // Shadow/patrol read & write-repair interface to directory SRAM
    output logic                                    scrub_rd_valid,
    input  logic                                    scrub_rd_ready,
    output logic [$clog2(SF_SETS > 1 ? SF_SETS : 2)-1:0] scrub_rd_set,
    output logic [$clog2(SF_WAYS > 1 ? SF_WAYS : 2)-1:0] scrub_rd_way,
    input  logic                                    scrub_rsp_valid,
    input  VX_l2_moesi_pkg::l2_dir_entry_t          scrub_rsp_entry,
    input  logic [VX_l2_moesi_pkg::L2_ECC_PARITY_W-1:0] scrub_rsp_parity,
    input  logic                                    ecc_inj_en,
    input  logic [71:0]                             ecc_inj_mask,
    output logic                                    scrub_wr_valid,
    input  logic                                    scrub_wr_ready,
    output logic [$clog2(SF_SETS > 1 ? SF_SETS : 2)-1:0] scrub_wr_set,
    output logic [$clog2(SF_WAYS > 1 ? SF_WAYS : 2)-1:0] scrub_wr_way,
    output VX_l2_moesi_pkg::l2_dir_entry_t          scrub_wr_entry,
    output logic [VX_l2_moesi_pkg::L2_ECC_PARITY_W-1:0] scrub_wr_parity,
    // Scrub status, syndrome & telemetry outputs
    output logic                                    scrub_active,
    output logic                                    dir_scrub_ce_pulse,
    output logic                                    dir_scrub_ue_pulse,
    output logic [31:0]                             dir_scrub_ce_cnt,
    output logic [31:0]                             dir_scrub_ue_cnt,
    output logic [31:0]                             dir_scrub_walks_cnt,
    output logic [31:0]                             dir_scrub_lockouts_cnt,
    output logic [31:0]                             dir_scrub_clean_cnt,
    output logic [7:0]                              dir_scrub_last_syn,
    output logic [15:0]                             dir_scrub_last_set,
    output logic [3:0]                              dir_scrub_last_way
);

    import VX_l2_moesi_pkg::*;

    localparam int SET_W = (SF_SETS > 1) ? $clog2(SF_SETS) : 1;
    localparam int WAY_W = (SF_WAYS > 1) ? $clog2(SF_WAYS) : 1;
    localparam int TAG_W = L2_PA_W - 7;

    `STATIC_ASSERT(SF_SETS >= 1 && `IS_POW2(SF_SETS), ("SF_SETS must be a power of 2"))
    `STATIC_ASSERT(SF_WAYS >= 1 && SF_WAYS <= 16, ("SF_WAYS must be in [1, 16]"))
    `STATIC_ASSERT(LOCKOUT_ENTRIES >= 2 && LOCKOUT_ENTRIES <= 16, ("LOCKOUT_ENTRIES must be in [2, 16]"))

    typedef struct packed {
        logic [TAG_W-1:0]          line_tag;
        logic [L2_NODE_ID_W-1:0]   owner_node;
        logic [L2_MAX_SHARERS-1:0] sharer_vec;
        logic                      dirty_in_llc;
        logic                      sf_tracked;
    } dir_scrub_payload_t;

    `STATIC_ASSERT($bits(dir_scrub_payload_t) == L2_DATA_WORD_W, ("dir_scrub_payload_t must equal 64b"))

    typedef struct packed {
        logic             valid;
        logic [TAG_W-1:0] line_tag;
    } lockout_slot_t;

    typedef struct packed {
        logic [L2_DATA_WORD_W-1:0]  data_corr;
        logic [L2_ECC_PARITY_W-1:0] par_corr;
        logic [L2_ECC_PARITY_W-1:0] syndrome;
        logic                       ce;
        logic                       ue;
    } scrub_ecc_res_t;

    typedef enum logic [2:0] {
        SC_IDLE       = 3'd0,
        SC_ISSUE_RD   = 3'd1,
        SC_WAIT_RSP   = 3'd2,
        SC_CHECK_ECC  = 3'd3,
        SC_WRITE_FIX  = 3'd4,
        SC_ADVANCE    = 3'd5
    } scrub_fsm_e;

    function automatic dir_scrub_payload_t pack_dir_payload(
        input l2_dir_entry_t ent
    );
        dir_scrub_payload_t p;
        logic guard_zero;
        guard_zero     = &{1'b0, ent.valid, ent.state, ent.rrpv, ent.poison};
        p.line_tag     = guard_zero ? '0 : ent.line_tag;
        p.owner_node   = ent.owner_node;
        p.sharer_vec   = ent.sharer_vec;
        p.dirty_in_llc = ent.dirty_in_llc;
        p.sf_tracked   = ent.sf_tracked;
        return p;
    endfunction

    function automatic l2_dir_entry_t unpack_dir_payload(
        input l2_dir_entry_t      orig,
        input dir_scrub_payload_t pay,
        input logic               poison_set
    );
        l2_dir_entry_t res;
        res              = orig;
        res.line_tag     = pay.line_tag;
        res.owner_node   = pay.owner_node;
        res.sharer_vec   = pay.sharer_vec;
        res.dirty_in_llc = pay.dirty_in_llc;
        res.sf_tracked   = pay.sf_tracked;
        if (poison_set) begin
            res.state  = DIR_ST_POISON;
            res.poison = 1'b1;
        end
        return res;
    endfunction

    function automatic scrub_ecc_res_t hsiao_decode_72(
        input logic [L2_ECC_CODE_W-1:0] cw
    );
        scrub_ecc_res_t res;
        logic [L2_ECC_PARITY_W-1:0] syn;
        logic [L2_DATA_WORD_W-1:0]  d_in;
        logic [L2_ECC_PARITY_W-1:0] p_in;
        logic                       data_hit;
        logic                       par_hit;
        logic [5:0]                 err_bit;
        logic [2:0]                 par_bit;

        d_in     = cw[L2_DATA_WORD_W-1:0];
        p_in     = cw[L2_ECC_CODE_W-1:L2_DATA_WORD_W];
        syn      = l2_ecc_syndrome(cw);
        data_hit = 1'b0;
        err_bit  = 6'd0;
        par_bit  = 3'd0;

        for (int b = 0; b < L2_DATA_WORD_W; ++b) begin
            logic [L2_ECC_PARITY_W-1:0] col_vec;
            for (int p = 0; p < L2_ECC_PARITY_W; ++p) begin
                col_vec[p] = L2_HSIAO_P_MATRIX[p][b];
            end
            if (col_vec == syn) begin
                data_hit = 1'b1;
                err_bit  = 6'(b);
            end
        end

        par_hit = (syn != 8'd0) && ((syn & (syn - 8'd1)) == 8'd0);
        for (int p = 0; p < L2_ECC_PARITY_W; ++p) begin
            if (syn[p]) begin
                par_bit = 3'(p);
            end
        end

        res.syndrome  = syn;
        res.data_corr = d_in;
        res.par_corr  = p_in;

        if (syn == 8'd0) begin
            res.ce = 1'b0;
            res.ue = 1'b0;
        end else if (data_hit) begin
            res.ce = 1'b1;
            res.ue = 1'b0;
            res.data_corr[err_bit] = ~d_in[err_bit];
        end else if (par_hit) begin
            res.ce = 1'b1;
            res.ue = 1'b0;
            res.par_corr[par_bit] = ~p_in[par_bit];
        end else begin
            res.ce = 1'b0;
            res.ue = 1'b1;
        end
        return res;
    endfunction

    // -------------------------------------------------------------------------
    // Lockout Table & Patrol FSM Registers
    // -------------------------------------------------------------------------
    lockout_slot_t lockout_tbl_r [LOCKOUT_ENTRIES-1:0];
    scrub_fsm_e    sc_state_r;
    logic [SET_W-1:0] cur_set_r;
    logic [WAY_W-1:0] cur_way_r;
    logic [7:0]       idle_timer_r;
    logic [7:0]       rsp_wait_cnt_r;

    l2_dir_entry_t              lat_entry_r;
    logic [L2_ECC_PARITY_W-1:0] lat_parity_r;

    // Registered outputs
    logic                       scrub_rd_valid_r;
    logic                       scrub_wr_valid_r;
    l2_dir_entry_t              scrub_wr_entry_r;
    logic [L2_ECC_PARITY_W-1:0] scrub_wr_parity_r;

    logic                       dir_scrub_ce_pulse_r;
    logic                       dir_scrub_ue_pulse_r;
    logic [31:0]                dir_scrub_ce_cnt_r;
    logic [31:0]                dir_scrub_ue_cnt_r;
    logic [31:0]                dir_scrub_walks_cnt_r;
    logic [31:0]                dir_scrub_lockouts_cnt_r;
    logic [31:0]                dir_scrub_clean_cnt_r;
    logic [7:0]                 dir_scrub_last_syn_r;
    logic [15:0]                dir_scrub_last_set_r;
    logic [3:0]                 dir_scrub_last_way_r;

    logic [7:0] eff_interval_w;
    assign eff_interval_w = (scrub_period_cfg != 8'd0) ? scrub_period_cfg : 8'(SCRUB_INTERVAL);

    // Check if the captured response entry's line_tag is currently locked out
    logic lat_entry_locked_w;
    always_comb begin
        lat_entry_locked_w = 1'b0;
        for (int i = 0; i < LOCKOUT_ENTRIES; ++i) begin
            if (lockout_tbl_r[i].valid &&
                (lockout_tbl_r[i].line_tag == lat_entry_r.line_tag)) begin
                lat_entry_locked_w = 1'b1;
            end
        end
    end

    // Combinational Hsiao ECC syndrome decode on latched read response
    logic [L2_ECC_CODE_W-1:0] scrub_cw_eff_w;
    scrub_ecc_res_t           scrub_ecc_dec_w;

    always_comb begin
        dir_scrub_payload_t pay;
        logic [L2_ECC_CODE_W-1:0] raw_cw;
        pay    = pack_dir_payload(lat_entry_r);
        raw_cw = {lat_parity_r, pay};
        scrub_cw_eff_w  = ecc_inj_en ? (raw_cw ^ ecc_inj_mask) : raw_cw;
        scrub_ecc_dec_w = hsiao_decode_72(scrub_cw_eff_w);
    end

    // Lockout alloc/retire tag extraction
    logic [TAG_W-1:0] alloc_tag_w;
    logic [TAG_W-1:0] retire_tag_w;
    logic             alloc_guard_w;
    logic             retire_guard_w;

    assign alloc_guard_w  = &{1'b0, lockout_alloc_addr[6:0]};
    assign retire_guard_w = &{1'b0, lockout_retire_addr[6:0]};
    assign alloc_tag_w    = alloc_guard_w ? '0 : lockout_alloc_addr[L2_PA_W-1:7];
    assign retire_tag_w   = retire_guard_w ? '0 : lockout_retire_addr[L2_PA_W-1:7];

    // -------------------------------------------------------------------------
    // Sequential Patrol Scrubber & Lockout Table Control
    // -------------------------------------------------------------------------
    always_ff @(posedge clk) begin
        if (reset) begin
            for (int i = 0; i < LOCKOUT_ENTRIES; ++i) begin
                lockout_tbl_r[i] <= '0;
            end
            sc_state_r               <= SC_IDLE;
            cur_set_r                <= '0;
            cur_way_r                <= '0;
            idle_timer_r             <= 8'd0;
            rsp_wait_cnt_r           <= 8'd0;
            lat_entry_r              <= '0;
            lat_parity_r             <= '0;
            scrub_rd_valid_r         <= 1'b0;
            scrub_wr_valid_r         <= 1'b0;
            scrub_wr_entry_r         <= '0;
            scrub_wr_parity_r        <= '0;
            dir_scrub_ce_pulse_r     <= 1'b0;
            dir_scrub_ue_pulse_r     <= 1'b0;
            dir_scrub_ce_cnt_r       <= 32'd0;
            dir_scrub_ue_cnt_r       <= 32'd0;
            dir_scrub_walks_cnt_r    <= 32'd0;
            dir_scrub_lockouts_cnt_r <= 32'd0;
            dir_scrub_clean_cnt_r    <= 32'd0;
            dir_scrub_last_syn_r     <= 8'd0;
            dir_scrub_last_set_r     <= 16'd0;
            dir_scrub_last_way_r     <= 4'd0;
        end else begin
            dir_scrub_ce_pulse_r <= 1'b0;
            dir_scrub_ue_pulse_r <= 1'b0;

            // Update transient-address lockout table
            if (lockout_retire_valid) begin
                for (int i = 0; i < LOCKOUT_ENTRIES; ++i) begin
                    if (lockout_tbl_r[i].valid && (lockout_tbl_r[i].line_tag == retire_tag_w)) begin
                        lockout_tbl_r[i].valid <= 1'b0;
                    end
                end
            end
            if (lockout_alloc_valid) begin
                logic already_in;
                logic placed;
                already_in = 1'b0;
                placed     = 1'b0;
                for (int i = 0; i < LOCKOUT_ENTRIES; ++i) begin
                    if (lockout_tbl_r[i].valid && (lockout_tbl_r[i].line_tag == alloc_tag_w)) begin
                        already_in = 1'b1;
                    end
                end
                if (!already_in) begin
                    for (int i = 0; i < LOCKOUT_ENTRIES; ++i) begin
                        if (!lockout_tbl_r[i].valid && !placed) begin
                            lockout_tbl_r[i].valid    <= 1'b1;
                            lockout_tbl_r[i].line_tag <= alloc_tag_w;
                            placed = 1'b1;
                        end
                    end
                end
            end

            // Scrub Patrol State Machine
            case (sc_state_r)
                SC_IDLE: begin
                    scrub_rd_valid_r <= 1'b0;
                    scrub_wr_valid_r <= 1'b0;
                    rsp_wait_cnt_r   <= 8'd0;
                    if (!scrub_en || dir_pipeline_busy) begin
                        idle_timer_r <= 8'd0;
                    end else if (idle_timer_r >= eff_interval_w) begin
                        idle_timer_r     <= 8'd0;
                        scrub_rd_valid_r <= 1'b1;
                        sc_state_r       <= SC_ISSUE_RD;
                    end else begin
                        idle_timer_r <= idle_timer_r + 8'd1;
                    end
                end

                SC_ISSUE_RD: begin
                    if (scrub_rd_valid_r && scrub_rd_ready) begin
                        scrub_rd_valid_r <= 1'b0;
                        if (scrub_rsp_valid) begin
                            lat_entry_r  <= scrub_rsp_entry;
                            lat_parity_r <= scrub_rsp_parity;
                            sc_state_r   <= SC_CHECK_ECC;
                        end else begin
                            sc_state_r <= SC_WAIT_RSP;
                        end
                    end
                end

                SC_WAIT_RSP: begin
                    if (scrub_rsp_valid) begin
                        lat_entry_r  <= scrub_rsp_entry;
                        lat_parity_r <= scrub_rsp_parity;
                        sc_state_r   <= SC_CHECK_ECC;
                    end else if (rsp_wait_cnt_r >= 8'd16) begin
                        sc_state_r <= SC_ADVANCE;
                    end else begin
                        rsp_wait_cnt_r <= rsp_wait_cnt_r + 8'd1;
                    end
                end

                SC_CHECK_ECC: begin
                    // Never scrub invalid lines, poisoned lines, or active transient lines
                    if (!lat_entry_r.valid || (lat_entry_r.state == DIR_ST_POISON) ||
                        !l2_state_is_stable(lat_entry_r.state)) begin
                        sc_state_r <= SC_ADVANCE;
                    end else if (lat_entry_locked_w) begin
                        dir_scrub_lockouts_cnt_r <= dir_scrub_lockouts_cnt_r + 32'd1;
                        sc_state_r               <= SC_ADVANCE;
                    end else if (scrub_ecc_dec_w.ce) begin
                        dir_scrub_ce_pulse_r <= 1'b1;
                        dir_scrub_ce_cnt_r   <= dir_scrub_ce_cnt_r + 32'd1;
                        dir_scrub_last_syn_r <= scrub_ecc_dec_w.syndrome;
                        dir_scrub_last_set_r <= {{(16-SET_W){1'b0}}, cur_set_r};
                        dir_scrub_last_way_r <= {{(4-WAY_W){1'b0}}, cur_way_r};

                        scrub_wr_entry_r  <= unpack_dir_payload(
                            lat_entry_r,
                            dir_scrub_payload_t'(scrub_ecc_dec_w.data_corr),
                            1'b0
                        );
                        scrub_wr_parity_r <= scrub_ecc_dec_w.par_corr;
                        scrub_wr_valid_r  <= 1'b1;
                        sc_state_r        <= SC_WRITE_FIX;
                    end else if (scrub_ecc_dec_w.ue) begin
                        dir_scrub_ue_pulse_r <= 1'b1;
                        dir_scrub_ue_cnt_r   <= dir_scrub_ue_cnt_r + 32'd1;
                        dir_scrub_last_syn_r <= scrub_ecc_dec_w.syndrome;
                        dir_scrub_last_set_r <= {{(16-SET_W){1'b0}}, cur_set_r};
                        dir_scrub_last_way_r <= {{(4-WAY_W){1'b0}}, cur_way_r};

                        scrub_wr_entry_r  <= unpack_dir_payload(
                            lat_entry_r,
                            pack_dir_payload(lat_entry_r),
                            1'b1
                        );
                        scrub_wr_parity_r <= lat_parity_r;
                        scrub_wr_valid_r  <= 1'b1;
                        sc_state_r        <= SC_WRITE_FIX;
                    end else begin
                        dir_scrub_clean_cnt_r <= dir_scrub_clean_cnt_r + 32'd1;
                        sc_state_r            <= SC_ADVANCE;
                    end
                end

                SC_WRITE_FIX: begin
                    // Abort write-back repair if line became locked out while waiting
                    if (lat_entry_locked_w) begin
                        scrub_wr_valid_r         <= 1'b0;
                        dir_scrub_lockouts_cnt_r <= dir_scrub_lockouts_cnt_r + 32'd1;
                        sc_state_r               <= SC_ADVANCE;
                    end else if (scrub_wr_valid_r && scrub_wr_ready) begin
                        scrub_wr_valid_r <= 1'b0;
                        sc_state_r       <= SC_ADVANCE;
                    end
                end

                SC_ADVANCE: begin
                    scrub_rd_valid_r <= 1'b0;
                    scrub_wr_valid_r <= 1'b0;
                    if (int'(cur_way_r) == (SF_WAYS - 1)) begin
                        cur_way_r <= '0;
                        if (int'(cur_set_r) == (SF_SETS - 1)) begin
                            cur_set_r             <= '0;
                            dir_scrub_walks_cnt_r <= dir_scrub_walks_cnt_r + 32'd1;
                        end else begin
                            cur_set_r <= cur_set_r + 1'b1;
                        end
                    end else begin
                        cur_way_r <= cur_way_r + 1'b1;
                    end
                    sc_state_r <= SC_IDLE;
                end

                default: begin
                    sc_state_r <= SC_IDLE;
                end
            endcase
        end
    end

    assign scrub_rd_valid         = scrub_rd_valid_r;
    assign scrub_rd_set           = cur_set_r;
    assign scrub_rd_way           = cur_way_r;
    assign scrub_wr_valid         = scrub_wr_valid_r;
    assign scrub_wr_set           = cur_set_r;
    assign scrub_wr_way           = cur_way_r;
    assign scrub_wr_entry         = scrub_wr_entry_r;
    assign scrub_wr_parity        = scrub_wr_parity_r;

    assign scrub_active           = (sc_state_r != SC_IDLE);
    assign dir_scrub_ce_pulse     = dir_scrub_ce_pulse_r;
    assign dir_scrub_ue_pulse     = dir_scrub_ue_pulse_r;
    assign dir_scrub_ce_cnt       = dir_scrub_ce_cnt_r;
    assign dir_scrub_ue_cnt       = dir_scrub_ue_cnt_r;
    assign dir_scrub_walks_cnt    = dir_scrub_walks_cnt_r;
    assign dir_scrub_lockouts_cnt = dir_scrub_lockouts_cnt_r;
    assign dir_scrub_last_syn     = dir_scrub_last_syn_r;
    assign dir_scrub_last_set     = dir_scrub_last_set_r;
    assign dir_scrub_last_way     = dir_scrub_last_way_r;
    assign dir_scrub_clean_cnt    = dir_scrub_clean_cnt_r;

endmodule
