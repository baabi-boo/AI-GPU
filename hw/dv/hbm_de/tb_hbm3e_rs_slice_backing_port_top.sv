// SPDX-License-Identifier: Apache-2.0
//
// Two explicitly scoped slice backing ports and the unchanged actual
// mounted RS service. Only the outer harness supplies the two PHY lanes.
module tb_hbm3e_rs_slice_backing_port_top (
    input wire clk,
    input wire reset,
    input  wire [1:0]   slice_req_valid,
    output wire [1:0]   slice_req_ready,
    input  wire [1:0]   slice_req_write,
    input  wire [7:0]   slice_req_id [2],
    input  wire [47:0]  slice_req_addr [2],
    input  wire [511:0] slice_req_data [2],
    input  wire [63:0]  slice_req_strobe [2],
    input  wire [7:0]   slice_req_partition [2],
    input  wire [1:0]   slice_req_poison,
    output wire [1:0]   slice_rsp_valid,
    input  wire [1:0]   slice_rsp_ready,
    output wire [7:0]   slice_rsp_id [2],
    output wire [47:0]  slice_rsp_addr [2],
    output wire [511:0] slice_rsp_data [2],
    output wire [1:0]   slice_rsp_error,
    output wire [1:0]   slice_rsp_poison,
    output wire [1:0]   slice_protocol_fault,
    output wire [1:0]   slice_req_fire, slice_rsp_fire, slice_fg_req_fire, slice_fg_rsp_fire, slice_fg_rsp_match,

    input  wire         media_format_valid,
    input  wire [1:0]   media_format,
    output wire         media_format_ready,
    output wire [1:0]   storage_format,
    output wire         media_open,
    output wire         media_format_fault,

    input  wire                       patrol_run_valid,
    output wire                       patrol_run_ready,
    input  wire [7:0]        patrol_run_tag,
    input  wire [31:0]                patrol_run_start_addr,
    input  wire [31:0]                patrol_run_end_addr,
    input  wire [25:0]     patrol_run_max_attempts,
    input  wire [31:0]                patrol_run_max_cycles,
    input  wire [15:0]                patrol_run_gap_cycles,
    input  wire                       foreground_busy,

    // The sole trusted controller may pause/resume the active run or stop it.
    // A bad tag/reserved op is consumed and diagnosed, never acted upon.
    input  wire                       patrol_ctrl_valid,
    output wire                       patrol_ctrl_ready,
    input  wire [7:0]        patrol_ctrl_tag,
    input  wire [1:0]                 patrol_ctrl_op,
    output wire                       patrol_busy,
    output wire                       patrol_paused,
    output wire                       patrol_control_fault,
    output wire                       patrol_protocol_fault,

    output wire                       patrol_rsp_valid,
    input  wire                       patrol_rsp_ready,
    output wire [7:0]        patrol_rsp_tag,
    output wire [2:0]                 patrol_rsp_status,
    output wire [31:0]                patrol_rsp_next_addr,
    output wire [25:0]     patrol_rsp_attempted,
    output wire [25:0]     patrol_rsp_clean,
    output wire [25:0]     patrol_rsp_repaired,
    output wire                       patrol_rsp_failed_valid,
    output wire [31:0]                patrol_rsp_failed_addr,
    output wire [2:0]                 patrol_rsp_port_status,
    output wire [31:0]                patrol_rsp_elapsed_cycles,

    output wire [1:0]   fg_req_valid,
    output wire [1:0]   fg_req_ready,
    output wire [1:0]   fg_req_write,
    output wire [24:0]  fg_req_beat [2],
    output wire [7:0]   fg_req_tag [2],
    output wire [511:0] fg_req_data [2],
    output wire [63:0]  fg_req_strobe [2],
    output wire [1:0]   fg_rsp_valid,
    output wire [1:0]   fg_rsp_ready,
    output wire [1:0]   fg_rsp_write,
    output wire [7:0]   fg_rsp_tag [2],
    output wire [511:0] fg_rsp_data [2],
    output wire [1:0]   fg_rsp_corrected,
    output wire [1:0]   fg_rsp_error,

    output wire [2:0]   guard_req_valid,
    output wire [2:0]   guard_req_ready,
    output wire [1:0]   guard_req_op [3],
    output wire [24:0]  guard_req_beat [3],
    output wire [7:0]   guard_req_tag [3],
    output wire [511:0] guard_req_data [3],
    output wire [63:0]  guard_req_strobe [3],
    output wire [2:0]   guard_rsp_valid,
    output wire [2:0]   guard_rsp_ready,
    output wire [1:0]   guard_rsp_op [3],
    output wire [7:0]   guard_rsp_tag [3],
    output wire [511:0] guard_rsp_data [3],
    output wire [2:0]   guard_rsp_corrected,
    output wire [2:0]   guard_rsp_error,

    output wire         patrol_port_cmd_valid,
    output wire         patrol_port_cmd_ready,
    output wire         patrol_port_rsp_valid,
    output wire         patrol_port_rsp_ready,
    output wire [31:0]  patrol_port_rsp_addr,
    output wire [2:0]   patrol_port_rsp_status,

    output wire [1:0]               phy_cmd_valid,
    input  wire [1:0]               phy_cmd_ready,
    output wire [2:0]               phy_cmd_op [2],
    output wire [2:0]               phy_cmd_bank [2],
    output wire [14:0]              phy_cmd_row [2],
    output wire [5:0]               phy_cmd_col [2],
    output wire [7:0]               phy_cmd_token [2],
    output wire [575:0]             phy_cmd_wcode [2],
    input  wire [1:0]               phy_cpl_valid,
    output wire [1:0]               phy_cpl_ready,
    input  wire [1:0]               phy_cpl_write,
    input  wire [7:0]               phy_cpl_token [2],
    input  wire [575:0]             phy_cpl_rcode [2],
    input  wire [1:0]               phy_cpl_error,
    output wire [1:0]               refresh_overdue,
    output wire [1:0]               phy_protocol_fault,
    output wire                     guard_protocol_fault,

    output wire         native_req_valid,
    output wire         native_req_ready,
    output wire         native_req_write,
    output wire [24:0]  native_req_beat,
    output wire [7:0]   native_req_tag,
    output wire [511:0] native_req_data,
    output wire         native_rsp_valid,
    output wire         native_rsp_ready,
    output wire         native_rsp_write,
    output wire [7:0]   native_rsp_tag,
    output wire [511:0] native_rsp_data,
    output wire         native_rsp_corrected,
    output wire         native_rsp_error
);
    VX_hbm3e_guarded_rs_patrol_service u_dut (
        .clk, .reset, .media_format_valid, .media_format, .media_format_ready,
        .storage_format, .media_open, .media_format_fault,
        .fg_req_valid, .fg_req_ready, .fg_req_write, .fg_req_beat, .fg_req_tag, .fg_req_data, .fg_req_strobe,
        .fg_rsp_valid, .fg_rsp_ready, .fg_rsp_write, .fg_rsp_tag, .fg_rsp_data, .fg_rsp_corrected, .fg_rsp_error,
        .foreground_busy, .patrol_run_valid, .patrol_run_ready, .patrol_run_tag,
        .patrol_run_start_addr, .patrol_run_end_addr, .patrol_run_max_attempts, .patrol_run_max_cycles,
        .patrol_run_gap_cycles, .patrol_ctrl_valid, .patrol_ctrl_ready, .patrol_ctrl_tag, .patrol_ctrl_op,
        .patrol_busy, .patrol_paused, .patrol_control_fault, .patrol_protocol_fault,
        .patrol_rsp_valid, .patrol_rsp_ready, .patrol_rsp_tag, .patrol_rsp_status, .patrol_rsp_next_addr,
        .patrol_rsp_attempted, .patrol_rsp_clean, .patrol_rsp_repaired, .patrol_rsp_failed_valid,
        .patrol_rsp_failed_addr, .patrol_rsp_port_status, .patrol_rsp_elapsed_cycles,
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
        .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_write,
        .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue, .phy_protocol_fault,
        .guard_protocol_fault
    );

    for (genvar p = 0; p < 2; ++p) begin : g_slice
        localparam [7:0] PARTITION_ID = (p == 0) ? 8'h32 : 8'ha9;
        localparam [47:0] BASE = (p == 0) ? 48'h5123b180 : 48'h5123b2c0;
        localparam [47:0] LIMIT = (p == 0) ? 48'h5123b2c0 : 48'h5123b3c0;
        VX_hbm3e_rs_slice_backing_port #(
            .PARTITION_BITS(8), .TRUSTED_PARTITION(PARTITION_ID), .WINDOW_BASE(BASE), .WINDOW_END(LIMIT)
        ) u_slice (
            .clk, .reset, .media_open,
            .slice_req_valid(slice_req_valid[p]), .slice_req_ready(slice_req_ready[p]),
            .slice_req_write(slice_req_write[p]), .slice_req_id(slice_req_id[p]),
            .slice_req_addr(slice_req_addr[p]), .slice_req_data(slice_req_data[p]),
            .slice_req_strobe(slice_req_strobe[p]), .slice_req_partition(slice_req_partition[p]),
            .slice_req_poison(slice_req_poison[p]),
            .slice_rsp_valid(slice_rsp_valid[p]), .slice_rsp_ready(slice_rsp_ready[p]),
            .slice_rsp_id(slice_rsp_id[p]), .slice_rsp_addr(slice_rsp_addr[p]),
            .slice_rsp_data(slice_rsp_data[p]), .slice_rsp_error(slice_rsp_error[p]),
            .slice_rsp_poison(slice_rsp_poison[p]), .protocol_fault(slice_protocol_fault[p]),
            .fg_req_valid(fg_req_valid[p]), .fg_req_ready(fg_req_ready[p]), .fg_req_write(fg_req_write[p]),
            .fg_req_beat(fg_req_beat[p]), .fg_req_tag(fg_req_tag[p]), .fg_req_data(fg_req_data[p]),
            .fg_req_strobe(fg_req_strobe[p]), .fg_rsp_valid(fg_rsp_valid[p]), .fg_rsp_ready(fg_rsp_ready[p]),
            .fg_rsp_write(fg_rsp_write[p]), .fg_rsp_tag(fg_rsp_tag[p]), .fg_rsp_data(fg_rsp_data[p]),
            .fg_rsp_corrected(fg_rsp_corrected[p]), .fg_rsp_error(fg_rsp_error[p])
        );
        assign slice_req_fire[p] = u_slice.slice_req_fire;
        assign slice_rsp_fire[p] = u_slice.slice_rsp_fire;
        assign slice_fg_req_fire[p] = u_slice.fg_req_fire;
        assign slice_fg_rsp_fire[p] = u_slice.fg_rsp_fire;
        assign slice_fg_rsp_match[p] = u_slice.fg_rsp_match;
    end

    assign guard_req_valid = u_dut.guard_req_valid;
    assign guard_req_ready = u_dut.guard_req_ready;
    assign guard_rsp_valid = u_dut.guard_rsp_valid;
    assign guard_rsp_ready = u_dut.guard_rsp_ready;
    assign guard_rsp_corrected = u_dut.guard_rsp_corrected;
    assign guard_rsp_error = u_dut.guard_rsp_error;
    for (genvar p = 0; p < 3; ++p) begin : g_guard_monitor
        assign guard_req_op[p] = u_dut.guard_req_op[p];
        assign guard_req_beat[p] = u_dut.guard_req_beat[p];
        assign guard_req_tag[p] = u_dut.guard_req_tag[p];
        assign guard_req_data[p] = u_dut.guard_req_data[p];
        assign guard_req_strobe[p] = u_dut.guard_req_strobe[p];
        assign guard_rsp_op[p] = u_dut.guard_rsp_op[p];
        assign guard_rsp_tag[p] = u_dut.guard_rsp_tag[p];
        assign guard_rsp_data[p] = u_dut.guard_rsp_data[p];
    end
    assign patrol_port_cmd_valid = u_dut.u_patrol.port_cmd_valid;
    assign patrol_port_cmd_ready = u_dut.u_patrol.port_cmd_ready;
    assign patrol_port_rsp_valid = u_dut.u_patrol.port_rsp_valid;
    assign patrol_port_rsp_ready = u_dut.u_patrol.port_rsp_ready;
    assign patrol_port_rsp_addr = u_dut.u_patrol.port_rsp_addr;
    assign patrol_port_rsp_status = u_dut.u_patrol.port_rsp_status;

    assign native_req_valid = u_dut.u_memory.native_req_valid;
    assign native_req_ready = u_dut.u_memory.native_req_ready;
    assign native_req_write = u_dut.u_memory.native_req_write;
    assign native_req_beat = u_dut.u_memory.native_req_beat;
    assign native_req_tag = u_dut.u_memory.native_req_tag;
    assign native_req_data = u_dut.u_memory.native_req_data;
    assign native_rsp_valid = u_dut.u_memory.native_rsp_valid;
    assign native_rsp_ready = u_dut.u_memory.native_rsp_ready;
    assign native_rsp_write = u_dut.u_memory.native_rsp_write;
    assign native_rsp_tag = u_dut.u_memory.native_rsp_tag;
    assign native_rsp_data = u_dut.u_memory.native_rsp_data;
    assign native_rsp_corrected = u_dut.u_memory.native_rsp_corrected;
    assign native_rsp_error = u_dut.u_memory.native_rsp_error;
endmodule
