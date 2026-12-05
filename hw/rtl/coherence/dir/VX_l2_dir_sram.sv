// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_dir_sram #(
    parameter int SF_SETS = VX_l2_moesi_pkg::L2_SIM_SF_SETS,
    parameter int SF_WAYS = VX_l2_moesi_pkg::L2_SIM_SF_WAYS
) (
    input  logic                                   clk,
    input  logic                                   reset,
    // Associative lookup request
    input  logic                                   lookup_valid,
    output logic                                   lookup_ready,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]    lookup_addr,
    // Lookup response with hit/free/victim metadata
    output logic                                   rsp_valid,
    input  logic                                   rsp_ready,
    output logic [VX_l2_moesi_pkg::L2_PA_W-1:0]    rsp_addr,
    output logic                                   rsp_hit,
    output logic [$clog2(SF_WAYS > 1 ? SF_WAYS : 2)-1:0] rsp_way,
    output VX_l2_moesi_pkg::l2_dir_entry_t         rsp_entry,
    output logic                                   rsp_free_found,
    output logic [$clog2(SF_WAYS > 1 ? SF_WAYS : 2)-1:0] rsp_free_way,
    output logic                                   rsp_victim_avail,
    output logic [$clog2(SF_WAYS > 1 ? SF_WAYS : 2)-1:0] rsp_victim_way,
    output VX_l2_moesi_pkg::l2_dir_entry_t         rsp_victim_entry,
    output logic                                   rsp_ecc_ce,
    output logic                                   rsp_ecc_ue,
    // Directory entry update / allocation / invalidation
    input  logic                                   upd_valid,
    output logic                                   upd_ready,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]    upd_addr,
    input  logic [$clog2(SF_WAYS > 1 ? SF_WAYS : 2)-1:0] upd_way,
    input  VX_l2_moesi_pkg::l2_dir_entry_t         upd_entry,
    // Fault injection & ECC status
    input  logic                                   ecc_inj_en,
    input  logic [71:0]                            ecc_inj_mask,
    output logic                                   ecc_ce_pulse,
    output logic                                   ecc_ue_pulse,
    output logic [7:0]                             ecc_last_syndrome,
    output logic [15:0]                            ecc_last_set,
    output logic [3:0]                             ecc_last_way,
    output logic [31:0]                            valid_entries_out
);

    import VX_l2_moesi_pkg::*;

    localparam int SET_W = (SF_SETS > 1) ? $clog2(SF_SETS) : 1;
    localparam int WAY_W = (SF_WAYS > 1) ? $clog2(SF_WAYS) : 1;
    localparam int TAG_W = L2_PA_W - 7;

    `STATIC_ASSERT(SF_SETS >= 1 && `IS_POW2(SF_SETS), ("SF_SETS must be a power of 2"))
    `STATIC_ASSERT(SF_WAYS >= 1 && SF_WAYS <= 16, ("SF_WAYS must be in [1, 16]"))

    // Pack the 64-bit directory payload into one Hsiao(72,64) SECDED codeword:
    //   line_tag (41b) + owner_node (5b) + sharer_vec (16b) + dirty_in_llc (1b) + sf_tracked (1b) = 64b
    typedef struct packed {
        logic [TAG_W-1:0]          line_tag;
        logic [L2_NODE_ID_W-1:0]   owner_node;
        logic [L2_MAX_SHARERS-1:0] sharer_vec;
        logic                      dirty_in_llc;
        logic                      sf_tracked;
    } dir_payload_t;

    `STATIC_ASSERT($bits(dir_payload_t) == L2_DATA_WORD_W, ("dir_payload_t must equal 64 bits"))

    function automatic logic [SET_W-1:0] addr_to_set(
        input logic [L2_PA_W-1:0] addr
    );
        logic guard_zero;
        guard_zero = &{1'b0, addr[L2_PA_W-1:7+SET_W], addr[6:0]};
        return guard_zero ? '0 : addr[7 +: SET_W];
    endfunction

    function automatic logic [TAG_W-1:0] addr_to_tag(
        input logic [L2_PA_W-1:0] addr
    );
        logic guard_zero;
        guard_zero = &{1'b0, addr[6:0]};
        return guard_zero ? '0 : addr[L2_PA_W-1:7];
    endfunction

    function automatic dir_payload_t entry_to_payload(
        input l2_dir_entry_t ent
    );
        dir_payload_t p;
        logic         guard_zero;
        guard_zero     = &{1'b0, ent.valid, ent.state, ent.rrpv, ent.poison};
        p.line_tag     = guard_zero ? '0 : ent.line_tag;
        p.owner_node   = ent.owner_node;
        p.sharer_vec   = ent.sharer_vec;
        p.dirty_in_llc = ent.dirty_in_llc;
        p.sf_tracked   = ent.sf_tracked;
        return p;
    endfunction

    function automatic l2_dir_entry_t combine_entry(
        input logic             vld,
        input moesi_dir_state_e st,
        input logic [1:0]       rrpv_val,
        input logic             psn,
        input dir_payload_t     pay
    );
        l2_dir_entry_t ent;
        ent.valid        = vld;
        ent.state        = st;
        ent.line_tag     = pay.line_tag;
        ent.owner_node   = pay.owner_node;
        ent.sharer_vec   = pay.sharer_vec;
        ent.dirty_in_llc = pay.dirty_in_llc;
        ent.sf_tracked   = pay.sf_tracked;
        ent.rrpv         = rrpv_val;
        ent.poison       = psn;
        return ent;
    endfunction

    typedef struct packed {
        logic [L2_DATA_WORD_W-1:0] data_corr;
        logic [L2_ECC_PARITY_W-1:0] syndrome;
        logic                      ce;
        logic                      ue;
    } ecc_dec_res_t;

    function automatic ecc_dec_res_t decode_secded72(
        input logic [L2_ECC_CODE_W-1:0] cw
    );
        ecc_dec_res_t res;
        logic [L2_ECC_PARITY_W-1:0] syn;
        logic [L2_DATA_WORD_W-1:0]  d_in;
        logic                       data_hit;
        logic                       par_hit;
        logic [5:0]                 err_bit;
        logic                       guard_cw;
        d_in     = cw[L2_DATA_WORD_W-1:0];
        syn      = l2_ecc_syndrome(cw);
        data_hit = 1'b0;
        err_bit  = 6'd0;
        guard_cw = &{1'b0, cw[L2_ECC_CODE_W-1:L2_DATA_WORD_W]};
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
        res.syndrome  = syn;
        res.data_corr = d_in;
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
        end else begin
            res.ce = 1'b0;
            res.ue = 1'b1;
        end
        if (guard_cw) begin
            res.data_corr = res.data_corr;
        end
        return res;
    endfunction

    // Resettable per-way control metadata registers
    logic [SF_SETS-1:0][SF_WAYS-1:0]       way_valid_r;
    moesi_dir_state_e [SF_SETS-1:0][SF_WAYS-1:0] way_state_r;
    logic [SF_SETS-1:0][SF_WAYS-1:0][1:0]  way_rrpv_r;
    logic [SF_SETS-1:0][SF_WAYS-1:0]       way_poison_r;
    logic [SF_SETS-1:0][WAY_W-1:0]         plru_ptr_r;

    // Stage 1 lookup pipeline registers
    logic                      s1_valid_r;
    logic [L2_PA_W-1:0]        s1_addr_r;
    logic [SET_W-1:0]          s1_set_r;
    logic [TAG_W-1:0]          s1_tag_r;

    // Write-bypass registers when an update hits the same set on lookup
    logic                      upd_bypass_r;
    logic [SET_W-1:0]          upd_bypass_set_r;
    logic [WAY_W-1:0]          upd_bypass_way_r;
    logic [L2_ECC_CODE_W-1:0]  upd_bypass_cw_r;

    // ECC telemetry registers
    logic                      ecc_ce_pulse_r;
    logic                      ecc_ue_pulse_r;
    logic [7:0]                ecc_last_syn_r;
    logic [15:0]               ecc_last_set_r;
    logic [3:0]                ecc_last_way_r;
    logic [31:0]               valid_cnt_r;

    // Per-way SRAM read outputs
    logic [SF_WAYS-1:0][L2_ECC_CODE_W-1:0] way_raw_cw_w;
    logic [SF_WAYS-1:0][L2_ECC_CODE_W-1:0] way_eff_cw_w;
    ecc_dec_res_t [SF_WAYS-1:0]            way_dec_w;
    dir_payload_t [SF_WAYS-1:0]            way_pay_w;
    l2_dir_entry_t [SF_WAYS-1:0]           way_entry_w;

    logic [SET_W-1:0]          upd_set_w;
    logic [L2_ECC_CODE_W-1:0]  upd_cw_enc_w;
    logic [L2_ECC_CODE_W-1:0]  upd_cw_final_w;

    assign upd_set_w    = addr_to_set(upd_addr);
    assign upd_cw_enc_w = l2_ecc_encode(entry_to_payload(upd_entry));
    assign upd_cw_final_w = ecc_inj_en ? (upd_cw_enc_w ^ ecc_inj_mask) : upd_cw_enc_w;

    // Allow back-to-back lookup when stage 1 is empty or draining; prioritize updates cleanly
    assign upd_ready    = 1'b1;
    assign lookup_ready = (~s1_valid_r) || rsp_ready;

    // Instantiate one VX_dp_ram per way with registered read address (s1_set_r)
    for (genvar w = 0; w < SF_WAYS; ++w) begin : g_way_ram
        logic                     way_wr_en;
        logic [L2_ECC_CODE_W-1:0] ram_rdata;

        assign way_wr_en = upd_valid && (upd_way == WAY_W'(w));

        VX_dp_ram #(
            .DATAW    (L2_ECC_CODE_W),
            .SIZE     (SF_SETS),
            .OUT_REG  (0),
            .LUTRAM   (1),
            .RDW_MODE ("W")
        ) u_dir_way_ram (
            .clk   (clk),
            .reset (reset),
            .read  (1'b1),
            .write (way_wr_en),
            .wren  (1'b1),
            .waddr (upd_set_w),
            .wdata (upd_cw_final_w),
            .raddr (s1_set_r),
            .rdata (ram_rdata)
        );

        assign way_raw_cw_w[w] = ram_rdata;
        assign way_eff_cw_w[w] = (upd_bypass_r && (upd_bypass_set_r == s1_set_r) && (upd_bypass_way_r == WAY_W'(w)))
                                 ? upd_bypass_cw_r : way_raw_cw_w[w];
        assign way_dec_w[w]    = decode_secded72(way_eff_cw_w[w]);
        assign way_pay_w[w]    = dir_payload_t'(way_dec_w[w].data_corr);
        assign way_entry_w[w]  = combine_entry(
            way_valid_r[s1_set_r][w],
            way_state_r[s1_set_r][w],
            way_rrpv_r[s1_set_r][w],
            way_poison_r[s1_set_r][w] || (way_valid_r[s1_set_r][w] && way_dec_w[w].ue),
            way_pay_w[w]
        );
    end

    // Combinational associative match, free way scan, and victim selection
    logic                      comb_hit;
    logic [WAY_W-1:0]          comb_hit_way;
    l2_dir_entry_t             comb_hit_entry;
    logic                      comb_hit_ce;
    logic                      comb_hit_ue;

    logic                      comb_free_found;
    logic [WAY_W-1:0]          comb_free_way;

    logic                      comb_vic_avail;
    logic [WAY_W-1:0]          comb_vic_way;
    l2_dir_entry_t             comb_vic_entry;

    logic                      comb_any_ce;
    logic                      comb_any_ue;
    logic [7:0]                comb_err_syn;
    logic [3:0]                comb_err_way;

    always_comb begin
        logic                      found_s_vic;
        logic [WAY_W-1:0]          s_vic_way;
        logic [1:0]                s_vic_rrpv;
        logic                      found_own_vic;
        logic [WAY_W-1:0]          own_vic_way;
        logic [1:0]                own_vic_rrpv;
        logic [WAY_W-1:0]          rr_start;

        comb_hit       = 1'b0;
        comb_hit_way   = '0;
        comb_hit_entry = '0;
        comb_hit_ce    = 1'b0;
        comb_hit_ue    = 1'b0;

        comb_free_found = 1'b0;
        comb_free_way   = '0;

        found_s_vic    = 1'b0;
        s_vic_way      = '0;
        s_vic_rrpv     = 2'd0;

        found_own_vic  = 1'b0;
        own_vic_way    = '0;
        own_vic_rrpv   = 2'd0;

        comb_any_ce    = 1'b0;
        comb_any_ue    = 1'b0;
        comb_err_syn   = 8'd0;
        comb_err_way   = 4'd0;

        rr_start = plru_ptr_r[s1_set_r];

        for (int idx = 0; idx < SF_WAYS; ++idx) begin
            logic [WAY_W-1:0] w_rot;
            logic             w_vld;
            moesi_dir_state_e w_st;
            logic [1:0]       w_rrpv;
            logic             w_psn;

            w_rot  = WAY_W'((int'(rr_start) + idx) % SF_WAYS);
            w_vld  = way_valid_r[s1_set_r][w_rot];
            w_st   = way_state_r[s1_set_r][w_rot];
            w_rrpv = way_rrpv_r[s1_set_r][w_rot];
            w_psn  = way_poison_r[s1_set_r][w_rot];

            // Associative tag match
            if (w_vld && (way_pay_w[w_rot].line_tag == s1_tag_r) && !comb_hit) begin
                comb_hit       = 1'b1;
                comb_hit_way   = w_rot;
                comb_hit_entry = way_entry_w[w_rot];
                comb_hit_ce    = way_dec_w[w_rot].ce;
                comb_hit_ue    = way_dec_w[w_rot].ue;
            end

            // Track ECC events across valid ways in the looked-up set
            if (w_vld) begin
                if (way_dec_w[w_rot].ue && !comb_any_ue) begin
                    comb_any_ue  = 1'b1;
                    comb_err_syn = way_dec_w[w_rot].syndrome;
                    comb_err_way = 4'(w_rot);
                end else if (way_dec_w[w_rot].ce && !comb_any_ce && !comb_any_ue) begin
                    comb_any_ce  = 1'b1;
                    comb_err_syn = way_dec_w[w_rot].syndrome;
                    comb_err_way = 4'(w_rot);
                end
            end

            // Free slot: invalid or stable Invalid state
            if ((!w_vld || (w_st == DIR_ST_I)) && !comb_free_found) begin
                comb_free_found = 1'b1;
                comb_free_way   = w_rot;
            end

            // Victim selection: NEVER evict transient or poison entries
            if (w_vld && l2_state_is_stable(w_st) && (w_st != DIR_ST_I) && !w_psn) begin
                if (w_st == DIR_ST_S) begin
                    if (!found_s_vic || (w_rrpv > s_vic_rrpv)) begin
                        found_s_vic = 1'b1;
                        s_vic_way   = w_rot;
                        s_vic_rrpv  = w_rrpv;
                    end
                end else begin
                    if (!found_own_vic || (w_rrpv > own_vic_rrpv)) begin
                        found_own_vic = 1'b1;
                        own_vic_way   = w_rot;
                        own_vic_rrpv  = w_rrpv;
                    end
                end
            end
        end

        // Prefer Shared (S) victims over Owned/Exclusive/Modified (E/O/M)
        if (found_s_vic) begin
            comb_vic_avail = 1'b1;
            comb_vic_way   = s_vic_way;
            comb_vic_entry = way_entry_w[s_vic_way];
        end else if (found_own_vic) begin
            comb_vic_avail = 1'b1;
            comb_vic_way   = own_vic_way;
            comb_vic_entry = way_entry_w[own_vic_way];
        end else begin
            comb_vic_avail = 1'b0;
            comb_vic_way   = '0;
            comb_vic_entry = '0;
        end
    end

    // Drive lookup response outputs
    assign rsp_valid        = s1_valid_r;
    assign rsp_addr         = s1_addr_r;
    assign rsp_hit          = comb_hit;
    assign rsp_way          = comb_hit_way;
    assign rsp_entry        = comb_hit_entry;
    assign rsp_free_found   = comb_free_found;
    assign rsp_free_way     = comb_free_way;
    assign rsp_victim_avail = comb_vic_avail;
    assign rsp_victim_way   = comb_vic_way;
    assign rsp_victim_entry = comb_vic_entry;
    assign rsp_ecc_ce       = comb_hit ? comb_hit_ce : comb_any_ce;
    assign rsp_ecc_ue       = comb_hit ? comb_hit_ue : comb_any_ue;

    assign ecc_ce_pulse      = ecc_ce_pulse_r;
    assign ecc_ue_pulse      = ecc_ue_pulse_r;
    assign ecc_last_syndrome = ecc_last_syn_r;
    assign ecc_last_set      = ecc_last_set_r;
    assign ecc_last_way      = ecc_last_way_r;
    assign valid_entries_out = valid_cnt_r;

    // Sequential metadata & pipeline management
    always_ff @(posedge clk) begin
        if (reset) begin
            s1_valid_r       <= 1'b0;
            s1_addr_r        <= '0;
            s1_set_r         <= '0;
            s1_tag_r         <= '0;
            upd_bypass_r     <= 1'b0;
            upd_bypass_set_r <= '0;
            upd_bypass_way_r <= '0;
            upd_bypass_cw_r  <= '0;
            ecc_ce_pulse_r   <= 1'b0;
            ecc_ue_pulse_r   <= 1'b0;
            ecc_last_syn_r   <= 8'd0;
            ecc_last_set_r   <= 16'd0;
            ecc_last_way_r   <= 4'd0;
            valid_cnt_r      <= 32'd0;
            for (int s = 0; s < SF_SETS; ++s) begin
                plru_ptr_r[s] <= '0;
                for (int w = 0; w < SF_WAYS; ++w) begin
                    way_valid_r[s][w]  <= 1'b0;
                    way_state_r[s][w]  <= DIR_ST_I;
                    way_rrpv_r[s][w]   <= 2'd3;
                    way_poison_r[s][w] <= 1'b0;
                end
            end
        end else begin
            logic was_valid;
            logic will_valid;

            // Pipeline advance for associative lookup
            if (lookup_valid && lookup_ready) begin
                s1_valid_r <= 1'b1;
                s1_addr_r  <= lookup_addr;
                s1_set_r   <= addr_to_set(lookup_addr);
                s1_tag_r   <= addr_to_tag(lookup_addr);
            end else if (s1_valid_r && rsp_ready) begin
                s1_valid_r <= 1'b0;
            end

            // Track bypass if an update happens simultaneously with lookup to the same set
            upd_bypass_r     <= upd_valid;
            upd_bypass_set_r <= upd_set_w;
            upd_bypass_way_r <= upd_way;
            upd_bypass_cw_r  <= upd_cw_final_w;

            // ECC error pulse capture on accepted lookup response
            ecc_ce_pulse_r <= 1'b0;
            ecc_ue_pulse_r <= 1'b0;
            if (s1_valid_r && rsp_ready) begin
                if (comb_any_ue) begin
                    ecc_ue_pulse_r <= 1'b1;
                    ecc_last_syn_r <= comb_err_syn;
                    ecc_last_set_r <= 16'(s1_set_r);
                    ecc_last_way_r <= comb_err_way;
                end else if (comb_any_ce) begin
                    ecc_ce_pulse_r <= 1'b1;
                    ecc_last_syn_r <= comb_err_syn;
                    ecc_last_set_r <= 16'(s1_set_r);
                    ecc_last_way_r <= comb_err_way;
                end

                // Age other ways when a lookup hits or drains
                if (comb_hit) begin
                    plru_ptr_r[s1_set_r] <= WAY_W'((int'(comb_hit_way) + 1) % SF_WAYS);
                    for (int w = 0; w < SF_WAYS; ++w) begin
                        if (WAY_W'(w) == comb_hit_way) begin
                            way_rrpv_r[s1_set_r][w] <= 2'd0;
                        end else if (way_valid_r[s1_set_r][w] && (way_rrpv_r[s1_set_r][w] < 2'd3)) begin
                            way_rrpv_r[s1_set_r][w] <= way_rrpv_r[s1_set_r][w] + 2'd1;
                        end
                    end
                end
            end

            // Directory metadata write update
            if (upd_valid) begin
                was_valid  = way_valid_r[upd_set_w][upd_way];
                will_valid = upd_entry.valid && (upd_entry.state != DIR_ST_I);
                way_valid_r[upd_set_w][upd_way]  <= will_valid;
                way_state_r[upd_set_w][upd_way]  <= upd_entry.valid ? upd_entry.state : DIR_ST_I;
                way_rrpv_r[upd_set_w][upd_way]   <= upd_entry.rrpv;
                way_poison_r[upd_set_w][upd_way] <= upd_entry.poison;
                if (!was_valid && will_valid) begin
                    valid_cnt_r <= valid_cnt_r + 32'd1;
                    plru_ptr_r[upd_set_w] <= WAY_W'((int'(upd_way) + 1) % SF_WAYS);
                end else if (was_valid && !will_valid && (valid_cnt_r != 32'd0)) begin
                    valid_cnt_r <= valid_cnt_r - 32'd1;
                end
            end
        end
    end

    `UNUSED_VAR (lookup_addr[6:0])
    `UNUSED_VAR (upd_addr[L2_PA_W-1:7+SET_W])
    `UNUSED_VAR (upd_addr[6:0])

endmodule
