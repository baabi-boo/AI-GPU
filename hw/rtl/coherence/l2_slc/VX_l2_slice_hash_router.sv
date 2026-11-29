// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_slice_hash_router #(
    parameter int NUM_SLICES = 4
) (
    input  logic                                      clk,
    input  logic                                      reset,
    input  logic                                      dual_die_en,
    input  logic                                      local_die_id,
    input  VX_l2_moesi_pkg::l2_coh_req_t              req_in,
    output logic                                      req_ready,
    output logic [NUM_SLICES-1:0]                     slice_req_valid,
    input  logic [NUM_SLICES-1:0]                     slice_req_ready,
    output VX_l2_moesi_pkg::l2_coh_req_t              slice_req_out,
    output logic                                      remote_die_req_valid,
    input  logic                                      remote_die_req_ready,
    output logic [$clog2(NUM_SLICES)-1:0]             routed_slice_id,
    output logic [5:0]                                routed_hbm_pc
);
    import VX_l2_moesi_pkg::*;

    localparam int SLICE_IDX_W = (NUM_SLICES > 1) ? $clog2(NUM_SLICES) : 1;

    `STATIC_ASSERT((NUM_SLICES >= 1) && (NUM_SLICES <= L2_ARCH_SLICES_PER_DIE),
                   ("VX_l2_slice_hash_router: NUM_SLICES must be in [1, 8]"))
    `STATIC_ASSERT(`IS_POW2(NUM_SLICES),
                   ("VX_l2_slice_hash_router: NUM_SLICES must be power of 2"))

    // -------------------------------------------------------------------------
    // Combinational XOR-Folded Home Die, Slice, and HBM3E Pseudo-Channel Hash
    // -------------------------------------------------------------------------
    logic                      raw_die_id;
    logic [L2_SLICE_ID_W-1:0]  raw_slice_id;
    logic [5:0]                raw_hbm_pc;
    logic [SLICE_IDX_W-1:0]    masked_slice_id;
    logic                      is_remote_die;

    always_comb begin
        raw_die_id      = l2_hash_die_id(req_in.addr, dual_die_en);
        raw_slice_id    = l2_hash_slice_id(req_in.addr, dual_die_en);
        raw_hbm_pc      = l2_hash_hbm_pc(req_in.addr, dual_die_en);
        masked_slice_id = raw_slice_id[SLICE_IDX_W-1:0];
        is_remote_die   = dual_die_en && (raw_die_id != local_die_id);
    end

    // -------------------------------------------------------------------------
    // Dual-Slot Ingress Skid Buffer + Egress Stage for Zero Bubble Streaming
    // -------------------------------------------------------------------------
    typedef struct packed {
        l2_coh_req_t            req;
        logic                   is_remote;
        logic [SLICE_IDX_W-1:0] slice_id;
        logic [5:0]             hbm_pc;
    } router_buf_entry_t;

    router_buf_entry_t in_entry;
    router_buf_entry_t skid_entry_r;
    router_buf_entry_t stage_entry_r;
    logic              skid_valid_r;
    logic              stage_valid_r;
    logic              stage_fire_out;
    logic              sel_target_ready;
    logic              in_fire;

    always_comb begin
        in_entry.req       = req_in;
        in_entry.is_remote = is_remote_die;
        in_entry.slice_id  = masked_slice_id;
        in_entry.hbm_pc    = raw_hbm_pc;
    end

    always_comb begin
        if (stage_entry_r.is_remote) begin
            sel_target_ready = remote_die_req_ready;
        end else begin
            sel_target_ready = slice_req_ready[stage_entry_r.slice_id];
        end
    end

    assign stage_fire_out = stage_valid_r && sel_target_ready;
    assign req_ready      = (~skid_valid_r);
    assign in_fire        = req_in.valid && req_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            skid_valid_r  <= 1'b0;
            stage_valid_r <= 1'b0;
            skid_entry_r  <= '0;
            stage_entry_r <= '0;
        end else begin
            if (stage_fire_out) begin
                if (skid_valid_r) begin
                    stage_valid_r <= 1'b1;
                    stage_entry_r <= skid_entry_r;
                    if (in_fire) begin
                        skid_valid_r <= 1'b1;
                        skid_entry_r <= in_entry;
                    end else begin
                        skid_valid_r <= 1'b0;
                    end
                end else if (in_fire) begin
                    stage_valid_r <= 1'b1;
                    stage_entry_r <= in_entry;
                end else begin
                    stage_valid_r <= 1'b0;
                end
            end else if (!stage_valid_r) begin
                if (skid_valid_r) begin
                    stage_valid_r <= 1'b1;
                    stage_entry_r <= skid_entry_r;
                    if (in_fire) begin
                        skid_valid_r <= 1'b1;
                        skid_entry_r <= in_entry;
                    end else begin
                        skid_valid_r <= 1'b0;
                    end
                end else if (in_fire) begin
                    stage_valid_r <= 1'b1;
                    stage_entry_r <= in_entry;
                end
            end else if (in_fire) begin
                skid_valid_r <= 1'b1;
                skid_entry_r <= in_entry;
            end
        end
    end

    // -------------------------------------------------------------------------
    // Per-Slice Demux, Remote-Die Forward & Detailed Routing Telemetry
    // -------------------------------------------------------------------------
    logic [NUM_SLICES-1:0]       slice_valid_vec;
    logic [NUM_SLICES-1:0]       slice_fire_vec;
    logic                        remote_fire;
    logic [NUM_SLICES-1:0][31:0] slice_route_cnt_r;
    logic [NUM_SLICES-1:0][31:0] slice_stall_cnt_r;
    logic [7:0][31:0]            hbm_mc_hist_cnt_r;
    logic [3:0][31:0]            qos_hist_cnt_r;
    logic [31:0]                 local_route_cnt_r;
    logic [31:0]                 remote_route_cnt_r;
    logic [31:0]                 backpressure_cnt_r;
    logic [31:0]                 amo_route_cnt_r;
    logic [31:0]                 tensor_red_cnt_r;
    logic [31:0]                 poison_route_cnt_r;
    logic [31:0]                 skid_fill_cnt_r;
    logic [31:0]                 unaligned_cnt_r;

    always_comb begin
        slice_valid_vec      = '0;
        remote_die_req_valid = 1'b0;
        if (stage_valid_r) begin
            if (stage_entry_r.is_remote) begin
                remote_die_req_valid = 1'b1;
            end else begin
                slice_valid_vec[stage_entry_r.slice_id] = 1'b1;
            end
        end
    end

    assign slice_req_valid = slice_valid_vec;
    assign slice_req_out   = stage_entry_r.req;
    assign routed_slice_id = stage_entry_r.slice_id;
    assign routed_hbm_pc   = stage_entry_r.hbm_pc;

    for (genvar s = 0; s < NUM_SLICES; ++s) begin : g_slice_fire
        assign slice_fire_vec[s] = slice_valid_vec[s] && slice_req_ready[s];
    end

    assign remote_fire = remote_die_req_valid && remote_die_req_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            slice_route_cnt_r  <= '0;
            slice_stall_cnt_r  <= '0;
            hbm_mc_hist_cnt_r  <= '0;
            qos_hist_cnt_r     <= '0;
            local_route_cnt_r  <= 32'd0;
            remote_route_cnt_r <= 32'd0;
            backpressure_cnt_r <= 32'd0;
            amo_route_cnt_r    <= 32'd0;
            tensor_red_cnt_r   <= 32'd0;
            poison_route_cnt_r <= 32'd0;
            skid_fill_cnt_r    <= 32'd0;
            unaligned_cnt_r    <= 32'd0;
        end else begin
            for (int s = 0; s < NUM_SLICES; ++s) begin
                if (slice_fire_vec[s]) begin
                    slice_route_cnt_r[s] <= slice_route_cnt_r[s] + 32'd1;
                end
                if (slice_valid_vec[s] && !slice_req_ready[s]) begin
                    slice_stall_cnt_r[s] <= slice_stall_cnt_r[s] + 32'd1;
                end
            end
            if (|slice_fire_vec) begin
                local_route_cnt_r <= local_route_cnt_r + 32'd1;
            end
            if (remote_fire) begin
                remote_route_cnt_r <= remote_route_cnt_r + 32'd1;
            end
            if (stage_valid_r && !sel_target_ready) begin
                backpressure_cnt_r <= backpressure_cnt_r + 32'd1;
            end
            if (skid_valid_r) begin
                skid_fill_cnt_r <= skid_fill_cnt_r + 32'd1;
            end
            if (stage_fire_out) begin
                hbm_mc_hist_cnt_r[stage_entry_r.hbm_pc[2:0]] <=
                    hbm_mc_hist_cnt_r[stage_entry_r.hbm_pc[2:0]] + 32'd1;
                qos_hist_cnt_r[stage_entry_r.req.qos] <=
                    qos_hist_cnt_r[stage_entry_r.req.qos] + 32'd1;
                if (stage_entry_r.req.op == COH_REQ_ATOMIC) begin
                    amo_route_cnt_r <= amo_route_cnt_r + 32'd1;
                end
                if (stage_entry_r.req.op == COH_REQ_TENSOR_RED) begin
                    tensor_red_cnt_r <= tensor_red_cnt_r + 32'd1;
                end
                if (stage_entry_r.req.poison) begin
                    poison_route_cnt_r <= poison_route_cnt_r + 32'd1;
                end
                if (stage_entry_r.req.addr[5:0] != 6'd0) begin
                    unaligned_cnt_r <= unaligned_cnt_r + 32'd1;
                end
            end
        end
    end

    `UNUSED_VAR (slice_route_cnt_r)
    `UNUSED_VAR (slice_stall_cnt_r)
    `UNUSED_VAR (hbm_mc_hist_cnt_r)
    `UNUSED_VAR (qos_hist_cnt_r)
    `UNUSED_VAR (local_route_cnt_r)
    `UNUSED_VAR (remote_route_cnt_r)
    `UNUSED_VAR (backpressure_cnt_r)
    `UNUSED_VAR (amo_route_cnt_r)
    `UNUSED_VAR (tensor_red_cnt_r)
    `UNUSED_VAR (poison_route_cnt_r)
    `UNUSED_VAR (skid_fill_cnt_r)
    `UNUSED_VAR (unaligned_cnt_r)

    if (L2_SLICE_ID_W > SLICE_IDX_W) begin : g_spare_slice_bits
        logic slice_hi_parity_gate;
        assign slice_hi_parity_gate = (^raw_slice_id[L2_SLICE_ID_W-1:SLICE_IDX_W]) & 1'b0;
        always_ff @(posedge clk) begin
            if (!reset && slice_hi_parity_gate) begin
                slice_route_cnt_r[0] <= slice_route_cnt_r[0];
            end
        end
    end

endmodule
