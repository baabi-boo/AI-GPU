// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// An opt-in pair of one-core RV64 worlds. The board owns the external
// memory links, clocks/resets and drain evidence, not a synthetic result.
module VX_dxa_v2_rv64_guarded_role_pair_tile import VX_gpu_pkg::*, VX_dxa_pkg::*; #(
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
    localparam integer TAG_WIDTH = 32,
    localparam integer COUNT_WIDTH = LMEM_ADDR_WIDTH + 1
) (
    `SCOPE_IO_DECL

    input wire clk,
    input wire reset,

`ifdef PERF_ENABLE
    input sysmem_perf_t sysmem_perf [2],
`endif

    input wire bind_valid,
    output wire bind_ready,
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
    VX_mem_bus_if.master ordinary_bus_if [2*DCACHE_NUM_REQS],
    VX_dcr_bus_if.slave dcr_bus_if [2],

    input wire [1:0] ordinary_path_empty,
    input wire [1:0] ordinary_owner_drained,
    input wire [1:0] instruction_owner_drained,
    input wire [1:0] dma_owner_drained,
    input wire [1:0] control_owner_drained,

    output wire [2:0] guard_req_valid,
    input wire [2:0] guard_req_ready,
    output wire [2:0][1:0] guard_req_op,
    output wire [2:0][24:0] guard_req_beat,
    output wire [2:0][GUARD_TAG_WIDTH-1:0] guard_req_tag,
    output wire [2:0][511:0] guard_req_data,
    output wire [2:0][63:0] guard_req_strobe,
    input wire [2:0] guard_rsp_valid,
    output wire [2:0] guard_rsp_ready,
    input wire [2:0][1:0] guard_rsp_op,
    input wire [2:0][GUARD_TAG_WIDTH-1:0] guard_rsp_tag,
    input wire [2:0][511:0] guard_rsp_data,
    input wire [2:0] guard_rsp_corrected,
    input wire [2:0] guard_rsp_error,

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

    localparam integer MAILBOX_TAG_WIDTH = DCACHE_TAG_WIDTH + $clog2(DCACHE_NUM_REQS);
    localparam logic [4:0] LAST_KMU_DCR_WORD = 5'd19;
    `STATIC_ASSERT(`VX_DCR_KMU_STATE_END - `VX_DCR_KMU_STATE_BEGIN == 20,
                   ("private KMU launch window no longer has twenty stock DCR words"))
    if (`VX_CFG_XLEN != 64 || `VX_CFG_NUM_SFU_BLOCKS != 1 || `VX_CFG_NUM_CORES != 1
        || `VX_CFG_NUM_CLUSTERS != 1 || `VX_CFG_VM_ENABLED != 0 || `EXT_GFX_ANY_ENABLED != 0
        || `VX_CFG_TCU_WGMMA_ENABLED != 0 || LMEM_ADDR_WIDTH != `VX_CFG_LMEM_LOG_SIZE
        || MMIO_BASE[0] == 0 || MMIO_BASE[1] == 0) begin : g_geometry
        initial $fatal(1, "guarded-role tile requires two independent RV64 one-core worlds");
    end

    `SCOPE_IO_SWITCH (2);

    VX_kmu_bus_if kmu_source_if [2] ();
    VX_kmu_bus_if kmu_admitted_if [2] ();
    VX_dcr_bus_if island_dcr_if [2] ();
    VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(MAILBOX_TAG_WIDTH)) mailbox_if [2] ();
    VX_mem_bus_if #(
        .DATA_SIZE(DXA_LMEM_WORD_SIZE), .TAG_WIDTH(DXA_LMEM_OUT_TAG_W),
        .ATTR_WIDTH(DXA_LMEM_ATTR_W), .ADDR_WIDTH(DXA_LMEM_ADDR_W)
    ) owner_dma_if [2] ();
    VX_warp_shared_if wctl_if [2] ();
    VX_warp_shared_if shared_if [2] ();
    VX_txbar_bus_if txbar_if [2] ();

    typedef enum logic [1:0] {BOOT_IDLE, BOOT_WRITE, BOOT_SETTLE, BOOT_START} boot_t;
    boot_t boot_q;
    logic [4:0] dcr_index_q;
    logic lease_q, host_paid_q;
    logic [TAG_WIDTH-1:0] epoch_q;
    logic [1:0][31:0] seq_q;
    logic [1:0][63:0] pc_q, entry_q;
    logic [1:0] sealed_q, flush_open_q, control_read_q, flush_read_q;

    wire pair_bind_ready, pair_rsp_valid, pair_rsp_ready, pair_lease_active;
    wire [TAG_WIDTH-1:0] pair_lease_epoch;
    wire [1:0][31:0] pair_lease_seq;
    wire pair_quarantined, pair_retire_fire;
    wire [1:0] pair_drain_ready, seal_matches, core_control_drained;
    wire [1:0] kmu_offer, control_offer, control_late, transport_late, unexpected_control_response;
    wire sources_idle = !(|kmu_busy) && !(|kmu_offer);
    wire command_debt_empty = !(|flush_open_q) && !(|control_read_q);
    wire physical_paths_idle = (&island_transport_drained) && sources_idle;
    wire identity_exact = pair_lease_active && pair_lease_epoch == epoch_q && pair_lease_seq == seq_q;
    wire scope_fault = (pair_lease_active != lease_q) || (lease_q && !identity_exact);
    wire boot_pending = boot_q != BOOT_IDLE;
    wire pair_receipt_fault = pair_rsp_valid
                           && (rsp_epoch != epoch_q || rsp_raw_tag != epoch_q || rsp_member_seq != seq_q);
    wire hard_fault_now = scope_fault || pair_receipt_fault || (boot_pending && !sources_idle)
                       || (|island_protocol_fault) || (|aperture_protocol_fault)
                       || (|control_late) || (|transport_late) || (|unexpected_control_response);

    assign lease_active = !reset && lease_q;
    assign lease_epoch = lease_active ? epoch_q : '0;
    assign lease_member_seq = lease_active ? seq_q : '0;
    assign lane_sealed = lease_active ? sealed_q : '0;
    // This private transfer exists only on the already qualified public
    // edge. P64's bind READY does not depend on its bind VALID.
    assign bind_ready = !reset && !lease_q && !boot_pending && physical_paths_idle
                     && command_debt_empty && !(|control_offer) && !tile_protocol_fault
                     && !hard_fault_now && pair_bind_ready;
    wire bind_fire = bind_valid && bind_ready;

    // The stock KMUs consume these real DCR writes with no ready signal.
    // Program before starting: cluster size and LMEM alignment register
    // one cycle behind their configuration. No operational DCR can
    // change a held stock launch packet.
    wire boot_enabled = !reset && lease_q && identity_exact && sources_idle
                     && !tile_protocol_fault && !hard_fault_now;
    wire kmu_dcr_write = boot_q == BOOT_WRITE && boot_enabled;
    wire kmu_start = boot_q == BOOT_START && boot_enabled;
    wire [VX_DCR_ADDR_WIDTH-1:0] kmu_dcr_addr =
        VX_DCR_ADDR_WIDTH'(`VX_DCR_KMU_STATE_BEGIN) + VX_DCR_ADDR_WIDTH'(dcr_index_q);

    assign group_quarantined = lease_active && (pair_quarantined || tile_protocol_fault || hard_fault_now);
    wire release_window = lease_active && identity_exact && (&sealed_q) && physical_paths_idle
                       && command_debt_empty && !boot_pending && !group_quarantined;
    // P64 retains its immutable original and both member receipts while
    // the public host is stalled. A real external acceptance records one
    // credit. Holding that credit lets us retain a bad late scope without
    // ever retracting or re-presenting a public response.
    assign rsp_valid = !reset && pair_rsp_valid && !host_paid_q;
    wire host_rsp_fire = rsp_valid && rsp_ready;
    assign pair_rsp_ready = !reset && host_paid_q && (!rsp_success || release_window);
    // Re-evaluate actual physical closure on the native common edge.
    // Even a native retirement during a late fault cannot free the tile.
    assign group_retire_fire = pair_retire_fire && release_window;

    always_ff @(posedge clk) begin
        if (reset) begin
            boot_q <= BOOT_IDLE;
            dcr_index_q <= '0;
            lease_q <= 1'b0;
            host_paid_q <= 1'b0;
            epoch_q <= '0;
            seq_q <= '0;
            pc_q <= '0;
            entry_q <= '0;
            sealed_q <= '0;
            tile_protocol_fault <= 1'b0;
        end else begin
            if (hard_fault_now || (pair_retire_fire && !release_window))
                tile_protocol_fault <= 1'b1;
            if (bind_fire) begin
                lease_q <= 1'b1;
                epoch_q <= bind_epoch;
                seq_q <= bind_seq;
                pc_q <= bind_pc;
                entry_q <= bind_entry;
                sealed_q <= '0;
                host_paid_q <= 1'b0;
            end else if (group_retire_fire) begin
                lease_q <= 1'b0;
                sealed_q <= '0;
                host_paid_q <= 1'b0;
            end else begin
                sealed_q <= sealed_q | owner_drain_fire;
                host_paid_q <= host_paid_q || host_rsp_fire;
            end
            case (boot_q)
                BOOT_IDLE: if (bind_fire) begin
                    boot_q <= BOOT_WRITE;
                    dcr_index_q <= '0;
                end
                BOOT_WRITE: if (kmu_dcr_write) begin
                    if (dcr_index_q == LAST_KMU_DCR_WORD)
                        boot_q <= BOOT_SETTLE;
                    else
                        dcr_index_q <= dcr_index_q + 5'd1;
                end
                BOOT_SETTLE: if (boot_enabled)
                    boot_q <= BOOT_START;
                BOOT_START: if (kmu_start)
                    boot_q <= BOOT_IDLE;
                default: begin
                    tile_protocol_fault <= 1'b1;
                    boot_q <= BOOT_IDLE;
                end
            endcase
        end
    end

    for (genvar r = 0; r < 2; ++r) begin : g_lane
        logic [VX_DCR_DATA_WIDTH-1:0] kmu_dcr_data;
        always_comb begin
            case (kmu_dcr_addr)
                `VX_DCR_KMU_STARTUP_ADDR0: kmu_dcr_data = VX_DCR_DATA_WIDTH'(pc_q[r][31:0]);
                `VX_DCR_KMU_STARTUP_ADDR1: kmu_dcr_data = VX_DCR_DATA_WIDTH'(pc_q[r][63:32]);
                `VX_DCR_KMU_KERNEL_ENTRY0: kmu_dcr_data = VX_DCR_DATA_WIDTH'(entry_q[r][31:0]);
                `VX_DCR_KMU_KERNEL_ENTRY1: kmu_dcr_data = VX_DCR_DATA_WIDTH'(entry_q[r][63:32]);
                `VX_DCR_KMU_STARTUP_ARG0: kmu_dcr_data = VX_DCR_DATA_WIDTH'(seq_q[r]);
                `VX_DCR_KMU_BLOCK_DIM_X, `VX_DCR_KMU_BLOCK_DIM_Y, `VX_DCR_KMU_BLOCK_DIM_Z,
                `VX_DCR_KMU_GRID_DIM_X, `VX_DCR_KMU_GRID_DIM_Y, `VX_DCR_KMU_GRID_DIM_Z,
                `VX_DCR_KMU_CLUSTER_DIM_X, `VX_DCR_KMU_CLUSTER_DIM_Y, `VX_DCR_KMU_CLUSTER_DIM_Z,
                `VX_DCR_KMU_BLOCK_SIZE: kmu_dcr_data = VX_DCR_DATA_WIDTH'(1);
                `VX_DCR_KMU_LMEM_SIZE: kmu_dcr_data = VX_DCR_DATA_WIDTH'(`VX_CFG_LMEM_SIZE);
                // A unit extent in every axis makes all three steps zero.
                `VX_DCR_KMU_STARTUP_ARG1,
                `VX_DCR_KMU_WARP_STEP_X, `VX_DCR_KMU_WARP_STEP_Y, `VX_DCR_KMU_WARP_STEP_Z:
                    kmu_dcr_data = '0;
                default: kmu_dcr_data = '0;
            endcase
        end

        assign kmu_offer[r] = kmu_source_if[r].valid;
        VX_kmu #(
            .INSTANCE_ID(`SFORMATF(("%s-role%0d-kmu", INSTANCE_ID, r)))
        ) u_kmu (
            .clk, .reset, .dcr_req_valid(kmu_dcr_write), .dcr_req_rw(1'b1),
            .dcr_req_addr(kmu_dcr_addr), .dcr_req_data(kmu_dcr_data),
            .start(kmu_start), .busy(kmu_busy[r]), .kmu_bus_if(kmu_source_if[r])
        );

        // Only the stock MPM reads and cache flush controls reach this
        // island's DCR port. Board command IDs are local (0 in both worlds).
        // A true flush read response settles the actual whole I/D flush.
        assign control_offer[r] = dcr_bus_if[r].req_valid;
        wire cfg_port_open = !reset && !boot_pending && !kmu_busy[r] && !kmu_offer[r] && !sealed_q[r];
        wire control_is_read = !dcr_bus_if[r].req_data.rw;
        wire target_local_core = dcr_bus_if[r].req_data.data[15:0] == 0;
        wire flush_address = dcr_bus_if[r].req_data.addr == `VX_DCR_BASE_CACHE_FLUSH;
        wire flush_mode = dcr_bus_if[r].req_data.data == 0
                       || dcr_bus_if[r].req_data.data == VX_DCR_DATA_WIDTH'(`VX_CACHE_FLUSH_L1_ONLY);
        wire flush_write_allowed = flush_address && !control_is_read && !flush_open_q[r] && flush_mode
                                && !core_busy[r] && !(|lsu_busy[r])
                                && (!lease_q || member_program_acked[r]);
        wire flush_read_allowed = flush_address && control_is_read && target_local_core && flush_open_q[r];
        wire mpm_read_allowed = dcr_bus_if[r].req_data.addr == `VX_DCR_BASE_MPM_VALUE
                             && control_is_read && target_local_core && !flush_open_q[r];
        wire control_take = control_offer[r] && cfg_port_open && !control_read_q[r]
                         && (flush_write_allowed || flush_read_allowed || mpm_read_allowed);
        assign island_dcr_if[r].req_valid = control_take;
        assign island_dcr_if[r].req_data = dcr_bus_if[r].req_data;
        wire control_return = !reset && island_dcr_if[r].rsp_valid && control_read_q[r];
        assign dcr_bus_if[r].rsp_valid = control_return;
        assign dcr_bus_if[r].rsp_data = island_dcr_if[r].rsp_data;
        assign unexpected_control_response[r] = !reset && island_dcr_if[r].rsp_valid && !control_read_q[r];

        assign control_late[r] = lease_active && sealed_q[r] && control_offer[r];
        assign transport_late[r] = lease_active && sealed_q[r] && (!island_transport_drained[r]
                                || kmu_busy[r] || kmu_offer[r] || control_read_q[r] || flush_open_q[r]);
        assign core_control_drained[r] = control_owner_drained[r] && !boot_pending
                                      && !control_read_q[r] && !flush_open_q[r]
                                      && !kmu_busy[r] && !kmu_offer[r];

        // Checked at the actual acceptance edge, not snapshotted on an
        // earlier optimistic READY. P63's ready doesn't depend on valid;
        // its private qualified pulse can never exist without handshake.
        assign seal_matches[r] = lease_active && identity_exact
                              && owner_drain_epoch[r] == epoch_q && owner_drain_seq[r] == seq_q[r];
        assign owner_drain_ready[r] = !reset && seal_matches[r] && !sealed_q[r] && member_admitted[r]
                                     && member_program_acked[r] && island_transport_drained[r]
                                     && core_control_drained[r] && !control_offer[r]
                                     && !island_protocol_fault[r] && !aperture_protocol_fault[r]
                                     && pair_drain_ready[r];
        assign owner_drain_fire[r] = owner_drain_valid[r] && owner_drain_ready[r];

        always_ff @(posedge clk) begin
            if (reset) begin
                flush_open_q[r] <= 1'b0;
                control_read_q[r] <= 1'b0;
                flush_read_q[r] <= 1'b0;
                control_protocol_fault[r] <= 1'b0;
                drain_protocol_fault[r] <= 1'b0;
            end else begin
                if (control_take && !control_is_read)
                    flush_open_q[r] <= 1'b1;
                if (control_take && control_is_read) begin
                    control_read_q[r] <= 1'b1;
                    flush_read_q[r] <= flush_address;
                end
                if (control_return) begin
                    control_read_q[r] <= 1'b0;
                    if (flush_read_q[r])
                        flush_open_q[r] <= 1'b0;
                end
                if ((control_offer[r] && !control_take) || unexpected_control_response[r])
                    control_protocol_fault[r] <= 1'b1;
                if (owner_drain_valid[r] && (!seal_matches[r] || sealed_q[r]))
                    drain_protocol_fault[r] <= 1'b1;
            end
        end

        VX_dxa_v2_guarded_role_island #(
            .INSTANCE_ID(`SFORMATF(("%s-role%0d", INSTANCE_ID, r))), .MMIO_BASE(MMIO_BASE[r]),
            .ORDINARY_READ_SLOTS(ORDINARY_READ_SLOTS), .IFETCH_MAX_PENDING(IFETCH_MAX_PENDING),
            .DMA_MAX_PENDING(DMA_MAX_PENDING)
        ) u_island (
            `SCOPE_IO_BIND(r)
            .clk,
            .reset,
            `ifdef PERF_ENABLE
            .sysmem_perf(sysmem_perf[r]),
            `endif
            .kmu_bus_if(kmu_admitted_if[r]),
            .dcr_bus_if(island_dcr_if[r]),
            .icache_bus_if(icache_bus_if[r * ICACHE_NUM_REQS +: ICACHE_NUM_REQS]),
            .ordinary_bus_if(ordinary_bus_if[r * DCACHE_NUM_REQS +: DCACHE_NUM_REQS]),
            .mailbox_bus_if(mailbox_if[r]),
            .dxa_lmem_bus_if(owner_dma_if[r]),
            .guarded_wctl_if(wctl_if[r]),
            .guarded_shared_if(shared_if[r]),
            .guarded_txbar_if(txbar_if[r]),
            .ordinary_path_empty(ordinary_path_empty[r]),
            .ordinary_owner_drained(ordinary_owner_drained[r]),
            .instruction_owner_drained(instruction_owner_drained[r]),
            .dma_owner_drained(dma_owner_drained[r]),
            .control_owner_drained(core_control_drained[r]),
            .kmu_admit_fire(kmu_admit_fire[r]),
            .core_busy(core_busy[r]),
            .lsu_busy(lsu_busy[r]),
            .dcache_path_empty(dcache_path_empty[r]),
            .instruction_path_idle(instruction_path_idle[r]),
            .dma_path_idle(dma_path_idle[r]),
            .transport_drained(island_transport_drained[r]),
            .legacy_dxa_req_valid(legacy_dxa_req_valid[r]),
            .legacy_dxa_req_ready(legacy_dxa_req_ready[r]),
            .legacy_txbar_valid(legacy_txbar_valid[r]),
            .legacy_txbar_ready(legacy_txbar_ready[r]),
            .legacy_txbar_addr(legacy_txbar_addr[r]),
            .legacy_txbar_done(legacy_txbar_done[r]),
            .global_wctl_offer(global_wctl_offer[r]),
            .global_fabric_req_valid(global_fabric_req_valid[r]),
            .aperture_protocol_fault(aperture_protocol_fault[r]),
            .island_protocol_fault(island_protocol_fault[r])
        );

`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset)
            owner_drain_fire[r] |-> pair_drain_ready[r] && seal_matches[r] && member_program_acked[r]
            && island_transport_drained[r] && !sealed_q[r] && !control_offer[r]);
        assert property (@(posedge clk) disable iff (reset)
            $rose(sealed_q[r]) |-> $past(owner_drain_fire[r]));
        assert property (@(posedge clk) disable iff (reset)
            sealed_q[r] |-> !island_dcr_if[r].req_valid && !owner_drain_ready[r]);
        assert property (@(posedge clk) disable iff (reset)
            control_return |-> control_read_q[r] && island_dcr_if[r].rsp_valid);
        assert property (@(posedge clk) disable iff (reset)
            kmu_start |-> !kmu_busy[r] && !kmu_offer[r]);
