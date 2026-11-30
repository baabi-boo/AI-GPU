// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// End-to-End Packet Sequence Reorder Buffer (ROB):
// - Tracks modulo-16 (NOC_SEQ_W = 4) packet sequence numbers per source node
//   across up to NUM_NODES source streams.
// - Accepts out-of-order arriving flits into per-source reorder slots, detects
//   duplicate or stale sequences, and drains strictly in-order head flits.
// - Monitors head-of-line gap wait cycles per source stream and raises timeout
//   gap fault alerts when a missing sequence stalls past gap_timeout_cycles,
//   optionally advancing past unrecoverable gaps when force_skip_on_timeout=1.
module VX_noc_pkt_rob #(
    parameter int MESH_X             = VX_noc_pkg::NOC_ARCH_MESH_X,
    parameter int MESH_Y             = VX_noc_pkg::NOC_ARCH_MESH_Y,
    parameter int NUM_NODES          = VX_noc_pkg::NOC_ARCH_NUM_NODES,
    parameter int SEQ_MOD            = (1 << VX_noc_pkg::NOC_SEQ_W),
    parameter int DEFAULT_GAP_TIMEOUT = 128
) (
    input  logic                                clk,
    input  logic                                reset,
    input  logic                                rob_en,
    input  logic [15:0]                         gap_timeout_cycles,
    input  logic                                force_skip_on_timeout,
    input  logic                                flush_stream_valid,
    input  logic [NUM_NODES-1:0]                flush_stream_mask,

    // Out-of-order ingress flit from NoC receiver
    input  VX_noc_pkg::noc_flit_t               in_flit,
    output logic                                in_ready,

    // Strictly in-order egress flit
    output logic                                rob_out_valid,
    output VX_noc_pkg::noc_flit_t               rob_out_flit,
    input  logic                                rob_out_ready,

    // Per-source sequence, selective-ack & gap diagnostics
    output logic [NUM_NODES-1:0][VX_noc_pkg::NOC_SEQ_W-1:0] expected_seq_out,
    output logic [NUM_NODES-1:0][SEQ_MOD-1:0]               slot_valid_mask_out,
    output logic [NUM_NODES-1:0][4:0]                       stream_occ_out,
    output logic [NUM_NODES-1:0][4:0]                       stream_peak_occ_out,
    output logic [NUM_NODES-1:0][15:0]                      stream_max_gap_age_out,
    output logic [NUM_NODES-1:0][7:0]                       stream_sack_mask_out,
    output logic [NUM_NODES-1:0]                            gap_pending_out,
    output logic [NUM_NODES-1:0]                            gap_timeout_err_out,
    output logic                                            dup_seq_pulse_out,
    output logic                                            stale_seq_pulse_out,
    output logic                                            gap_fault_alert_out,
    output logic [31:0]                                     in_order_retired_out,
    output logic [31:0]                                     ooo_buffered_out,
    output logic [31:0]                                     dup_stale_drops_out,
    output logic [31:0]                                     gap_skips_total_out,
    output logic [31:0]                                     poison_retired_out,
    output logic [31:0]                                     bypass_retired_out,
    output logic [31:0]                                     burst_drain_events_out,
    output logic [NUM_NODES-1:0][15:0]                      stream_seq_epochs_out
);
    import VX_noc_pkg::*;

    localparam int NODE_IDX_W = (NUM_NODES > 1) ? $clog2(NUM_NODES) : 1;
    localparam int WIN_HALF   = SEQ_MOD / 2;

    `STATIC_ASSERT(MESH_X >= 1 && MESH_Y >= 1, ("MESH dimensions must be >= 1"))
    `STATIC_ASSERT(NUM_NODES >= 1 && NUM_NODES <= NOC_MAX_NODES, ("NUM_NODES out of range"))
    `STATIC_ASSERT(SEQ_MOD == 16, ("SEQ_MOD must equal 16 for NOC_SEQ_W=4"))

    // -------------------------------------------------------------------------
    // Per-Source Reorder Table, Expected Head Sequence & Occupancy State
    // -------------------------------------------------------------------------
    noc_flit_t [NUM_NODES-1:0][SEQ_MOD-1:0]  rob_slots_r;
    logic      [NUM_NODES-1:0][SEQ_MOD-1:0]  rob_slot_valid_r;
    logic      [NUM_NODES-1:0][NOC_SEQ_W-1:0] head_seq_r;
    logic      [NUM_NODES-1:0][15:0]         gap_timer_r;
    logic      [NUM_NODES-1:0][15:0]         gap_max_age_r;
    logic      [NUM_NODES-1:0]               gap_timeout_r;
    logic      [NUM_NODES-1:0][4:0]          stream_occ_r;
    logic      [NUM_NODES-1:0][4:0]          stream_peak_occ_r;
    logic      [NUM_NODES-1:0][31:0]         stream_retire_cnt_r;
    logic      [NUM_NODES-1:0][15:0]         stream_epoch_cnt_r;

    // Telemetry & diagnostic registers
    logic                                    dup_pulse_r;
    logic                                    stale_pulse_r;
    logic [31:0]                             retired_cnt_r;
    logic [31:0]                             ooo_cnt_r;
    logic [31:0]                             drop_cnt_r;
    logic [31:0]                             gap_skips_cnt_r;
    logic [31:0]                             poison_retire_cnt_r;
    logic [31:0]                             bypass_retire_cnt_r;
    logic [31:0]                             burst_drain_cnt_r;

    // Round-robin drain arbitration pointer and output holding register
    logic [NODE_IDX_W-1:0]                   drain_rr_r;
    logic                                    out_valid_r;
    noc_flit_t                               out_flit_r;

    // -------------------------------------------------------------------------
    // Combinational Sequence Classification & Drain Candidate Lookup
    // -------------------------------------------------------------------------
    logic [NOC_NODE_ID_W-1:0] in_src_id_full;
    logic [NODE_IDX_W-1:0]    in_src_idx;
    logic                     in_src_valid;
    logic [NOC_SEQ_W-1:0]     in_seq;
    logic [NOC_SEQ_W-1:0]     in_head_seq;
    logic [NOC_SEQ_W-1:0]     seq_diff_mod;
    logic                     seq_is_in_window;
    logic                     seq_is_dup;
    logic                     seq_is_stale;
    logic                     seq_is_ooo;
    logic                     bypass_direct;

    logic [NUM_NODES-1:0]     head_ready;
    logic [NUM_NODES-1:0]     node_has_any;
    logic [NUM_NODES-1:0]     node_gap_pending;
    logic [NUM_NODES-1:0]     node_gap_timed_out;
    logic [NUM_NODES-1:0][4:0] comb_occ;
    logic [NUM_NODES-1:0][7:0] comb_sack_mask;
    logic                     drain_cand_valid;
    logic                     drain_cand_hi_occ;
    logic [NODE_IDX_W-1:0]    drain_cand_node;
    logic [15:0]              eff_timeout;

    always_comb begin
        eff_timeout    = (gap_timeout_cycles != 16'd0) ? gap_timeout_cycles : 16'(DEFAULT_GAP_TIMEOUT);
        in_src_id_full = noc_coord_to_node_id(in_flit.hdr.src, MESH_X);
        in_src_valid   = (int'(in_src_id_full) < NUM_NODES);
        in_src_idx     = in_src_valid ? in_src_id_full[NODE_IDX_W-1:0] : '0;
        in_seq         = in_flit.hdr.seq_num;
        in_head_seq    = head_seq_r[in_src_idx];

        // Modulo-16 forward distance from expected head sequence
        seq_diff_mod     = in_seq - in_head_seq;
        seq_is_in_window = (int'(seq_diff_mod) < WIN_HALF);
        seq_is_dup       = in_flit.valid && in_src_valid && seq_is_in_window &&
                           rob_slot_valid_r[in_src_idx][in_seq];
        seq_is_stale     = in_flit.valid && in_src_valid && !seq_is_in_window;
        seq_is_ooo       = in_flit.valid && in_src_valid && seq_is_in_window &&
                           (seq_diff_mod != '0) && !rob_slot_valid_r[in_src_idx][in_seq];

        bypass_direct = !rob_en;

        if (!rob_en) begin
            in_ready = !out_valid_r || rob_out_ready;
        end else if (!in_flit.valid) begin
            in_ready = 1'b1;
        end else if (!in_src_valid || seq_is_dup || seq_is_stale) begin
            in_ready = 1'b1;
        end else if (flush_stream_valid && flush_stream_mask[in_src_idx]) begin
            in_ready = 1'b0;
        end else begin
            in_ready = !rob_slot_valid_r[in_src_idx][in_seq];
        end

        // Determine per-source occupancy, SACK relative mask, head availability & gap status
        for (int n = 0; n < NUM_NODES; ++n) begin
            logic [NOC_SEQ_W-1:0] h_seq;
            logic [4:0]           occ_sum;
            h_seq   = head_seq_r[n];
            occ_sum = 5'd0;
            for (int s = 0; s < SEQ_MOD; ++s) begin
                if (rob_slot_valid_r[n][s]) begin
                    occ_sum = occ_sum + 5'd1;
                end
            end
            for (int off = 0; off < WIN_HALF; ++off) begin
                logic [NOC_SEQ_W-1:0] rel_seq;
                rel_seq = h_seq + NOC_SEQ_W'(off);
                comb_sack_mask[n][off] = rob_slot_valid_r[n][rel_seq];
            end
            comb_occ[n]           = occ_sum;
            head_ready[n]         = rob_slot_valid_r[n][h_seq];
            node_has_any[n]       = |rob_slot_valid_r[n];
            node_gap_pending[n]   = node_has_any[n] && !head_ready[n];
            node_gap_timed_out[n] = node_gap_pending[n] && (gap_timer_r[n] >= eff_timeout);
        end

        // Round-robin select among source streams whose head slot is ready,
        // prioritizing streams closest to occupancy saturation first.
        drain_cand_valid  = 1'b0;
        drain_cand_hi_occ = 1'b0;
        drain_cand_node   = '0;
        for (int off = 0; off < NUM_NODES; ++off) begin
            logic [NODE_IDX_W-1:0] n_idx_hi;
            n_idx_hi = NODE_IDX_W'((int'(drain_rr_r) + off) % NUM_NODES);
            if (!drain_cand_valid && head_ready[n_idx_hi] && (comb_occ[n_idx_hi] >= 5'(WIN_HALF))) begin
                drain_cand_valid  = 1'b1;
                drain_cand_hi_occ = 1'b1;
                drain_cand_node   = n_idx_hi;
            end
        end
        for (int off = 0; off < NUM_NODES; ++off) begin
            logic [NODE_IDX_W-1:0] n_idx_lo;
            n_idx_lo = NODE_IDX_W'((int'(drain_rr_r) + off) % NUM_NODES);
            if (!drain_cand_valid && head_ready[n_idx_lo]) begin
                drain_cand_valid = 1'b1;
                drain_cand_node  = n_idx_lo;
            end
        end
    end

    // -------------------------------------------------------------------------
    // Sequential Insertion, In-Order Drain, Gap Watchdog & Skip Recovery
    // -------------------------------------------------------------------------
    always_ff @(posedge clk) begin
        if (reset) begin
            for (int n = 0; n < NUM_NODES; ++n) begin
                for (int s = 0; s < SEQ_MOD; ++s) begin
                    rob_slots_r[n][s]      <= '0;
                    rob_slot_valid_r[n][s] <= 1'b0;
                end
                head_seq_r[n]          <= '0;
                gap_timer_r[n]         <= 16'd0;
                gap_max_age_r[n]       <= 16'd0;
                gap_timeout_r[n]       <= 1'b0;
                stream_occ_r[n]        <= 5'd0;
                stream_peak_occ_r[n]   <= 5'd0;
                stream_retire_cnt_r[n] <= 32'd0;
                stream_epoch_cnt_r[n]  <= 16'd0;
            end
            dup_pulse_r         <= 1'b0;
            stale_pulse_r       <= 1'b0;
            retired_cnt_r       <= 32'd0;
            ooo_cnt_r           <= 32'd0;
            drop_cnt_r          <= 32'd0;
            gap_skips_cnt_r     <= 32'd0;
            poison_retire_cnt_r <= 32'd0;
            bypass_retire_cnt_r <= 32'd0;
            burst_drain_cnt_r   <= 32'd0;
            drain_rr_r          <= '0;
            out_valid_r         <= 1'b0;
            out_flit_r          <= '0;
        end else begin
            dup_pulse_r   <= 1'b0;
            stale_pulse_r <= 1'b0;

            for (int n = 0; n < NUM_NODES; ++n) begin
                stream_occ_r[n] <= comb_occ[n];
                if (comb_occ[n] > stream_peak_occ_r[n]) begin
                    stream_peak_occ_r[n] <= comb_occ[n];
                end
            end

            if (out_valid_r && rob_out_ready) begin
                out_valid_r <= 1'b0;
            end

            if (bypass_direct) begin
                if (in_flit.valid && in_ready) begin
                    out_valid_r         <= 1'b1;
                    out_flit_r          <= in_flit;
                    retired_cnt_r       <= retired_cnt_r + 32'd1;
                    bypass_retire_cnt_r <= bypass_retire_cnt_r + 32'd1;
                    if (in_flit.hdr.poison) begin
                        poison_retire_cnt_r <= poison_retire_cnt_r + 32'd1;
                    end
                end
            end else begin
                if (flush_stream_valid) begin
                    for (int n = 0; n < NUM_NODES; ++n) begin
                        if (flush_stream_mask[n]) begin
                            rob_slot_valid_r[n]   <= '0;
                            head_seq_r[n]         <= '0;
                            gap_timer_r[n]        <= 16'd0;
                            gap_timeout_r[n]      <= 1'b0;
                            stream_epoch_cnt_r[n] <= 16'd0;
                        end
                    end
                end

                // Step 1: Ingress classification and out-of-order slot insertion
                if (in_flit.valid && in_ready) begin
                    if (!in_src_valid) begin
                        drop_cnt_r <= drop_cnt_r + 32'd1;
                    end else if (seq_is_dup) begin
                        dup_pulse_r <= 1'b1;
                        drop_cnt_r  <= drop_cnt_r + 32'd1;
                    end else if (seq_is_stale) begin
                        stale_pulse_r <= 1'b1;
                        drop_cnt_r    <= drop_cnt_r + 32'd1;
                    end else begin
                        rob_slots_r[in_src_idx][in_seq]      <= in_flit;
                        rob_slot_valid_r[in_src_idx][in_seq] <= 1'b1;
                        if (seq_is_ooo) begin
                            ooo_cnt_r <= ooo_cnt_r + 32'd1;
                        end
                    end
                end

                // Step 2: In-order head retirement onto output register
                if (drain_cand_valid && (!out_valid_r || rob_out_ready)) begin
                    logic [NODE_IDX_W-1:0] dn;
                    logic [NOC_SEQ_W-1:0]  dh_seq;
                    dn     = drain_cand_node;
                    dh_seq = head_seq_r[dn];

                    if (!(flush_stream_valid && flush_stream_mask[dn])) begin
                        out_valid_r                  <= 1'b1;
                        out_flit_r                   <= rob_slots_r[dn][dh_seq];
                        rob_slot_valid_r[dn][dh_seq] <= 1'b0;
                        head_seq_r[dn]               <= dh_seq + NOC_SEQ_W'(1);
                        gap_timer_r[dn]              <= 16'd0;
                        retired_cnt_r                <= retired_cnt_r + 32'd1;
                        stream_retire_cnt_r[dn]      <= stream_retire_cnt_r[dn] + 32'd1;
                        drain_rr_r                   <= NODE_IDX_W'((int'(dn) + 1) % NUM_NODES);
                        if (dh_seq == {NOC_SEQ_W{1'b1}}) begin
                            stream_epoch_cnt_r[dn] <= stream_epoch_cnt_r[dn] + 16'd1;
                        end
                        if (drain_cand_hi_occ) begin
                            burst_drain_cnt_r <= burst_drain_cnt_r + 32'd1;
                        end
                        if (rob_slots_r[dn][dh_seq].hdr.poison) begin
                            poison_retire_cnt_r <= poison_retire_cnt_r + 32'd1;
                        end
                    end
                end

                // Step 3: Per-source gap timeout monitoring and optional skip recovery
                for (int n = 0; n < NUM_NODES; ++n) begin
                    logic being_drained;
                    being_drained = drain_cand_valid && (!out_valid_r || rob_out_ready) &&
                                    (int'(drain_cand_node) == n);

                    if (!being_drained && !(flush_stream_valid && flush_stream_mask[n])) begin
                        if (node_gap_pending[n]) begin
                            if (gap_timer_r[n] > gap_max_age_r[n]) begin
                                gap_max_age_r[n] <= gap_timer_r[n];
                            end
                            if (gap_timer_r[n] != 16'hFFFF) begin
                                gap_timer_r[n] <= gap_timer_r[n] + 16'd1;
                            end
                            if (node_gap_timed_out[n]) begin
                                gap_timeout_r[n] <= 1'b1;
                                if (force_skip_on_timeout) begin
                                    head_seq_r[n]   <= head_seq_r[n] + NOC_SEQ_W'(1);
                                    gap_timer_r[n]  <= 16'd0;
                                    gap_skips_cnt_r <= gap_skips_cnt_r + 32'd1;
                                end
                            end
                        end else begin
                            gap_timer_r[n] <= 16'd0;
                        end
                    end
                end
            end
        end
    end

    assign rob_out_valid          = out_valid_r;
    assign rob_out_flit           = out_flit_r;
    assign expected_seq_out       = head_seq_r;
    assign slot_valid_mask_out    = rob_slot_valid_r;
    assign stream_occ_out         = stream_occ_r;
    assign stream_peak_occ_out    = stream_peak_occ_r;
    assign stream_max_gap_age_out = gap_max_age_r;
    assign stream_sack_mask_out   = comb_sack_mask;
    assign gap_pending_out        = node_gap_pending;
    assign gap_timeout_err_out    = gap_timeout_r;
    assign dup_seq_pulse_out      = dup_pulse_r;
    assign stale_seq_pulse_out    = stale_pulse_r;
    assign gap_fault_alert_out    = rob_en && (|gap_timeout_r);
    assign in_order_retired_out   = retired_cnt_r;
    assign ooo_buffered_out       = ooo_cnt_r;
    assign dup_stale_drops_out    = drop_cnt_r;
    assign gap_skips_total_out    = gap_skips_cnt_r;
    assign poison_retired_out     = poison_retire_cnt_r;
    assign bypass_retired_out     = bypass_retire_cnt_r;
    assign burst_drain_events_out = burst_drain_cnt_r;
    assign stream_seq_epochs_out  = stream_epoch_cnt_r;

    `UNUSED_VAR (stream_retire_cnt_r)

`ifdef SIMULATION
    `RUNTIME_ASSERT(!out_valid_r || out_flit_r.valid,
                    ("VX_noc_pkt_rob: valid rob_out_flit must carry valid=1"))
`endif

endmodule
