// SPDX-License-Identifier: Apache-2.0
//
// Opt-in numeric writeback of one held masked FP32 vector. The binder
// observes the actual shared publication and actual reducer admission;
// it also reserves a result window disjoint from live A/B storage and
// gates actual lease release with lease_release_allow. The guard
// serializes a beat, not address ownership or system coherence.
//
// Selected FP32 lanes occupy bytes [4*i +: 4] in the low half of one
// aligned beat. The held vector and guard WRITE admission share one
// transfer, so the existing guard owns the payload after acceptance.
// A media or protocol error does not imply rollback.
module VX_tcu_v2_mxfp4_guarded_result_store #(
    parameter int JOB_TAG_BITS = 8,
    parameter int REDUCE_TAG_BITS = 8,
    parameter int NATIVE_ADDR_BITS = 25,
    parameter int CLIENT_TAG_BITS = 7,
    localparam int BYTE_ADDR_BITS = NATIVE_ADDR_BITS + 6
) (
    input wire clk,
    input wire reset,

    output wire lease_launch_ready,
    input wire lease_launch_fire,
    input wire [JOB_TAG_BITS-1:0] lease_launch_tag,
    input wire [BYTE_ADDR_BITS-1:0] lease_launch_dst_window_base,
    input wire [BYTE_ADDR_BITS:0] lease_launch_dst_window_bytes,
    output wire lease_release_allow,
    input wire lease_release_fire,

    output wire reduce_launch_ready,
    input wire reduce_launch_fire,
    input wire [REDUCE_TAG_BITS-1:0] reduce_launch_tag,
    input wire [15:0] reduce_launch_tile_n,
    input wire [7:0] reduce_launch_col_mask,
    input wire [15:0] reduce_launch_first_k_block,
    input wire [15:0] reduce_launch_k_block_count,
    input wire [BYTE_ADDR_BITS-1:0] reduce_launch_dst_base,

    input wire vec_rsp_valid,
    output wire vec_rsp_ready,
    input wire [JOB_TAG_BITS-1:0] vec_rsp_job_tag,
    input wire [REDUCE_TAG_BITS-1:0] vec_rsp_reduce_tag,
    input wire [15:0] vec_rsp_tile_n,
    input wire [7:0] vec_rsp_col_mask,
    input wire [15:0] vec_rsp_first_k_block,
    input wire [15:0] vec_rsp_k_block_count,
    input wire [15:0] vec_rsp_failed_k_block,
    input wire [15:0] vec_rsp_completed_count,
    input wire [3:0] vec_rsp_status,
    input wire [2:0] vec_rsp_a_status,
    input wire vec_rsp_a_corrected,
    input wire vec_rsp_b_corrected,
    input wire [7:0][31:0] vec_rsp_d_fp32,

    output wire guard_req_valid,
    input wire guard_req_ready,
    output wire [1:0] guard_req_op,
    output wire [NATIVE_ADDR_BITS-1:0] guard_req_beat,
    output wire [CLIENT_TAG_BITS-1:0] guard_req_tag,
    output wire [511:0] guard_req_data,
    output wire [63:0] guard_req_strobe,
    input wire guard_rsp_valid,
    output wire guard_rsp_ready,
    input wire [1:0] guard_rsp_op,
    input wire [CLIENT_TAG_BITS-1:0] guard_rsp_tag,
    input wire guard_rsp_error,

    output wire rsp_valid,
    input wire rsp_ready,
    output wire [JOB_TAG_BITS-1:0] rsp_job_tag,
    output wire [REDUCE_TAG_BITS-1:0] rsp_reduce_tag,
    output wire [15:0] rsp_tile_n,
    output wire [7:0] rsp_col_mask,
    output wire [15:0] rsp_first_k_block,
    output wire [15:0] rsp_k_block_count,
    output wire [BYTE_ADDR_BITS-1:0] rsp_dst_base,
    output wire [2:0] rsp_status,
    // Diagnostics from the matched vector, not the write/RMW result.
    output wire [3:0] rsp_vec_status,
    output wire [2:0] rsp_vec_a_status,
    output wire [15:0] rsp_vec_failed_k_block,
    output wire [15:0] rsp_vec_completed_count,
    output wire rsp_vec_a_corrected,
    output wire rsp_vec_b_corrected,
    output logic protocol_fault
);
    localparam logic [2:0] ACK = 3'd0, VECTOR_FAILED = 3'd1, BAD_DEST = 3'd2,
                           MEDIA_ERROR = 3'd3, PROTOCOL = 3'd4;
    localparam logic [3:0] VEC_OK = 4'd0, VEC_A_ERROR = 4'd9, VEC_LAST_STATUS = 4'd11;
    localparam logic [1:0] WRITE = 2'b01;
    // Capacity is one bit wider than the byte address. Leave a carry bit
    // above both before evaluating even an invalid base/extent pair.
    localparam int WIDE = BYTE_ADDR_BITS + 2;
    localparam logic [WIDE-1:0] APERTURE_END = WIDE'(1) << BYTE_ADDR_BITS;
    typedef enum logic [1:0] {IDLE, WAIT_VECTOR, WAIT_ACK, HELD} state_t;
    state_t state_r;

    logic lease_context_r, lease_window_ok_r;
    logic [JOB_TAG_BITS-1:0] lease_job_r;
    logic [BYTE_ADDR_BITS-1:0] lease_window_base_r;
    logic [WIDE-1:0] lease_window_end_r;

    logic [JOB_TAG_BITS-1:0] owner_job_r;
    logic [REDUCE_TAG_BITS-1:0] owner_tag_r;
    logic [15:0] owner_n_r, owner_first_r, owner_count_r;
    logic [7:0] owner_mask_r;
    logic [BYTE_ADDR_BITS-1:0] owner_dst_r;
    logic destination_ok_r, vector_poison_r, guard_poison_r;
    logic [CLIENT_TAG_BITS-1:0] next_token_r, held_token_r;
    logic [2:0] status_r, vector_a_status_r;
    logic [3:0] vector_status_r;
    logic [15:0] vector_failed_r, vector_completed_r;
    logic vector_a_corrected_r, vector_b_corrected_r;

    wire idle = !reset && state_r == IDLE;
    assign lease_launch_ready = idle && !lease_context_r && !lease_release_fire;
    assign lease_release_allow = idle && lease_context_r;
    wire owned_launch = lease_launch_fire && lease_launch_ready;
    wire owned_release = lease_release_fire && lease_release_allow;
    assign reduce_launch_ready = lease_release_allow && !lease_launch_fire && !lease_release_fire;
    wire reduce_owned_fire = reduce_launch_fire && reduce_launch_ready;

    wire [WIDE-1:0] launch_window_end =
        WIDE'(lease_launch_dst_window_base) + WIDE'(lease_launch_dst_window_bytes);
    wire launch_window_ok = lease_launch_dst_window_base[5:0] == '0 &&
                            lease_launch_dst_window_bytes[5:0] == '0 &&
                            lease_launch_dst_window_bytes != '0 &&
                            launch_window_end <= APERTURE_END;
    wire [WIDE-1:0] destination_begin = WIDE'(reduce_launch_dst_base);
    wire [WIDE-1:0] destination_end = destination_begin + WIDE'(64);
    wire destination_ok = lease_window_ok_r && reduce_launch_dst_base[5:0] == '0 &&
                          destination_begin >= WIDE'(lease_window_base_r) && destination_end <= lease_window_end_r;

    wire vector_match = state_r == WAIT_VECTOR &&
        {vec_rsp_job_tag, vec_rsp_reduce_tag, vec_rsp_tile_n, vec_rsp_col_mask,
         vec_rsp_first_k_block, vec_rsp_k_block_count} ==
        {owner_job_r, owner_tag_r, owner_n_r, owner_mask_r, owner_first_r, owner_count_r};
    wire vector_a_detail_ok = (vec_rsp_status == VEC_A_ERROR) ?
        (vec_rsp_a_status != '0 && vec_rsp_a_status != 3'd7) : vec_rsp_a_status == '0;
    wire full_vector_success = owner_mask_r != '0 && owner_count_r != '0 &&
        vec_rsp_completed_count == owner_count_r && vec_rsp_failed_k_block == '0;
    wire vector_malformed = vec_rsp_status > VEC_LAST_STATUS || !vector_a_detail_ok ||
                            (vec_rsp_status == VEC_OK && !full_vector_success);
    wire forward_vector = vector_match && !vector_poison_r && !vector_malformed &&
                          vec_rsp_status == VEC_OK && destination_ok_r;

    // For a clean vector these consumers acknowledge the same edge.
    // Keep WRITE valid independent of guard ready; the producer owns
    // the numeric data through any stall on this shared transfer.
    assign guard_req_valid = !reset && vec_rsp_valid && forward_vector;
    assign vec_rsp_ready = !reset && (!forward_vector || guard_req_ready);
    assign guard_req_op = WRITE;
    assign guard_req_beat = owner_dst_r[BYTE_ADDR_BITS-1:6];
    assign guard_req_tag = next_token_r;
    assign guard_req_data[511:256] = '0;
    assign guard_req_strobe[63:32] = '0;
    for (genvar col = 0; col < 8; ++col) begin : g_lanes
        assign guard_req_data[32*col +: 32] = owner_mask_r[col] ? vec_rsp_d_fp32[col] : '0;
        assign guard_req_strobe[4*col +: 4] = {4{owner_mask_r[col]}};
    end
    wire vector_fire = vec_rsp_valid && vec_rsp_ready;
    wire guard_req_fire = guard_req_valid && guard_req_ready;

    // The physical beat address is not echoed by the guard. Only the
    // registered WRITE response for the outstanding local token is owed.
    // Rotating the token rejects different-tag echoes, not same-tag replay.
    assign guard_rsp_ready = !reset;
    wire guard_echo = guard_rsp_valid && guard_rsp_ready;
    wire guard_match = state_r == WAIT_ACK && guard_rsp_op == WRITE && guard_rsp_tag == held_token_r;

    assign rsp_valid = !reset && state_r == HELD;
    assign rsp_job_tag = rsp_valid ? owner_job_r : '0;
    assign rsp_reduce_tag = rsp_valid ? owner_tag_r : '0;
    assign rsp_tile_n = rsp_valid ? owner_n_r : '0;
    assign rsp_col_mask = rsp_valid ? owner_mask_r : '0;
    assign rsp_first_k_block = rsp_valid ? owner_first_r : '0;
    assign rsp_k_block_count = rsp_valid ? owner_count_r : '0;
    assign rsp_dst_base = rsp_valid ? owner_dst_r : '0;
    assign rsp_status = rsp_valid ? status_r : ACK;
    assign rsp_vec_status = rsp_valid ? vector_status_r : VEC_OK;
    assign rsp_vec_a_status = rsp_valid ? vector_a_status_r : '0;
    assign rsp_vec_failed_k_block = rsp_valid ? vector_failed_r : '0;
    assign rsp_vec_completed_count = rsp_valid ? vector_completed_r : '0;
    assign rsp_vec_a_corrected = rsp_valid && vector_a_corrected_r;
    assign rsp_vec_b_corrected = rsp_valid && vector_b_corrected_r;

