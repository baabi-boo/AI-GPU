// SPDX-License-Identifier: Apache-2.0
// P59: a direct, opt-in fixture with a real WCTL -> shared/barrier path.
// Only decoded SFU operands, the external memory, and the trusted binder
// are driven by the harness. No instruction-fetch, full-core or ISA claim.
`include "VX_define.vh"

module tb_dxa_v2_guarded_cta_txbar_bridge_top import VX_gpu_pkg::*; (
    input wire clk, reset,
    input wire bind_valid,
    output wire bind_ready,
    input wire [31:0] bind_epoch,
    input wire [BAR_ADDR_W-1:0] bind_bar_addr,
    input wire [NW_WIDTH-1:0] bind_wid,
    input wire bind_phase,
    input wire [13:0] bind_expected_bytes,
    input wire op_valid, op_arrive, op_sync,
    input wire [NW_WIDTH-1:0] op_wid,
    input wire [31:0] op_rs1, op_rs2,
    input wire lsu_fence_clear,
    output wire op_ready, op_result_valid, op_result_phase,
    output wire shared_valid, shared_ready, shared_event, shared_arrive, shared_need_rsp,
    output wire shared_rsp_valid, shared_rsp_phase,
    output wire [BAR_ADDR_W-1:0] shared_slot,
    output wire [BAR_SIZE_W-1:0] shared_size_m1,
    output wire shared_phase, bar_write, bar_event, bar_arrive, bar_direction,
    output wire [BAR_ADDR_W-1:0] bar_write_slot,
    output wire bar_old_phase, bar_new_phase,
    output wire [15:0] bar_old_events, bar_new_events,
    output wire [`VX_CFG_NUM_WARPS-1:0] bar_old_mask, bar_new_mask,
    output wire bar_unlock,
    output wire [`VX_CFG_NUM_WARPS-1:0] bar_unlock_mask,
    input wire submit_valid,
    input wire [31:0] source_base, payload_base, payload_end,
    output wire publish_allow, publish_fire,
    output wire [31:0] publish_tag,
    output wire result_valid,
    input wire result_ready, txbar_allow, owner_drained,
    output wire [31:0] result_epoch, lease_epoch,
    output wire [7:0] result_status,
    output wire [13:0] result_bytes,
    output wire result_transport_valid, lease_active, lease_phase,
    output wire expect_applied, arrive_applied, wait_applied, txbar_applied, quarantined,
    output wire protocol_fault, service_fault, phy_fault, unexpected_wctl,
    output wire grant_valid, grant_child,
    output wire [31:0] grant_epoch, grant_desc, grant_base, grant_end,
    output wire grant_lmem_shape,
    output wire tx_valid, tx_ready, tx_done,
    output wire [BAR_ADDR_W-1:0] tx_slot,
    output wire child_fire, cta_fire, agg_fire, terminal_fire, src_fire, src_rsp_fire,
    output wire src_error, commit_fire, commit_error,
    output wire [31:0] src_addr, cta_tag, terminal_tag,
    output wire [63:0] src_value,
    output wire [1:0] cta_outcome, terminal_agg_outcome,
    output wire [3:0] terminal_agg_status,
    output wire [13:0] cta_bytes, terminal_agg_bytes,
    output wire [2:0] terminal_publish_status, terminal_fetch_status,
    output wire [7:0] terminal_publish_committed_bytes,
    output wire terminal_fetch_valid,
    output wire [1:0] terminal_fetch_meta_beats,
    output wire terminal_child_valid, terminal_agg_cta_mask, terminal_agg_notified_mask,
    output wire [2:0] guard_fire, guard_rsp_fire, guard_error,
    output wire [1:0] guard_op[3],
    output wire [24:0] guard_beat[3],
    output wire [1:0] phy_cmd_valid,
    input wire [1:0] phy_cmd_ready,
    output wire [2:0] phy_cmd_op[2], phy_cmd_bank[2],
    output wire [14:0] phy_cmd_row[2],
    output wire [5:0] phy_cmd_col[2], phy_cmd_token[2],
    output wire [575:0] phy_cmd_wcode[2],
    input wire [1:0] phy_cpl_valid, phy_cpl_error,
    output wire [1:0] phy_cpl_ready,
    input wire [5:0] phy_cpl_token[2],
    input wire [575:0] phy_cpl_rcode[2],
    output wire bank_fire,
    output wire [6:0] bank_row,
    output wire [3:0] bank_mask,
    output wire [31:0] bank_strobe,
    output wire [255:0] bank_data,
    input wire lsu_valid, lsu_write,
    output wire lsu_ready,
    input wire [6:0] lsu_row,
    input wire [7:0] lsu_tag,
    input wire [255:0] lsu_wdata,
    output wire lsu_rsp_valid,
    input wire lsu_rsp_ready,
    output wire [3:0] lsu_rsp_mask,
    output wire [7:0] lsu_rsp_tag,
    output wire [255:0] lsu_rsp_data,
    output wire [BAR_ADDR_W-1:0] owned_slot, neighbor_slot
);
    // Use the same BAR id with different high owner bits. Comparing only id
    // cannot identify this slot. The executing warp need not be that prefix.
    localparam logic [BAR_ADDR_W-1:0] SLOT = {NW_BITS'(1), NB_BITS'(3)};
    assign owned_slot = SLOT;
    assign neighbor_slot = {NW_BITS'(2), NB_BITS'(3)};
    `STATIC_ASSERT(NW_BITS >= 2 && NB_BITS >= 2 && `VX_CFG_NUM_SFU_BLOCKS == 1,
                   ("P59 requires disjoint owner prefixes and one direct WCTL requester"))
    VX_warp_ctl_if ctl();
    VX_warp_shared_if from_wctl();
    VX_warp_shared_if to_shared[1]();
    VX_txbar_bus_if tx();
    VX_execute_if #(.data_t(sfu_execute_t)) exec();
    VX_result_if #(.data_t(sfu_result_t)) exec_result();
    VX_gbar_bus_if gbar();
    assign gbar.req_ready = 1'b1;
    assign gbar.rsp_valid = 1'b0;
    assign gbar.rsp_data = '0;
    assign ctl.warp_pending_alm_empty = '1;
    assign ctl.lsu_sched_empty = {`VX_CFG_NUM_LSU_BLOCKS{lsu_fence_clear}};
    assign ctl.mmu_empty = 1'b1;
    assign ctl.dvstack_ptr = '0;
    assign ctl.mscratch = '0;
    sfu_execute_t operands;
    always_comb begin
        operands = '0;
        operands.header.sop = 1;
        operands.header.eop = 1;
        operands.header.wid = op_wid;
        operands.header.tmask = 1;
        operands.op_type = INST_SFU_BAR;
        operands.op_args.wctl.is_bar_arrive = op_arrive;
        operands.op_args.wctl.is_sync_bar = op_sync;
        operands.rs1_data[0] = `VX_CFG_XLEN'(op_rs1);
        operands.rs2_data[0] = `VX_CFG_XLEN'(op_rs2);
    end
    assign exec.data = operands;
    assign exec.valid = op_valid;
    assign op_ready = exec.ready;
    assign exec_result.ready = 1'b1;
    assign op_result_valid = exec_result.valid;
    assign op_result_phase = exec_result.data.data[0][0];
    // Only BAR is presented to this standalone WCTL. Its posted side
    // effects and the unused architectural payload must not become a test
    // source of transport completion or an unrelated warp action.
    wire wspawn_apply, warp_done, wspawn_pending;
    wire [`VX_CFG_NUM_WARPS-1:0] wspawn_wmask;
    wire [PC_BITS-1:0] wspawn_pc;
    wire [NW_WIDTH-1:0] wspawn_wid, warp_done_wid;
    wire [`VX_CFG_MEM_ADDR_WIDTH-1:0] wspawn_mscratch;
    assign unexpected_wctl = ctl.tmc_valid || ctl.split_valid || ctl.sjoin_valid || ctl.wsync_valid
                           || wspawn_apply || warp_done || wspawn_pending;
    `UNUSED_VAR ({wspawn_wmask,wspawn_pc,wspawn_wid,wspawn_mscratch,warp_done_wid})
    `UNUSED_VAR ({ctl.wid, ctl.tmc, ctl.split, ctl.sjoin, ctl.dvstack_wid,
                 exec_result.data.header, exec_result.data.data, gbar.req_data, gbar.rsp_ready})
    VX_wctl_unit #(.INSTANCE_ID("p59-wctl"), .NUM_LANES(`VX_CFG_NUM_SFU_LANES)) u_wctl (
        .clk, .reset, .execute_if(exec), .warp_ctl_if(ctl), .warp_shared_if(from_wctl), .result_if(exec_result)
    );
    VX_warp_shared_unit #(.INSTANCE_ID("p59-shared"), .NUM_REQS(1)) u_shared (
        .clk, .reset, .core_id('0), .warp_shared_if(to_shared), .txbar_bus_if(tx), .active_warps('1),
        .bar_unlock_valid(bar_unlock), .bar_unlock_mask, .gbar_bus_if(gbar),
        .wspawn_apply, .wspawn_wmask, .wspawn_pc, .wspawn_wid, .wspawn_mscratch,
        .warp_done, .warp_done_wid, .wspawn_pending
    );
    assign shared_valid = to_shared[0].req_valid;
    assign shared_ready = to_shared[0].req_ready;
    assign {shared_event,shared_arrive,shared_need_rsp,shared_slot,shared_size_m1,shared_phase} =
           {to_shared[0].req_data.bar.is_event,to_shared[0].req_data.bar.is_arrive,to_shared[0].req_data.has_rsp,
            to_shared[0].req_data.bar_addr,to_shared[0].req_data.bar.size_m1,to_shared[0].req_data.bar.phase};
    assign {shared_rsp_valid,shared_rsp_phase} = {to_shared[0].rsp_valid,to_shared[0].rsp_phase};
    assign {tx_valid,tx_ready,tx_done,tx_slot} = {tx.valid,tx.ready,tx.data.is_done,tx.data.addr};
    // Passive taps on the primitive that actually updates the stock barrier.
    assign bar_write = u_shared.bar_unit.store_state_write;
    assign bar_write_slot = u_shared.bar_unit.store_waddr;
    assign {bar_event,bar_arrive,bar_direction} = {u_shared.bar_unit.req_data.is_event,
           u_shared.bar_unit.req_data.is_arrive,u_shared.bar_unit.req_data.phase};
    assign {bar_old_phase,bar_new_phase} = {u_shared.bar_unit.phase_r,u_shared.bar_unit.phase_n};
    assign {bar_old_mask,bar_new_mask} = {u_shared.bar_unit.mask_r,u_shared.bar_unit.mask_n};
    assign bar_old_events = 16'(u_shared.bar_unit.events_r);
    assign bar_new_events = 16'(u_shared.bar_unit.events_n);

    wire cta_valid, cta_ready, terminal_valid, terminal_ready, publish_ready;
    wire publish_valid = submit_valid && publish_allow;
    assign publish_fire = publish_valid && publish_ready;
    assign publish_tag = lease_epoch;
    assign cta_fire = cta_valid && cta_ready;
    assign terminal_fire = terminal_valid && terminal_ready;
    wire terminal_fetch_corrected, terminal_lease_protocol_fault;
    wire [12:0] grant_lmem_base;
    wire [13:0] grant_lmem_begin, grant_lmem_end;
    wire grant_cta;
    assign grant_lmem_shape = grant_cta && (grant_lmem_base == 0) && (grant_lmem_begin == 0) && (grant_lmem_end == 32);
    wire [2:0] terminal_agg_codec_status;
    VX_dxa_v2_guarded_cta_txbar_bridge #(.TAG_WIDTH(32), .LMEM_ADDR_WIDTH(13), .BAR_SLOT(SLOT)) u_bridge (
        .clk, .reset, .bind_valid, .bind_ready, .bind_epoch, .bind_bar_addr, .bind_wid, .bind_phase, .bind_expected_bytes,
        .wctl_if(from_wctl), .shared_if(to_shared[0]), .txbar_if(tx), .publish_allow, .publish_valid, .publish_fire, .publish_tag,
        .cta_valid, .cta_ready, .cta_tag, .cta_outcome, .cta_bytes,
        .terminal_valid, .terminal_ready, .terminal_tag, .terminal_publish_status,
        .terminal_publish_committed_bytes, .terminal_fetch_valid, .terminal_fetch_status, .terminal_fetch_meta_beats,
        .terminal_fetch_corrected, .terminal_child_valid, .terminal_agg_cta_mask, .terminal_agg_notified_mask,
        .terminal_agg_outcome, .terminal_agg_status, .terminal_agg_codec_status, .terminal_agg_bytes, .terminal_lease_protocol_fault,
        .result_valid, .result_ready, .result_epoch, .result_status, .result_bytes, .result_transport_valid,
        .txbar_allow, .owner_drained, .lease_active, .lease_epoch, .lease_phase,
        .expect_applied, .arrive_applied, .wait_applied, .txbar_applied, .quarantined, .protocol_fault
    );

    localparam DMA_TAG_W = UUID_WIDTH + 1;
    VX_mem_bus_if #(.DATA_SIZE(32), .TAG_WIDTH(DMA_TAG_W), .ADDR_WIDTH(7)) dma[1]();
    wire [2:0] req_valid, req_ready, rsp_valid, rsp_ready, rsp_correct;
    wire [7:0] req_tag[3], rsp_tag[3];
    wire [1:0] rsp_op[3];
    wire [63:0] strobe[3];
    wire [511:0] req_data[3], rsp_data[3];
    wire lease_fault, pub_fault, fetch_fault, payload_fault, receiver_fault, disp_fault, corrected;
    assign service_fault = lease_fault || pub_fault || fetch_fault || payload_fault || receiver_fault || disp_fault || corrected;
    assign guard_fire = req_valid & req_ready;
    assign guard_rsp_fire = rsp_valid & rsp_ready;
    VX_dxa_v2_guarded_descriptor_service #(
        .ADDR_WIDTH(32), .LMEM_ADDR_WIDTH(13), .DIM_WIDTH(8), .NUM_CTA(1),
        .TAG_WIDTH(32), .GUARD_TAG_WIDTH(8), .DE_HISTORY_BYTES(512), .LMEM_ENDPOINT_ROWS(128)
    ) u_service (
        .clk, .reset, .publish_valid, .publish_ready, .publish_tag,
        .publish_desc_addr(32'h180), .publish_desc_window_base(32'h180), .publish_desc_window_end(32'h200),
        .publish_payload_window_base(payload_base), .publish_payload_window_end(payload_end),
        .publish_lmem_base('0), .publish_lmem_window_base('0), .publish_lmem_window_end(14'd32),
        .publish_cta_mask(1'b1), .publish_rank(3'd1), .publish_elem_log2(2'd2), .publish_source_base(source_base),
        .publish_shape(40'd2), .publish_extent(40'd2), .publish_origin('0), .publish_strides(160'd4),
        .publish_expected_bytes(14'd8), .publish_oob_fill('0), .publish_swizzle('0), .publish_im2col(1'b0),
        .publish_batch('0), .publish_step('0), .publish_dilation('0), .publish_pad('0),
        .publish_decompress(1'b0), .publish_codec('0), .publish_input_bytes('0),
        .publish_terminal_allow(1'b1), .aggregate_terminal_allow(1'b1),
        .dma_bus_if(dma), .cta_valid, .cta_ready, .cta_tag, .cta_outcome, .cta_bytes,
        .rsp_valid(terminal_valid), .rsp_ready(terminal_ready), .rsp_tag(terminal_tag),
        .rsp_publish_status(terminal_publish_status), .rsp_publish_committed_bytes(terminal_publish_committed_bytes),
        .rsp_fetch_valid(terminal_fetch_valid), .rsp_fetch_status(terminal_fetch_status),
        .rsp_fetch_meta_beats(terminal_fetch_meta_beats), .rsp_fetch_corrected(terminal_fetch_corrected),
        .rsp_child_valid(terminal_child_valid), .rsp_agg_cta_mask(terminal_agg_cta_mask),
        .rsp_agg_notified_mask(terminal_agg_notified_mask), .rsp_agg_outcome(terminal_agg_outcome),
        .rsp_agg_status(terminal_agg_status), .rsp_agg_codec_status(terminal_agg_codec_status),
        .rsp_agg_bytes(terminal_agg_bytes), .rsp_lease_protocol_fault(terminal_lease_protocol_fault),
        .lease_valid(grant_valid), .lease_tag(grant_epoch), .lease_desc_addr(grant_desc),
        .lease_payload_window_base(grant_base), .lease_payload_window_end(grant_end),
        .lease_lmem_base(grant_lmem_base), .lease_lmem_window_base(grant_lmem_begin), .lease_lmem_window_end(grant_lmem_end),
        .lease_cta_mask(grant_cta), .lease_child_admitted(grant_child),
        .lease_protocol_fault(lease_fault), .publish_protocol_fault(pub_fault), .fetch_protocol_fault(fetch_fault),
        .payload_guard_protocol_fault(payload_fault), .receiver_protocol_fault(receiver_fault),
        .dispatch_protocol_fault(disp_fault), .payload_hbm_corrected_pulse(corrected),
        .publish_guard_req_valid(req_valid[0]),
        .publish_guard_req_ready(req_ready[0]),
        .publish_guard_req_op(guard_op[0]),
        .publish_guard_req_beat(guard_beat[0]),
        .publish_guard_req_tag(req_tag[0]),
        .publish_guard_req_data(req_data[0]),
        .publish_guard_req_strobe(strobe[0]),
        .publish_guard_rsp_valid(rsp_valid[0]),
        .publish_guard_rsp_ready(rsp_ready[0]),
        .publish_guard_rsp_op(rsp_op[0]),
        .publish_guard_rsp_tag(rsp_tag[0]),
        .publish_guard_rsp_data(rsp_data[0]),
        .publish_guard_rsp_corrected(rsp_correct[0]),
        .publish_guard_rsp_error(guard_error[0]),
        .fetch_guard_req_valid(req_valid[1]),
        .fetch_guard_req_ready(req_ready[1]),
        .fetch_guard_req_op(guard_op[1]),
        .fetch_guard_req_beat(guard_beat[1]),
        .fetch_guard_req_tag(req_tag[1]),
        .fetch_guard_req_data(req_data[1]),
        .fetch_guard_req_strobe(strobe[1]),
        .fetch_guard_rsp_valid(rsp_valid[1]),
        .fetch_guard_rsp_ready(rsp_ready[1]),
        .fetch_guard_rsp_op(rsp_op[1]),
        .fetch_guard_rsp_tag(rsp_tag[1]),
        .fetch_guard_rsp_data(rsp_data[1]),
        .fetch_guard_rsp_corrected(rsp_correct[1]),
        .fetch_guard_rsp_error(guard_error[1]),
        .payload_guard_req_valid(req_valid[2]),
        .payload_guard_req_ready(req_ready[2]),
        .payload_guard_req_op(guard_op[2]),
        .payload_guard_req_beat(guard_beat[2]),
        .payload_guard_req_tag(req_tag[2]),
        .payload_guard_req_data(req_data[2]),
        .payload_guard_req_strobe(strobe[2]),
        .payload_guard_rsp_valid(rsp_valid[2]),
        .payload_guard_rsp_ready(rsp_ready[2]),
        .payload_guard_rsp_op(rsp_op[2]),
        .payload_guard_rsp_tag(rsp_tag[2]),
        .payload_guard_rsp_data(rsp_data[2]),
        .payload_guard_rsp_corrected(rsp_correct[2]),
        .payload_guard_rsp_error(guard_error[2])
    );
    assign child_fire = u_service.dxa_cmd_fire;
    assign agg_fire = u_service.agg_fire;
    assign src_fire = u_service.u_cta.u_hbm.gmem_req_valid && u_service.u_cta.u_hbm.gmem_req_ready;
    assign src_addr = u_service.u_cta.u_hbm.gmem_req_addr;
    assign src_rsp_fire = u_service.u_cta.u_hbm.gmem_rsp_valid && u_service.u_cta.u_hbm.gmem_rsp_ready;
    assign src_error = u_service.u_cta.u_hbm.gmem_rsp_error;
    assign src_value = u_service.u_cta.u_hbm.gmem_rsp_data;
    assign commit_fire = u_service.u_cta.row_commit_valid && u_service.u_cta.row_commit_ready;
    assign commit_error = u_service.u_cta.row_commit_error;
    wire [1:0] overdue, lane_fault;
    wire guard_fault;
    assign phy_fault = guard_fault || (|lane_fault) || (|overdue) || gbar.req_valid;
    VX_hbm3e_guarded_top #(.CLIENTS(3), .CLIENT_TAG_BITS(8), .NATIVE_TAG_BITS(8)) u_guard (
        .clk, .reset, .req_valid, .req_ready, .req_op(guard_op), .req_beat(guard_beat), .req_tag, .req_data, .req_strobe(strobe),
        .rsp_valid, .rsp_ready, .rsp_op, .rsp_tag, .rsp_data, .rsp_corrected(rsp_correct), .rsp_error(guard_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
        .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode,
        .phy_cpl_error, .refresh_overdue(overdue), .phy_protocol_fault(lane_fault), .guard_protocol_fault(guard_fault)
    );
    VX_lsu_mem_if #(.NUM_LANES(4), .DATA_SIZE(8), .TAG_WIDTH(8), .ADDR_WIDTH(9)) lsu[1]();
    VX_lmem_unit #(
        .SIZE(4096), .NUM_BLOCKS(1), .NUM_LANES(4), .NUM_BANKS(4), .WORD_SIZE(8),
        .ADDR_WIDTH(9), .TAG_WIDTH(8), .DMA_ENABLE(1), .DMA_TAG_WIDTH(DMA_TAG_W), .AMO_ENABLE(0)
    ) u_lmem (
        .clk, .reset,
`ifdef PERF_ENABLE
        .lmem_perf(),
`endif
        .lsu_mem_if(lsu), .dma_bus_if(dma[0])
    );
    assign bank_fire = u_lmem.dma_fire;
    assign bank_row = dma[0].req_data.addr;
    assign bank_strobe = dma[0].req_data.byteen;
    assign bank_data = dma[0].req_data.data;
    assign lsu[0].req_valid = lsu_valid;
    assign lsu[0].req_data.rw = lsu_write;
    assign lsu[0].req_data.mask = '1;
    assign lsu[0].req_data.user = '0;
    assign lsu[0].req_data.tag = lsu_tag;
    assign lsu[0].req_data.byteen = '1;
    assign lsu[0].req_data.data = lsu_wdata;
    assign lsu_ready = lsu[0].req_ready;
    assign lsu[0].rsp_ready = lsu_rsp_ready;
    assign {lsu_rsp_valid,lsu_rsp_mask,lsu_rsp_tag,lsu_rsp_data} =
           {lsu[0].rsp_valid,lsu[0].rsp_data.mask,lsu[0].rsp_data.tag,lsu[0].rsp_data.data};
    for (genvar b=0; b<4; ++b) begin : g_bank
        assign lsu[0].req_data.addr[b] = {lsu_row,2'(b)};
        assign bank_mask[b] = u_lmem.g_data_store[b].dma_wr_b;
    end
endmodule
