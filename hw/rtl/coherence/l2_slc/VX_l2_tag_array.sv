// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_tag_array #(
    parameter int NUM_SETS = VX_l2_moesi_pkg::L2_SIM_SETS,
    parameter int NUM_WAYS = VX_l2_moesi_pkg::L2_SIM_WAYS,
    parameter int TAG_W    = VX_l2_moesi_pkg::L2_PA_W - 7 - $clog2(NUM_SETS),
    parameter int SET_W    = (NUM_SETS > 1) ? $clog2(NUM_SETS) : 1,
    parameter int WAY_W    = (NUM_WAYS > 1) ? $clog2(NUM_WAYS) : 1
) (
    input  logic                        clk,
    input  logic                        reset,
    // Lookup port
    input  logic                        lookup_en,
    input  logic [SET_W-1:0]            lookup_set,
    input  logic [TAG_W-1:0]            lookup_tag,
    input  logic [2:0]                  lookup_mig_part_id,
    output logic                        lookup_hit,
    output logic [WAY_W-1:0]            lookup_hit_way,
    output logic                        lookup_hit_dirty,
    output logic [1:0]                  lookup_hit_sector_mask,
    output logic                        lookup_parity_err,
    // Full-way status readout for replacement & victim inspection
    output logic [NUM_WAYS-1:0]         ways_valid_out,
    output logic [NUM_WAYS-1:0]         ways_dirty_out,
    output logic [NUM_WAYS-1:0]         ways_mig_allowed_out,
    output logic [NUM_WAYS-1:0][TAG_W-1:0] ways_tag_out,
    output logic [NUM_WAYS-1:0][1:0]    ways_sector_mask_out,
    // Selected victim readout (driven by victim_way_sel)
    input  logic [WAY_W-1:0]            victim_way_sel,
    output logic                        victim_valid_out,
    output logic                        victim_dirty_out,
    output logic [TAG_W-1:0]            victim_tag_out,
    output logic [1:0]                  victim_sector_mask_out,
    // State update port (refill / writeback / invalidate / mark-dirty)
    input  logic                        upd_en,
    input  logic [SET_W-1:0]            upd_set,
    input  logic [WAY_W-1:0]            upd_way,
    input  logic                        upd_valid,
    input  logic                        upd_dirty,
    input  logic [TAG_W-1:0]            upd_tag,
    input  logic [1:0]                  upd_sector_mask,
    input  logic [2:0]                  upd_mig_part_id,
    // Optional MIG way-partition mask configuration
    input  logic                        mig_part_en,
    input  logic [7:0][NUM_WAYS-1:0]    mig_way_masks
);
    `STATIC_ASSERT((NUM_SETS >= 1) && `IS_POW2(NUM_SETS), ("VX_l2_tag_array: NUM_SETS must be pow2"))
    `STATIC_ASSERT((NUM_WAYS >= 1) && (NUM_WAYS <= 16), ("VX_l2_tag_array: NUM_WAYS must be in [1, 16]"))
    `STATIC_ASSERT((TAG_W >= 4), ("VX_l2_tag_array: TAG_W must be >= 4"))

    // -------------------------------------------------------------------------
    // Tag Entry Layout with Dual-Interleaved Even/Odd Parity Protection
    // -------------------------------------------------------------------------
    // Splitting parity into even-bit and odd-bit parity allows detecting all
    // adjacent 2-bit tag SRAM upsets in addition to single-bit upsets.
    localparam int PAYLOAD_W = 1 + 1 + 2 + 3 + TAG_W;
    localparam int ENTRY_W   = PAYLOAD_W + 2;

    typedef struct packed {
        logic               valid;
        logic               dirty;
        logic [1:0]         sector_mask;
        logic [2:0]         mig_part_id;
        logic [TAG_W-1:0]   tag;
        logic               par_even;
        logic               par_odd;
    } tag_entry_t;

    function automatic logic [1:0] calc_tag_par2(
        input logic               v,
        input logic               d,
        input logic [1:0]         sm,
        input logic [2:0]         mp,
        input logic [TAG_W-1:0]   t
    );
        logic [PAYLOAD_W-1:0] payload;
        logic                 pe;
        logic                 po;
        payload = {v, d, sm, mp, t};
        pe      = 1'b0;
        po      = 1'b0;
        for (int b = 0; b < PAYLOAD_W; ++b) begin
            if ((b & 1) == 0) begin
                pe = pe ^ payload[b];
            end else begin
                po = po ^ payload[b];
            end
        end
        return {po, pe};
    endfunction

    // -------------------------------------------------------------------------
    // Per-Way Tag SRAM Banks via VX_dp_ram (Write-First Async Read)
    // -------------------------------------------------------------------------
    logic [NUM_WAYS-1:0][ENTRY_W-1:0] way_rdata_raw;
    tag_entry_t [NUM_WAYS-1:0]        way_entries;
    logic [NUM_WAYS-1:0]              way_wr_en;
    logic [ENTRY_W-1:0]               upd_packed;

    always_comb begin
        tag_entry_t tmp_upd;
        logic [1:0] p2;
        p2                  = calc_tag_par2(upd_valid, upd_dirty, upd_sector_mask, upd_mig_part_id, upd_tag);
        tmp_upd.valid       = upd_valid;
        tmp_upd.dirty       = upd_dirty;
        tmp_upd.sector_mask = upd_sector_mask;
        tmp_upd.mig_part_id = upd_mig_part_id;
        tmp_upd.tag         = upd_tag;
        tmp_upd.par_even    = p2[0];
        tmp_upd.par_odd     = p2[1];
        upd_packed          = ENTRY_W'(tmp_upd);
    end

    for (genvar w = 0; w < NUM_WAYS; ++w) begin : g_tag_ways
        assign way_wr_en[w] = upd_en && (upd_way == WAY_W'(w));

        VX_dp_ram #(
            .DATAW       (ENTRY_W),
            .SIZE        (NUM_SETS),
            .WRENW       (1),
            .OUT_REG     (0),
            .LUTRAM      (1),
            .RDW_MODE    ("W"),
            .RESET_RAM   (1),
            .INIT_ENABLE (1),
            .INIT_VALUE  ({ENTRY_W{1'b0}})
        ) u_tag_way_ram (
            .clk   (clk),
            .reset (reset),
            .read  (lookup_en),
            .write (way_wr_en[w]),
            .wren  (1'b1),
            .waddr (upd_set),
            .wdata (upd_packed),
            .raddr (lookup_set),
            .rdata (way_rdata_raw[w])
        );

        assign way_entries[w] = tag_entry_t'(way_rdata_raw[w]);
    end

    // -------------------------------------------------------------------------
    // Parallel Associative Tag Match, Parity Check & MIG Partition Filtering
    // -------------------------------------------------------------------------
    logic [NUM_WAYS-1:0] way_hit_vec;
    logic [NUM_WAYS-1:0] way_par_err_vec;
    logic [NUM_WAYS-1:0] active_mig_mask;
    logic [NUM_WAYS-1:0] mig_mismatch_vec;

    always_comb begin
        if (mig_part_en) begin
            active_mig_mask = mig_way_masks[lookup_mig_part_id];
            if (active_mig_mask == {NUM_WAYS{1'b0}}) begin
                active_mig_mask = {NUM_WAYS{1'b1}};
            end
        end else begin
            active_mig_mask = {NUM_WAYS{1'b1}};
        end
    end

    for (genvar w = 0; w < NUM_WAYS; ++w) begin : g_tag_match
        logic [1:0] exp_par2;
        assign exp_par2 = calc_tag_par2(
            way_entries[w].valid,
            way_entries[w].dirty,
            way_entries[w].sector_mask,
            way_entries[w].mig_part_id,
            way_entries[w].tag
        );

        assign way_par_err_vec[w]      = way_entries[w].valid &&
                                         ({way_entries[w].par_odd, way_entries[w].par_even} != exp_par2);
        assign way_hit_vec[w]          = lookup_en && way_entries[w].valid && (way_entries[w].tag == lookup_tag);
        assign mig_mismatch_vec[w]     = way_hit_vec[w] && mig_part_en &&
                                         (way_entries[w].mig_part_id != lookup_mig_part_id);
        assign ways_valid_out[w]       = way_entries[w].valid;
        assign ways_dirty_out[w]       = way_entries[w].valid && way_entries[w].dirty;
        assign ways_mig_allowed_out[w] = active_mig_mask[w];
        assign ways_tag_out[w]         = way_entries[w].tag;
        assign ways_sector_mask_out[w] = way_entries[w].sector_mask;
    end

    logic [NUM_WAYS-1:0] hit_onehot_unused;
    VX_priority_encoder #(
        .N       (NUM_WAYS),
        .REVERSE (0)
    ) u_hit_way_enc (
        .data_in    (way_hit_vec),
        .onehot_out (hit_onehot_unused),
        .index_out  (lookup_hit_way),
        .valid_out  (lookup_hit)
    );
    `UNUSED_VAR (hit_onehot_unused)

    assign lookup_hit_dirty       = lookup_hit && way_entries[lookup_hit_way].dirty;
    assign lookup_hit_sector_mask = lookup_hit ? way_entries[lookup_hit_way].sector_mask : 2'b00;
    assign lookup_parity_err      = lookup_en && (|(way_par_err_vec & way_hit_vec));

    assign victim_valid_out       = way_entries[victim_way_sel].valid;
    assign victim_dirty_out       = way_entries[victim_way_sel].valid && way_entries[victim_way_sel].dirty;
    assign victim_tag_out         = way_entries[victim_way_sel].tag;
    assign victim_sector_mask_out = way_entries[victim_way_sel].sector_mask;

    // -------------------------------------------------------------------------
    // Per-Partition Tag Access & Parity Error Telemetry
    // -------------------------------------------------------------------------
    logic [7:0][31:0] mig_lookup_cnt_r;
    logic [7:0][31:0] mig_hit_cnt_r;
    logic [31:0]      tag_lookup_cnt_r;
    logic [31:0]      tag_hit_cnt_r;
    logic [31:0]      tag_par_err_cnt_r;
    logic [31:0]      tag_upd_cnt_r;
    logic [31:0]      mig_cross_hit_cnt_r;

    always_ff @(posedge clk) begin
        if (reset) begin
            mig_lookup_cnt_r    <= '0;
            mig_hit_cnt_r       <= '0;
            tag_lookup_cnt_r    <= 32'd0;
            tag_hit_cnt_r       <= 32'd0;
            tag_par_err_cnt_r   <= 32'd0;
            tag_upd_cnt_r       <= 32'd0;
            mig_cross_hit_cnt_r <= 32'd0;
        end else begin
            if (lookup_en) begin
                tag_lookup_cnt_r <= tag_lookup_cnt_r + 32'd1;
                mig_lookup_cnt_r[lookup_mig_part_id] <= mig_lookup_cnt_r[lookup_mig_part_id] + 32'd1;
                if (lookup_hit) begin
                    tag_hit_cnt_r <= tag_hit_cnt_r + 32'd1;
                    mig_hit_cnt_r[lookup_mig_part_id] <= mig_hit_cnt_r[lookup_mig_part_id] + 32'd1;
                end
                if (lookup_parity_err) begin
                    tag_par_err_cnt_r <= tag_par_err_cnt_r + 32'd1;
                end
                if (|mig_mismatch_vec) begin
                    mig_cross_hit_cnt_r <= mig_cross_hit_cnt_r + 32'd1;
                end
            end
            if (upd_en) begin
                tag_upd_cnt_r <= tag_upd_cnt_r + 32'd1;
            end
        end
    end

    `UNUSED_VAR (mig_lookup_cnt_r)
    `UNUSED_VAR (mig_hit_cnt_r)
    `UNUSED_VAR (tag_lookup_cnt_r)
    `UNUSED_VAR (tag_hit_cnt_r)
    `UNUSED_VAR (tag_par_err_cnt_r)
    `UNUSED_VAR (tag_upd_cnt_r)
    `UNUSED_VAR (mig_cross_hit_cnt_r)

    `RUNTIME_ASSERT(!lookup_en || ($countones(way_hit_vec) <= 1),
                    ("VX_l2_tag_array: duplicate tag hit in set 0x%0h", lookup_set))

endmodule
