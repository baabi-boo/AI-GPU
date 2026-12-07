// SPDX-License-Identifier: Apache-2.0
//
// Read one project-native A record for an accepted scalar K-tile pull.
// Bind the lease observations to the same actual publisher/reader launch
// and release edges, and qualify lease_b_usable from the real B lease.
// The caller provisions a disjoint immutable A interval. This source
// does not allocate, populate, or check that interval for overlap.
//
// A 32-byte record contains 16 little-endian packed FP4 bytes, one
// opaque scale byte, and 15 zero bytes. The dedicated guard issues one
// full 64-byte read and only the selected record may reach the caller.
module VX_tcu_v2_mxfp4_guarded_a_source #(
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
    input wire [15:0] lease_launch_logical_k,
    input wire [BYTE_ADDR_BITS-1:0] lease_launch_a_base,
    input wire lease_b_usable,
    input wire lease_release_fire,
    output wire lease_release_allow,

    input wire a_req_valid,
    output wire a_req_ready,
    input wire [JOB_TAG_BITS-1:0] a_req_job_tag,
    input wire [REDUCE_TAG_BITS-1:0] a_req_reduce_tag,
    input wire [15:0] a_req_k_block,
    output wire a_rsp_valid,
    input wire a_rsp_ready,
    output wire [JOB_TAG_BITS-1:0] a_rsp_job_tag,
    output wire [REDUCE_TAG_BITS-1:0] a_rsp_reduce_tag,
    output wire [15:0] a_rsp_k_block,
    output wire [127:0] a_rsp_packed,
    output wire [7:0] a_rsp_scale,
    output wire a_rsp_error,
    output wire [2:0] a_rsp_status,
    // Transport diagnostic for the consumed guard beat, not a B correction
    // or an arithmetic flag. It is zero on every unsuccessful A reply.
    output wire a_rsp_corrected,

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
    input wire [511:0] guard_rsp_data,
    input wire guard_rsp_corrected,
    input wire guard_rsp_error,

    output logic protocol_fault
);
    localparam logic [2:0] OK = 3'd0, NO_LEASE = 3'd1, BAD_GEOMETRY = 3'd2,
                           BAD_REQUEST = 3'd3, READ_ERROR = 3'd4, BAD_PADDING = 3'd5,
                           PROTOCOL_ERROR = 3'd6;
    localparam logic [1:0] READ = 2'b00;
    // Full 16-bit K times 32 plus the byte base must fit even on an
    // invalid request or when modeling a very small native aperture.
    localparam int WIDE = (BYTE_ADDR_BITS > 21 ? BYTE_ADDR_BITS : 21) + 1;
    localparam logic [WIDE-1:0] APERTURE_END = WIDE'(1) << BYTE_ADDR_BITS;
    typedef enum logic [1:0] {IDLE, SEND, WAIT_RSP, HELD} state_t;
    state_t state_r;

    logic lease_context_r, lease_geometry_r;
    logic [JOB_TAG_BITS-1:0] lease_tag_r;
    logic [10:0] lease_blocks_r;
    logic [BYTE_ADDR_BITS-1:0] lease_base_r;
    logic [WIDE-1:0] lease_end_r;

    logic [JOB_TAG_BITS-1:0] owner_job_r;
    logic [REDUCE_TAG_BITS-1:0] owner_reduce_r;
    logic [15:0] owner_k_r;
    logic [NATIVE_ADDR_BITS-1:0] read_beat_r;
    logic read_high_r;
    logic [CLIENT_TAG_BITS-1:0] held_token_r, next_token_r;
    logic [127:0] packed_r;
    logic [7:0] scale_r;
    logic [2:0] status_r;
    logic corrected_r, poisoned_r;

    wire idle = !reset && state_r == IDLE;
    assign lease_launch_ready = idle && !lease_context_r && !lease_release_fire;
    assign lease_release_allow = idle && lease_context_r;
    wire owned_launch = lease_launch_fire && lease_launch_ready;
    wire owned_release = lease_release_fire && lease_release_allow;
    assign a_req_ready = idle && !lease_launch_fire && !lease_release_fire;
    wire a_req_fire = a_req_valid && a_req_ready;

    wire [10:0] launch_blocks = lease_launch_logical_k[15:5];
    wire [WIDE-1:0] launch_end = WIDE'(lease_launch_a_base) + (WIDE'(launch_blocks) << 5);
    wire launch_geometry_ok = lease_launch_a_base[4:0] == '0 &&
                              lease_launch_logical_k[4:0] == '0 &&
                              launch_blocks != '0 && launch_blocks <= 11'd128 &&
                              launch_end <= APERTURE_END;
    wire [WIDE-1:0] request_address = WIDE'(lease_base_r) + (WIDE'(a_req_k_block) << 5);
    wire [WIDE-1:0] request_end = request_address + WIDE'(32);
    wire request_ok = a_req_job_tag == lease_tag_r &&
                      a_req_k_block < 16'(lease_blocks_r) && request_end <= lease_end_r;
    wire usable_lease = lease_context_r && lease_b_usable;
    wire lookup_ok = usable_lease && lease_geometry_r && request_ok;

    assign guard_req_valid = !reset && state_r == SEND;
    assign guard_req_op = READ;
    assign guard_req_beat = read_beat_r;
    assign guard_req_tag = held_token_r;
    assign guard_req_data = '0;
    assign guard_req_strobe = '0;
    wire guard_req_fire = guard_req_valid && guard_req_ready;

    // The guard echoes op and client token, not the beat address. An
    // unmatched response cannot pay live debt; token wrap is not an epoch.
    assign guard_rsp_ready = !reset;
    wire guard_echo = guard_rsp_valid && guard_rsp_ready;
    wire matched_read = state_r == WAIT_RSP && guard_rsp_op == READ && guard_rsp_tag == held_token_r;
    wire [255:0] selected_record = read_high_r ? guard_rsp_data[511:256] : guard_rsp_data[255:0];
    wire padding_ok = selected_record[255:136] == '0;

    assign a_rsp_valid = !reset && state_r == HELD;
    wire payload_valid = a_rsp_valid && status_r == OK;
    assign a_rsp_job_tag = a_rsp_valid ? owner_job_r : '0;
    assign a_rsp_reduce_tag = a_rsp_valid ? owner_reduce_r : '0;
    assign a_rsp_k_block = a_rsp_valid ? owner_k_r : '0;
    assign a_rsp_status = a_rsp_valid ? status_r : OK;
    assign a_rsp_error = a_rsp_valid && status_r != OK;
    assign a_rsp_packed = payload_valid ? packed_r : '0;
    assign a_rsp_scale = payload_valid ? scale_r : '0;
    assign a_rsp_corrected = payload_valid && corrected_r;