`endif
    end

    VX_dxa_v2_rv64_guarded_role_pair_service #(
        .BYTE_ADDR_WIDTH(`VX_CFG_MEM_ADDR_WIDTH), .BUS_DATA_BYTES(DCACHE_WORD_SIZE),
        .BUS_TAG_BITS(MAILBOX_TAG_WIDTH), .MMIO_BASE(MMIO_BASE), .BAR_SLOT(BAR_SLOT),
        .RESIDENT_WID(RESIDENT_WID), .ADDR_WIDTH(ADDR_WIDTH), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH),
        .DIM_WIDTH(DIM_WIDTH), .GUARD_TAG_WIDTH(GUARD_TAG_WIDTH), .LMEM_ENDPOINT_ROWS(LMEM_ENDPOINT_ROWS),
        .DE_HISTORY_BYTES(DE_HISTORY_BYTES), .PAYLOAD_READ_TAG(PAYLOAD_READ_TAG)
    ) u_pair (
        .clk,
        .reset,
        .bind_valid(bind_fire),
        .bind_ready(pair_bind_ready),
        .bind_epoch,
        .bind_seq,
        .bind_phase,
        .bind_pc,
        .bind_entry,
        .bind_desc_addr,
        .bind_desc_window_base,
        .bind_desc_window_end,
        .bind_payload_window_base,
        .bind_payload_window_end,
        .bind_lmem_base,
        .bind_lmem_window_base,
        .bind_lmem_window_end,
        .bind_rank,
        .bind_elem_log2,
        .bind_source_base,
        .bind_shape,
        .bind_extent,
        .bind_origin,
        .bind_strides,
        .bind_expected_bytes,
        .bind_oob_fill,
        .bind_swizzle,
        .bind_im2col,
        .bind_batch,
        .bind_step,
        .bind_dilation,
        .bind_pad,
        .bind_decompress,
        .bind_codec,
        .bind_input_bytes,
        .kmu_in_if(kmu_source_if),
        .kmu_out_if(kmu_admitted_if),
        .lsu_bus_if(mailbox_if),
        .wctl_if,
        .shared_if,
        .txbar_if,
        .owner_dma_if,
        .guard_req_valid,
        .guard_req_ready,
        .guard_req_op,
        .guard_req_beat,
        .guard_req_tag,
        .guard_req_data,
        .guard_req_strobe,
        .guard_rsp_valid,
        .guard_rsp_ready,
        .guard_rsp_op,
        .guard_rsp_tag,
        .guard_rsp_data,
        .guard_rsp_corrected,
        .guard_rsp_error,
        .program_ack_allow,
        .txbar_allow,
        .owner_drain_valid(owner_drain_fire),
        .owner_drain_ready(pair_drain_ready),
        .owner_drain_epoch,
        .owner_drain_seq,
        .rsp_valid(pair_rsp_valid),
        .rsp_ready(pair_rsp_ready),
        .rsp_epoch,
        .rsp_success,
        .rsp_member_seq,
        .rsp_member_kind,
        .rsp_member_status,
        .rsp_member_bytes,
        .rsp_member_projected,
        .rsp_raw_tag,
        .rsp_raw_publish_status,
        .rsp_raw_publish_committed_bytes,
        .rsp_raw_fetch_valid,
        .rsp_raw_fetch_status,
        .rsp_raw_fetch_meta_beats,
        .rsp_raw_fetch_corrected,
        .rsp_raw_child_valid,
        .rsp_raw_agg_cta_mask,
        .rsp_raw_agg_notified_mask,
        .rsp_raw_agg_outcome,
        .rsp_raw_agg_status,
        .rsp_raw_agg_codec_status,
        .rsp_raw_agg_bytes,
        .rsp_raw_lease_protocol_fault,
        .lease_active(pair_lease_active),
        .lease_epoch(pair_lease_epoch),
        .lease_member_seq(pair_lease_seq),
        .member_admitted,
        .member_claimed,
        .member_program_acked,
        .member_owner_drained,
        .member_expect_applied,
        .member_arrive_applied,
        .member_wait_applied,
        .member_txbar_applied,
        .member_quarantined,
        .member_settled,
        .group_quarantined(pair_quarantined),
        .group_retire_fire(pair_retire_fire),
        .group_protocol_fault,
        .member_protocol_fault,
        .mailbox_protocol_fault,
        .projector_protocol_fault,
        .service_lease_protocol_fault,
        .publish_protocol_fault,
        .fetch_protocol_fault,
        .payload_guard_protocol_fault,
        .receiver_protocol_fault,
        .dispatch_protocol_fault,
        .payload_hbm_corrected_pulse
    );

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        bind_fire |-> pair_bind_ready && sources_idle && physical_paths_idle && command_debt_empty);
    assert property (@(posedge clk) disable iff (reset)
        kmu_start |-> $past(boot_q == BOOT_SETTLE) && sources_idle && !kmu_dcr_write && identity_exact);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid && $stable({
            rsp_epoch, rsp_success, rsp_member_seq,
            rsp_member_kind, rsp_member_status, rsp_member_bytes,
            rsp_member_projected, rsp_raw_tag, rsp_raw_publish_status,
            rsp_raw_publish_committed_bytes, rsp_raw_fetch_valid, rsp_raw_fetch_status,
            rsp_raw_fetch_meta_beats, rsp_raw_fetch_corrected, rsp_raw_child_valid,
            rsp_raw_agg_cta_mask, rsp_raw_agg_notified_mask, rsp_raw_agg_outcome,
            rsp_raw_agg_status, rsp_raw_agg_codec_status, rsp_raw_agg_bytes,
            rsp_raw_lease_protocol_fault
        }));
    assert property (@(posedge clk) disable iff (reset)
        pair_rsp_ready |-> host_paid_q && !rsp_valid);
    assert property (@(posedge clk) disable iff (reset)
        group_retire_fire |-> pair_retire_fire && (&lane_sealed) && host_paid_q && rsp_success && release_window);
    assert property (@(posedge clk) disable iff (reset)
        lease_active && !group_retire_fire |=> lease_active && $stable({lease_epoch, lease_member_seq}));
`endif
endmodule
