// SPDX-License-Identifier: Apache-2.0
//
// One actual guarded zlib endpoint and one actual native controller.
// An external testbench supplies the two modeled PHY lanes. All added
// outputs observe this path; there is no injected source or extra gating.
module tb_de_zlib_guarded_source_top (
    input  wire                       clk,
    input  wire                       reset,
    input  wire                       cmd_valid,
    output wire                       cmd_ready,
    input  wire [7:0]                 cmd_tag,
    input  wire [31:0]                cmd_source_base,
    input  wire [31:0]                cmd_source_window_base,
    input  wire [31:0]                cmd_source_window_end,
    input  wire [31:0]                cmd_input_bytes,
    input  wire [31:0]                cmd_output_bytes,
    output wire                       out_valid,
    input  wire                       out_ready,
    output wire [7:0]                 out_data,
    output wire                       out_last,
    output wire                       rsp_valid,
    input  wire                       rsp_ready,
    output wire [7:0]                 rsp_tag,
    output wire [2:0]                 rsp_status,
    output wire [2:0]                 rsp_zlib_status,
    output wire [2:0]                 rsp_raw_error,
    output wire [31:0]                rsp_transferred_bytes,
    output wire                       rsp_source_corrected,
    output wire                       guard_protocol_fault,

    output wire [1:0]  phy_cmd_valid,
    input  wire [1:0]  phy_cmd_ready,
    output wire [2:0]            phy_cmd_op [2],
    output wire [2:0]  phy_cmd_bank [2],
    output wire [14:0]   phy_cmd_row [2],
    output wire [5:0]   phy_cmd_col [2],
    output wire [5:0] phy_cmd_token [2],
    output wire [575:0]  phy_cmd_wcode [2],
    input  wire [1:0]  phy_cpl_valid,
    output wire [1:0]  phy_cpl_ready,
    input  wire [5:0] phy_cpl_token [2],
    input  wire [575:0]  phy_cpl_rcode [2],
    input  wire [1:0]  phy_cpl_error,
    output wire [1:0]  refresh_overdue,
    output wire [1:0]  phy_protocol_fault,
    output wire                 backend_guard_protocol_fault,

    // Actual connected guard client 0.
    output wire           guard_req_valid,
    output wire           guard_req_ready,
    output wire [1:0]     guard_req_op,
    output wire [24:0]    guard_req_beat,
    output wire [7:0]     guard_req_tag,
    output wire [511:0]   guard_req_data,
    output wire [63:0]    guard_req_strobe,
    output wire           guard_rsp_valid,
    output wire           guard_rsp_ready,
    output wire [1:0]     guard_rsp_op,
    output wire [7:0]     guard_rsp_tag,
    output wire [511:0]   guard_rsp_data,
    output wire           guard_rsp_corrected,
    output wire           guard_rsp_error,
    output wire           guard_req_fire,
    output wire           guard_rsp_fire,
    output wire           owned_read_fire,

    // Actual native request offer and terminal, before PHY timing.
    output wire           native_req_valid,
    output wire           native_req_ready,
    output wire           native_req_write,
    output wire [24:0]    native_req_beat,
    output wire [7:0]     native_req_tag,
    output wire [511:0]   native_req_data,
    output wire           native_req_fire,
    output wire           native_rsp_valid,
    output wire           native_rsp_ready,
    output wire           native_rsp_write,
    output wire [7:0]     native_rsp_tag,
    output wire [511:0]   native_rsp_data,
    output wire           native_rsp_corrected,
    output wire           native_rsp_error,
    output wire           native_rsp_fire,

    // Actual accepted-address and returned-byte bridge side.
    output wire           byte_req_valid,
    output wire           byte_req_ready,
    output wire [31:0]    byte_req_addr,
    output wire [1:0]     byte_req_size,
    output wire           byte_req_fire,
    output wire           byte_rsp_valid,
    output wire           byte_rsp_ready,
    output wire [63:0]    byte_rsp_data,
    output wire           byte_rsp_corrected,
    output wire           byte_rsp_error,
    output wire           byte_rsp_fire,

    // Established ownership, feeder, and private abort reset.
    output wire           cmd_fire,
    output wire           read_pending,
    output wire           read_poison,
    output wire           source_failure,
    output wire           matched_source_failure,
    output wire           held_abort_output,
    output wire           private_reset,
    output wire           source_idle,
    output wire           feed_start,
    output wire           feed_active,
    output wire           feed_error,
    output wire [31:0]    feed_bytes_left,

    // Exact zlib member transfer boundary.
    output wire           zlib_req_valid,
    output wire           zlib_req_ready,
    output wire [31:0]    zlib_req_input_bytes,
    output wire [31:0]    zlib_req_output_bytes,
    output wire           zlib_in_valid,
    output wire           zlib_in_ready,
    output wire [7:0]     zlib_in_data,
    output wire           zlib_in_fire,
    output wire           zlib_out_valid,
    output wire           zlib_out_ready,
    output wire [7:0]     zlib_out_data,
    output wire           zlib_out_last,
    output wire           zlib_rsp_valid,
    output wire           zlib_rsp_ready,
    output wire [2:0]     zlib_rsp_status,
    output wire [2:0]     zlib_raw_error,

    // Exact frozen raw DEFLATE child boundary.
    output wire           raw_req_valid,
    output wire           raw_req_ready,
    output wire [31:0]    raw_req_input_bytes,
    output wire [31:0]    raw_req_output_bytes,
    output wire [1:0]     raw_req_codec,
    output wire           raw_in_valid,
    output wire           raw_in_ready,
    output wire [7:0]     raw_in_data,
    output wire           raw_in_fire,
    output wire           raw_out_valid,
    output wire           raw_out_ready,
    output wire [7:0]     raw_out_data,
    output wire           raw_out_last,
    output wire           raw_rsp_valid,
    output wire           raw_rsp_ready,
    output wire [2:0]     raw_rsp_error
);
    wire [0:0] g_req_valid;
    wire [0:0] g_req_ready;
    wire [1:0] g_req_op [1];
    wire [24:0] g_req_beat [1];
    wire [7:0] g_req_tag [1];
    wire [511:0] g_req_data [1];
    wire [63:0] g_req_strobe [1];
    wire [0:0] g_rsp_valid;
    wire [0:0] g_rsp_ready;
    wire [1:0] g_rsp_op [1];
    wire [7:0] g_rsp_tag [1];
    wire [511:0] g_rsp_data [1];
    wire [0:0] g_rsp_corrected;
    wire [0:0] g_rsp_error;

    VX_de_zlib_guarded_source #(.CLIENT_TAG_BITS(8)) u_source (
        .clk, .reset,
        .cmd_valid, .cmd_ready, .cmd_tag, .cmd_source_base, .cmd_source_window_base,
        .cmd_source_window_end, .cmd_input_bytes, .cmd_output_bytes,
        .guard_req_valid(g_req_valid[0]), .guard_req_ready(g_req_ready[0]),
        .guard_req_op(g_req_op[0]), .guard_req_beat(g_req_beat[0]), .guard_req_tag(g_req_tag[0]),
        .guard_req_data(g_req_data[0]), .guard_req_strobe(g_req_strobe[0]),
        .guard_rsp_valid(g_rsp_valid[0]), .guard_rsp_ready(g_rsp_ready[0]),
        .guard_rsp_op(g_rsp_op[0]), .guard_rsp_tag(g_rsp_tag[0]), .guard_rsp_data(g_rsp_data[0]),
        .guard_rsp_corrected(g_rsp_corrected[0]), .guard_rsp_error(g_rsp_error[0]),
        .out_valid, .out_ready, .out_data, .out_last,
        .rsp_valid, .rsp_ready, .rsp_tag, .rsp_status, .rsp_zlib_status, .rsp_raw_error,
        .rsp_transferred_bytes, .rsp_source_corrected, .guard_protocol_fault
    );

    VX_hbm3e_guarded_top #(
        .CLIENTS(1), .CHANNELS(2), .CLIENT_TAG_BITS(8), .NATIVE_TAG_BITS(8), .GUARD_DEPTH(8)
    ) u_guarded (
        .clk, .reset,
        .req_valid(g_req_valid), .req_ready(g_req_ready), .req_op(g_req_op),
        .req_beat(g_req_beat), .req_tag(g_req_tag), .req_data(g_req_data), .req_strobe(g_req_strobe),
        .rsp_valid(g_rsp_valid), .rsp_ready(g_rsp_ready), .rsp_op(g_rsp_op), .rsp_tag(g_rsp_tag),
        .rsp_data(g_rsp_data), .rsp_corrected(g_rsp_corrected), .rsp_error(g_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
        .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode,
        .phy_cpl_error, .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault(backend_guard_protocol_fault)
    );

    assign guard_req_valid = g_req_valid[0];
    assign guard_req_ready = g_req_ready[0];
    assign guard_req_op = g_req_op[0];
    assign guard_req_beat = g_req_beat[0];
    assign guard_req_tag = g_req_tag[0];
    assign guard_req_data = g_req_data[0];
    assign guard_req_strobe = g_req_strobe[0];
    assign guard_rsp_valid = g_rsp_valid[0];
    assign guard_rsp_ready = g_rsp_ready[0];
    assign guard_rsp_op = g_rsp_op[0];
    assign guard_rsp_tag = g_rsp_tag[0];
    assign guard_rsp_data = g_rsp_data[0];
    assign guard_rsp_corrected = g_rsp_corrected[0];
    assign guard_rsp_error = g_rsp_error[0];
    assign guard_req_fire = guard_req_valid && guard_req_ready;
    assign guard_rsp_fire = guard_rsp_valid && guard_rsp_ready;
    assign owned_read_fire = u_source.guard_response_fire;

    assign native_req_valid = u_guarded.native_req_valid;
    assign native_req_ready = u_guarded.native_req_ready;
    assign native_req_write = u_guarded.native_req_write;
    assign native_req_beat = u_guarded.native_req_beat;
    assign native_req_tag = u_guarded.native_req_tag;
    assign native_req_data = u_guarded.native_req_data;
    assign native_req_fire = native_req_valid && native_req_ready;
    assign native_rsp_valid = u_guarded.native_rsp_valid;
    assign native_rsp_ready = u_guarded.native_rsp_ready;
    assign native_rsp_write = u_guarded.native_rsp_write;
    assign native_rsp_tag = u_guarded.native_rsp_tag;
    assign native_rsp_data = u_guarded.native_rsp_data;
    assign native_rsp_corrected = u_guarded.native_rsp_corrected;
    assign native_rsp_error = u_guarded.native_rsp_error;
    assign native_rsp_fire = native_rsp_valid && native_rsp_ready;

    assign byte_req_valid = u_source.u_hbm_read.dxa_req_valid;
    assign byte_req_ready = u_source.u_hbm_read.dxa_req_ready;
    assign byte_req_addr = u_source.u_hbm_read.dxa_req_addr;
    assign byte_req_size = u_source.u_hbm_read.dxa_req_size;
    assign byte_req_fire = byte_req_valid && byte_req_ready;
    assign byte_rsp_valid = u_source.u_hbm_read.dxa_rsp_valid;
    assign byte_rsp_ready = u_source.u_hbm_read.dxa_rsp_ready;
    assign byte_rsp_data = u_source.u_hbm_read.dxa_rsp_data;
    assign byte_rsp_corrected = u_source.u_hbm_read.dxa_rsp_corrected;
    assign byte_rsp_error = u_source.u_hbm_read.dxa_rsp_error;
    assign byte_rsp_fire = byte_rsp_valid && byte_rsp_ready;

    assign cmd_fire = u_source.cmd_fire;
    assign read_pending = u_source.read_pending_r;
    assign read_poison = u_source.read_poison_r;
    assign source_failure = u_source.source_failure;
    assign matched_source_failure = u_source.matched_source_failure;
    assign held_abort_output = u_source.held_abort_output_r;
    assign private_reset = u_source.private_reset;
    assign source_idle = u_source.source_idle;
    assign feed_start = u_source.feed_start;
    assign feed_active = u_source.feed_active;
    assign feed_error = u_source.feed_error;
    assign feed_bytes_left = u_source.feed_bytes_left;

    assign zlib_req_valid = u_source.u_zlib.req_valid;
    assign zlib_req_ready = u_source.u_zlib.req_ready;
    assign zlib_req_input_bytes = u_source.u_zlib.req_input_bytes;
    assign zlib_req_output_bytes = u_source.u_zlib.req_output_bytes;
    assign zlib_in_valid = u_source.u_zlib.in_valid;
    assign zlib_in_ready = u_source.u_zlib.in_ready;
    assign zlib_in_data = u_source.u_zlib.in_data;
    assign zlib_in_fire = zlib_in_valid && zlib_in_ready;
    assign zlib_out_valid = u_source.u_zlib.out_valid;
    assign zlib_out_ready = u_source.u_zlib.out_ready;
    assign zlib_out_data = u_source.u_zlib.out_data;
    assign zlib_out_last = u_source.u_zlib.out_last;
    assign zlib_rsp_valid = u_source.u_zlib.rsp_valid;
    assign zlib_rsp_ready = u_source.u_zlib.rsp_ready;
    assign zlib_rsp_status = u_source.u_zlib.rsp_status;
    assign zlib_raw_error = u_source.u_zlib.rsp_raw_error;

    assign raw_req_valid = u_source.u_zlib.u_raw.req_valid;
    assign raw_req_ready = u_source.u_zlib.u_raw.req_ready;
    assign raw_req_input_bytes = u_source.u_zlib.u_raw.req_input_bytes;
    assign raw_req_output_bytes = u_source.u_zlib.u_raw.req_output_bytes;
    assign raw_req_codec = u_source.u_zlib.u_raw.req_codec;
    assign raw_in_valid = u_source.u_zlib.u_raw.in_valid;
    assign raw_in_ready = u_source.u_zlib.u_raw.in_ready;
    assign raw_in_data = u_source.u_zlib.u_raw.in_data;
    assign raw_in_fire = raw_in_valid && raw_in_ready;
    assign raw_out_valid = u_source.u_zlib.u_raw.out_valid;
    assign raw_out_ready = u_source.u_zlib.u_raw.out_ready;
    assign raw_out_data = u_source.u_zlib.u_raw.out_data;
    assign raw_out_last = u_source.u_zlib.u_raw.out_last;
    assign raw_rsp_valid = u_source.u_zlib.u_raw.rsp_valid;
    assign raw_rsp_ready = u_source.u_zlib.u_raw.rsp_ready;
    assign raw_rsp_error = u_source.u_zlib.u_raw.rsp_error;
endmodule
