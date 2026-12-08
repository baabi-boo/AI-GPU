// SPDX-License-Identifier: Apache-2.0
//
// Optional registered P2-record backing for a consumer that accepts one
// response for each request, including writes. This is not wired to the
// legacy posted-writeback/read-fill fabric. One exact guarded foreground
// client per slice preserves local identity without global tag rebasing.
module VX_hbm3e_banked_guarded_rs_p2_backing_top import VX_p2_coh_bridge_pkg::*; #(
    parameter integer NUM_SLICES = 2,
    parameter integer GUARD_DEPTH = 4,
    parameter logic [NUM_SLICES-1:0][2:0] TRUSTED_PARTITIONS = '0,
    parameter logic [NUM_SLICES-1:0][47:0] WINDOW_BASE = '0,
    parameter logic [NUM_SLICES-1:0][47:0] WINDOW_END = '0,
    localparam integer ALL_CLIENTS = NUM_SLICES + 4
) (
    input wire clk,
    input wire reset,

    input  p2_backing_mem_req_t [NUM_SLICES-1:0] mem_req_in,
    output wire [NUM_SLICES-1:0]                 mem_req_ready,
    output wire p2_backing_mem_rsp_t [NUM_SLICES-1:0] mem_rsp_out,
    input  wire [NUM_SLICES-1:0]                 mem_rsp_ready,
    output wire                                 windows_ok,
    output wire [NUM_SLICES-1:0]                 slice_protocol_fault,
    output wire [NUM_SLICES-1:0]                 slice_parked,

    input  wire                             media_format_valid,
    output wire                             media_format_ready,
    input  wire [1:0]                       media_format,
    output wire [1:0]                       storage_format,
    output wire                             media_open,
    output wire                             media_format_fault,

    // The separately trusted maintenance span uses the same four lane
    // guards. No slice request can originate a maintenance operation.
    input  wire [3:0]                       foreground_busy_hint,
    input  wire                             span_run_valid,
    output wire                             span_run_ready,
    input  wire [7:0]                       span_run_tag,
    input  wire [32:0]                      span_run_start_addr,
    input  wire [32:0]                      span_run_end_addr,
    input  wire [26:0]                      span_run_max_attempts,
    input  wire [31:0]                      span_run_max_lane_cycles,
    input  wire [15:0]                      span_run_gap_cycles,
    output wire                             span_busy,
    output wire                             span_protocol_fault,

    output wire                             span_rsp_valid,
    input  wire                             span_rsp_ready,
    output wire [7:0]                       span_rsp_tag,
    output wire [2:0]                       span_rsp_status,
    output wire [32:0]                      span_rsp_start_addr,
    output wire [32:0]                      span_rsp_end_addr,
    output wire [32:0]                      span_rsp_plan_end_addr,
    output wire [3:0]                       span_rsp_target_mask,
    output wire [3:0]                       span_rsp_launch_mask,
    output wire [3:0]                       span_rsp_receipt_mask,
    output wire [26:0]                      span_rsp_total_attempted,
    output wire [26:0]                      span_rsp_total_clean,
    output wire [26:0]                      span_rsp_total_repaired,
    output wire [2:0]                       span_rsp_lane_status [4],
    output wire [31:0]                      span_rsp_lane_next_addr [4],
    output wire [24:0]                      span_rsp_lane_attempted [4],
    output wire [24:0]                      span_rsp_lane_clean [4],
    output wire [24:0]                      span_rsp_lane_repaired [4],
    output wire [3:0]                       span_rsp_lane_failed_valid,
    output wire [31:0]                      span_rsp_lane_failed_addr [4],
    output wire [2:0]                       span_rsp_lane_port_status [4],
    output wire [31:0]                      span_rsp_lane_elapsed_cycles [4],

    output wire [3:0]                       phy_cmd_valid,
    input  wire [3:0]                       phy_cmd_ready,
    output wire [2:0]                       phy_cmd_op [4],
    output wire [2:0]                       phy_cmd_bank [4],
    output wire [14:0]                      phy_cmd_row [4],
    output wire [5:0]                       phy_cmd_col [4],
    output wire [7:0]                       phy_cmd_token [4],
    output wire [575:0]                     phy_cmd_wcode [4],
    input  wire [3:0]                       phy_cpl_valid,
    output wire [3:0]                       phy_cpl_ready,
    input  wire [3:0]                       phy_cpl_write,
    input  wire [7:0]                       phy_cpl_token [4],
    input  wire [575:0]                     phy_cpl_rcode [4],
    input  wire [3:0]                       phy_cpl_error,
    output wire [3:0]                       refresh_overdue,
    output wire [3:0]                       phy_protocol_fault,
    output wire                             guard_protocol_fault,
    output wire [3:0]                       lane_guard_protocol_fault,
    output wire [ALL_CLIENTS-1:0]           router_protocol_fault,
    output wire [3:0]                       patrol_protocol_fault
);
    localparam logic [48:0] PHYSICAL_END = 49'h1_0000_0000;
    localparam bit GEOMETRY_OK = (NUM_SLICES == 2 || NUM_SLICES == 4 || NUM_SLICES == 8)
        && VX_l2_moesi_pkg::L2_TXN_ID_W == 8 && VX_l2_moesi_pkg::L2_PA_W == 48
        && P2_MEM_DATA_W == 512 && $bits(p2_backing_mem_req_t) == 638
        && $bits(p2_backing_mem_rsp_t) == 571;
    if (!GEOMETRY_OK) begin : g_bad_slice_geometry
        initial $fatal(1, "VX_hbm3e_banked_guarded_rs_p2_backing_top: unsupported P2-record geometry");
    end

    // Validate the complete allocation at elaboration, before any slice
    // can accept a record. A correctly mounted medium alone cannot open
    // absent, overlapping, reversed or out-of-aperture windows.
    function automatic bit validate_windows();
        bit ok;
        ok = GEOMETRY_OK;
        for (int i = 0; i < NUM_SLICES; ++i) begin
            if (WINDOW_BASE[i][5:0] != 0 || WINDOW_END[i][5:0] != 0
                || WINDOW_BASE[i] >= WINDOW_END[i] || {1'b0, WINDOW_END[i]} > PHYSICAL_END)
                ok = 1'b0;
            for (int j = i + 1; j < NUM_SLICES; ++j) begin
                if (WINDOW_BASE[i] < WINDOW_END[j] && WINDOW_BASE[j] < WINDOW_END[i])
                    ok = 1'b0;
            end
        end
        return ok;
    endfunction
    localparam bit WINDOWS_OK = validate_windows();
    assign windows_ok = WINDOWS_OK;

    wire [NUM_SLICES-1:0] fg_req_valid, fg_req_ready, fg_req_write;
    wire [25:0] fg_req_beat [NUM_SLICES];
    wire [7:0] fg_req_tag [NUM_SLICES], fg_rsp_tag [NUM_SLICES];
    wire [511:0] fg_req_data [NUM_SLICES], fg_rsp_data [NUM_SLICES];
    wire [63:0] fg_req_strobe [NUM_SLICES];
    wire [NUM_SLICES-1:0] fg_rsp_valid, fg_rsp_ready, fg_rsp_write, fg_rsp_corrected, fg_rsp_error;

    for (genvar s = 0; s < NUM_SLICES; ++s) begin : g_slice
        wire port_ready;
        assign slice_parked[s] = slice_protocol_fault[s] || router_protocol_fault[s];
        // Only fresh record capture uses this qualifier. Old debt and a
        // held response remain the original slice's, even on a fault.
        // A lower valid cannot be an expected response to a fresh slot.
        wire ingress_open = media_open && WINDOWS_OK && !slice_parked[s] && !fg_rsp_valid[s];
        assign mem_req_ready[s] = ingress_open && port_ready;
        VX_hbm3e_rs_slice_backing_port_addr26 #(
            .PARTITION_BITS(3), .TRUSTED_PARTITION(TRUSTED_PARTITIONS[s]),
            .WINDOW_BASE(WINDOW_BASE[s]), .WINDOW_END(WINDOW_END[s])
        ) u_port (
            .clk, .reset, .media_open,
            .slice_req_valid(ingress_open && mem_req_in[s].valid),
            .slice_req_ready(port_ready), .slice_req_write(mem_req_in[s].is_write),
            .slice_req_id(mem_req_in[s].txn_id), .slice_req_addr(mem_req_in[s].addr),
            .slice_req_data(mem_req_in[s].wdata), .slice_req_strobe(mem_req_in[s].wstrb),
            .slice_req_partition(mem_req_in[s].mig_part_id), .slice_req_poison(mem_req_in[s].poison),
            .slice_rsp_valid(mem_rsp_out[s].valid), .slice_rsp_ready(mem_rsp_ready[s]),
            .slice_rsp_id(mem_rsp_out[s].txn_id), .slice_rsp_addr(mem_rsp_out[s].addr),
            .slice_rsp_data(mem_rsp_out[s].rdata), .slice_rsp_error(mem_rsp_out[s].err),
            .slice_rsp_poison(mem_rsp_out[s].poison),
            .fg_req_valid(fg_req_valid[s]), .fg_req_ready(fg_req_ready[s]), .fg_req_write(fg_req_write[s]),
            .fg_req_beat(fg_req_beat[s]), .fg_req_tag(fg_req_tag[s]), .fg_req_data(fg_req_data[s]),
            .fg_req_strobe(fg_req_strobe[s]), .fg_rsp_valid(fg_rsp_valid[s]), .fg_rsp_ready(fg_rsp_ready[s]),
            .fg_rsp_write(fg_rsp_write[s]), .fg_rsp_tag(fg_rsp_tag[s]), .fg_rsp_data(fg_rsp_data[s]),
            .fg_rsp_corrected(fg_rsp_corrected[s]), .fg_rsp_error(fg_rsp_error[s]),
            .protocol_fault(slice_protocol_fault[s])
        );

`ifndef SYNTHESIS
        // The frozen leaf enforces held stability and matching op/tag.
        // The outer record maps those payload fields individually.
        assert property (@(posedge clk) disable iff (reset)
            slice_parked[s] |-> !mem_req_ready[s]);
        assert property (@(posedge clk) disable iff (reset)
            mem_rsp_out[s].valid |-> mem_rsp_out[s].err == mem_rsp_out[s].poison
                && (!mem_rsp_out[s].err || mem_rsp_out[s].rdata == '0));
`endif
    end

    VX_hbm3e_banked_guarded_rs_span_service #(
        .FOREGROUND_CLIENTS(NUM_SLICES), .GUARD_DEPTH(GUARD_DEPTH)
    ) u_span (
        .clk, .reset, .media_format_valid, .media_format_ready, .media_format, .storage_format,
        .media_open, .media_format_fault,
        .fg_req_valid, .fg_req_ready, .fg_req_write, .fg_req_beat, .fg_req_tag, .fg_req_data, .fg_req_strobe,
        .fg_rsp_valid, .fg_rsp_ready, .fg_rsp_write, .fg_rsp_tag, .fg_rsp_data, .fg_rsp_corrected, .fg_rsp_error,
        .foreground_busy_hint,
        .span_run_valid, .span_run_ready, .span_run_tag, .span_run_start_addr, .span_run_end_addr,
        .span_run_max_attempts, .span_run_max_lane_cycles, .span_run_gap_cycles, .span_busy, .span_protocol_fault,
        .span_rsp_valid, .span_rsp_ready, .span_rsp_tag, .span_rsp_status, .span_rsp_start_addr, .span_rsp_end_addr,
        .span_rsp_plan_end_addr, .span_rsp_target_mask, .span_rsp_launch_mask, .span_rsp_receipt_mask,
        .span_rsp_total_attempted, .span_rsp_total_clean, .span_rsp_total_repaired, .span_rsp_lane_status,
        .span_rsp_lane_next_addr, .span_rsp_lane_attempted, .span_rsp_lane_clean, .span_rsp_lane_repaired,
        .span_rsp_lane_failed_valid, .span_rsp_lane_failed_addr, .span_rsp_lane_port_status, .span_rsp_lane_elapsed_cycles,
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col, .phy_cmd_token,
        .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_write, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error,
        .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault, .lane_guard_protocol_fault,
        .router_protocol_fault, .patrol_protocol_fault
    );

`ifndef SYNTHESIS
    assert property (@(posedge clk) disable iff (reset)
        (!media_open || !WINDOWS_OK) |-> mem_req_ready == '0 && fg_req_valid == '0);
`endif
endmodule
