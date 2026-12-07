// SPDX-License-Identifier: Apache-2.0
//
// One column and one strictly ordered K32 range under a real AF4S lease.
// Bind launch and release observations to actual publisher/reader edges.
// The binder must gate the reader's release offer with lease_release_allow
// and retain immutable B storage until that actual release. No stock bind,
// fused dot or parallel column scheduling is implied.
module VX_tcu_v2_mxfp4_k_tile_reduce #(
    parameter int JOB_TAG_BITS = 8,
    parameter int REDUCE_TAG_BITS = 8
) (
    input wire clk,
    input wire reset,

    input wire lease_launch_fire,
    input wire [JOB_TAG_BITS-1:0] lease_launch_tag,
    input wire [15:0] lease_launch_n_columns,
    input wire [15:0] lease_launch_logical_k,
    input wire lease_valid,
    input wire [2:0] lease_status,
    input wire lease_release_fire,
    output wire lease_release_allow,

    input wire reduce_valid,
    output wire reduce_ready,
    input wire [REDUCE_TAG_BITS-1:0] reduce_tag,
    input wire [15:0] reduce_tile_n,
    input wire [2:0] reduce_col,
    input wire [15:0] reduce_first_k_block,
    input wire [15:0] reduce_k_block_count,
    input wire [31:0] reduce_c_fp32,

    // A dedicated registered provider owes exactly one stable matching
    // reply per accepted demand. There is no speculative demand or cancel.
    output wire a_req_valid,
    input wire a_req_ready,
    output wire [JOB_TAG_BITS-1:0] a_req_job_tag,
    output wire [REDUCE_TAG_BITS-1:0] a_req_reduce_tag,
    output wire [15:0] a_req_k_block,
    input wire a_rsp_valid,
    output wire a_rsp_ready,
    input wire [JOB_TAG_BITS-1:0] a_rsp_job_tag,
    input wire [REDUCE_TAG_BITS-1:0] a_rsp_reduce_tag,
    input wire [15:0] a_rsp_k_block,
    input wire [127:0] a_rsp_packed,
    input wire [7:0] a_rsp_scale,
    input wire a_rsp_error,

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

    output wire rsp_valid,
    input wire rsp_ready,
    output wire [JOB_TAG_BITS-1:0] rsp_job_tag,
    output wire [REDUCE_TAG_BITS-1:0] rsp_reduce_tag,
    output wire [15:0] rsp_tile_n,
    output wire [2:0] rsp_col,
    output wire [15:0] rsp_first_k_block,
    output wire [15:0] rsp_k_block_count,
    output wire [15:0] rsp_failed_k_block,
    output wire [15:0] rsp_completed_count,
    output wire [3:0] rsp_status,
    output wire rsp_reader_corrected,
    output wire [31:0] rsp_d_fp32,
    output wire [4:0] rsp_flags,
    output wire protocol_fault
);
    // Values 1--7 belong to the child bridge and retain their meaning.
    localparam logic [3:0] OK = 4'd0, BAD_RANGE = 4'd8,
                           A_SOURCE_ERROR = 4'd9, A_PROTOCOL_ERROR = 4'd10;
    typedef enum logic [2:0] {IDLE, A_REQUEST, A_RESPONSE, BRIDGE_RESPONSE, HELD} state_t;
    state_t state_r;

    logic lease_context_r, lease_geometry_ok_r;
    logic [JOB_TAG_BITS-1:0] lease_job_r;
    logic [12:0] lease_tiles_r;
    logic [10:0] lease_blocks_r;
    logic [JOB_TAG_BITS-1:0] owner_job_r;
    logic [REDUCE_TAG_BITS-1:0] owner_tag_r;
    logic [15:0] owner_n_r;
    logic [2:0] owner_col_r;
    logic [15:0] first_k_r, requested_count_r, current_k_r, end_k_r;
    logic [15:0] failed_k_r, completed_count_r;
    logic [31:0] accum_r;
    logic [4:0] flags_r;
    logic corrected_r, a_poisoned_r;
    logic [3:0] status_r;
    logic local_fault_r;

    wire idle = !reset && state_r == IDLE;
    wire bridge_lease_release_allow;
    assign lease_release_allow = idle && lease_context_r && bridge_lease_release_allow;
    wire owned_launch = lease_launch_fire && idle && !lease_context_r && !lease_release_fire;
    wire owned_release = lease_release_fire && lease_release_allow;
    assign reduce_ready = lease_release_allow && lease_valid && lease_status == '0 && !lease_release_fire;
    wire reduce_fire = reduce_valid && reduce_ready;

    // Preserve the true launch's alignment before shifting to tile counts.
    // The reader still owns the complete publication/format validation.
    wire launch_geometry_ok = lease_launch_n_columns[2:0] == '0 &&
                              lease_launch_logical_k[4:0] == '0 &&
                              lease_launch_n_columns[15:3] != '0 &&
                              lease_launch_logical_k[15:5] != '0;
    wire [16:0] requested_end = {1'b0, reduce_first_k_block} + {1'b0, reduce_k_block_count};
    wire range_ok = lease_geometry_ok_r && reduce_tile_n < 16'(lease_tiles_r) &&
                    reduce_k_block_count != '0 && requested_end <= 17'(lease_blocks_r);
    wire [15:0] next_k = current_k_r + 16'd1;

    wire a_request_open = !reset && state_r == A_REQUEST;
    wire a_response_open = !reset && state_r == A_RESPONSE;
    assign a_req_valid = a_request_open;
    assign a_req_job_tag = owner_job_r;
    assign a_req_reduce_tag = owner_tag_r;
    assign a_req_k_block = current_k_r;
    wire a_req_fire = a_req_valid && a_req_ready;

    wire a_match = {a_rsp_job_tag, a_rsp_reduce_tag, a_rsp_k_block} ==
                   {owner_job_r, owner_tag_r, current_k_r};
    wire forward_a = a_response_open && a_match && !a_poisoned_r && !a_rsp_error;

    wire bridge_cmd_valid = a_rsp_valid && forward_a;
    wire bridge_cmd_ready;
    wire [REDUCE_TAG_BITS-1:0] bridge_cmd_tile_tag = owner_tag_r;
    wire [15:0] bridge_cmd_tile_n = owner_n_r;
    wire [15:0] bridge_cmd_k_block = current_k_r;
    wire [2:0] bridge_cmd_col = owner_col_r;
    wire [127:0] bridge_cmd_a_packed = a_rsp_packed;
    wire [7:0] bridge_cmd_scale_a = a_rsp_scale;
    wire [31:0] bridge_cmd_c_fp32 = accum_r;
    wire bridge_cmd_fire = bridge_cmd_valid && bridge_cmd_ready;

    // No separate A staging: the actual clean A reply and bridge command
    // transfer together. Drain other echoes for diagnosis only; only a
    // genuine matching return can pay an accepted A request's debt.
    assign a_rsp_ready = !reset && (!a_response_open || !forward_a || bridge_cmd_ready);
    wire a_rsp_fire = a_rsp_valid && a_rsp_ready;

    wire bridge_rsp_valid;
    wire bridge_rsp_ready = !reset && state_r == BRIDGE_RESPONSE;
    wire [JOB_TAG_BITS-1:0] bridge_rsp_job_tag;
    wire [REDUCE_TAG_BITS-1:0] bridge_rsp_tile_tag;
    wire [15:0] bridge_rsp_tile_n, bridge_rsp_k_block;
    wire [2:0] bridge_rsp_col, bridge_rsp_status;
    wire bridge_rsp_reader_corrected;
    wire [31:0] bridge_rsp_d_fp32;
    wire [4:0] bridge_rsp_flags;
    wire bridge_rsp_fire = bridge_rsp_valid && bridge_rsp_ready;
    wire bridge_protocol_fault;

    VX_tcu_v2_mxfp4_tile_execute #(.JOB_TAG_BITS(JOB_TAG_BITS), .TILE_TAG_BITS(REDUCE_TAG_BITS)) u_execute (
        .clk, .reset,
        .lease_launch_fire(owned_launch), .lease_launch_tag, .lease_release_fire(owned_release),
        .lease_release_allow(bridge_lease_release_allow),
        .cmd_valid(bridge_cmd_valid), .cmd_ready(bridge_cmd_ready), .cmd_tile_tag(bridge_cmd_tile_tag),
        .cmd_tile_n(bridge_cmd_tile_n), .cmd_k_block(bridge_cmd_k_block), .cmd_col(bridge_cmd_col),
        .cmd_a_packed(bridge_cmd_a_packed), .cmd_scale_a(bridge_cmd_scale_a), .cmd_c_fp32(bridge_cmd_c_fp32),
        .rd_tile_valid, .rd_tile_ready, .rd_tile_tag, .rd_tile_n, .rd_tile_k_block,
        .rd_rsp_valid, .rd_rsp_ready, .rd_rsp_job_tag, .rd_rsp_tile_tag, .rd_rsp_tile_n, .rd_rsp_k_block,
        .rd_rsp_status, .rd_rsp_b_tile, .rd_rsp_scale_b, .rd_rsp_corrected,
        .rsp_valid(bridge_rsp_valid), .rsp_ready(bridge_rsp_ready), .rsp_job_tag(bridge_rsp_job_tag),
        .rsp_tile_tag(bridge_rsp_tile_tag), .rsp_tile_n(bridge_rsp_tile_n), .rsp_k_block(bridge_rsp_k_block),
        .rsp_col(bridge_rsp_col), .rsp_status(bridge_rsp_status), .rsp_reader_corrected(bridge_rsp_reader_corrected),
        .rsp_d_fp32(bridge_rsp_d_fp32), .rsp_flags(bridge_rsp_flags), .protocol_fault(bridge_protocol_fault)
    );

    assign protocol_fault = local_fault_r || bridge_protocol_fault;
    assign rsp_valid = !reset && state_r == HELD;
    wire output_success = rsp_valid && status_r == OK;
    assign rsp_job_tag = rsp_valid ? owner_job_r : '0;
    assign rsp_reduce_tag = rsp_valid ? owner_tag_r : '0;
    assign rsp_tile_n = rsp_valid ? owner_n_r : '0;
    assign rsp_col = rsp_valid ? owner_col_r : '0;
    assign rsp_first_k_block = rsp_valid ? first_k_r : '0;
    assign rsp_k_block_count = rsp_valid ? requested_count_r : '0;
    assign rsp_failed_k_block = rsp_valid ? failed_k_r : '0;
    assign rsp_completed_count = rsp_valid ? completed_count_r : '0;
    assign rsp_status = rsp_valid ? status_r : OK;
    assign rsp_d_fp32 = output_success ? accum_r : '0;
    assign rsp_flags = output_success ? flags_r : '0;
    assign rsp_reader_corrected = output_success && corrected_r;