`ifndef SYNTHESIS
    initial begin
        if (JOB_TAG_BITS < 1 || REDUCE_TAG_BITS < 1 || NATIVE_ADDR_BITS < 1 || CLIENT_TAG_BITS < 1)
            $fatal(1, "VX_tcu_v2_mxfp4_guarded_result_store: unsupported address or tag width");
    end
`endif

    always_ff @(posedge clk) begin
        if (reset) begin
            state_r <= IDLE;
            lease_context_r <= 1'b0;
            lease_window_ok_r <= 1'b0;
            lease_job_r <= '0;
            lease_window_base_r <= '0;
            lease_window_end_r <= '0;
            owner_job_r <= '0;
            owner_tag_r <= '0;
            owner_n_r <= '0;
            owner_first_r <= '0;
            owner_count_r <= '0;
            owner_mask_r <= '0;
            owner_dst_r <= '0;
            destination_ok_r <= 1'b0;
            vector_poison_r <= 1'b0;
            guard_poison_r <= 1'b0;
            next_token_r <= '0;
            held_token_r <= '0;
            status_r <= ACK;
            vector_status_r <= VEC_OK;
            vector_a_status_r <= '0;
            vector_failed_r <= '0;
            vector_completed_r <= '0;
            vector_a_corrected_r <= 1'b0;
            vector_b_corrected_r <= 1'b0;
            protocol_fault <= 1'b0;
        end else begin
            if (owned_release) begin
                lease_context_r <= 1'b0;
                lease_window_ok_r <= 1'b0;
                lease_job_r <= '0;
                lease_window_base_r <= '0;
                lease_window_end_r <= '0;
            end else if (owned_launch) begin
                lease_context_r <= 1'b1;
                lease_window_ok_r <= launch_window_ok;
                lease_job_r <= lease_launch_tag;
                lease_window_base_r <= launch_window_ok ? lease_launch_dst_window_base : '0;
                lease_window_end_r <= launch_window_ok ? launch_window_end : '0;
            end

            if ((lease_launch_fire && !owned_launch) || (lease_release_fire && !owned_release) ||
                (reduce_launch_fire && !reduce_owned_fire) ||
                (vector_fire && (!vector_match || vector_malformed)) ||
                (guard_echo && !guard_match))
                protocol_fault <= 1'b1;

            case (state_r)
                IDLE: if (reduce_owned_fire) begin
                    owner_job_r <= lease_job_r;
                    owner_tag_r <= reduce_launch_tag;
                    owner_n_r <= reduce_launch_tile_n;
                    owner_first_r <= reduce_launch_first_k_block;
                    owner_count_r <= reduce_launch_k_block_count;
                    owner_mask_r <= reduce_launch_col_mask;
                    owner_dst_r <= reduce_launch_dst_base;
                    destination_ok_r <= destination_ok;
                    vector_poison_r <= vector_fire;
                    guard_poison_r <= 1'b0;
                    status_r <= ACK;
                    vector_status_r <= VEC_OK;
                    vector_a_status_r <= '0;
                    vector_failed_r <= '0;
                    vector_completed_r <= '0;
                    vector_a_corrected_r <= 1'b0;
                    vector_b_corrected_r <= 1'b0;
                    state_r <= WAIT_VECTOR;
                end
                WAIT_VECTOR: begin
                    // Diagnostics cannot retract a legitimate held offer.
                    // Remember an early guard echo but still wait for the
                    // actual admitted write's terminal response.
                    if (guard_req_valid && guard_echo)
                        guard_poison_r <= 1'b1;
                    if (vector_fire) begin
                        if (!vector_match) begin
                            vector_poison_r <= 1'b1;
                        end else begin
                            vector_status_r <= vec_rsp_status;
                            vector_a_status_r <= vec_rsp_a_status;
                            vector_failed_r <= vec_rsp_failed_k_block;
                            vector_completed_r <= vec_rsp_completed_count;
                            vector_a_corrected_r <= vec_rsp_a_corrected;
                            vector_b_corrected_r <= vec_rsp_b_corrected;
                            if (vector_poison_r || vector_malformed) begin
                                status_r <= PROTOCOL;
                                state_r <= HELD;
                            end else if (vec_rsp_status != VEC_OK) begin
                                status_r <= VECTOR_FAILED;
                                state_r <= HELD;
                            end else if (!destination_ok_r) begin
                                status_r <= BAD_DEST;
                                state_r <= HELD;
                            end else if (guard_req_fire) begin
                                held_token_r <= next_token_r;
                                next_token_r <= next_token_r + CLIENT_TAG_BITS'(1);
                                state_r <= WAIT_ACK;
                            end
                        end
                    end
                end
                WAIT_ACK: if (guard_echo) begin
                    if (!guard_match) begin
                        guard_poison_r <= 1'b1;
                    end else begin
                        status_r <= guard_poison_r ? PROTOCOL : (guard_rsp_error ? MEDIA_ERROR : ACK);
                        state_r <= HELD;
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
        (lease_launch_fire || lease_release_fire) |-> !reduce_owned_fire);
    assert property (@(posedge clk) disable iff (reset)
        state_r != IDLE |-> !lease_release_allow && !reduce_launch_ready);
    assert property (@(posedge clk) disable iff (reset)
        guard_req_fire == (vector_fire && forward_vector));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && !guard_req_ready |=> guard_req_valid &&
            $stable({guard_req_op, guard_req_beat, guard_req_tag, guard_req_data, guard_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        state_r == WAIT_VECTOR && vector_fire && !vector_match |=> state_r == WAIT_VECTOR && vector_poison_r);
    assert property (@(posedge clk) disable iff (reset)
        state_r == WAIT_ACK && !(guard_echo && guard_match) |=> state_r == WAIT_ACK && !rsp_valid);
    assert property (@(posedge clk) disable iff (reset)
        guard_echo && guard_match |=> rsp_valid &&
            rsp_status == ($past(guard_poison_r) ? PROTOCOL : ($past(guard_rsp_error) ? MEDIA_ERROR : ACK)));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid &&
            $stable({rsp_job_tag, rsp_reduce_tag, rsp_tile_n, rsp_col_mask, rsp_first_k_block,
                     rsp_k_block_count, rsp_dst_base, rsp_status, rsp_vec_status, rsp_vec_a_status,
                     rsp_vec_failed_k_block, rsp_vec_completed_count, rsp_vec_a_corrected, rsp_vec_b_corrected}));
    assert property (@(posedge clk) disable iff (reset)
        protocol_fault |=> protocol_fault);
`endif
endmodule
