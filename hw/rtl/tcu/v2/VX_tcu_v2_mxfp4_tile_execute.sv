// SPDX-License-Identifier: Apache-2.0
//
// A one-owner, opt-in path from an AF4S B-tile reader to serial MXFP4 K32
// arithmetic. The binder must drive lease launch from the common actual
// publisher/reader launch edge, and gate release to the actual reader with
// lease_release_allow. Supply the actual reader release edge back here.
// The reader and publisher still own the lease and its immutable storage.
// A command is owned only at the common tile-request edge: closing a lease
// can suppress an unaccepted offer, never an accepted command.
// No default TCU binding or fused K32 arithmetic is implied.
module VX_tcu_v2_mxfp4_tile_execute #(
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
    input wire [2:0] cmd_col,
    input wire [127:0] cmd_a_packed,
    input wire [7:0] cmd_scale_a,
    input wire [31:0] cmd_c_fp32,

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
    output wire [2:0] rsp_col,
    output wire [2:0] rsp_status,
    output wire rsp_reader_corrected,
    output wire [31:0] rsp_d_fp32,
    output wire [4:0] rsp_flags,

    // Only bridge-level observation faults. Reader status 1--6 passes
    // through unchanged; status 7 is reserved for local protocol failure.
    output logic protocol_fault
);
    localparam logic [2:0] READ_OK = 3'd0, BRIDGE_PROTOCOL = 3'd7;
    typedef enum logic [1:0] {IDLE, WAIT_B, RUN_TILE, HELD_ERROR} state_t;
    state_t state_r;

    logic lease_context_r;
    logic [JOB_TAG_BITS-1:0] lease_tag_r;
    logic [JOB_TAG_BITS-1:0] owner_job_r;
    logic [TILE_TAG_BITS-1:0] owner_tile_r;
    logic [15:0] owner_n_r, owner_k_r;
    logic [2:0] owner_col_r;
    logic [127:0] a_packed_r;
    logic [7:0] scale_a_r;
    logic [31:0] c_fp32_r;
    logic poisoned_r, corrected_r;
    logic [2:0] error_status_r;

    wire idle = !reset && state_r == IDLE;
    assign lease_release_allow = idle && lease_context_r;
    wire owned_release = lease_release_fire && lease_release_allow;
    wire owned_launch = lease_launch_fire && idle && !lease_context_r && !lease_release_fire;
    wire command_open = idle && lease_context_r && !lease_release_fire;
    assign cmd_ready = command_open && rd_tile_ready;
    assign rd_tile_valid = command_open && cmd_valid;
    assign rd_tile_tag = cmd_tile_tag;
    assign rd_tile_n = cmd_tile_n;
    assign rd_tile_k_block = cmd_k_block;
    wire cmd_fire = cmd_valid && cmd_ready;

    wire prefetch_in_valid, prefetch_in_ready, prefetch_valid, prefetch_ready;
    wire [0:0][127:0] prefetch_a, unused_a_candidates;
    wire [7:0][127:0] prefetch_b;
    wire [0:0][63:0] unused_sparse_metadata;
    wire [0:0][7:0] prefetch_scale_a;
    wire [7:0][7:0] prefetch_scale_b;
    logic [0:0][7:0][31:0] prefetch_c_in;
    wire [0:0][7:0][31:0] prefetch_c;
    wire [7:0][31:0] unused_bias;
    wire unused_prefetch_slot;
    wire [1:0] unused_prefetch_occupancy;
    wire [31:0] unused_prefetch_swaps, unused_prefetch_stalls;

    wire reader_match = state_r == WAIT_B &&
        {rd_rsp_job_tag, rd_rsp_tile_tag, rd_rsp_tile_n, rd_rsp_k_block} ==
        {owner_job_r, owner_tile_r, owner_n_r, owner_k_r};
    wire forward_read = reader_match && !poisoned_r && rd_rsp_status == READ_OK;
    assign prefetch_in_valid = !reset && rd_rsp_valid && forward_read;
    // A matching clean reply and the only B-buffer push share one transfer.
    // Faulty or unrelated replies do not see prefetch backpressure.
    assign rd_rsp_ready = !reset && (!forward_read || prefetch_in_ready);
    wire reader_fire = rd_rsp_valid && rd_rsp_ready;
    wire prefetch_push = prefetch_in_valid && prefetch_in_ready;

    always_comb begin
        prefetch_c_in = '0;
        prefetch_c_in[0][owner_col_r] = c_fp32_r;
    end

    VX_tcu_v2_tile_prefetch_ctrl #(.ARRAY_M(1), .ARRAY_N(8), .ARRAY_K(4)) u_prefetch (
        .clk, .reset,
        .tile_in_valid(prefetch_in_valid), .tile_in_ready(prefetch_in_ready), .uop_is_sparse(1'b0),
        .a_tile_in(a_packed_r), .b_tile_in(rd_rsp_b_tile), .a_cand_in('0), .meta_in('0),
        .scale_a_in(scale_a_r), .scale_b_in(rd_rsp_scale_b), .c_tile_in(prefetch_c_in), .bias_in('0),
        .tile_out_valid(prefetch_valid), .tile_out_ready(prefetch_ready), .buf_sel_out(unused_prefetch_slot),
        .a_tile_out(prefetch_a), .b_tile_out(prefetch_b),
        .a_cand_out(unused_a_candidates), .meta_out(unused_sparse_metadata),
        .scale_a_out(prefetch_scale_a), .scale_b_out(prefetch_scale_b), .c_tile_out(prefetch_c),
        .bias_out(unused_bias), .occupancy_out(unused_prefetch_occupancy),
        .pingpong_swaps_out(unused_prefetch_swaps), .stall_cycles_out(unused_prefetch_stalls)
    );

    wire running = !reset && state_r == RUN_TILE;
    wire serial_tile_valid = running && prefetch_valid;
    wire serial_tile_ready;
    assign prefetch_ready = running && serial_tile_ready;
    wire prefetch_pop = prefetch_valid && prefetch_ready;

    wire serial_rsp_valid;
    wire [JOB_TAG_BITS-1:0] unused_serial_job;
    wire [TILE_TAG_BITS-1:0] unused_serial_tile;
    wire [15:0] unused_serial_n, unused_serial_k;
    wire [2:0] unused_serial_col;
    wire [31:0] serial_d_fp32;
    wire [4:0] serial_flags;
    wire serial_rsp_ready = running && rsp_ready;
    wire serial_return = serial_rsp_valid && serial_rsp_ready;

    VX_tcu_v2_mxfp4_serial_accum #(.JOB_TAG_BITS(JOB_TAG_BITS), .TILE_TAG_BITS(TILE_TAG_BITS)) u_serial (
        .clk, .reset, .tile_valid(serial_tile_valid), .tile_ready(serial_tile_ready),
        .tile_job_tag(owner_job_r), .tile_tag(owner_tile_r), .tile_n(owner_n_r), .tile_k_block(owner_k_r),
        .tile_col(owner_col_r), .tile_a_packed(prefetch_a[0]), .tile_b_packed(prefetch_b),
        .tile_scale_a(prefetch_scale_a[0]), .tile_scale_b(prefetch_scale_b),
        .tile_c_fp32(prefetch_c[0][owner_col_r]),
        .rsp_valid(serial_rsp_valid), .rsp_ready(serial_rsp_ready), .rsp_job_tag(unused_serial_job),
        .rsp_tile_tag(unused_serial_tile), .rsp_tile_n(unused_serial_n), .rsp_k_block(unused_serial_k),
        .rsp_col(unused_serial_col), .rsp_d_fp32(serial_d_fp32), .rsp_flags(serial_flags)
    );

    wire success_valid = running && serial_rsp_valid;
    wire error_valid = !reset && state_r == HELD_ERROR;
    assign rsp_valid = success_valid || error_valid;
    assign rsp_job_tag = rsp_valid ? owner_job_r : '0;
    assign rsp_tile_tag = rsp_valid ? owner_tile_r : '0;
    assign rsp_tile_n = rsp_valid ? owner_n_r : '0;
    assign rsp_k_block = rsp_valid ? owner_k_r : '0;
    assign rsp_col = rsp_valid ? owner_col_r : '0;
    assign rsp_status = error_valid ? error_status_r : READ_OK;
    // FP flags (including NaN cases) do not determine transport status.
    assign rsp_reader_corrected = success_valid && corrected_r;
    assign rsp_d_fp32 = success_valid ? serial_d_fp32 : '0;
    assign rsp_flags = success_valid ? serial_flags : '0;

