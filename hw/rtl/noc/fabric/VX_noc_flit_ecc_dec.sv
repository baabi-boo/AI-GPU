// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_noc_flit_ecc_dec #(
    parameter int PIPE_STAGES = 0,
    parameter int NUM_LANES   = (VX_noc_pkg::NOC_FLIT_DATA_W / 64)
) (
    input  logic                                    clk,
    input  logic                                    reset,
    input  VX_noc_pkg::noc_flit_t                   flit_in,
    input  logic                                    lane_par_valid,
    input  logic [NUM_LANES-1:0][7:0]               lane_parity_in,
    output VX_noc_pkg::noc_flit_t                   flit_out,
    output logic [VX_noc_pkg::NOC_FLIT_ECC_W-1:0]   data_syndrome_out,
    output logic [VX_noc_pkg::NOC_HDR_ECC_W-1:0]    hdr_syndrome_out,
    output logic [NUM_LANES-1:0][7:0]               lane_syndrome_out,
    output logic                                    ce_pulse,
    output logic                                    ue_pulse,
    output logic                                    ue_alert,
    output logic [31:0]                             ce_count,
    output logic [31:0]                             ue_count,
    output logic [9:0]                              err_bit_loc_out
);
    import VX_noc_pkg::*;

    `STATIC_ASSERT(NOC_FLIT_DATA_W == 512, ("Flit payload must be 512 bits"))
    `STATIC_ASSERT(NUM_LANES == 8, ("512-bit flit must contain 8 x 64-bit lanes"))
    `STATIC_ASSERT(NOC_FLIT_ECC_W == 8, ("Flit data ECC must be 8 bits"))
    `STATIC_ASSERT(NOC_HDR_ECC_W == 8, ("Flit header ECC must be 8 bits"))
    `STATIC_ASSERT((PIPE_STAGES == 0) || (PIPE_STAGES == 1), ("PIPE_STAGES must be 0 or 1"))

    localparam int HDR_TOTAL_W = $bits(noc_flit_hdr_t);

    // -------------------------------------------------------------------------
    // Per-lane Hsiao(72,64) syndrome computation + folded payload syndrome
    // -------------------------------------------------------------------------
    logic [NUM_LANES-1:0][63:0]                   lane_data;
    logic [NUM_LANES-1:0][NOC_FLIT_ECC_W-1:0]     lane_recomp_par;
    logic [NUM_LANES-1:0][NOC_FLIT_ECC_W-1:0]     lane_syndrome;
    logic [NUM_LANES-1:0][NOC_FLIT_ECC_W-1:0][31:0] lane_xor_l1;
    logic [NUM_LANES-1:0][NOC_FLIT_ECC_W-1:0][15:0] lane_xor_l2;
    logic [NUM_LANES-1:0][NOC_FLIT_ECC_W-1:0][3:0]  lane_xor_l3;
    logic [NUM_LANES-1:0][63:0]                   lane_data_match;
    logic [NUM_LANES-1:0][7:0]                    lane_par_match;
    logic [NUM_LANES-1:0]                         lane_nz;
    logic [NUM_LANES-1:0]                         lane_odd;
    logic [NUM_LANES-1:0]                         lane_any_match;
    logic [NUM_LANES-1:0]                         lane_ce;
    logic [NUM_LANES-1:0]                         lane_ue;
    logic [NUM_LANES-1:0][63:0]                   lane_corr_data;

    logic [NOC_FLIT_ECC_W-1:0]                    folded_recomp_par;
    logic [NOC_FLIT_ECC_W-1:0]                    folded_syndrome;
    logic [63:0]                                  folded_data_match;
    logic [7:0]                                   folded_par_match;
    logic                                         folded_nz;
    logic                                         folded_odd;
    logic                                         folded_any_data_match;
    logic                                         folded_any_par_match;
    logic                                         folded_any_match;
    logic                                         folded_ce;
    logic                                         folded_ue;

    for (genvar g_lane = 0; g_lane < NUM_LANES; ++g_lane) begin : g_dec_lane
        assign lane_data[g_lane] = flit_in.payload[g_lane*64 +: 64];

        for (genvar g_p = 0; g_p < NOC_FLIT_ECC_W; ++g_p) begin : g_lane_syn
            logic [63:0] masked_word;

            always_comb begin
                masked_word = lane_data[g_lane] & NOC_HSIAO_P_MATRIX[g_p];
                for (int pair_i = 0; pair_i < 32; ++pair_i) begin
                    lane_xor_l1[g_lane][g_p][pair_i] = ^masked_word[pair_i*2 +: 2];
                end
                for (int nib_i = 0; nib_i < 16; ++nib_i) begin
                    lane_xor_l2[g_lane][g_p][nib_i] = ^lane_xor_l1[g_lane][g_p][nib_i*2 +: 2];
                end
                for (int quad_i = 0; quad_i < 4; ++quad_i) begin
                    lane_xor_l3[g_lane][g_p][quad_i] = ^lane_xor_l2[g_lane][g_p][quad_i*4 +: 4];
                end
                lane_recomp_par[g_lane][g_p] = ^lane_xor_l3[g_lane][g_p];
            end
        end

        for (genvar g_d = 0; g_d < 64; ++g_d) begin : g_lane_col_d
            localparam logic [7:0] COL_SIG = {
                NOC_HSIAO_P_MATRIX[7][g_d],
                NOC_HSIAO_P_MATRIX[6][g_d],
                NOC_HSIAO_P_MATRIX[5][g_d],
                NOC_HSIAO_P_MATRIX[4][g_d],
                NOC_HSIAO_P_MATRIX[3][g_d],
                NOC_HSIAO_P_MATRIX[2][g_d],
                NOC_HSIAO_P_MATRIX[1][g_d],
                NOC_HSIAO_P_MATRIX[0][g_d]
            };
            assign lane_data_match[g_lane][g_d] = (lane_syndrome[g_lane] == COL_SIG);
        end

        for (genvar g_q = 0; g_q < 8; ++g_q) begin : g_lane_col_p
            localparam logic [7:0] PAR_SIG = (8'h01 << g_q);
            assign lane_par_match[g_lane][g_q] = (lane_syndrome[g_lane] == PAR_SIG);
        end

        always_comb begin
            if (lane_par_valid) begin
                lane_syndrome[g_lane] = lane_parity_in[g_lane] ^ lane_recomp_par[g_lane];
            end else begin
                lane_syndrome[g_lane] = 8'd0;
            end
            lane_nz[g_lane]        = |lane_syndrome[g_lane];
            lane_odd[g_lane]       = ^lane_syndrome[g_lane];
            lane_any_match[g_lane] = (|lane_data_match[g_lane]) || (|lane_par_match[g_lane]);
            lane_ce[g_lane]        = flit_in.valid && lane_par_valid &&
                                     lane_nz[g_lane] && lane_odd[g_lane] && lane_any_match[g_lane];
            lane_ue[g_lane]        = flit_in.valid && lane_par_valid &&
                                     lane_nz[g_lane] && ((!lane_odd[g_lane]) || (!lane_any_match[g_lane]));
            lane_corr_data[g_lane] = lane_ce[g_lane] ?
                                     (lane_data[g_lane] ^ lane_data_match[g_lane]) :
                                     lane_data[g_lane];
        end
    end

    // Folded payload syndrome across XOR of all 8 x 64-bit lanes against flit_in.data_ecc.
    // Because Hsiao(72,64) is linear: S_folded = flit_in.data_ecc ^ XOR_l(P(lane_l)).
    // A single-bit error anywhere in the 512-bit payload flips bit (b % 64) in the
    // XOR-folded 64-bit space, giving a syndrome equal to Hsiao column (b % 64)!
    always_comb begin
        folded_recomp_par = {NOC_FLIT_ECC_W{1'b0}};
        for (int l = 0; l < NUM_LANES; ++l) begin
            folded_recomp_par = folded_recomp_par ^ lane_recomp_par[l];
        end
        folded_syndrome = flit_in.data_ecc ^ folded_recomp_par;
        folded_nz       = |folded_syndrome;
        folded_odd      = ^folded_syndrome;
    end

    for (genvar g_fd = 0; g_fd < 64; ++g_fd) begin : g_folded_col_d
        localparam logic [7:0] F_COL_SIG = {
            NOC_HSIAO_P_MATRIX[7][g_fd],
            NOC_HSIAO_P_MATRIX[6][g_fd],
            NOC_HSIAO_P_MATRIX[5][g_fd],
            NOC_HSIAO_P_MATRIX[4][g_fd],
            NOC_HSIAO_P_MATRIX[3][g_fd],
            NOC_HSIAO_P_MATRIX[2][g_fd],
            NOC_HSIAO_P_MATRIX[1][g_fd],
            NOC_HSIAO_P_MATRIX[0][g_fd]
        };
        assign folded_data_match[g_fd] = (folded_syndrome == F_COL_SIG);
    end

    for (genvar g_fq = 0; g_fq < 8; ++g_fq) begin : g_folded_col_p
        localparam logic [7:0] F_PAR_SIG = (8'h01 << g_fq);
        assign folded_par_match[g_fq] = (folded_syndrome == F_PAR_SIG);
    end

    always_comb begin
        folded_any_data_match = |folded_data_match;
        folded_any_par_match  = |folded_par_match;
        folded_any_match      = folded_any_data_match || folded_any_par_match;
        folded_ce             = flit_in.valid && folded_nz && folded_odd && folded_any_match;
        folded_ue             = flit_in.valid && folded_nz && ((!folded_odd) || (!folded_any_match));
    end

    // -------------------------------------------------------------------------
    // Header Hsiao(72,64) syndrome computation & single-bit correction
    // -------------------------------------------------------------------------
    logic [HDR_TOTAL_W-1:0]                      hdr_raw_bits;
    logic [63:0]                                 hdr_folded_64;
    logic [NOC_HDR_ECC_W-1:0][31:0]              hdr_xor_l1;
    logic [NOC_HDR_ECC_W-1:0][15:0]              hdr_xor_l2;
    logic [NOC_HDR_ECC_W-1:0][3:0]               hdr_xor_l3;
    logic [NOC_HDR_ECC_W-1:0]                    hdr_recomp_ecc;
    logic [NOC_HDR_ECC_W-1:0]                    hdr_syndrome;
    logic [63:0]                                 hdr_data_match;
    logic [7:0]                                  hdr_par_match;
    logic                                        hdr_nz;
    logic                                        hdr_odd;
    logic                                        hdr_any_match;
    logic                                        hdr_ce;
    logic                                        hdr_ue;
    logic [HDR_TOTAL_W-1:0]                      hdr_corr_bits;
    logic [5:0]                                  hdr_err_bit_idx;

    assign hdr_raw_bits  = flit_in.hdr;
    assign hdr_folded_64 = {hdr_raw_bits[HDR_TOTAL_W-1:NOC_HDR_ECC_W], 3'b000};

    for (genvar g_hp = 0; g_hp < NOC_HDR_ECC_W; ++g_hp) begin : g_hdr_syn
        logic [63:0] masked_hdr;

        always_comb begin
            masked_hdr = hdr_folded_64 & NOC_HSIAO_P_MATRIX[g_hp];
            for (int pair_i = 0; pair_i < 32; ++pair_i) begin
                hdr_xor_l1[g_hp][pair_i] = ^masked_hdr[pair_i*2 +: 2];
            end
            for (int nib_i = 0; nib_i < 16; ++nib_i) begin
                hdr_xor_l2[g_hp][nib_i] = ^hdr_xor_l1[g_hp][nib_i*2 +: 2];
            end
            for (int quad_i = 0; quad_i < 4; ++quad_i) begin
                hdr_xor_l3[g_hp][quad_i] = ^hdr_xor_l2[g_hp][quad_i*4 +: 4];
            end
            hdr_recomp_ecc[g_hp] = ^hdr_xor_l3[g_hp];
            hdr_syndrome[g_hp]   = flit_in.hdr.hdr_ecc[g_hp] ^ hdr_recomp_ecc[g_hp];
        end
    end

    for (genvar g_hd = 0; g_hd < 64; ++g_hd) begin : g_hdr_col_d
        localparam logic [7:0] H_COL_SIG = {
            NOC_HSIAO_P_MATRIX[7][g_hd],
            NOC_HSIAO_P_MATRIX[6][g_hd],
            NOC_HSIAO_P_MATRIX[5][g_hd],
            NOC_HSIAO_P_MATRIX[4][g_hd],
            NOC_HSIAO_P_MATRIX[3][g_hd],
            NOC_HSIAO_P_MATRIX[2][g_hd],
            NOC_HSIAO_P_MATRIX[1][g_hd],
            NOC_HSIAO_P_MATRIX[0][g_hd]
        };
        assign hdr_data_match[g_hd] = (hdr_syndrome == H_COL_SIG);
    end

    for (genvar g_hq = 0; g_hq < 8; ++g_hq) begin : g_hdr_col_p
        localparam logic [7:0] H_PAR_SIG = (8'h01 << g_hq);
        assign hdr_par_match[g_hq] = (hdr_syndrome == H_PAR_SIG);
    end

    always_comb begin
        hdr_nz        = |hdr_syndrome;
        hdr_odd       = ^hdr_syndrome;
        hdr_any_match = (|hdr_data_match[63:3]) || (|hdr_par_match);
        hdr_ce        = flit_in.valid && hdr_nz && hdr_odd && hdr_any_match;
        hdr_ue        = flit_in.valid && hdr_nz && ((!hdr_odd) || (!hdr_any_match));

        hdr_corr_bits = hdr_raw_bits;
        if (hdr_ce) begin
            hdr_corr_bits[HDR_TOTAL_W-1:NOC_HDR_ECC_W] =
                hdr_raw_bits[HDR_TOTAL_W-1:NOC_HDR_ECC_W] ^ hdr_data_match[63:3];
            hdr_corr_bits[NOC_HDR_ECC_W-1:0] =
                hdr_raw_bits[NOC_HDR_ECC_W-1:0] ^ hdr_par_match;
        end

        hdr_err_bit_idx = 6'd0;
        for (int b = 3; b < 64; ++b) begin
            if (hdr_data_match[b]) begin
                hdr_err_bit_idx = 6'(b - 3);
            end
        end
    end

    // -------------------------------------------------------------------------
    // Combine Per-Lane Exact Correction & Folded+Lane-Tagged 512b SECDED
    // -------------------------------------------------------------------------
    // When lane_par_valid=1 (per-lane Hsiao sideband available), each 64-bit lane
    // corrects its own single-bit errors independently and detects per-lane UEs.
    // When lane_par_valid=0 and the encoder's 4-bit lane-disambiguation tag is
    // present in unicast hdr.mcast_mask, folded_syndrome locates bit (b % 64) and
    // the 4-bit lane tag locates the exact lane [0..7] (and detects 2-bit flips
    // at identical bit offsets across two lanes), yielding true 512-bit SECDED.
    // Otherwise (no sideband or tag), lane 0 is corrected only when lanes 1..7
    // are all zero; non-zero upper lanes are flagged as lane-ambiguous UE.
    logic [NOC_FLIT_DATA_W-1:0] comb_corr_payload;
    logic [NOC_FLIT_ECC_W-1:0]  comb_corr_data_ecc;
    noc_flit_hdr_t              comb_hdr_pre;
    noc_flit_hdr_t              comb_corr_hdr;
    noc_flit_t                  comb_corr_flit;
    logic                       comb_ce;
    logic                       comb_ue;
    logic [2:0]                 err_lane_idx;
    logic [5:0]                 err_bit_in_lane;
    logic [9:0]                 comb_err_bit_loc;
    logic                       any_lane_ce;
    logic                       any_lane_ue;
    logic                       upper_lanes_zero;
    logic                       folded_ambig_ue;
    logic [NUM_LANES-1:0]       lane_even_par;
    logic [3:0]                 recomp_lane_tag;
    logic [3:0]                 lecc_syn;
    logic                       has_hdr_lane_ecc;
    logic                       lecc_mismatch;

    always_comb begin
        any_lane_ce      = |lane_ce;
        any_lane_ue      = |lane_ue;
        upper_lanes_zero = (flit_in.payload[NOC_FLIT_DATA_W-1:64] == '0);
        folded_ambig_ue  = 1'b0;

        for (int l = 0; l < NUM_LANES; ++l) begin
            lane_even_par[l] = ^lane_data[l];
        end
        recomp_lane_tag[0] = lane_even_par[1] ^ lane_even_par[3] ^ lane_even_par[5] ^ lane_even_par[7];
        recomp_lane_tag[1] = lane_even_par[2] ^ lane_even_par[3] ^ lane_even_par[6] ^ lane_even_par[7];
        recomp_lane_tag[2] = lane_even_par[4] ^ lane_even_par[5] ^ lane_even_par[6] ^ lane_even_par[7];
        recomp_lane_tag[3] = ^lane_even_par;

        comb_hdr_pre     = noc_flit_hdr_t'(hdr_corr_bits);
        has_hdr_lane_ecc = flit_in.valid && !comb_hdr_pre.mcast_en && (comb_hdr_pre.mcast_mask[15:4] == 12'hA55);
        lecc_syn         = comb_hdr_pre.mcast_mask[3:0] ^ recomp_lane_tag;
        lecc_mismatch    = (lecc_syn != 4'd0);

        if (lane_par_valid) begin
            for (int l = 0; l < NUM_LANES; ++l) begin
                comb_corr_payload[l*64 +: 64] = lane_corr_data[l];
            end
            comb_corr_data_ecc = flit_in.data_ecc;
            if (folded_ce && folded_any_par_match && !any_lane_ce && !any_lane_ue) begin
                comb_corr_data_ecc = flit_in.data_ecc ^ folded_par_match;
            end
            comb_ce = (any_lane_ce || hdr_ce || (folded_ce && folded_any_par_match)) &&
                      !(any_lane_ue || hdr_ue);
            comb_ue = any_lane_ue || hdr_ue || (folded_ue && !any_lane_ce && !any_lane_ue);
        end else if (has_hdr_lane_ecc) begin
            comb_corr_payload  = flit_in.payload;
            comb_corr_data_ecc = flit_in.data_ecc;
            if (folded_ce && folded_any_data_match) begin
                if (lecc_syn[3]) begin
                    comb_corr_payload[int'(lecc_syn[2:0])*64 +: 64] =
                        flit_in.payload[int'(lecc_syn[2:0])*64 +: 64] ^ folded_data_match;
                    comb_ue = hdr_ue;
                    comb_ce = !hdr_ue;
                end else begin
                    comb_ue = 1'b1;
                    comb_ce = 1'b0;
                end
            end else if (folded_ce && folded_any_par_match) begin
                if (!lecc_mismatch) begin
                    comb_corr_data_ecc = flit_in.data_ecc ^ folded_par_match;
                    comb_ue = hdr_ue;
                    comb_ce = !hdr_ue;
                end else begin
                    comb_ue = 1'b1;
                    comb_ce = 1'b0;
                end
            end else begin
                comb_ue = folded_ue || lecc_mismatch || hdr_ue;
                comb_ce = hdr_ce && !comb_ue;
            end
        end else begin
            comb_corr_payload = flit_in.payload;
            if (folded_ce && folded_any_data_match) begin
                if (upper_lanes_zero) begin
                    comb_corr_payload[63:0] = flit_in.payload[63:0] ^ folded_data_match;
                end else begin
                    folded_ambig_ue = 1'b1;
                end
            end
            comb_corr_data_ecc = (folded_ce && !folded_ambig_ue)
                                 ? (flit_in.data_ecc ^ folded_par_match)
                                 : flit_in.data_ecc;
            comb_ue            = folded_ue || folded_ambig_ue || hdr_ue;
            comb_ce            = ((folded_ce && !folded_ambig_ue) || hdr_ce) && !comb_ue;
        end

        comb_corr_hdr = comb_hdr_pre;
        if (has_hdr_lane_ecc) begin
            comb_corr_hdr.mcast_mask = 16'd0;
        end
        comb_corr_hdr.poison = comb_corr_hdr.poison || comb_ue;

        comb_corr_flit          = flit_in;
        comb_corr_flit.hdr      = comb_corr_hdr;
        comb_corr_flit.payload  = comb_corr_payload;
        comb_corr_flit.data_ecc = comb_corr_data_ecc;

        err_lane_idx    = 3'd0;
        err_bit_in_lane = 6'd0;
        if (lane_par_valid && any_lane_ce) begin
            for (int l = 0; l < NUM_LANES; ++l) begin
                if (lane_ce[l]) begin
                    err_lane_idx = 3'(l);
                    for (int b = 0; b < 64; ++b) begin
                        if (lane_data_match[l][b]) begin
                            err_bit_in_lane = 6'(b);
                        end
                    end
                end
            end
            comb_err_bit_loc = {1'b0, err_lane_idx, err_bit_in_lane};
        end else if (has_hdr_lane_ecc && folded_ce && folded_any_data_match && lecc_syn[3]) begin
            err_lane_idx = lecc_syn[2:0];
            for (int b = 0; b < 64; ++b) begin
                if (folded_data_match[b]) begin
                    err_bit_in_lane = 6'(b);
                end
            end
            comb_err_bit_loc = {1'b0, err_lane_idx, err_bit_in_lane};
        end else if (folded_ce && !folded_ambig_ue) begin
            for (int b = 0; b < 64; ++b) begin
                if (folded_data_match[b]) begin
                    err_bit_in_lane = 6'(b);
                end
            end
            comb_err_bit_loc = {4'd0, err_bit_in_lane};
        end else if (hdr_ce) begin
            comb_err_bit_loc = {4'b1000, hdr_err_bit_idx};
        end else begin
            comb_err_bit_loc = 10'd0;
        end
    end

    // -------------------------------------------------------------------------
    // Sticky UE Alert & Cumulative CE/UE Counters
    // -------------------------------------------------------------------------
    logic        ue_sticky_q;
    logic [31:0] ce_count_q;
    logic [31:0] ue_count_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            ue_sticky_q <= 1'b0;
            ce_count_q  <= 32'd0;
            ue_count_q  <= 32'd0;
        end else begin
            if (comb_ce) begin
                ce_count_q <= ce_count_q + 32'd1;
            end
            if (comb_ue) begin
                ue_sticky_q <= 1'b1;
                ue_count_q  <= ue_count_q + 32'd1;
            end
        end
    end

    assign ce_count = ce_count_q;
    assign ue_count = ue_count_q;

    if (PIPE_STAGES == 0) begin : g_comb_out
        assign flit_out          = comb_corr_flit;
        assign data_syndrome_out = folded_syndrome;
        assign hdr_syndrome_out  = hdr_syndrome;
        assign lane_syndrome_out = lane_syndrome;
        assign ce_pulse          = comb_ce;
        assign ue_pulse          = comb_ue;
        assign ue_alert          = ue_sticky_q || comb_ue;
        assign err_bit_loc_out   = comb_err_bit_loc;
    end else begin : g_reg_out
        noc_flit_t                  flit_q;
        logic [NOC_FLIT_ECC_W-1:0]  data_syn_q;
        logic [NOC_HDR_ECC_W-1:0]   hdr_syn_q;
        logic [NUM_LANES-1:0][7:0]  lane_syn_q;
        logic                       ce_q;
        logic                       ue_q;
        logic [9:0]                 err_loc_q;

        always_ff @(posedge clk) begin
            if (reset) begin
                flit_q     <= '0;
                data_syn_q <= '0;
                hdr_syn_q  <= '0;
                lane_syn_q <= '0;
                ce_q       <= 1'b0;
                ue_q       <= 1'b0;
                err_loc_q  <= 10'd0;
            end else begin
                flit_q     <= comb_corr_flit;
                data_syn_q <= folded_syndrome;
                hdr_syn_q  <= hdr_syndrome;
                lane_syn_q <= lane_syndrome;
                ce_q       <= comb_ce;
                ue_q       <= comb_ue;
                err_loc_q  <= comb_err_bit_loc;
            end
        end

        assign flit_out          = flit_q;
        assign data_syndrome_out = data_syn_q;
        assign hdr_syndrome_out  = hdr_syn_q;
        assign lane_syndrome_out = lane_syn_q;
        assign ce_pulse          = ce_q;
        assign ue_pulse          = ue_q;
        assign ue_alert          = ue_sticky_q;
        assign err_bit_loc_out   = err_loc_q;
    end

endmodule
