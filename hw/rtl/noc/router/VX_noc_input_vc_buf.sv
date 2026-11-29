// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Per-port, per-VC circular input buffer with wormhole framing validation,
// packet ID and sequence monotonicity tracking, ingress Hsiao(72,64) SECDED
// header/payload checks, occupancy watermarks, and registered credit returns.
module VX_noc_input_vc_buf #(
    parameter int NUM_VCS        = VX_noc_pkg::NOC_NUM_VCS,
    parameter int VC_DEPTH       = VX_noc_pkg::NOC_CREDIT_DEPTH,
    parameter int PORT_ID        = 0,
    parameter int ALM_FULL_OFF   = 2,
    parameter int ALM_EMPTY_OFF  = 2,
    parameter int MAX_PKT_FLITS  = 16,
    parameter int CNT_W          = $clog2(VC_DEPTH + 1)
) (
    input  logic                                    clk,
    input  logic                                    reset,

    // Incoming flit on the physical link; hdr.vn selects the target VC
    input  VX_noc_pkg::noc_flit_t                   in_flit,
    output logic [NUM_VCS-1:0]                      in_credit_ret,

    // Dequeue interface driven by switch / multicast control
    input  logic [NUM_VCS-1:0]                      deq_en,
    output VX_noc_pkg::noc_flit_t [NUM_VCS-1:0]     head_flit,
    output logic [NUM_VCS-1:0]                      vc_valid,
    output logic [NUM_VCS-1:0]                      vc_full,
    output logic [NUM_VCS-1:0]                      vc_empty,
    output logic [NUM_VCS-1:0]                      vc_almost_full,
    output logic [NUM_VCS-1:0]                      vc_almost_empty,
    output logic [NUM_VCS-1:0][CNT_W-1:0]           vc_occupancy,
    output logic [NUM_VCS-1:0][CNT_W-1:0]           vc_peak_occupancy,
    output logic [NUM_VCS-1:0][CNT_W-1:0]           vc_free_slots,

    // Wormhole framing, sequence tracking, and buffer integrity diagnostics
    output logic [NUM_VCS-1:0]                      head_is_head,
    output logic [NUM_VCS-1:0]                      head_is_tail,
    output logic [NUM_VCS-1:0]                      vc_pkt_in_flight,
    output logic [NUM_VCS-1:0]                      vc_cut_through_rdy,
    output logic [NUM_VCS-1:0]                      overflow_err,
    output logic [NUM_VCS-1:0]                      underflow_err,
    output logic [NUM_VCS-1:0]                      framing_err,
    output logic [NUM_VCS-1:0]                      seq_err,
    output logic [NUM_VCS-1:0]                      pkt_len_err,
    output logic [NUM_VCS-1:0]                      ingress_hdr_ecc_err,
    output logic [NUM_VCS-1:0]                      ingress_data_ce,
    output logic [NUM_VCS-1:0]                      ingress_data_ue,
    output logic [NUM_VCS-1:0][31:0]                vc_enq_counts,
    output logic [NUM_VCS-1:0][31:0]                vc_deq_counts,
    output logic [31:0]                             enq_count_out,
    output logic [31:0]                             deq_count_out,
    output logic [31:0]                             ingress_ce_count_out,
    output logic [31:0]                             ingress_ue_count_out
);
    import VX_noc_pkg::*;

    localparam int PTR_W      = (VC_DEPTH > 1) ? $clog2(VC_DEPTH) : 1;
    localparam int VC_IDX_W   = (NUM_VCS > 1) ? $clog2(NUM_VCS) : 1;
    localparam int FLIT_CNT_W = $clog2(MAX_PKT_FLITS + 2);
    localparam logic IS_LOCAL_PORT = (PORT_ID == int'(PORT_LOCAL));

    `STATIC_ASSERT(NUM_VCS >= 1, ("NUM_VCS must be >= 1"))
    `STATIC_ASSERT(VC_DEPTH >= 4, ("VC_DEPTH must be >= 4 for wormhole buffering"))
    `STATIC_ASSERT(`IS_POW2(VC_DEPTH), ("VC_DEPTH must be a power of 2"))
    `STATIC_ASSERT(ALM_FULL_OFF >= 1 && ALM_FULL_OFF < VC_DEPTH, ("ALM_FULL_OFF out of range"))
    `STATIC_ASSERT(ALM_EMPTY_OFF >= 1 && ALM_EMPTY_OFF < VC_DEPTH, ("ALM_EMPTY_OFF out of range"))

    // Per-VC circular storage, pointers, occupancy, and framing/sequence state
    noc_flit_t [NUM_VCS-1:0][VC_DEPTH-1:0] mem_r;
    logic [NUM_VCS-1:0][PTR_W-1:0]         wr_ptr_r;
    logic [NUM_VCS-1:0][PTR_W-1:0]         rd_ptr_r;
    logic [NUM_VCS-1:0][CNT_W-1:0]         occ_r;
    logic [NUM_VCS-1:0][CNT_W-1:0]         peak_occ_r;

    // Enqueue and dequeue wormhole packet state
    logic [NUM_VCS-1:0]                    in_pkt_enq_r;
    logic [NUM_VCS-1:0]                    in_pkt_deq_r;
    logic [NUM_VCS-1:0][NOC_PKT_ID_W-1:0]  active_pkt_id_r;
    logic [NUM_VCS-1:0][NOC_SEQ_W-1:0]     expected_seq_r;
    logic [NUM_VCS-1:0][FLIT_CNT_W-1:0]    enq_pkt_flits_r;
    logic [NUM_VCS-1:0][FLIT_CNT_W-1:0]    deq_pkt_flits_r;

    // Error and ECC diagnostic latches
    logic [NUM_VCS-1:0]                    overflow_r;
    logic [NUM_VCS-1:0]                    underflow_r;
    logic [NUM_VCS-1:0]                    framing_err_r;
    logic [NUM_VCS-1:0]                    seq_err_r;
    logic [NUM_VCS-1:0]                    pkt_len_err_r;
    logic [NUM_VCS-1:0]                    ing_hdr_ecc_r;
    logic [NUM_VCS-1:0]                    ing_data_ce_r;
    logic [NUM_VCS-1:0]                    ing_data_ue_r;

    // Credit return & throughput counters
    logic [NUM_VCS-1:0]                    credit_ret_r;
    logic [NUM_VCS-1:0][31:0]              vc_enq_cnt_r;
    logic [NUM_VCS-1:0][31:0]              vc_deq_cnt_r;
    logic [31:0]                           enq_cnt_r;
    logic [31:0]                           deq_cnt_r;
    logic [31:0]                           ing_ce_cnt_r;
    logic [31:0]                           ing_ue_cnt_r;

    // Combinational decode & check wires
    logic [NUM_VCS-1:0]                    enq_req;
    logic [NUM_VCS-1:0]                    enq_accept;
    logic [NUM_VCS-1:0]                    deq_accept;
    logic                                  any_enq_accept;
    logic                                  any_deq_accept;
    logic                                  bad_vc_id;
    logic                                  enq_hdr_is_head;
    logic                                  enq_hdr_is_tail;
    logic [NUM_VCS-1:0]                    deq_hdr_is_head;
    logic [NUM_VCS-1:0]                    deq_hdr_is_tail;

    logic [NOC_HDR_ECC_W-1:0]              in_hdr_syn;
    logic                                  in_hdr_ecc_nz;
    logic [63:0]                           in_folded_data;
    logic [NOC_FLIT_ECC_W-1:0]             in_data_syn;
    logic                                  in_data_ecc_nz;
    logic                                  in_data_ecc_odd;
    logic                                  in_data_ce_comb;
    logic                                  in_data_ue_comb;
    logic                                  in_hdr_err_comb;
    logic [VC_IDX_W-1:0]                   in_vc_idx;

    // Decode incoming flit VC, ECC syndrome, and push/pop acceptance
    always_comb begin
        bad_vc_id       = in_flit.valid && (int'(in_flit.hdr.vn) >= NUM_VCS);
        in_vc_idx       = bad_vc_id ? '0 : VC_IDX_W'(int'(in_flit.hdr.vn));
        enq_hdr_is_head = noc_flit_is_head(in_flit.hdr.flit_type);
        enq_hdr_is_tail = noc_flit_is_tail(in_flit.hdr.flit_type);

        // Compute ingress header and 512-bit folded payload Hsiao SECDED syndromes
        in_hdr_syn     = in_flit.hdr.hdr_ecc ^ noc_hdr_ecc_calc(in_flit.hdr);
        in_hdr_ecc_nz  = (in_flit.hdr.hdr_ecc != '0) && (in_hdr_syn != '0);
        in_folded_data = 64'd0;
        for (int w = 0; w < 8; ++w) begin
            in_folded_data = in_folded_data ^ in_flit.payload[w*64 +: 64];
        end
        in_data_syn     = noc_secded8_syndrome(in_folded_data, in_flit.data_ecc);
        in_data_ecc_nz  = (in_flit.data_ecc != '0) && (in_data_syn != '0);
        in_data_ecc_odd = ^in_data_syn;

        // Only evaluate ECC when incoming flit is valid and not poisoned by upstream
        in_hdr_err_comb = in_flit.valid && !in_flit.hdr.poison && in_hdr_ecc_nz;
        in_data_ce_comb = in_flit.valid && !in_flit.hdr.poison && in_data_ecc_nz && in_data_ecc_odd;
        in_data_ue_comb = in_flit.valid && !in_flit.hdr.poison && in_data_ecc_nz && !in_data_ecc_odd;

        for (int v = 0; v < NUM_VCS; ++v) begin
            enq_req[v]    = in_flit.valid && !bad_vc_id && (int'(in_vc_idx) == v);
            enq_accept[v] = enq_req[v] && ((occ_r[v] < CNT_W'(VC_DEPTH)) || deq_en[v]);
            deq_accept[v] = deq_en[v] && (occ_r[v] != '0);

            deq_hdr_is_head[v] = noc_flit_is_head(mem_r[v][rd_ptr_r[v]].hdr.flit_type);
            deq_hdr_is_tail[v] = noc_flit_is_tail(mem_r[v][rd_ptr_r[v]].hdr.flit_type);
        end

        any_enq_accept = |enq_accept;
        any_deq_accept = |deq_accept;
    end

    // Export buffer head flits, watermarks, cut-through readiness, and diagnostics
    always_comb begin
        for (int v = 0; v < NUM_VCS; ++v) begin
            logic has_item;
            has_item = (occ_r[v] != '0);

            vc_empty[v]           = !has_item;
            vc_full[v]            = (occ_r[v] == CNT_W'(VC_DEPTH));
            vc_almost_full[v]     = (occ_r[v] >= CNT_W'(VC_DEPTH - ALM_FULL_OFF));
            vc_almost_empty[v]    = (occ_r[v] <= CNT_W'(ALM_EMPTY_OFF));
            vc_occupancy[v]       = occ_r[v];
            vc_peak_occupancy[v]  = peak_occ_r[v];
            vc_free_slots[v]      = CNT_W'(VC_DEPTH) - occ_r[v];
            vc_valid[v]           = has_item;
            head_flit[v]          = has_item ? mem_r[v][rd_ptr_r[v]] : '0;
            head_is_head[v]       = has_item && deq_hdr_is_head[v];
            head_is_tail[v]       = has_item && deq_hdr_is_tail[v];
            vc_pkt_in_flight[v]   = in_pkt_deq_r[v];
            vc_cut_through_rdy[v] = !has_item && enq_req[v] && enq_hdr_is_head;
            overflow_err[v]       = overflow_r[v];
            underflow_err[v]      = underflow_r[v];
            framing_err[v]        = framing_err_r[v];
            seq_err[v]            = seq_err_r[v];
            pkt_len_err[v]        = pkt_len_err_r[v];
            ingress_hdr_ecc_err[v] = ing_hdr_ecc_r[v];
            ingress_data_ce[v]    = ing_data_ce_r[v];
            ingress_data_ue[v]    = ing_data_ue_r[v];
            vc_enq_counts[v]      = vc_enq_cnt_r[v];
            vc_deq_counts[v]      = vc_deq_cnt_r[v];
        end
    end

    // Circular FIFO update, wormhole framing state, sequence checker, and credit return
    always_ff @(posedge clk) begin
        if (reset) begin
            wr_ptr_r        <= '0;
            rd_ptr_r        <= '0;
            occ_r           <= '0;
            peak_occ_r      <= '0;
            in_pkt_enq_r    <= '0;
            in_pkt_deq_r    <= '0;
            active_pkt_id_r <= '0;
            expected_seq_r  <= '0;
            enq_pkt_flits_r <= '0;
            deq_pkt_flits_r <= '0;
            overflow_r      <= '0;
            underflow_r     <= '0;
            framing_err_r   <= '0;
            seq_err_r       <= '0;
            pkt_len_err_r   <= '0;
            ing_hdr_ecc_r   <= '0;
            ing_data_ce_r   <= '0;
            ing_data_ue_r   <= '0;
            credit_ret_r    <= '0;
            vc_enq_cnt_r    <= '0;
            vc_deq_cnt_r    <= '0;
            enq_cnt_r       <= 32'd0;
            deq_cnt_r       <= 32'd0;
            ing_ce_cnt_r    <= 32'd0;
            ing_ue_cnt_r    <= 32'd0;
            for (int v = 0; v < NUM_VCS; ++v) begin
                for (int d = 0; d < VC_DEPTH; ++d) begin
                    mem_r[v][d] <= '0;
                end
            end
        end else begin
            credit_ret_r <= '0;

            for (int v = 0; v < NUM_VCS; ++v) begin
                logic             do_enq;
                logic             do_deq;
                logic [CNT_W-1:0] next_occ;

                do_enq = enq_accept[v];
                do_deq = deq_accept[v];

                if (enq_req[v] && !do_enq) begin
                    overflow_r[v] <= 1'b1;
                end else if (bad_vc_id && (v == 0)) begin
                    overflow_r[v] <= 1'b1;
                end

                if (deq_en[v] && (occ_r[v] == '0)) begin
                    underflow_r[v] <= 1'b1;
                end

                if (do_enq) begin
                    noc_flit_t stored_flit;
                    stored_flit = in_flit;
                    if (in_data_ue_comb) begin
                        stored_flit.hdr.poison = 1'b1;
                    end
                    mem_r[v][wr_ptr_r[v]] <= stored_flit;
                    wr_ptr_r[v]           <= wr_ptr_r[v] + PTR_W'(1);
                    vc_enq_cnt_r[v]       <= vc_enq_cnt_r[v] + 32'd1;

                    if (in_hdr_err_comb) begin
                        ing_hdr_ecc_r[v] <= 1'b1;
                    end
                    if (in_data_ce_comb) begin
                        ing_data_ce_r[v] <= 1'b1;
                    end
                    if (in_data_ue_comb) begin
                        ing_data_ue_r[v] <= 1'b1;
                    end

                    // Validate wormhole packet boundaries & sequence continuity on enqueue
                    if (!in_pkt_enq_r[v]) begin
                        if (!enq_hdr_is_head) begin
                            framing_err_r[v] <= 1'b1;
                        end
                        // Local injection port also validates non-empty multicast mask when mcast_en=1
                        if (IS_LOCAL_PORT && in_flit.hdr.mcast_en && (in_flit.hdr.mcast_mask == '0)) begin
                            framing_err_r[v] <= 1'b1;
                        end
                        if (enq_hdr_is_head && !enq_hdr_is_tail) begin
                            in_pkt_enq_r[v]    <= 1'b1;
                            active_pkt_id_r[v] <= in_flit.hdr.pkt_id;
                            expected_seq_r[v]  <= in_flit.hdr.seq_num + NOC_SEQ_W'(1);
                            enq_pkt_flits_r[v] <= FLIT_CNT_W'(1);
                        end else begin
                            enq_pkt_flits_r[v] <= '0;
                        end
                    end else begin
                        if (enq_hdr_is_head) begin
                            framing_err_r[v] <= 1'b1;
                        end
                        if (in_flit.hdr.pkt_id != active_pkt_id_r[v]) begin
                            seq_err_r[v] <= 1'b1;
                        end
                        if (in_flit.hdr.seq_num != expected_seq_r[v]) begin
                            seq_err_r[v] <= 1'b1;
                        end
                        expected_seq_r[v] <= in_flit.hdr.seq_num + NOC_SEQ_W'(1);

                        if (enq_pkt_flits_r[v] >= FLIT_CNT_W'(MAX_PKT_FLITS)) begin
                            pkt_len_err_r[v] <= 1'b1;
                        end else begin
                            enq_pkt_flits_r[v] <= enq_pkt_flits_r[v] + FLIT_CNT_W'(1);
                        end

                        if (enq_hdr_is_tail) begin
                            in_pkt_enq_r[v]    <= 1'b0;
                            enq_pkt_flits_r[v] <= '0;
                        end
                    end
                end

                if (do_deq) begin
                    rd_ptr_r[v]     <= rd_ptr_r[v] + PTR_W'(1);
                    credit_ret_r[v] <= 1'b1;
                    vc_deq_cnt_r[v] <= vc_deq_cnt_r[v] + 32'd1;

                    if (!in_pkt_deq_r[v]) begin
                        if (!deq_hdr_is_head[v]) begin
                            framing_err_r[v] <= 1'b1;
                        end
                        if (deq_hdr_is_head[v] && !deq_hdr_is_tail[v]) begin
                            in_pkt_deq_r[v]    <= 1'b1;
                            deq_pkt_flits_r[v] <= FLIT_CNT_W'(1);
                        end else begin
                            deq_pkt_flits_r[v] <= '0;
                        end
                    end else begin
                        if (deq_hdr_is_head[v]) begin
                            framing_err_r[v] <= 1'b1;
                        end
                        if (deq_pkt_flits_r[v] >= FLIT_CNT_W'(MAX_PKT_FLITS)) begin
                            pkt_len_err_r[v] <= 1'b1;
                        end else begin
                            deq_pkt_flits_r[v] <= deq_pkt_flits_r[v] + FLIT_CNT_W'(1);
                        end
                        if (deq_hdr_is_tail[v]) begin
                            in_pkt_deq_r[v]    <= 1'b0;
                            deq_pkt_flits_r[v] <= '0;
                        end
                    end
                end

                if (do_enq && !do_deq) begin
                    next_occ = occ_r[v] + CNT_W'(1);
                end else if (!do_enq && do_deq) begin
                    next_occ = occ_r[v] - CNT_W'(1);
                end else begin
                    next_occ = occ_r[v];
                end

                occ_r[v] <= next_occ;
                if (next_occ > peak_occ_r[v]) begin
                    peak_occ_r[v] <= next_occ;
                end
            end

            if (any_enq_accept) begin
                enq_cnt_r <= enq_cnt_r + 32'd1;
                if (in_data_ce_comb) begin
                    ing_ce_cnt_r <= ing_ce_cnt_r + 32'd1;
                end
                if (in_hdr_err_comb || in_data_ue_comb) begin
                    ing_ue_cnt_r <= ing_ue_cnt_r + 32'd1;
                end
            end
            if (any_deq_accept) begin
                deq_cnt_r <= deq_cnt_r + 32'($countones(deq_accept));
            end
        end
    end

    assign in_credit_ret        = credit_ret_r;
    assign enq_count_out        = enq_cnt_r;
    assign deq_count_out        = deq_cnt_r;
    assign ingress_ce_count_out = ing_ce_cnt_r;
    assign ingress_ue_count_out = ing_ue_cnt_r;

`ifdef SIMULATION
    `RUNTIME_ASSERT(!bad_vc_id, ("VX_noc_input_vc_buf[port=%0d]: invalid VC %0d", PORT_ID, in_flit.hdr.vn))
    for (genvar gv = 0; gv < NUM_VCS; ++gv) begin : g_vc_asserts
        `RUNTIME_ASSERT(!(enq_req[gv] && (occ_r[gv] == CNT_W'(VC_DEPTH)) && !deq_en[gv]),
                        ("VX_noc_input_vc_buf[port=%0d,vc=%0d]: buffer overflow", PORT_ID, gv))
        `RUNTIME_ASSERT(!(deq_en[gv] && (occ_r[gv] == '0)),
                        ("VX_noc_input_vc_buf[port=%0d,vc=%0d]: buffer underflow", PORT_ID, gv))
    end
`endif

endmodule
