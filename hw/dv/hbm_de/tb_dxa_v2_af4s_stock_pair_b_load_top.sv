// SPDX-License-Identifier: Apache-2.0
// Board and PHY boundary for the open AF4S N8/K32 stock B-image fixture.
// P66's two I, four D and two DCR interfaces retain the role-major order.
// AF4S, P41, P32 and stock traces are passive. There is no second guard,
// synthetic command, internal response override or synthetic stock wake.
`include "VX_define.vh"
module tb_dxa_v2_af4s_stock_pair_b_load_top import VX_gpu_pkg::*; import VX_dxa_pkg::*; (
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
    input wire [31:0]  cmd_seq[2],
    input wire  cmd_phase[2],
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
    // Command admission is distinct from the later honest P66 handoff.
    input wire  cmd_valid,
    output wire cmd_ready,
    input wire [31:0] cmd_epoch,
    input wire [31:0] cmd_source_addr,
    input wire [31:0] cmd_source_bytes,
    output wire cmd_fire,
    output wire scratch_lease_active, scratch_release_fire,
    output wire [31:0] scratch_lease_epoch,
    output wire busy, quarantined, service_protocol_fault,
    output wire rsp_group_valid, rsp_prep_valid,
    output wire [2:0] rsp_status,
    output wire [31:0] rsp_prep_epoch,
    output wire [3:0] rsp_prep_error,
    output wire rsp_prep_publish, rsp_prep_read_corrected,
    output wire [7:0] rsp_prep_layout_version,
    output wire [30:0] rsp_prep_b_base, rsp_prep_mx_b_base,
    output wire [31:0] rsp_prep_b_bytes, rsp_prep_mx_b_bytes,

    output wire prep_cmd_valid, prep_cmd_ready, prep_cmd_fire,
    output wire [31:0] prep_cmd_tag, prep_cmd_bytes,
    output wire [15:0] prep_cmd_n, prep_cmd_k,
    output wire [30:0] prep_cmd_source, prep_cmd_b_base, prep_cmd_raw_scale_base, prep_cmd_mx_b_base,
    output wire [31:0] prep_cmd_b_capacity, prep_cmd_raw_scale_capacity, prep_cmd_mx_b_capacity,
    output wire prep_rsp_valid, prep_rsp_ready, prep_rsp_fire,
    output wire [31:0] prep_rsp_epoch,
    output wire [3:0] prep_rsp_error,
    output wire prep_rsp_publish, prep_rsp_read_corrected,
    output wire [7:0] prep_rsp_layout_version,
    output wire [30:0] prep_rsp_b_base, prep_rsp_mx_b_base,
    output wire [31:0] prep_rsp_b_bytes, prep_rsp_mx_b_bytes,

    output wire stage_rsp_valid, stage_rsp_ready,
    output wire [3:0] stage_rsp_error,
    output wire [15:0] stage_rsp_blocks,
    output wire [31:0] stage_rsp_weight_bytes, stage_rsp_scale_bytes,
    output wire [1:0] stage_put_fire, stage_put_cpl_fire, stage_put_cpl_error,
    output wire frame_req_valid, frame_req_ready, frame_rsp_valid, frame_rsp_ready,
    output wire [30:0] frame_req_addr,
    output wire [1:0] frame_req_size,
    output wire [63:0] frame_rsp_data,
    output wire frame_rsp_corrected, frame_rsp_error,
    output wire scale_req_valid, scale_req_ready, scale_rsp_valid, scale_rsp_ready,
    output wire [30:0] scale_req_addr,
    output wire [1:0] scale_req_size,
    output wire [63:0] scale_rsp_data,
    output wire scale_rsp_corrected, scale_rsp_error,
    output wire meta_put_issued, meta_put_ack,

    output wire tile_bind_valid, tile_bind_ready, pair_rsp_fire,
    output wire [31:0] tile_bind_payload_base, tile_bind_payload_end,
    output wire fetch_cmd_valid, fetch_cmd_ready,
    output wire [31:0] fetch_cmd_tag, fetch_cmd_addr, fetch_cmd_lo, fetch_cmd_hi,
    output wire [31:0] fetch_payload_lo, fetch_payload_hi,
    output wire fetch_rsp_valid, fetch_rsp_ready, fetch_rsp_corrected,
    output wire [31:0] fetch_rsp_tag,
    output wire [2:0] fetch_rsp_status,
    output wire [1:0] fetch_rsp_meta_beats,
    output wire [39:0] child_shape, child_extents,
    output wire [44:0] child_origin,
    output wire [159:0] child_strides,
    output wire [1:0] child_swizzle,
    output wire child_im2col,
    output wire [7:0] child_batch,
    output wire [15:0] child_step, child_dilation, child_pad,
    output wire [`VX_CFG_LMEM_LOG_SIZE-1:0] child_lmem_base,
    output wire  publish_fire,
    output wire  source_lease_valid,
    output wire  source_child_admitted,
    output wire [31:0]  source_lease_tag,
    output wire  lease_active,
    output wire  protocol_fault,
    output wire  service_fault,
    output wire  guard_fault,
    output wire [31:0]  lease_epoch,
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
    output wire [7:0]  guard_req_valid,
    output wire [7:0]  guard_req_ready,
    output wire [7:0]  guard_rsp_valid,
    output wire [7:0]  guard_rsp_ready,
    output wire [1:0]  guard_op[8],
    output wire [1:0]  guard_rsp_op[8],
    output wire [24:0]  guard_beat[8],
    output wire [7:0]  guard_tag[8],
    output wire [7:0]  guard_rsp_tag[8],
    output wire [63:0]  guard_strobe[8],
    output wire [511:0]  guard_data[8],
    output wire [511:0]  guard_rsp_data[8],
    output wire [7:0]  guard_rsp_corrected,
    output wire [7:0]  guard_rsp_error,
    output wire [7:0] guard_req_fire, guard_rsp_fire,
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
    output wire [31:0] src_addr,
    output wire [1:0] src_size,
    output wire [63:0] src_value,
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
    input wire dcr_write[2],
    output wire [31:0] dcr_rsp_data[2],
    output wire control_take[2], boot_write, boot_start,
    output wire [VX_DCR_ADDR_WIDTH-1:0] boot_addr,
    output wire [31:0] boot_data[2],
    input wire [4:0] board_attest[2],
    input wire [31:0] drain_epoch[2], drain_seq[2],
    input wire board_d_reply_valid[2], board_d_reply_port[2],
    input wire [DCACHE_TAG_WIDTH-1:0] board_d_reply_tag[2],
    input wire [63:0] board_d_reply_data[2],
    output wire d_ord_fire[2], d_rsp_is_mailbox[2], d_route_conflict[2],
    output wire [1:0] tile_transport_drained, tile_sealed, tile_dpath_empty, tile_ipath_idle, tile_dma_idle,
    output wire tile_faults
);

    localparam integer D_SEL_BITS = $clog2(DCACHE_NUM_REQS);
    localparam logic [63:0] KERNEL_PC = 64'h20000;
    localparam logic [`VX_CFG_MEM_ADDR_WIDTH-1:0] MAILBOX = `VX_CFG_MEM_ADDR_WIDTH'(64'h9000);
    localparam logic [1:0][BAR_ADDR_W-1:0] SLOTS = {BAR_ADDR_W'(5),BAR_ADDR_W'(3)};
    `STATIC_ASSERT(`VX_CFG_XLEN == 64 && ICACHE_NUM_REQS == 1 && DCACHE_NUM_REQS == 2
                   && DCACHE_WORD_SIZE == 16 && DCACHE_TAG_WIDTH == 5 && DXA_LMEM_WORD_SIZE == 32,
                   ("P87 fixture requires pinned P66 stock I/D/LMEM dimensions"))
    VX_dcr_bus_if control_if[2]();
    VX_mem_bus_if #(.DATA_SIZE(ICACHE_WORD_SIZE),.TAG_WIDTH(ICACHE_TAG_WIDTH)) i_bus[2*ICACHE_NUM_REQS]();
    VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE),.TAG_WIDTH(DCACHE_TAG_WIDTH)) ord_bus[2*DCACHE_NUM_REQS]();
    wire [1:0] ordinary_empty_p, ordinary_retired_p, instruction_retired_p, dma_retired_p, control_retired_p;
    wire [1:0] core_admit_p, core_busy_p, kmu_busy_p, owner_fire_p;
    wire [1:0][`VX_CFG_NUM_LSU_BLOCKS-1:0] lsu_busy_p;
    wire [1:0] legacy_req_valid_p, legacy_req_ready_p, legacy_tx_valid_p, legacy_tx_ready_p, legacy_tx_done_p;
    wire [1:0][BAR_ADDR_W-1:0] legacy_addr_p;
    wire [1:0] global_wctl_p, global_req_p, aperture_fault_p, island_fault_p, control_fault_p, drain_fault_p;
    wire tile_fault_p;
    assign tile_faults = tile_fault_p || (|aperture_fault_p) || (|island_fault_p) || (|control_fault_p)
                       || (|drain_fault_p) || (|global_wctl_p) || (|legacy_req_ready_p);
    wire [1:0] owner_valid_p, owner_ready_p, ack_allow_p, tx_allow_p;
    wire [1:0][31:0] seq_p, owner_epoch_p, owner_seq_p;
    wire [1:0] phase_p;
    wire [1:0] admitted_p, claimed_p, acked_p, drained_p, expect_p, arrive_p, wait_p;
    wire [1:0] tx_applied_p, quarantined_p, settled_p, endpoint_fault_p, mailbox_fault_p;
    wire [1:0][31:0] leased_seq_p, rsp_seq_p, rsp_bytes_p;
    wire [1:0][2:0] rsp_kind_p;
    wire [1:0][7:0] rsp_status_p;
    wire [2:0][`VX_CFG_LMEM_LOG_SIZE:0] raw_bytes_p;
    // A logical host ACK and a physical slot release are not equivalent.
    assign cmd_fire = u_dut.cmd_fire;
    assign host_bind_fire = tile_bind_valid && tile_bind_ready;
    assign tile_bind_valid = u_dut.tile_bind_valid;
    assign tile_bind_ready = u_dut.tile_bind_ready;
    assign pair_rsp_fire = u_dut.tile_rsp_fire;
    assign tile_bind_payload_base = u_dut.u_tile.bind_payload_window_base;
    assign tile_bind_payload_end = u_dut.u_tile.bind_payload_window_end;
    assign boot_write = u_dut.u_tile.kmu_dcr_write;
    assign boot_start = u_dut.u_tile.kmu_start;
    assign boot_addr = u_dut.u_tile.kmu_dcr_addr;
    assign bank_valid[1] = native_slot1_active;
    assign bank_ready[1] = 1'b0;
    assign bank_fire[1] = 1'b0;
    assign {bank_row[1],bank_strobe[1],bank_data[1],bank_mask[1]} = '0;
    for(genvar ROLE=0;ROLE<2;++ROLE) begin : g_board
        assign ack_allow_p[ROLE] = program_ack_allow[ROLE];
        assign tx_allow_p[ROLE] = txbar_allow[ROLE];
        assign seq_p[ROLE] = cmd_seq[ROLE];
        assign phase_p[ROLE] = cmd_phase[ROLE];
        assign owner_valid_p[ROLE] = owner_drain_allow[ROLE];
        assign owner_epoch_p[ROLE] = drain_epoch[ROLE];
        assign owner_seq_p[ROLE] = drain_seq[ROLE];
        assign ordinary_empty_p[ROLE] = board_attest[ROLE][4];
        assign ordinary_retired_p[ROLE] = board_attest[ROLE][0];
        assign instruction_retired_p[ROLE] = board_attest[ROLE][1];
        assign dma_retired_p[ROLE] = board_attest[ROLE][2];
        assign control_retired_p[ROLE] = board_attest[ROLE][3];
        assign control_if[ROLE].req_valid = dcr_valid[ROLE] && !reset;
        assign control_if[ROLE].req_data = '{rw:dcr_write[ROLE], addr:dcr_addr[ROLE], data:dcr_data[ROLE]};
        assign dcr_rsp_valid[ROLE] = control_if[ROLE].rsp_valid;
        assign dcr_rsp_data[ROLE] = 32'(control_if[ROLE].rsp_data);
        assign control_take[ROLE] = u_dut.u_tile.g_lane[ROLE].control_take;
        assign boot_data[ROLE] = u_dut.u_tile.g_lane[ROLE].kmu_dcr_data;
        assign core_launch_fire[ROLE] = core_admit_p[ROLE];
        assign kmu_busy[ROLE] = kmu_busy_p[ROLE];
        assign core_busy[ROLE] = core_busy_p[ROLE];
        assign lsu_busy[ROLE] = |lsu_busy_p[ROLE];
        assign owner_drain_eligible[ROLE] = owner_ready_p[ROLE];
        assign owner_drain_fire[ROLE] = owner_fire_p[ROLE];
        assign legacy_txbar_valid[ROLE] = legacy_tx_valid_p[ROLE];
        assign legacy_txbar_ready[ROLE] = legacy_tx_ready_p[ROLE];
        assign legacy_txbar_done[ROLE] = legacy_tx_done_p[ROLE];
        assign legacy_txbar_addr[ROLE] = legacy_addr_p[ROLE];
        assign dxa_req_valid[ROLE] = legacy_req_valid_p[ROLE];
        assign gbar_req_valid[ROLE] = global_req_p[ROLE];

        kmu_req_t kmu_packet;
        assign kmu_packet = kmu_req_t'(u_dut.u_tile.kmu_source_if[ROLE].data);
        `UNUSED_VAR (kmu_packet)
        assign kmu_valid[ROLE] = u_dut.u_tile.kmu_source_if[ROLE].valid;
        assign kmu_eop[ROLE] = u_dut.u_tile.kmu_source_if[ROLE].eop;
        assign kmu_pc[ROLE] = 64'(to_fullPC(kmu_packet.PC));
        assign kmu_entry[ROLE] = 64'(to_fullPC(kmu_packet.entry));
        assign kmu_param[ROLE] = 64'(kmu_packet.param);
        assign kmu_lmem_size[ROLE] = 32'(kmu_packet.aligned_lmem_size);
        assign kmu_context[ROLE] = kmu_packet.ctx_id;
        assign kmu_single[ROLE] = u_dut.u_tile.kmu_source_if[ROLE].kind == KMU_KIND_COMPUTE
            && kmu_packet.kind == KMU_KIND_COMPUTE && kmu_packet.args.compute.grid_dim == {3{32'd1}}
            && kmu_packet.args.compute.block_idx == '0 && kmu_packet.args.compute.block_dim == {3{(CTA_TID_WIDTH+1)'(1)}}
            && kmu_packet.args.compute.block_size == (CTA_TID_WIDTH+1)'(1)
            && kmu_packet.args.compute.cluster_size == (NW_WIDTH+1)'(1)
            && kmu_packet.args.compute.is_first_of_cluster;

        assign i_req_valid[ROLE] = i_bus[ROLE].req_valid;
        assign i_req_write[ROLE] = i_bus[ROLE].req_data.rw;
        assign i_req_addr[ROLE] = 64'(i_bus[ROLE].req_data.addr) << 2;
        assign i_req_tag[ROLE] = 64'(i_bus[ROLE].req_data.tag);
        assign i_req_strb[ROLE] = i_bus[ROLE].req_data.byteen;
        assign i_req_attr[ROLE] = 32'(i_bus[ROLE].req_data.attr);
        `UNUSED_VAR (i_bus[ROLE].req_data.data)
        assign i_bus[ROLE].req_ready = i_req_ready[ROLE];
        assign i_bus[ROLE].rsp_valid = i_rsp_valid[ROLE];
        assign i_bus[ROLE].rsp_data.tag = i_rsp_tag[ROLE];
        assign i_bus[ROLE].rsp_data.data = i_rsp_data[ROLE];
        assign i_rsp_ready[ROLE] = i_bus[ROLE].rsp_ready;
        assign i_req_fire[ROLE] = i_req_valid[ROLE] && i_req_ready[ROLE];
        assign i_rsp_fire[ROLE] = i_rsp_valid[ROLE] && i_rsp_ready[ROLE];
        logic i_debt_q;
        always_ff @(posedge clk) begin
            if (reset) i_debt_q <= 1'b0;
            else if (i_req_fire[ROLE] != i_rsp_fire[ROLE]) i_debt_q <= i_req_fire[ROLE];
        end
        assign i_debt[ROLE] = i_debt_q;

        wire [DCACHE_NUM_REQS-1:0] ordinary_offer, ordinary_take, ordinary_reply_ready, ordinary_write;
        wire [DCACHE_NUM_REQS-1:0][63:0] ordinary_addr, ordinary_tag;
        wire [DCACHE_NUM_REQS-1:0][31:0] ordinary_strobe, ordinary_attr;
        wire [DCACHE_NUM_REQS-1:0][255:0] ordinary_data;
        assign d_ports[ROLE] = 8'(DCACHE_NUM_REQS);
        assign d_word_bytes[ROLE] = 8'(DCACHE_WORD_SIZE);
        assign d_select_bits[ROLE] = 8'(D_SEL_BITS);
        for(genvar p=0;p<DCACHE_NUM_REQS;++p) begin : g_port
            localparam integer P = ROLE*DCACHE_NUM_REQS+p;
            // Passive stock input taps never drive the island or its aperture.
            assign d_core_req_valid[ROLE][p] = u_dut.u_tile.g_lane[ROLE].u_island.core_dcache_if[p].req_valid;
            assign d_core_req_fire[ROLE][p] = d_core_req_valid[ROLE][p] && u_dut.u_tile.g_lane[ROLE].u_island.core_dcache_if[p].req_ready;
            assign d_core_req_tag[ROLE][p] = 64'(u_dut.u_tile.g_lane[ROLE].u_island.core_dcache_if[p].req_data.tag);
            assign d_core_rsp_fire[ROLE][p] = u_dut.u_tile.g_lane[ROLE].u_island.core_dcache_if[p].rsp_valid
                                         && u_dut.u_tile.g_lane[ROLE].u_island.core_dcache_if[p].rsp_ready;
            assign d_core_rsp_tag[ROLE][p] = 64'(u_dut.u_tile.g_lane[ROLE].u_island.core_dcache_if[p].rsp_data.tag);
            assign ord_bus[P].req_ready = ord_bus[P].req_data.rw ? sink_ready[ROLE] : !board_d_reply_valid[ROLE];
            assign ord_bus[P].rsp_valid = board_d_reply_valid[ROLE] && board_d_reply_port[ROLE] == 1'(p);
            assign ord_bus[P].rsp_data.tag = board_d_reply_tag[ROLE];
            assign ord_bus[P].rsp_data.data = (DCACHE_WORD_SIZE*8)'(board_d_reply_data[ROLE]);
            assign ordinary_offer[p] = ord_bus[P].req_valid;
            assign ordinary_take[p] = ordinary_offer[p] && ord_bus[P].req_ready;
            assign ordinary_reply_ready[p] = ord_bus[P].rsp_ready;
            assign ordinary_write[p] = ord_bus[P].req_data.rw;
            assign ordinary_addr[p] = 64'(ord_bus[P].req_data.addr) << $clog2(DCACHE_WORD_SIZE);
            assign ordinary_tag[p] = 64'(ord_bus[P].req_data.tag);
            assign ordinary_strobe[p] = 32'(ord_bus[P].req_data.byteen);
            assign ordinary_attr[p] = 32'(ord_bus[P].req_data.attr);
            assign ordinary_data[p] = 256'(ord_bus[P].req_data.data);
        end
        // Scalar passive trace only: these single-thread firmware programs
        // have at most one live D port per island at any observed edge.
        wire ordinary_port = ordinary_offer[1];
        assign d_is_mailbox[ROLE] = u_dut.u_tile.mailbox_if[ROLE].req_valid;
        assign d_req_valid[ROLE] = d_is_mailbox[ROLE] || (|ordinary_offer);
        assign d_req_ready[ROLE] = d_is_mailbox[ROLE] ? u_dut.u_tile.mailbox_if[ROLE].req_ready : (|ordinary_take);
        assign d_req_write[ROLE] = d_is_mailbox[ROLE] ? u_dut.u_tile.mailbox_if[ROLE].req_data.rw : ordinary_write[ordinary_port];
        assign d_req_addr[ROLE] = d_is_mailbox[ROLE]
            ? (64'(u_dut.u_tile.mailbox_if[ROLE].req_data.addr) << $clog2(DCACHE_WORD_SIZE)) : ordinary_addr[ordinary_port];
        assign d_req_tag[ROLE] = d_is_mailbox[ROLE] ? 64'(u_dut.u_tile.mailbox_if[ROLE].req_data.tag) : ordinary_tag[ordinary_port];
        assign d_req_strb[ROLE] = d_is_mailbox[ROLE] ? 32'(u_dut.u_tile.mailbox_if[ROLE].req_data.byteen) : ordinary_strobe[ordinary_port];
        assign d_req_attr[ROLE] = d_is_mailbox[ROLE] ? 32'(u_dut.u_tile.mailbox_if[ROLE].req_data.attr) : ordinary_attr[ordinary_port];
        assign d_req_data[ROLE] = d_is_mailbox[ROLE] ? 256'(u_dut.u_tile.mailbox_if[ROLE].req_data.data) : ordinary_data[ordinary_port];
        assign d_req_fire[ROLE] = d_req_valid[ROLE] && d_req_ready[ROLE];
        assign d_ord_fire[ROLE] = |ordinary_take;
        assign sink_fire[ROLE] = |(ordinary_take & ordinary_write);
        assign mailbox_receptive[ROLE] = u_dut.u_tile.mailbox_if[ROLE].req_ready;
        assign d_rsp_is_mailbox[ROLE] = u_dut.u_tile.mailbox_if[ROLE].rsp_valid;
        assign d_rsp_valid[ROLE] = d_rsp_is_mailbox[ROLE] || board_d_reply_valid[ROLE];
        assign d_rsp_ready[ROLE] = d_rsp_is_mailbox[ROLE]
            ? u_dut.u_tile.mailbox_if[ROLE].rsp_ready : ordinary_reply_ready[board_d_reply_port[ROLE]];
        assign d_rsp_tag[ROLE] = d_rsp_is_mailbox[ROLE] ? 64'(u_dut.u_tile.mailbox_if[ROLE].rsp_data.tag) : 64'(board_d_reply_tag[ROLE]);
        assign d_rsp_data[ROLE] = d_rsp_is_mailbox[ROLE] ? 256'(u_dut.u_tile.mailbox_if[ROLE].rsp_data.data) : 256'(board_d_reply_data[ROLE]);
        assign d_rsp_fire[ROLE] = d_rsp_valid[ROLE] && d_rsp_ready[ROLE];
        assign d_route_conflict[ROLE] = (&ordinary_offer) || (d_is_mailbox[ROLE] && (|ordinary_offer))
                                    || (d_rsp_is_mailbox[ROLE] && board_d_reply_valid[ROLE]);
        logic d_debt_q;
        always_ff @(posedge clk) begin
            if (reset) d_debt_q <= 1'b0;
            else if (d_rsp_fire[ROLE] || (d_req_fire[ROLE] && !d_req_write[ROLE])) d_debt_q <= !d_rsp_fire[ROLE];
        end
        assign d_debt[ROLE] = d_debt_q;

    assign bank_valid[2*ROLE] = u_dut.u_tile.owner_dma_if[ROLE].req_valid;
    assign bank_ready[2*ROLE] = u_dut.u_tile.owner_dma_if[ROLE].req_ready;
    assign bank_fire[2*ROLE] = u_dut.u_tile.g_lane[ROLE].u_island.u_core.mem_unit.lmem_unit.dma_fire;
    assign bank_row[2*ROLE] = u_dut.u_tile.owner_dma_if[ROLE].req_data.addr;
    assign bank_strobe[2*ROLE] = u_dut.u_tile.owner_dma_if[ROLE].req_data.byteen;
    assign bank_data[2*ROLE] = u_dut.u_tile.owner_dma_if[ROLE].req_data.data;
    assign local_req_valid[ROLE] = u_dut.u_tile.g_lane[ROLE].u_island.u_core.lsu_lmem_if[0].req_valid;
    assign local_req_ready[ROLE] = u_dut.u_tile.g_lane[ROLE].u_island.u_core.lsu_lmem_if[0].req_ready;
    assign local_req_write[ROLE] = u_dut.u_tile.g_lane[ROLE].u_island.u_core.lsu_lmem_if[0].req_data.rw;
    assign local_req_mask[ROLE] = u_dut.u_tile.g_lane[ROLE].u_island.u_core.lsu_lmem_if[0].req_data.mask;
    assign local_req_tag[ROLE] = 64'(u_dut.u_tile.g_lane[ROLE].u_island.u_core.lsu_lmem_if[0].req_data.tag);
    assign local_rsp_valid[ROLE] = u_dut.u_tile.g_lane[ROLE].u_island.u_core.lsu_lmem_if[0].rsp_valid;
    assign local_rsp_ready[ROLE] = u_dut.u_tile.g_lane[ROLE].u_island.u_core.lsu_lmem_if[0].rsp_ready;
    assign local_rsp_mask[ROLE] = u_dut.u_tile.g_lane[ROLE].u_island.u_core.lsu_lmem_if[0].rsp_data.mask;
    assign local_rsp_tag[ROLE] = 64'(u_dut.u_tile.g_lane[ROLE].u_island.u_core.lsu_lmem_if[0].rsp_data.tag);
    for (genvar b=0; b<4; ++b) begin : g_lmem_taps
        wire physical_dma_write = u_dut.u_tile.g_lane[ROLE].u_island.u_core.mem_unit.lmem_unit.g_data_store[b].dma_wr_b;
        assign bank_mask[2*ROLE][b] = bank_fire[2*ROLE] && physical_dma_write;
        assign local_req_word[ROLE][b] = 16'(u_dut.u_tile.g_lane[ROLE].u_island.u_core.lsu_lmem_if[0].req_data.addr[b]);
        assign local_req_strb[ROLE][b] = u_dut.u_tile.g_lane[ROLE].u_island.u_core.lsu_lmem_if[0].req_data.byteen[b];
        assign local_rsp_data[ROLE][b] = u_dut.u_tile.g_lane[ROLE].u_island.u_core.lsu_lmem_if[0].rsp_data.data[b];
    end

    assign {txbar_offer[ROLE],txbar_done[ROLE],txbar_slot[ROLE]} =
           {u_dut.u_tile.txbar_if[ROLE].valid,u_dut.u_tile.txbar_if[ROLE].data.is_done,u_dut.u_tile.txbar_if[ROLE].data.addr};
    assign txbar_fire[ROLE] = txbar_offer[ROLE] && u_dut.u_tile.txbar_if[ROLE].ready;
    wire stock_is_bar = u_dut.u_tile.shared_if[ROLE].req_data.kind == WSH_BAR;
    assign stock_bar_fire[ROLE] = u_dut.u_tile.shared_if[ROLE].req_valid && u_dut.u_tile.shared_if[ROLE].req_ready && stock_is_bar;
    assign stock_bar_expect[ROLE] = u_dut.u_tile.shared_if[ROLE].req_data.bar.is_event;
    assign stock_bar_arrive[ROLE] = u_dut.u_tile.shared_if[ROLE].req_data.bar.is_arrive;
    assign stock_bar_wait[ROLE] = !stock_bar_expect[ROLE] && !stock_bar_arrive[ROLE];
    assign {stock_bar_rsp_valid[ROLE],stock_bar_rsp_phase[ROLE]} = {u_dut.u_tile.shared_if[ROLE].rsp_valid,u_dut.u_tile.shared_if[ROLE].rsp_phase};
    assign {stock_bar_slot[ROLE],stock_bar_wid[ROLE],stock_bar_size_m1[ROLE],stock_bar_phase[ROLE]} =
           {u_dut.u_tile.shared_if[ROLE].req_data.bar_addr,u_dut.u_tile.shared_if[ROLE].req_data.wid,
            u_dut.u_tile.shared_if[ROLE].req_data.bar.size_m1,u_dut.u_tile.shared_if[ROLE].req_data.bar.phase};
    assign stock_store_valid[ROLE] = u_dut.u_tile.g_lane[ROLE].u_island.u_core.scheduler.warp_shared_unit.bar_unit.store_state_write;
    assign stock_store_slot[ROLE] = u_dut.u_tile.g_lane[ROLE].u_island.u_core.scheduler.warp_shared_unit.bar_unit.store_waddr;
    assign stock_store_event[ROLE] = u_dut.u_tile.g_lane[ROLE].u_island.u_core.scheduler.warp_shared_unit.bar_unit.req_data.is_event;
    assign stock_store_arrive[ROLE] = u_dut.u_tile.g_lane[ROLE].u_island.u_core.scheduler.warp_shared_unit.bar_unit.req_data.is_arrive;
    assign stock_store_direction[ROLE] = u_dut.u_tile.g_lane[ROLE].u_island.u_core.scheduler.warp_shared_unit.bar_unit.req_data.phase;
    assign stock_old_phase[ROLE] = u_dut.u_tile.g_lane[ROLE].u_island.u_core.scheduler.warp_shared_unit.bar_unit.phase_r;
    assign stock_new_phase[ROLE] = u_dut.u_tile.g_lane[ROLE].u_island.u_core.scheduler.warp_shared_unit.bar_unit.phase_n;
    assign stock_old_debt[ROLE] = 16'(u_dut.u_tile.g_lane[ROLE].u_island.u_core.scheduler.warp_shared_unit.bar_unit.events_r);
    assign stock_new_debt[ROLE] = 16'(u_dut.u_tile.g_lane[ROLE].u_island.u_core.scheduler.warp_shared_unit.bar_unit.events_n);
    assign stock_old_waiters[ROLE] = u_dut.u_tile.g_lane[ROLE].u_island.u_core.scheduler.warp_shared_unit.bar_unit.mask_r;
    assign stock_new_waiters[ROLE] = u_dut.u_tile.g_lane[ROLE].u_island.u_core.scheduler.warp_shared_unit.bar_unit.mask_n;
    assign {stock_unlock[ROLE],stock_unlock_mask[ROLE],scheduler_active[ROLE],scheduler_stalled[ROLE]} =
           {u_dut.u_tile.g_lane[ROLE].u_island.u_core.scheduler.bar_unlock_valid,u_dut.u_tile.g_lane[ROLE].u_island.u_core.scheduler.bar_unlock_mask,
            u_dut.u_tile.g_lane[ROLE].u_island.u_core.scheduler.active_warps,u_dut.u_tile.g_lane[ROLE].u_island.u_core.scheduler.stalled_warps};

        assign member_lease[ROLE] = u_dut.u_tile.u_pair.g_member[ROLE].u_endpoint.lease_active;
        assign member_epoch[ROLE] = u_dut.u_tile.u_pair.g_member[ROLE].u_endpoint.lease_epoch;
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
        assign member_done_valid[ROLE] = u_dut.u_tile.u_pair.member_done_valid[ROLE];
        assign member_done_projected[ROLE] = u_dut.u_tile.u_pair.g_member[ROLE].u_endpoint.member_done_projected;
        assign member_done_epoch[ROLE] = u_dut.u_tile.u_pair.g_member[ROLE].u_endpoint.member_done_epoch;
        assign member_done_seq[ROLE] = u_dut.u_tile.u_pair.g_member[ROLE].u_endpoint.member_done_seq;
        assign member_done_bytes[ROLE] = u_dut.u_tile.u_pair.g_member[ROLE].u_endpoint.member_done_bytes;
        assign member_done_kind[ROLE] = u_dut.u_tile.u_pair.g_member[ROLE].u_endpoint.member_done_kind;
        assign member_done_status[ROLE] = u_dut.u_tile.u_pair.g_member[ROLE].u_endpoint.member_done_status;
        assign mailbox_live[ROLE] = u_dut.u_tile.u_pair.g_member[ROLE].u_endpoint.mailbox_lease_active;
        assign mailbox_bind_fire[ROLE] = u_dut.u_tile.u_pair.g_member[ROLE].u_endpoint.u_mailbox.bind_fire;
        assign claim_fire[ROLE] = u_dut.u_tile.u_pair.g_member[ROLE].u_endpoint.claim_fire;
        assign result_post[ROLE] = u_dut.u_tile.u_pair.g_member[ROLE].u_endpoint.mailbox_result_fire;
        assign program_ack_fire[ROLE] = u_dut.u_tile.u_pair.g_member[ROLE].u_endpoint.program_ack_fire;
        assign cpu_claim[ROLE] = u_dut.u_tile.u_pair.g_member[ROLE].u_endpoint.u_mailbox.cpu_claim;
        assign cpu_ack[ROLE] = u_dut.u_tile.u_pair.g_member[ROLE].u_endpoint.u_mailbox.cpu_ack;
        assign mailbox_bus_fire[ROLE] = u_dut.u_tile.u_pair.g_member[ROLE].u_endpoint.u_mailbox.bus_fire;
        assign result_seq_seen[ROLE] = u_dut.u_tile.u_pair.g_member[ROLE].u_endpoint.u_mailbox.result_seq_seen_q;
        assign result_status_seen[ROLE] = u_dut.u_tile.u_pair.g_member[ROLE].u_endpoint.u_mailbox.result_status_seen_q;
        assign mailbox_release[ROLE] = u_dut.u_tile.u_pair.g_member[ROLE].u_endpoint.u_mailbox.release_fire;
        assign {rsp_member_seq[ROLE],rsp_member_kind[ROLE],rsp_member_status[ROLE],rsp_member_bytes[ROLE]} =
               {rsp_seq_p[ROLE],rsp_kind_p[ROLE],rsp_status_p[ROLE],rsp_bytes_p[ROLE]};
    end
    assign member_accept = u_dut.u_tile.u_pair.member_fire;
    `UNUSED_VAR (settled_p)
    assign native_slot1_active = u_dut.u_tile.u_pair.native_dma[1].req_valid || u_dut.u_tile.u_pair.native_dma[1].req_ready
                              || u_dut.u_tile.u_pair.native_dma[1].rsp_valid || u_dut.u_tile.u_pair.native_dma[1].rsp_ready;
    assign {source_lease_valid,source_lease_tag,source_child_admitted,publish_fire} =
           {u_dut.u_tile.u_pair.service_lease_valid,u_dut.u_tile.u_pair.service_lease_tag,u_dut.u_tile.u_pair.service_child_admitted,u_dut.u_tile.u_pair.publish_fire};
    assign {source_event_valid,source_event_ready} = {u_dut.u_tile.u_pair.cta_valid,u_dut.u_tile.u_pair.cta_ready};
    assign {terminal_valid,terminal_ready} = {u_dut.u_tile.u_pair.native_rsp_valid,u_dut.u_tile.u_pair.native_rsp_ready};
    assign {role_event_valid,role_event_ready,role_result_valid,role_result_ready,
            role_result_child_admitted,role_result_event_delivered} =
           {u_dut.u_tile.u_pair.role_event_valid,u_dut.u_tile.u_pair.role_event_ready,u_dut.u_tile.u_pair.role_result_valid,u_dut.u_tile.u_pair.role_result_ready,
            u_dut.u_tile.u_pair.role_result_child_admitted,u_dut.u_tile.u_pair.role_result_event_delivered};
    for(genvar k=0;k<2;++k) begin : g_role_trace
        assign role_event_epoch[k] = u_dut.u_tile.u_pair.role_event_epoch[k];
        assign role_event_outcome[k] = u_dut.u_tile.u_pair.role_event_outcome[k];
        assign role_event_bytes[k] = 14'(u_dut.u_tile.u_pair.role_event_bytes[k]);
        assign role_result_epoch[k] = u_dut.u_tile.u_pair.role_result_epoch[k];
        assign role_result_kind[k] = u_dut.u_tile.u_pair.role_result_kind[k];
        assign role_result_status[k] = u_dut.u_tile.u_pair.role_result_status[k];
        assign role_result_bytes[k] = 14'(u_dut.u_tile.u_pair.role_result_bytes[k]);
    end
    for(genvar k=0;k<3;++k) begin : g_native_trace
        assign source_event_tag[k] = u_dut.u_tile.u_pair.cta_tag[k];
        assign source_event_outcome[k] = u_dut.u_tile.u_pair.cta_outcome[k];
        assign source_event_bytes[k] = 14'(u_dut.u_tile.u_pair.cta_bytes[k]);
        assign terminal_agg_bytes[k] = 14'(u_dut.u_tile.u_pair.native_rsp_agg_bytes[k]);
        assign raw_agg_bytes[k] = 14'(raw_bytes_p[k]);
    end
    assign terminal_tag = u_dut.u_tile.u_pair.native_rsp_tag;
    assign terminal_publish_status = u_dut.u_tile.u_pair.native_rsp_publish_status;
    assign terminal_publish_committed_bytes = u_dut.u_tile.u_pair.native_rsp_publish_committed_bytes;
    assign terminal_fetch_valid = u_dut.u_tile.u_pair.native_rsp_fetch_valid;
    assign terminal_fetch_status = u_dut.u_tile.u_pair.native_rsp_fetch_status;
    assign terminal_fetch_meta_beats = u_dut.u_tile.u_pair.native_rsp_fetch_meta_beats;
    assign terminal_fetch_corrected = u_dut.u_tile.u_pair.native_rsp_fetch_corrected;
    assign terminal_child_valid = u_dut.u_tile.u_pair.native_rsp_child_valid;
    assign terminal_agg_cta_mask = u_dut.u_tile.u_pair.native_rsp_agg_cta_mask;
    assign terminal_agg_notified_mask = u_dut.u_tile.u_pair.native_rsp_agg_notified_mask;
    assign terminal_agg_outcome = u_dut.u_tile.u_pair.native_rsp_agg_outcome;
    assign terminal_agg_status = u_dut.u_tile.u_pair.native_rsp_agg_status;
    assign terminal_agg_codec_status = u_dut.u_tile.u_pair.native_rsp_agg_codec_status;
    assign terminal_lease_protocol_fault = u_dut.u_tile.u_pair.native_rsp_lease_protocol_fault;
    assign child_fire = u_dut.u_tile.u_pair.u_service.dxa_cmd_fire;
    assign child_extent0 = u_dut.u_tile.u_pair.u_service.dxa_cmd_extent[0];
    assign engine_terminal_fire = u_dut.u_tile.u_pair.u_service.u_cta.terminal_valid && u_dut.u_tile.u_pair.u_service.u_cta.terminal_ready;
    assign {engine_tag,engine_mask,engine_status,engine_codec} =
           {u_dut.u_tile.u_pair.u_service.u_cta.terminal_tag,u_dut.u_tile.u_pair.u_service.u_cta.terminal_cta_mask,
            u_dut.u_tile.u_pair.u_service.u_cta.terminal_status,u_dut.u_tile.u_pair.u_service.u_cta.terminal_codec_status};
    assign {agg_tag,agg_mask,agg_notified,agg_outcome,agg_status,agg_codec} =
           {u_dut.u_tile.u_pair.u_service.agg_tag,u_dut.u_tile.u_pair.u_service.agg_cta_mask,u_dut.u_tile.u_pair.u_service.agg_notified_mask,
            u_dut.u_tile.u_pair.u_service.agg_outcome,u_dut.u_tile.u_pair.u_service.agg_status,u_dut.u_tile.u_pair.u_service.agg_codec_status};
    for (genvar c=0; c<3; ++c) begin : g_original_counts
        assign agg_bytes[c] = 14'(u_dut.u_tile.u_pair.u_service.agg_bytes[c]);
        assign engine_bytes[c] = 14'(u_dut.u_tile.u_pair.u_service.u_cta.terminal_bytes[c]);
    end
    assign {child_tag,child_source,child_mask,child_input_bytes,child_expected,child_rank,child_elem,child_codec,child_decompress} =
           {u_dut.u_tile.u_pair.u_service.dxa_cmd_tag,u_dut.u_tile.u_pair.u_service.dxa_cmd_source_base,u_dut.u_tile.u_pair.u_service.dxa_cmd_cta_mask,u_dut.u_tile.u_pair.u_service.dxa_cmd_input_bytes,
            14'(u_dut.u_tile.u_pair.u_service.dxa_cmd_expected_bytes),u_dut.u_tile.u_pair.u_service.dxa_cmd_rank,u_dut.u_tile.u_pair.u_service.dxa_cmd_elem_log2,u_dut.u_tile.u_pair.u_service.dxa_cmd_codec,
            u_dut.u_tile.u_pair.u_service.dxa_cmd_decompress};
    assign {agg_native_valid,agg_native_fire} = {u_dut.u_tile.u_pair.u_service.agg_valid,u_dut.u_tile.u_pair.u_service.agg_fire};
    assign {commit_valid,commit_ready,commit_slot,commit_error} =
           {u_dut.u_tile.u_pair.u_service.u_cta.row_commit_valid,u_dut.u_tile.u_pair.u_service.u_cta.row_commit_ready,
            u_dut.u_tile.u_pair.u_service.u_cta.row_commit_id,u_dut.u_tile.u_pair.u_service.u_cta.row_commit_error};
    assign {src_valid,src_ready,src_addr,src_size} =
           {u_dut.u_tile.u_pair.u_service.u_cta.u_hbm.gmem_req_valid,u_dut.u_tile.u_pair.u_service.u_cta.u_hbm.gmem_req_ready,
            u_dut.u_tile.u_pair.u_service.u_cta.u_hbm.gmem_req_addr,u_dut.u_tile.u_pair.u_service.u_cta.u_hbm.gmem_req_size};
    assign {src_rsp_valid,src_rsp_ready,src_error,src_corrected,src_value} =
           {u_dut.u_tile.u_pair.u_service.u_cta.u_hbm.gmem_rsp_valid,u_dut.u_tile.u_pair.u_service.u_cta.u_hbm.gmem_rsp_ready,
            u_dut.u_tile.u_pair.u_service.u_cta.u_hbm.gmem_rsp_error,u_dut.u_tile.u_pair.u_service.u_cta.u_hbm.gmem_rsp_corrected,
            u_dut.u_tile.u_pair.u_service.u_cta.u_hbm.gmem_rsp_data};
    wire diag_projector_protocol_fault;
    wire diag_service_lease_protocol_fault;
    wire diag_publish_protocol_fault;
    wire diag_fetch_protocol_fault;
    wire diag_payload_guard_protocol_fault;
    wire diag_receiver_protocol_fault;
    wire diag_dispatch_protocol_fault;
    wire diag_payload_hbm_corrected_pulse;
    assign service_fault = service_protocol_fault || diag_projector_protocol_fault || diag_service_lease_protocol_fault
                       || diag_publish_protocol_fault || diag_fetch_protocol_fault || diag_payload_guard_protocol_fault
                       || diag_receiver_protocol_fault || diag_dispatch_protocol_fault || diag_payload_hbm_corrected_pulse;

    // 0 AF4S READ, 1 B put, 2 private raw-scale put, 3 raw-scale READ,
    // 4 packed MX_B put, 5 descriptor put, 6 descriptor READ, 7 image READ.
    assign guard_req_valid = u_dut.guard_req_valid;
    assign guard_req_ready = u_dut.guard_req_ready;
    assign guard_rsp_valid = u_dut.guard_rsp_valid;
    assign guard_rsp_ready = u_dut.guard_rsp_ready;
    assign guard_rsp_corrected = u_dut.guard_rsp_corrected;
    assign guard_rsp_error = u_dut.guard_rsp_error;
    assign guard_req_fire = guard_req_valid & guard_req_ready;
    assign guard_rsp_fire = guard_rsp_valid & guard_rsp_ready;
    for (genvar c = 0; c < 8; ++c) begin : g_guard_audit
        assign guard_op[c] = u_dut.guard_req_op[c];
        assign guard_beat[c] = u_dut.guard_req_beat[c];
        assign guard_tag[c] = u_dut.guard_req_tag[c];
        assign guard_strobe[c] = u_dut.guard_req_strobe[c];
        assign guard_data[c] = u_dut.guard_req_data[c];
        assign guard_rsp_op[c] = u_dut.guard_rsp_op[c];
        assign guard_rsp_tag[c] = u_dut.guard_rsp_tag[c];
        assign guard_rsp_data[c] = u_dut.guard_rsp_data[c];
    end
    assign {native_req_valid,native_req_ready,native_req_write,native_req_beat,native_req_tag,native_req_data} =
           {u_dut.u_guarded.native_req_valid,u_dut.u_guarded.native_req_ready,u_dut.u_guarded.native_req_write,
            u_dut.u_guarded.native_req_beat,u_dut.u_guarded.native_req_tag,u_dut.u_guarded.native_req_data};
    assign {native_rsp_valid,native_rsp_ready,native_rsp_write,native_rsp_error,native_rsp_corrected,native_rsp_tag,native_rsp_data} =
           {u_dut.u_guarded.native_rsp_valid,u_dut.u_guarded.native_rsp_ready,u_dut.u_guarded.native_rsp_write,
            u_dut.u_guarded.native_rsp_error,u_dut.u_guarded.native_rsp_corrected,u_dut.u_guarded.native_rsp_tag,
            u_dut.u_guarded.native_rsp_data};

    assign {prep_cmd_valid,prep_cmd_ready,prep_cmd_fire,prep_rsp_valid,prep_rsp_ready,prep_rsp_fire} =
           {u_dut.prep_cmd_valid,u_dut.prep_cmd_ready,u_dut.u_b_publish.take_cmd,
            u_dut.prep_rsp_valid,u_dut.prep_rsp_ready,u_dut.prep_rsp_fire};
    assign {prep_cmd_tag,prep_cmd_source,prep_cmd_bytes,prep_cmd_n,prep_cmd_k,
            prep_cmd_b_base,prep_cmd_raw_scale_base,prep_cmd_mx_b_base,
            prep_cmd_b_capacity,prep_cmd_raw_scale_capacity,prep_cmd_mx_b_capacity} =
           {u_dut.u_b_publish.cmd_tag,u_dut.u_b_publish.cmd_source_base,u_dut.u_b_publish.cmd_input_bytes,
            u_dut.u_b_publish.cmd_n_columns,u_dut.u_b_publish.cmd_logical_k,u_dut.u_b_publish.cmd_b_base,
            u_dut.u_b_publish.cmd_raw_scale_base,u_dut.u_b_publish.cmd_mx_b_base,u_dut.u_b_publish.cmd_b_capacity,
            u_dut.u_b_publish.cmd_raw_scale_capacity,u_dut.u_b_publish.cmd_mx_b_capacity};
    assign {prep_rsp_epoch,prep_rsp_error,prep_rsp_publish,prep_rsp_layout_version,prep_rsp_read_corrected,
            prep_rsp_b_base,prep_rsp_b_bytes,prep_rsp_mx_b_base,prep_rsp_mx_b_bytes} =
           {u_dut.u_b_publish.rsp_tag,u_dut.u_b_publish.rsp_error,u_dut.u_b_publish.rsp_publish,
            u_dut.u_b_publish.rsp_layout_version,u_dut.u_b_publish.rsp_read_corrected,u_dut.u_b_publish.rsp_b_base,
            u_dut.u_b_publish.rsp_b_bytes,u_dut.u_b_publish.rsp_mx_b_base,u_dut.u_b_publish.rsp_mx_b_bytes};

    // Low-level stage payment proves the put streams drain before the
    // reader reopens raw scales. Metadata payment is the publisher's
    // own matched echo; the ordinary guard and PHY expose errors separately.
    assign {stage_rsp_valid,stage_rsp_ready,stage_rsp_error,stage_rsp_blocks,stage_rsp_weight_bytes,stage_rsp_scale_bytes} =
           {u_dut.u_b_publish.stage_rsp_valid,u_dut.u_b_publish.stage_rsp_ready,u_dut.u_b_publish.stage_error,
            u_dut.u_b_publish.stage_blocks,u_dut.u_b_publish.stage_b_bytes,u_dut.u_b_publish.stage_raw_bytes};
    assign stage_put_fire = u_dut.u_b_publish.u_stage.put_wr_valid & u_dut.u_b_publish.u_stage.put_wr_ready;
    assign stage_put_cpl_fire = u_dut.u_b_publish.u_stage.put_cpl_valid & u_dut.u_b_publish.u_stage.put_cpl_ready;
    assign stage_put_cpl_error = u_dut.u_b_publish.u_stage.put_cpl_error;
    assign meta_put_issued = u_dut.u_b_publish.meta_issued;
    assign meta_put_ack = u_dut.u_b_publish.meta_ack;

    assign {frame_req_valid,frame_req_ready,frame_req_addr,frame_req_size,frame_rsp_valid,frame_rsp_ready,
            frame_rsp_data,frame_rsp_corrected,frame_rsp_error} =
           {u_dut.u_b_publish.u_stage.byte_req_valid,u_dut.u_b_publish.u_stage.byte_req_ready,
            u_dut.u_b_publish.u_stage.byte_req_addr,u_dut.u_b_publish.u_stage.byte_req_size,
            u_dut.u_b_publish.u_stage.byte_rsp_valid,u_dut.u_b_publish.u_stage.byte_rsp_ready,
            u_dut.u_b_publish.u_stage.byte_rsp_data,u_dut.u_b_publish.u_stage.byte_rsp_corrected,
            u_dut.u_b_publish.u_stage.byte_rsp_error};
    assign {scale_req_valid,scale_req_ready,scale_req_addr,scale_req_size,scale_rsp_valid,scale_rsp_ready,
            scale_rsp_data,scale_rsp_corrected,scale_rsp_error} =
           {u_dut.u_b_publish.raw_request,u_dut.u_b_publish.raw_request_ready,u_dut.u_b_publish.raw_request_address,
            u_dut.u_b_publish.raw_request_size,u_dut.u_b_publish.raw_response,u_dut.u_b_publish.raw_response_ready,
            u_dut.u_b_publish.raw_response_data,u_dut.u_b_publish.raw_response_corrected,u_dut.u_b_publish.raw_response_error};

    assign {fetch_cmd_valid,fetch_cmd_ready,fetch_cmd_tag,fetch_cmd_addr,fetch_cmd_lo,fetch_cmd_hi,
            fetch_payload_lo,fetch_payload_hi} =
           {u_dut.u_tile.u_pair.u_service.fetch_valid,u_dut.u_tile.u_pair.u_service.fetch_ready,
            u_dut.u_tile.u_pair.u_service.fetch_tag,u_dut.u_tile.u_pair.u_service.fetch_desc_addr,
            u_dut.u_tile.u_pair.u_service.fetch_desc_window_base,u_dut.u_tile.u_pair.u_service.fetch_desc_window_end,
            u_dut.u_tile.u_pair.u_service.fetch_payload_window_base,u_dut.u_tile.u_pair.u_service.fetch_payload_window_end};
    assign {fetch_rsp_valid,fetch_rsp_ready,fetch_rsp_tag,fetch_rsp_status,fetch_rsp_meta_beats,fetch_rsp_corrected} =
           {u_dut.u_tile.u_pair.u_service.fetch_rsp_valid,u_dut.u_tile.u_pair.u_service.fetch_rsp_ready,
            u_dut.u_tile.u_pair.u_service.fetch_rsp_tag,u_dut.u_tile.u_pair.u_service.fetch_rsp_status,
            u_dut.u_tile.u_pair.u_service.fetch_rsp_meta_beats,u_dut.u_tile.u_pair.u_service.fetch_rsp_corrected};
    assign child_shape = u_dut.u_tile.u_pair.u_service.dxa_cmd_shape;
    assign child_extents = u_dut.u_tile.u_pair.u_service.dxa_cmd_extent;
    assign child_origin = u_dut.u_tile.u_pair.u_service.dxa_cmd_origin;
    assign child_strides = u_dut.u_tile.u_pair.u_service.dxa_cmd_strides;
    assign child_swizzle = u_dut.u_tile.u_pair.u_service.dxa_cmd_swizzle;
    assign child_im2col = u_dut.u_tile.u_pair.u_service.dxa_cmd_im2col;
    assign child_batch = u_dut.u_tile.u_pair.u_service.dxa_cmd_batch;
    assign child_step = u_dut.u_tile.u_pair.u_service.dxa_cmd_step;
    assign child_dilation = u_dut.u_tile.u_pair.u_service.dxa_cmd_dilation;
    assign child_pad = u_dut.u_tile.u_pair.u_service.dxa_cmd_pad;
    assign child_lmem_base = u_dut.u_tile.u_pair.u_service.dxa_cmd_lmem_base;

    // Image beat window [0x500,0x5c0) covers the 160 logical bytes:
    // two full B beats, then only low32 packed scale bytes at 0x580.
    // The provisional raw-scale beat at 0x640 never enters the bind.
    VX_dxa_v2_af4s_stock_pair_b_load #(
        .INSTANCE_ID("native-p87-af4s-stock-pair"),
        .MMIO_BASE({2{MAILBOX}}), .BAR_SLOT(SLOTS), .RESIDENT_WID('0),
        .SOURCE_WINDOW_BASE(32'h240), .SOURCE_WINDOW_END(32'h3c0),
        .IMAGE_BASE(32'h500), .SCALE_SCRATCH_BASE(32'h640), .DESCRIPTOR_BASE(32'h180),
        .LMEM_BASE(`VX_CFG_LMEM_LOG_SIZE'(352))
    ) u_dut (
        .clk, .reset, .cmd_valid, .cmd_ready, .cmd_epoch,
        .cmd_seq(seq_p), .cmd_phase(phase_p), .cmd_pc({2{KERNEL_PC}}), .cmd_entry({2{KERNEL_PC}}),
        .cmd_source_addr, .cmd_source_bytes,
        .icache_bus_if(i_bus), .ordinary_bus_if(ord_bus), .dcr_bus_if(control_if),
        .ordinary_path_empty(ordinary_empty_p), .ordinary_owner_drained(ordinary_retired_p),
        .instruction_owner_drained(instruction_retired_p), .dma_owner_drained(dma_retired_p),
        .control_owner_drained(control_retired_p),
        .program_ack_allow(ack_allow_p), .txbar_allow(tx_allow_p),
        .owner_drain_valid(owner_valid_p), .owner_drain_ready(owner_ready_p),
        .owner_drain_epoch(owner_epoch_p), .owner_drain_seq(owner_seq_p),
        .rsp_valid(raw_valid), .rsp_ready(raw_ready), .rsp_epoch, .rsp_status,
        .rsp_prep_valid, .rsp_prep_epoch, .rsp_prep_error, .rsp_prep_publish, .rsp_prep_layout_version,
        .rsp_prep_b_base, .rsp_prep_b_bytes, .rsp_prep_mx_b_base, .rsp_prep_mx_b_bytes, .rsp_prep_read_corrected,
        .rsp_group_valid, .rsp_success, .rsp_member_seq(rsp_seq_p), .rsp_member_kind(rsp_kind_p),
        .rsp_member_status(rsp_status_p), .rsp_member_bytes(rsp_bytes_p), .rsp_member_projected,
        .rsp_raw_tag(raw_tag), .rsp_raw_publish_status(raw_publish_status),
        .rsp_raw_publish_committed_bytes(raw_publish_committed_bytes),
        .rsp_raw_fetch_valid(raw_fetch_valid), .rsp_raw_fetch_status(raw_fetch_status),
        .rsp_raw_fetch_meta_beats(raw_fetch_meta_beats), .rsp_raw_fetch_corrected(raw_fetch_corrected),
        .rsp_raw_child_valid(raw_child_valid), .rsp_raw_agg_cta_mask(raw_agg_cta_mask),
        .rsp_raw_agg_notified_mask(raw_agg_notified_mask), .rsp_raw_agg_outcome(raw_agg_outcome),
        .rsp_raw_agg_status(raw_agg_status), .rsp_raw_agg_codec_status(raw_agg_codec_status),
        .rsp_raw_agg_bytes(raw_bytes_p), .rsp_raw_lease_protocol_fault(raw_lease_protocol_fault),
        .scratch_lease_active, .scratch_lease_epoch, .scratch_release_fire,
        .busy, .quarantined, .service_protocol_fault, .lease_active, .lease_epoch, .lease_member_seq(leased_seq_p),
        .member_admitted(admitted_p), .member_claimed(claimed_p), .member_program_acked(acked_p),
        .member_owner_drained(drained_p), .member_expect_applied(expect_p), .member_arrive_applied(arrive_p),
        .member_wait_applied(wait_p), .member_txbar_applied(tx_applied_p), .member_quarantined(quarantined_p),
        .member_settled(settled_p), .group_quarantined, .group_retire_fire, .group_protocol_fault(protocol_fault),
        .member_protocol_fault(endpoint_fault_p), .mailbox_protocol_fault(mailbox_fault_p),
        .projector_protocol_fault(diag_projector_protocol_fault),
        .service_lease_protocol_fault(diag_service_lease_protocol_fault),
        .publish_protocol_fault(diag_publish_protocol_fault), .fetch_protocol_fault(diag_fetch_protocol_fault),
        .payload_guard_protocol_fault(diag_payload_guard_protocol_fault),
        .receiver_protocol_fault(diag_receiver_protocol_fault), .dispatch_protocol_fault(diag_dispatch_protocol_fault),
        .payload_hbm_corrected_pulse(diag_payload_hbm_corrected_pulse),
        .kmu_busy(kmu_busy_p), .kmu_admit_fire(core_admit_p), .core_busy(core_busy_p), .lsu_busy(lsu_busy_p),
        .dcache_path_empty(tile_dpath_empty), .instruction_path_idle(tile_ipath_idle), .dma_path_idle(tile_dma_idle),
        .island_transport_drained(tile_transport_drained), .lane_sealed(tile_sealed), .owner_drain_fire(owner_fire_p),
        .legacy_dxa_req_valid(legacy_req_valid_p), .legacy_dxa_req_ready(legacy_req_ready_p),
        .legacy_txbar_valid(legacy_tx_valid_p), .legacy_txbar_ready(legacy_tx_ready_p),
        .legacy_txbar_addr(legacy_addr_p), .legacy_txbar_done(legacy_tx_done_p),
        .global_wctl_offer(global_wctl_p), .global_fabric_req_valid(global_req_p),
        .aperture_protocol_fault(aperture_fault_p), .island_protocol_fault(island_fault_p),
        .control_protocol_fault(control_fault_p), .drain_protocol_fault(drain_fault_p), .tile_protocol_fault(tile_fault_p),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode,
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error,
        .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault(guard_fault)
    );
endmodule
