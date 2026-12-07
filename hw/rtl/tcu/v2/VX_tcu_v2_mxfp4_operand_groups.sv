// SPDX-License-Identifier: Apache-2.0
//
// A fixed MXFP4 layout seam: one K32 A row and one selected B column become
// four 8-lane raw operand groups. The caller couples a successful prefetch
// tile to its identity at the input handshake. No format decode, numeric
// conversion, accumulation or arithmetic retirement is performed here.
module VX_tcu_v2_mxfp4_operand_groups #(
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

    output wire group_valid,
    input wire group_ready,
    output logic [JOB_TAG_BITS-1:0] group_job_tag,
    output logic [TILE_TAG_BITS-1:0] group_tile_tag,
    output logic [15:0] group_tile_n,
    output logic [15:0] group_k_block,
    output logic [2:0] group_col,
    output logic [1:0] group_index,
    output wire group_last,
    output wire [63:0] group_a_raw,
    output wire [63:0] group_b_raw,
    output logic [7:0] group_scale_a,
    output logic [7:0] group_scale_b
);
    logic live_r;
    logic [127:0] a_r, b_r;
    assign tile_ready = !reset && !live_r;
    assign group_valid = !reset && live_r;
    assign group_last = group_valid && group_index == 2'd3;

`ifndef SYNTHESIS
    initial begin
        if (JOB_TAG_BITS < 1 || TILE_TAG_BITS < 1)
            $fatal(1, "VX_tcu_v2_mxfp4_operand_groups: tag widths must be positive");
    end
`endif

    // Each byte stores the earlier value in its low nibble. The FEDP uses one
    // byte per lane; the sign is part of the four-bit encoding, not
    // sign-extended. Only a transferred group shifts the source data.
    for (genvar i = 0; i < 8; ++i) begin : g_lanes
        assign group_a_raw[8*i +: 8] = group_valid ? {4'b0, a_r[4*i +: 4]} : '0;
        assign group_b_raw[8*i +: 8] = group_valid ? {4'b0, b_r[4*i +: 4]} : '0;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            live_r <= 1'b0;
            a_r <= '0;
            b_r <= '0;
            group_job_tag <= '0;
            group_tile_tag <= '0;
            group_tile_n <= '0;
            group_k_block <= '0;
            group_col <= '0;
            group_index <= '0;
            group_scale_a <= '0;
            group_scale_b <= '0;
        end else if (tile_valid && tile_ready) begin
            live_r <= 1'b1;
            a_r <= tile_a_packed;
            b_r <= tile_b_packed[tile_col];
            group_job_tag <= tile_job_tag;
            group_tile_tag <= tile_tag;
            group_tile_n <= tile_n;
            group_k_block <= tile_k_block;
            group_col <= tile_col;
            group_index <= '0;
            group_scale_a <= tile_scale_a;
            group_scale_b <= tile_scale_b[tile_col];
        end else if (group_valid && group_ready) begin
            if (group_last) begin
                // No same-edge refill. This result ends transport only;
                // the downstream FEDP may still have outputs outstanding.
                live_r <= 1'b0;
                group_index <= '0;
            end else begin
                a_r <= {32'b0, a_r[127:32]};
                b_r <= {32'b0, b_r[127:32]};
                group_index <= group_index + 2'd1;
            end
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        group_valid && !group_ready |=> group_valid &&
            $stable({group_job_tag, group_tile_tag, group_tile_n, group_k_block, group_col,
                     group_index, group_last, group_a_raw, group_b_raw, group_scale_a, group_scale_b}));
    assert property (@(posedge clk) disable iff (reset)
        tile_valid && tile_ready |=> group_valid && group_index == 2'd0);
    assert property (@(posedge clk) disable iff (reset)
        group_valid && group_ready && !group_last |=>
            group_valid && group_index == $past(group_index) + 2'd1);
    assert property (@(posedge clk) disable iff (reset)
        group_valid && group_ready && group_last |=> !group_valid && tile_ready);
`endif
endmodule
