// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_noc_flit_ecc_enc #(
    parameter int PIPE_STAGES = 0,
    parameter int NUM_LANES   = (VX_noc_pkg::NOC_FLIT_DATA_W / 64)
) (
    input  logic                                    clk,
    input  logic                                    reset,
    input  VX_noc_pkg::noc_flit_t                   flit_in,
    input  logic                                    ecc_inj_en,
    input  logic [7:0]                              ecc_inj_mask,
    output VX_noc_pkg::noc_flit_t                   flit_out,
    output logic [NUM_LANES-1:0][7:0]               lane_parity_out,
    output logic [VX_noc_pkg::NOC_HDR_ECC_W-1:0]    hdr_ecc_out,
    output logic                                    inj_active_out,
    output logic                                    inj_double_out,
    output logic [31:0]                             enc_flit_cnt_out,
    output logic [31:0]                             enc_inj_cnt_out
);
    import VX_noc_pkg::*;

    `STATIC_ASSERT(NOC_FLIT_DATA_W == 512, ("Flit payload must be 512 bits"))
    `STATIC_ASSERT(NUM_LANES == 8, ("512-bit flit must contain 8 x 64-bit lanes"))
    `STATIC_ASSERT(NOC_FLIT_ECC_W == 8, ("Flit data ECC must be 8 bits"))
    `STATIC_ASSERT(NOC_HDR_ECC_W == 8, ("Flit header ECC must be 8 bits"))
    `STATIC_ASSERT((PIPE_STAGES == 0) || (PIPE_STAGES == 1), ("PIPE_STAGES must be 0 or 1"))

    localparam int HDR_TOTAL_W = $bits(noc_flit_hdr_t);

    // -------------------------------------------------------------------------
    // Per-lane Hsiao(72,64) parity trees + aggregate data_ecc generation
    // -------------------------------------------------------------------------
    logic [NUM_LANES-1:0][63:0]                   lane_data;
    logic [NUM_LANES-1:0][NOC_FLIT_ECC_W-1:0]     lane_raw_parity;
    logic [NUM_LANES-1:0][NOC_FLIT_ECC_W-1:0][31:0] lane_xor_l1;
    logic [NUM_LANES-1:0][NOC_FLIT_ECC_W-1:0][15:0] lane_xor_l2;
    logic [NUM_LANES-1:0][NOC_FLIT_ECC_W-1:0][3:0]  lane_xor_l3;
    logic [NOC_FLIT_ECC_W-1:0]                    folded_data_ecc;

    for (genvar g_lane = 0; g_lane < NUM_LANES; ++g_lane) begin : g_enc_lane
        assign lane_data[g_lane] = flit_in.payload[g_lane*64 +: 64];

        for (genvar g_p = 0; g_p < NOC_FLIT_ECC_W; ++g_p) begin : g_lane_par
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
                lane_raw_parity[g_lane][g_p] = ^lane_xor_l3[g_lane][g_p];
            end
        end
    end

    always_comb begin
        folded_data_ecc = {NOC_FLIT_ECC_W{1'b0}};
        for (int l = 0; l < NUM_LANES; ++l) begin
            folded_data_ecc = folded_data_ecc ^ lane_raw_parity[l];
        end
    end

    // -------------------------------------------------------------------------
    // 4-Bit Lane-Disambiguation Parity (All-512b SECDED with Folded data_ecc)
    // -------------------------------------------------------------------------
    logic [NUM_LANES-1:0] lane_even_par;
    logic [3:0]           lane_secded_tag;
    noc_flit_hdr_t        enc_hdr_in;

    always_comb begin
        for (int l = 0; l < NUM_LANES; ++l) begin
            lane_even_par[l] = ^lane_data[l];
        end
        lane_secded_tag[0] = lane_even_par[1] ^ lane_even_par[3] ^ lane_even_par[5] ^ lane_even_par[7];
        lane_secded_tag[1] = lane_even_par[2] ^ lane_even_par[3] ^ lane_even_par[6] ^ lane_even_par[7];
        lane_secded_tag[2] = lane_even_par[4] ^ lane_even_par[5] ^ lane_even_par[6] ^ lane_even_par[7];
        lane_secded_tag[3] = ^lane_even_par;

        enc_hdr_in = flit_in.hdr;
        if (flit_in.valid && !flit_in.hdr.mcast_en && (flit_in.hdr.mcast_mask == 16'd0)) begin
            enc_hdr_in.mcast_mask = {12'hA55, lane_secded_tag};
        end
    end

    // -------------------------------------------------------------------------
    // Header Hsiao(72,64) SECDED computation matching noc_hdr_ecc_calc
    // -------------------------------------------------------------------------
    logic [HDR_TOTAL_W-1:0]                      hdr_raw_bits;
    logic [63:0]                                 hdr_folded_64;
    logic [NOC_HDR_ECC_W-1:0][31:0]              hdr_xor_l1;
    logic [NOC_HDR_ECC_W-1:0][15:0]              hdr_xor_l2;
    logic [NOC_HDR_ECC_W-1:0][3:0]               hdr_xor_l3;
    logic [NOC_HDR_ECC_W-1:0]                    hdr_raw_ecc;

    assign hdr_raw_bits = enc_hdr_in;

    always_comb begin
        hdr_folded_64 = {hdr_raw_bits[HDR_TOTAL_W-1:NOC_HDR_ECC_W], 3'b000};
    end

    for (genvar g_hp = 0; g_hp < NOC_HDR_ECC_W; ++g_hp) begin : g_hdr_par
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
            hdr_raw_ecc[g_hp] = ^hdr_xor_l3[g_hp];
        end
    end

    // -------------------------------------------------------------------------
    // Controllable Single-Bit & Double-Bit Fault Injection Logic
    // -------------------------------------------------------------------------
    function automatic logic [3:0] popcount8(
        input logic [7:0] v
    );
        logic [3:0] cnt;
        cnt = 4'd0;
        for (int i = 0; i < 8; ++i) begin
            if (v[i]) begin
                cnt = cnt + 4'd1;
            end
        end
        return cnt;
    endfunction

    logic [3:0]                   inj_mask_wt;
    logic                         inj_active;
    logic                         inj_is_double;
    logic                         inj_is_parity;
    logic [2:0]                   inj_lane_sel;
    logic [1:0]                   inj_mode_sel;
    logic [2:0]                   inj_bit_sel;
    logic [2:0]                   inj_bit_pair;
    logic [NOC_FLIT_DATA_W-1:0]   payload_fault_vec;
    logic [HDR_TOTAL_W-1:0]       hdr_fault_vec;
    logic [NOC_FLIT_ECC_W-1:0]    data_ecc_fault_vec;
    noc_flit_t                    clean_flit;
    noc_flit_t                    faulted_flit;
    logic [HDR_TOTAL_W-1:0]       clean_hdr_bits;
    logic [HDR_TOTAL_W-1:0]       faulted_hdr_bits;
    logic [NUM_LANES-1:0][7:0]    eff_lane_parity;

    always_comb begin
        clean_flit             = flit_in;
        clean_flit.hdr         = enc_hdr_in;
        clean_flit.hdr.hdr_ecc = hdr_raw_ecc;
        clean_flit.data_ecc    = folded_data_ecc;
        clean_hdr_bits         = clean_flit.hdr;

        inj_mask_wt        = popcount8(ecc_inj_mask);
        inj_active         = flit_in.valid && ecc_inj_en && (|ecc_inj_mask);
        inj_lane_sel       = ecc_inj_mask[7:5];
        inj_mode_sel       = ecc_inj_mask[4:3];
        inj_bit_sel        = ecc_inj_mask[2:0];
        inj_bit_pair       = inj_bit_sel ^ 3'b001;

        payload_fault_vec  = {NOC_FLIT_DATA_W{1'b0}};
        hdr_fault_vec      = {HDR_TOTAL_W{1'b0}};
        data_ecc_fault_vec = {NOC_FLIT_ECC_W{1'b0}};
        inj_is_double      = 1'b0;
        inj_is_parity      = 1'b0;

        if (inj_active) begin
            if (inj_mask_wt == 4'd1) begin
                payload_fault_vec[7:0] = ecc_inj_mask;
            end else if (inj_mask_wt == 4'd2) begin
                payload_fault_vec[7:0] = ecc_inj_mask;
                inj_is_double          = 1'b1;
            end else begin
                case (inj_mode_sel)
                    2'b00: begin
                        payload_fault_vec[int'(inj_lane_sel) * 64 + int'(inj_bit_sel)] = 1'b1;
                    end
                    2'b01: begin
                        payload_fault_vec[int'(inj_lane_sel) * 64 + int'(inj_bit_sel)]  = 1'b1;
                        payload_fault_vec[int'(inj_lane_sel) * 64 + int'(inj_bit_pair)] = 1'b1;
                        inj_is_double = 1'b1;
                    end
                    2'b10: begin
                        hdr_fault_vec[NOC_HDR_ECC_W + int'(inj_bit_sel)] = 1'b1;
                        if (inj_lane_sel[0]) begin
                            hdr_fault_vec[NOC_HDR_ECC_W + 8 + int'(inj_bit_sel)] = 1'b1;
                            inj_is_double = 1'b1;
                        end
                    end
                    default: begin
                        data_ecc_fault_vec = ecc_inj_mask;
                        inj_is_parity      = 1'b1;
                        inj_is_double      = 1'b1;
                    end
                endcase
            end
        end

        faulted_hdr_bits      = clean_hdr_bits ^ hdr_fault_vec;
        faulted_flit          = clean_flit;
        faulted_flit.hdr      = noc_flit_hdr_t'(faulted_hdr_bits);
        faulted_flit.payload  = clean_flit.payload ^ payload_fault_vec;
        faulted_flit.data_ecc = clean_flit.data_ecc ^ data_ecc_fault_vec;

        for (int l = 0; l < NUM_LANES; ++l) begin
            eff_lane_parity[l] = lane_raw_parity[l];
        end
        if (inj_is_parity) begin
            eff_lane_parity[0] = lane_raw_parity[0] ^ data_ecc_fault_vec;
        end
    end

    `UNUSED_VAR (hdr_raw_bits[NOC_HDR_ECC_W-1:0])

    // -------------------------------------------------------------------------
    // Encoder Telemetry Counters & Optional Output Pipeline Register
    // -------------------------------------------------------------------------
    logic [31:0] enc_flit_cnt_q;
    logic [31:0] enc_inj_cnt_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            enc_flit_cnt_q <= 32'd0;
            enc_inj_cnt_q  <= 32'd0;
        end else begin
            if (flit_in.valid) begin
                enc_flit_cnt_q <= enc_flit_cnt_q + 32'd1;
            end
            if (inj_active) begin
                enc_inj_cnt_q <= enc_inj_cnt_q + 32'd1;
            end
        end
    end

    assign enc_flit_cnt_out = enc_flit_cnt_q;
    assign enc_inj_cnt_out  = enc_inj_cnt_q;

    if (PIPE_STAGES == 0) begin : g_comb_out
        assign flit_out        = faulted_flit;
        assign lane_parity_out = eff_lane_parity;
        assign hdr_ecc_out     = faulted_flit.hdr.hdr_ecc;
        assign inj_active_out  = inj_active;
        assign inj_double_out  = inj_is_double;
    end else begin : g_reg_out
        noc_flit_t                 flit_q;
        logic [NUM_LANES-1:0][7:0] lane_parity_q;
        logic [NOC_HDR_ECC_W-1:0]  hdr_ecc_q;
        logic                      inj_active_q;
        logic                      inj_double_q;

        always_ff @(posedge clk) begin
            if (reset) begin
                flit_q        <= '0;
                lane_parity_q <= '0;
                hdr_ecc_q     <= '0;
                inj_active_q  <= 1'b0;
                inj_double_q  <= 1'b0;
            end else begin
                flit_q        <= faulted_flit;
                lane_parity_q <= eff_lane_parity;
                hdr_ecc_q     <= faulted_flit.hdr.hdr_ecc;
                inj_active_q  <= inj_active;
                inj_double_q  <= inj_is_double;
            end
        end

        assign flit_out        = flit_q;
        assign lane_parity_out = lane_parity_q;
        assign hdr_ecc_out     = hdr_ecc_q;
        assign inj_active_out  = inj_active_q;
        assign inj_double_out  = inj_double_q;
    end

endmodule