`ifndef SYNTHESIS
    initial begin
        if (JOB_TAG_BITS < 1 || REDUCE_TAG_BITS < 1)
            $fatal(1, "VX_tcu_v2_mxfp4_k_tile_reduce: unsupported tag width");
    end
`endif

    always_ff @(posedge clk) begin
        if (reset) begin
            state_r <= IDLE;
            lease_context_r <= 1'b0;
            lease_geometry_ok_r <= 1'b0;
            lease_job_r <= '0;
            lease_tiles_r <= '0;
            lease_blocks_r <= '0;
            owner_job_r <= '0;
            owner_tag_r <= '0;
            owner_n_r <= '0;
            owner_col_r <= '0;
            first_k_r <= '0;
            requested_count_r <= '0;
            current_k_r <= '0;
            end_k_r <= '0;
            failed_k_r <= '0;
            completed_count_r <= '0;
            status_r <= OK;
            accum_r <= '0;
            flags_r <= '0;
            corrected_r <= 1'b0;
            a_poisoned_r <= 1'b0;
            local_fault_r <= 1'b0;
        end else begin
            if (owned_release) begin
                lease_context_r <= 1'b0;
                lease_geometry_ok_r <= 1'b0;
                lease_job_r <= '0;
                lease_tiles_r <= '0;
                lease_blocks_r <= '0;
            end else if (owned_launch) begin
                lease_context_r <= 1'b1;
                lease_geometry_ok_r <= launch_geometry_ok;
                lease_job_r <= lease_launch_tag;
                lease_tiles_r <= lease_launch_n_columns[15:3];
                lease_blocks_r <= lease_launch_logical_k[15:5];
            end

            if ((lease_launch_fire && !owned_launch) || (lease_release_fire && !owned_release) ||
                (a_rsp_fire && (!a_response_open || !a_match)))
                local_fault_r <= 1'b1;

            case (state_r)
                IDLE: if (reduce_fire) begin
                    owner_job_r <= lease_job_r;
                    owner_tag_r <= reduce_tag;
                    owner_n_r <= reduce_tile_n;
                    owner_col_r <= reduce_col;
                    first_k_r <= reduce_first_k_block;
                    requested_count_r <= reduce_k_block_count;
                    current_k_r <= reduce_first_k_block;
                    end_k_r <= range_ok ? requested_end[15:0] : '0;
                    failed_k_r <= range_ok ? '0 : reduce_first_k_block;
                    completed_count_r <= '0;
                    status_r <= range_ok ? OK : BAD_RANGE;
                    accum_r <= reduce_c_fp32;
                    flags_r <= '0;
                    corrected_r <= 1'b0;
                    a_poisoned_r <= range_ok && a_rsp_fire;
                    state_r <= range_ok ? A_REQUEST : HELD;
                end
                A_REQUEST: begin
                    // A registered provider cannot complete before or on
                    // admission; remember early echoes across a stalled offer.
                    if (a_rsp_fire)
                        a_poisoned_r <= 1'b1;
                    if (a_req_fire)
                        state_r <= A_RESPONSE;
                end
                A_RESPONSE: if (a_rsp_fire) begin
                    if (!a_match) begin
                        a_poisoned_r <= 1'b1;
                    end else if (!forward_a) begin
                        status_r <= a_poisoned_r ? A_PROTOCOL_ERROR : A_SOURCE_ERROR;
                        failed_k_r <= current_k_r;
                        state_r <= HELD;
                    end else if (bridge_cmd_fire) begin
                        state_r <= BRIDGE_RESPONSE;
                    end
                end
                BRIDGE_RESPONSE: if (bridge_rsp_fire) begin
                    if (bridge_rsp_status != '0) begin
                        status_r <= {1'b0, bridge_rsp_status};
                        failed_k_r <= current_k_r;
                        state_r <= HELD;
                    end else begin
                        // This is the already-rounded result of four FEDP
                        // groups. A new K tile starts from this exact value.
                        accum_r <= bridge_rsp_d_fp32;
                        flags_r <= flags_r | bridge_rsp_flags;
                        corrected_r <= corrected_r || bridge_rsp_reader_corrected;
                        completed_count_r <= completed_count_r + 16'd1;
                        if (next_k == end_k_r) begin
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
        lease_release_fire |-> !reduce_fire);
    assert property (@(posedge clk) disable iff (reset)
        state_r != IDLE |-> !lease_release_allow && !reduce_ready);
    assert property (@(posedge clk) disable iff (reset)
        a_req_valid && !a_req_ready |=> a_req_valid &&
            $stable({a_req_job_tag, a_req_reduce_tag, a_req_k_block}));
    assert property (@(posedge clk) disable iff (reset)
        reduce_fire && range_ok && a_rsp_fire |=> state_r == A_REQUEST &&
            a_poisoned_r && protocol_fault && !rsp_valid);
    assert property (@(posedge clk) disable iff (reset)
        a_request_open && a_rsp_fire |=> a_poisoned_r && protocol_fault && !rsp_valid &&
            state_r == ($past(a_req_fire) ? A_RESPONSE : A_REQUEST));
    assert property (@(posedge clk) disable iff (reset)
        a_request_open && a_poisoned_r |=> a_poisoned_r);
    assert property (@(posedge clk) disable iff (reset)
        a_response_open && a_rsp_fire && !a_match |=> state_r == A_RESPONSE && a_poisoned_r && !rsp_valid);
    assert property (@(posedge clk) disable iff (reset)
        bridge_cmd_fire == (a_rsp_fire && forward_a));
    // The sole bridge owns this exact tuple from its accepted command. This
    // checks its internal echo, not a replaceable external response source.
    assert property (@(posedge clk) disable iff (reset)
        bridge_rsp_valid |-> state_r == BRIDGE_RESPONSE &&
            {bridge_rsp_job_tag, bridge_rsp_tile_tag, bridge_rsp_tile_n, bridge_rsp_k_block, bridge_rsp_col} ==
            {owner_job_r, owner_tag_r, owner_n_r, current_k_r, owner_col_r});
    assert property (@(posedge clk) disable iff (reset)
        (state_r == BRIDGE_RESPONSE || state_r == HELD) |-> !a_req_valid && !bridge_cmd_valid);
    assert property (@(posedge clk) disable iff (reset)
        bridge_rsp_fire && bridge_rsp_status != '0 |=> rsp_valid &&
            rsp_status == {1'b0, $past(bridge_rsp_status)} && rsp_failed_k_block == $past(current_k_r) &&
            rsp_completed_count == $past(completed_count_r));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && rsp_status == OK |-> rsp_completed_count == rsp_k_block_count);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && rsp_status != OK |-> rsp_d_fp32 == '0 && rsp_flags == '0 && !rsp_reader_corrected);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid &&
            $stable({rsp_job_tag, rsp_reduce_tag, rsp_tile_n, rsp_col, rsp_first_k_block, rsp_k_block_count,
                     rsp_failed_k_block, rsp_completed_count, rsp_status, rsp_reader_corrected, rsp_d_fp32, rsp_flags}));
    assert property (@(posedge clk) disable iff (reset)
        protocol_fault |=> protocol_fault);
`else
    wire [JOB_TAG_BITS+REDUCE_TAG_BITS+34:0] unused_bridge_identity =
        {bridge_rsp_job_tag, bridge_rsp_tile_tag, bridge_rsp_tile_n, bridge_rsp_k_block, bridge_rsp_col};
`endif
endmodule
