// SPDX-License-Identifier: Apache-2.0
// Two independent derived stock-core islands with the real paired service.
`include "VX_define.vh"
module tb_dxa_v2_rv64_guarded_role_pair_service_top import VX_gpu_pkg::*; import VX_dxa_pkg::*; (
    input wire clk, reset,
    output wire host_bind_fire,
    output wire [1:0] member_accept,
    output wire group_retire_fire, group_quarantined, rsp_success,
    output wire [31:0] rsp_epoch,
    output wire [31:0] rsp_member_seq[2], rsp_member_bytes[2],
    output wire [2:0] rsp_member_kind[2],
    output wire [7:0] rsp_member_status[2],
    output wire [1:0] rsp_member_projected,
    output wire native_slot1_active,
    input wire [31:0]  submit_seq[2],
    input wire  submit_phase[2],
    input wire  dcr_valid[2],
    input wire [VX_DCR_ADDR_WIDTH-1:0]  dcr_addr[2],
    input wire [31:0]  dcr_data[2],
    output wire  dcr_rsp_valid[2],
    output wire  core_launch_fire[2],
    output wire  kmu_valid[2],
    output wire  kmu_busy[2],
    output wire  kmu_eop[2],
    output wire  kmu_single[2],
    output wire [63:0]  kmu_pc[2],
    output wire [63:0]  kmu_entry[2],
    output wire [63:0]  kmu_param[2],
    output wire [31:0]  kmu_lmem_size[2],
    output wire [7:0]  kmu_context[2],
    output wire  core_busy[2],
    output wire  lsu_busy[2],
    input wire  txbar_allow[2],
    input wire  program_ack_allow[2],
    input wire  owner_drain_allow[2],
    output wire  member_done_valid[2],
    output wire  member_done_projected[2],
    output wire [31:0]  member_done_epoch[2],
    output wire [31:0]  member_done_seq[2],
    output wire [31:0]  member_done_bytes[2],
    output wire [2:0]  member_done_kind[2],
    output wire [7:0]  member_done_status[2],
    output wire  owner_drain_eligible[2],
    output wire  owner_drain_fire[2],
    output wire  member_lease[2],
    output wire  member_admitted[2],
    output wire  member_claimed[2],
    output wire  member_acked[2],
    output wire  member_drained[2],
    output wire  member_quarantine[2],
    output wire [31:0]  member_epoch[2],
    output wire [31:0]  member_seq[2],
    output wire  mailbox_fault[2],
    output wire  endpoint_fault[2],
    output wire  mailbox_live[2],
    output wire  mailbox_receptive[2],
    output wire  cpu_claim[2],
    output wire  cpu_ack[2],
    output wire  claim_fire[2],
    output wire  result_post[2],
    output wire  program_ack_fire[2],
    output wire  mailbox_release[2],
    output wire  mailbox_bind_fire[2],
    output wire  result_seq_seen[2],
    output wire  result_status_seen[2],
    output wire  expect_applied[2],
    output wire  arrive_applied[2],
    output wire  wait_applied[2],
    output wire  txbar_applied[2],
    output wire  stock_bar_fire[2],
    output wire  stock_bar_expect[2],
    output wire  stock_bar_arrive[2],
    output wire  stock_bar_wait[2],
    output wire  stock_bar_rsp_valid[2],
    output wire  stock_bar_rsp_phase[2],
    output wire [BAR_ADDR_W-1:0]  stock_bar_slot[2],
    output wire [NW_WIDTH-1:0]  stock_bar_wid[2],
    output wire [BAR_SIZE_W-1:0]  stock_bar_size_m1[2],
    output wire  stock_bar_phase[2],
    output wire  stock_store_valid[2],
    output wire  stock_store_event[2],
    output wire  stock_store_arrive[2],
    output wire  stock_store_direction[2],
    output wire [BAR_ADDR_W-1:0]  stock_store_slot[2],
    output wire  stock_old_phase[2],
    output wire  stock_new_phase[2],
    output wire [15:0]  stock_old_debt[2],
    output wire [15:0]  stock_new_debt[2],
    output wire [`VX_CFG_NUM_WARPS-1:0]  stock_old_waiters[2],
    output wire [`VX_CFG_NUM_WARPS-1:0]  stock_new_waiters[2],
    output wire  stock_unlock[2],
    output wire [`VX_CFG_NUM_WARPS-1:0]  stock_unlock_mask[2],
    output wire [`VX_CFG_NUM_WARPS-1:0]  scheduler_active[2],
    output wire [`VX_CFG_NUM_WARPS-1:0]  scheduler_stalled[2],
    output wire  txbar_offer[2],
    output wire  txbar_fire[2],
    output wire  txbar_done[2],
    output wire [BAR_ADDR_W-1:0]  txbar_slot[2],
    output wire  legacy_txbar_valid[2],
    output wire  legacy_txbar_ready[2],
    output wire  legacy_txbar_done[2],
    output wire [BAR_ADDR_W-1:0]  legacy_txbar_addr[2],
    output wire  dxa_req_valid[2],
    output wire  gbar_req_valid[2],
    output wire  i_req_valid[2],
    output wire  i_req_write[2],
    input wire  i_req_ready[2],
    output wire [63:0]  i_req_addr[2],
    output wire [63:0]  i_req_tag[2],
    output wire [3:0]  i_req_strb[2],
    output wire [31:0]  i_req_attr[2],
    input wire  i_rsp_valid[2],
    output wire  i_rsp_ready[2],
    input wire [ICACHE_TAG_WIDTH-1:0]  i_rsp_tag[2],
    input wire [31:0]  i_rsp_data[2],
    output wire  i_req_fire[2],
    output wire  i_rsp_fire[2],
    output wire  i_debt[2],
    output wire  d_req_valid[2],
    output wire  d_req_ready[2],
    output wire  d_req_write[2],
    output wire [63:0]  d_req_addr[2],
    output wire [63:0]  d_req_tag[2],
    output wire [31:0]  d_req_strb[2],
    output wire [31:0]  d_req_attr[2],
    output wire [255:0]  d_req_data[2],
    output wire  d_is_mailbox[2],
    output wire  d_req_fire[2],
    output wire  mailbox_bus_fire[2],
    output wire  d_rsp_valid[2],
    output wire  d_rsp_ready[2],
    output wire  d_rsp_fire[2],
    output wire  d_debt[2],
    output wire [63:0]  d_rsp_tag[2],
    output wire [255:0]  d_rsp_data[2],
    input wire  d_return_allow[2],
    input wire  sink_ready[2],
    output wire  sink_fire[2],
    output wire [7:0]  d_ports[2],
    output wire [7:0]  d_select_bits[2],
    output wire [7:0]  d_word_bytes[2],
    output wire [DCACHE_NUM_REQS-1:0]  d_core_req_valid[2],
    output wire [DCACHE_NUM_REQS-1:0]  d_core_req_fire[2],
    output wire [DCACHE_NUM_REQS-1:0]  d_core_rsp_fire[2],
    output wire [63:0]  d_core_req_tag[2][DCACHE_NUM_REQS],
    output wire [63:0]  d_core_rsp_tag[2][DCACHE_NUM_REQS],
    output wire  local_req_valid[2],
    output wire  local_req_ready[2],
    output wire  local_req_write[2],
    output wire [3:0]  local_req_mask[2],
    output wire [15:0]  local_req_word[2][4],
    output wire [7:0]  local_req_strb[2][4],
    output wire [63:0]  local_req_tag[2],
    output wire  local_rsp_valid[2],
    output wire  local_rsp_ready[2],
    output wire [3:0]  local_rsp_mask[2],
    output wire [63:0]  local_rsp_tag[2],
    output wire [63:0]  local_rsp_data[2][4],
    output wire  core_probe_fire[2],
    output wire [3:0]  core_probe_mask[2],
    input wire  submit_valid,
    input wire [1:0]  submit_case,
    input wire [31:0]  submit_epoch,
    output wire  submit_ready,
    output wire  publish_fire,
    output wire  source_lease_valid,
    output wire  source_child_admitted,
    output wire [31:0]  source_lease_tag,
    output wire  lease_active,
    output wire  protocol_fault,
    output wire  service_fault,
    output wire  guard_fault,
    output wire [31:0]  lease_epoch,
    input wire [2:0]  bank_allow,
    output wire [2:0]  source_event_valid,
    output wire [2:0]  source_event_ready,
    output wire [31:0]  source_event_tag[3],
    output wire [1:0]  source_event_outcome[3],
    output wire [13:0]  source_event_bytes[3],
    output wire  agg_native_valid,
    output wire  agg_native_fire,
    output wire  child_fire,
    output wire  engine_terminal_fire,
    output wire [31:0]  agg_tag,
    output wire [31:0]  engine_tag,
    output wire [2:0]  agg_mask,
    output wire [2:0]  agg_notified,
    output wire [2:0]  agg_codec,
    output wire [2:0]  engine_mask,
    output wire [2:0]  engine_codec,
    output wire [1:0]  agg_outcome,
    output wire [3:0]  agg_status,
    output wire [3:0]  engine_status,
    output wire [13:0]  agg_bytes[3],
    output wire [13:0]  engine_bytes[3],
    output wire [7:0]  child_extent0,
    output wire [31:0]  child_tag,
    output wire [31:0]  child_source,
    output wire [2:0]  child_mask,
    output wire [31:0]  child_input_bytes,
    output wire [13:0]  child_expected,
    output wire [2:0]  child_rank,
    output wire [1:0]  child_elem,
    output wire [1:0]  child_codec,
    output wire  child_decompress,
    output wire  terminal_valid,
    output wire  terminal_ready,
    output wire  raw_valid,
    input wire  raw_ready,
    output wire [31:0]  terminal_tag,
    output wire [2:0]  terminal_publish_status,
    output wire [7:0]  terminal_publish_committed_bytes,
    output wire  terminal_fetch_valid,
    output wire [2:0]  terminal_fetch_status,
    output wire [1:0]  terminal_fetch_meta_beats,
    output wire  terminal_fetch_corrected,
    output wire  terminal_child_valid,
    output wire [2:0]  terminal_agg_cta_mask,
    output wire [2:0]  terminal_agg_notified_mask,
    output wire [1:0]  terminal_agg_outcome,
    output wire [3:0]  terminal_agg_status,
    output wire [2:0]  terminal_agg_codec_status,
    output wire [13:0]  terminal_agg_bytes[3],
    output wire  terminal_lease_protocol_fault,
    output wire [31:0]  raw_tag,
    output wire [2:0]  raw_publish_status,
    output wire [7:0]  raw_publish_committed_bytes,
    output wire  raw_fetch_valid,
    output wire [2:0]  raw_fetch_status,
    output wire [1:0]  raw_fetch_meta_beats,
    output wire  raw_fetch_corrected,
    output wire  raw_child_valid,
    output wire [2:0]  raw_agg_cta_mask,
    output wire [2:0]  raw_agg_notified_mask,
    output wire [1:0]  raw_agg_outcome,
    output wire [3:0]  raw_agg_status,
    output wire [2:0]  raw_agg_codec_status,
    output wire [13:0]  raw_agg_bytes[3],
    output wire  raw_lease_protocol_fault,
    output wire [1:0]  role_event_valid,
    output wire [1:0]  role_result_valid,
    output wire [1:0]  role_event_ready,
    output wire [1:0]  role_result_ready,
    output wire [31:0]  role_event_epoch[2],
    output wire [31:0]  role_result_epoch[2],
    output wire [1:0]  role_event_outcome[2],
    output wire [2:0]  role_result_kind[2],
    output wire [7:0]  role_result_status[2],
    output wire [13:0]  role_event_bytes[2],
    output wire [13:0]  role_result_bytes[2],
    output wire [1:0]  role_result_child_admitted,
    output wire [1:0]  role_result_event_delivered,
    output wire [2:0]  guard_req_valid,
    output wire [2:0]  guard_req_ready,
    output wire [2:0]  guard_rsp_valid,
    output wire [2:0]  guard_rsp_ready,
    output wire [1:0]  guard_op[3],
    output wire [1:0]  guard_rsp_op[3],
    output wire [24:0]  guard_beat[3],
    output wire [7:0]  guard_tag[3],
    output wire [7:0]  guard_rsp_tag[3],
    output wire [63:0]  guard_strobe[3],
    output wire [511:0]  guard_data[3],
    output wire [511:0]  guard_rsp_data[3],
    output wire [2:0]  guard_rsp_corrected,
    output wire [2:0]  guard_rsp_error,
    output wire  native_req_valid,
    output wire  native_req_ready,
    output wire  native_req_write,
    output wire [24:0]  native_req_beat,
    output wire [7:0]  native_req_tag,
    output wire [511:0]  native_req_data,
    output wire  native_rsp_valid,
    output wire  native_rsp_ready,
    output wire  native_rsp_write,
    output wire  native_rsp_error,
    output wire  native_rsp_corrected,
    output wire [7:0]  native_rsp_tag,
    output wire [511:0]  native_rsp_data,
    output wire [1:0]  phy_cmd_valid,
    output wire [1:0]  phy_cpl_ready,
    output wire [1:0]  refresh_overdue,
    output wire [1:0]  phy_protocol_fault,
    input wire [1:0]  phy_cmd_ready,
    input wire [1:0]  phy_cpl_valid,
    input wire [1:0]  phy_cpl_error,
    output wire [2:0]  phy_cmd_op[2],
    output wire [2:0]  phy_cmd_bank[2],
    output wire [14:0]  phy_cmd_row[2],
    output wire [5:0]  phy_cmd_col[2],
    output wire [5:0]  phy_cmd_token[2],
    output wire [575:0]  phy_cmd_wcode[2],
    input wire [5:0]  phy_cpl_token[2],
    input wire [575:0]  phy_cpl_rcode[2],
    output wire  src_valid,
    output wire  src_ready,
    output wire  src_rsp_valid,
    output wire  src_rsp_ready,
    output wire  src_error,
    output wire  src_corrected,
    output wire  feed_error,
    output wire [31:0]  src_addr,
    output wire [1:0]  src_size,
    output wire [63:0]  src_value,
    output wire  decoder_req_valid,
    output wire  decoder_req_ready,
    output wire  decoder_in_valid,
    output wire  decoder_in_ready,
    output wire  decoder_out_valid,
    output wire  decoder_out_ready,
    output wire  decoder_last,
    output wire  decoder_done_valid,
    output wire  decoder_done_ready,
    output wire [1:0]  decoder_codec,
    output wire [2:0]  decoder_error,
    output wire [31:0]  decoder_input_count,
    output wire [31:0]  decoder_output_count,
    output wire [7:0]  decoder_input,
    output wire [7:0]  decoder_output,
    output wire [2:0]  bank_valid,
    output wire [2:0]  bank_ready,
    output wire [2:0]  bank_fire,
    output wire [DXA_LMEM_ADDR_W-1:0] bank_row[3],
    output wire [31:0]  bank_strobe[3],
    output wire [255:0]  bank_data[3],
    output wire [3:0]  bank_mask[3],
    output wire [1:0]  commit_slot,
    output wire  commit_valid,
    output wire  commit_ready,
    output wire  commit_error,
    input wire [2:0]  lsu_valid,
    input wire [2:0]  lsu_rsp_ready,
    output wire [2:0]  lsu_ready,
    output wire [2:0]  lsu_rsp_valid,
    input wire  lsu_write,
    input wire [6:0]  lsu_row,
    input wire [7:0]  lsu_tag,
    input wire [255:0]  lsu_wdata,
    output wire [7:0]  lsu_rsp_tag[3],
    output wire [3:0]  lsu_rsp_mask[3],
    output wire [255:0]  lsu_rsp_data[3]
);

    localparam integer D_SEL_BITS = `ARB_SEL_BITS(DCACHE_NUM_REQS, 1);
    localparam integer D_JOIN_TAG_BITS = DCACHE_TAG_WIDTH + D_SEL_BITS;
    localparam logic [63:0] MAILBOX_BASE = 64'h9000;
    localparam logic [63:0] KERNEL_PC = 64'h20000;
    localparam logic [`VX_CFG_MEM_ADDR_WIDTH-1:0] MAILBOX = `VX_CFG_MEM_ADDR_WIDTH'(64'h9000);
    localparam logic [1:0][BAR_ADDR_W-1:0] SLOTS = {BAR_ADDR_W'(5),BAR_ADDR_W'(3)};
    `ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        (|lsu_valid) |-> lsu_tag == 8'(DXA_LMEM_OUT_TAG_W'(lsu_tag)));
    `endif
    VX_kmu_bus_if kmu_in_if[2](), kmu_out_if[2]();
    VX_warp_shared_if wctl_if[2](), shared_if[2]();
    VX_txbar_bus_if txbar_if[2]();
    VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(D_JOIN_TAG_BITS)) lsu_bus_if[2]();
    VX_mem_bus_if #(.DATA_SIZE(DXA_LMEM_WORD_SIZE), .ADDR_WIDTH(DXA_LMEM_ADDR_W),
        .TAG_WIDTH(DXA_LMEM_OUT_TAG_W), .ATTR_WIDTH(DXA_LMEM_ATTR_W)) owner_dma_if[2]();
    wire [1:0] owner_valid_p, owner_ready_p, ack_allow_p, tx_allow_p;
    wire [1:0][31:0] seq_p, owner_epoch_p, owner_seq_p;
    wire [1:0] phase_p;
    wire [1:0] admitted_p, claimed_p, acked_p, drained_p, expect_p, arrive_p, wait_p;
    wire [1:0] tx_applied_p, quarantined_p, settled_p, endpoint_fault_p, mailbox_fault_p;
    wire [1:0][31:0] leased_seq_p, rsp_seq_p, rsp_bytes_p;
    wire [1:0][2:0] rsp_kind_p;
    wire [1:0][7:0] rsp_status_p;
    wire [2:0][`VX_CFG_LMEM_LOG_SIZE:0] raw_bytes_p;
    wire [31:0] source_base = 32'h534 + 32'(submit_case)*32'h80;
    wire [31:0] payload_base = 32'h500 + 32'(submit_case)*32'h80;
    logic failed_audit_q;
    always_ff @(posedge clk) begin
        if (reset || host_bind_fire) failed_audit_q <= 1'b0;
        else if (raw_valid && raw_ready && !rsp_success) failed_audit_q <= 1'b1;
    end
    wire public_bind_ready;
    wire fixture_open = !reset && !(|lsu_valid) && !kmu_busy[0] && !kmu_busy[1];
    assign submit_ready = fixture_open && public_bind_ready;
    assign host_bind_fire = submit_valid && submit_ready;
    assign bank_valid[1] = native_slot1_active;
    assign bank_ready[1] = 1'b0;
    assign bank_fire[1] = 1'b0;
    assign {bank_row[1],bank_strobe[1],bank_data[1],bank_mask[1],lsu_ready[1],lsu_rsp_valid[1],
            lsu_rsp_tag[1],lsu_rsp_mask[1],lsu_rsp_data[1]} = '0;
    for(genvar ROLE=0;ROLE<2;++ROLE) begin : g_island

        logic probe_read_pending_q, saw_core_busy_q;
        always_ff @(posedge clk) begin
            if (reset || host_bind_fire) saw_core_busy_q <= 1'b0;
            else if (member_admitted[ROLE] && core_busy[ROLE]) saw_core_busy_q <= 1'b1;
        end
        assign wctl_if[ROLE].req_valid = core_to_service[0].req_valid;
        assign wctl_if[ROLE].req_data = core_to_service[0].req_data;
        assign core_to_service[0].req_ready = wctl_if[ROLE].req_ready;
        assign core_to_service[0].rsp_valid = wctl_if[ROLE].rsp_valid;
        assign core_to_service[0].rsp_phase = wctl_if[ROLE].rsp_phase;
        assign service_to_core[0].req_valid = shared_if[ROLE].req_valid;
        assign service_to_core[0].req_data = shared_if[ROLE].req_data;
        assign shared_if[ROLE].req_ready = service_to_core[0].req_ready;
        assign shared_if[ROLE].rsp_valid = service_to_core[0].rsp_valid;
        assign shared_if[ROLE].rsp_phase = service_to_core[0].rsp_phase;
        assign ack_allow_p[ROLE] = program_ack_allow[ROLE];
        assign tx_allow_p[ROLE] = txbar_allow[ROLE];
        assign seq_p[ROLE] = submit_seq[ROLE];
        assign phase_p[ROLE] = submit_phase[ROLE];
        assign owner_valid_p[ROLE] = owner_drain_valid;
        assign owner_epoch_p[ROLE] = member_epoch[ROLE];
        assign owner_seq_p[ROLE] = member_seq[ROLE];
    `STATIC_ASSERT(`VX_CFG_XLEN == 64 && ICACHE_NUM_REQS == 1,
                   ("single RV64 instruction endpoint required"))
    `STATIC_ASSERT(`VX_CFG_NUM_LSU_BLOCKS == 1 && `VX_CFG_NUM_LSU_LANES == 4
                 && `VX_CFG_LMEM_NUM_BANKS == 4 && DXA_LMEM_WORD_SIZE == 32,
                   ("single four-lane and four-bank RV64 LMEM fixture required"))
    `STATIC_ASSERT(DCACHE_WORD_SIZE == 8 || DCACHE_WORD_SIZE == 16 || DCACHE_WORD_SIZE == 32,
                   ("unsupported D-cache word size in RV64 mailbox fixture"))
    `STATIC_ASSERT(ICACHE_TAG_WIDTH <= 64 && D_JOIN_TAG_BITS <= 64 && DCACHE_NUM_REQS <= 8,
                   ("external memory probe shape too narrow"))

    VX_dcr_bus_if dcr_if();
    assign dcr_if.req_valid = dcr_valid[ROLE] && !reset;
    assign dcr_if.req_data = '{rw: 1'b1, addr: VX_DCR_ADDR_WIDTH'(dcr_addr[ROLE]), data: dcr_data[ROLE]};
    assign dcr_rsp_valid[ROLE] = dcr_if.rsp_valid;
    `UNUSED_VAR (dcr_if.rsp_data)

    kmu_req_t kmu_packet;
    assign kmu_packet = kmu_req_t'(kmu_in_if[ROLE].data);
    `UNUSED_VAR (kmu_packet)

    VX_warp_shared_if core_to_service[1]();
    VX_warp_shared_if service_to_core[1]();
    assign core_launch_fire[ROLE] = kmu_out_if[ROLE].valid && kmu_out_if[ROLE].ready;
    assign kmu_valid[ROLE] = kmu_in_if[ROLE].valid;
    assign kmu_eop[ROLE] = kmu_in_if[ROLE].eop;
    assign kmu_pc[ROLE] = 64'(to_fullPC(kmu_packet.PC));
    assign kmu_entry[ROLE] = 64'(to_fullPC(kmu_packet.entry));
    assign kmu_param[ROLE] = 64'(kmu_packet.param);
    assign kmu_lmem_size[ROLE] = 32'(kmu_packet.aligned_lmem_size);
    assign kmu_context[ROLE] = kmu_packet.ctx_id;
    assign kmu_single[ROLE] = kmu_in_if[ROLE].kind == KMU_KIND_COMPUTE
                     && kmu_packet.kind == KMU_KIND_COMPUTE
                     && kmu_packet.args.compute.grid_dim == {3{32'd1}}
                     && kmu_packet.args.compute.block_idx == '0
                     && kmu_packet.args.compute.block_dim == {3{(CTA_TID_WIDTH+1)'(1)}}
                     && kmu_packet.args.compute.block_size == (CTA_TID_WIDTH+1)'(1)
                     && kmu_packet.args.compute.cluster_size == (NW_WIDTH+1)'(1)
                     && kmu_packet.args.compute.is_first_of_cluster;
    VX_kmu #(.INSTANCE_ID(ROLE==0 ? "p64-kmu0" : "p64-kmu2")) u_kmu (
        .clk(clk), .reset(reset),
        .dcr_req_valid(dcr_if.req_valid), .dcr_req_rw(dcr_if.req_data.rw),
        .dcr_req_addr(dcr_if.req_data.addr), .dcr_req_data(dcr_if.req_data.data),
        .start(host_bind_fire), .busy(kmu_busy[ROLE]), .kmu_bus_if(kmu_in_if[ROLE])
    );

    VX_mem_bus_if #(.DATA_SIZE(ICACHE_WORD_SIZE), .TAG_WIDTH(ICACHE_TAG_WIDTH))
        i_bus[ICACHE_NUM_REQS]();
    assign i_req_valid[ROLE] = i_bus[0].req_valid;
    assign i_req_write[ROLE] = i_bus[0].req_data.rw;
    assign i_req_addr[ROLE] = 64'(i_bus[0].req_data.addr) << 2;
    assign i_req_tag[ROLE] = 64'(i_bus[0].req_data.tag);
    assign i_req_strb[ROLE] = i_bus[0].req_data.byteen;
    assign i_req_attr[ROLE] = 32'(i_bus[0].req_data.attr);
    `UNUSED_VAR (i_bus[0].req_data.data)
    assign i_bus[0].req_ready = i_req_ready[ROLE];
    assign i_bus[0].rsp_valid = i_rsp_valid[ROLE];
    assign i_bus[0].rsp_data.tag = ICACHE_TAG_WIDTH'(i_rsp_tag[ROLE]);
    assign i_bus[0].rsp_data.data = i_rsp_data[ROLE];
    assign i_rsp_ready[ROLE] = i_bus[0].rsp_ready;
    assign i_req_fire[ROLE] = i_req_valid[ROLE] && i_req_ready[ROLE];
    assign i_rsp_fire[ROLE] = i_rsp_valid[ROLE] && i_rsp_ready[ROLE];
    logic i_debt_q;
    always_ff @(posedge clk) begin
        if (reset)
            i_debt_q <= 1'b0;
        else if (i_req_fire[ROLE] != i_rsp_fire[ROLE])
            i_debt_q <= i_req_fire[ROLE];
    end
    assign i_debt[ROLE] = i_debt_q;

    VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(DCACHE_TAG_WIDTH))
        d_bus[DCACHE_NUM_REQS]();
    VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(D_JOIN_TAG_BITS)) d_join[1]();
    VX_mem_bus_arb #(
        .NUM_INPUTS(DCACHE_NUM_REQS), .NUM_OUTPUTS(1),
        .DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(DCACHE_TAG_WIDTH),
        .REQ_OUT_BUF(0), .RSP_OUT_BUF(0)
    ) u_d_join (
        .clk(clk), .reset(reset), .bus_in_if(d_bus), .bus_out_if(d_join)
    );
    assign d_ports[ROLE] = 8'(DCACHE_NUM_REQS);
    assign d_word_bytes[ROLE] = 8'(DCACHE_WORD_SIZE);
    assign d_select_bits[ROLE] = 8'(D_SEL_BITS);
    for (genvar p=0; p<DCACHE_NUM_REQS; ++p) begin : g_d_taps
        assign d_core_req_valid[ROLE][p] = d_bus[p].req_valid;
        assign d_core_req_fire[ROLE][p] = d_bus[p].req_valid && d_bus[p].req_ready;
        assign d_core_req_tag[ROLE][p] = 64'(d_bus[p].req_data.tag);
        assign d_core_rsp_fire[ROLE][p] = d_bus[p].rsp_valid && d_bus[p].rsp_ready;
        assign d_core_rsp_tag[ROLE][p] = 64'(d_bus[p].rsp_data.tag);
    end

    assign d_req_valid[ROLE] = d_join[0].req_valid;
    assign d_req_ready[ROLE] = d_join[0].req_ready;
    assign d_req_write[ROLE] = d_join[0].req_data.rw;
    assign d_req_addr[ROLE] = 64'(d_join[0].req_data.addr) << $clog2(DCACHE_WORD_SIZE);
    assign d_req_tag[ROLE] = 64'(d_join[0].req_data.tag);
    assign d_req_strb[ROLE] = 32'(d_join[0].req_data.byteen);
    assign d_req_attr[ROLE] = 32'(d_join[0].req_data.attr);
    assign d_req_data[ROLE] = 256'(d_join[0].req_data.data);
    assign d_is_mailbox[ROLE] = d_req_addr[ROLE][63:8] == MAILBOX_BASE[63:8];
    assign lsu_bus_if[ROLE].req_valid = d_req_valid[ROLE] && d_is_mailbox[ROLE];
    assign lsu_bus_if[ROLE].req_data = d_join[0].req_data;
    assign d_join[0].req_ready = d_is_mailbox[ROLE] ? lsu_bus_if[ROLE].req_ready
                                           : sink_ready[ROLE] && d_req_write[ROLE];
    assign mailbox_receptive[ROLE] = lsu_bus_if[ROLE].req_ready && d_return_allow[ROLE];
    assign d_req_fire[ROLE] = d_req_valid[ROLE] && d_req_ready[ROLE];
    assign sink_fire[ROLE] = d_req_fire[ROLE] && !d_is_mailbox[ROLE];

    // A two-sided test hold on the actual tagged data return, not a generator.
    assign d_join[0].rsp_valid = lsu_bus_if[ROLE].rsp_valid && d_return_allow[ROLE];
    assign d_join[0].rsp_data = lsu_bus_if[ROLE].rsp_data;
    assign lsu_bus_if[ROLE].rsp_ready = d_join[0].rsp_ready && d_return_allow[ROLE];
    assign d_rsp_valid[ROLE] = lsu_bus_if[ROLE].rsp_valid;
    assign d_rsp_ready[ROLE] = lsu_bus_if[ROLE].rsp_ready;
    assign d_rsp_data[ROLE] = 256'(lsu_bus_if[ROLE].rsp_data.data);
    assign d_rsp_tag[ROLE] = 64'(lsu_bus_if[ROLE].rsp_data.tag);
    assign d_rsp_fire[ROLE] = lsu_bus_if[ROLE].rsp_valid && lsu_bus_if[ROLE].rsp_ready;
    logic d_debt_q;
    always_ff @(posedge clk) begin
        if (reset)
            d_debt_q <= 1'b0;
        else if (d_rsp_fire[ROLE] || (d_req_fire[ROLE] && d_is_mailbox[ROLE] && !d_req_write[ROLE]))
            d_debt_q <= !d_rsp_fire[ROLE];
    end
    assign d_debt[ROLE] = d_debt_q;

    VX_dxa_req_bus_if dxa_if();
    assign dxa_if.req_ready = 1'b1;
    assign dxa_req_valid[ROLE] = dxa_if.req_valid;
    `UNUSED_VAR (dxa_if.req_data)

    // Slot 0's real service write terminates at the same stock SRAM read by
    // the RV64 firmware. Test seed/audit uses its separate direct DMA mode.
    VX_mem_bus_if #(
        .DATA_SIZE(DXA_LMEM_WORD_SIZE), .TAG_WIDTH(DXA_LMEM_OUT_TAG_W),
        .ATTR_WIDTH(DXA_LMEM_ATTR_W), .ADDR_WIDTH(DXA_LMEM_ADDR_W)
    ) dma_if();
    wire audit_allowed = !reset && (!lease_active || failed_audit_q) && !core_busy[ROLE] && !lsu_busy[ROLE] && !kmu_busy[ROLE] && !probe_read_pending_q
                       && (!member_lease[ROLE] || (member_quarantine[ROLE] && member_drained[ROLE] && !raw_valid && !lsu_write));
    wire probe_offer = audit_allowed && lsu_valid[2*ROLE];
    assign dma_if.req_valid = probe_offer || (owner_dma_if[ROLE].req_valid && bank_allow[2*ROLE]);
    assign dma_if.req_data.rw = probe_offer || owner_dma_if[ROLE].req_valid
                              ? (probe_offer ? lsu_write : owner_dma_if[ROLE].req_data.rw) : 1'b0;
    assign dma_if.req_data.addr = (probe_offer ? DXA_LMEM_ADDR_W'(lsu_row) : owner_dma_if[ROLE].req_data.addr);
    assign dma_if.req_data.tag = probe_offer ? DXA_LMEM_OUT_TAG_W'(lsu_tag) : DXA_LMEM_OUT_TAG_W'(owner_dma_if[ROLE].req_data.tag);
    assign dma_if.req_data.byteen = probe_offer ? '1 : owner_dma_if[ROLE].req_data.byteen;
    assign dma_if.req_data.data = probe_offer ? lsu_wdata : owner_dma_if[ROLE].req_data.data;
    // The verified service writes alone do not issue legacy TXBAR.
    assign dma_if.req_data.attr = '0;
    `UNUSED_VAR (owner_dma_if[ROLE].req_data.attr)
    assign owner_dma_if[ROLE].req_ready = !probe_offer && !probe_read_pending_q && bank_allow[2*ROLE] && dma_if.req_ready;
    assign owner_dma_if[ROLE].rsp_valid = !probe_read_pending_q && dma_if.rsp_valid;
    assign owner_dma_if[ROLE].rsp_data.tag = DXA_LMEM_OUT_TAG_W'(dma_if.rsp_data.tag);
    assign owner_dma_if[ROLE].rsp_data.data = dma_if.rsp_data.data;
    assign dma_if.rsp_ready = probe_read_pending_q ? lsu_rsp_ready[2*ROLE] : owner_dma_if[ROLE].rsp_ready;
    assign lsu_ready[2*ROLE] = audit_allowed && dma_if.req_ready;
    assign lsu_rsp_valid[2*ROLE] = probe_read_pending_q && dma_if.rsp_valid;
    assign lsu_rsp_tag[2*ROLE] = 8'(dma_if.rsp_data.tag);
    assign lsu_rsp_mask[2*ROLE] = 4'hf;
    assign lsu_rsp_data[2*ROLE] = dma_if.rsp_data.data;
    always_ff @(posedge clk) begin
        if (reset)
            probe_read_pending_q <= 1'b0;
        else if (probe_offer && lsu_ready[2*ROLE] && !lsu_write)
            probe_read_pending_q <= 1'b1;
        else if (lsu_rsp_valid[2*ROLE] && lsu_rsp_ready[2*ROLE])
            probe_read_pending_q <= 1'b0;
    end

    VX_gbar_bus_if gbar_if();
    assign gbar_if.req_ready = 1'b1;
    assign gbar_if.rsp_valid = 1'b0;
    assign gbar_if.rsp_data = '0;
    assign gbar_req_valid[ROLE] = gbar_if.req_valid;
    `UNUSED_VAR ({gbar_if.req_data, gbar_if.rsp_ready})

    wire [`VX_CFG_NUM_LSU_BLOCKS-1:0] core_lsu_busy;
    assign lsu_busy[ROLE] = |core_lsu_busy;
    VX_core_p60_private #(.INSTANCE_ID(ROLE==0 ? "p64-core0" : "p64-core2")) u_core (
        .clk(clk), .reset(reset), .core_id(CORE_ID_WIDTH'(0)),
        .dcr_bus_if(dcr_if), .dcache_bus_if(d_bus), .icache_bus_if(i_bus),
        .dcache_path_drained(!d_debt_q),
        .dxa_req_bus_if(dxa_if), .dxa_lmem_bus_if(dma_if),
        .p60_wctl_if(core_to_service), .p60_shared_if(service_to_core), .p60_txbar_if(txbar_if[ROLE]),
        .p60_legacy_txbar_valid(legacy_txbar_valid[ROLE]), .p60_legacy_txbar_ready(legacy_txbar_ready[ROLE]),
        .p60_legacy_txbar_addr(legacy_txbar_addr[ROLE]), .p60_legacy_txbar_done(legacy_txbar_done[ROLE]),
        .kmu_bus_if(kmu_out_if[ROLE]), .gbar_bus_if(gbar_if),
        .lsu_busy(core_lsu_busy), .busy(core_busy[ROLE])
    );

    assign bank_valid[2*ROLE] = owner_dma_if[ROLE].req_valid;
    assign bank_ready[2*ROLE] = owner_dma_if[ROLE].req_ready;
    wire core_dma_fire = u_core.mem_unit.lmem_unit.dma_fire;
    assign core_probe_fire[ROLE] = core_dma_fire && probe_offer;
    assign bank_fire[2*ROLE] = core_dma_fire && !probe_offer;
    assign bank_row[2*ROLE] = dma_if.req_data.addr;
    assign bank_strobe[2*ROLE] = owner_dma_if[ROLE].req_data.byteen;
    assign bank_data[2*ROLE] = owner_dma_if[ROLE].req_data.data;
    assign local_req_valid[ROLE] = u_core.lsu_lmem_if[0].req_valid;
    assign local_req_ready[ROLE] = u_core.lsu_lmem_if[0].req_ready;
    assign local_req_write[ROLE] = u_core.lsu_lmem_if[0].req_data.rw;
    assign local_req_mask[ROLE] = u_core.lsu_lmem_if[0].req_data.mask;
    assign local_req_tag[ROLE] = 64'(u_core.lsu_lmem_if[0].req_data.tag);
    assign local_rsp_valid[ROLE] = u_core.lsu_lmem_if[0].rsp_valid;
    assign local_rsp_ready[ROLE] = u_core.lsu_lmem_if[0].rsp_ready;
    assign local_rsp_mask[ROLE] = u_core.lsu_lmem_if[0].rsp_data.mask;
    assign local_rsp_tag[ROLE] = 64'(u_core.lsu_lmem_if[0].rsp_data.tag);
    for (genvar b=0; b<4; ++b) begin : g_lmem_taps
        wire physical_dma_write = u_core.mem_unit.lmem_unit.g_data_store[b].dma_wr_b;
        assign bank_mask[2*ROLE][b] = bank_fire[2*ROLE] && physical_dma_write;
        assign core_probe_mask[ROLE][b] = core_probe_fire[ROLE] && physical_dma_write;
        assign local_req_word[ROLE][b] = 16'(u_core.lsu_lmem_if[0].req_data.addr[b]);
        assign local_req_strb[ROLE][b] = u_core.lsu_lmem_if[0].req_data.byteen[b];
        assign local_rsp_data[ROLE][b] = u_core.lsu_lmem_if[0].rsp_data.data[b];
    end

    assign {txbar_offer[ROLE],txbar_done[ROLE],txbar_slot[ROLE]} =
           {txbar_if[ROLE].valid,txbar_if[ROLE].data.is_done,txbar_if[ROLE].data.addr};
    assign txbar_fire[ROLE] = txbar_offer[ROLE] && txbar_if[ROLE].ready;
    wire stock_is_bar = service_to_core[0].req_data.kind == WSH_BAR;
    assign stock_bar_fire[ROLE] = service_to_core[0].req_valid && service_to_core[0].req_ready && stock_is_bar;
    assign stock_bar_expect[ROLE] = service_to_core[0].req_data.bar.is_event;
    assign stock_bar_arrive[ROLE] = service_to_core[0].req_data.bar.is_arrive;
    assign stock_bar_wait[ROLE] = !stock_bar_expect[ROLE] && !stock_bar_arrive[ROLE];
    assign {stock_bar_rsp_valid[ROLE],stock_bar_rsp_phase[ROLE]} = {service_to_core[0].rsp_valid,service_to_core[0].rsp_phase};
    assign {stock_bar_slot[ROLE],stock_bar_wid[ROLE],stock_bar_size_m1[ROLE],stock_bar_phase[ROLE]} =
           {service_to_core[0].req_data.bar_addr,service_to_core[0].req_data.wid,
            service_to_core[0].req_data.bar.size_m1,service_to_core[0].req_data.bar.phase};
    assign stock_store_valid[ROLE] = u_core.scheduler.warp_shared_unit.bar_unit.store_state_write;
    assign stock_store_slot[ROLE] = u_core.scheduler.warp_shared_unit.bar_unit.store_waddr;
    assign stock_store_event[ROLE] = u_core.scheduler.warp_shared_unit.bar_unit.req_data.is_event;
    assign stock_store_arrive[ROLE] = u_core.scheduler.warp_shared_unit.bar_unit.req_data.is_arrive;
    assign stock_store_direction[ROLE] = u_core.scheduler.warp_shared_unit.bar_unit.req_data.phase;
    assign stock_old_phase[ROLE] = u_core.scheduler.warp_shared_unit.bar_unit.phase_r;
    assign stock_new_phase[ROLE] = u_core.scheduler.warp_shared_unit.bar_unit.phase_n;
    assign stock_old_debt[ROLE] = 16'(u_core.scheduler.warp_shared_unit.bar_unit.events_r);
    assign stock_new_debt[ROLE] = 16'(u_core.scheduler.warp_shared_unit.bar_unit.events_n);
    assign stock_old_waiters[ROLE] = u_core.scheduler.warp_shared_unit.bar_unit.mask_r;
    assign stock_new_waiters[ROLE] = u_core.scheduler.warp_shared_unit.bar_unit.mask_n;
    assign {stock_unlock[ROLE],stock_unlock_mask[ROLE],scheduler_active[ROLE],scheduler_stalled[ROLE]} =
           {u_core.scheduler.bar_unlock_valid,u_core.scheduler.bar_unlock_mask,
            u_core.scheduler.active_warps,u_core.scheduler.stalled_warps};

    wire quiet = member_admitted[ROLE] && saw_core_busy_q && !core_busy[ROLE] && !lsu_busy[ROLE] && scheduler_active[ROLE] == 0
               && !kmu_busy[ROLE] && !i_debt_q && !d_debt_q && !i_req_valid[ROLE] && !i_rsp_valid[ROLE] && !d_req_valid[ROLE] && !d_rsp_valid[ROLE]
               && !local_req_valid[ROLE] && !local_rsp_valid[ROLE] && !probe_read_pending_q && !bank_valid[2*ROLE];
    logic quiet_q, drain_sent_q;
    always_ff @(posedge clk) begin
        if (reset || host_bind_fire) begin
            quiet_q <= 1'b0;
            drain_sent_q <= 1'b0;
        end else begin
            quiet_q <= quiet;
            if (owner_drain_fire[ROLE]) drain_sent_q <= 1'b1;
        end
    end
    assign owner_drain_eligible[ROLE] = quiet && quiet_q && member_acked[ROLE] && !drain_sent_q;
    wire owner_drain_valid = owner_drain_eligible[ROLE] && owner_drain_allow[ROLE];
    assign owner_drain_fire[ROLE] = owner_drain_valid && owner_ready_p[ROLE];

        assign member_lease[ROLE] = u_pair.g_member[ROLE].u_endpoint.lease_active;
        assign member_epoch[ROLE] = u_pair.g_member[ROLE].u_endpoint.lease_epoch;
        assign member_seq[ROLE] = leased_seq_p[ROLE];
        assign member_admitted[ROLE] = admitted_p[ROLE];
        assign member_claimed[ROLE] = claimed_p[ROLE];
        assign member_acked[ROLE] = acked_p[ROLE];
        assign member_drained[ROLE] = drained_p[ROLE];
        assign member_quarantine[ROLE] = quarantined_p[ROLE];
        assign endpoint_fault[ROLE] = endpoint_fault_p[ROLE];
        assign mailbox_fault[ROLE] = mailbox_fault_p[ROLE];
        assign expect_applied[ROLE] = expect_p[ROLE];
        assign arrive_applied[ROLE] = arrive_p[ROLE];
        assign wait_applied[ROLE] = wait_p[ROLE];
        assign txbar_applied[ROLE] = tx_applied_p[ROLE];
        assign member_done_valid[ROLE] = u_pair.member_done_valid[ROLE];
        assign member_done_projected[ROLE] = u_pair.g_member[ROLE].u_endpoint.member_done_projected;
        assign member_done_epoch[ROLE] = u_pair.g_member[ROLE].u_endpoint.member_done_epoch;
        assign member_done_seq[ROLE] = u_pair.g_member[ROLE].u_endpoint.member_done_seq;
        assign member_done_bytes[ROLE] = u_pair.g_member[ROLE].u_endpoint.member_done_bytes;
        assign member_done_kind[ROLE] = u_pair.g_member[ROLE].u_endpoint.member_done_kind;
        assign member_done_status[ROLE] = u_pair.g_member[ROLE].u_endpoint.member_done_status;
        assign mailbox_live[ROLE] = u_pair.g_member[ROLE].u_endpoint.mailbox_lease_active;
        assign mailbox_bind_fire[ROLE] = u_pair.g_member[ROLE].u_endpoint.u_mailbox.bind_fire;
        assign claim_fire[ROLE] = u_pair.g_member[ROLE].u_endpoint.claim_fire;
        assign result_post[ROLE] = u_pair.g_member[ROLE].u_endpoint.mailbox_result_fire;
        assign program_ack_fire[ROLE] = u_pair.g_member[ROLE].u_endpoint.program_ack_fire;
        assign cpu_claim[ROLE] = u_pair.g_member[ROLE].u_endpoint.u_mailbox.cpu_claim;
        assign cpu_ack[ROLE] = u_pair.g_member[ROLE].u_endpoint.u_mailbox.cpu_ack;
        assign mailbox_bus_fire[ROLE] = u_pair.g_member[ROLE].u_endpoint.u_mailbox.bus_fire;
        assign result_seq_seen[ROLE] = u_pair.g_member[ROLE].u_endpoint.u_mailbox.result_seq_seen_q;
        assign result_status_seen[ROLE] = u_pair.g_member[ROLE].u_endpoint.u_mailbox.result_status_seen_q;
        assign mailbox_release[ROLE] = u_pair.g_member[ROLE].u_endpoint.u_mailbox.release_fire;
        assign {rsp_member_seq[ROLE],rsp_member_kind[ROLE],rsp_member_status[ROLE],rsp_member_bytes[ROLE]} =
               {rsp_seq_p[ROLE],rsp_kind_p[ROLE],rsp_status_p[ROLE],rsp_bytes_p[ROLE]};
    end
    assign member_accept = u_pair.member_fire;
    `UNUSED_VAR (settled_p)
    assign native_slot1_active = u_pair.native_dma[1].req_valid || u_pair.native_dma[1].req_ready
                              || u_pair.native_dma[1].rsp_valid || u_pair.native_dma[1].rsp_ready || bank_allow[1] || lsu_rsp_ready[1];
    assign {source_lease_valid,source_lease_tag,source_child_admitted,publish_fire} =
           {u_pair.service_lease_valid,u_pair.service_lease_tag,u_pair.service_child_admitted,u_pair.publish_fire};
    assign {source_event_valid,source_event_ready} = {u_pair.cta_valid,u_pair.cta_ready};
    assign {terminal_valid,terminal_ready} = {u_pair.native_rsp_valid,u_pair.native_rsp_ready};
    assign {role_event_valid,role_event_ready,role_result_valid,role_result_ready,
            role_result_child_admitted,role_result_event_delivered} =
           {u_pair.role_event_valid,u_pair.role_event_ready,u_pair.role_result_valid,u_pair.role_result_ready,
            u_pair.role_result_child_admitted,u_pair.role_result_event_delivered};
    for(genvar k=0;k<2;++k) begin : g_role_trace
        assign role_event_epoch[k] = u_pair.role_event_epoch[k];
        assign role_event_outcome[k] = u_pair.role_event_outcome[k];
        assign role_event_bytes[k] = 14'(u_pair.role_event_bytes[k]);
        assign role_result_epoch[k] = u_pair.role_result_epoch[k];
        assign role_result_kind[k] = u_pair.role_result_kind[k];
        assign role_result_status[k] = u_pair.role_result_status[k];
        assign role_result_bytes[k] = 14'(u_pair.role_result_bytes[k]);
    end
    for(genvar k=0;k<3;++k) begin : g_native_trace
        assign source_event_tag[k] = u_pair.cta_tag[k];
        assign source_event_outcome[k] = u_pair.cta_outcome[k];
        assign source_event_bytes[k] = 14'(u_pair.cta_bytes[k]);
        assign terminal_agg_bytes[k] = 14'(u_pair.native_rsp_agg_bytes[k]);
        assign raw_agg_bytes[k] = 14'(raw_bytes_p[k]);
    end
    assign terminal_tag = u_pair.native_rsp_tag;
    assign terminal_publish_status = u_pair.native_rsp_publish_status;
    assign terminal_publish_committed_bytes = u_pair.native_rsp_publish_committed_bytes;
    assign terminal_fetch_valid = u_pair.native_rsp_fetch_valid;
    assign terminal_fetch_status = u_pair.native_rsp_fetch_status;
    assign terminal_fetch_meta_beats = u_pair.native_rsp_fetch_meta_beats;
    assign terminal_fetch_corrected = u_pair.native_rsp_fetch_corrected;
    assign terminal_child_valid = u_pair.native_rsp_child_valid;
    assign terminal_agg_cta_mask = u_pair.native_rsp_agg_cta_mask;
    assign terminal_agg_notified_mask = u_pair.native_rsp_agg_notified_mask;
    assign terminal_agg_outcome = u_pair.native_rsp_agg_outcome;
    assign terminal_agg_status = u_pair.native_rsp_agg_status;
    assign terminal_agg_codec_status = u_pair.native_rsp_agg_codec_status;
    assign terminal_lease_protocol_fault = u_pair.native_rsp_lease_protocol_fault;
    assign child_fire = u_pair.u_service.dxa_cmd_fire;
    assign child_extent0 = u_pair.u_service.dxa_cmd_extent[0];
    assign engine_terminal_fire = u_pair.u_service.u_cta.terminal_valid && u_pair.u_service.u_cta.terminal_ready;
    assign {engine_tag,engine_mask,engine_status,engine_codec} =
           {u_pair.u_service.u_cta.terminal_tag,u_pair.u_service.u_cta.terminal_cta_mask,
            u_pair.u_service.u_cta.terminal_status,u_pair.u_service.u_cta.terminal_codec_status};
    assign {agg_tag,agg_mask,agg_notified,agg_outcome,agg_status,agg_codec} =
           {u_pair.u_service.agg_tag,u_pair.u_service.agg_cta_mask,u_pair.u_service.agg_notified_mask,
            u_pair.u_service.agg_outcome,u_pair.u_service.agg_status,u_pair.u_service.agg_codec_status};
    for (genvar c=0; c<3; ++c) begin : g_original_counts
        assign agg_bytes[c] = 14'(u_pair.u_service.agg_bytes[c]);
        assign engine_bytes[c] = 14'(u_pair.u_service.u_cta.terminal_bytes[c]);
    end
    assign {child_tag,child_source,child_mask,child_input_bytes,child_expected,child_rank,child_elem,child_codec,child_decompress} =
           {u_pair.u_service.dxa_cmd_tag,u_pair.u_service.dxa_cmd_source_base,u_pair.u_service.dxa_cmd_cta_mask,u_pair.u_service.dxa_cmd_input_bytes,
            14'(u_pair.u_service.dxa_cmd_expected_bytes),u_pair.u_service.dxa_cmd_rank,u_pair.u_service.dxa_cmd_elem_log2,u_pair.u_service.dxa_cmd_codec,
            u_pair.u_service.dxa_cmd_decompress};
    assign {agg_native_valid,agg_native_fire} = {u_pair.u_service.agg_valid,u_pair.u_service.agg_fire};
    assign {commit_valid,commit_ready,commit_slot,commit_error} =
           {u_pair.u_service.u_cta.row_commit_valid,u_pair.u_service.u_cta.row_commit_ready,
            u_pair.u_service.u_cta.row_commit_id,u_pair.u_service.u_cta.row_commit_error};
    assign {src_valid,src_ready,src_addr,src_size} =
           {u_pair.u_service.u_cta.u_hbm.gmem_req_valid,u_pair.u_service.u_cta.u_hbm.gmem_req_ready,
            u_pair.u_service.u_cta.u_hbm.gmem_req_addr,u_pair.u_service.u_cta.u_hbm.gmem_req_size};
    assign {src_rsp_valid,src_rsp_ready,src_error,src_corrected,src_value} =
           {u_pair.u_service.u_cta.u_hbm.gmem_rsp_valid,u_pair.u_service.u_cta.u_hbm.gmem_rsp_ready,
            u_pair.u_service.u_cta.u_hbm.gmem_rsp_error,u_pair.u_service.u_cta.u_hbm.gmem_rsp_corrected,
            u_pair.u_service.u_cta.u_hbm.gmem_rsp_data};
    assign feed_error = u_pair.u_service.u_cta.u_hbm.u_dxa.u_dma.feed_error;
    assign decoder_req_valid = u_pair.u_service.u_cta.u_hbm.u_dxa.de_req_valid;
    assign decoder_req_ready = u_pair.u_service.u_cta.u_hbm.u_dxa.de_req_ready;
    assign decoder_codec = u_pair.u_service.u_cta.u_hbm.u_dxa.de_req_codec;
    assign decoder_input_count = u_pair.u_service.u_cta.u_hbm.u_dxa.de_req_input_bytes;
    assign decoder_output_count = u_pair.u_service.u_cta.u_hbm.u_dxa.de_req_output_bytes;
    assign decoder_in_valid = u_pair.u_service.u_cta.u_hbm.u_dxa.de_in_valid;
    assign decoder_in_ready = u_pair.u_service.u_cta.u_hbm.u_dxa.de_in_ready;
    assign decoder_input = u_pair.u_service.u_cta.u_hbm.u_dxa.de_in_data;
    assign decoder_out_valid = u_pair.u_service.u_cta.u_hbm.u_dxa.de_out_valid;
    assign decoder_out_ready = u_pair.u_service.u_cta.u_hbm.u_dxa.de_out_ready;
    assign decoder_output = u_pair.u_service.u_cta.u_hbm.u_dxa.de_out_data;
    assign decoder_last = u_pair.u_service.u_cta.u_hbm.u_dxa.de_out_last;
    assign decoder_done_valid = u_pair.u_service.u_cta.u_hbm.u_dxa.de_rsp_valid;
    assign decoder_done_ready = u_pair.u_service.u_cta.u_hbm.u_dxa.de_rsp_ready;
    assign decoder_error = u_pair.u_service.u_cta.u_hbm.u_dxa.de_rsp_error;

    VX_hbm3e_guarded_top #(.CLIENTS(3), .CLIENT_TAG_BITS(8), .NATIVE_TAG_BITS(8)) u_guard (
        .clk, .reset, .req_valid(guard_req_valid), .req_ready(guard_req_ready), .req_op(guard_op),
        .req_beat(guard_beat), .req_tag(guard_tag), .req_data(guard_data), .req_strobe(guard_strobe),
        .rsp_valid(guard_rsp_valid), .rsp_ready(guard_rsp_ready), .rsp_op(guard_rsp_op),
        .rsp_tag(guard_rsp_tag), .rsp_data(guard_rsp_data), .rsp_corrected(guard_rsp_corrected), .rsp_error(guard_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode,
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error,
        .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault(guard_fault)
    );
    assign {native_req_valid,native_req_ready,native_req_write,native_req_beat,native_req_tag,native_req_data} =
           {u_guard.native_req_valid,u_guard.native_req_ready,u_guard.native_req_write,u_guard.native_req_beat,
            u_guard.native_req_tag,u_guard.native_req_data};
    assign {native_rsp_valid,native_rsp_ready,native_rsp_write,native_rsp_error,native_rsp_corrected,native_rsp_tag,native_rsp_data} =
           {u_guard.native_rsp_valid,u_guard.native_rsp_ready,u_guard.native_rsp_write,u_guard.native_rsp_error,
            u_guard.native_rsp_corrected,u_guard.native_rsp_tag,u_guard.native_rsp_data};

    wire [2:0][1:0] p_req_op;
    for(genvar k=0;k<3;++k) begin : g_pack_req_op
        assign guard_op[k] = p_req_op[k];
    end
    wire [2:0][24:0] p_req_beat;
    for(genvar k=0;k<3;++k) begin : g_pack_req_beat
        assign guard_beat[k] = p_req_beat[k];
    end
    wire [2:0][7:0] p_req_tag;
    for(genvar k=0;k<3;++k) begin : g_pack_req_tag
        assign guard_tag[k] = p_req_tag[k];
    end
    wire [2:0][511:0] p_req_data;
    for(genvar k=0;k<3;++k) begin : g_pack_req_data
        assign guard_data[k] = p_req_data[k];
    end
    wire [2:0][63:0] p_req_strobe;
    for(genvar k=0;k<3;++k) begin : g_pack_req_strobe
        assign guard_strobe[k] = p_req_strobe[k];
    end
    wire [2:0][1:0] p_rsp_op;
    for(genvar k=0;k<3;++k) begin : g_pack_rsp_op
        assign p_rsp_op[k] = guard_rsp_op[k];
    end
    wire [2:0][7:0] p_rsp_tag;
    for(genvar k=0;k<3;++k) begin : g_pack_rsp_tag
        assign p_rsp_tag[k] = guard_rsp_tag[k];
    end
    wire [2:0][511:0] p_rsp_data;
    for(genvar k=0;k<3;++k) begin : g_pack_rsp_data
        assign p_rsp_data[k] = guard_rsp_data[k];
    end
    wire diag_projector_protocol_fault;
    wire diag_service_lease_protocol_fault;
    wire diag_publish_protocol_fault;
    wire diag_fetch_protocol_fault;
    wire diag_payload_guard_protocol_fault;
    wire diag_receiver_protocol_fault;
    wire diag_dispatch_protocol_fault;
    wire diag_payload_hbm_corrected_pulse;
    assign service_fault = diag_projector_protocol_fault || diag_service_lease_protocol_fault || diag_publish_protocol_fault || diag_fetch_protocol_fault || diag_payload_guard_protocol_fault || diag_receiver_protocol_fault || diag_dispatch_protocol_fault || diag_payload_hbm_corrected_pulse;
    VX_dxa_v2_rv64_guarded_role_pair_service #(
        .BYTE_ADDR_WIDTH(`VX_CFG_MEM_ADDR_WIDTH), .BUS_DATA_BYTES(DCACHE_WORD_SIZE), .BUS_TAG_BITS(D_JOIN_TAG_BITS),
        .MMIO_BASE({2{MAILBOX}}), .BAR_SLOT(SLOTS), .RESIDENT_WID('0),
        .ADDR_WIDTH(32), .DIM_WIDTH(8), .LMEM_ADDR_WIDTH(`VX_CFG_LMEM_LOG_SIZE), .GUARD_TAG_WIDTH(8),
        .LMEM_ENDPOINT_ROWS(`VX_CFG_LMEM_SIZE/32), .DE_HISTORY_BYTES(512)
    ) u_pair (
        .clk(clk),
        .reset(reset),
        .bind_valid(fixture_open && submit_valid),
        .bind_ready(public_bind_ready),
        .bind_epoch(submit_epoch),
        .bind_seq(seq_p),
        .bind_phase(phase_p),
        .bind_pc({2{KERNEL_PC}}),
        .bind_entry({2{KERNEL_PC}}),
        .bind_desc_addr(32'h180),
        .bind_desc_window_base(32'h180),
        .bind_desc_window_end(32'h200),
        .bind_payload_window_base(payload_base),
        .bind_payload_window_end(payload_base + 32'd128),
        .bind_lmem_base(`VX_CFG_LMEM_LOG_SIZE'(352)),
        .bind_lmem_window_base((`VX_CFG_LMEM_LOG_SIZE+1)'(352)),
        .bind_lmem_window_end((`VX_CFG_LMEM_LOG_SIZE+1)'(416)),
        .bind_rank(3'd1),
        .bind_elem_log2(2'd3),
        .bind_source_base(source_base),
        .bind_extent(40'd6),
        .bind_expected_bytes((`VX_CFG_LMEM_LOG_SIZE+1)'(48)),
        .bind_decompress(1'b1),
        .bind_input_bytes(32'd30),
        .kmu_in_if(kmu_in_if),
        .kmu_out_if(kmu_out_if),
        .lsu_bus_if(lsu_bus_if),
        .wctl_if(wctl_if),
        .shared_if(shared_if),
        .txbar_if(txbar_if),
        .owner_dma_if(owner_dma_if),
        .bind_shape('0),
        .bind_origin('0),
        .bind_strides('0),
        .bind_oob_fill('0),
        .bind_swizzle('0),
        .bind_im2col('0),
        .bind_batch('0),
        .bind_step('0),
        .bind_dilation('0),
        .bind_pad('0),
        .bind_codec('0),
        .program_ack_allow(ack_allow_p),
        .txbar_allow(tx_allow_p),
        .owner_drain_valid(owner_valid_p),
        .owner_drain_ready(owner_ready_p),
        .owner_drain_epoch(owner_epoch_p),
        .owner_drain_seq(owner_seq_p),
        .rsp_valid(raw_valid),
        .rsp_ready(raw_ready),
        .rsp_epoch(rsp_epoch),
        .rsp_success(rsp_success),
        .rsp_member_seq(rsp_seq_p),
        .rsp_member_kind(rsp_kind_p),
        .rsp_member_status(rsp_status_p),
        .rsp_member_bytes(rsp_bytes_p),
        .rsp_member_projected(rsp_member_projected),
        .lease_active(lease_active),
        .lease_epoch(lease_epoch),
        .lease_member_seq(leased_seq_p),
        .member_admitted(admitted_p),
        .member_claimed(claimed_p),
        .member_program_acked(acked_p),
        .member_owner_drained(drained_p),
        .member_expect_applied(expect_p),
        .member_arrive_applied(arrive_p),
        .member_wait_applied(wait_p),
        .member_txbar_applied(tx_applied_p),
        .member_quarantined(quarantined_p),
        .member_settled(settled_p),
        .group_quarantined(group_quarantined),
        .group_retire_fire(group_retire_fire),
        .group_protocol_fault(protocol_fault),
        .member_protocol_fault(endpoint_fault_p),
        .mailbox_protocol_fault(mailbox_fault_p),
        .rsp_raw_tag(raw_tag),
        .rsp_raw_publish_status(raw_publish_status),
        .rsp_raw_publish_committed_bytes(raw_publish_committed_bytes),
        .rsp_raw_fetch_valid(raw_fetch_valid),
        .rsp_raw_fetch_status(raw_fetch_status),
        .rsp_raw_fetch_meta_beats(raw_fetch_meta_beats),
        .rsp_raw_fetch_corrected(raw_fetch_corrected),
        .rsp_raw_child_valid(raw_child_valid),
        .rsp_raw_agg_cta_mask(raw_agg_cta_mask),
        .rsp_raw_agg_notified_mask(raw_agg_notified_mask),
        .rsp_raw_agg_outcome(raw_agg_outcome),
        .rsp_raw_agg_status(raw_agg_status),
        .rsp_raw_agg_codec_status(raw_agg_codec_status),
        .rsp_raw_lease_protocol_fault(raw_lease_protocol_fault),
        .rsp_raw_agg_bytes(raw_bytes_p),
        .guard_req_op(p_req_op),
        .guard_req_beat(p_req_beat),
        .guard_req_tag(p_req_tag),
        .guard_req_data(p_req_data),
        .guard_req_strobe(p_req_strobe),
        .guard_rsp_op(p_rsp_op),
        .guard_rsp_tag(p_rsp_tag),
        .guard_rsp_data(p_rsp_data),
        .guard_req_valid(guard_req_valid),
        .guard_req_ready(guard_req_ready),
        .guard_rsp_valid(guard_rsp_valid),
        .guard_rsp_ready(guard_rsp_ready),
        .guard_rsp_corrected(guard_rsp_corrected),
        .guard_rsp_error(guard_rsp_error),
        .projector_protocol_fault(diag_projector_protocol_fault),
        .service_lease_protocol_fault(diag_service_lease_protocol_fault),
        .publish_protocol_fault(diag_publish_protocol_fault),
        .fetch_protocol_fault(diag_fetch_protocol_fault),
        .payload_guard_protocol_fault(diag_payload_guard_protocol_fault),
        .receiver_protocol_fault(diag_receiver_protocol_fault),
        .dispatch_protocol_fault(diag_dispatch_protocol_fault),
        .payload_hbm_corrected_pulse(diag_payload_hbm_corrected_pulse)
    );
endmodule
