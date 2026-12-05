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
    // Per-VC Ejection FIFOs (5 Independent Buffers: VN_REQ..VN_DAT + VN_ESC)
    // -------------------------------------------------------------------------
    // Each of the 5 virtual channels (0=VN_REQ, 1=VN_SNP, 2=VN_RSP, 3=VN_DAT,
    // 4=VN_ESC) has its own EFIFO_D-deep ejection FIFO matching the router's
    // per-VC credit depth so VN_ESC traffic can never overflow ej_fifo[0..3].
    localparam int NUM_EJ_FIFOS = NUM_VCS;

    logic [NUM_EJ_FIFOS-1:0]               ej_push;
    logic [NUM_EJ_FIFOS-1:0]               ej_pop;
    logic [NUM_EJ_FIFOS-1:0]               ej_empty;
    logic [NUM_EJ_FIFOS-1:0]               ej_full;
    noc_flit_t [NUM_EJ_FIFOS-1:0]          ej_dout;
    logic [NUM_EJ_FIFOS-1:0][FLIT_W-1:0]   ej_dout_bits;
    logic [FLIT_W-1:0]                     dec_flit_bits;

    assign dec_flit_bits = dec_flit;

    logic [2:0] dec_target_fifo;

    function automatic logic [1:0] classify_esc_bridge_chan(
        input logic                       mcast_en,
        input noc_flit_type_e             flit_type,
        input logic [NOC_COH_OP_W-1:0]    coh_op
    );
        if (mcast_en) begin
            return 2'd1; // SNP
        end else if (flit_type == FLIT_HEAD || flit_type == FLIT_TAIL) begin
            if (coh_op == COH_REQ_PUTS ||
                coh_op == COH_REQ_PUTE ||
                coh_op == COH_REQ_PUTO ||
                coh_op == COH_REQ_PUTM ||
                coh_op == COH_REQ_ATOMIC ||
                coh_op == COH_REQ_TENSOR_RED) begin
                return 2'd0; // REQ
            end else begin
                return 2'd3; // DAT
            end
        end else begin
            return 2'd2; // RSP
        end
    endfunction

    always_comb begin
        case (dec_flit.hdr.vn)
            VN_REQ:  dec_target_fifo = 3'd0;
            VN_SNP:  dec_target_fifo = 3'd1;
            VN_RSP:  dec_target_fifo = 3'd2;
            VN_DAT:  dec_target_fifo = 3'd3;
            VN_ESC:  dec_target_fifo = 3'd4;
            default: dec_target_fifo = 3'd2;
        endcase

        for (int f = 0; f < NUM_EJ_FIFOS; ++f) begin
            ej_push[f] = dec_flit.valid && (dec_target_fifo == 3'(f)) && !ej_full[f];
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
    end

    // -------------------------------------------------------------------------
    // Coherence Protocol Bridge (RX side depacketizes VN FIFOs + VN_ESC -> structs)
    // -------------------------------------------------------------------------
    noc_flit_t br_req_in;
    logic      br_req_in_ready;
    noc_flit_t br_snp_in;
    logic      br_snp_in_ready;
    noc_flit_t br_rsp_in;
    logic      br_rsp_in_ready;
    noc_flit_t br_dat_in;
    logic      br_dat_in_ready;

    // Arbitrate ej_fifo[4] (VN_ESC) with ej_fifo[0..3] per target bridge channel,
    // locking multi-flit streams from HEAD until TAIL so packets stay atomic.
    logic [1:0] esc_head_chan;
    logic       esc_head_is_head;
    logic       esc_head_is_tail;
    logic       esc_lock_active_q;
    logic [1:0] esc_lock_chan_q;
    logic       esc_eff_chan_is_req;
    logic       esc_eff_chan_is_snp;
    logic       esc_eff_chan_is_rsp;
    logic       esc_eff_chan_is_dat;
    logic [1:0] esc_eff_chan;
    logic [3:0] nat_lock_q;
    logic [3:0] esc_rr_q;
    logic       esc_pop_req;
    logic       esc_pop_snp;
    logic       esc_pop_rsp;
    logic       esc_pop_dat;

    always_comb begin
        esc_head_chan    = classify_esc_bridge_chan(
                               ej_dout[4].hdr.mcast_en,
                               ej_dout[4].hdr.flit_type,
                               ej_dout[4].hdr.coh_op);
        esc_head_is_head = noc_flit_is_head(ej_dout[4].hdr.flit_type);
        esc_head_is_tail = noc_flit_is_tail(ej_dout[4].hdr.flit_type);
        esc_eff_chan     = esc_lock_active_q ? esc_lock_chan_q : esc_head_chan;

        esc_eff_chan_is_req = !ej_empty[4] && (esc_eff_chan == 2'd0);
        esc_eff_chan_is_snp = !ej_empty[4] && (esc_eff_chan == 2'd1);
        esc_eff_chan_is_rsp = !ej_empty[4] && (esc_eff_chan == 2'd2);
        esc_eff_chan_is_dat = !ej_empty[4] && (esc_eff_chan == 2'd3);

        // Channel 0 (REQ): choose between ej_fifo[0] and ej_fifo[4]
        if (nat_lock_q[0]) begin
            br_req_in       = ej_dout[0];
            br_req_in.valid = !ej_empty[0];
            ej_pop[0]       = !ej_empty[0] && br_req_in_ready;
            esc_pop_req     = 1'b0;
        end else if (esc_lock_active_q && esc_eff_chan_is_req) begin
            br_req_in       = ej_dout[4];
            br_req_in.valid = 1'b1;
            ej_pop[0]       = 1'b0;
            esc_pop_req     = br_req_in_ready;
        end else if (!ej_empty[0] && esc_eff_chan_is_req) begin
            if (esc_rr_q[0]) begin
                br_req_in       = ej_dout[4];
                br_req_in.valid = 1'b1;
                ej_pop[0]       = 1'b0;
                esc_pop_req     = br_req_in_ready;
            end else begin
                br_req_in       = ej_dout[0];
                br_req_in.valid = 1'b1;
                ej_pop[0]       = br_req_in_ready;
                esc_pop_req     = 1'b0;
            end
        end else if (esc_eff_chan_is_req) begin
            br_req_in       = ej_dout[4];
            br_req_in.valid = 1'b1;
            ej_pop[0]       = 1'b0;
            esc_pop_req     = br_req_in_ready;
        end else begin
            br_req_in       = ej_dout[0];
            br_req_in.valid = !ej_empty[0];
            ej_pop[0]       = !ej_empty[0] && br_req_in_ready;
            esc_pop_req     = 1'b0;
        end

        // Channel 1 (SNP): choose between ej_fifo[1] and ej_fifo[4]
        if (nat_lock_q[1]) begin
            br_snp_in       = ej_dout[1];
            br_snp_in.valid = !ej_empty[1];
            ej_pop[1]       = !ej_empty[1] && br_snp_in_ready;
            esc_pop_snp     = 1'b0;
        end else if (esc_lock_active_q && esc_eff_chan_is_snp) begin
            br_snp_in       = ej_dout[4];
            br_snp_in.valid = 1'b1;
            ej_pop[1]       = 1'b0;
            esc_pop_snp     = br_snp_in_ready;
        end else if (!ej_empty[1] && esc_eff_chan_is_snp) begin
            if (esc_rr_q[1]) begin
                br_snp_in       = ej_dout[4];
                br_snp_in.valid = 1'b1;
                ej_pop[1]       = 1'b0;
                esc_pop_snp     = br_snp_in_ready;
            end else begin
                br_snp_in       = ej_dout[1];
                br_snp_in.valid = 1'b1;
                ej_pop[1]       = br_snp_in_ready;
                esc_pop_snp     = 1'b0;
            end
        end else if (esc_eff_chan_is_snp) begin
            br_snp_in       = ej_dout[4];
            br_snp_in.valid = 1'b1;
            ej_pop[1]       = 1'b0;
            esc_pop_snp     = br_snp_in_ready;
        end else begin
            br_snp_in       = ej_dout[1];
            br_snp_in.valid = !ej_empty[1];
            ej_pop[1]       = !ej_empty[1] && br_snp_in_ready;
            esc_pop_snp     = 1'b0;
        end

        // Channel 2 (RSP): choose between ej_fifo[2] and ej_fifo[4]
        if (nat_lock_q[2]) begin
            br_rsp_in       = ej_dout[2];
            br_rsp_in.valid = !ej_empty[2];
            ej_pop[2]       = !ej_empty[2] && br_rsp_in_ready;
            esc_pop_rsp     = 1'b0;
        end else if (esc_lock_active_q && esc_eff_chan_is_rsp) begin
            br_rsp_in       = ej_dout[4];
            br_rsp_in.valid = 1'b1;
            ej_pop[2]       = 1'b0;
            esc_pop_rsp     = br_rsp_in_ready;
        end else if (!ej_empty[2] && esc_eff_chan_is_rsp) begin
            if (esc_rr_q[2]) begin
                br_rsp_in       = ej_dout[4];
                br_rsp_in.valid = 1'b1;
                ej_pop[2]       = 1'b0;
                esc_pop_rsp     = br_rsp_in_ready;
            end else begin
                br_rsp_in       = ej_dout[2];
                br_rsp_in.valid = 1'b1;
                ej_pop[2]       = br_rsp_in_ready;
                esc_pop_rsp     = 1'b0;
            end
        end else if (esc_eff_chan_is_rsp) begin
            br_rsp_in       = ej_dout[4];
            br_rsp_in.valid = 1'b1;
            ej_pop[2]       = 1'b0;
            esc_pop_rsp     = br_rsp_in_ready;
        end else begin
            br_rsp_in       = ej_dout[2];
            br_rsp_in.valid = !ej_empty[2];
            ej_pop[2]       = !ej_empty[2] && br_rsp_in_ready;
            esc_pop_rsp     = 1'b0;
        end

        // Channel 3 (DAT): choose between ej_fifo[3] and ej_fifo[4]
        if (nat_lock_q[3]) begin
            br_dat_in       = ej_dout[3];
            br_dat_in.valid = !ej_empty[3];
            ej_pop[3]       = !ej_empty[3] && br_dat_in_ready;
            esc_pop_dat     = 1'b0;
        end else if (esc_lock_active_q && esc_eff_chan_is_dat) begin
            br_dat_in       = ej_dout[4];
            br_dat_in.valid = 1'b1;
            ej_pop[3]       = 1'b0;
            esc_pop_dat     = br_dat_in_ready;
        end else if (!ej_empty[3] && esc_eff_chan_is_dat) begin
            if (esc_rr_q[3]) begin
                br_dat_in       = ej_dout[4];
                br_dat_in.valid = 1'b1;
                ej_pop[3]       = 1'b0;
                esc_pop_dat     = br_dat_in_ready;
            end else begin
                br_dat_in       = ej_dout[3];
                br_dat_in.valid = 1'b1;
                ej_pop[3]       = br_dat_in_ready;
                esc_pop_dat     = 1'b0;
            end
        end else if (esc_eff_chan_is_dat) begin
            br_dat_in       = ej_dout[4];
            br_dat_in.valid = 1'b1;
            ej_pop[3]       = 1'b0;
            esc_pop_dat     = br_dat_in_ready;
        end else begin
            br_dat_in       = ej_dout[3];
            br_dat_in.valid = !ej_empty[3];
            ej_pop[3]       = !ej_empty[3] && br_dat_in_ready;
            esc_pop_dat     = 1'b0;
        end

        ej_pop[4] = esc_pop_req || esc_pop_snp || esc_pop_rsp || esc_pop_dat;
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
    logic [NUM_VCS-1:0]  credit_ret_comb;
    logic [31:0]         flits_ejected_q;
    logic                overflow_err_q;

    always_comb begin
        for (int v = 0; v < NUM_VCS; ++v) begin
            credit_ret_comb[v] = ej_pop[v];
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            esc_lock_active_q <= 1'b0;
            esc_lock_chan_q   <= 2'd0;
            nat_lock_q        <= 4'd0;
            esc_rr_q          <= 4'd0;
            flits_ejected_q   <= 32'd0;
            overflow_err_q    <= 1'b0;
        end else begin
            for (int f = 0; f < 4; ++f) begin
                if (ej_pop[f]) begin
                    if (noc_flit_is_head(ej_dout[f].hdr.flit_type) &&
                        !noc_flit_is_tail(ej_dout[f].hdr.flit_type)) begin
                        nat_lock_q[f] <= 1'b1;
                    end else if (noc_flit_is_tail(ej_dout[f].hdr.flit_type)) begin
                        nat_lock_q[f] <= 1'b0;
                    end
                end
            end

            if (ej_pop[4]) begin
                if (esc_head_is_head && !esc_head_is_tail) begin
                    esc_lock_active_q <= 1'b1;
                    esc_lock_chan_q   <= esc_head_chan;
                end else if (esc_head_is_tail) begin
                    esc_lock_active_q <= 1'b0;
                end
                esc_rr_q[esc_eff_chan] <= !esc_rr_q[esc_eff_chan];
            end else begin
                for (int c = 0; c < 4; ++c) begin
                    if (ej_pop[c] && (esc_eff_chan == 2'(c)) && !ej_empty[4]) begin
                        esc_rr_q[c] <= !esc_rr_q[c];
                    end
                end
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
