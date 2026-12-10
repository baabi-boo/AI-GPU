// SPDX-License-Identifier: Apache-2.0
// P229 two-image rearm through the unchanged guard, controller, SECDED and PHY.
module tb_hbm3e_guarded_boot_rearm_native #(
    parameter logic [2:0][31:0] WINDOW_BASE = {32'hc0,32'h80,32'h40},
    parameter logic [2:0][31:0] WINDOW_END  = {32'h100,32'hc0,32'h80}
) (
    input wire clk, reset, transport_ready, transport_fault,
    input wire rearm_valid, lower_idle,
    input wire [31:0] rearm_retired_id,
    output wire rearm_ready,
    input wire boot_start_valid,
    output wire boot_start_ready,
    input wire [31:0] boot_start_id,
    input wire boot_data_valid,
    output wire boot_data_ready,
    input wire [31:0] boot_data_id, boot_data_addr,
    input wire [511:0] boot_data,
    output wire [31:0] boot_next_addr,
    output wire boot_rsp_valid,
    input wire boot_rsp_ready,
    output wire [31:0] boot_rsp_id,
    output wire [3:0] boot_rsp_status,
    output wire [7:0] boot_rsp_committed_beats, boot_rsp_verified_beats,
    output wire boot_rsp_fault_addr_valid,
    output wire [31:0] boot_rsp_fault_addr,
    output wire boot_mount_fire, boot_mounted, boot_quarantined, boot_protocol_fault, boot_guard_active,

    input wire guard_request_allow, guard_return_allow,
    input wire extra_valid,
    input wire [1:0] extra_op,
    input wire [7:0] extra_tag,
    output wire extra_fire,
    output wire mem_req_valid, mem_req_ready,
    output wire [1:0] mem_req_op,
    output wire [24:0] mem_req_beat,
    output wire [7:0] mem_req_tag,
    output wire [511:0] mem_req_data,
    output wire [63:0] mem_req_strobe,
    output wire real_rsp_valid, real_rsp_ready, real_rsp_corrected, real_rsp_error,
    output wire [1:0] real_rsp_op,
    output wire [7:0] real_rsp_tag,
    output wire [511:0] real_rsp_data,

    output wire native_req_valid, native_req_ready, native_req_write,
    output wire [24:0] native_req_beat,
    output wire [7:0] native_req_tag,
    output wire [511:0] native_req_data,
    output wire native_rsp_valid, native_rsp_ready, native_rsp_write, native_rsp_corrected, native_rsp_error,
    output wire [7:0] native_rsp_tag,
    output wire [511:0] native_rsp_data,

    output wire [1:0] phy_cmd_valid, phy_cpl_ready, refresh_overdue, phy_protocol_fault,
    input wire [1:0] phy_cmd_ready, phy_cpl_valid, phy_cpl_error,
    output wire [2:0] phy_cmd_op[2], phy_cmd_bank[2],
    output wire [14:0] phy_cmd_row[2],
    output wire [5:0] phy_cmd_col[2], phy_cmd_token[2],
    output wire [575:0] phy_cmd_wcode[2],
    input wire [5:0] phy_cpl_token[2],
    input wire [575:0] phy_cpl_rcode[2],
    output wire guard_protocol_fault
);

    wire [0:0] request_valid, request_ready, return_valid, return_ready, return_corrected, return_error;
    wire [1:0] request_op[1], return_op[1];
    wire [24:0] request_beat[1];
    wire [7:0] request_tag[1], return_tag[1];
    wire [511:0] request_data[1], return_data[1];
    wire [63:0] request_strobe[1];

    // Symmetric hold controls cannot spend either end of a real transfer.
    // The one explicit disagreement mux tests the leaf-facing protocol;
    // it never forges a transaction inside the real guard or HBM PHY.
    assign request_valid[0] = mem_req_valid && guard_request_allow;
    assign mem_req_ready = request_ready[0] && guard_request_allow;
    assign {request_op[0],request_beat[0],request_tag[0],request_data[0],request_strobe[0]} =
           {mem_req_op,mem_req_beat,mem_req_tag,mem_req_data,mem_req_strobe};
    assign {real_rsp_valid,real_rsp_corrected,real_rsp_error,real_rsp_op,real_rsp_tag,real_rsp_data} =
           {return_valid[0],return_corrected[0],return_error[0],return_op[0],return_tag[0],return_data[0]};
    wire leaf_rsp_ready;
    assign real_rsp_ready = leaf_rsp_ready && guard_return_allow && !extra_valid;
    assign return_ready[0] = real_rsp_ready;
    assign extra_fire = extra_valid && leaf_rsp_ready;

    VX_hbm3e_guarded_boot_rearm #(
        .GUARD_TAG_WIDTH(8), .WINDOW_BASE(WINDOW_BASE), .WINDOW_END(WINDOW_END)
    ) u_boot (
        .clk, .reset, .transport_ready, .transport_fault,
        .rearm_valid, .rearm_ready, .rearm_retired_id, .lower_idle,
        .boot_start_valid, .boot_start_ready, .boot_start_id,
        .boot_data_valid, .boot_data_ready, .boot_data_id, .boot_data_addr, .boot_data, .boot_next_addr,
        .boot_rsp_valid, .boot_rsp_ready, .boot_rsp_id, .boot_rsp_status,
        .boot_rsp_committed_beats, .boot_rsp_verified_beats, .boot_rsp_fault_addr_valid, .boot_rsp_fault_addr,
        .boot_mount_fire, .boot_mounted, .boot_quarantined, .boot_protocol_fault, .boot_guard_active,
        .guard_req_valid(mem_req_valid), .guard_req_ready(mem_req_ready), .guard_req_op(mem_req_op),
        .guard_req_beat(mem_req_beat), .guard_req_tag(mem_req_tag), .guard_req_data(mem_req_data),
        .guard_req_strobe(mem_req_strobe),
        .guard_rsp_valid(extra_valid || (real_rsp_valid && guard_return_allow)), .guard_rsp_ready(leaf_rsp_ready),
        .guard_rsp_op(extra_valid ? extra_op : real_rsp_op), .guard_rsp_tag(extra_valid ? extra_tag : real_rsp_tag),
        .guard_rsp_data(extra_valid ? 512'b0 : real_rsp_data),
        .guard_rsp_corrected(!extra_valid && real_rsp_corrected), .guard_rsp_error(!extra_valid && real_rsp_error)
    );

    VX_hbm3e_guarded_top #(.CLIENTS(1), .CLIENT_TAG_BITS(8), .NATIVE_TAG_BITS(8)) u_guard (
        .clk, .reset,
        .req_valid(request_valid), .req_ready(request_ready), .req_op(request_op), .req_beat(request_beat),
        .req_tag(request_tag), .req_data(request_data), .req_strobe(request_strobe),
        .rsp_valid(return_valid), .rsp_ready(return_ready), .rsp_op(return_op), .rsp_tag(return_tag),
        .rsp_data(return_data), .rsp_corrected(return_corrected), .rsp_error(return_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode,
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error,
        .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault
    );

    assign {native_req_valid,native_req_ready,native_req_write,native_req_beat,native_req_tag,native_req_data} =
           {u_guard.native_req_valid,u_guard.native_req_ready,u_guard.native_req_write,u_guard.native_req_beat,
            u_guard.native_req_tag,u_guard.native_req_data};
    assign {native_rsp_valid,native_rsp_ready,native_rsp_write,native_rsp_corrected,native_rsp_error,native_rsp_tag,native_rsp_data} =
           {u_guard.native_rsp_valid,u_guard.native_rsp_ready,u_guard.native_rsp_write,u_guard.native_rsp_corrected,
            u_guard.native_rsp_error,u_guard.native_rsp_tag,u_guard.native_rsp_data};
endmodule
