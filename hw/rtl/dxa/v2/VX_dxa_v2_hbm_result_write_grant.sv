// SPDX-License-Identifier: Apache-2.0

// Original one-job W-only grant ABI. The optional post-verify cleanup path
// exists in the common implementation but is disabled at this boundary.
module VX_dxa_v2_hbm_result_write_grant #(
    parameter integer ADDR_BITS = 25,
    localparam integer WINDOW_BITS = ADDR_BITS + 7
) (
    input wire clk,
    input wire reset,
    input wire source_launch,
    input wire [31:0] source_launch_epoch,
    input wire [63:0] source_window_base,
    input wire [63:0] source_window_end,
    input wire write_retired,
    input wire [31:0] write_retired_epoch,
    input wire independent_fault,

    input wire auth_valid,
    output wire auth_ready,
    input wire [31:0] auth_epoch,
    input wire [7:0] auth_tag,
    input wire [63:0] auth_base,
    input wire [63:0] auth_end,
    input wire cfg_terminal_allow,

    output wire cfg_valid,
    input wire cfg_ready,
    output wire cfg_enable,
    output wire cfg_allow_read,
    output wire cfg_allow_write,
    output wire [WINDOW_BITS-1:0] cfg_window_base,
    output wire [WINDOW_BITS-1:0] cfg_window_end,
    output wire [7:0] cfg_tag,
    input wire cfg_rsp_valid,
    output wire cfg_rsp_ready,
    input wire [7:0] cfg_rsp_tag,
    input wire [1:0] cfg_rsp_status,

    output wire auth_rsp_valid,
    input wire auth_rsp_ready,
    output wire [31:0] auth_rsp_epoch,
    output wire [7:0] auth_rsp_tag,
    output wire [1:0] auth_rsp_status,
    output wire auth_rsp_cfg_paid,
    output wire [1:0] auth_rsp_cfg_status,

    output wire dest_grant_live,
    output wire [31:0] dest_grant_epoch,
    output wire [63:0] dest_grant_base,
    output wire [63:0] dest_grant_end,
    output wire source_booked,
    output wire [31:0] booked_source_epoch,
    output wire [63:0] booked_source_base,
    output wire [63:0] booked_source_end,
    output wire grant_protocol_fault
);

    wire [3:0] unused_close;
    wire [31:0] unused_close_paid_epoch;
    wire [63:0] unused_close_paid_dest_base, unused_close_paid_dest_end;
    VX_dxa_v2_hbm_result_write_grant_core #(.ADDR_BITS(ADDR_BITS)) u_core (
        .clk, .reset, .source_launch, .source_launch_epoch, .source_window_base, .source_window_end,
        .write_retired, .write_retired_epoch, .independent_fault,
        .auth_valid, .auth_ready, .auth_epoch, .auth_tag, .auth_base, .auth_end, .cfg_terminal_allow,
        .cfg_valid, .cfg_ready, .cfg_enable, .cfg_allow_read, .cfg_allow_write,
        .cfg_window_base, .cfg_window_end, .cfg_tag, .cfg_rsp_valid, .cfg_rsp_ready, .cfg_rsp_tag, .cfg_rsp_status,
        .auth_rsp_valid, .auth_rsp_ready, .auth_rsp_epoch, .auth_rsp_tag, .auth_rsp_status,
        .auth_rsp_cfg_paid, .auth_rsp_cfg_status,
        .dest_grant_live, .dest_grant_epoch, .dest_grant_base, .dest_grant_end,
        .source_booked, .booked_source_epoch, .booked_source_base, .booked_source_end, .grant_protocol_fault,
        .close_valid(1'b0), .close_ready(unused_close[0]), .close_epoch(32'b0),
        .close_source_base(64'b0), .close_source_end(64'b0),
        .close_dest_base(64'b0), .close_dest_end(64'b0), .close_cfg_terminal_allow(1'b0),
        .close_busy(unused_close[1]), .close_cfg_pay(unused_close[2]), .close_complete(unused_close[3]),
        .close_paid_epoch(unused_close_paid_epoch),
        .close_paid_dest_base(unused_close_paid_dest_base), .close_paid_dest_end(unused_close_paid_dest_end)
    );
endmodule
