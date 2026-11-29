// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_mshr_table #(
    parameter int MSHR_DEPTH = VX_l2_moesi_pkg::L2_SIM_MSHR_DEPTH
) (
    input  logic                                    clk,
    input  logic                                    reset,
    // Allocation port
    input  logic                                    alloc_valid,
    output logic                                    alloc_ready,
    input  VX_l2_moesi_pkg::l2_mshr_entry_t         alloc_entry,
    // Retirement by transaction ID
    input  logic                                    retire_valid,
    input  logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] retire_txn_id,
    // Address CAM hazard / coalescing lookup (128B cacheline aligned)
    input  logic                                    cam_lookup_valid,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     cam_lookup_addr,
    output logic                                    cam_hit,
    output logic [$clog2(MSHR_DEPTH)-1:0]           cam_hit_idx,
    output VX_l2_moesi_pkg::l2_mshr_entry_t         cam_hit_entry,
    // Status & age telemetry
    output logic                                    mshr_full,
    output logic                                    mshr_empty,
    output logic [$clog2(MSHR_DEPTH):0]             mshr_occ_count,
    output logic [7:0]                              oldest_age_out
);
    import VX_l2_moesi_pkg::*;

    localparam int IDX_W = (MSHR_DEPTH > 1) ? $clog2(MSHR_DEPTH) : 1;
    localparam int OCC_W = $clog2(MSHR_DEPTH) + 1;

    `STATIC_ASSERT((MSHR_DEPTH >= 1) && `IS_POW2(MSHR_DEPTH),
                   ("VX_l2_mshr_table: MSHR_DEPTH must be a power of 2"))

    // -------------------------------------------------------------------------
    // MSHR Entry Array & Per-Slot Valid/Age State
    // -------------------------------------------------------------------------
    l2_mshr_entry_t [MSHR_DEPTH-1:0] entries_r;
    logic [MSHR_DEPTH-1:0]           slot_valid_vec;
    logic [MSHR_DEPTH-1:0]           slot_free_vec;
    logic [MSHR_DEPTH-1:0]           retire_match_vec;
    logic [MSHR_DEPTH-1:0]           cam_match_vec;

    `UNUSED_VAR (cam_lookup_addr[6:0])

    for (genvar i = 0; i < MSHR_DEPTH; ++i) begin : g_mshr_slots
        assign slot_valid_vec[i]   = entries_r[i].valid;
        assign slot_free_vec[i]    = ~entries_r[i].valid;
        assign retire_match_vec[i] = retire_valid && entries_r[i].valid &&
                                     (entries_r[i].txn_id == retire_txn_id);
        assign cam_match_vec[i]    = cam_lookup_valid && entries_r[i].valid &&
                                     (entries_r[i].addr[L2_PA_W-1:7] == cam_lookup_addr[L2_PA_W-1:7]);
    end

    // Free slot selection
    logic [MSHR_DEPTH-1:0] free_oh_unused;
    logic [IDX_W-1:0]      free_idx;
    logic                  has_free_slot;

    VX_priority_encoder #(
        .N       (MSHR_DEPTH),
        .REVERSE (0)
    ) u_free_slot_enc (
        .data_in    (slot_free_vec),
        .onehot_out (free_oh_unused),
        .index_out  (free_idx),
        .valid_out  (has_free_slot)
    );
    `UNUSED_VAR (free_oh_unused)

    // CAM hit selection
    logic [MSHR_DEPTH-1:0] cam_oh_unused;
    VX_priority_encoder #(
        .N       (MSHR_DEPTH),
        .REVERSE (0)
    ) u_cam_hit_enc (
        .data_in    (cam_match_vec),
        .onehot_out (cam_oh_unused),
        .index_out  (cam_hit_idx),
        .valid_out  (cam_hit)
    );
    `UNUSED_VAR (cam_oh_unused)

    assign cam_hit_entry = cam_hit ? entries_r[cam_hit_idx] : '0;

    // Retire match selection
    logic [MSHR_DEPTH-1:0] retire_oh_unused;
    logic [IDX_W-1:0]      retire_idx;
    logic                  has_retire_hit;

    VX_priority_encoder #(
        .N       (MSHR_DEPTH),
        .REVERSE (0)
    ) u_retire_enc (
        .data_in    (retire_match_vec),
        .onehot_out (retire_oh_unused),
        .index_out  (retire_idx),
        .valid_out  (has_retire_hit)
    );
    `UNUSED_VAR (retire_oh_unused)

    logic [IDX_W-1:0] alloc_slot_idx;
    logic             can_alloc;

    always_comb begin
        if (has_free_slot) begin
            alloc_slot_idx = free_idx;
            can_alloc      = 1'b1;
        end else if (has_retire_hit) begin
            alloc_slot_idx = retire_idx;
            can_alloc      = 1'b1;
        end else begin
            alloc_slot_idx = '0;
            can_alloc      = 1'b0;
        end
    end

    assign alloc_ready = can_alloc;

    // Exact occupancy count & oldest entry age
    logic [OCC_W-1:0] occ_comb;
    logic [7:0]       max_age_comb;

    always_comb begin
        occ_comb     = '0;
        max_age_comb = 8'd0;
        for (int i = 0; i < MSHR_DEPTH; ++i) begin
            if (slot_valid_vec[i]) begin
                occ_comb = occ_comb + OCC_W'(1);
                if (entries_r[i].age_cnt > max_age_comb) begin
                    max_age_comb = entries_r[i].age_cnt;
                end
            end
        end
    end

    assign mshr_occ_count = occ_comb;
    assign mshr_full      = ~has_free_slot;
    assign mshr_empty     = (occ_comb == '0);
    assign oldest_age_out = max_age_comb;

    // -------------------------------------------------------------------------
    // Sequential MSHR Allocation, Retirement & Saturated Age Tracking
    // -------------------------------------------------------------------------
    logic        do_alloc;
    logic [31:0] alloc_cnt_r;
    logic [31:0] retire_cnt_r;
    logic [31:0] cam_hit_cnt_r;

    assign do_alloc = alloc_valid && alloc_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            for (int i = 0; i < MSHR_DEPTH; ++i) begin
                entries_r[i] <= '0;
            end
            alloc_cnt_r   <= 32'd0;
            retire_cnt_r  <= 32'd0;
            cam_hit_cnt_r <= 32'd0;
        end else begin
            if (do_alloc) begin
                alloc_cnt_r <= alloc_cnt_r + 32'd1;
            end
            if (has_retire_hit) begin
                retire_cnt_r <= retire_cnt_r + 32'd1;
            end
            if (cam_hit) begin
                cam_hit_cnt_r <= cam_hit_cnt_r + 32'd1;
            end

            for (int i = 0; i < MSHR_DEPTH; ++i) begin
                if (do_alloc && (alloc_slot_idx == IDX_W'(i))) begin
                    entries_r[i]         <= alloc_entry;
                    entries_r[i].valid   <= 1'b1;
                    entries_r[i].age_cnt <= 8'd0;
                end else if (retire_match_vec[i]) begin
                    entries_r[i].valid   <= 1'b0;
                    entries_r[i].age_cnt <= 8'd0;
                end else if (entries_r[i].valid) begin
                    if (entries_r[i].age_cnt != 8'hFF) begin
                        entries_r[i].age_cnt <= entries_r[i].age_cnt + 8'd1;
                    end
                end
            end
        end
    end

    `UNUSED_VAR (alloc_cnt_r)
    `UNUSED_VAR (retire_cnt_r)
    `UNUSED_VAR (cam_hit_cnt_r)

    `RUNTIME_ASSERT(!retire_valid || ($countones(retire_match_vec) <= 1),
                    ("VX_l2_mshr_table: duplicate txn_id 0x%0h in MSHR", retire_txn_id))

endmodule
