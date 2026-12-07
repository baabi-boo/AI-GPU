// SPDX-License-Identifier: Apache-2.0

// One opt-in N16/K64 chain on a privately reserved result beat. The first
// reducer consumes +0 at K0. Only its real, fully acknowledged numeric store
// authorizes a guarded read and a K1 reducer command. C contains FP32 bits,
// not the prior operation's floating-point flags. This is not an allocator
// or a coherence mechanism; the bound lease must reserve the three ranges.
module VX_tcu_v2_mxfp4_guarded_c_feedback #(
    parameter integer CLIENT_TAG_BITS = 7
) (
    input  wire                       clk,
    input  wire                       reset,

    output wire                       lease_launch_ready,
    input  wire                       lease_launch_fire,
    input  wire [7:0]                 lease_launch_tag,
    input  wire [15:0]                lease_launch_n_columns,
    input  wire [15:0]                lease_launch_logical_k,
    input  wire [30:0]                lease_launch_a_base,
    input  wire [30:0]                lease_launch_b_window_base,
    input  wire [31:0]                lease_launch_b_window_bytes,
    input  wire [30:0]                lease_launch_result_base,
    input  wire                       lease_b_usable,
    input  wire                       lease_release_fire,
    input  wire [7:0]                 lease_release_tag,
    output wire                       lease_release_allow,

    input  wire                       cmd_valid,
    output wire                       cmd_ready,
    input  wire [7:0]                 cmd_job_tag,
    input  wire [7:0]                 cmd_first_reduce_tag,
    input  wire [7:0]                 cmd_second_reduce_tag,
    input  wire [15:0]                cmd_tile_n,
    input  wire [7:0]                 cmd_first_col_mask,
    input  wire [7:0]                 cmd_second_col_mask,

    // The true accepted edge is common to the reducer and result store.
    output wire                       reduce_valid,
    input  wire                       reduce_ready,
    output wire [7:0]                 reduce_job_tag,
    output wire [7:0]                 reduce_tag,
    output wire [15:0]                reduce_tile_n,
    output wire [7:0]                 reduce_col_mask,
    output wire [15:0]                reduce_first_k_block,
    output wire [15:0]                reduce_k_block_count,
    output wire [30:0]                reduce_dst_base,
    output wire [7:0][31:0]           reduce_c_fp32,

    // The dedicated, actual P7 store return, not an observation of its
    // request or a vector result standing in for a completed memory store.
    input  wire                       store_rsp_valid,
    output wire                       store_rsp_ready,
    input  wire [7:0]                 store_rsp_job_tag,
    input  wire [7:0]                 store_rsp_reduce_tag,
    input  wire [15:0]                store_rsp_tile_n,
    input  wire [7:0]                 store_rsp_col_mask,
    input  wire [15:0]                store_rsp_first_k_block,
    input  wire [15:0]                store_rsp_k_block_count,
    input  wire [30:0]                store_rsp_dst_base,
    input  wire [2:0]                 store_rsp_status,
    input  wire [3:0]                 store_rsp_vec_status,
    input  wire [2:0]                 store_rsp_vec_a_status,
    input  wire [15:0]                store_rsp_vec_failed_k_block,
    input  wire [15:0]                store_rsp_vec_completed_count,

    output wire                       guard_req_valid,
    input  wire                       guard_req_ready,
    output wire [1:0]                 guard_req_op,
    output wire [24:0]                guard_req_beat,
    output wire [CLIENT_TAG_BITS-1:0] guard_req_tag,
    output wire [511:0]               guard_req_data,
    output wire [63:0]                guard_req_strobe,
    input  wire                       guard_rsp_valid,
    output wire                       guard_rsp_ready,
    input  wire [1:0]                 guard_rsp_op,
    input  wire [CLIENT_TAG_BITS-1:0] guard_rsp_tag,
    input  wire [511:0]               guard_rsp_data,
    input  wire                       guard_rsp_corrected,
    input  wire                       guard_rsp_error,

    output wire                       rsp_valid,
    input  wire                       rsp_ready,
    output wire [7:0]                 rsp_job_tag,
    output wire [7:0]                 rsp_first_reduce_tag,
    output wire [7:0]                 rsp_second_reduce_tag,
    output wire [2:0]                 rsp_status,
    output wire                       rsp_first_acked,
    output wire                       rsp_second_acked,
    output wire                       rsp_c_corrected,
    output wire [2:0]                 rsp_failed_store_status,
    output logic                      protocol_fault
);
    localparam [2:0] ACK = 3'd0, BAD_PLAN = 3'd1, FIRST_STORE_FAIL = 3'd2,
                     C_READ_ERROR = 3'd3, SECOND_STORE_FAIL = 3'd4, PROTOCOL = 3'd5;
    localparam [2:0] STORE_ACK = 3'd0, STORE_VECTOR_FAIL = 3'd1, STORE_BAD_DEST = 3'd2,
                     STORE_MEDIA_ERROR = 3'd3;
    localparam [3:0] VECTOR_OK = 4'd0, VECTOR_A_ERROR = 4'd9, VECTOR_LAST = 4'd11;
    localparam [15:0] FIRST_K = 16'd0, SECOND_K = 16'd1, K_COUNT = 16'd1;
    localparam [1:0] READ = 2'd0;
    localparam [32:0] APERTURE_END = 33'd2147483648;

    typedef enum logic [3:0] {
        IDLE, FIRST_OFFER, FIRST_STORE, C_OFFER, C_WAIT, SECOND_OFFER, SECOND_STORE,
        HELD, QUARANTINE
    } state_t;
    state_t state_q;

    function automatic logic overlap(input logic [32:0] lo0, hi0, lo1, hi1);
        return lo0 < hi1 && lo1 < hi0;
    endfunction

    // The exact 64-byte result beat covers both the write and the feedback
    // read. A occupies 64 bytes at this shape. The trusted enclosing B
    // arena covers its actual frame, weights, raw scales and metadata.
    wire [32:0] a_begin = {2'b0, lease_launch_a_base};
    wire [32:0] a_end = a_begin + 33'd64;
    wire [32:0] b_begin = {2'b0, lease_launch_b_window_base};
    wire [32:0] b_end = b_begin + {1'b0, lease_launch_b_window_bytes};
    wire [32:0] result_begin = {2'b0, lease_launch_result_base};
    wire [32:0] result_end = result_begin + 33'd64;
    wire lease_geometry_ok = lease_launch_n_columns == 16'd16 && lease_launch_logical_k == 16'd64
                          && a_begin[5:0] == 0 && b_begin[5:0] == 0 && result_begin[5:0] == 0
                          && lease_launch_b_window_bytes != 0 && lease_launch_b_window_bytes[5:0] == 0
                          && a_end <= APERTURE_END && b_end <= APERTURE_END && result_end <= APERTURE_END
                          && !overlap(a_begin, a_end, b_begin, b_end)
                          && !overlap(a_begin, a_end, result_begin, result_end)
                          && !overlap(b_begin, b_end, result_begin, result_end);

    logic lease_context_q, lease_usable_q;
    logic [7:0] lease_job_q;
    logic [30:0] result_base_q;
    logic [7:0] owner_job_q, first_tag_q, second_tag_q;
    logic [15:0] tile_q;
    logic [7:0] first_mask_q, second_mask_q;
    logic [2:0] status_q, failed_store_status_q;
    logic first_acked_q, second_acked_q, c_read_ok_q, c_corrected_q, suspect_q;
    logic [7:0][31:0] c_q;
    logic [CLIENT_TAG_BITS-1:0] next_token_q, held_token_q;

    wire idle = !reset && state_q == IDLE;
    assign lease_launch_ready = idle && !lease_context_q && !lease_release_fire;
    wire lease_start = lease_launch_fire && lease_launch_ready;
    assign lease_release_allow = idle && lease_context_q && lease_release_tag == lease_job_q;
    wire release_fire = lease_release_fire && lease_release_allow;
    wire lease_fault = (lease_launch_fire && !lease_start) || (lease_release_fire && !release_fire);

    // Use the actual B reader's usable lease. A failed B publication
    // remains releasable instead of admitting a launch that cannot occur.
    assign cmd_ready = idle && lease_context_q && lease_b_usable && !lease_launch_fire && !lease_release_fire;
    wire cmd_fire = cmd_valid && cmd_ready;
    wire plan_ok = lease_usable_q && cmd_job_tag == lease_job_q && cmd_tile_n < 16'd2
                && cmd_first_reduce_tag != cmd_second_reduce_tag
                && cmd_first_col_mask != 0 && cmd_second_col_mask != 0
                && (cmd_second_col_mask & ~cmd_first_col_mask) == 0;

    wire second_offer = state_q == SECOND_OFFER;
    assign reduce_valid = !reset && (state_q == FIRST_OFFER || (second_offer && first_acked_q && c_read_ok_q));
    wire first_reduce_fire = reduce_valid && reduce_ready && !second_offer;
    wire second_reduce_fire = reduce_valid && reduce_ready && second_offer;
    assign reduce_job_tag = reduce_valid ? owner_job_q : '0;
    assign reduce_tag = reduce_valid ? (second_offer ? second_tag_q : first_tag_q) : '0;
    assign reduce_tile_n = reduce_valid ? tile_q : '0;
    assign reduce_col_mask = reduce_valid ? (second_offer ? second_mask_q : first_mask_q) : '0;
    assign reduce_first_k_block = reduce_valid ? (second_offer ? SECOND_K : FIRST_K) : '0;
    assign reduce_k_block_count = reduce_valid ? K_COUNT : '0;
    assign reduce_dst_base = reduce_valid ? result_base_q : '0;
    assign reduce_c_fp32 = reduce_valid && second_offer ? c_q : '0;

    wire second_store = state_q == SECOND_STORE;
    assign store_rsp_ready = !reset;
    wire store_rsp_fire = store_rsp_valid && store_rsp_ready;
    wire store_matches = (state_q == FIRST_STORE || second_store)
                      && {store_rsp_job_tag, store_rsp_reduce_tag, store_rsp_tile_n, store_rsp_col_mask,
                          store_rsp_first_k_block, store_rsp_k_block_count, store_rsp_dst_base}
                      == {owner_job_q, (second_store ? second_tag_q : first_tag_q),
                          tile_q, (second_store ? second_mask_q : first_mask_q),
                          (second_store ? SECOND_K : FIRST_K), K_COUNT, result_base_q};
    wire store_owned = store_rsp_fire && store_matches;
    wire store_foreign = store_rsp_fire && !store_matches;
    wire clean_vector = store_rsp_vec_status == VECTOR_OK && store_rsp_vec_a_status == 0
                     && store_rsp_vec_completed_count == K_COUNT && store_rsp_vec_failed_k_block == 0;
    wire failed_vector_detail = store_rsp_vec_status == VECTOR_A_ERROR
                              ? (store_rsp_vec_a_status != 0 && store_rsp_vec_a_status != 3'd7)
                              : store_rsp_vec_a_status == 0;
    wire vector_failed = store_rsp_vec_status != VECTOR_OK && store_rsp_vec_status <= VECTOR_LAST
                      && failed_vector_detail && store_rsp_vec_completed_count <= K_COUNT;
    wire store_shape_ok = ((store_rsp_status == STORE_ACK || store_rsp_status == STORE_BAD_DEST
                         || store_rsp_status == STORE_MEDIA_ERROR) && clean_vector)
                       || (store_rsp_status == STORE_VECTOR_FAIL && vector_failed);

    assign guard_req_valid = !reset && state_q == C_OFFER && first_acked_q;
    assign guard_req_op = READ;
    assign guard_req_beat = guard_req_valid ? result_base_q[30:6] : '0;
    assign guard_req_tag = guard_req_valid ? next_token_q : '0;
    assign guard_req_data = '0;
    assign guard_req_strobe = '0;
    wire guard_req_fire = guard_req_valid && guard_req_ready;
    assign guard_rsp_ready = !reset;
    wire guard_rsp_fire = guard_rsp_valid && guard_rsp_ready;
    wire guard_matches = state_q == C_WAIT && guard_rsp_op == READ && guard_rsp_tag == held_token_q;
    wire guard_owned = guard_rsp_fire && guard_matches;
    wire guard_foreign = guard_rsp_fire && !guard_matches;
    wire guard_malformed = guard_rsp_error && guard_rsp_corrected;
    wire foreign = store_foreign || guard_foreign;
    wire tainted = suspect_q || foreign;
    // The prior store specified only FP32 lanes in bytes 0..31. Nothing in
    // the preserved high half is interpreted as numeric data or flags.
    wire [255:0] unused_guard_rsp_high = guard_rsp_data[511:256];

    assign rsp_valid = !reset && state_q == HELD;
    wire rsp_fire = rsp_valid && rsp_ready;
    assign rsp_job_tag = rsp_valid ? owner_job_q : '0;
    assign rsp_first_reduce_tag = rsp_valid ? first_tag_q : '0;
    assign rsp_second_reduce_tag = rsp_valid ? second_tag_q : '0;
    assign rsp_status = rsp_valid ? status_q : '0;
    assign rsp_first_acked = rsp_valid && first_acked_q;
    assign rsp_second_acked = rsp_valid && second_acked_q;
    assign rsp_c_corrected = rsp_valid && c_corrected_q;
    assign rsp_failed_store_status = rsp_valid ? failed_store_status_q : '0;

`ifndef SYNTHESIS
    initial begin
        if (CLIENT_TAG_BITS < 1)
            $fatal(1, "VX_tcu_v2_mxfp4_guarded_c_feedback: invalid tag width");
    end
`endif

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            {lease_context_q, lease_usable_q, lease_job_q, result_base_q} <= '0;
            {owner_job_q, first_tag_q, second_tag_q, tile_q, first_mask_q, second_mask_q} <= '0;
            {status_q, failed_store_status_q, first_acked_q, second_acked_q,
             c_read_ok_q, c_corrected_q, suspect_q, c_q} <= '0;
            {next_token_q, held_token_q} <= '0;
            protocol_fault <= 0;
        end else begin
            if (release_fire) begin
                {lease_context_q, lease_usable_q, lease_job_q, result_base_q} <= '0;
            end else if (lease_start) begin
                lease_context_q <= 1;
                lease_usable_q <= lease_geometry_ok;
                lease_job_q <= lease_launch_tag;
                result_base_q <= lease_geometry_ok ? lease_launch_result_base : '0;
            end

            if (lease_fault || foreign || (store_owned && !store_shape_ok) || (guard_owned && guard_malformed))
                protocol_fault <= 1;

            // Foreign echoes are drained but cannot settle a debt. Once an
            // offer has been presented it stays held; a poisoned operation
            // drains the actual terminal before reporting failure. A missing
            // owner terminal has no timeout or local recovery.
            if (foreign && state_q != IDLE && state_q != HELD)
                suspect_q <= 1;

            case (state_q)
                IDLE: if (cmd_fire) begin
                    owner_job_q <= cmd_job_tag;
                    first_tag_q <= cmd_first_reduce_tag;
                    second_tag_q <= cmd_second_reduce_tag;
                    tile_q <= cmd_tile_n;
                    first_mask_q <= cmd_first_col_mask;
                    second_mask_q <= cmd_second_col_mask;
                    {failed_store_status_q, first_acked_q, second_acked_q,
                     c_read_ok_q, c_corrected_q, suspect_q, c_q} <= '0;
                    if (foreign) begin
                        status_q <= PROTOCOL;
                        state_q <= HELD;
                    end else if (!plan_ok) begin
                        status_q <= BAD_PLAN;
                        state_q <= HELD;
                    end else begin
                        status_q <= ACK;
                        state_q <= FIRST_OFFER;
                    end
                end
                FIRST_OFFER: if (first_reduce_fire)
                    state_q <= FIRST_STORE;
                FIRST_STORE, SECOND_STORE: if (store_owned) begin
                    if (tainted || !store_shape_ok) begin
                        status_q <= PROTOCOL;
                        state_q <= HELD;
                    end else if (store_rsp_status != STORE_ACK) begin
                        failed_store_status_q <= store_rsp_status;
                        status_q <= second_store ? SECOND_STORE_FAIL : FIRST_STORE_FAIL;
                        state_q <= HELD;
                    end else if (second_store) begin
                        second_acked_q <= 1;
                        state_q <= HELD;
                    end else begin
                        first_acked_q <= 1;
                        state_q <= C_OFFER;
                    end
                end
                C_OFFER: if (guard_req_fire) begin
                    held_token_q <= next_token_q;
                    next_token_q <= next_token_q + CLIENT_TAG_BITS'(1);
                    state_q <= C_WAIT;
                end
                C_WAIT: if (guard_owned) begin
                    if (tainted || guard_malformed) begin
                        status_q <= PROTOCOL;
                        state_q <= HELD;
                    end else if (guard_rsp_error) begin
                        status_q <= C_READ_ERROR;
                        state_q <= HELD;
                    end else begin
                        for (integer col = 0; col < 8; ++col)
                            c_q[col] <= second_mask_q[col] ? guard_rsp_data[32*col +: 32] : '0;
                        c_read_ok_q <= 1;
                        c_corrected_q <= guard_rsp_corrected;
                        state_q <= SECOND_OFFER;
                    end
                end
                SECOND_OFFER: if (second_reduce_fire)
                    state_q <= SECOND_STORE;
                HELD: if (rsp_fire)
                    state_q <= IDLE;
                QUARANTINE: begin end
                default: begin
                    protocol_fault <= 1;
                    state_q <= QUARANTINE;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        (lease_start || release_fire) |-> !cmd_fire && !first_reduce_fire && !second_reduce_fire);
    assert property (@(posedge clk) disable iff (reset)
        reduce_valid && !reduce_ready |=> reduce_valid &&
        $stable({reduce_job_tag, reduce_tag, reduce_tile_n, reduce_col_mask, reduce_first_k_block,
                 reduce_k_block_count, reduce_dst_base, reduce_c_fp32}));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid |-> first_acked_q && !second_acked_q);
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && !guard_req_ready |=> guard_req_valid &&
        $stable({guard_req_op, guard_req_beat, guard_req_tag}));
    assert property (@(posedge clk) disable iff (reset)
        state_q == C_WAIT && !guard_owned |=> state_q == C_WAIT);
    assert property (@(posedge clk) disable iff (reset)
        (state_q == FIRST_STORE || state_q == SECOND_STORE) && !store_owned |=> $stable(state_q));
    assert property (@(posedge clk) disable iff (reset)
        reduce_valid && second_offer |-> first_acked_q && c_read_ok_q);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && rsp_status == ACK |-> rsp_first_acked && rsp_second_acked);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid &&
        $stable({rsp_job_tag, rsp_first_reduce_tag, rsp_second_reduce_tag, rsp_status,
                 rsp_first_acked, rsp_second_acked, rsp_c_corrected, rsp_failed_store_status}));
`endif
endmodule
