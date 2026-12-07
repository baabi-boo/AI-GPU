// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

module tb_cp_b2_queue_aperture
    import VX_cp_pkg::*;
(
    input  wire        clk,
    input  wire        reset,
    input  wire [15:0] probe_addr,
    output wire        in_aperture,
    output wire        global_hit,
    output wire        queue_hit,
    output wire [5:0]  queue_id,
    output wire [5:0]  byte_offset,

    input  wire        legacy_valid,
    output wire        legacy_ready,
    output wire        legacy_rvalid,
    output wire [1:0]  legacy_rresp,
    output wire [31:0] legacy_rdata
);
    localparam int LEGACY_QUEUES = 60;
    VX_cp_axil_s_if legacy();
    cpe_state_t unused_state [LEGACY_QUEUES];
    wire unused_reset [LEGACY_QUEUES];
    wire [63:0] unused_satp;
    wire [63:0] legacy_seqnum [LEGACY_QUEUES];

    VX_cp_b2_queue_aperture u_geometry (
        .addr(probe_addr), .in_aperture, .global_hit, .queue_hit, .queue_id, .byte_offset
    );

    // Stock reference compiled unmodified. Sixty blocks fit after the
    // initial 0x100 bytes in the stock shim's 4 KiB CP-local window.
    VX_cp_axil_regfile #(.NUM_QUEUES(LEGACY_QUEUES)) u_legacy (
        .clk, .reset, .axil_s(legacy), .cp_busy(1'b0), .cp_error(1'b0),
        .q_head('{default: 64'b0}), .q_seqnum(legacy_seqnum), .q_error('{default: 32'b0}),
        .last_dcr_rsp(32'h5a71_290c), .q_state(unused_state),
        .satp(unused_satp), .q_reset_pulse(unused_reset),
        .dbg_host_w_counts('0), .dbg_host_r_counts('0), .q_clear_ack('{default: 1'b0})
    );

    for (genvar q = 0; q < LEGACY_QUEUES; ++q) begin : g_legacy_queue
        assign legacy_seqnum[q] = 64'h0123_4567_89ab_1000 + 64'(q);
        `UNUSED_VAR (unused_state[q])
        `UNUSED_VAR (unused_reset[q])
    end
    `UNUSED_VAR (unused_satp)
    `UNUSED_VAR (legacy.awready)
    `UNUSED_VAR (legacy.wready)
    `UNUSED_VAR (legacy.bvalid)
    `UNUSED_VAR (legacy.bresp)

    assign legacy.awvalid = 0;
    assign legacy.awaddr = 0;
    assign legacy.wvalid = 0;
    assign legacy.wdata = 0;
    assign legacy.wstrb = 0;
    assign legacy.bready = 1;
    assign legacy.arvalid = legacy_valid;
    assign legacy.araddr = probe_addr;
    assign legacy.rready = 1;
    assign legacy_ready = legacy.arready;
    assign legacy_rvalid = legacy.rvalid;
    assign legacy_rresp = legacy.rresp;
    assign legacy_rdata = legacy.rdata;
endmodule
