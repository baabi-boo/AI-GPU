// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Fixed 128-byte gzip staging before a private stock RV64 im2col group.
// One real HBM guard owns source, scratch and descriptor transactions. P66
// keeps its distinct external I/D and tagged drain contract. There is no
// direct ordinary access to the guard, speculative bind, or alternate
// host scratch grant. The board supplies exclusive backing, real transport
// completions and coordinated reset; no P72 boot, coherence or rollback.
module VX_dxa_v2_gzip128_stock_pair_im2col_service import VX_gpu_pkg::*, VX_dxa_pkg::*; #(
    parameter `STRING INSTANCE_ID = "",
    parameter logic [1:0][`VX_CFG_MEM_ADDR_WIDTH-1:0] MMIO_BASE = '0,
    parameter logic [1:0][BAR_ADDR_W-1:0] BAR_SLOT = '0,
    parameter logic [1:0][NW_WIDTH-1:0] RESIDENT_WID = '0,
    parameter integer DIM_WIDTH = 8,
    parameter logic [31:0] SOURCE_WINDOW_BASE = '0,
    parameter logic [31:0] SOURCE_WINDOW_END = '0,
    parameter logic [31:0] SCRATCH_BASE = '0,
    parameter logic [31:0] DESCRIPTOR_BASE = '0,
    localparam integer TAG_WIDTH = 32,
    localparam integer LMEM_ADDR_WIDTH = `VX_CFG_LMEM_LOG_SIZE,
    localparam integer COUNT_WIDTH = LMEM_ADDR_WIDTH + 1
) (
    `SCOPE_IO_DECL
    input wire clk,
    input wire reset,

