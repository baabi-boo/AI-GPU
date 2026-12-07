// SPDX-License-Identifier: Apache-2.0
//
// One opt-in masked vector reduction under a single real AF4S B lease
// and its separately provisioned immutable A interval. Bind the actual
// common publication launch/release and true B lease usability to this
// wrapper. The private A source and prefetch/serial tile executor own
// all memory reads and individual tile payloads; this wrapper only
// advances on whole, accepted K32 vectors. It does not fuse arithmetic,
// schedule stock kernels, or change the memory or lease implementation.
module VX_tcu_v2_mxfp4_guarded_mask_k_reduce #(
    parameter int JOB_TAG_BITS = 8,
    parameter int REDUCE_TAG_BITS = 8,
    parameter int NATIVE_ADDR_BITS = 25,
    parameter int A_CLIENT_TAG_BITS = 7,
    localparam int BYTE_ADDR_BITS = NATIVE_ADDR_BITS + 6
) (
    input wire clk,
    input wire reset,

    output wire lease_launch_ready,
    input wire lease_launch_fire,
    input wire [JOB_TAG_BITS-1:0] lease_launch_tag,
    input wire [15:0] lease_launch_n_columns,
    input wire [15:0] lease_launch_logical_k,
    input wire [BYTE_ADDR_BITS-1:0] lease_launch_a_base,
    input wire lease_b_usable,
    output wire lease_release_allow,
    input wire lease_release_fire,

    input wire reduce_valid,
    output wire reduce_ready,
    input wire [REDUCE_TAG_BITS-1:0] reduce_tag,
    input wire [15:0] reduce_tile_n,
    input wire [7:0] reduce_col_mask,
    input wire [15:0] reduce_first_k_block,
    input wire [15:0] reduce_k_block_count,
    input wire [7:0][31:0] reduce_c_fp32,

    // Dedicated, actual B tile reader endpoint.
    output wire rd_tile_valid,
    input wire rd_tile_ready,
    output wire [REDUCE_TAG_BITS-1:0] rd_tile_tag,
    output wire [15:0] rd_tile_n,
    output wire [15:0] rd_tile_k_block,
    input wire rd_rsp_valid,
    output wire rd_rsp_ready,
    input wire [JOB_TAG_BITS-1:0] rd_rsp_job_tag,
    input wire [REDUCE_TAG_BITS-1:0] rd_rsp_tile_tag,
    input wire [15:0] rd_rsp_tile_n,
    input wire [15:0] rd_rsp_k_block,
    input wire [2:0] rd_rsp_status,
    input wire [7:0][127:0] rd_rsp_b_tile,
    input wire [7:0][7:0] rd_rsp_scale_b,
    input wire rd_rsp_corrected,

    // Separate real guarded read client for A.
    output wire a_guard_req_valid,
    input wire a_guard_req_ready,
    output wire [1:0] a_guard_req_op,
    output wire [NATIVE_ADDR_BITS-1:0] a_guard_req_beat,
    output wire [A_CLIENT_TAG_BITS-1:0] a_guard_req_tag,
    output wire [511:0] a_guard_req_data,
    output wire [63:0] a_guard_req_strobe,
    input wire a_guard_rsp_valid,
    output wire a_guard_rsp_ready,
    input wire [1:0] a_guard_rsp_op,
    input wire [A_CLIENT_TAG_BITS-1:0] a_guard_rsp_tag,
    input wire [511:0] a_guard_rsp_data,
    input wire a_guard_rsp_corrected,
    input wire a_guard_rsp_error,

    output wire rsp_valid,
    input wire rsp_ready,
    output wire [JOB_TAG_BITS-1:0] rsp_job_tag,
    output wire [REDUCE_TAG_BITS-1:0] rsp_reduce_tag,
    output wire [15:0] rsp_tile_n,
    output wire [7:0] rsp_col_mask,
    output wire [15:0] rsp_first_k_block,
    output wire [15:0] rsp_k_block_count,
    output wire [15:0] rsp_failed_k_block,
    output wire [15:0] rsp_completed_count,
    output wire [3:0] rsp_status,
    output wire [2:0] rsp_a_status,
    output wire rsp_a_corrected,
    output wire rsp_b_corrected,
    output wire [7:0][31:0] rsp_d_fp32,
    output wire [7:0][4:0] rsp_flags,
    output wire protocol_fault
);
    // Masked tile failures 1--7 retain their original meaning. A
    // private-child protocol failure is distinct from any raw A status.
    localparam logic [3:0] OK = 4'd0, BAD_RANGE = 4'd8, A_ERROR = 4'd9,
                           PROTOCOL = 4'd10, BAD_MASK = 4'd11;
    localparam logic [2:0] A_RESERVED = 3'd7;
    typedef enum logic [2:0] {IDLE, A_REQUEST, A_REPLY, MASKED_REPLY, HELD} state_t;
    state_t state_r;

    logic lease_context_r, lease_geometry_r;
    logic [JOB_TAG_BITS-1:0] lease_job_r;
    logic [12:0] lease_tiles_r;
    logic [10:0] lease_blocks_r;

    logic [JOB_TAG_BITS-1:0] owner_job_r;
    logic [REDUCE_TAG_BITS-1:0] owner_tag_r;
    logic [15:0] owner_n_r;
    logic [7:0] owner_mask_r;
    logic [15:0] first_k_r, requested_count_r, current_k_r, end_k_r;
    logic [15:0] failed_k_r, completed_count_r;
    logic [7:0][31:0] vector_cd_r;
    logic [7:0][4:0] vector_flags_r;
    logic a_step_corrected_r, a_corrected_r, b_corrected_r;
    logic [3:0] status_r;
    logic [2:0] a_status_r;
    logic local_fault_r;

    wire idle = !reset && state_r == IDLE;
    wire a_lease_launch_ready, a_lease_release_allow, masked_lease_release_allow;
    assign lease_launch_ready = idle && !lease_context_r && a_lease_launch_ready && !lease_release_fire;
    assign lease_release_allow = idle && lease_context_r && a_lease_release_allow && masked_lease_release_allow;
    wire owned_launch = lease_launch_fire && lease_launch_ready;
    wire owned_release = lease_release_fire && lease_release_allow;
    assign reduce_ready = lease_release_allow && lease_b_usable && !lease_launch_fire && !lease_release_fire;
    wire reduce_fire = reduce_valid && reduce_ready;

    // Derive N-tile and K-block bounds from the actual publication launch.
    // The B reader still validates the full footprint.
    wire launch_geometry_ok = lease_launch_n_columns[2:0] == '0 &&
                              lease_launch_logical_k[4:0] == '0 &&
                              lease_launch_n_columns[15:3] != '0 &&
                              lease_launch_logical_k[15:5] != '0;
    wire [16:0] requested_end = {1'b0, reduce_first_k_block} + {1'b0, reduce_k_block_count};
    wire range_ok = lease_geometry_r && reduce_tile_n < 16'(lease_tiles_r) &&
                    reduce_k_block_count != '0 && requested_end <= 17'(lease_blocks_r);
    wire mask_ok = reduce_col_mask != '0;
    wire [15:0] next_k = current_k_r + 16'd1;
    wire last_k = next_k == end_k_r;

    wire a_req_valid = !reset && state_r == A_REQUEST;
    wire a_req_ready;
    wire [JOB_TAG_BITS-1:0] a_req_job_tag = owner_job_r;
    wire [REDUCE_TAG_BITS-1:0] a_req_reduce_tag = owner_tag_r;
    wire [15:0] a_req_k_block = current_k_r;
    wire a_req_fire = a_req_valid && a_req_ready;

    wire a_rsp_valid, a_rsp_ready;
    wire [JOB_TAG_BITS-1:0] a_rsp_job_tag;
    wire [REDUCE_TAG_BITS-1:0] a_rsp_reduce_tag;
    wire [15:0] a_rsp_k_block;
    wire [127:0] a_rsp_packed;
    wire [7:0] a_rsp_scale;
    wire a_rsp_error, a_rsp_corrected, a_protocol_fault;
    wire [2:0] a_rsp_status;
    wire a_rsp_fire = a_rsp_valid && a_rsp_ready;
    wire a_match = {a_rsp_job_tag, a_rsp_reduce_tag, a_rsp_k_block} ==
                   {owner_job_r, owner_tag_r, current_k_r};
    wire a_malformed = !a_match || a_rsp_status == A_RESERVED || (a_rsp_error != (a_rsp_status != '0));
    wire a_clean = !a_malformed && !a_rsp_error;
    wire a_reply_open = !reset && state_r == A_REPLY;

    wire masked_cmd_valid = a_reply_open && a_rsp_valid && a_clean;
    wire masked_cmd_ready;
    wire [REDUCE_TAG_BITS-1:0] masked_cmd_tile_tag = owner_tag_r;
    wire [15:0] masked_cmd_tile_n = owner_n_r;
    wire [15:0] masked_cmd_k_block = current_k_r;
    wire [7:0] masked_cmd_col_mask = owner_mask_r;
    wire [127:0] masked_cmd_a_packed = a_rsp_packed;
    wire [7:0] masked_cmd_scale_a = a_rsp_scale;
    wire [7:0][31:0] masked_cmd_c_fp32 = vector_cd_r;
    wire masked_cmd_fire = masked_cmd_valid && masked_cmd_ready;

    // A real clean A reply transfers with the actual masked request.
    // Taking a genuine A error must not issue a B request.
    assign a_rsp_ready = a_reply_open && (!a_clean || masked_cmd_ready);

    wire masked_rsp_valid;
    wire masked_rsp_ready = !reset && state_r == MASKED_REPLY;
    wire [JOB_TAG_BITS-1:0] masked_rsp_job_tag;
    wire [REDUCE_TAG_BITS-1:0] masked_rsp_tile_tag;
    wire [15:0] masked_rsp_tile_n, masked_rsp_k_block;
    wire [7:0] masked_rsp_col_mask;
    wire [3:0] masked_rsp_status;
    wire masked_rsp_reader_corrected, masked_protocol_fault;
    wire [7:0][31:0] masked_rsp_d_fp32;
    wire [7:0][4:0] masked_rsp_flags;
    wire masked_rsp_fire = masked_rsp_valid && masked_rsp_ready;
    wire masked_match = {masked_rsp_job_tag, masked_rsp_tile_tag, masked_rsp_tile_n,
                         masked_rsp_k_block, masked_rsp_col_mask} ==
                        {owner_job_r, owner_tag_r, owner_n_r, current_k_r, owner_mask_r};
    // A zero-mask child result cannot belong to a valid admitted run.
    wire masked_malformed = !masked_match || masked_rsp_status > 4'd7;

    VX_tcu_v2_mxfp4_guarded_a_source #(
        .JOB_TAG_BITS(JOB_TAG_BITS), .REDUCE_TAG_BITS(REDUCE_TAG_BITS),
        .NATIVE_ADDR_BITS(NATIVE_ADDR_BITS), .CLIENT_TAG_BITS(A_CLIENT_TAG_BITS)
    ) u_a_source (
        .clk, .reset,
        .lease_launch_ready(a_lease_launch_ready), .lease_launch_fire(owned_launch), .lease_launch_tag,
        .lease_launch_logical_k, .lease_launch_a_base, .lease_b_usable,
        .lease_release_fire(owned_release), .lease_release_allow(a_lease_release_allow),
        .a_req_valid, .a_req_ready, .a_req_job_tag, .a_req_reduce_tag, .a_req_k_block,
        .a_rsp_valid, .a_rsp_ready, .a_rsp_job_tag, .a_rsp_reduce_tag, .a_rsp_k_block,
        .a_rsp_packed, .a_rsp_scale, .a_rsp_error, .a_rsp_status, .a_rsp_corrected,
        .guard_req_valid(a_guard_req_valid), .guard_req_ready(a_guard_req_ready),
        .guard_req_op(a_guard_req_op), .guard_req_beat(a_guard_req_beat), .guard_req_tag(a_guard_req_tag),
        .guard_req_data(a_guard_req_data), .guard_req_strobe(a_guard_req_strobe),
        .guard_rsp_valid(a_guard_rsp_valid), .guard_rsp_ready(a_guard_rsp_ready),
        .guard_rsp_op(a_guard_rsp_op), .guard_rsp_tag(a_guard_rsp_tag), .guard_rsp_data(a_guard_rsp_data),
        .guard_rsp_corrected(a_guard_rsp_corrected), .guard_rsp_error(a_guard_rsp_error),
        .protocol_fault(a_protocol_fault)
    );

    VX_tcu_v2_mxfp4_masked_tile_execute #(.JOB_TAG_BITS(JOB_TAG_BITS), .TILE_TAG_BITS(REDUCE_TAG_BITS)) u_masked (
        .clk, .reset,
        .lease_launch_fire(owned_launch), .lease_launch_tag, .lease_release_fire(owned_release),
        .lease_release_allow(masked_lease_release_allow),
        .cmd_valid(masked_cmd_valid), .cmd_ready(masked_cmd_ready), .cmd_tile_tag(masked_cmd_tile_tag),
        .cmd_tile_n(masked_cmd_tile_n), .cmd_k_block(masked_cmd_k_block), .cmd_col_mask(masked_cmd_col_mask),
        .cmd_a_packed(masked_cmd_a_packed), .cmd_scale_a(masked_cmd_scale_a), .cmd_c_fp32(masked_cmd_c_fp32),
        .rd_tile_valid, .rd_tile_ready, .rd_tile_tag, .rd_tile_n, .rd_tile_k_block,
        .rd_rsp_valid, .rd_rsp_ready, .rd_rsp_job_tag, .rd_rsp_tile_tag, .rd_rsp_tile_n, .rd_rsp_k_block,
        .rd_rsp_status, .rd_rsp_b_tile, .rd_rsp_scale_b, .rd_rsp_corrected,
        .rsp_valid(masked_rsp_valid), .rsp_ready(masked_rsp_ready), .rsp_job_tag(masked_rsp_job_tag),
        .rsp_tile_tag(masked_rsp_tile_tag), .rsp_tile_n(masked_rsp_tile_n), .rsp_k_block(masked_rsp_k_block),
        .rsp_col_mask(masked_rsp_col_mask), .rsp_status(masked_rsp_status),
        .rsp_reader_corrected(masked_rsp_reader_corrected),
        .rsp_d_fp32(masked_rsp_d_fp32), .rsp_flags(masked_rsp_flags), .protocol_fault(masked_protocol_fault)
    );

    assign protocol_fault = local_fault_r || a_protocol_fault || masked_protocol_fault;
    assign rsp_valid = !reset && state_r == HELD;
    wire success_valid = rsp_valid && status_r == OK;
    assign rsp_job_tag = rsp_valid ? owner_job_r : '0;
    assign rsp_reduce_tag = rsp_valid ? owner_tag_r : '0;
    assign rsp_tile_n = rsp_valid ? owner_n_r : '0;
    assign rsp_col_mask = rsp_valid ? owner_mask_r : '0;
    assign rsp_first_k_block = rsp_valid ? first_k_r : '0;
    assign rsp_k_block_count = rsp_valid ? requested_count_r : '0;
    assign rsp_failed_k_block = rsp_valid ? failed_k_r : '0;
    assign rsp_completed_count = rsp_valid ? completed_count_r : '0;
    assign rsp_status = rsp_valid ? status_r : OK;
    assign rsp_a_status = (rsp_valid && status_r == A_ERROR) ? a_status_r : '0;
    assign rsp_a_corrected = success_valid && a_corrected_r;
    assign rsp_b_corrected = success_valid && b_corrected_r;
    for (genvar col = 0; col < 8; ++col) begin : g_result
        assign rsp_d_fp32[col] = success_valid && owner_mask_r[col] ? vector_cd_r[col] : '0;
        assign rsp_flags[col] = success_valid && owner_mask_r[col] ? vector_flags_r[col] : '0;
    end