`ifndef SYNTHESIS
    initial begin
        if (JOB_TAG_BITS < 1 || REDUCE_TAG_BITS < 1 || NATIVE_ADDR_BITS < 1 || CLIENT_TAG_BITS < 1)
            $fatal(1, "VX_tcu_v2_mxfp4_guarded_a_source: unsupported address or tag width");
    end
`endif

    always_ff @(posedge clk) begin
        if (reset) begin
            state_r <= IDLE;
            lease_context_r <= 1'b0;
            lease_geometry_r <= 1'b0;
            lease_tag_r <= '0;
            lease_blocks_r <= '0;
            lease_base_r <= '0;
            lease_end_r <= '0;
            owner_job_r <= '0;
            owner_reduce_r <= '0;
            owner_k_r <= '0;
            read_beat_r <= '0;
            read_high_r <= 1'b0;
            held_token_r <= '0;
            next_token_r <= '0;
            packed_r <= '0;
            scale_r <= '0;
            status_r <= OK;
            corrected_r <= 1'b0;
            poisoned_r <= 1'b0;
            protocol_fault <= 1'b0;
        end else begin
            if (owned_release) begin
                lease_context_r <= 1'b0;
                lease_geometry_r <= 1'b0;
                lease_tag_r <= '0;
                lease_blocks_r <= '0;
                lease_base_r <= '0;
                lease_end_r <= '0;
            end else if (owned_launch) begin
                lease_context_r <= 1'b1;
                lease_geometry_r <= launch_geometry_ok;
                lease_tag_r <= lease_launch_tag;
                lease_blocks_r <= launch_geometry_ok ? launch_blocks : '0;
                lease_base_r <= launch_geometry_ok ? lease_launch_a_base : '0;
                lease_end_r <= launch_geometry_ok ? launch_end : '0;
            end

            if ((lease_launch_fire && !owned_launch) || (lease_release_fire && !owned_release) ||
                (guard_echo && !matched_read))
                protocol_fault <= 1'b1;

            case (state_r)
                IDLE: if (a_req_fire) begin
                    owner_job_r <= a_req_job_tag;
                    owner_reduce_r <= a_req_reduce_tag;
                    owner_k_r <= a_req_k_block;
                    packed_r <= '0;
                    scale_r <= '0;
                    corrected_r <= 1'b0;
                    poisoned_r <= lookup_ok && guard_echo;
                    if (!usable_lease) begin
                        status_r <= NO_LEASE;
                        state_r <= HELD;
                    end else if (!lease_geometry_r) begin
                        status_r <= BAD_GEOMETRY;
                        state_r <= HELD;
                    end else if (!request_ok) begin
                        status_r <= BAD_REQUEST;
                        state_r <= HELD;
                    end else begin
                        read_beat_r <= request_address[BYTE_ADDR_BITS-1:6];
                        read_high_r <= request_address[5];
                        held_token_r <= next_token_r;
                        status_r <= OK;
                        state_r <= SEND;
                    end
                end
                SEND: begin
                    if (guard_echo)
                        poisoned_r <= 1'b1;
                    if (guard_req_fire) begin
                        next_token_r <= next_token_r + CLIENT_TAG_BITS'(1);
                        state_r <= WAIT_RSP;
                    end
                end
                WAIT_RSP: if (guard_echo) begin
                    if (!matched_read) begin
                        poisoned_r <= 1'b1;
                    end else begin
                        if (poisoned_r)
                            status_r <= PROTOCOL_ERROR;
                        else if (guard_rsp_error)
                            status_r <= READ_ERROR;
                        else if (!padding_ok)
                            status_r <= BAD_PADDING;
                        else begin
                            packed_r <= selected_record[127:0];
                            scale_r <= selected_record[135:128];
                            corrected_r <= guard_rsp_corrected;
                        end
                        state_r <= HELD;
                    end
                end
                HELD: if (a_rsp_ready)
                    state_r <= IDLE;
                default: state_r <= IDLE;
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        (lease_launch_fire || lease_release_fire) |-> !a_req_fire);
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && !guard_req_ready |=> guard_req_valid &&
            $stable({guard_req_op, guard_req_beat, guard_req_tag, guard_req_data, guard_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_fire |=> next_token_r == $past(next_token_r) + CLIENT_TAG_BITS'(1));
    assert property (@(posedge clk) disable iff (reset)
        !guard_req_fire |=> $stable(next_token_r));
    assert property (@(posedge clk) disable iff (reset)
        a_req_fire && !lookup_ok |=> a_rsp_valid && a_rsp_error && !guard_req_valid);
    assert property (@(posedge clk) disable iff (reset)
        a_req_fire && lookup_ok && guard_echo |=> state_r == SEND && poisoned_r && !a_rsp_valid);
    assert property (@(posedge clk) disable iff (reset)
        state_r == WAIT_RSP && guard_echo && !matched_read |=> state_r == WAIT_RSP && poisoned_r);
    assert property (@(posedge clk) disable iff (reset)
        $rose(a_rsp_valid) && !a_rsp_error |->
            $past(matched_read && guard_echo && !poisoned_r && !guard_rsp_error && padding_ok));
    assert property (@(posedge clk) disable iff (reset)
        a_rsp_valid && a_rsp_error |-> a_rsp_packed == '0 && a_rsp_scale == '0 && !a_rsp_corrected);
    assert property (@(posedge clk) disable iff (reset)
        a_rsp_valid && !a_rsp_ready |=> a_rsp_valid &&
            $stable({a_rsp_job_tag, a_rsp_reduce_tag, a_rsp_k_block, a_rsp_packed, a_rsp_scale,
                     a_rsp_status, a_rsp_error, a_rsp_corrected}));
    assert property (@(posedge clk) disable iff (reset)
        protocol_fault |=> protocol_fault);
`endif
endmodule
