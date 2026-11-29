// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_noc_niu_rx #(
    parameter int MESH_X   = 2,
    parameter int MESH_Y   = 2,
    parameter int NODE_ID  = 0,
    parameter int NUM_VCS  = VX_noc_pkg::NOC_NUM_VCS,
    parameter int VC_DEPTH = 8
) (
    input  logic                                    clk,
    input  logic                                    reset,
    input  logic                                    die_id,
    input  logic                                    dual_die_en,
    // Upstream router LOCAL port ejection interface & VC credit return
    input  VX_noc_pkg::noc_flit_t                   local_in_flit,
    output logic [NUM_VCS-1:0]                      local_in_credit_ret,
    // Ejected coherence channels with independent backpressure
    output VX_l2_moesi_pkg::l2_coh_req_t            niu_req_out,
    input  logic                                    niu_req_out_ready,
    output VX_l2_moesi_pkg::l2_coh_snp_t            niu_snp_out,
    input  logic                                    niu_snp_out_ready,
    output VX_l2_moesi_pkg::l2_coh_rsp_t            niu_rsp_out,
    input  logic                                    niu_rsp_out_ready,
    // ECC status & ejection telemetry
    output logic                                    ecc_ce_pulse,
    output logic                                    ecc_ue_pulse,
    output logic                                    ecc_ue_alert,
    output logic [31:0]                             ecc_ce_count_out,
    output logic [31:0]                             ecc_ue_count_out,
    output logic [31:0]                             flits_ejected_out,
    output logic                                    fifo_overflow_err_out
);
    import VX_noc_pkg::*;
    import VX_l2_moesi_pkg::*;

    localparam int FLIT_W    = $bits(noc_flit_t);
    localparam int EFIFO_D   = (VC_DEPTH >= 8) ? 8 : 4;

    `STATIC_ASSERT(NUM_VCS == NOC_NUM_VCS, ("NUM_VCS must equal NOC_NUM_VCS (5)"))
    `STATIC_ASSERT(VC_DEPTH >= 2 && VC_DEPTH <= NOC_CREDIT_DEPTH, ("VC_DEPTH out of range"))
    `STATIC_ASSERT(NODE_ID >= 0 && NODE_ID < (MESH_X * MESH_Y), ("NODE_ID out of range"))

    // -------------------------------------------------------------------------
    // SECDED ECC Decoder on Ejected Flits from Router LOCAL Port
    // -------------------------------------------------------------------------
    noc_flit_t dec_flit;
    logic      dec_ce_pulse;
    logic      dec_ue_pulse;
    logic      dec_ue_alert;
    logic [31:0] dec_ce_count;
    logic [31:0] dec_ue_count;

    VX_noc_flit_ecc_dec #(
        .PIPE_STAGES (0)
    ) u_flit_ecc_dec (
        .clk               (clk),
        .reset             (reset),
        .flit_in           (local_in_flit),
        .lane_par_valid    (1'b0),
        .lane_parity_in    ('0),
        .flit_out          (dec_flit),
        `UNUSED_PIN (data_syndrome_out),
        `UNUSED_PIN (hdr_syndrome_out),
        `UNUSED_PIN (lane_syndrome_out),
        .ce_pulse          (dec_ce_pulse),
        .ue_pulse          (dec_ue_pulse),
        .ue_alert          (dec_ue_alert),
        .ce_count          (dec_ce_count),
        .ue_count          (dec_ue_count),
        `UNUSED_PIN (err_bit_loc_out)
    );

    assign ecc_ce_pulse     = dec_ce_pulse;
    assign ecc_ue_pulse     = dec_ue_pulse;
    assign ecc_ue_alert     = dec_ue_alert;
    assign ecc_ce_count_out = dec_ce_count;
    assign ecc_ue_count_out = dec_ue_count;

    // -------------------------------------------------------------------------
    // Per-VN Ejection FIFOs (Independent Head-of-Line-Blocking-Free Buffers)
    // -------------------------------------------------------------------------
    // VN_ESC flits (escape virtual channel carrying any protocol class) are
    // routed to the appropriate class FIFO based on their header coh_op or
    // default VN_RSP/VN_REQ slot so escape-routed traffic still reaches agents.
    // Specifically:
    //   - VN_REQ (0) -> req_fifo
    //   - VN_SNP (1) -> snp_fifo
    //   - VN_RSP (2) -> rsp_fifo
    //   - VN_DAT (3) -> dat_fifo
    //   - VN_ESC (4) -> classified by flit_type/coh_op (requests -> req_fifo,
    //                   otherwise rsp_fifo/dat_fifo) and credits returned on VN_ESC!
    localparam int NUM_EJ_FIFOS = 4;

    logic [NUM_EJ_FIFOS-1:0]               ej_push;
    logic [NUM_EJ_FIFOS-1:0]               ej_pop;
    logic [NUM_EJ_FIFOS-1:0]               ej_empty;
    logic [NUM_EJ_FIFOS-1:0]               ej_full;
    noc_flit_t [NUM_EJ_FIFOS-1:0]          ej_dout;
    logic [NUM_EJ_FIFOS-1:0][FLIT_W-1:0]   ej_dout_bits;
    logic [FLIT_W-1:0]                     dec_flit_bits;
    logic [NUM_EJ_FIFOS-1:0]               ej_src_is_esc;

    // Track for each FIFO entry whether it originated on VN_ESC so credit
    // return goes back to the exact VC index (VN_ESC vs native VN).
    logic [NUM_EJ_FIFOS-1:0]               esc_tag_pop_val;

    assign dec_flit_bits = dec_flit;

    logic [1:0] dec_target_fifo;
    logic       dec_is_esc;

    always_comb begin
        dec_is_esc = (dec_flit.hdr.vn == VN_ESC);
        case (dec_flit.hdr.vn)
            VN_REQ:  dec_target_fifo = 2'd0;
            VN_SNP:  dec_target_fifo = 2'd1;
            VN_RSP:  dec_target_fifo = 2'd2;
            VN_DAT:  dec_target_fifo = 2'd3;
            VN_ESC: begin
                if (dec_flit.hdr.mcast_en) begin
                    dec_target_fifo = 2'd1;
                end else if (dec_flit.hdr.flit_type == FLIT_HEAD || dec_flit.hdr.flit_type == FLIT_TAIL) begin
                    if (dec_flit.hdr.coh_op == COH_REQ_PUTS ||
                        dec_flit.hdr.coh_op == COH_REQ_PUTE ||
                        dec_flit.hdr.coh_op == COH_REQ_PUTO ||
                        dec_flit.hdr.coh_op == COH_REQ_PUTM ||
                        dec_flit.hdr.coh_op == COH_REQ_ATOMIC ||
                        dec_flit.hdr.coh_op == COH_REQ_TENSOR_RED) begin
                        dec_target_fifo = 2'd0;
                    end else begin
                        dec_target_fifo = 2'd3;
                    end
                end else begin
                    dec_target_fifo = 2'd2;
                end
            end
            default: dec_target_fifo = 2'd2;
        endcase

        for (int f = 0; f < NUM_EJ_FIFOS; ++f) begin
            ej_push[f]       = dec_flit.valid && (dec_target_fifo == 2'(f)) && !ej_full[f];
            ej_src_is_esc[f] = dec_is_esc;
        end
    end

    for (genvar g_f = 0; g_f < NUM_EJ_FIFOS; ++g_f) begin : g_ej_fifo
        assign ej_dout[g_f] = noc_flit_t'(ej_dout_bits[g_f]);

        VX_fifo_queue #(
            .DATAW   (FLIT_W),
            .DEPTH   (EFIFO_D),
            .OUT_REG (0)
        ) u_ej_fifo (
            .clk      (clk),
            .reset    (reset),
            .push     (ej_push[g_f]),
            .pop      (ej_pop[g_f]),
            .data_in  (dec_flit_bits),
            .data_out (ej_dout_bits[g_f]),
            .empty    (ej_empty[g_f]),
            `UNUSED_PIN (alm_empty),
            .full     (ej_full[g_f]),
            `UNUSED_PIN (alm_full),
            `UNUSED_PIN (size)
        );

        VX_fifo_queue #(
            .DATAW   (1),
            .DEPTH   (EFIFO_D),
            .OUT_REG (0)
        ) u_esc_tag_fifo (
            .clk      (clk),
            .reset    (reset),
            .push     (ej_push[g_f]),
            .pop      (ej_pop[g_f]),
            .data_in  (ej_src_is_esc[g_f]),
            .data_out (esc_tag_pop_val[g_f]),
            `UNUSED_PIN (empty),
            `UNUSED_PIN (alm_empty),
            `UNUSED_PIN (full),
            `UNUSED_PIN (alm_full),
            `UNUSED_PIN (size)
        );
    end

    // -------------------------------------------------------------------------
    // Coherence Protocol Bridge (RX side depacketizes VN FIFOs -> structs)
    // -------------------------------------------------------------------------
    noc_flit_t br_req_in;
    logic      br_req_in_ready;
    noc_flit_t br_snp_in;
    logic      br_snp_in_ready;
    noc_flit_t br_rsp_in;
    logic      br_rsp_in_ready;
    noc_flit_t br_dat_in;
    logic      br_dat_in_ready;

    always_comb begin
        br_req_in       = ej_dout[0];
        br_req_in.valid = !ej_empty[0];

        br_snp_in       = ej_dout[1];
        br_snp_in.valid = !ej_empty[1];

        br_rsp_in       = ej_dout[2];
        br_rsp_in.valid = !ej_empty[2];

        br_dat_in       = ej_dout[3];
        br_dat_in.valid = !ej_empty[3];

        ej_pop[0] = !ej_empty[0] && br_req_in_ready;
        ej_pop[1] = !ej_empty[1] && br_snp_in_ready;
        ej_pop[2] = !ej_empty[2] && br_rsp_in_ready;
        ej_pop[3] = !ej_empty[3] && br_dat_in_ready;
    end

    VX_noc_coh_bridge #(
        .MESH_X  (MESH_X),
        .MESH_Y  (MESH_Y),
        .NODE_ID (NODE_ID)
    ) u_coh_bridge_rx (
        .clk               (clk),
        .reset             (reset),
        .die_id            (die_id),
        .dual_die_en       (dual_die_en),
        .tx_req_in         ('0),
        `UNUSED_PIN (tx_req_ready),
        .tx_snp_in         ('0),
        `UNUSED_PIN (tx_snp_ready),
        .tx_rsp_in         ('0),
        `UNUSED_PIN (tx_rsp_ready),
        `UNUSED_PIN (tx_req_flit_out),
        .tx_req_flit_ready (1'b0),
        `UNUSED_PIN (tx_snp_flit_out),
        .tx_snp_flit_ready (1'b0),
        `UNUSED_PIN (tx_rsp_flit_out),
        .tx_rsp_flit_ready (1'b0),
        `UNUSED_PIN (tx_dat_flit_out),
        .tx_dat_flit_ready (1'b0),
        .rx_req_flit_in    (br_req_in),
        .rx_req_flit_ready (br_req_in_ready),
        .rx_snp_flit_in    (br_snp_in),
        .rx_snp_flit_ready (br_snp_in_ready),
        .rx_rsp_flit_in    (br_rsp_in),
        .rx_rsp_flit_ready (br_rsp_in_ready),
        .rx_dat_flit_in    (br_dat_in),
        .rx_dat_flit_ready (br_dat_in_ready),
        .rx_req_out        (niu_req_out),
        .rx_req_out_ready  (niu_req_out_ready),
        .rx_snp_out        (niu_snp_out),
        .rx_snp_out_ready  (niu_snp_out_ready),
        .rx_rsp_out        (niu_rsp_out),
        .rx_rsp_out_ready  (niu_rsp_out_ready),
        `UNUSED_PIN (tx_pkt_cnt_out),
        `UNUSED_PIN (rx_pkt_cnt_out),
        `UNUSED_PIN (proto_err_out)
    );

    // -------------------------------------------------------------------------
    // Accurate Credit Return to Router LOCAL Port & Ejection Telemetry
    // -------------------------------------------------------------------------
    // Note: Return 1 credit per popped flit on its exact ingress VC.
    // Because VN_ESC flits can come from multiple FIFOs simultaneously if
    // popped in the same cycle, we accumulate pending VN_ESC credits if >1
    // escape flit pops in one cycle (never losing a credit).
    logic [NUM_VCS-1:0]  credit_ret_comb;
    logic [3:0]          esc_credit_pend_q;
    logic [2:0]          esc_pops_this_cyc;
    logic                esc_ret_this_cyc;
    logic [31:0]         flits_ejected_q;
    logic                overflow_err_q;

    always_comb begin
        esc_pops_this_cyc = 3'd0;
        credit_ret_comb   = {NUM_VCS{1'b0}};
        for (int f = 0; f < NUM_EJ_FIFOS; ++f) begin
            if (ej_pop[f]) begin
                if (esc_tag_pop_val[f]) begin
                    esc_pops_this_cyc = esc_pops_this_cyc + 3'd1;
                end else begin
                    credit_ret_comb[f] = 1'b1;
                end
            end
        end
        esc_ret_this_cyc        = (esc_pops_this_cyc != 3'd0) || (esc_credit_pend_q != 4'd0);
        credit_ret_comb[VN_ESC] = esc_ret_this_cyc;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            esc_credit_pend_q <= 4'd0;
            flits_ejected_q   <= 32'd0;
            overflow_err_q    <= 1'b0;
        end else begin
            if (esc_ret_this_cyc) begin
                esc_credit_pend_q <= esc_credit_pend_q + {1'b0, esc_pops_this_cyc} - 4'd1;
            end

            if (dec_flit.valid) begin
                flits_ejected_q <= flits_ejected_q + 32'd1;
                if (ej_full[dec_target_fifo]) begin
                    overflow_err_q <= 1'b1;
                end
            end
        end
    end

    assign local_in_credit_ret   = credit_ret_comb;
    assign flits_ejected_out     = flits_ejected_q;
    assign fifo_overflow_err_out = overflow_err_q;

endmodule