`ifdef PERF_ENABLE
    input sysmem_perf_t sysmem_perf [2],
`endif

    input wire cmd_valid,
    output wire cmd_ready,
    input wire [31:0] cmd_epoch,
    input wire [1:0][31:0] cmd_seq,
    input wire [1:0] cmd_phase,
    input wire [1:0][63:0] cmd_pc,
    input wire [1:0][63:0] cmd_entry,
    input wire [31:0] cmd_source_addr,
    input wire [31:0] cmd_source_bytes,
    input wire [LMEM_ADDR_WIDTH-1:0] cmd_lmem_base,
    input wire [COUNT_WIDTH-1:0] cmd_lmem_window_base,
    input wire [COUNT_WIDTH-1:0] cmd_lmem_window_end,
    input wire [1:0] cmd_elem_log2,
    input wire [3:0][DIM_WIDTH-1:0] cmd_shape,
    input wire [4:0][DIM_WIDTH-1:0] cmd_extent,
    input wire [4:0][DIM_WIDTH:0] cmd_origin,
    input wire [3:0][31:0] cmd_strides,
    input wire [COUNT_WIDTH-1:0] cmd_expected_bytes,
    input wire [63:0] cmd_oob_fill,
    input wire [1:0] cmd_swizzle,
    input wire [DIM_WIDTH-1:0] cmd_batch,
    input wire [1:0][DIM_WIDTH-1:0] cmd_step,
    input wire [1:0][DIM_WIDTH-1:0] cmd_dilation,
    input wire [1:0][DIM_WIDTH-1:0] cmd_pad,

    VX_mem_bus_if.master icache_bus_if [2*ICACHE_NUM_REQS],
    VX_mem_bus_if.master ordinary_bus_if [2*DCACHE_NUM_REQS],
    VX_dcr_bus_if.slave dcr_bus_if [2],

    input wire [1:0] ordinary_path_empty,
    input wire [1:0] ordinary_owner_drained,
    input wire [1:0] instruction_owner_drained,
    input wire [1:0] dma_owner_drained,
    input wire [1:0] control_owner_drained,

    input wire [1:0] program_ack_allow,
    input wire [1:0] txbar_allow,
    input wire [1:0] owner_drain_valid,
    output wire [1:0] owner_drain_ready,
    input wire [1:0][TAG_WIDTH-1:0] owner_drain_epoch,
    input wire [1:0][31:0] owner_drain_seq,

    output wire rsp_valid,
    input wire rsp_ready,
    output wire [31:0] rsp_epoch,
    output wire [2:0] rsp_status,
    output wire rsp_store_valid,
    output wire [2:0] rsp_store_status,
    output wire rsp_store_verify_valid,
    output wire [1:0] rsp_store_verify_status,
    output wire rsp_store_source_valid,
    output wire [1:0] rsp_store_source_status,
    output wire [31:0] rsp_store_source_bytes,
    output wire rsp_store_source_prefix_corrected,
    output wire rsp_store_gzip_valid,
    output wire [2:0] rsp_store_gzip_status,
    output wire [2:0] rsp_store_raw_error,
    output wire [7:0] rsp_store_staged_bytes,
    output wire [7:0] rsp_store_committed_bytes,
    output wire rsp_group_valid,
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


    // The P66 group lease and the wrapper's scratch lease are distinct.
    output wire scratch_lease_active,
    output wire [31:0] scratch_lease_epoch,
    output wire scratch_release_fire,
    output wire busy,
    output wire quarantined,
    output logic service_protocol_fault,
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
    output logic tile_protocol_fault,

    output wire [1:0] store_read_protocol_fault,
    output wire store_source_protocol_fault,
    output wire store_verify_protocol_fault,
    output wire store_protocol_fault,

    // Independently timed command/return ports. WR/RD produce one
    // explicit echoed-token result; maintenance commands do not.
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
    output wire                 guard_protocol_fault
);
    localparam [32:0] HBM_END = 33'h0_8000_0000;
    localparam [32:0] SCRATCH_END = {1'b0, SCRATCH_BASE} + 33'd128;
    localparam [32:0] DESCRIPTOR_END = {1'b0, DESCRIPTOR_BASE} + 33'd128;
    localparam [32:0] LMEM_END = 33'd1 << LMEM_ADDR_WIDTH;
    localparam [7:0] RECORD_BYTES = 8'd128;
    localparam [2:0] GROUP_OK = 3'd0, BAD_SCOPE = 3'd1, STORE_FAIL = 3'd2,
                     GROUP_FAIL = 3'd3, PREP_PROTOCOL = 3'd4;
    localparam [2:0] STORE_OK = 3'd0, STORE_BAD_SCOPE = 3'd1, STORE_RECORD_FAIL = 3'd2,
                     STORE_WRITE_FAIL = 3'd3, STORE_PROTOCOL = 3'd4;

    function automatic logic disjoint(input logic [32:0] a, ae, b, be);
        return ae <= b || be <= a;
    endfunction
    localparam bit CONFIG_OK =
        DIM_WIDTH >= 1 && DIM_WIDTH <= 16 && LMEM_ADDR_WIDTH <= 30
        && SOURCE_WINDOW_BASE[5:0] == 0 && SOURCE_WINDOW_END[5:0] == 0
        && SOURCE_WINDOW_BASE < SOURCE_WINDOW_END && {1'b0, SOURCE_WINDOW_END} <= HBM_END
        && SCRATCH_BASE[5:0] == 0 && SCRATCH_END <= HBM_END
        && DESCRIPTOR_BASE[5:0] == 0 && DESCRIPTOR_END <= HBM_END
        && disjoint({1'b0, SOURCE_WINDOW_BASE}, {1'b0, SOURCE_WINDOW_END}, {1'b0, SCRATCH_BASE}, SCRATCH_END)
        && disjoint({1'b0, SOURCE_WINDOW_BASE}, {1'b0, SOURCE_WINDOW_END}, {1'b0, DESCRIPTOR_BASE}, DESCRIPTOR_END)
        && disjoint({1'b0, SCRATCH_BASE}, SCRATCH_END, {1'b0, DESCRIPTOR_BASE}, DESCRIPTOR_END);
    if (!CONFIG_OK) begin : g_bad_configuration
        initial $fatal(1, "gzip128 stock im2col: invalid source, scratch or descriptor scope");
    end

    typedef enum logic [3:0] {
        S_IDLE, S_STORE_OFFER, S_STORE_WAIT, S_STORE_CHECK,
        S_BIND_OFFER, S_GROUP, S_RETIRE, S_RETIRE_CHECK, S_PREP_RESULT, S_PARKED
    } state_t;
    typedef struct packed {
        logic [31:0] epoch;
        logic [1:0][31:0] seq;
        logic [1:0] phase;
        logic [1:0][63:0] pc, entry;
        logic [31:0] source_addr, source_bytes;
        logic [LMEM_ADDR_WIDTH-1:0] lmem_base;
        logic [COUNT_WIDTH-1:0] lmem_window_base, lmem_window_end;
        logic [1:0] elem_log2;
        logic [3:0][DIM_WIDTH-1:0] shape;
        logic [4:0][DIM_WIDTH-1:0] extent;
        logic [4:0][DIM_WIDTH:0] origin;
        logic [3:0][31:0] strides;
        logic [COUNT_WIDTH-1:0] expected_bytes;
        logic [63:0] oob_fill;
        logic [1:0] swizzle;
        logic [DIM_WIDTH-1:0] batch;
        logic [1:0][DIM_WIDTH-1:0] step, dilation, pad;
    } job_t;
    typedef struct packed {
        logic [2:0] status;
        logic verify_valid;
        logic [1:0] verify_status;
        logic source_valid;
        logic [1:0] source_status;
        logic [31:0] source_bytes;
        logic source_prefix_corrected;
        logic gzip_valid;
        logic [2:0] gzip_status;
        logic [2:0] raw_error;
        logic [7:0] staged_bytes;
        logic [7:0] committed_bytes;
    } store_receipt_t;

    state_t state_q;
    job_t job_q;
    wire job_t candidate = '{
        epoch: cmd_epoch, seq: cmd_seq, phase: cmd_phase,
        pc: cmd_pc, entry: cmd_entry, source_addr: cmd_source_addr, source_bytes: cmd_source_bytes,
        lmem_base: cmd_lmem_base, lmem_window_base: cmd_lmem_window_base, lmem_window_end: cmd_lmem_window_end,
        elem_log2: cmd_elem_log2, shape: cmd_shape, extent: cmd_extent,
        origin: cmd_origin, strides: cmd_strides, expected_bytes: cmd_expected_bytes,
        oob_fill: cmd_oob_fill, swizzle: cmd_swizzle, batch: cmd_batch,
        step: cmd_step, dilation: cmd_dilation, pad: cmd_pad
    };
    // Looking at P66 READY with VALID low does not start either KMU. It
    // avoids preparing a job with a stale epoch, PC or stock BAR phase.
    wire job_t tile_job = state_q == S_IDLE ? candidate : job_q;
    logic [31:0] payload_end_q;
    logic scratch_q, store_seen_q, store_offer_held_q, bind_offer_held_q;
    logic [2:0] prep_status_q;
    wire fault_now;

    wire [32:0] compressed_end = {1'b0, tile_job.source_addr} + {1'b0, tile_job.source_bytes};
    wire [32:0] sw_mask = cmd_swizzle == 0 ? 33'd0 : ((33'd16 << cmd_swizzle) - 33'd1);
    wire [32:0] element_mask = (33'd1 << cmd_elem_log2) - 33'd1;
    wire [32:0] rounded_lmem = (33'(cmd_expected_bytes) + sw_mask) & ~sw_mask;
    wire [32:0] lmem_end = 33'(cmd_lmem_base) + rounded_lmem;
    wire [3:0] nonempty_image;
    wire [4:0] nonempty_tile;
    for (genvar a = 0; a < 5; ++a) begin : g_shape
        assign nonempty_tile[a] = cmd_extent[a] != 0;
        if (a < 4) begin : g_physical
            assign nonempty_image[a] = cmd_shape[a] != 0;
        end
    end
    // Bounds for the two physical writes and compressed source are local
    // and widened. P32/P9 still prove the actual im2col source and tile;
    // the caller's strides do not confer a grant outside the paid record.
    wire context_ok = tile_job.source_bytes != 0 && tile_job.source_addr >= SOURCE_WINDOW_BASE
        && compressed_end <= {1'b0, SOURCE_WINDOW_END}
        && cmd_epoch != 0 && cmd_seq[0] != 0 && cmd_seq[1] != 0 && cmd_seq[0] != cmd_seq[1]
        && cmd_expected_bytes != 0 && COUNT_WIDTH'(cmd_lmem_base) >= cmd_lmem_window_base
        && COUNT_WIDTH'(cmd_lmem_base) < cmd_lmem_window_end
        && 33'(cmd_lmem_window_end) <= LMEM_END && lmem_end <= 33'(cmd_lmem_window_end)
        && (33'(cmd_lmem_base) & (sw_mask | element_mask)) == 0
        && (&nonempty_image) && (&nonempty_tile)
        && cmd_step[0] != 0 && cmd_step[1] != 0 && cmd_dilation[0] != 0 && cmd_dilation[1] != 0;

    wire store_cmd_ready, store_rsp_valid;
    wire [31:0] store_rsp_tag;
    wire store_receipt_t store_live;
    store_receipt_t store_paid_q;
    wire store_record_ok = store_live.verify_valid && store_live.verify_status == 0
        && store_live.source_valid && store_live.source_status == 0
        && store_live.source_bytes == job_q.source_bytes
        && store_live.gzip_valid && store_live.gzip_status == 0
        && store_live.raw_error == 0 && store_live.staged_bytes == RECORD_BYTES;
    wire store_shape_ok =
        (store_live.status == STORE_OK && store_record_ok && store_live.committed_bytes == RECORD_BYTES)
        || ((store_live.status == STORE_BAD_SCOPE || store_live.status == STORE_RECORD_FAIL)
            && store_live.committed_bytes == 0)
        || (store_live.status == STORE_WRITE_FAIL && store_record_ok
            && (store_live.committed_bytes == 0 || store_live.committed_bytes == 8'd64))
        || (store_live.status == STORE_PROTOCOL && (store_live.committed_bytes == 0
            || (store_record_ok && store_live.committed_bytes == 8'd64)));
    // Faults can prevent a first offer. A sampled stalled offer cannot be
    // canceled by a later diagnostic, on either child interface.
    wire new_offer_ok = !service_protocol_fault && !fault_now;
    wire store_cmd_valid = !reset && state_q == S_STORE_OFFER && (store_offer_held_q || new_offer_ok);
    wire store_rsp_ready = !reset && state_q == S_STORE_WAIT && scratch_q
                         && store_rsp_tag == job_q.epoch && store_shape_ok;
    wire store_rsp_fire = store_rsp_valid && store_rsp_ready;

    wire tile_bind_ready, tile_rsp_valid;
    wire [31:0] tile_rsp_epoch;
    wire tile_rsp_success;
    wire [1:0][31:0] tile_rsp_member_seq;
    wire [1:0][2:0] tile_rsp_member_kind;
    wire [1:0][7:0] tile_rsp_member_status;
    wire [1:0][31:0] tile_rsp_member_bytes;
    wire [1:0] tile_rsp_member_projected;
    wire [TAG_WIDTH-1:0] tile_rsp_raw_tag;
    wire [2:0] tile_rsp_raw_publish_status;
    wire [7:0] tile_rsp_raw_publish_committed_bytes;
    wire tile_rsp_raw_fetch_valid;
    wire [2:0] tile_rsp_raw_fetch_status;
    wire [1:0] tile_rsp_raw_fetch_meta_beats;
    wire tile_rsp_raw_fetch_corrected;
    wire tile_rsp_raw_child_valid;
    wire [2:0] tile_rsp_raw_agg_cta_mask;
    wire [2:0] tile_rsp_raw_agg_notified_mask;
    wire [1:0] tile_rsp_raw_agg_outcome;
    wire [3:0] tile_rsp_raw_agg_status;
    wire [2:0] tile_rsp_raw_agg_codec_status;
    wire [2:0][COUNT_WIDTH-1:0] tile_rsp_raw_agg_bytes;
    wire tile_rsp_raw_lease_protocol_fault;
    wire tile_bind_valid = !reset && state_q == S_BIND_OFFER && (bind_offer_held_q || new_offer_ok);
    wire group_identity = lease_active && lease_epoch == job_q.epoch && lease_member_seq == job_q.seq;
    wire group_rsp_match = group_identity && tile_rsp_epoch == job_q.epoch && tile_rsp_raw_tag == job_q.epoch
                        && tile_rsp_member_seq == job_q.seq;
    assign rsp_group_valid = !reset && state_q == S_GROUP && tile_rsp_valid && group_rsp_match;
    wire tile_rsp_ready = rsp_group_valid && rsp_ready;
    wire tile_rsp_fire = tile_rsp_valid && tile_rsp_ready;

    // The P66 raw/member result remains held at its owner. We do not take
    // it into a separate queue to advance P66 before the actual host edge.
    assign rsp_valid = !reset && (state_q == S_PREP_RESULT || rsp_group_valid);
    assign rsp_epoch = rsp_group_valid ? tile_rsp_epoch : job_q.epoch;
    assign rsp_status = rsp_group_valid ? (tile_rsp_success ? GROUP_OK : GROUP_FAIL) : prep_status_q;
    assign rsp_store_valid = rsp_valid && store_seen_q;
    assign rsp_store_status = store_paid_q.status;
    assign rsp_store_verify_valid = store_paid_q.verify_valid;
    assign rsp_store_verify_status = store_paid_q.verify_status;
    assign rsp_store_source_valid = store_paid_q.source_valid;
    assign rsp_store_source_status = store_paid_q.source_status;
    assign rsp_store_source_bytes = store_paid_q.source_bytes;
    assign rsp_store_source_prefix_corrected = store_paid_q.source_prefix_corrected;
    assign rsp_store_gzip_valid = store_paid_q.gzip_valid;
    assign rsp_store_gzip_status = store_paid_q.gzip_status;
    assign rsp_store_raw_error = store_paid_q.raw_error;
    assign rsp_store_staged_bytes = store_paid_q.staged_bytes;
    assign rsp_store_committed_bytes = store_paid_q.committed_bytes;
    assign rsp_success = rsp_group_valid ? tile_rsp_success : '0;
    assign rsp_member_seq = rsp_group_valid ? tile_rsp_member_seq : '0;
    assign rsp_member_kind = rsp_group_valid ? tile_rsp_member_kind : '0;
    assign rsp_member_status = rsp_group_valid ? tile_rsp_member_status : '0;
    assign rsp_member_bytes = rsp_group_valid ? tile_rsp_member_bytes : '0;
    assign rsp_member_projected = rsp_group_valid ? tile_rsp_member_projected : '0;
    assign rsp_raw_tag = rsp_group_valid ? tile_rsp_raw_tag : '0;
    assign rsp_raw_publish_status = rsp_group_valid ? tile_rsp_raw_publish_status : '0;
    assign rsp_raw_publish_committed_bytes = rsp_group_valid ? tile_rsp_raw_publish_committed_bytes : '0;
    assign rsp_raw_fetch_valid = rsp_group_valid ? tile_rsp_raw_fetch_valid : '0;
    assign rsp_raw_fetch_status = rsp_group_valid ? tile_rsp_raw_fetch_status : '0;
    assign rsp_raw_fetch_meta_beats = rsp_group_valid ? tile_rsp_raw_fetch_meta_beats : '0;
    assign rsp_raw_fetch_corrected = rsp_group_valid ? tile_rsp_raw_fetch_corrected : '0;
    assign rsp_raw_child_valid = rsp_group_valid ? tile_rsp_raw_child_valid : '0;
    assign rsp_raw_agg_cta_mask = rsp_group_valid ? tile_rsp_raw_agg_cta_mask : '0;
    assign rsp_raw_agg_notified_mask = rsp_group_valid ? tile_rsp_raw_agg_notified_mask : '0;
    assign rsp_raw_agg_outcome = rsp_group_valid ? tile_rsp_raw_agg_outcome : '0;
    assign rsp_raw_agg_status = rsp_group_valid ? tile_rsp_raw_agg_status : '0;
    assign rsp_raw_agg_codec_status = rsp_group_valid ? tile_rsp_raw_agg_codec_status : '0;
    assign rsp_raw_agg_bytes = rsp_group_valid ? tile_rsp_raw_agg_bytes : '0;
    assign rsp_raw_lease_protocol_fault = rsp_group_valid ? tile_rsp_raw_lease_protocol_fault : '0;

    wire retire_owned = state_q == S_RETIRE && scratch_q && group_identity;
    // All data debt is owned by P75 or P66, not by these transition
    // states. ACT/PRE/REF never generate a completion. Diagnose a return
    // accepted here on its current edge, before the child sticky PHY
    // flag registers; do not use this as an active-phase token scoreboard.
    wire no_phy_debt = state_q == S_IDLE || state_q == S_STORE_OFFER
                    || state_q == S_STORE_CHECK || state_q == S_BIND_OFFER || state_q == S_RETIRE_CHECK;
    wire unexpected_idle_completion = no_phy_debt && (|(phy_cpl_valid & phy_cpl_ready));
    // P66's READY and registered drain diagnostics use the old lease.
    // An owner attestation cannot belong to a group not yet bound or
    // already retired, even if a new grant would otherwise fire now.
    wire unexpected_unowned_drain = no_phy_debt && !lease_active && (|owner_drain_valid);
    assign fault_now = unexpected_idle_completion || unexpected_unowned_drain || guard_protocol_fault
                  || (|phy_protocol_fault) || (|refresh_overdue)
                  || (|store_read_protocol_fault) || store_source_protocol_fault
                  || store_verify_protocol_fault || store_protocol_fault
                  || tile_protocol_fault || group_protocol_fault || (|member_protocol_fault)
                  || (|mailbox_protocol_fault) || projector_protocol_fault || service_lease_protocol_fault
                  || publish_protocol_fault || fetch_protocol_fault || payload_guard_protocol_fault
                  || receiver_protocol_fault || dispatch_protocol_fault
                  || (|aperture_protocol_fault) || (|island_protocol_fault)
                  || (|control_protocol_fault) || (|drain_protocol_fault)
                  || (store_rsp_valid && !store_rsp_ready)
                  || (tile_rsp_valid && !rsp_group_valid)
                  || ((state_q == S_GROUP || state_q == S_RETIRE) && !group_identity)
                  || (group_retire_fire && !retire_owned)
                  || (state_q == S_RETIRE_CHECK && lease_active);
    assign cmd_ready = !reset && CONFIG_OK && state_q == S_IDLE && !service_protocol_fault && !fault_now
                     && (!context_ok || tile_bind_ready);
    wire cmd_fire = cmd_valid && cmd_ready;
    assign scratch_lease_active = !reset && scratch_q;
    assign scratch_lease_epoch = scratch_lease_active ? job_q.epoch : '0;
    // Like preparation, release checks registered diagnostics one edge
    // after the genuine event. No caller can open a new lease on that edge.
    assign scratch_release_fire = !reset && state_q == S_RETIRE_CHECK && scratch_q
                               && !lease_active && !service_protocol_fault && !fault_now;
    assign busy = !reset && state_q != S_IDLE;
    assign quarantined = !reset && (service_protocol_fault || group_quarantined || state_q == S_PARKED
                                  || (state_q == S_PREP_RESULT && scratch_q));

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= S_IDLE;
            job_q <= '0;
            payload_end_q <= '0;
            store_paid_q <= '0;
            scratch_q <= 1'b0;
            store_seen_q <= 1'b0;
            store_offer_held_q <= 1'b0;
            bind_offer_held_q <= 1'b0;
            prep_status_q <= BAD_SCOPE;
            service_protocol_fault <= 1'b0;
        end else begin
            if (fault_now)
                service_protocol_fault <= 1'b1;
            case (state_q)
                S_IDLE: if (cmd_fire) begin
                    job_q <= candidate;
                    payload_end_q <= '0;
                    store_paid_q <= '0;
                    store_seen_q <= 1'b0;
                    scratch_q <= context_ok;
                    prep_status_q <= BAD_SCOPE;
                    state_q <= context_ok ? S_STORE_OFFER : S_PREP_RESULT;
                end
                S_STORE_OFFER: begin
                    if (!store_cmd_valid) begin
                        prep_status_q <= PREP_PROTOCOL;
                        state_q <= S_PREP_RESULT;
                    end else if (store_cmd_ready) begin
                        store_offer_held_q <= 1'b0;
                        state_q <= S_STORE_WAIT;
                    end else begin
                        store_offer_held_q <= 1'b1;
                    end
                end
                S_STORE_WAIT: if (store_rsp_fire) begin
                    store_paid_q <= store_live;
                    store_seen_q <= 1'b1;
                    state_q <= S_STORE_CHECK;
                end
                S_STORE_CHECK: begin
                    // The source/store can raise a registered fault on the
                    // old receipt edge. This later edge alone grants bind.
                    if (service_protocol_fault || fault_now || store_paid_q.status == STORE_PROTOCOL) begin
                        prep_status_q <= PREP_PROTOCOL;
                        service_protocol_fault <= 1'b1;
                        state_q <= S_PREP_RESULT;
                    end else if (store_paid_q.status != STORE_OK) begin
                        prep_status_q <= STORE_FAIL;
                        state_q <= S_PREP_RESULT;
                    end else begin
                        payload_end_q <= SCRATCH_BASE + 32'(store_paid_q.committed_bytes);
                        state_q <= S_BIND_OFFER;
                    end
                end
                S_BIND_OFFER: begin
                    if (!tile_bind_valid) begin
                        prep_status_q <= PREP_PROTOCOL;
                        state_q <= S_PREP_RESULT;
                    end else if (tile_bind_ready) begin
                        bind_offer_held_q <= 1'b0;
                        state_q <= S_GROUP;
                    end else begin
                        bind_offer_held_q <= 1'b1;
                    end
                end
                S_GROUP: if (tile_rsp_fire)
                    state_q <= tile_rsp_success ? S_RETIRE : S_PARKED;
                S_RETIRE: if (group_retire_fire)
                    state_q <= retire_owned ? S_RETIRE_CHECK : S_PARKED;
                S_RETIRE_CHECK: begin
                    if (scratch_release_fire) begin
                        scratch_q <= 1'b0;
                        state_q <= S_IDLE;
                    end else begin
                        state_q <= S_PARKED;
                    end
                end
                S_PREP_RESULT: if (rsp_valid && rsp_ready)
                    state_q <= scratch_q ? S_PARKED : S_IDLE;
                S_PARKED: begin end
                default: begin
                    state_q <= S_PARKED;
                    service_protocol_fault <= 1'b1;
                end
            endcase
        end
    end

    `SCOPE_IO_SWITCH (1);

    wire [5:0] guard_req_valid, guard_req_ready, guard_rsp_valid, guard_rsp_ready;
    wire [5:0] guard_rsp_corrected, guard_rsp_error;
    wire [1:0] guard_req_op [6], guard_rsp_op [6];
    wire [24:0] guard_req_beat [6];
    wire [7:0] guard_req_tag [6], guard_rsp_tag [6];
    wire [511:0] guard_req_data [6], guard_rsp_data [6];
    wire [63:0] guard_req_strobe [6];

    wire [2:0][1:0] group_req_op, group_rsp_op;
    wire [2:0][24:0] group_req_beat;
    wire [2:0][7:0] group_req_tag, group_rsp_tag;
    wire [2:0][511:0] group_req_data, group_rsp_data;
    wire [2:0][63:0] group_req_strobe;
    for (genvar c = 0; c < 3; ++c) begin : g_group_guard
        assign guard_req_op[c] = group_req_op[c];
        assign guard_req_beat[c] = group_req_beat[c];
        assign guard_req_tag[c] = group_req_tag[c];
        assign guard_req_data[c] = group_req_data[c];
        assign guard_req_strobe[c] = group_req_strobe[c];
        assign group_rsp_op[c] = guard_rsp_op[c];
        assign group_rsp_tag[c] = guard_rsp_tag[c];
        assign group_rsp_data[c] = guard_rsp_data[c];
    end

    wire [1:0][1:0] store_rd_req_op, store_rd_rsp_op;
    wire [1:0][24:0] store_rd_req_beat;
    wire [1:0][7:0] store_rd_req_tag, store_rd_rsp_tag;
    wire [1:0][511:0] store_rd_req_data, store_rd_rsp_data;
    wire [1:0][63:0] store_rd_req_strobe;
    for (genvar r = 0; r < 2; ++r) begin : g_store_read_guard
        localparam integer CLIENT = 3 + r;
        assign guard_req_op[CLIENT] = store_rd_req_op[r];
        assign guard_req_beat[CLIENT] = store_rd_req_beat[r];
        assign guard_req_tag[CLIENT] = store_rd_req_tag[r];
        assign guard_req_data[CLIENT] = store_rd_req_data[r];
        assign guard_req_strobe[CLIENT] = store_rd_req_strobe[r];
        assign store_rd_rsp_op[r] = guard_rsp_op[CLIENT];
        assign store_rd_rsp_tag[r] = guard_rsp_tag[CLIENT];
        assign store_rd_rsp_data[r] = guard_rsp_data[CLIENT];
    end

    VX_de_gzip_readahead_store #(
        .ADDR_WIDTH(32), .HBM_ADDR_WIDTH(25), .JOB_TAG_BITS(32), .GUARD_TAG_BITS(8), .RECORD_BYTES(128)
    ) u_store (
        .clk, .reset,
        .cmd_valid(store_cmd_valid), .cmd_ready(store_cmd_ready), .cmd_tag(job_q.epoch),
        .cmd_base(job_q.source_addr), .cmd_bytes(job_q.source_bytes),
        .cmd_window_base(SOURCE_WINDOW_BASE), .cmd_window_end(SOURCE_WINDOW_END),
        .cmd_dst_addr(SCRATCH_BASE), .cmd_dst_window_base(SCRATCH_BASE), .cmd_dst_window_end(32'(SCRATCH_END)),
        .rd_req_valid(guard_req_valid[4:3]), .rd_req_ready(guard_req_ready[4:3]),
        .rd_req_op(store_rd_req_op), .rd_req_beat(store_rd_req_beat), .rd_req_tag(store_rd_req_tag),
        .rd_req_data(store_rd_req_data), .rd_req_strobe(store_rd_req_strobe),
        .rd_rsp_valid(guard_rsp_valid[4:3]), .rd_rsp_ready(guard_rsp_ready[4:3]),
        .rd_rsp_op(store_rd_rsp_op), .rd_rsp_tag(store_rd_rsp_tag), .rd_rsp_data(store_rd_rsp_data),
        .rd_rsp_corrected(guard_rsp_corrected[4:3]), .rd_rsp_error(guard_rsp_error[4:3]),
        .wr_req_valid(guard_req_valid[5]), .wr_req_ready(guard_req_ready[5]), .wr_req_op(guard_req_op[5]),
        .wr_req_beat(guard_req_beat[5]), .wr_req_tag(guard_req_tag[5]),
        .wr_req_data(guard_req_data[5]), .wr_req_strobe(guard_req_strobe[5]),
        .wr_rsp_valid(guard_rsp_valid[5]), .wr_rsp_ready(guard_rsp_ready[5]), .wr_rsp_op(guard_rsp_op[5]),
        .wr_rsp_tag(guard_rsp_tag[5]), .wr_rsp_data(guard_rsp_data[5]),
        .wr_rsp_corrected(guard_rsp_corrected[5]), .wr_rsp_error(guard_rsp_error[5]),
        .rsp_valid(store_rsp_valid), .rsp_ready(store_rsp_ready), .rsp_tag(store_rsp_tag),
        .rsp_status(store_live.status), .rsp_verify_valid(store_live.verify_valid),
        .rsp_verify_status(store_live.verify_status), .rsp_source_valid(store_live.source_valid),
        .rsp_source_status(store_live.source_status), .rsp_source_bytes(store_live.source_bytes),
        .rsp_source_prefix_corrected(store_live.source_prefix_corrected),
        .rsp_gzip_valid(store_live.gzip_valid), .rsp_gzip_status(store_live.gzip_status),
        .rsp_raw_error(store_live.raw_error), .rsp_staged_bytes(store_live.staged_bytes),
        .rsp_committed_bytes(store_live.committed_bytes),
        .rd_guard_protocol_fault(store_read_protocol_fault),
        .source_protocol_fault(store_source_protocol_fault), .verify_protocol_fault(store_verify_protocol_fault),
        .store_protocol_fault
    );

    VX_dxa_v2_rv64_guarded_role_pair_tile #(
        .INSTANCE_ID(INSTANCE_ID), .MMIO_BASE(MMIO_BASE), .BAR_SLOT(BAR_SLOT), .RESIDENT_WID(RESIDENT_WID),
        .ADDR_WIDTH(32), .DIM_WIDTH(DIM_WIDTH), .GUARD_TAG_WIDTH(8), .DE_HISTORY_BYTES(512)
    ) u_tile (
        `SCOPE_IO_BIND(0)
        .clk, .reset,
`ifdef PERF_ENABLE
        .sysmem_perf,
`endif
        .bind_valid(tile_bind_valid), .bind_ready(tile_bind_ready),
        .bind_epoch(tile_job.epoch), .bind_seq(tile_job.seq), .bind_phase(tile_job.phase),
        .bind_pc(tile_job.pc), .bind_entry(tile_job.entry),
        .bind_desc_addr(DESCRIPTOR_BASE), .bind_desc_window_base(DESCRIPTOR_BASE),
        .bind_desc_window_end(32'(DESCRIPTOR_END)), .bind_payload_window_base(SCRATCH_BASE),
        .bind_payload_window_end(payload_end_q),
        .bind_lmem_base(tile_job.lmem_base), .bind_lmem_window_base(tile_job.lmem_window_base),
        .bind_lmem_window_end(tile_job.lmem_window_end),
        .bind_rank(3'd5), .bind_elem_log2(tile_job.elem_log2), .bind_source_base(SCRATCH_BASE),
        .bind_shape({DIM_WIDTH'(0), tile_job.shape}), .bind_extent(tile_job.extent), .bind_origin(tile_job.origin),
        .bind_strides({32'd0, tile_job.strides}), .bind_expected_bytes(tile_job.expected_bytes),
        .bind_oob_fill(tile_job.oob_fill), .bind_swizzle(tile_job.swizzle), .bind_im2col(1'b1),
        .bind_batch(tile_job.batch), .bind_step(tile_job.step), .bind_dilation(tile_job.dilation),
        .bind_pad(tile_job.pad), .bind_decompress(1'b0), .bind_codec(2'b0), .bind_input_bytes(32'b0),
        .icache_bus_if, .ordinary_bus_if, .dcr_bus_if, .ordinary_path_empty, .ordinary_owner_drained,
        .instruction_owner_drained, .dma_owner_drained, .control_owner_drained,
        .guard_req_valid(guard_req_valid[2:0]), .guard_req_ready(guard_req_ready[2:0]),
        .guard_req_op(group_req_op), .guard_req_beat(group_req_beat), .guard_req_tag(group_req_tag),
        .guard_req_data(group_req_data), .guard_req_strobe(group_req_strobe),
        .guard_rsp_valid(guard_rsp_valid[2:0]), .guard_rsp_ready(guard_rsp_ready[2:0]),
        .guard_rsp_op(group_rsp_op), .guard_rsp_tag(group_rsp_tag), .guard_rsp_data(group_rsp_data),
        .guard_rsp_corrected(guard_rsp_corrected[2:0]), .guard_rsp_error(guard_rsp_error[2:0]),
        .program_ack_allow, .txbar_allow,
        .owner_drain_valid, .owner_drain_ready, .owner_drain_epoch, .owner_drain_seq,
        .rsp_valid(tile_rsp_valid), .rsp_ready(tile_rsp_ready), .rsp_epoch(tile_rsp_epoch),
        .rsp_success(tile_rsp_success), .rsp_member_seq(tile_rsp_member_seq),
        .rsp_member_kind(tile_rsp_member_kind), .rsp_member_status(tile_rsp_member_status),
        .rsp_member_bytes(tile_rsp_member_bytes), .rsp_member_projected(tile_rsp_member_projected),
        .rsp_raw_tag(tile_rsp_raw_tag), .rsp_raw_publish_status(tile_rsp_raw_publish_status),
        .rsp_raw_publish_committed_bytes(tile_rsp_raw_publish_committed_bytes),
        .rsp_raw_fetch_valid(tile_rsp_raw_fetch_valid),
        .rsp_raw_fetch_status(tile_rsp_raw_fetch_status),
        .rsp_raw_fetch_meta_beats(tile_rsp_raw_fetch_meta_beats),
        .rsp_raw_fetch_corrected(tile_rsp_raw_fetch_corrected),
        .rsp_raw_child_valid(tile_rsp_raw_child_valid),
        .rsp_raw_agg_cta_mask(tile_rsp_raw_agg_cta_mask),
        .rsp_raw_agg_notified_mask(tile_rsp_raw_agg_notified_mask),
        .rsp_raw_agg_outcome(tile_rsp_raw_agg_outcome), .rsp_raw_agg_status(tile_rsp_raw_agg_status),
        .rsp_raw_agg_codec_status(tile_rsp_raw_agg_codec_status),
        .rsp_raw_agg_bytes(tile_rsp_raw_agg_bytes),
        .rsp_raw_lease_protocol_fault(tile_rsp_raw_lease_protocol_fault), .lease_active, .lease_epoch,
        .lease_member_seq, .member_admitted, .member_claimed, .member_program_acked,
        .member_owner_drained, .member_expect_applied, .member_arrive_applied, .member_wait_applied,
        .member_txbar_applied, .member_quarantined, .member_settled, .group_quarantined,
        .group_retire_fire, .group_protocol_fault, .member_protocol_fault, .mailbox_protocol_fault,
        .projector_protocol_fault, .service_lease_protocol_fault, .publish_protocol_fault,
        .fetch_protocol_fault, .payload_guard_protocol_fault, .receiver_protocol_fault,
        .dispatch_protocol_fault, .payload_hbm_corrected_pulse, .kmu_busy, .kmu_admit_fire, .core_busy,
        .lsu_busy, .dcache_path_empty, .instruction_path_idle, .dma_path_idle,
        .island_transport_drained, .lane_sealed, .owner_drain_fire, .legacy_dxa_req_valid,
        .legacy_dxa_req_ready, .legacy_txbar_valid, .legacy_txbar_ready, .legacy_txbar_addr,
        .legacy_txbar_done, .global_wctl_offer, .global_fabric_req_valid, .aperture_protocol_fault,
        .island_protocol_fault, .control_protocol_fault, .drain_protocol_fault, .tile_protocol_fault
    );

    VX_hbm3e_guarded_top #(
        .CLIENTS(6), .CHANNELS(2), .BANKS(8), .GROUPS(4), .ROW_BITS(15), .COL_BITS(6),
        .DATA_BITS(512), .CLIENT_TAG_BITS(8), .NATIVE_TAG_BITS(8), .GUARD_DEPTH(8),
        .CHANNEL_SLOTS(8), .PHY_GENERATION_BITS(3)
    ) u_guarded (
        .clk, .reset,
        .req_valid(guard_req_valid), .req_ready(guard_req_ready), .req_op(guard_req_op),
        .req_beat(guard_req_beat), .req_tag(guard_req_tag), .req_data(guard_req_data), .req_strobe(guard_req_strobe),
        .rsp_valid(guard_rsp_valid), .rsp_ready(guard_rsp_ready), .rsp_op(guard_rsp_op),
        .rsp_tag(guard_rsp_tag), .rsp_data(guard_rsp_data), .rsp_corrected(guard_rsp_corrected),
        .rsp_error(guard_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
        .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token,
        .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault
    );

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        (unexpected_idle_completion || unexpected_unowned_drain) |-> !cmd_ready && !scratch_release_fire
            && (!store_cmd_valid || store_offer_held_q) && (!tile_bind_valid || bind_offer_held_q));
    assert property (@(posedge clk) disable iff (reset)
        (unexpected_idle_completion || unexpected_unowned_drain) |=> service_protocol_fault);
    assert property (@(posedge clk) disable iff (reset)
        $rose(tile_bind_valid) |-> $past(state_q == S_STORE_CHECK && store_seen_q
            && store_paid_q.status == STORE_OK && !fault_now && !service_protocol_fault));
    assert property (@(posedge clk) disable iff (reset)
        tile_bind_valid |-> scratch_q && store_seen_q && store_paid_q.committed_bytes == RECORD_BYTES
            && payload_end_q == 32'(SCRATCH_END));
    assert property (@(posedge clk) disable iff (reset)
        tile_bind_valid && !tile_bind_ready |=> tile_bind_valid && $stable({job_q, payload_end_q}));
    assert property (@(posedge clk) disable iff (reset)
        store_cmd_valid && !store_cmd_ready |=> store_cmd_valid && $stable(job_q));
    assert property (@(posedge clk) disable iff (reset)
        scratch_lease_active && !scratch_release_fire |=> scratch_lease_active && $stable(scratch_lease_epoch));
    assert property (@(posedge clk) disable iff (reset)
        scratch_release_fire |-> $past(group_retire_fire && retire_owned));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid &&
        $stable({rsp_epoch, rsp_status, rsp_store_valid, store_paid_q, rsp_group_valid,
                 rsp_success, rsp_member_seq, rsp_member_kind, rsp_member_status, rsp_member_bytes,
                 rsp_member_projected, rsp_raw_tag, rsp_raw_publish_status, rsp_raw_publish_committed_bytes,
                 rsp_raw_fetch_valid, rsp_raw_fetch_status, rsp_raw_fetch_meta_beats,
                 rsp_raw_fetch_corrected, rsp_raw_child_valid, rsp_raw_agg_cta_mask,
                 rsp_raw_agg_notified_mask, rsp_raw_agg_outcome, rsp_raw_agg_status,
                 rsp_raw_agg_codec_status, rsp_raw_agg_bytes, rsp_raw_lease_protocol_fault}));
    assert property (@(posedge clk) disable iff (reset)
        (|guard_req_valid[2:0]) |-> scratch_q && group_identity && (state_q == S_GROUP || state_q == S_RETIRE));
    assert property (@(posedge clk) disable iff (reset)
        (|guard_req_valid[5:3]) |-> scratch_q && state_q == S_STORE_WAIT && !lease_active);
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid[5] |-> guard_req_op[5] == 2'd1 && (&guard_req_strobe[5])
            && (guard_req_beat[5] == SCRATCH_BASE[30:6] || guard_req_beat[5] == SCRATCH_BASE[30:6] + 25'd1));
`endif
endmodule
