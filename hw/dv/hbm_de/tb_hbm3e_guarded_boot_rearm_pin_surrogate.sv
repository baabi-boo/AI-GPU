// SPDX-License-Identifier: Apache-2.0
// Pin-only leaf surrogate for Icarus four-state qualification of NEW
// rearm admission. The actual stock leaf is used by the native Verilator
// tests. Never compile this fixture into a stock/native source closure.
`ifdef P229_FOUR_STATE_HARNESS
module VX_hbm3e_guarded_boot_provisioner #(
    parameter integer GUARD_TAG_WIDTH = 8,
    parameter logic [2:0][31:0] WINDOW_BASE = '0,
    parameter logic [2:0][31:0] WINDOW_END = '0,
    localparam integer COUNT_WIDTH = GUARD_TAG_WIDTH
) (
    input wire clk,
    input wire reset,

    // Link readiness is not proof that stored data has been prepared.
    // A real transport fault, or readiness loss after start, is fatal.
    input wire transport_ready,
    input wire transport_fault,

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
    output wire [COUNT_WIDTH-1:0] boot_rsp_committed_beats,
    output wire [COUNT_WIDTH-1:0] boot_rsp_verified_beats,
    output wire boot_rsp_fault_addr_valid,
    output wire [31:0] boot_rsp_fault_addr,

    output wire boot_mount_fire,
    output wire boot_mounted,
    output wire boot_quarantined,
    output logic boot_protocol_fault,
    output wire boot_guard_active,

    output wire guard_req_valid,
    input wire guard_req_ready,
    output wire [1:0] guard_req_op,
    output wire [24:0] guard_req_beat,
    output wire [GUARD_TAG_WIDTH-1:0] guard_req_tag,
    output wire [511:0] guard_req_data,
    output wire [63:0] guard_req_strobe,
    input wire guard_rsp_valid,
    output wire guard_rsp_ready,
    input wire [1:0] guard_rsp_op,
    input wire [GUARD_TAG_WIDTH-1:0] guard_rsp_tag,
    input wire [511:0] guard_rsp_data,
    input wire guard_rsp_corrected,
    input wire guard_rsp_error
);
    assign guard_rsp_ready=!reset;
    assign boot_start_ready=!reset && transport_ready && !transport_fault && boot_start_id!=0;
    assign boot_data_ready=0;
    assign boot_next_addr=0;
    assign boot_mount_fire=0;
    assign boot_mounted=0;
    assign boot_quarantined=0;
    assign boot_protocol_fault=0;
    assign boot_guard_active=0;
    assign boot_rsp_valid=0;
    assign boot_rsp_id=0;
    assign boot_rsp_status=0;
    assign boot_rsp_committed_beats=0;
    assign boot_rsp_verified_beats=0;
    assign boot_rsp_fault_addr_valid=0;
    assign boot_rsp_fault_addr=0;
    assign guard_req_valid=0;
    assign guard_req_op=0;
    assign guard_req_beat=0;
    assign guard_req_tag=0;
    assign guard_req_data=0;
    assign guard_req_strobe=0;
endmodule
`endif