`ifndef SYNTHESIS
    initial begin
        if (JOB_TAG_BITS < 1 || REDUCE_TAG_BITS < 1 || NATIVE_ADDR_BITS < 1 || A_CLIENT_TAG_BITS < 1)
            $fatal(1, "VX_tcu_v2_mxfp4_guarded_mask_k_reduce: unsupported address or tag width");
    end
`endif

    always_ff @(posedge clk) begin
        if (reset) begin
            state_r <= IDLE;
            lease_context_r <= 1'b0;
            lease_geometry_r <= 1'b0;
            lease_job_r <= '0;
            lease_tiles_r <= '0;
            lease_blocks_r <= '0;
            owner_job_r <= '0;
            owner_tag_r <= '0;
            owner_n_r <= '0;
            owner_mask_r <= '0;
            first_k_r <= '0;
            requested_count_r <= '0;
            current_k_r <= '0;
            end_k_r <= '0;
            failed_k_r <= '0;
            completed_count_r <= '0;
            vector_cd_r <= '0;
            vector_flags_r <= '0;
            a_step_corrected_r <= 1'b0;
            a_corrected_r <= 1'b0;
            b_corrected_r <= 1'b0;
            status_r <= OK;
            a_status_r <= '0;
            local_fault_r <= 1'b0;
        end else begin
            if (owned_release) begin
                lease_context_r <= 1'b0;
                lease_geometry_r <= 1'b0;
                lease_job_r <= '0;
                lease_tiles_r <= '0;
                lease_blocks_r <= '0;
            end else if (owned_launch) begin
                lease_context_r <= 1'b1;
                lease_geometry_r <= launch_geometry_ok;
                lease_job_r <= lease_launch_tag;
                lease_tiles_r <= lease_launch_n_columns[15:3];
                lease_blocks_r <= lease_launch_logical_k[15:5];
            end

            if ((lease_launch_fire && !owned_launch) || (lease_release_fire && !owned_release) ||
                (a_rsp_fire && a_malformed) || (masked_rsp_fire && masked_malformed))
                local_fault_r <= 1'b1;

            case (state_r)
                IDLE: if (reduce_fire) begin
                    owner_job_r <= lease_job_r;
                    owner_tag_r <= reduce_tag;
                    owner_n_r <= reduce_tile_n;
                    owner_mask_r <= reduce_col_mask;
                    first_k_r <= reduce_first_k_block;
                    requested_count_r <= reduce_k_block_count;
                    current_k_r <= reduce_first_k_block;
                    end_k_r <= (range_ok && mask_ok) ? requested_end[15:0] : '0;
                    failed_k_r <= (range_ok && mask_ok) ? '0 : reduce_first_k_block;
                    completed_count_r <= '0;
                    vector_cd_r <= reduce_c_fp32;
                    vector_flags_r <= '0;
                    a_step_corrected_r <= 1'b0;
                    a_corrected_r <= 1'b0;
                    b_corrected_r <= 1'b0;
                    status_r <= !mask_ok ? BAD_MASK : (!range_ok ? BAD_RANGE : OK);
                    a_status_r <= '0;
                    state_r <= (range_ok && mask_ok) ? A_REQUEST : HELD;
                end
                A_REQUEST: if (a_req_fire)
                    state_r <= A_REPLY;
                A_REPLY: if (a_rsp_fire) begin
                    if (a_malformed) begin
                        status_r <= PROTOCOL;
                        failed_k_r <= current_k_r;
                        state_r <= HELD;
                    end else if (a_rsp_error) begin
                        status_r <= A_ERROR;
                        a_status_r <= a_rsp_status;
                        failed_k_r <= current_k_r;
                        state_r <= HELD;
                    end else if (masked_cmd_fire) begin
                        a_step_corrected_r <= a_rsp_corrected;
                        state_r <= MASKED_REPLY;
                    end
                end
                MASKED_REPLY: if (masked_rsp_fire) begin
                    if (masked_malformed) begin
                        status_r <= PROTOCOL;
                        failed_k_r <= current_k_r;
                        state_r <= HELD;
                    end else if (masked_rsp_status != OK) begin
                        status_r <= masked_rsp_status;
                        failed_k_r <= current_k_r;
                        state_r <= HELD;
                    end else begin
                        // A complete accepted vector is the only feedback.
                        vector_cd_r <= masked_rsp_d_fp32;
                        vector_flags_r <= vector_flags_r | masked_rsp_flags;
                        a_corrected_r <= a_corrected_r || a_step_corrected_r;
                        b_corrected_r <= b_corrected_r || masked_rsp_reader_corrected;
                        completed_count_r <= completed_count_r + 16'd1;
                        if (last_k) begin
                            state_r <= HELD;
                        end else begin
                            current_k_r <= next_k;
                            state_r <= A_REQUEST;
                        end
                    end
                end
                HELD: if (rsp_ready)
                    state_r <= IDLE;
                default: state_r <= IDLE;
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        (lease_launch_fire || lease_release_fire) |-> !reduce_fire);
    assert property (@(posedge clk) disable iff (reset)
        state_r != IDLE |-> !lease_release_allow && !reduce_ready);
    assert property (@(posedge clk) disable iff (reset)
        a_req_valid && !a_req_ready |=> a_req_valid &&
            $stable({a_req_job_tag, a_req_reduce_tag, a_req_k_block}));
    assert property (@(posedge clk) disable iff (reset)
        masked_cmd_fire == (a_rsp_fire && a_clean));
    assert property (@(posedge clk) disable iff (reset)
        a_rsp_fire && !a_clean |-> !masked_cmd_valid);
    assert property (@(posedge clk) disable iff (reset)
        state_r == HELD |-> !a_req_valid && !masked_cmd_valid);
    assert property (@(posedge clk) disable iff (reset)
        $rose(rsp_valid) && rsp_status == OK |->
            $past(masked_rsp_fire && !masked_malformed && masked_rsp_status == OK && last_k));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && rsp_status == OK |-> rsp_completed_count == rsp_k_block_count);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && rsp_status != OK |-> rsp_d_fp32 == '0 && rsp_flags == '0 &&
            !rsp_a_corrected && !rsp_b_corrected);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid &&
            $stable({rsp_job_tag, rsp_reduce_tag, rsp_tile_n, rsp_col_mask, rsp_first_k_block,
                     rsp_k_block_count, rsp_failed_k_block, rsp_completed_count, rsp_status,
                     rsp_a_status, rsp_a_corrected, rsp_b_corrected, rsp_d_fp32, rsp_flags}));
    assert property (@(posedge clk) disable iff (reset)
        protocol_fault |=> protocol_fault);
`endif
endmodule
