// SPDX-License-Identifier: Apache-2.0
// Test-only opt-in AF4S publisher: the five clients share the existing
// guard, native controller, and two modeled PHY ports. Taps are passive.
module tb_de_fp4_b_publish_multishape_guarded_top (
    input  wire        clk,
    input  wire        reset,
    input  wire        cmd_valid,
    output wire        cmd_ready,
    input  wire [7:0]  cmd_tag,
    input  wire [15:0] cmd_n_columns,
    input  wire [15:0] cmd_logical_k,
    input  wire [30:0] cmd_source_base,
    input  wire [31:0] cmd_input_bytes,
    input  wire [30:0] cmd_b_base,
    input  wire [31:0] cmd_b_capacity,
    input  wire [30:0] cmd_raw_scale_base,
    input  wire [31:0] cmd_raw_scale_capacity,
    input  wire [30:0] cmd_mx_b_base,
    input  wire [31:0] cmd_mx_b_capacity,
    output wire        rsp_valid,
    input  wire        rsp_ready,
    output wire [7:0]  rsp_tag,
    output wire [3:0]  rsp_error,
    output wire        rsp_publish,
    output wire [7:0]  rsp_layout_version,
    output wire [30:0] rsp_b_base,
    output wire [31:0] rsp_b_bytes,
    output wire [30:0] rsp_mx_b_base,
    output wire [31:0] rsp_mx_b_bytes,
    output wire        rsp_read_corrected,

    output wire [4:0]  mon_guard_offer,
    output wire [4:0]  mon_guard_accept,
    output wire [4:0]  mon_guard_retire,
    output wire [4:0]  mon_guard_error,
    output wire [4:0]  mon_guard_corrected,
    output wire [1:0]  mon_req_op [5],
    output wire [24:0] mon_req_beat [5],
    output wire [6:0]  mon_req_tag [5],
    output wire [511:0] mon_req_data [5],
    output wire [63:0] mon_req_strobe [5],
    output wire [1:0]  mon_rsp_op [5],
    output wire [6:0]  mon_rsp_tag [5],
    output wire [511:0] mon_rsp_data [5],

    output wire [1:0]   phy_cmd_valid,
    input  wire [1:0]   phy_cmd_ready,
    output wire [2:0]   phy_cmd_op [2],
    output wire [2:0]   phy_cmd_bank [2],
    output wire [14:0]  phy_cmd_row [2],
    output wire [5:0]   phy_cmd_col [2],
    output wire [5:0]   phy_cmd_token [2],
    output wire [575:0] phy_cmd_wcode [2],
    input  wire [1:0]   phy_cpl_valid,
    output wire [1:0]   phy_cpl_ready,
    input  wire [5:0]   phy_cpl_token [2],
    input  wire [575:0] phy_cpl_rcode [2],
    input  wire [1:0]   phy_cpl_error,
    output wire [1:0]   refresh_overdue,
    output wire [1:0]   phy_protocol_fault,
    output wire         guard_protocol_fault
);
    wire [4:0] req_ready, client_rsp_valid, client_rsp_ready, client_rsp_corrected, client_rsp_error;
    assign mon_guard_accept = mon_guard_offer & req_ready;
    assign mon_guard_retire = client_rsp_valid & client_rsp_ready;
    assign mon_guard_error = client_rsp_error & mon_guard_retire;
    assign mon_guard_corrected = client_rsp_corrected & mon_guard_retire;

    VX_de_fp4_b_publish #(.CLIENT_TAG_BITS(7), .ENABLE_MULTI_SHAPE(1'b1)) u_publish (
        .clk, .reset, .cmd_valid, .cmd_ready, .cmd_tag, .cmd_n_columns, .cmd_logical_k,
        .cmd_source_base, .cmd_input_bytes, .cmd_b_base, .cmd_b_capacity,
        .cmd_raw_scale_base, .cmd_raw_scale_capacity, .cmd_mx_b_base, .cmd_mx_b_capacity,
        .rsp_valid, .rsp_ready, .rsp_tag, .rsp_error, .rsp_publish, .rsp_layout_version,
        .rsp_b_base, .rsp_b_bytes, .rsp_mx_b_base, .rsp_mx_b_bytes, .rsp_read_corrected,
        .guard_req_valid(mon_guard_offer), .guard_req_ready(req_ready), .guard_req_op(mon_req_op),
        .guard_req_beat(mon_req_beat), .guard_req_tag(mon_req_tag), .guard_req_data(mon_req_data),
        .guard_req_strobe(mon_req_strobe), .guard_rsp_valid(client_rsp_valid), .guard_rsp_ready(client_rsp_ready),
        .guard_rsp_op(mon_rsp_op), .guard_rsp_tag(mon_rsp_tag), .guard_rsp_data(mon_rsp_data),
        .guard_rsp_corrected(client_rsp_corrected), .guard_rsp_error(client_rsp_error)
    );

    VX_hbm3e_guarded_top #(.CLIENTS(5), .CLIENT_TAG_BITS(7), .NATIVE_TAG_BITS(8)) u_guarded (
        .clk, .reset, .req_valid(mon_guard_offer), .req_ready, .req_op(mon_req_op), .req_beat(mon_req_beat),
        .req_tag(mon_req_tag), .req_data(mon_req_data), .req_strobe(mon_req_strobe),
        .rsp_valid(client_rsp_valid), .rsp_ready(client_rsp_ready), .rsp_op(mon_rsp_op),
        .rsp_tag(mon_rsp_tag), .rsp_data(mon_rsp_data), .rsp_corrected(client_rsp_corrected), .rsp_error(client_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode,
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error,
        .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault
    );
endmodule
