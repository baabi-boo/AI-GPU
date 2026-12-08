// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// One shared implementation behind the external-I and guarded-I RV64
// role-pair shells. Optional clients use the same reservation table,
// scheduler and physical link, not an alternate backend.
module VX_dxa_v2_rv64_guarded_role_pair_hbm_fabric_core import VX_gpu_pkg::*, VX_dxa_pkg::*; #(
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
    parameter bit BOOT_ENABLE = 1'b0,
    parameter bit INSTRUCTION_ENABLE = 1'b0,
    parameter logic [31:0] BOOT_PAYLOAD_WINDOW_BASE = '0,
    parameter logic [31:0] BOOT_PAYLOAD_WINDOW_END = '0,
    parameter logic [1:0][31:0] EXEC_WINDOW_BASE = '0,
    parameter logic [1:0][31:0] EXEC_WINDOW_END = '0,
    localparam integer ROLE_I_PORTS = INSTRUCTION_ENABLE ? 1 : ICACHE_NUM_REQS,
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
    input wire phy_platform_ready,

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
    output wire [GUARD_TAG_WIDTH-1:0] boot_rsp_committed_beats,
    output wire [GUARD_TAG_WIDTH-1:0] boot_rsp_verified_beats,
    output wire boot_rsp_fault_addr_valid,
    output wire [31:0] boot_rsp_fault_addr,

    output wire boot_mount_fire,
    output wire boot_mounted,
    output wire boot_quarantined,
    output wire boot_protocol_fault,
    output wire boot_guard_active,
    output wire runtime_ready,
    output wire [1:0] phy_witness_fault,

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

    VX_mem_bus_if.master icache_bus_if [2*ROLE_I_PORTS],
    VX_dcr_bus_if.slave dcr_bus_if [2],

    input wire [1:0] board_instruction_owner_drained,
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
    output wire [1:0] instruction_ingress_empty,
    output wire [1:0] instruction_owner_drained,
    output wire [1:0] instruction_quarantined,
    output wire [1:0] instruction_protocol_fault,
    output wire [1:0] instruction_corrected_pulse,
    output wire [1:0] instruction_fault_valid,
    input wire [1:0] instruction_fault_ready,
    output wire [1:0][3:0] instruction_fault_status,
    output wire [1:0][ICACHE_TAG_WIDTH-1:0] instruction_fault_tag,
    output wire [1:0][`VX_CFG_MEM_ADDR_WIDTH-1:0] instruction_fault_addr,
    output wire [1:0][1:0] instruction_fault_op,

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

    localparam integer DXA_CLIENTS = 3;
    localparam integer CLIENTS = INSTRUCTION_ENABLE ? 8 : (BOOT_ENABLE ? 6 : 5);
    localparam logic [31:0] HBM_END = 32'h8000_0000;

    function automatic logic window_ok(input logic [31:0] first_byte, end_byte);
        return first_byte[5:0] == 0 && end_byte[5:0] == 0
            && first_byte < end_byte && end_byte <= HBM_END;
    endfunction

    function automatic logic disjoint(
        input logic [31:0] a_base, a_end, b_base, b_end
    );
        return a_end <= b_base || b_end <= a_base;
    endfunction

    localparam logic PRIVATE_D_WINDOWS_OK =
        window_ok(ORDINARY_WINDOW_BASE[0], ORDINARY_WINDOW_END[0])
        && window_ok(ORDINARY_WINDOW_BASE[1], ORDINARY_WINDOW_END[1])
        && 64'(ORDINARY_WINDOW_BASE[0]) >= 64'(`VX_MEM_IO_END_ADDR)
        && 64'(ORDINARY_WINDOW_BASE[1]) >= 64'(`VX_MEM_IO_END_ADDR)
        && disjoint(ORDINARY_WINDOW_BASE[0], ORDINARY_WINDOW_END[0],
                    ORDINARY_WINDOW_BASE[1], ORDINARY_WINDOW_END[1]);
    localparam logic NATIVE_SHAPE_OK =
        `VX_CFG_XLEN == 64 && `VX_CFG_MEM_ADDR_WIDTH >= 31
        && (DCACHE_WORD_SIZE == 8 || DCACHE_WORD_SIZE == 16 || DCACHE_WORD_SIZE == 32)
        && (GUARD_TAG_WIDTH == 7 || GUARD_TAG_WIDTH == 8);
    if (!(PRIVATE_D_WINDOWS_OK && NATIVE_SHAPE_OK)) begin : g_bad_configuration
        initial $fatal(1, "RV64 guarded HBM tile: invalid private words, guard width or ordinary windows");
    end

    // Refuse the whole candidate before either private KMU can start.
    // Adjacent aligned ranges are legal. Compare the complete metadata
    // grant and the widened 128-byte record, not just its first beat.
    wire [32:0] descriptor_end = {1'b0, bind_desc_addr} + 33'd128;
    wire [1:0] separated_from_ordinary;
    wire mode_bind_ranges_ok, instruction_bind_ok, instruction_layout_ok;
    assign bind_ranges_ok = PRIVATE_D_WINDOWS_OK && NATIVE_SHAPE_OK
        && mode_bind_ranges_ok && instruction_bind_ok
        && window_ok(bind_desc_window_base, bind_desc_window_end)
        && bind_desc_addr[5:0] == 0 && bind_desc_addr >= bind_desc_window_base
        && descriptor_end <= {1'b0, bind_desc_window_end}
        && window_ok(bind_payload_window_base, bind_payload_window_end)
        && disjoint(bind_desc_window_base, bind_desc_window_end,
                    bind_payload_window_base, bind_payload_window_end)
        && (&separated_from_ordinary);

    `SCOPE_IO_SWITCH (1);

    VX_mem_bus_if #(
        .DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(DCACHE_TAG_WIDTH)
    ) ordinary_if [2*DCACHE_NUM_REQS] ();

    // In exec mode the actual child must have one I port per role: an
    // attempt to connect a multiport child to this two-element interface
    // cannot elaborate. No additional stock port is left unserviced.
    VX_mem_bus_if #(
        .DATA_SIZE(ICACHE_WORD_SIZE), .TAG_WIDTH(ICACHE_TAG_WIDTH)
    ) role_i_if [2*ROLE_I_PORTS] ();

    // The five existing runtime clients keep their indices. The boot
    // configuration adds client 5 and exec adds private I clients 6/7.
    wire [CLIENTS-1:0] guard_req_valid, guard_req_ready;
    wire [1:0] guard_req_op [CLIENTS];
    wire [24:0] guard_req_beat [CLIENTS];
    wire [GUARD_TAG_WIDTH-1:0] guard_req_tag [CLIENTS];
    wire [511:0] guard_req_data [CLIENTS];
    wire [63:0] guard_req_strobe [CLIENTS];
    wire [CLIENTS-1:0] guard_rsp_valid, guard_rsp_ready;
    wire [1:0] guard_rsp_op [CLIENTS];
    wire [GUARD_TAG_WIDTH-1:0] guard_rsp_tag [CLIENTS];
    wire [511:0] guard_rsp_data [CLIENTS];
    wire [CLIENTS-1:0] guard_rsp_corrected, guard_rsp_error;
    wire [DXA_CLIENTS-1:0][1:0] tile_req_op, tile_rsp_op;
    wire [DXA_CLIENTS-1:0][24:0] tile_req_beat;
    wire [DXA_CLIENTS-1:0][GUARD_TAG_WIDTH-1:0] tile_req_tag, tile_rsp_tag;
    wire [DXA_CLIENTS-1:0][511:0] tile_req_data, tile_rsp_data;
    wire [DXA_CLIENTS-1:0][63:0] tile_req_strobe;

    for (genvar c = 0; c < DXA_CLIENTS; ++c) begin : g_dxa_link
        assign guard_req_op[c] = tile_req_op[c];
        assign guard_req_beat[c] = tile_req_beat[c];
        assign guard_req_tag[c] = tile_req_tag[c];
        assign guard_req_data[c] = tile_req_data[c];
        assign guard_req_strobe[c] = tile_req_strobe[c];
        assign tile_rsp_op[c] = guard_rsp_op[c];
        assign tile_rsp_tag[c] = guard_rsp_tag[c];
        assign tile_rsp_data[c] = guard_rsp_data[c];
    end

    wire native_controller_fault = guard_protocol_fault || (|phy_protocol_fault) || (|refresh_overdue);
    wire memory_source_ready, mode_phy_fault, mode_boot_fault;

    if (BOOT_ENABLE) begin : g_boot
        localparam integer BOOT_CLIENT = 5;
        localparam logic [2:0] PHY_READ = 3'd2, PHY_WRITE = 3'd3;
        localparam logic [2:0][31:0] BOOT_BASES = {BOOT_PAYLOAD_WINDOW_BASE, ORDINARY_WINDOW_BASE};
        localparam logic [2:0][31:0] BOOT_ENDS = {BOOT_PAYLOAD_WINDOW_END, ORDINARY_WINDOW_END};

        // A runtime job can lease a subset of the prepared payload, but
        // must not place metadata anywhere in the entire prepared window.
        assign mode_bind_ranges_ok = window_ok(BOOT_PAYLOAD_WINDOW_BASE, BOOT_PAYLOAD_WINDOW_END)
            && bind_payload_window_base >= BOOT_PAYLOAD_WINDOW_BASE
            && bind_payload_window_end <= BOOT_PAYLOAD_WINDOW_END
            && disjoint(bind_desc_window_base, bind_desc_window_end,
                        BOOT_PAYLOAD_WINDOW_BASE, BOOT_PAYLOAD_WINDOW_END);
        `UNUSED_VAR (board_media_ready)

        // Closed or cold runtime != idle PHY: provisioner CAS commands
        // legitimately run here. Certify actual paid command channel and
        // full token at this boundary, including the real controller's
        // accepted same-edge RD/WR terminal case. Wrong echoes never
        // clear the genuine slot. Only this build adds the witness.
        typedef struct packed {
            logic pending;
            logic [5:0] token;
        } phy_debt_t;
        wire [1:0] native_debt, accepted_cas;
        for (genvar c = 0; c < 2; ++c) begin : g_phy
            phy_debt_t debt_q [8];
            logic witness_fault_q;
            wire [7:0] pending_slots;
            wire [2:0] cmd_slot = phy_cmd_token[c][2:0];
            wire [2:0] cpl_slot = phy_cpl_token[c][2:0];
            assign accepted_cas[c] = !reset && phy_cmd_valid[c] && phy_cmd_ready[c]
                                   && (phy_cmd_op[c] == PHY_READ || phy_cmd_op[c] == PHY_WRITE);
            wire paid_cpl = !reset && phy_cpl_valid[c] && phy_cpl_ready[c];
            wire matches_owed = debt_q[cpl_slot].pending && debt_q[cpl_slot].token == phy_cpl_token[c];
            wire matches_new = accepted_cas[c] && !debt_q[cmd_slot].pending
                             && phy_cmd_token[c] == phy_cpl_token[c];
            wire wrong_completion = paid_cpl && !(matches_owed || matches_new);
            wire repeated_live_slot = accepted_cas[c] && debt_q[cmd_slot].pending;
            wire witness_fault_now = wrong_completion || repeated_live_slot;
            assign native_debt[c] = |pending_slots;
            assign phy_witness_fault[c] = !reset && (witness_fault_q || witness_fault_now);

            always_ff @(posedge clk) begin
                if (reset)
                    witness_fault_q <= 1'b0;
                else
                    witness_fault_q <= witness_fault_q || witness_fault_now;
            end

            for (genvar s = 0; s < 8; ++s) begin : g_slot
                assign pending_slots[s] = debt_q[s].pending;
                always_ff @(posedge clk) begin
                    if (reset)
                        debt_q[s] <= '0;
                    else if (paid_cpl && matches_owed && cpl_slot == 3'(s))
                        debt_q[s].pending <= 1'b0;
                    else if (accepted_cas[c] && !debt_q[s].pending && cmd_slot == 3'(s))
                        debt_q[s] <= '{pending: !(paid_cpl && matches_new), token: phy_cmd_token[c]};
                end
            end
        end

        wire boot_transport_fault = native_controller_fault || (|phy_witness_fault);
        wire boot_transport_ready = phy_platform_ready && PRIVATE_D_WINDOWS_OK && NATIVE_SHAPE_OK
                                  && instruction_layout_ok;
        VX_hbm3e_guarded_boot_provisioner #(
            .GUARD_TAG_WIDTH(GUARD_TAG_WIDTH), .WINDOW_BASE(BOOT_BASES), .WINDOW_END(BOOT_ENDS)
        ) u_boot (
            .clk, .reset, .transport_ready(boot_transport_ready), .transport_fault(boot_transport_fault),
            .boot_start_valid, .boot_start_ready, .boot_start_id,
            .boot_data_valid, .boot_data_ready, .boot_data_id, .boot_data_addr, .boot_data, .boot_next_addr,
            .boot_rsp_valid, .boot_rsp_ready, .boot_rsp_id, .boot_rsp_status,
            .boot_rsp_committed_beats, .boot_rsp_verified_beats, .boot_rsp_fault_addr_valid, .boot_rsp_fault_addr,
            .boot_mount_fire, .boot_mounted, .boot_quarantined, .boot_protocol_fault, .boot_guard_active,
            .guard_req_valid(guard_req_valid[BOOT_CLIENT]), .guard_req_ready(guard_req_ready[BOOT_CLIENT]),
            .guard_req_op(guard_req_op[BOOT_CLIENT]), .guard_req_beat(guard_req_beat[BOOT_CLIENT]),
            .guard_req_tag(guard_req_tag[BOOT_CLIENT]), .guard_req_data(guard_req_data[BOOT_CLIENT]),
            .guard_req_strobe(guard_req_strobe[BOOT_CLIENT]), .guard_rsp_valid(guard_rsp_valid[BOOT_CLIENT]),
            .guard_rsp_ready(guard_rsp_ready[BOOT_CLIENT]), .guard_rsp_op(guard_rsp_op[BOOT_CLIENT]),
            .guard_rsp_tag(guard_rsp_tag[BOOT_CLIENT]), .guard_rsp_data(guard_rsp_data[BOOT_CLIENT]),
            .guard_rsp_corrected(guard_rsp_corrected[BOOT_CLIENT]), .guard_rsp_error(guard_rsp_error[BOOT_CLIENT])
        );

        logic run_certificate_q;
        // Do not wake the runtime on the boot result's acceptance edge.
        // Sample the already mounted state and empty physical RD/WR
        // witness one good edge later, without resetting the controller.
        wire native_debt_clear = !(|native_debt) && !(|accepted_cas);
        always_ff @(posedge clk) begin
            if (reset)
                run_certificate_q <= 1'b0;
            else if (boot_mounted && boot_transport_ready && !boot_transport_fault && native_debt_clear)
                run_certificate_q <= 1'b1;
        end
        // Keep the historical proof; late faults close *permission*,
        // not the history of accepted work already authorized by it.
        assign memory_source_ready = run_certificate_q && boot_mounted;
        assign mode_phy_fault = |phy_witness_fault;
        assign mode_boot_fault = boot_quarantined;

`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset)
            boot_mount_fire |-> native_debt_clear && boot_transport_ready && !boot_transport_fault && !runtime_ready);
        assert property (@(posedge clk) disable iff (reset)
            $rose(run_certificate_q) |-> $past(boot_mounted && native_debt_clear && !boot_transport_fault));
        assert property (@(posedge clk) disable iff (reset)
            !run_certificate_q |-> !bind_ready && guard_req_valid[4:0] == '0);
        assert property (@(posedge clk) disable iff (reset)
            boot_guard_active |-> !runtime_ready);
        wire [32:0] publisher_beat = {2'b0, guard_req_beat[0], 6'b0};
        assert property (@(posedge clk) disable iff (reset)
            guard_req_valid[0] |-> (publisher_beat + 33'd64 <= {1'b0, BOOT_PAYLOAD_WINDOW_BASE}
                             || publisher_beat >= {1'b0, BOOT_PAYLOAD_WINDOW_END}));
`endif
    end else begin : g_legacy
        // Original five-client tile. Keep its exact closing-boundary
        // heuristic; no boot logic or tag witness elaborates here.
        assign mode_bind_ranges_ok = 1'b1;
        assign memory_source_ready = board_media_ready;
        assign mode_phy_fault = (!lease_active || (&lane_sealed)) && (|phy_cpl_valid);
        assign mode_boot_fault = 1'b0;
        assign {boot_start_ready, boot_data_ready, boot_next_addr, boot_rsp_valid,
                boot_rsp_id, boot_rsp_status, boot_rsp_committed_beats, boot_rsp_verified_beats,
                boot_rsp_fault_addr_valid, boot_rsp_fault_addr, boot_mount_fire, boot_mounted,
                boot_quarantined, boot_protocol_fault, boot_guard_active, phy_witness_fault} = '0;
        `UNUSED_VAR ({phy_platform_ready, boot_start_valid, boot_start_id,
                      boot_data_valid, boot_data_id, boot_data_addr, boot_data, boot_rsp_ready,
                      BOOT_PAYLOAD_WINDOW_BASE, BOOT_PAYLOAD_WINDOW_END})
    end


    wire instruction_scope_fault = |instruction_quarantined;
    wire [1:0] instruction_drain_to_tile;

    if (INSTRUCTION_ENABLE) begin : g_instruction
        localparam logic EXEC_PROFILE_OK = BOOT_ENABLE && `VX_CFG_XLEN == 64
            && `VX_CFG_VM_ENABLED == 0 && ICACHE_NUM_REQS == 1 && ICACHE_WORD_SIZE == 4;
        localparam logic EXEC_LAYOUT_OK =
            window_ok(EXEC_WINDOW_BASE[0], EXEC_WINDOW_END[0])
            && window_ok(EXEC_WINDOW_BASE[1], EXEC_WINDOW_END[1])
            && EXEC_WINDOW_BASE[0] >= BOOT_PAYLOAD_WINDOW_BASE
            && EXEC_WINDOW_BASE[1] >= BOOT_PAYLOAD_WINDOW_BASE
            && EXEC_WINDOW_END[0] <= BOOT_PAYLOAD_WINDOW_END
            && EXEC_WINDOW_END[1] <= BOOT_PAYLOAD_WINDOW_END
            && disjoint(EXEC_WINDOW_BASE[0], EXEC_WINDOW_END[0], EXEC_WINDOW_BASE[1], EXEC_WINDOW_END[1]);
        if (!(EXEC_PROFILE_OK && EXEC_LAYOUT_OK)) begin : g_bad_instruction_scope
            initial $fatal(1, "guarded exec tile requires one port per RV64 role and two private prepared code windows");
        end

        function automatic logic pc_allowed(
            input logic [`VX_CFG_XLEN-1:0] pc, input logic [31:0] first_byte, end_byte
        );
            logic [63:0] full_pc;
            logic [64:0] first_beat, last_beat_end;
            full_pc = 64'(pc);
            first_beat = {1'b0, full_pc[63:6], 6'b0};
            last_beat_end = first_beat + 65'd64;
            return full_pc[1:0] == 0 && full_pc == 64'(`VX_CFG_MEM_ADDR_WIDTH'(pc))
                && pc == to_fullPC(from_fullPC(pc))
                && first_beat >= 65'(first_byte) && last_beat_end <= 65'(end_byte);
        endfunction

        wire [1:0] instruction_context_ok;
        assign instruction_layout_ok = EXEC_PROFILE_OK && EXEC_LAYOUT_OK;
        assign instruction_bind_ok = instruction_layout_ok && (&instruction_context_ok);
        `UNUSED_VAR (board_instruction_owner_drained)
        for (genvar r = 0; r < 2; ++r) begin : g_role
            localparam integer INSTRUCTION_CLIENT = 6 + r;
            assign instruction_context_ok[r] =
                pc_allowed(bind_pc[r], EXEC_WINDOW_BASE[r], EXEC_WINDOW_END[r])
                && pc_allowed(bind_entry[r], EXEC_WINDOW_BASE[r], EXEC_WINDOW_END[r])
                && disjoint(bind_payload_window_base, bind_payload_window_end,
                            EXEC_WINDOW_BASE[r], EXEC_WINDOW_END[r]);

            // This engine's compatibility board interface is not the
            // stock path in exec mode. Only role_i_if[r] owns fetches.
            assign icache_bus_if[r].req_valid = 1'b0;
            assign icache_bus_if[r].req_data = '0;
            assign icache_bus_if[r].rsp_ready = 1'b0;
            `UNUSED_VAR ({icache_bus_if[r].req_ready, icache_bus_if[r].rsp_valid, icache_bus_if[r].rsp_data})

            VX_dxa_v2_rv64_guarded_instruction_mem #(
                .BYTE_ADDR_WIDTH(`VX_CFG_MEM_ADDR_WIDTH), .BUS_TAG_BITS(ICACHE_TAG_WIDTH),
                .GUARD_TAG_WIDTH(GUARD_TAG_WIDTH), .WINDOW_BASE(EXEC_WINDOW_BASE[r]), .WINDOW_END(EXEC_WINDOW_END[r])
            ) u_imem (
                .clk, .reset, .instruction_bus_if(role_i_if[r]),
                .guard_req_valid(guard_req_valid[INSTRUCTION_CLIENT]),
                .guard_req_ready(guard_req_ready[INSTRUCTION_CLIENT]),
                .guard_req_op(guard_req_op[INSTRUCTION_CLIENT]), .guard_req_beat(guard_req_beat[INSTRUCTION_CLIENT]),
                .guard_req_tag(guard_req_tag[INSTRUCTION_CLIENT]), .guard_req_data(guard_req_data[INSTRUCTION_CLIENT]),
                .guard_req_strobe(guard_req_strobe[INSTRUCTION_CLIENT]),
                .guard_rsp_valid(guard_rsp_valid[INSTRUCTION_CLIENT]),
                .guard_rsp_ready(guard_rsp_ready[INSTRUCTION_CLIENT]),
                .guard_rsp_op(guard_rsp_op[INSTRUCTION_CLIENT]), .guard_rsp_tag(guard_rsp_tag[INSTRUCTION_CLIENT]),
                .guard_rsp_data(guard_rsp_data[INSTRUCTION_CLIENT]),
                .guard_rsp_corrected(guard_rsp_corrected[INSTRUCTION_CLIENT]),
                .guard_rsp_error(guard_rsp_error[INSTRUCTION_CLIENT]),
                .ingress_empty(instruction_ingress_empty[r]), .owner_drained(instruction_owner_drained[r]),
                .quarantined(instruction_quarantined[r]), .protocol_fault(instruction_protocol_fault[r]),
                .corrected_pulse(instruction_corrected_pulse[r]),
                .fault_valid(instruction_fault_valid[r]), .fault_ready(instruction_fault_ready[r]),
                .fault_status(instruction_fault_status[r]), .fault_tag(instruction_fault_tag[r]),
                .fault_addr(instruction_fault_addr[r]), .fault_op(instruction_fault_op[r])
            );

`ifdef ASSERTIONS
            wire [32:0] physical_fetch = {2'b0, guard_req_beat[INSTRUCTION_CLIENT], 6'b0};
            assert property (@(posedge clk) disable iff (reset)
                guard_req_valid[INSTRUCTION_CLIENT] |-> lease_active && guard_req_op[INSTRUCTION_CLIENT] == 2'd0
                && physical_fetch >= {1'b0, EXEC_WINDOW_BASE[r]}
                && physical_fetch + 33'd64 <= {1'b0, EXEC_WINDOW_END[r]});
            assert property (@(posedge clk) disable iff (reset)
                owner_drain_fire[r] |-> instruction_owner_drained[r] && instruction_path_idle[r]);
`endif
        end
    end else begin : g_board_instruction
        assign instruction_layout_ok = 1'b1;
        assign instruction_bind_ok = 1'b1;
        for (genvar p = 0; p < 2*ROLE_I_PORTS; ++p) begin : g_port
            `ASSIGN_VX_MEM_BUS_IF (icache_bus_if[p], role_i_if[p]);
        end
        assign {instruction_ingress_empty, instruction_owner_drained, instruction_quarantined,
                instruction_protocol_fault, instruction_corrected_pulse, instruction_fault_valid,
                instruction_fault_status, instruction_fault_tag, instruction_fault_addr, instruction_fault_op} = '0;
        `UNUSED_VAR ({instruction_fault_ready, EXEC_WINDOW_BASE, EXEC_WINDOW_END})
    end

    logic scope_started_q, memory_fault_q;
    wire ordinary_media_terminal = |(guard_rsp_valid[4:3] & guard_rsp_error[4:3]);
    // Native DXA client media errors are NOT global transport failures.
    // They must reach P41 and the two real typed prefix consumers as-is.
    wire memory_fault_now = ordinary_media_terminal || (|ordinary_quarantined)
        || instruction_scope_fault || native_controller_fault || mode_phy_fault || mode_boot_fault
        || (scope_started_q && !memory_source_ready);
    assign memory_quarantined = !reset && (memory_fault_q || memory_fault_now);
    wire memory_usable = !reset && PRIVATE_D_WINDOWS_OK && NATIVE_SHAPE_OK && instruction_layout_ok
                       && memory_source_ready && !memory_quarantined;
    assign runtime_ready = memory_usable;
    // Do not substitute the visible empty signal or the stock passive
    // counter for the accepted/held debt of the actual guarded link.
    assign instruction_drain_to_tile = INSTRUCTION_ENABLE
        ? instruction_owner_drained & {2{memory_usable}} : board_instruction_owner_drained;
    wire tile_bind_ready;
    assign bind_ready = memory_usable && bind_ranges_ok && tile_bind_ready;
    wire tile_bind_fire = bind_valid && bind_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            scope_started_q <= 1'b0;
            memory_fault_q <= 1'b0;
        end else begin
            scope_started_q <= scope_started_q || tile_bind_fire;
            memory_fault_q <= memory_fault_q || memory_fault_now;
        end
    end

    // Include this current qualification in the stock tile's own seal
    // and outer release proof. Neither this proof nor a host READY gates
    // an existing native offer/terminal or a previously booked TXBAR.
    wire [1:0] ordinary_drain_to_tile = ordinary_owner_drained & {2{memory_usable}};
    wire [1:0] txbar_permission = txbar_allow & {2{memory_usable}};

    for (genvar r = 0; r < 2; ++r) begin : g_ordinary
        localparam integer CLIENT = DXA_CLIENTS + r;
        assign separated_from_ordinary[r] =
            disjoint(bind_desc_window_base, bind_desc_window_end,
                     ORDINARY_WINDOW_BASE[r], ORDINARY_WINDOW_END[r])
            && disjoint(bind_payload_window_base, bind_payload_window_end,
                        ORDINARY_WINDOW_BASE[r], ORDINARY_WINDOW_END[r]);

        VX_dxa_v2_rv64_guarded_ordinary_dmem #(
            .NUM_PORTS(DCACHE_NUM_REQS), .BYTE_ADDR_WIDTH(`VX_CFG_MEM_ADDR_WIDTH),
            .BUS_DATA_BYTES(DCACHE_WORD_SIZE), .BUS_TAG_BITS(DCACHE_TAG_WIDTH),
            .GUARD_ADDR_WIDTH(25), .GUARD_TAG_WIDTH(GUARD_TAG_WIDTH),
            .WINDOW_BASE(ORDINARY_WINDOW_BASE[r]), .WINDOW_END(ORDINARY_WINDOW_END[r])
        ) u_dmem (
            .clk, .reset, .ordinary_bus_if(ordinary_if[r * DCACHE_NUM_REQS +: DCACHE_NUM_REQS]),
            .guard_req_valid(guard_req_valid[CLIENT]), .guard_req_ready(guard_req_ready[CLIENT]),
            .guard_req_op(guard_req_op[CLIENT]), .guard_req_beat(guard_req_beat[CLIENT]),
            .guard_req_tag(guard_req_tag[CLIENT]), .guard_req_data(guard_req_data[CLIENT]),
            .guard_req_strobe(guard_req_strobe[CLIENT]),
            .guard_rsp_valid(guard_rsp_valid[CLIENT]), .guard_rsp_ready(guard_rsp_ready[CLIENT]),
            .guard_rsp_op(guard_rsp_op[CLIENT]), .guard_rsp_tag(guard_rsp_tag[CLIENT]),
            .guard_rsp_data(guard_rsp_data[CLIENT]), .guard_rsp_corrected(guard_rsp_corrected[CLIENT]),
            .guard_rsp_error(guard_rsp_error[CLIENT]),
            .ingress_empty(ordinary_ingress_empty[r]), .owner_drained(ordinary_owner_drained[r]),
            .quarantined(ordinary_quarantined[r]), .protocol_fault(ordinary_protocol_fault[r]),
            .corrected_pulse(ordinary_corrected_pulse[r]), .write_commit_pulse(ordinary_write_commit_pulse[r]),
            .fault_valid(ordinary_fault_valid[r]), .fault_ready(ordinary_fault_ready[r]),
            .fault_status(ordinary_fault_status[r]), .fault_port(ordinary_fault_port[r]),
            .fault_tag(ordinary_fault_tag[r]), .fault_addr(ordinary_fault_addr[r]), .fault_op(ordinary_fault_op[r])
        );

`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset)
            owner_drain_ready[r] |-> ordinary_drain_to_tile[r]);
        assert property (@(posedge clk) disable iff (reset)
            ordinary_write_commit_pulse[r] |-> guard_rsp_valid[CLIENT] && guard_rsp_ready[CLIENT]
                                              && guard_rsp_op[CLIENT] == 2'd1 && !guard_rsp_error[CLIENT]);
`endif
    end

    VX_dxa_v2_rv64_guarded_role_pair_tile #(
        .INSTANCE_ID(INSTANCE_ID), .MMIO_BASE(MMIO_BASE), .BAR_SLOT(BAR_SLOT), .RESIDENT_WID(RESIDENT_WID),
        .ADDR_WIDTH(ADDR_WIDTH), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH), .DIM_WIDTH(DIM_WIDTH),
        .GUARD_TAG_WIDTH(GUARD_TAG_WIDTH), .LMEM_ENDPOINT_ROWS(LMEM_ENDPOINT_ROWS),
        .DE_HISTORY_BYTES(DE_HISTORY_BYTES), .PAYLOAD_READ_TAG(PAYLOAD_READ_TAG),
        .ORDINARY_READ_SLOTS(ORDINARY_READ_SLOTS), .IFETCH_MAX_PENDING(IFETCH_MAX_PENDING),
        .DMA_MAX_PENDING(DMA_MAX_PENDING)
    ) u_tile (
        `SCOPE_IO_BIND(0)
        .clk, .reset,
`ifdef PERF_ENABLE
        .sysmem_perf,
`endif
        .bind_valid(tile_bind_fire), .bind_ready(tile_bind_ready), .bind_epoch, .bind_seq, .bind_phase,
        .bind_pc, .bind_entry, .bind_desc_addr, .bind_desc_window_base, .bind_desc_window_end,
        .bind_payload_window_base, .bind_payload_window_end, .bind_lmem_base, .bind_lmem_window_base,
        .bind_lmem_window_end, .bind_rank, .bind_elem_log2, .bind_source_base, .bind_shape, .bind_extent,
        .bind_origin, .bind_strides, .bind_expected_bytes, .bind_oob_fill, .bind_swizzle, .bind_im2col,
        .bind_batch, .bind_step, .bind_dilation, .bind_pad, .bind_decompress, .bind_codec,
        .bind_input_bytes,

        .icache_bus_if(role_i_if), .ordinary_bus_if(ordinary_if), .dcr_bus_if,
        .ordinary_path_empty(ordinary_ingress_empty), .ordinary_owner_drained(ordinary_drain_to_tile),
        .instruction_owner_drained(instruction_drain_to_tile), .dma_owner_drained, .control_owner_drained,

        .guard_req_valid(guard_req_valid[DXA_CLIENTS-1:0]),
        .guard_req_ready(guard_req_ready[DXA_CLIENTS-1:0]), .guard_req_op(tile_req_op),
        .guard_req_beat(tile_req_beat), .guard_req_tag(tile_req_tag), .guard_req_data(tile_req_data),
        .guard_req_strobe(tile_req_strobe), .guard_rsp_valid(guard_rsp_valid[DXA_CLIENTS-1:0]),
        .guard_rsp_ready(guard_rsp_ready[DXA_CLIENTS-1:0]), .guard_rsp_op(tile_rsp_op),
        .guard_rsp_tag(tile_rsp_tag), .guard_rsp_data(tile_rsp_data),
        .guard_rsp_corrected(guard_rsp_corrected[DXA_CLIENTS-1:0]),
        .guard_rsp_error(guard_rsp_error[DXA_CLIENTS-1:0]),

        .program_ack_allow, .txbar_allow(txbar_permission), .owner_drain_valid, .owner_drain_ready,
        .owner_drain_epoch, .owner_drain_seq,

        .rsp_valid, .rsp_ready, .rsp_epoch, .rsp_success, .rsp_member_seq, .rsp_member_kind,
        .rsp_member_status, .rsp_member_bytes, .rsp_member_projected, .rsp_raw_tag,
        .rsp_raw_publish_status, .rsp_raw_publish_committed_bytes, .rsp_raw_fetch_valid,
        .rsp_raw_fetch_status, .rsp_raw_fetch_meta_beats, .rsp_raw_fetch_corrected, .rsp_raw_child_valid,
        .rsp_raw_agg_cta_mask, .rsp_raw_agg_notified_mask, .rsp_raw_agg_outcome, .rsp_raw_agg_status,
        .rsp_raw_agg_codec_status, .rsp_raw_agg_bytes, .rsp_raw_lease_protocol_fault,

        .lease_active, .lease_epoch, .lease_member_seq, .member_admitted, .member_claimed,
        .member_program_acked, .member_owner_drained, .member_expect_applied, .member_arrive_applied,
        .member_wait_applied, .member_txbar_applied, .member_quarantined, .member_settled,
        .group_quarantined, .group_retire_fire, .group_protocol_fault, .member_protocol_fault,
        .mailbox_protocol_fault, .projector_protocol_fault, .service_lease_protocol_fault,
        .publish_protocol_fault, .fetch_protocol_fault, .payload_guard_protocol_fault,
        .receiver_protocol_fault, .dispatch_protocol_fault, .payload_hbm_corrected_pulse,

        .kmu_busy, .kmu_admit_fire, .core_busy, .lsu_busy, .dcache_path_empty, .instruction_path_idle,
        .dma_path_idle, .island_transport_drained, .lane_sealed, .owner_drain_fire,
        .legacy_dxa_req_valid, .legacy_dxa_req_ready, .legacy_txbar_valid, .legacy_txbar_ready,
        .legacy_txbar_addr, .legacy_txbar_done, .global_wctl_offer, .global_fabric_req_valid,
        .aperture_protocol_fault, .island_protocol_fault, .control_protocol_fault, .drain_protocol_fault,
        .tile_protocol_fault
    );

    VX_hbm3e_guarded_top #(
        .CLIENTS(CLIENTS), .CHANNELS(2), .BANKS(8), .GROUPS(4), .ROW_BITS(15), .COL_BITS(6),
        .DATA_BITS(512), .CLIENT_TAG_BITS(GUARD_TAG_WIDTH), .NATIVE_TAG_BITS(8),
        .GUARD_DEPTH(8), .CHANNEL_SLOTS(8), .PHY_GENERATION_BITS(3)
    ) u_hbm (
        .clk, .reset, .req_valid(guard_req_valid), .req_ready(guard_req_ready),
        .req_op(guard_req_op), .req_beat(guard_req_beat), .req_tag(guard_req_tag),
        .req_data(guard_req_data), .req_strobe(guard_req_strobe),
        .rsp_valid(guard_rsp_valid), .rsp_ready(guard_rsp_ready), .rsp_op(guard_rsp_op),
        .rsp_tag(guard_rsp_tag), .rsp_data(guard_rsp_data), .rsp_corrected(guard_rsp_corrected),
        .rsp_error(guard_rsp_error), .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank,
        .phy_cmd_row, .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready,
        .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue, .phy_protocol_fault,
        .guard_protocol_fault
    );

`ifdef ASSERTIONS
    function automatic logic beat_in_window(
        input logic [24:0] beat, input logic [31:0] first_byte, end_byte
    );
        logic [31:0] beat_base;
        beat_base = {1'b0, beat, 6'b0};
        return beat_base >= first_byte && beat_base + 32'd64 <= end_byte;
    endfunction

    logic [31:0] check_desc_base_q, check_desc_end_q, check_payload_base_q, check_payload_end_q;
    always_ff @(posedge clk) begin
        if (reset) begin
            {check_desc_base_q, check_desc_end_q, check_payload_base_q, check_payload_end_q} <= '0;
        end else if (tile_bind_fire) begin
            check_desc_base_q <= bind_desc_window_base;
            check_desc_end_q <= bind_desc_window_end;
            check_payload_base_q <= bind_payload_window_base;
            check_payload_end_q <= bind_payload_window_end;
        end
    end
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid[0] |-> lease_active && guard_req_op[0] == 2'd1
        && beat_in_window(guard_req_beat[0], check_desc_base_q, check_desc_end_q));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid[1] |-> lease_active && guard_req_op[1] == 2'd0
        && beat_in_window(guard_req_beat[1], check_desc_base_q, check_desc_end_q));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid[2] |-> lease_active && guard_req_op[2] == 2'd0
        && beat_in_window(guard_req_beat[2], check_payload_base_q, check_payload_end_q));
    for (genvar r = 0; r < 2; ++r) begin : g_ordinary_assert
        localparam integer CLIENT = DXA_CLIENTS + r;
        assert property (@(posedge clk) disable iff (reset)
            guard_req_valid[CLIENT] |-> lease_active && guard_req_op[CLIENT] < 2'd2
            && beat_in_window(guard_req_beat[CLIENT], ORDINARY_WINDOW_BASE[r], ORDINARY_WINDOW_END[r]));
    end
    assert property (@(posedge clk) disable iff (reset)
        memory_quarantined |-> !bind_ready && !(|owner_drain_ready) && !group_retire_fire);
    assert property (@(posedge clk) disable iff (reset)
        memory_quarantined |=> memory_quarantined);
    assert property (@(posedge clk) disable iff (reset)
        group_retire_fire |-> memory_usable && (&ordinary_owner_drained) && (&lane_sealed));
`endif
endmodule
