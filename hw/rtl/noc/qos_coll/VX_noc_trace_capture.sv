// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Circular Debug / Telemetry Flit Trace Capture Buffer:
// - Captures NoC flits matching programmable trigger filters: source/dest node ID,
//   virtual-network bitmask, ECC uncorrectable error (UE), or deadlock alert.
// - Attaches a 32-bit monotonic cycle timestamp and trigger reason flags to each
//   recorded trace entry inside a circular DEPTH-entry buffer (default 64).
// - Supports wrap-around pointer management, freeze-on-trigger-full option,
//   read-out cursor / random-access read port, and high-watermark counters.
module VX_noc_trace_capture #(
    parameter int MESH_X      = VX_noc_pkg::NOC_ARCH_MESH_X,
    parameter int MESH_Y      = VX_noc_pkg::NOC_ARCH_MESH_Y,
    parameter int NUM_VCS     = VX_noc_pkg::NOC_NUM_VCS,
    parameter int TRACE_DEPTH = 64,
    parameter int PTR_W       = $clog2(TRACE_DEPTH)
) (
    input  logic                                    clk,
    input  logic                                    reset,

    // Capture control & programmable trigger filters
    input  logic                                    capture_en,
    input  logic                                    clear_buf,
    input  logic                                    freeze_on_wrap,
    input  logic                                    unfreeze_pulse,
    input  logic [PTR_W-1:0]                        post_trig_depth,
    input  logic                                    filter_node_en,
    input  logic [VX_noc_pkg::NOC_NODE_ID_W-1:0]    filter_node_id,
    input  logic [NUM_VCS-1:0]                      filter_vn_mask,
    input  logic                                    filter_qos_en,
    input  logic [1:0]                              filter_qos_min,
    input  logic                                    filter_op_en,
    input  logic [VX_noc_pkg::NOC_COH_OP_W-1:0]     filter_coh_op,
    input  logic                                    trig_on_ecc_ue,
    input  logic                                    trig_on_deadlock,
    input  logic                                    trig_on_poison,
    input  logic                                    trig_all_valid,
    input  logic [7:0]                              capture_holdoff_cycles,

    // Observed flit & fault telemetry inputs
    input  VX_noc_pkg::noc_flit_t                   obs_flit,
    input  logic                                    ecc_ue_alert_in,
    input  logic                                    deadlock_alert_in,
    input  logic [1:0]                              ecn_level_in,

    // Read-out port (direct address or auto-advancing cursor mode)
    input  logic                                    rd_en,
    input  logic                                    rd_cursor_mode,
    input  logic                                    rd_cursor_reset,
    input  logic [PTR_W-1:0]                        rd_addr,
    output logic                                    rd_valid_out,
    output logic [31:0]                             rd_timestamp_out,
    output VX_noc_pkg::noc_flit_hdr_t               rd_hdr_out,
    output logic [63:0]                             rd_payload_lo_out,
    output logic [3:0]                              rd_trig_flags_out,
    output logic [PTR_W-1:0]                        rd_cursor_out,

    // Summary, wrap-around, per-VN capture counts & watermark outputs
    output logic [PTR_W:0]                          trace_count_out,
    output logic [PTR_W-1:0]                        wr_ptr_out,
    output logic [PTR_W-1:0]                        first_trig_ptr_out,
    output logic                                    wrapped_out,
    output logic                                    frozen_out,
    output logic                                    triggered_out,
    output logic [PTR_W:0]                          high_watermark_out,
    output logic [NUM_VCS-1:0][31:0]                vn_capture_cnt_out,
    output logic [3:0][31:0]                        qos_capture_cnt_out,
    output logic [VX_noc_pkg::NOC_MAX_NODES-1:0]    src_seen_mask_out,
    output logic [31:0]                             ecc_trig_cnt_out,
    output logic [31:0]                             dl_trig_cnt_out,
    output logic [31:0]                             total_captured_out,
    output logic [31:0]                             dropped_frozen_out,
    output logic [31:0]                             trace_digest_out
);
    import VX_noc_pkg::*;

    `STATIC_ASSERT(MESH_X >= 1 && MESH_Y >= 1 && ((MESH_X * MESH_Y) <= NOC_MAX_NODES),
                   ("Mesh dimensions out of range"))
    `STATIC_ASSERT(TRACE_DEPTH >= 8 && ((TRACE_DEPTH & (TRACE_DEPTH - 1)) == 0),
                   ("TRACE_DEPTH must be a power of 2 >= 8"))
    `STATIC_ASSERT(NUM_VCS == NOC_NUM_VCS, ("NUM_VCS must match NOC_NUM_VCS"))

    typedef struct packed {
        logic          valid;
        logic [31:0]   timestamp;
        noc_flit_hdr_t hdr;
        logic [63:0]   payload_lo;
        logic [3:0]    trig_flags; // [0]=flit_match, [1]=ecc_ue, [2]=deadlock, [3]=ecn>=2 or poison
    } trace_entry_t;

    trace_entry_t [TRACE_DEPTH-1:0] trace_mem_r;
    logic [31:0]                    cycle_cnt_r;
    logic [7:0]                     holdoff_cnt_r;
    logic [PTR_W-1:0]               wr_ptr_r;
    logic [PTR_W-1:0]               rd_cursor_r;
    logic [PTR_W-1:0]               first_trig_ptr_r;
    logic                           first_trig_lat_r;
    logic [PTR_W:0]                 count_r;
    logic [PTR_W:0]                 watermark_r;
    logic [PTR_W:0]                 post_rem_r;
    logic                           post_armed_r;
    logic                           wrapped_r;
    logic                           triggered_r;
    logic                           frozen_r;
    logic [NUM_VCS-1:0][31:0]       vn_cap_cnt_r;
    logic [3:0][31:0]               qos_cap_cnt_r;
    logic [NOC_MAX_NODES-1:0]       src_seen_r;
    logic [31:0]                    total_cap_r;
    logic [31:0]                    dropped_frozen_r;
    logic [31:0]                    ecc_trig_cnt_r;
    logic [31:0]                    dl_trig_cnt_r;
    logic [31:0]                    digest_r;

    // Registered read-out port
    logic                           rd_valid_r;
    logic [31:0]                    rd_ts_r;
    noc_flit_hdr_t                  rd_hdr_r;
    logic [63:0]                    rd_pay_lo_r;
    logic [3:0]                     rd_flags_r;

    // Combinational trigger evaluation
    logic [NOC_NODE_ID_W-1:0] src_id;
    logic [NOC_NODE_ID_W-1:0] dst_id;
    logic                     node_match;
    logic                     vn_match;
    logic                     qos_match;
    logic                     op_match;
    logic                     flit_match;
    logic                     ecc_trig;
    logic                     dl_trig;
    logic                     poison_trig;
    logic                     ecn_trig;
    logic                     any_trig_cond;
    logic                     fault_trig_cond;
    logic                     do_capture;
    logic [3:0]               trig_flags_comb;
    logic [PTR_W-1:0]         eff_rd_addr;
    noc_flit_hdr_t            synth_hdr;

    always_comb begin
        src_id = noc_coord_to_node_id(obs_flit.hdr.src, MESH_X);
        dst_id = noc_coord_to_node_id(obs_flit.hdr.dst, MESH_X);

        node_match = !filter_node_en ||
                     (src_id == filter_node_id) ||
                     (dst_id == filter_node_id);

        if (filter_vn_mask == '0) begin
            vn_match = 1'b1;
        end else if (int'(obs_flit.hdr.vn) < NUM_VCS) begin
            vn_match = filter_vn_mask[int'(obs_flit.hdr.vn)];
        end else begin
            vn_match = 1'b0;
        end

        qos_match = !filter_qos_en || (obs_flit.hdr.qos >= noc_qos_e'(filter_qos_min));
        op_match  = !filter_op_en  || (obs_flit.hdr.coh_op == filter_coh_op);

        flit_match = obs_flit.valid && node_match && vn_match && qos_match && op_match &&
                     (trig_all_valid || filter_node_en || (filter_vn_mask != '0));
        ecc_trig    = trig_on_ecc_ue && ecc_ue_alert_in;
        dl_trig     = trig_on_deadlock && deadlock_alert_in;
        poison_trig = trig_on_poison && obs_flit.valid && obs_flit.hdr.poison;
        ecn_trig    = (ecn_level_in >= 2'd2) && obs_flit.valid;

        fault_trig_cond = ecc_trig || dl_trig || poison_trig;
        any_trig_cond   = flit_match || fault_trig_cond || ecn_trig;
        trig_flags_comb = {(ecn_trig || poison_trig), dl_trig, ecc_trig, flit_match};
        do_capture      = capture_en && !clear_buf && !frozen_r &&
                          ((holdoff_cnt_r == 8'd0) || fault_trig_cond) &&
                          (any_trig_cond || (post_armed_r && obs_flit.valid));

        eff_rd_addr = rd_cursor_mode ? rd_cursor_r : rd_addr;

        synth_hdr = obs_flit.valid ? obs_flit.hdr : '0;
        if (!obs_flit.valid && (ecc_trig || dl_trig)) begin
            synth_hdr.poison = ecc_trig;
            synth_hdr.vn     = dl_trig ? VN_ESC : VN_REQ;
        end
    end

    always_ff @(posedge clk) begin
        if (reset || clear_buf) begin
            for (int i = 0; i < TRACE_DEPTH; ++i) begin
                trace_mem_r[i] <= '0;
            end
            if (reset) begin
                cycle_cnt_r <= 32'd0;
            end
            holdoff_cnt_r    <= 8'd0;
            wr_ptr_r         <= '0;
            rd_cursor_r      <= '0;
            first_trig_ptr_r <= '0;
            first_trig_lat_r <= 1'b0;
            count_r          <= '0;
            watermark_r      <= '0;
            post_rem_r       <= '0;
            post_armed_r     <= 1'b0;
            wrapped_r        <= 1'b0;
            triggered_r      <= 1'b0;
            frozen_r         <= 1'b0;
            vn_cap_cnt_r     <= '0;
            qos_cap_cnt_r    <= '0;
            src_seen_r       <= '0;
            total_cap_r      <= 32'd0;
            dropped_frozen_r <= 32'd0;
            ecc_trig_cnt_r   <= 32'd0;
            dl_trig_cnt_r    <= 32'd0;
            digest_r         <= 32'd0;
            rd_valid_r       <= 1'b0;
            rd_ts_r          <= 32'd0;
            rd_hdr_r         <= '0;
            rd_pay_lo_r      <= 64'd0;
            rd_flags_r       <= 4'd0;
        end else begin
            cycle_cnt_r <= cycle_cnt_r + 32'd1;

            if (unfreeze_pulse) begin
                frozen_r     <= 1'b0;
                post_armed_r <= 1'b0;
                post_rem_r   <= '0;
            end

            if (capture_en && frozen_r && any_trig_cond) begin
                dropped_frozen_r <= dropped_frozen_r + 32'd1;
            end

            if (do_capture) begin
                trace_entry_t new_ent;
                logic [PTR_W:0] nxt_cnt;

                new_ent.valid      = 1'b1;
                new_ent.timestamp  = cycle_cnt_r;
                new_ent.hdr        = synth_hdr;
                new_ent.payload_lo = obs_flit.valid ? obs_flit.payload[63:0] : 64'd0;
                new_ent.trig_flags = trig_flags_comb;

                trace_mem_r[wr_ptr_r] <= new_ent;
                triggered_r           <= 1'b1;
                total_cap_r           <= total_cap_r + 32'd1;
                holdoff_cnt_r         <= capture_holdoff_cycles;
                digest_r              <= {digest_r[30:0], digest_r[31]} ^
                                         new_ent.payload_lo[31:0] ^
                                         {28'd0, trig_flags_comb};

                if (int'(src_id) < NOC_MAX_NODES) begin
                    src_seen_r[src_id[3:0]] <= 1'b1;
                end

                if (!first_trig_lat_r) begin
                    first_trig_lat_r <= 1'b1;
                    first_trig_ptr_r <= wr_ptr_r;
                end

                if (int'(synth_hdr.vn) < NUM_VCS) begin
                    vn_cap_cnt_r[int'(synth_hdr.vn)] <= vn_cap_cnt_r[int'(synth_hdr.vn)] + 32'd1;
                end
                qos_cap_cnt_r[synth_hdr.qos] <= qos_cap_cnt_r[synth_hdr.qos] + 32'd1;
                if (ecc_trig) begin
                    ecc_trig_cnt_r <= ecc_trig_cnt_r + 32'd1;
                end
                if (dl_trig) begin
                    dl_trig_cnt_r <= dl_trig_cnt_r + 32'd1;
                end

                // Arm post-trigger countdown window when fault trigger fires and post_trig_depth > 0
                if (fault_trig_cond && (post_trig_depth != '0) && !post_armed_r) begin
                    post_armed_r <= 1'b1;
                    post_rem_r   <= {1'b0, post_trig_depth};
                end else if (post_armed_r) begin
                    if (post_rem_r <= (PTR_W+1)'(1)) begin
                        post_armed_r <= 1'b0;
                        post_rem_r   <= '0;
                        frozen_r     <= 1'b1;
                    end else begin
                        post_rem_r <= post_rem_r - (PTR_W+1)'(1);
                    end
                end

                if (int'(wr_ptr_r) == (TRACE_DEPTH - 1)) begin
                    wr_ptr_r  <= '0;
                    wrapped_r <= 1'b1;
                    if (freeze_on_wrap) begin
                        frozen_r <= 1'b1;
                    end
                end else begin
                    wr_ptr_r <= wr_ptr_r + PTR_W'(1);
                end

                if (int'(count_r) < TRACE_DEPTH) begin
                    nxt_cnt = count_r + (PTR_W+1)'(1);
                    count_r <= nxt_cnt;
                    if (nxt_cnt > watermark_r) begin
                        watermark_r <= nxt_cnt;
                    end
                end
            end else if (holdoff_cnt_r != 8'd0) begin
                holdoff_cnt_r <= holdoff_cnt_r - 8'd1;
            end

            if (rd_cursor_reset) begin
                rd_cursor_r <= wrapped_r ? wr_ptr_r : '0;
            end else if (rd_en && rd_cursor_mode) begin
                rd_cursor_r <= rd_cursor_r + PTR_W'(1);
            end

            if (rd_en) begin
                rd_valid_r  <= trace_mem_r[eff_rd_addr].valid;
                rd_ts_r     <= trace_mem_r[eff_rd_addr].timestamp;
                rd_hdr_r    <= trace_mem_r[eff_rd_addr].hdr;
                rd_pay_lo_r <= trace_mem_r[eff_rd_addr].payload_lo;
                rd_flags_r  <= trace_mem_r[eff_rd_addr].trig_flags;
            end else begin
                rd_valid_r <= 1'b0;
            end
        end
    end

    assign trace_count_out     = count_r;
    assign wr_ptr_out          = wr_ptr_r;
    assign first_trig_ptr_out  = first_trig_ptr_r;
    assign wrapped_out         = wrapped_r;
    assign frozen_out          = frozen_r;
    assign triggered_out       = triggered_r;
    assign high_watermark_out  = watermark_r;
    assign vn_capture_cnt_out  = vn_cap_cnt_r;
    assign qos_capture_cnt_out = qos_cap_cnt_r;
    assign src_seen_mask_out   = src_seen_r;
    assign ecc_trig_cnt_out    = ecc_trig_cnt_r;
    assign dl_trig_cnt_out     = dl_trig_cnt_r;
    assign total_captured_out  = total_cap_r;
    assign dropped_frozen_out  = dropped_frozen_r;
    assign trace_digest_out    = digest_r;

    assign rd_valid_out        = rd_valid_r;
    assign rd_timestamp_out    = rd_ts_r;
    assign rd_hdr_out          = rd_hdr_r;
    assign rd_payload_lo_out   = rd_pay_lo_r;
    assign rd_trig_flags_out   = rd_flags_r;
    assign rd_cursor_out       = rd_cursor_r;

    `UNUSED_VAR (obs_flit)

endmodule
