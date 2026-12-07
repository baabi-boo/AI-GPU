// SPDX-License-Identifier: Apache-2.0
//
// Transparent DV view of the fixed-header gzip envelope and its unchanged raw decoder.
// The added ports observe actual child transfers, not a second data path.
module tb_de_gzip_top (
    input  wire        clk,
    input  wire        reset,

    input  wire        req_valid,
    output wire        req_ready,
    input  wire [31:0] req_input_bytes,
    input  wire [31:0] req_output_bytes,

    input  wire        in_valid,
    output wire        in_ready,
    input  wire [7:0]  in_data,

    output wire        out_valid,
    input  wire        out_ready,
    output wire [7:0]  out_data,
    output wire        out_last,

    output wire        rsp_valid,
    input  wire        rsp_ready,
    output wire [2:0]  rsp_status,
    output wire [2:0]  rsp_raw_error,

    output wire          raw_req_valid,
    output wire          raw_req_ready,
    output wire [31:0]   raw_req_input_bytes,
    output wire [31:0]   raw_req_output_bytes,
    output wire [1:0]    raw_req_codec,

    output wire          raw_in_valid,
    output wire          raw_in_ready,
    output wire          raw_in_fire,
    output wire [7:0]    raw_in_data,

    output wire          raw_out_valid,
    output wire          raw_out_ready,
    output wire [7:0]    raw_out_data,
    output wire          raw_out_last,

    output wire          raw_rsp_valid,
    output wire          raw_rsp_ready,
    output wire [2:0]    raw_rsp_error,
    output wire          trailer_fire,
    output wire [31:0]   frame_left,
    output wire [32:0]   accepted_out
);
    VX_de_gzip u_dut (
        .clk, .reset,
        .req_valid, .req_ready, .req_input_bytes, .req_output_bytes,
        .in_valid, .in_ready, .in_data,
        .out_valid, .out_ready, .out_data, .out_last,
        .rsp_valid, .rsp_ready, .rsp_status, .rsp_raw_error
    );

    assign raw_req_valid = u_dut.u_raw.req_valid;
    assign raw_req_ready = u_dut.u_raw.req_ready;
    assign raw_req_input_bytes = u_dut.u_raw.req_input_bytes;
    assign raw_req_output_bytes = u_dut.u_raw.req_output_bytes;
    assign raw_req_codec = u_dut.u_raw.req_codec;

    assign raw_in_valid = u_dut.u_raw.in_valid;
    assign raw_in_ready = u_dut.u_raw.in_ready;
    assign raw_in_fire = u_dut.u_raw.in_valid && u_dut.u_raw.in_ready;
    assign raw_in_data = u_dut.u_raw.in_data;

    assign raw_out_valid = u_dut.u_raw.out_valid;
    assign raw_out_ready = u_dut.u_raw.out_ready;
    assign raw_out_data = u_dut.u_raw.out_data;
    assign raw_out_last = u_dut.u_raw.out_last;

    assign raw_rsp_valid = u_dut.u_raw.rsp_valid;
    assign raw_rsp_ready = u_dut.u_raw.rsp_ready;
    assign raw_rsp_error = u_dut.u_raw.rsp_error;
    assign trailer_fire = u_dut.trailer_fire;
    assign frame_left = u_dut.frame_left_q;
    assign accepted_out = u_dut.accepted_out_q;
endmodule
