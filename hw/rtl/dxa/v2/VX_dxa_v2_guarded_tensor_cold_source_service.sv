// SPDX-License-Identifier: Apache-2.0

// Cold-only source provision and live permission for the guarded tensor job.
// The caller connects this as a peer on the SAME stock beat guard as the job.
// This block has no source-memory bypass, warm writer, or reset output.
module VX_dxa_v2_guarded_tensor_cold_source_service #(
    parameter bit ENABLE_PAID_SOURCE_RETIRE = 1'b0,
    parameter bit ENABLE_BOOT_REARM = 1'b0
) (
    input wire clk,
    input wire reset,

    input wire phy_platform_ready,
    input wire fabric_protocol_fault,
    input wire [1:0] phy_cmd_valid,
    input wire [1:0] phy_cmd_ready,
    input wire [2:0] phy_cmd_op [2],
    input wire [5:0] phy_cmd_token [2],
    input wire [1:0] phy_cpl_valid,
    input wire [1:0] phy_cpl_ready,
    input wire [5:0] phy_cpl_token [2],

    input wire rearm_request_valid,
    input wire [31:0] rearm_retired_id,
    input wire rearm_transport_idle,
    output wire rearm_request_ready,
    output wire second_boot_lifetime,

    input wire boot_start_valid,
    output wire boot_start_ready,
    input wire [31:0] boot_start_id,
    input wire boot_data_valid,
    output wire boot_data_ready,
    input wire [31:0] boot_data_id,
    input wire [31:0] boot_data_addr,
    input wire [511:0] boot_data,
    output wire [31:0] boot_next_addr,
    output wire boot_rsp_valid,
    input wire boot_rsp_ready,
    output wire [31:0] boot_rsp_id,
    output wire [3:0] boot_rsp_status,
    output wire [7:0] boot_rsp_committed_beats,
    output wire [7:0] boot_rsp_verified_beats,
    output wire boot_rsp_fault_addr_valid,
    output wire [31:0] boot_rsp_fault_addr,

    output wire boot_mount_fire,
    output wire boot_mounted,
    output wire boot_quarantined,
    output wire boot_protocol_fault,
    output wire boot_guard_active,
    output wire [1:0] phy_witness_fault,
    output wire native_debt_clear,
    output wire source_prepared,
    output wire source_open,
    output wire protocol_fault,

    output wire guard_req_valid,
    input wire guard_req_ready,
    output wire [1:0] guard_req_op,
    output wire [24:0] guard_req_beat,
    output wire [7:0] guard_req_tag,
    output wire [511:0] guard_req_data,
    output wire [63:0] guard_req_strobe,
    input wire guard_rsp_valid,
    output wire guard_rsp_ready,
    input wire [1:0] guard_rsp_op,
    input wire [7:0] guard_rsp_tag,
    input wire [511:0] guard_rsp_data,
    input wire guard_rsp_corrected,
    input wire guard_rsp_error,

    input wire source_use_take,
    input wire [31:0] source_use_epoch,
    input wire retire_valid,
    output wire retire_ready,
    input wire [31:0] retire_boot_id, retire_epoch,
    input wire retire_job_paid, retire_client_idle,
    output wire retire_rsp_valid,
    input wire retire_rsp_ready,
    output wire [31:0] retire_rsp_boot_id, retire_rsp_epoch
);
    // Packed dimension order is region [2], [1], [0]. These correspond
    // to exact byte beats 11, 10, and 9; beat 13 is reserved for egress.
    localparam logic [2:0][31:0] LOAD_FIRST = {32'h2c0,32'h280,32'h240};
    localparam logic [2:0][31:0] LOAD_LIMIT = {32'h300,32'h2c0,32'h280};

    // Only the independent physical witness feeds this original transport
    // fault. Feeding the fence's aggregate back here could make the stock
    // boot mount signal spuriously depend on itself.
    wire boot_transport_fault = fabric_protocol_fault || (|phy_witness_fault);
    wire fence_protocol_fault, rearm_fault;
    assign protocol_fault = boot_protocol_fault || fence_protocol_fault || rearm_fault;

    if (ENABLE_BOOT_REARM) begin : g_paid_boot_rearm
        if (!ENABLE_PAID_SOURCE_RETIRE) begin : g_bad_options
            initial $fatal(1, "source boot rearm requires paid source retirement");
        end
        wire authorized_rearm_valid, authorized_rearm_ready;
        wire [31:0] authorized_retired_id;
        wire [1:0] native_owners_quiet;
        for (genvar lane=0; lane<2; ++lane) begin : g_drain
            wire known_maintenance = (phy_cmd_op[lane] === 3'd0) || (phy_cmd_op[lane] === 3'd1)
                || (phy_cmd_op[lane] === 3'd4);
            assign native_owners_quiet[lane] = ((phy_cmd_valid[lane] === 1'b0)
                || ((phy_cmd_valid[lane] === 1'b1) && known_maintenance))
                && (phy_cpl_valid[lane] === 1'b0);
        end
        wire rearm_lower_idle = (rearm_transport_idle === 1'b1) && native_debt_clear
            && (native_owners_quiet === 2'b11)
            && (guard_req_valid === 1'b0) && (guard_rsp_valid === 1'b0);
        VX_dxa_v2_paid_source_boot_rearm_owner u_authority (
            .clk, .reset, .independent_fault(boot_transport_fault || boot_protocol_fault
                || fence_protocol_fault || !phy_platform_ready),
            .first_boot_paid(boot_mount_fire && !second_boot_lifetime),
            .first_boot_id(boot_rsp_id), .first_import_taken(source_use_take && !second_boot_lifetime),
            .first_import_epoch(source_use_epoch),
            .old_source_close_paid(retire_rsp_valid && retire_rsp_ready),
            .closed_boot_id(retire_rsp_boot_id), .closed_import_epoch(retire_rsp_epoch),
            .rearm_request_valid, .rearm_retired_id, .rearm_request_ready,
            .authorized_rearm_valid, .authorized_retired_id, .authorized_rearm_ready,
            .second_boot_lifetime, .protocol_fault(rearm_fault)
        );
        VX_hbm3e_guarded_boot_rearm #(
            .GUARD_TAG_WIDTH (8),
            .WINDOW_BASE (LOAD_FIRST),
            .WINDOW_END (LOAD_LIMIT)
        ) u_boot (
            .clk, .reset,
            .transport_ready (phy_platform_ready),
            .transport_fault (boot_transport_fault),
            .rearm_valid (authorized_rearm_valid),
            .rearm_ready (authorized_rearm_ready),
            .rearm_retired_id (authorized_retired_id),
            .lower_idle (rearm_lower_idle),
            .boot_start_valid, .boot_start_ready, .boot_start_id,
            .boot_data_valid, .boot_data_ready, .boot_data_id, .boot_data_addr, .boot_data,
            .boot_next_addr,
            .boot_rsp_valid, .boot_rsp_ready, .boot_rsp_id, .boot_rsp_status,
            .boot_rsp_committed_beats, .boot_rsp_verified_beats,
            .boot_rsp_fault_addr_valid, .boot_rsp_fault_addr,
            .boot_mount_fire, .boot_mounted, .boot_quarantined,
            .boot_protocol_fault, .boot_guard_active,
            .guard_req_valid, .guard_req_ready, .guard_req_op, .guard_req_beat,
            .guard_req_tag, .guard_req_data, .guard_req_strobe,
            .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op, .guard_rsp_tag,
            .guard_rsp_data, .guard_rsp_corrected, .guard_rsp_error
        );
    end else begin : g_one_boot
        assign {rearm_request_ready,second_boot_lifetime,rearm_fault} = '0;
        wire unused_rearm = &{1'b0,rearm_request_valid,rearm_retired_id,rearm_transport_idle};
        VX_hbm3e_guarded_boot_provisioner #(
            .GUARD_TAG_WIDTH (8),
            .WINDOW_BASE (LOAD_FIRST),
            .WINDOW_END (LOAD_LIMIT)
        ) u_boot (
            .clk, .reset,
            .transport_ready (phy_platform_ready),
            .transport_fault (boot_transport_fault),
            .boot_start_valid, .boot_start_ready, .boot_start_id,
            .boot_data_valid, .boot_data_ready, .boot_data_id, .boot_data_addr, .boot_data,
            .boot_next_addr,
            .boot_rsp_valid, .boot_rsp_ready, .boot_rsp_id, .boot_rsp_status,
            .boot_rsp_committed_beats, .boot_rsp_verified_beats,
            .boot_rsp_fault_addr_valid, .boot_rsp_fault_addr,
            .boot_mount_fire, .boot_mounted, .boot_quarantined,
            .boot_protocol_fault, .boot_guard_active,
            .guard_req_valid, .guard_req_ready, .guard_req_op, .guard_req_beat,
            .guard_req_tag, .guard_req_data, .guard_req_strobe,
            .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op, .guard_rsp_tag,
            .guard_rsp_data, .guard_rsp_corrected, .guard_rsp_error
        );
    end

    VX_dxa_v2_guarded_cold_source_fence #(.ENABLE_PAID_SOURCE_RETIRE(ENABLE_PAID_SOURCE_RETIRE)) u_fence (
        .source_use_take, .source_use_epoch, .retire_valid, .retire_ready, .retire_boot_id, .retire_epoch,
        .retire_job_paid, .retire_client_idle, .retire_rsp_valid, .retire_rsp_ready, .retire_rsp_boot_id, .retire_rsp_epoch,
        .clk, .reset, .phy_platform_ready, .fabric_protocol_fault,
        .boot_start_valid(boot_start_valid && !second_boot_lifetime), .boot_start_ready, .boot_start_id,
        .boot_rsp_valid(boot_rsp_valid && !second_boot_lifetime), .boot_rsp_ready, .boot_rsp_id, .boot_rsp_status,
        .boot_rsp_committed_beats, .boot_rsp_verified_beats, .boot_rsp_fault_addr_valid,
        .boot_mount_fire(boot_mount_fire && !second_boot_lifetime), .boot_mounted, .boot_guard_active, .boot_quarantined,
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_token,
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token,
        .phy_witness_fault, .native_debt_clear, .source_prepared, .source_open,
        .protocol_fault (fence_protocol_fault)
    );
`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        second_boot_lifetime |-> !source_open);
`endif
endmodule
