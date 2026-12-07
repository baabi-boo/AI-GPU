// SPDX-License-Identifier: Apache-2.0
//
// Opt-in one-owner execution of a masked set of columns at one AF4S K32
// tile coordinate. The binder observes the actual publication launch and
// actual reader release, gates release with lease_release_allow, and keeps
// that publication immutable until release. None of these ports select a
// stock kernel, cover multiple K blocks, or implement a fused dot.
module VX_tcu_v2_mxfp4_masked_tile_execute #(
    parameter int JOB_TAG_BITS = 8,
    parameter int TILE_TAG_BITS = 8
) (
    input wire clk,
    input wire reset,

    input wire lease_launch_fire,
    input wire [JOB_TAG_BITS-1:0] lease_launch_tag,
    input wire lease_release_fire,
    output wire lease_release_allow,

    input wire cmd_valid,
    output wire cmd_ready,
    input wire [TILE_TAG_BITS-1:0] cmd_tile_tag,
    input wire [15:0] cmd_tile_n,
    input wire [15:0] cmd_k_block,
    input wire [7:0] cmd_col_mask,
    input wire [127:0] cmd_a_packed,
    input wire [7:0] cmd_scale_a,
    input wire [7:0][31:0] cmd_c_fp32,

    output wire rd_tile_valid,
    input wire rd_tile_ready,
    output wire [TILE_TAG_BITS-1:0] rd_tile_tag,
    output wire [15:0] rd_tile_n,
    output wire [15:0] rd_tile_k_block,

    input wire rd_rsp_valid,
    output wire rd_rsp_ready,
    input wire [JOB_TAG_BITS-1:0] rd_rsp_job_tag,
    input wire [TILE_TAG_BITS-1:0] rd_rsp_tile_tag,
    input wire [15:0] rd_rsp_tile_n,
    input wire [15:0] rd_rsp_k_block,
    input wire [2:0] rd_rsp_status,
    input wire [7:0][127:0] rd_rsp_b_tile,
    input wire [7:0][7:0] rd_rsp_scale_b,
    input wire rd_rsp_corrected,

    output wire rsp_valid,
    input wire rsp_ready,
    output wire [JOB_TAG_BITS-1:0] rsp_job_tag,
    output wire [TILE_TAG_BITS-1:0] rsp_tile_tag,
    output wire [15:0] rsp_tile_n,
    output wire [15:0] rsp_k_block,
    output wire [7:0] rsp_col_mask,
    output wire [3:0] rsp_status,
    output wire rsp_reader_corrected,
    output wire [7:0][31:0] rsp_d_fp32,
    output wire [7:0][4:0] rsp_flags,
    output logic protocol_fault
);
    // Preserve reader statuses 1--6. Local failures do not report
    // partial arithmetic, nor does an FP exception imply a read failure.
    localparam logic [3:0] OK = 4'd0, PROTOCOL = 4'd7, BAD_MASK = 4'd8;
    localparam logic [2:0] READER_RESERVED = 3'd7;

    typedef enum logic [2:0] {IDLE, WAIT_B, ISSUE_COL, WAIT_COL, HELD} state_t;
    state_t state_r;

    logic lease_context_r;
    logic [JOB_TAG_BITS-1:0] lease_tag_r, owner_job_r;
    logic [TILE_TAG_BITS-1:0] owner_tile_r;
    logic [15:0] owner_n_r, owner_k_r;
    logic [7:0] owner_mask_r, pending_mask_r;
    logic [127:0] a_packed_r;
    logic [7:0] scale_a_r;
    logic [7:0][31:0] column_cd_r;
    logic [7:0][4:0] column_flags_r;
    logic corrected_r, poisoned_r;
    logic [3:0] status_r;

    wire idle = !reset && state_r == IDLE;
    assign lease_release_allow = idle && lease_context_r;
    wire owned_release = lease_release_fire && lease_release_allow;
    wire owned_launch = lease_launch_fire && idle && !lease_context_r && !lease_release_fire;
    wire command_open = idle && lease_context_r && !lease_release_fire;
    wire mask_nonzero = cmd_col_mask != '0;
    // On the dedicated reader this ready indicates an acquired, idle
    // lease, including one that must report a publication error. A zero
    // mask uses that same admission window but is never offered to it.
    assign cmd_ready = command_open && rd_tile_ready;
    assign rd_tile_valid = command_open && cmd_valid && mask_nonzero;
    assign rd_tile_tag = cmd_tile_tag;
    assign rd_tile_n = cmd_tile_n;
    assign rd_tile_k_block = cmd_k_block;
    wire cmd_fire = cmd_valid && cmd_ready;

    wire reader_match = state_r == WAIT_B &&
        {rd_rsp_job_tag, rd_rsp_tile_tag, rd_rsp_tile_n, rd_rsp_k_block} ==
        {owner_job_r, owner_tile_r, owner_n_r, owner_k_r};
    wire forward_read = reader_match && !poisoned_r && rd_rsp_status == '0;

    wire prefetch_in_ready, prefetch_valid, prefetch_ready;
    wire prefetch_in_valid = !reset && rd_rsp_valid && forward_read;
    assign rd_rsp_ready = !reset && (!forward_read || prefetch_in_ready);
    wire reader_fire = rd_rsp_valid && rd_rsp_ready;
    wire prefetch_push = prefetch_in_valid && prefetch_in_ready;

    wire [0:0][127:0] prefetch_a, unused_a_candidates;
    wire [7:0][127:0] prefetch_b;
    wire [0:0][63:0] unused_sparse_metadata;
    wire [0:0][7:0] prefetch_scale_a;
    wire [7:0][7:0] prefetch_scale_b;
    wire [0:0][7:0][31:0] unused_prefetch_c;
    wire [7:0][31:0] unused_prefetch_bias;
    wire unused_prefetch_slot;
    wire [1:0] unused_prefetch_occupancy;
    wire [31:0] unused_prefetch_swaps, unused_prefetch_stalls;

    // This is the sole buffer for the accepted B payload. Carry the real
    // A/B operands and scales in it, but keep C in the owner bank below.
    VX_tcu_v2_tile_prefetch_ctrl #(.ARRAY_M(1), .ARRAY_N(8), .ARRAY_K(4)) u_prefetch (
        .clk, .reset,
        .tile_in_valid(prefetch_in_valid), .tile_in_ready(prefetch_in_ready), .uop_is_sparse(1'b0),
        .a_tile_in(a_packed_r), .b_tile_in(rd_rsp_b_tile), .a_cand_in('0), .meta_in('0),
        .scale_a_in(scale_a_r), .scale_b_in(rd_rsp_scale_b), .c_tile_in('0), .bias_in('0),
        .tile_out_valid(prefetch_valid), .tile_out_ready(prefetch_ready), .buf_sel_out(unused_prefetch_slot),
        .a_tile_out(prefetch_a), .b_tile_out(prefetch_b),
        .a_cand_out(unused_a_candidates), .meta_out(unused_sparse_metadata),
        .scale_a_out(prefetch_scale_a), .scale_b_out(prefetch_scale_b), .c_tile_out(unused_prefetch_c),
        .bias_out(unused_prefetch_bias), .occupancy_out(unused_prefetch_occupancy),
        .pingpong_swaps_out(unused_prefetch_swaps), .stall_cycles_out(unused_prefetch_stalls)
    );

    logic [2:0] current_col;
    always_comb begin
        current_col = '0;
        for (int i = 7; i >= 0; --i) begin
            if (pending_mask_r[i])
                current_col = 3'(i);
        end
    end
    wire [7:0] current_col_bit = 8'b1 << current_col;
    wire last_selected = pending_mask_r == current_col_bit;
    wire issue_open = !reset && state_r == ISSUE_COL;
    wire serial_tile_ready;
    wire serial_tile_valid = issue_open && prefetch_valid && pending_mask_r != '0;
    wire serial_tile_fire = serial_tile_valid && serial_tile_ready;
    // The selected column is captured by the child on issue. Only the
    // last such accepted issue transfers the read-only prefetch head.
    assign prefetch_ready = issue_open && last_selected && serial_tile_ready;
    wire prefetch_pop = prefetch_valid && prefetch_ready;

    wire serial_rsp_valid;
    wire serial_rsp_ready = !reset && state_r == WAIT_COL;
    wire serial_rsp_fire = serial_rsp_valid && serial_rsp_ready;
    wire [JOB_TAG_BITS-1:0] unused_serial_job;
    wire [TILE_TAG_BITS-1:0] unused_serial_tile;
    wire [15:0] unused_serial_n, unused_serial_k;
    wire [2:0] unused_serial_col;
    wire [31:0] serial_d_fp32;
    wire [4:0] serial_flags;

    VX_tcu_v2_mxfp4_serial_accum #(.JOB_TAG_BITS(JOB_TAG_BITS), .TILE_TAG_BITS(TILE_TAG_BITS)) u_serial (
        .clk, .reset, .tile_valid(serial_tile_valid), .tile_ready(serial_tile_ready),
        .tile_job_tag(owner_job_r), .tile_tag(owner_tile_r), .tile_n(owner_n_r), .tile_k_block(owner_k_r),
        .tile_col(current_col), .tile_a_packed(prefetch_a[0]), .tile_b_packed(prefetch_b),
        .tile_scale_a(prefetch_scale_a[0]), .tile_scale_b(prefetch_scale_b), .tile_c_fp32(column_cd_r[current_col]),
        .rsp_valid(serial_rsp_valid), .rsp_ready(serial_rsp_ready), .rsp_job_tag(unused_serial_job),
        .rsp_tile_tag(unused_serial_tile), .rsp_tile_n(unused_serial_n), .rsp_k_block(unused_serial_k),
        .rsp_col(unused_serial_col), .rsp_d_fp32(serial_d_fp32), .rsp_flags(serial_flags)
    );

    assign rsp_valid = !reset && state_r == HELD;
    wire success_valid = rsp_valid && status_r == OK;
    assign rsp_job_tag = rsp_valid ? owner_job_r : '0;
    assign rsp_tile_tag = rsp_valid ? owner_tile_r : '0;
    assign rsp_tile_n = rsp_valid ? owner_n_r : '0;
    assign rsp_k_block = rsp_valid ? owner_k_r : '0;
    assign rsp_col_mask = rsp_valid ? owner_mask_r : '0;
    assign rsp_status = rsp_valid ? status_r : OK;
    assign rsp_reader_corrected = success_valid && corrected_r;
    for (genvar col = 0; col < 8; ++col) begin : g_result
        assign rsp_d_fp32[col] = success_valid && owner_mask_r[col] ? column_cd_r[col] : '0;
        assign rsp_flags[col] = success_valid && owner_mask_r[col] ? column_flags_r[col] : '0;
    end

