// SPDX-License-Identifier: Apache-2.0
//
// One opt-in MXFP4 K32 transport tile. This computes four sequential
// eight-lane FEDP operations with the previous *rounded* FP32 result as
// the next C. It is deliberately not a fused K32 operation or scheduler.
module VX_tcu_v2_mxfp4_serial_accum #(
    parameter int JOB_TAG_BITS = 8,
    parameter int TILE_TAG_BITS = 8
) (
    input wire clk,
    input wire reset,

    input wire tile_valid,
    output wire tile_ready,
    input wire [JOB_TAG_BITS-1:0] tile_job_tag,
    input wire [TILE_TAG_BITS-1:0] tile_tag,
    input wire [15:0] tile_n,
    input wire [15:0] tile_k_block,
    input wire [2:0] tile_col,
    input wire [127:0] tile_a_packed,
    input wire [7:0][127:0] tile_b_packed,
    input wire [7:0] tile_scale_a,
    input wire [7:0][7:0] tile_scale_b,
    input wire [31:0] tile_c_fp32,

    output wire rsp_valid,
    input wire rsp_ready,
    output logic [JOB_TAG_BITS-1:0] rsp_job_tag,
    output logic [TILE_TAG_BITS-1:0] rsp_tile_tag,
    output logic [15:0] rsp_tile_n,
    output logic [15:0] rsp_k_block,
    output logic [2:0] rsp_col,
    output wire [31:0] rsp_d_fp32,
    output wire [4:0] rsp_flags
);
    import VX_tcu_v2_pkg::*;

    typedef enum logic [1:0] {IDLE, SEND, WAIT_RESULT, HELD} state_t;
    state_t state_r;
    logic [1:0] index_r;
    logic [31:0] accum_r;
    logic [4:0] flags_r;

    wire group_tile_ready, group_valid, group_ready, group_last;
    wire [1:0] group_index;
    wire [63:0] group_a_raw, group_b_raw;
    wire [7:0] group_scale_a, group_scale_b;
    // The grouping leaf holds the same launch identity. The response owns
    // its own copy from acceptance, not the group's invalid-cycle outputs.
    wire [JOB_TAG_BITS-1:0] unused_group_job_tag;
    wire [TILE_TAG_BITS-1:0] unused_group_tile_tag;
    wire [15:0] unused_group_tile_n, unused_group_k_block;
    wire [2:0] unused_group_col;

    wire fedp_valid_in, fedp_ready_in, fedp_valid_out, fedp_ready_out;
    wire [31:0] fedp_d_fp32;
    tcu_v2_fp_flags_t fedp_flags;
    wire group_fire = fedp_valid_in && fedp_ready_in;
    wire fedp_fire = fedp_valid_out && fedp_ready_out;

    wire tile_open = !reset && state_r == IDLE;
    assign tile_ready = tile_open && group_tile_ready;
    wire tile_fire = tile_valid && tile_ready;
    assign rsp_valid = !reset && state_r == HELD;
    assign rsp_d_fp32 = rsp_valid ? accum_r : '0;
    assign rsp_flags = rsp_valid ? flags_r : '0;

    assign fedp_valid_in = !reset && state_r == SEND && group_valid;
    assign group_ready = !reset && state_r == SEND && fedp_ready_in;
    assign fedp_ready_out = !reset && state_r == WAIT_RESULT;

    VX_tcu_v2_mxfp4_operand_groups #(.JOB_TAG_BITS(JOB_TAG_BITS), .TILE_TAG_BITS(TILE_TAG_BITS)) u_groups (
        .clk, .reset,
        .tile_valid(tile_valid && tile_open), .tile_ready(group_tile_ready),
        .tile_job_tag, .tile_tag, .tile_n, .tile_k_block, .tile_col, .tile_a_packed, .tile_b_packed,
        .tile_scale_a, .tile_scale_b,
        .group_valid, .group_ready, .group_job_tag(unused_group_job_tag),
        .group_tile_tag(unused_group_tile_tag), .group_tile_n(unused_group_tile_n),
        .group_k_block(unused_group_k_block), .group_col(unused_group_col), .group_index, .group_last,
        .group_a_raw, .group_b_raw, .group_scale_a, .group_scale_b
    );

    VX_tcu_v2_fp4_fp6_fedp_unit #(.LANES(8)) u_fedp (
        .clk, .reset, .valid_in(fedp_valid_in), .ready_in(fedp_ready_in),
        .fmt_a(TCU_V2_FMT_MXFP4_E2M1), .fmt_b(TCU_V2_FMT_MXFP4_E2M1),
        .scale_fmt(TCU_V2_SCALE_UE8M0), .rm(TCU_V2_RM_RNE),
        .a_raw(group_a_raw), .b_raw(group_b_raw), .scale_a_raw(group_scale_a), .scale_b_raw(group_scale_b),
        .c_fp32(accum_r), .accum_en(1'b1),
        .valid_out(fedp_valid_out), .ready_out(fedp_ready_out), .d_fp32(fedp_d_fp32), .flags_out(fedp_flags)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            state_r <= IDLE;
            index_r <= '0;
            accum_r <= '0;
            flags_r <= '0;
            rsp_job_tag <= '0;
            rsp_tile_tag <= '0;
            rsp_tile_n <= '0;
            rsp_k_block <= '0;
            rsp_col <= '0;
        end else begin
            case (state_r)
                IDLE: if (tile_fire) begin
                    accum_r <= tile_c_fp32;
                    flags_r <= '0;
                    index_r <= '0;
                    rsp_job_tag <= tile_job_tag;
                    rsp_tile_tag <= tile_tag;
                    rsp_tile_n <= tile_n;
                    rsp_k_block <= tile_k_block;
                    rsp_col <= tile_col;
                    state_r <= SEND;
                end
                SEND: if (group_fire)
                    state_r <= WAIT_RESULT;
                WAIT_RESULT: if (fedp_fire) begin
                    // Use only the accepted arithmetic response. This keeps
                    // one group outstanding even though the FEDP can pipeline.
                    accum_r <= fedp_d_fp32;
                    flags_r <= flags_r | 5'(fedp_flags); // {nv,dz,of,uf,nx}
                    if (index_r == 2'd3) begin
                        state_r <= HELD;
                    end else begin
                        index_r <= index_r + 2'd1;
                        state_r <= SEND;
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
        group_fire |-> group_index == index_r && group_last == (index_r == 2'd3) &&
            {unused_group_job_tag, unused_group_tile_tag, unused_group_tile_n, unused_group_k_block,
             unused_group_col} == {rsp_job_tag, rsp_tile_tag, rsp_tile_n, rsp_k_block, rsp_col});
    assert property (@(posedge clk) disable iff (reset)
        state_r == WAIT_RESULT && !fedp_fire |=> $stable({accum_r, flags_r, index_r}));
    assert property (@(posedge clk) disable iff (reset)
        $rose(rsp_valid) |-> $past(fedp_fire && index_r == 2'd3));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid &&
            $stable({rsp_job_tag, rsp_tile_tag, rsp_tile_n, rsp_k_block, rsp_col, rsp_d_fp32, rsp_flags}));
`else
    // Ordering is checked with ASSERTIONS; the datapath uses its own
    // returned-group counter so it does not rely on invalid metadata.
    wire [2:0] unused_group_sequence = {group_index, group_last};
`endif
endmodule
