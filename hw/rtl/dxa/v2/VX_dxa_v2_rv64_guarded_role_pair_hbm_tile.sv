// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Optional noncoherent RV64 role pair with private ordinary data in the
// same guarded HBM fabric as descriptor publish, fetch and DXA payload.
// The board owns instruction transport, cold image and the PHY boundary.
module VX_dxa_v2_rv64_guarded_role_pair_hbm_tile import VX_gpu_pkg::*, VX_dxa_pkg::*; #(
    parameter `STRING INSTANCE_ID = "",
    parameter logic [1:0][`VX_CFG_MEM_ADDR_WIDTH-1:0] MMIO_BASE = '0,
    parameter logic [1:0][BAR_ADDR_W-1:0] BAR_SLOT = '0,
    parameter logic [1:0][NW_WIDTH-1:0] RESIDENT_WID = '0,
    parameter integer ADDR_WIDTH = 48,
    parameter integer LMEM_ADDR_WIDTH = `VX_CFG_LMEM_LOG_SIZE,
    parameter integer DIM_WIDTH = 16,
    parameter integer GUARD_TAG_WIDTH = 8,
    parameter integer LMEM_ENDPOINT_ROWS = `VX_CFG_LMEM_SIZE / DXA_LMEM_WORD_SIZE,
    parameter integer DE_HISTORY_BYTES = 65536,
    parameter logic [GUARD_TAG_WIDTH-1:0] PAYLOAD_READ_TAG = GUARD_TAG_WIDTH'(8'hd0),
    parameter integer ORDINARY_READ_SLOTS = LSU_QUEUE_OUT_SIZE * DCACHE_MEM_BATCHES + 1,
    parameter integer IFETCH_MAX_PENDING = `VX_CFG_NUM_WARPS * (`VX_CFG_IBUF_SIZE + 2) + 2,
    parameter integer DMA_MAX_PENDING = 2,
    parameter logic [1:0][31:0] ORDINARY_WINDOW_BASE = '0,
    parameter logic [1:0][31:0] ORDINARY_WINDOW_END = '0,
    localparam integer ORDINARY_PORT_WIDTH = DCACHE_NUM_REQS > 1 ? $clog2(DCACHE_NUM_REQS) : 1,
    localparam integer TAG_WIDTH = 32,
    localparam integer COUNT_WIDTH = LMEM_ADDR_WIDTH + 1
) (
    `SCOPE_IO_DECL

    input wire clk,
    input wire reset,

`ifdef PERF_ENABLE
    input sysmem_perf_t sysmem_perf [2],
`endif

    input wire board_media_ready,
    input wire bind_valid,
    output wire bind_ready,
    output wire bind_ranges_ok,
    input wire [TAG_WIDTH-1:0] bind_epoch,
    input wire [1:0][31:0] bind_seq,
    input wire [1:0] bind_phase,
    input wire [1:0][`VX_CFG_XLEN-1:0] bind_pc,
    input wire [1:0][`VX_CFG_XLEN-1:0] bind_entry,
    input wire [31:0] bind_desc_addr,
    input wire [31:0] bind_desc_window_base,
    input wire [31:0] bind_desc_window_end,
    input wire [31:0] bind_payload_window_base,
    input wire [31:0] bind_payload_window_end,
    input wire [LMEM_ADDR_WIDTH-1:0] bind_lmem_base,
    input wire [COUNT_WIDTH-1:0] bind_lmem_window_base,
    input wire [COUNT_WIDTH-1:0] bind_lmem_window_end,
    input wire [2:0] bind_rank,
    input wire [1:0] bind_elem_log2,
    input wire [ADDR_WIDTH-1:0] bind_source_base,
    input wire [4:0][DIM_WIDTH-1:0] bind_shape,
    input wire [4:0][DIM_WIDTH-1:0] bind_extent,
    input wire [4:0][DIM_WIDTH:0] bind_origin,
    input wire [4:0][ADDR_WIDTH-1:0] bind_strides,
    input wire [COUNT_WIDTH-1:0] bind_expected_bytes,
    input wire [63:0] bind_oob_fill,
    input wire [1:0] bind_swizzle,
    input wire bind_im2col,
    input wire [DIM_WIDTH-1:0] bind_batch,
    input wire [1:0][DIM_WIDTH-1:0] bind_step,
    input wire [1:0][DIM_WIDTH-1:0] bind_dilation,
    input wire [1:0][DIM_WIDTH-1:0] bind_pad,
    input wire bind_decompress,
    input wire [1:0] bind_codec,
    input wire [31:0] bind_input_bytes,

    VX_mem_bus_if.master icache_bus_if [2*ICACHE_NUM_REQS],
    VX_dcr_bus_if.slave dcr_bus_if [2],

    input wire [1:0] instruction_owner_drained,
    input wire [1:0] dma_owner_drained,
    input wire [1:0] control_owner_drained,

    // True native two-channel PHY command/completion link. Only accepted
    // WR/RD commands have completions; ACT/PRE/REF do not.
    output wire [1:0] phy_cmd_valid,
    input wire [1:0] phy_cmd_ready,
    output wire [2:0] phy_cmd_op [2],
    output wire [2:0] phy_cmd_bank [2],
    output wire [14:0] phy_cmd_row [2],
    output wire [5:0] phy_cmd_col [2],
    output wire [5:0] phy_cmd_token [2],
    output wire [575:0] phy_cmd_wcode [2],
    input wire [1:0] phy_cpl_valid,
    output wire [1:0] phy_cpl_ready,
    input wire [5:0] phy_cpl_token [2],
    input wire [575:0] phy_cpl_rcode [2],
    input wire [1:0] phy_cpl_error,
    output wire [1:0] refresh_overdue,
    output wire [1:0] phy_protocol_fault,
    output wire guard_protocol_fault,

    // Raw per-role ordinary D evidence, independently stable on fault
    // backpressure. Global quarantine is a separate scope restriction.
    output wire memory_quarantined,
    output wire [1:0] ordinary_ingress_empty,
    output wire [1:0] ordinary_owner_drained,
    output wire [1:0] ordinary_corrected_pulse,
    output wire [1:0] ordinary_write_commit_pulse,
    output wire [1:0] ordinary_quarantined,
    output wire [1:0] ordinary_protocol_fault,
    output wire [1:0] ordinary_fault_valid,
    input wire [1:0] ordinary_fault_ready,
    output wire [1:0][3:0] ordinary_fault_status,
    output wire [1:0][ORDINARY_PORT_WIDTH-1:0] ordinary_fault_port,
    output wire [1:0][DCACHE_TAG_WIDTH-1:0] ordinary_fault_tag,
    output wire [1:0][`VX_CFG_MEM_ADDR_WIDTH-1:0] ordinary_fault_addr,
    output wire [1:0][1:0] ordinary_fault_op,

    input wire [1:0] program_ack_allow,
    input wire [1:0] txbar_allow,
    input wire [1:0] owner_drain_valid,
    output wire [1:0] owner_drain_ready,
    input wire [1:0][TAG_WIDTH-1:0] owner_drain_epoch,
    input wire [1:0][31:0] owner_drain_seq,

    output wire rsp_valid,
    input wire rsp_ready,
    output wire [TAG_WIDTH-1:0] rsp_epoch,
    output wire rsp_success,
    output wire [1:0][31:0] rsp_member_seq,
    output wire [1:0][2:0] rsp_member_kind,
    output wire [1:0][7:0] rsp_member_status,
    output wire [1:0][31:0] rsp_member_bytes,
    output wire [1:0] rsp_member_projected,
    output wire [TAG_WIDTH-1:0] rsp_raw_tag,
    output wire [2:0] rsp_raw_publish_status,
    output wire [7:0] rsp_raw_publish_committed_bytes,
    output wire rsp_raw_fetch_valid,
    output wire [2:0] rsp_raw_fetch_status,
    output wire [1:0] rsp_raw_fetch_meta_beats,
    output wire rsp_raw_fetch_corrected,
    output wire rsp_raw_child_valid,
    output wire [2:0] rsp_raw_agg_cta_mask,
    output wire [2:0] rsp_raw_agg_notified_mask,
    output wire [1:0] rsp_raw_agg_outcome,
    output wire [3:0] rsp_raw_agg_status,
    output wire [2:0] rsp_raw_agg_codec_status,
    output wire [2:0][COUNT_WIDTH-1:0] rsp_raw_agg_bytes,
    output wire rsp_raw_lease_protocol_fault,

    output wire lease_active,
    output wire [TAG_WIDTH-1:0] lease_epoch,
    output wire [1:0][31:0] lease_member_seq,
    output wire [1:0] member_admitted,
    output wire [1:0] member_claimed,
    output wire [1:0] member_program_acked,
    output wire [1:0] member_owner_drained,
    output wire [1:0] member_expect_applied,
    output wire [1:0] member_arrive_applied,
    output wire [1:0] member_wait_applied,
    output wire [1:0] member_txbar_applied,
    output wire [1:0] member_quarantined,
    output wire [1:0] member_settled,
    output wire group_quarantined,
    output wire group_retire_fire,
    output logic group_protocol_fault,
    output wire [1:0] member_protocol_fault,
    output wire [1:0] mailbox_protocol_fault,
    output wire projector_protocol_fault,
    output wire service_lease_protocol_fault,
    output wire publish_protocol_fault,
    output wire fetch_protocol_fault,
    output wire payload_guard_protocol_fault,
    output wire receiver_protocol_fault,
    output wire dispatch_protocol_fault,
    output wire payload_hbm_corrected_pulse,

    output wire [1:0] kmu_busy,
    output wire [1:0] kmu_admit_fire,
    output wire [1:0] core_busy,
    output wire [1:0][`VX_CFG_NUM_LSU_BLOCKS-1:0] lsu_busy,
    output wire [1:0] dcache_path_empty,
    output wire [1:0] instruction_path_idle,
    output wire [1:0] dma_path_idle,
    output wire [1:0] island_transport_drained,
    output wire [1:0] lane_sealed,
    output wire [1:0] owner_drain_fire,
    output wire [1:0] legacy_dxa_req_valid,
    output wire [1:0] legacy_dxa_req_ready,
    output wire [1:0] legacy_txbar_valid,
    output wire [1:0] legacy_txbar_ready,
    output wire [1:0][BAR_ADDR_W-1:0] legacy_txbar_addr,
    output wire [1:0] legacy_txbar_done,
    output wire [1:0] global_wctl_offer,
    output wire [1:0] global_fabric_req_valid,
    output wire [1:0] aperture_protocol_fault,
    output wire [1:0] island_protocol_fault,
    output logic [1:0] control_protocol_fault,
    output logic [1:0] drain_protocol_fault,
    output logic tile_protocol_fault
);

    // The disabled specialization has no boot client or boot state.
    typedef struct packed {
        logic boot_start_ready;
        logic boot_data_ready;
        logic [31:0] boot_next_addr;
        logic boot_rsp_valid;
        logic [31:0] boot_rsp_id;
        logic [3:0] boot_rsp_status;
        logic [GUARD_TAG_WIDTH-1:0] boot_rsp_committed_beats;
        logic [GUARD_TAG_WIDTH-1:0] boot_rsp_verified_beats;
        logic boot_rsp_fault_addr_valid;
        logic [31:0] boot_rsp_fault_addr;
        logic boot_mount_fire;
        logic boot_mounted;
        logic boot_quarantined;
        logic boot_protocol_fault;
        logic boot_guard_active;
        logic runtime_ready;
        logic [1:0] phy_witness_fault;
    } inactive_boot_t;
    inactive_boot_t inactive_boot;
    `UNUSED_VAR (inactive_boot)

    VX_dxa_v2_rv64_guarded_role_pair_hbm_fabric #(
        .INSTANCE_ID(INSTANCE_ID), .MMIO_BASE(MMIO_BASE), .BAR_SLOT(BAR_SLOT),
        .RESIDENT_WID(RESIDENT_WID), .ADDR_WIDTH(ADDR_WIDTH), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH),
        .DIM_WIDTH(DIM_WIDTH), .GUARD_TAG_WIDTH(GUARD_TAG_WIDTH),
        .LMEM_ENDPOINT_ROWS(LMEM_ENDPOINT_ROWS), .DE_HISTORY_BYTES(DE_HISTORY_BYTES),
        .PAYLOAD_READ_TAG(PAYLOAD_READ_TAG), .ORDINARY_READ_SLOTS(ORDINARY_READ_SLOTS),
        .IFETCH_MAX_PENDING(IFETCH_MAX_PENDING), .DMA_MAX_PENDING(DMA_MAX_PENDING),
        .ORDINARY_WINDOW_BASE(ORDINARY_WINDOW_BASE), .ORDINARY_WINDOW_END(ORDINARY_WINDOW_END),
        .BOOT_ENABLE(1'b0), .BOOT_PAYLOAD_WINDOW_BASE('0), .BOOT_PAYLOAD_WINDOW_END('0)
    ) u_fabric (
`ifdef SCOPE
        .scope_reset, .scope_bus_in, .scope_bus_out,
`endif
        .clk, .reset,
`ifdef PERF_ENABLE
        .sysmem_perf,
`endif
        .board_media_ready, .phy_platform_ready('0), .boot_start_valid('0),
        .boot_start_ready(inactive_boot.boot_start_ready), .boot_start_id('0), .boot_data_valid('0),
        .boot_data_ready(inactive_boot.boot_data_ready), .boot_data_id('0), .boot_data_addr('0),
        .boot_data('0), .boot_next_addr(inactive_boot.boot_next_addr),
        .boot_rsp_valid(inactive_boot.boot_rsp_valid), .boot_rsp_ready('0),
        .boot_rsp_id(inactive_boot.boot_rsp_id), .boot_rsp_status(inactive_boot.boot_rsp_status),
        .boot_rsp_committed_beats(inactive_boot.boot_rsp_committed_beats),
        .boot_rsp_verified_beats(inactive_boot.boot_rsp_verified_beats),
        .boot_rsp_fault_addr_valid(inactive_boot.boot_rsp_fault_addr_valid),
        .boot_rsp_fault_addr(inactive_boot.boot_rsp_fault_addr),
        .boot_mount_fire(inactive_boot.boot_mount_fire), .boot_mounted(inactive_boot.boot_mounted),
        .boot_quarantined(inactive_boot.boot_quarantined),
        .boot_protocol_fault(inactive_boot.boot_protocol_fault),
        .boot_guard_active(inactive_boot.boot_guard_active),
        .runtime_ready(inactive_boot.runtime_ready),
        .phy_witness_fault(inactive_boot.phy_witness_fault), .bind_valid, .bind_ready, .bind_ranges_ok,
        .bind_epoch, .bind_seq, .bind_phase, .bind_pc, .bind_entry, .bind_desc_addr,
        .bind_desc_window_base, .bind_desc_window_end, .bind_payload_window_base,
        .bind_payload_window_end, .bind_lmem_base, .bind_lmem_window_base, .bind_lmem_window_end,
        .bind_rank, .bind_elem_log2, .bind_source_base, .bind_shape, .bind_extent, .bind_origin,
        .bind_strides, .bind_expected_bytes, .bind_oob_fill, .bind_swizzle, .bind_im2col, .bind_batch,
        .bind_step, .bind_dilation, .bind_pad, .bind_decompress, .bind_codec, .bind_input_bytes,
        .icache_bus_if, .dcr_bus_if, .instruction_owner_drained, .dma_owner_drained,
        .control_owner_drained, .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank,
        .phy_cmd_row, .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready,
        .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue, .phy_protocol_fault,
        .guard_protocol_fault, .memory_quarantined, .ordinary_ingress_empty, .ordinary_owner_drained,
        .ordinary_corrected_pulse, .ordinary_write_commit_pulse, .ordinary_quarantined,
        .ordinary_protocol_fault, .ordinary_fault_valid, .ordinary_fault_ready, .ordinary_fault_status,
        .ordinary_fault_port, .ordinary_fault_tag, .ordinary_fault_addr, .ordinary_fault_op,
        .program_ack_allow, .txbar_allow, .owner_drain_valid, .owner_drain_ready, .owner_drain_epoch,
        .owner_drain_seq, .rsp_valid, .rsp_ready, .rsp_epoch, .rsp_success, .rsp_member_seq,
        .rsp_member_kind, .rsp_member_status, .rsp_member_bytes, .rsp_member_projected, .rsp_raw_tag,
        .rsp_raw_publish_status, .rsp_raw_publish_committed_bytes, .rsp_raw_fetch_valid,
        .rsp_raw_fetch_status, .rsp_raw_fetch_meta_beats, .rsp_raw_fetch_corrected,
        .rsp_raw_child_valid, .rsp_raw_agg_cta_mask, .rsp_raw_agg_notified_mask, .rsp_raw_agg_outcome,
        .rsp_raw_agg_status, .rsp_raw_agg_codec_status, .rsp_raw_agg_bytes,
        .rsp_raw_lease_protocol_fault, .lease_active, .lease_epoch, .lease_member_seq,
        .member_admitted, .member_claimed, .member_program_acked, .member_owner_drained,
        .member_expect_applied, .member_arrive_applied, .member_wait_applied, .member_txbar_applied,
        .member_quarantined, .member_settled, .group_quarantined, .group_retire_fire,
        .group_protocol_fault, .member_protocol_fault, .mailbox_protocol_fault,
        .projector_protocol_fault, .service_lease_protocol_fault, .publish_protocol_fault,
        .fetch_protocol_fault, .payload_guard_protocol_fault, .receiver_protocol_fault,
        .dispatch_protocol_fault, .payload_hbm_corrected_pulse, .kmu_busy, .kmu_admit_fire, .core_busy,
        .lsu_busy, .dcache_path_empty, .instruction_path_idle, .dma_path_idle,
        .island_transport_drained, .lane_sealed, .owner_drain_fire, .legacy_dxa_req_valid,
        .legacy_dxa_req_ready, .legacy_txbar_valid, .legacy_txbar_ready, .legacy_txbar_addr,
        .legacy_txbar_done, .global_wctl_offer, .global_fabric_req_valid, .aperture_protocol_fault,
        .island_protocol_fault, .control_protocol_fault, .drain_protocol_fault, .tile_protocol_fault
    );
endmodule