`ifndef SYNTHESIS
    initial begin
        if (JOB_TAG_BITS < 1 || TILE_TAG_BITS < 1)
            $fatal(1, "VX_tcu_v2_mxfp4_masked_tile_execute: unsupported tag width");
    end
`endif

    always_ff @(posedge clk) begin
        if (reset) begin
            state_r <= IDLE;
            lease_context_r <= 1'b0;
            lease_tag_r <= '0;
            owner_job_r <= '0;
            owner_tile_r <= '0;
            owner_n_r <= '0;
            owner_k_r <= '0;
            owner_mask_r <= '0;
            pending_mask_r <= '0;
            a_packed_r <= '0;
            scale_a_r <= '0;
            column_cd_r <= '0;
            column_flags_r <= '0;
            corrected_r <= 1'b0;
            poisoned_r <= 1'b0;
            status_r <= OK;
            protocol_fault <= 1'b0;
        end else begin
            if (owned_release) begin
                lease_context_r <= 1'b0;
                lease_tag_r <= '0;
            end else if (owned_launch) begin
                lease_context_r <= 1'b1;
                lease_tag_r <= lease_launch_tag;
            end

            if ((lease_launch_fire && !owned_launch) || (lease_release_fire && !owned_release) ||
                (reader_fire && (!reader_match || rd_rsp_status == READER_RESERVED)))
                protocol_fault <= 1'b1;

            case (state_r)
                IDLE: if (cmd_fire) begin
                    owner_job_r <= lease_tag_r;
                    owner_tile_r <= cmd_tile_tag;
                    owner_n_r <= cmd_tile_n;
                    owner_k_r <= cmd_k_block;
                    owner_mask_r <= cmd_col_mask;
                    pending_mask_r <= cmd_col_mask;
                    a_packed_r <= cmd_a_packed;
                    scale_a_r <= cmd_scale_a;
                    column_cd_r <= cmd_c_fp32;
                    column_flags_r <= '0;
                    corrected_r <= 1'b0;
                    poisoned_r <= mask_nonzero && reader_fire;
                    status_r <= mask_nonzero ? OK : BAD_MASK;
                    state_r <= mask_nonzero ? WAIT_B : HELD;
                end
                WAIT_B: if (reader_fire) begin
                    if (!reader_match) begin
                        // Diagnose but do not retire an unowned echo. A
                        // dedicated registered reader still owes a match.
                        poisoned_r <= 1'b1;
                    end else if (!forward_read) begin
                        status_r <= (poisoned_r || rd_rsp_status == READER_RESERVED) ?
                                    PROTOCOL : {1'b0, rd_rsp_status};
                        pending_mask_r <= '0;
                        state_r <= HELD;
                    end else if (prefetch_push) begin
                        corrected_r <= rd_rsp_corrected;
                        state_r <= ISSUE_COL;
                    end
                end
                ISSUE_COL: if (serial_tile_fire)
                    state_r <= WAIT_COL;
                WAIT_COL: if (serial_rsp_fire) begin
                    // This column will never be issued again. Reuse its
                    // owned seed storage for its one rounded K32 result.
                    column_cd_r[current_col] <= serial_d_fp32;
                    column_flags_r[current_col] <= serial_flags;
                    pending_mask_r <= pending_mask_r & ~current_col_bit;
                    state_r <= last_selected ? HELD : ISSUE_COL;
                end
                HELD: if (rsp_ready)
                    state_r <= IDLE;
                default: state_r <= IDLE;
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        (cmd_fire && mask_nonzero) == (rd_tile_valid && rd_tile_ready));
    assert property (@(posedge clk) disable iff (reset)
        cmd_fire && !mask_nonzero |=> rsp_valid && rsp_status == BAD_MASK);
    assert property (@(posedge clk) disable iff (reset)
        (lease_release_fire || state_r != IDLE) |-> !cmd_fire && !rd_tile_valid);
    assert property (@(posedge clk) disable iff (reset)
        cmd_fire && mask_nonzero && reader_fire |=> state_r == WAIT_B && poisoned_r && !rsp_valid);
    assert property (@(posedge clk) disable iff (reset)
        state_r == WAIT_B && reader_fire && !reader_match |=> state_r == WAIT_B && poisoned_r);
    assert property (@(posedge clk) disable iff (reset)
        prefetch_push == (reader_fire && forward_read));
    assert property (@(posedge clk) disable iff (reset)
        prefetch_pop == (serial_tile_fire && last_selected));
    assert property (@(posedge clk) disable iff (reset)
        unused_prefetch_occupancy <= 2'd1);
    assert property (@(posedge clk) disable iff (reset)
        serial_rsp_valid |-> state_r == WAIT_COL && pending_mask_r[current_col] &&
            {unused_serial_job, unused_serial_tile, unused_serial_n, unused_serial_k, unused_serial_col} ==
            {owner_job_r, owner_tile_r, owner_n_r, owner_k_r, current_col});
    assert property (@(posedge clk) disable iff (reset)
        $rose(rsp_valid) && rsp_status == OK |-> $past(serial_rsp_fire && last_selected));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && rsp_status == OK |-> pending_mask_r == '0 && unused_prefetch_occupancy == '0);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && rsp_status != OK |-> rsp_d_fp32 == '0 && rsp_flags == '0 && !rsp_reader_corrected);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid &&
            $stable({rsp_job_tag, rsp_tile_tag, rsp_tile_n, rsp_k_block, rsp_col_mask,
                     rsp_status, rsp_reader_corrected, rsp_d_fp32, rsp_flags}));
    assert property (@(posedge clk) disable iff (reset)
        protocol_fault |=> protocol_fault);
`else
    wire unused_prefetch_pop = prefetch_pop;
`endif
endmodule