`ifndef SYNTHESIS
    initial begin
        if (JOB_TAG_BITS < 1 || TILE_TAG_BITS < 1)
            $fatal(1, "VX_tcu_v2_mxfp4_tile_execute: unsupported tag width");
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
            owner_col_r <= '0;
            a_packed_r <= '0;
            scale_a_r <= '0;
            c_fp32_r <= '0;
            poisoned_r <= 1'b0;
            corrected_r <= 1'b0;
            error_status_r <= READ_OK;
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
                (reader_fire && (!reader_match || rd_rsp_status == BRIDGE_PROTOCOL)))
                protocol_fault <= 1'b1;

            case (state_r)
                IDLE: if (cmd_fire) begin
                    owner_job_r <= lease_tag_r;
                    owner_tile_r <= cmd_tile_tag;
                    owner_n_r <= cmd_tile_n;
                    owner_k_r <= cmd_k_block;
                    owner_col_r <= cmd_col;
                    a_packed_r <= cmd_a_packed;
                    scale_a_r <= cmd_scale_a;
                    c_fp32_r <= cmd_c_fp32;
                    // A registered reader cannot complete on this admission
                    // edge. Wait for the actual owner's matching response.
                    poisoned_r <= reader_fire;
                    corrected_r <= 1'b0;
                    error_status_r <= READ_OK;
                    state_r <= WAIT_B;
                end
                WAIT_B: if (reader_fire) begin
                    if (!reader_match) begin
                        // A foreign/early response cannot pay the debt. Wait
                        // for the real match or coordinated upstream reset.
                        poisoned_r <= 1'b1;
                    end else if (!forward_read) begin
                        error_status_r <= poisoned_r ? BRIDGE_PROTOCOL : rd_rsp_status;
                        state_r <= HELD_ERROR;
                    end else begin
                        corrected_r <= rd_rsp_corrected;
                        state_r <= RUN_TILE;
                    end
                end
                RUN_TILE: if (serial_return)
                    state_r <= IDLE;
                HELD_ERROR: if (rsp_ready)
                    state_r <= IDLE;
                default: state_r <= IDLE;
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        cmd_fire == (rd_tile_valid && rd_tile_ready));
    assert property (@(posedge clk) disable iff (reset)
        cmd_fire && reader_fire |=> state_r == WAIT_B && poisoned_r && protocol_fault && !rsp_valid);
    assert property (@(posedge clk) disable iff (reset)
        (lease_release_fire || rsp_valid) |-> !cmd_fire && !rd_tile_valid && !cmd_ready);
    assert property (@(posedge clk) disable iff (reset)
        prefetch_push == (reader_fire && forward_read));
    assert property (@(posedge clk) disable iff (reset)
        prefetch_pop == (serial_tile_valid && serial_tile_ready));
    assert property (@(posedge clk) disable iff (reset)
        state_r == WAIT_B && reader_fire && !reader_match |=> state_r == WAIT_B && poisoned_r);
    assert property (@(posedge clk) disable iff (reset)
        reader_fire && reader_match && !forward_read |=> error_valid);
    assert property (@(posedge clk) disable iff (reset)
        unused_prefetch_occupancy <= 2'd1);
    assert property (@(posedge clk) disable iff (reset)
        serial_rsp_valid |-> running &&
            {unused_serial_job, unused_serial_tile, unused_serial_n, unused_serial_k, unused_serial_col} ==
            {owner_job_r, owner_tile_r, owner_n_r, owner_k_r, owner_col_r});
    assert property (@(posedge clk) disable iff (reset)
        error_valid |-> rsp_status != READ_OK && !rsp_reader_corrected && rsp_d_fp32 == '0 && rsp_flags == '0);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid &&
            $stable({rsp_job_tag, rsp_tile_tag, rsp_tile_n, rsp_k_block, rsp_col, rsp_status,
                     rsp_reader_corrected, rsp_d_fp32, rsp_flags}));
    assert property (@(posedge clk) disable iff (reset)
        protocol_fault |=> protocol_fault);
`else
    wire [1:0] unused_prefetch_edges = {prefetch_push, prefetch_pop};
`endif
endmodule
