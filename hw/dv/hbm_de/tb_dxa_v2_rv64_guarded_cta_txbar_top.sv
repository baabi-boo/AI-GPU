// SPDX-License-Identifier: Apache-2.0
// P60 private RV64 fixture. The source-bound derived core rewires exactly its
// scheduler/WCTL/TXBAR boundary. The true KMU, frontend, execute, warp scheduler,
// local barrier, mailbox and SRAM all run. No default core or ISA change.
`include "VX_define.vh"

module tb_dxa_v2_rv64_guarded_cta_txbar_top
    import VX_gpu_pkg::*;
    import VX_dxa_pkg::*;
(
    input  wire clk, reset,

    input  wire dcr_valid,
    input  wire [VX_DCR_ADDR_WIDTH-1:0] dcr_addr,
    input  wire [31:0] dcr_data,
    output wire dcr_rsp_valid,

    input  wire launch_valid,
    output wire launch_ready,
    input  wire [31:0] launch_seq,
    input  wire launch_phase, txbar_allow,
    output wire launch_start_fire,
    input  wire [31:0] launch_source_base, launch_payload_base, launch_payload_end,
    output wire core_launch_fire, bind_fire, release_fire,
    output wire kmu_valid, kmu_busy, kmu_eop,
    output wire [63:0] kmu_pc, kmu_entry, kmu_param,
    output wire [31:0] kmu_lmem_size,
    output wire [7:0] kmu_context,
    output wire kmu_single,
    output wire core_busy, lsu_busy, owner_drained,
    output wire lease_active,
    output wire [31:0] lease_seq,
    output wire protocol_fault,

    output wire claim_valid, claim_ready,
    output wire [31:0] claim_seq,
    output wire result_valid, result_ready,
    output wire [31:0] result_seq,
    output wire [7:0] result_status,
    output wire [31:0] result_bytes,
    output wire ack_valid, ack_ready,
    input  wire program_ack_allow,
    output wire rsp_valid,
    input  wire rsp_ready,
    output wire [31:0] rsp_seq,
    output wire [7:0] rsp_status,
    output wire [31:0] rsp_bytes,
    output wire [2:0] rsp_publish_status,
    output wire [7:0] rsp_publish_committed_bytes,
    output wire rsp_fetch_valid,
    output wire [2:0] rsp_fetch_status,
    output wire [1:0] rsp_fetch_meta_beats,
    output wire rsp_fetch_corrected, rsp_child_valid,
    output wire rsp_agg_cta_mask, rsp_agg_notified_mask,
    output wire [1:0] rsp_agg_outcome,
    output wire [3:0] rsp_agg_status,
    output wire [2:0] rsp_agg_codec_status,
    output wire [`VX_CFG_LMEM_LOG_SIZE:0] rsp_agg_bytes,
    output wire rsp_lease_protocol_fault, rsp_cta_valid,
    output wire [1:0] rsp_cta_outcome,
    output wire [`VX_CFG_LMEM_LOG_SIZE:0] rsp_cta_bytes,
    output wire lease_claimed, lease_program_acked, mailbox_lease_active,
    output wire provider_protocol_fault, service_protocol_fault,
    output wire service_publish_valid, service_publish_fire,
    output wire service_launch_valid, service_launch_fire,
    output wire [31:0] service_launch_tag, service_source_base,
    output wire [31:0] service_payload_base, service_payload_end,
    output wire service_rsp_valid, service_rsp_fire,
    output wire service_agg_valid, service_agg_fire, service_cta_fire,
    output wire [31:0] service_cta_tag,
    output wire [1:0] service_cta_outcome,
    output wire [`VX_CFG_LMEM_LOG_SIZE:0] service_cta_bytes,
    output wire service_commit_fire, service_commit_error,
    output wire src_req_valid, src_req_ready,
    output wire [31:0] src_req_addr,
    output wire [1:0] src_req_size,
    output wire src_rsp_valid, src_rsp_ready, src_rsp_error, src_rsp_corrected,
    output wire [63:0] src_rsp_data,

    output wire [2:0] guard_req_valid, guard_req_ready,
    output wire [1:0] guard_req_op [3],
    output wire [24:0] guard_req_beat [3],
    output wire [7:0] guard_req_tag [3],
    output wire [511:0] guard_req_data [3],
    output wire [63:0] guard_req_strobe [3],
    output wire [2:0] guard_rsp_valid, guard_rsp_ready,
    output wire [1:0] guard_rsp_op [3],
    output wire [7:0] guard_rsp_tag [3],
    output wire [511:0] guard_rsp_data [3],
    output wire [2:0] guard_rsp_corrected, guard_rsp_error,
    output wire native_req_valid, native_req_ready, native_req_write,
    output wire [24:0] native_req_beat,
    output wire [7:0] native_req_tag,
    output wire [511:0] native_req_data,
    output wire native_rsp_valid, native_rsp_ready, native_rsp_write,
    output wire [7:0] native_rsp_tag,
    output wire [511:0] native_rsp_data,
    output wire native_rsp_corrected, native_rsp_error, guard_protocol_fault,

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
    output wire [1:0] refresh_overdue, phy_protocol_fault,
    output wire [31:0] ack_seq,
    output wire [7:0] ack_status,
    output wire [31:0] ack_bytes,
    output wire claim_fire, result_fire, ack_fire,
    output wire cpu_claim, cpu_ack, result_seq_seen, result_status_seen,

    output wire i_req_valid, i_req_write,
    input  wire i_req_ready,
    output wire [63:0] i_req_addr, i_req_tag,
    output wire [3:0] i_req_strb,
    output wire [31:0] i_req_attr,
    input  wire i_rsp_valid,
    output wire i_rsp_ready,
    input  wire [ICACHE_TAG_WIDTH-1:0] i_rsp_tag,
    input  wire [31:0] i_rsp_data,
    output wire i_req_fire, i_rsp_fire, i_debt,

    output wire d_req_valid, d_req_ready, d_req_write,
    output wire [63:0] d_req_addr, d_req_tag,
    output wire [31:0] d_req_strb, d_req_attr,
    output wire [255:0] d_req_data,
    output wire d_is_mailbox, d_req_fire, mailbox_bus_fire,
    output wire d_rsp_valid, d_rsp_ready, d_rsp_fire, d_debt,
    output wire [63:0] d_rsp_tag,
    output wire [255:0] d_rsp_data,
    input  wire d_return_allow, sink_ready,
    output wire sink_fire,
    output wire [7:0] d_ports, d_select_bits, d_word_bytes,
    output wire [DCACHE_NUM_REQS-1:0] d_core_req_valid, d_core_req_fire, d_core_rsp_fire,
    output wire [63:0] d_core_req_tag [DCACHE_NUM_REQS],
    output wire [63:0] d_core_rsp_tag [DCACHE_NUM_REQS],

    input  wire dma_valid, dma_write,
    output wire dma_ready,
    input  wire [DXA_LMEM_ADDR_W-1:0] dma_row,
    input  wire [DXA_LMEM_OUT_TAG_W-1:0] dma_tag,
    input  wire [31:0] dma_strb,
    input  wire [255:0] dma_data,
    output wire dma_rsp_valid,
    input  wire dma_rsp_ready,
    output wire [7:0] dma_rsp_tag,
    output wire [255:0] dma_rsp_data,
    output wire bank_fire, bank_write, service_bank_fire,
    output wire [15:0] bank_row,
    output wire [3:0] bank_wmask,
    output wire [31:0] bank_strb,
    output wire [255:0] bank_data,

    output wire local_req_valid, local_req_ready, local_req_write,
    output wire [3:0] local_req_mask,
    output wire [15:0] local_req_word [4],
    output wire [7:0] local_req_strb [4],
    output wire [63:0] local_req_tag,
    output wire local_rsp_valid, local_rsp_ready,
    output wire [3:0] local_rsp_mask,
    output wire [63:0] local_rsp_tag,
    output wire [63:0] local_rsp_data [4],
    output wire dxa_req_valid, gbar_req_valid,
    output wire legacy_txbar_valid, legacy_txbar_ready, legacy_txbar_done,
    output wire [BAR_ADDR_W-1:0] legacy_txbar_addr,
    output wire txbar_lease, txbar_quarantined, txbar_phase,
    output wire [31:0] txbar_epoch,
    output wire bridge_bind_fire, bridge_fault, result_transport,
    output wire expect_applied, arrive_applied, wait_applied, txbar_applied,
    output wire txbar_offer, txbar_fire, txbar_done,
    output wire [BAR_ADDR_W-1:0] txbar_slot,
    output wire stock_bar_fire, stock_bar_expect, stock_bar_arrive, stock_bar_wait,
    output wire stock_bar_rsp_valid, stock_bar_rsp_phase,
    output wire [BAR_ADDR_W-1:0] stock_bar_slot,
    output wire [NW_WIDTH-1:0] stock_bar_wid,
    output wire [BAR_SIZE_W-1:0] stock_bar_size_m1,
    output wire stock_bar_phase,
    output wire stock_store_valid, stock_store_event, stock_store_arrive, stock_store_direction,
    output wire [BAR_ADDR_W-1:0] stock_store_slot,
    output wire stock_old_phase, stock_new_phase,
    output wire [15:0] stock_old_debt, stock_new_debt,
    output wire [`VX_CFG_NUM_WARPS-1:0] stock_old_waiters, stock_new_waiters,
    output wire stock_unlock,
    output wire [`VX_CFG_NUM_WARPS-1:0] stock_unlock_mask, scheduler_active, scheduler_stalled,
    output wire mailbox_receptive
);
    localparam integer D_SEL_BITS = `ARB_SEL_BITS(DCACHE_NUM_REQS, 1);
    localparam integer D_JOIN_TAG_BITS = DCACHE_TAG_WIDTH + D_SEL_BITS;
    localparam [63:0] MAILBOX_BASE = 64'h9000;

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
    assign dcr_if.req_valid = dcr_valid && !reset;
    assign dcr_if.req_data = '{rw: 1'b1, addr: VX_DCR_ADDR_WIDTH'(dcr_addr), data: dcr_data};
    assign dcr_rsp_valid = dcr_if.rsp_valid;
    `UNUSED_VAR (dcr_if.rsp_data)

    VX_kmu_bus_if kmu_source();
    VX_kmu_bus_if kmu_core();
    kmu_req_t kmu_packet;
    assign kmu_packet = kmu_req_t'(kmu_source.data);
    `UNUSED_VAR (kmu_packet)

    wire mailbox_bind_ready, txbar_bind_ready;
    VX_warp_shared_if core_to_p59[1]();
    VX_warp_shared_if p59_to_core[1]();
    VX_txbar_bus_if p59_to_core_txbar();
    localparam logic [BAR_ADDR_W-1:0] RESERVED_SLOT = BAR_ADDR_W'(3);
    logic pending_launch_q, saw_core_busy_q, probe_read_pending_q, pending_phase_q;
    logic [31:0] pending_seq_q, source_q, payload_base_q, payload_end_q;
    logic lease_q, claimed_q, acked_q, receipt_q, publish_sent_q;
    logic [7:0] status_q;
    logic [31:0] bytes_q;
    logic selected_event_q;
    logic [1:0] selected_outcome_q;
    logic [`VX_CFG_LMEM_LOG_SIZE:0] selected_bytes_q;
    assign launch_ready = !reset && launch_seq != 0 && !pending_launch_q
                       && !lease_active && !txbar_lease && !txbar_quarantined && !kmu_busy && !core_busy && !lsu_busy
                       && !dma_valid && !probe_read_pending_q;
    assign launch_start_fire = launch_valid && launch_ready;
    assign kmu_source.ready = pending_launch_q && mailbox_bind_ready && txbar_bind_ready && kmu_core.ready;
    assign kmu_core.valid = pending_launch_q && mailbox_bind_ready && txbar_bind_ready && kmu_source.valid;
    assign kmu_core.kind = kmu_source.kind;
    assign kmu_core.eop = kmu_source.eop;
    assign kmu_core.dest = kmu_source.dest;
    assign kmu_core.data = kmu_source.data;
    assign core_launch_fire = kmu_core.valid && kmu_core.ready;
    assign kmu_valid = kmu_source.valid;
    assign kmu_eop = kmu_source.eop;
    assign kmu_pc = 64'(to_fullPC(kmu_packet.PC));
    assign kmu_entry = 64'(to_fullPC(kmu_packet.entry));
    assign kmu_param = 64'(kmu_packet.param);
    assign kmu_lmem_size = 32'(kmu_packet.aligned_lmem_size);
    assign kmu_context = kmu_packet.ctx_id;
    assign kmu_single = kmu_source.kind == KMU_KIND_COMPUTE
                     && kmu_packet.kind == KMU_KIND_COMPUTE
                     && kmu_packet.args.compute.grid_dim == {3{32'd1}}
                     && kmu_packet.args.compute.block_idx == '0
                     && kmu_packet.args.compute.block_dim == {3{(CTA_TID_WIDTH+1)'(1)}}
                     && kmu_packet.args.compute.block_size == (CTA_TID_WIDTH+1)'(1)
                     && kmu_packet.args.compute.cluster_size == (NW_WIDTH+1)'(1)
                     && kmu_packet.args.compute.is_first_of_cluster;
    always_ff @(posedge clk) begin
        if (reset) begin
            pending_launch_q <= 1'b0;
            pending_seq_q <= '0;
            pending_phase_q <= 1'b0;
            source_q <= '0;
            payload_base_q <= '0;
            payload_end_q <= '0;
            saw_core_busy_q <= 1'b0;
        end else begin
            if (launch_start_fire) begin
                pending_launch_q <= 1'b1;
                pending_seq_q <= launch_seq;
                pending_phase_q <= launch_phase;
                source_q <= launch_source_base;
                payload_base_q <= launch_payload_base;
                payload_end_q <= launch_payload_end;
            end else if (core_launch_fire) begin
                pending_launch_q <= 1'b0;
            end
            if (core_launch_fire)
                saw_core_busy_q <= 1'b0;
            else if (lease_active && core_busy)
                saw_core_busy_q <= 1'b1;
        end
    end

    VX_kmu #(.INSTANCE_ID("p54-kmu")) u_kmu (
        .clk(clk), .reset(reset),
        .dcr_req_valid(dcr_if.req_valid), .dcr_req_rw(dcr_if.req_data.rw),
        .dcr_req_addr(dcr_if.req_data.addr), .dcr_req_data(dcr_if.req_data.data),
        .start(launch_start_fire), .busy(kmu_busy), .kmu_bus_if(kmu_source)
    );

    VX_mem_bus_if #(.DATA_SIZE(ICACHE_WORD_SIZE), .TAG_WIDTH(ICACHE_TAG_WIDTH))
        i_bus[ICACHE_NUM_REQS]();
    assign i_req_valid = i_bus[0].req_valid;
    assign i_req_write = i_bus[0].req_data.rw;
    assign i_req_addr = 64'(i_bus[0].req_data.addr) << 2;
    assign i_req_tag = 64'(i_bus[0].req_data.tag);
    assign i_req_strb = i_bus[0].req_data.byteen;
    assign i_req_attr = 32'(i_bus[0].req_data.attr);
    `UNUSED_VAR (i_bus[0].req_data.data)
    assign i_bus[0].req_ready = i_req_ready;
    assign i_bus[0].rsp_valid = i_rsp_valid;
    assign i_bus[0].rsp_data.tag = ICACHE_TAG_WIDTH'(i_rsp_tag);
    assign i_bus[0].rsp_data.data = i_rsp_data;
    assign i_rsp_ready = i_bus[0].rsp_ready;
    assign i_req_fire = i_req_valid && i_req_ready;
    assign i_rsp_fire = i_rsp_valid && i_rsp_ready;
    logic i_debt_q;
    always_ff @(posedge clk) begin
        if (reset)
            i_debt_q <= 1'b0;
        else if (i_req_fire != i_rsp_fire)
            i_debt_q <= i_req_fire;
    end
    assign i_debt = i_debt_q;

    VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(DCACHE_TAG_WIDTH))
        d_bus[DCACHE_NUM_REQS]();
    VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(D_JOIN_TAG_BITS)) d_join[1]();
    VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(D_JOIN_TAG_BITS)) mailbox_if();
    VX_mem_bus_arb #(
        .NUM_INPUTS(DCACHE_NUM_REQS), .NUM_OUTPUTS(1),
        .DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(DCACHE_TAG_WIDTH),
        .REQ_OUT_BUF(0), .RSP_OUT_BUF(0)
    ) u_d_join (
        .clk(clk), .reset(reset), .bus_in_if(d_bus), .bus_out_if(d_join)
    );
    assign d_ports = 8'(DCACHE_NUM_REQS);
    assign d_word_bytes = 8'(DCACHE_WORD_SIZE);
    assign d_select_bits = 8'(D_SEL_BITS);
    for (genvar p=0; p<DCACHE_NUM_REQS; ++p) begin : g_d_taps
        assign d_core_req_valid[p] = d_bus[p].req_valid;
        assign d_core_req_fire[p] = d_bus[p].req_valid && d_bus[p].req_ready;
        assign d_core_req_tag[p] = 64'(d_bus[p].req_data.tag);
        assign d_core_rsp_fire[p] = d_bus[p].rsp_valid && d_bus[p].rsp_ready;
        assign d_core_rsp_tag[p] = 64'(d_bus[p].rsp_data.tag);
    end

    assign d_req_valid = d_join[0].req_valid;
    assign d_req_ready = d_join[0].req_ready;
    assign d_req_write = d_join[0].req_data.rw;
    assign d_req_addr = 64'(d_join[0].req_data.addr) << $clog2(DCACHE_WORD_SIZE);
    assign d_req_tag = 64'(d_join[0].req_data.tag);
    assign d_req_strb = 32'(d_join[0].req_data.byteen);
    assign d_req_attr = 32'(d_join[0].req_data.attr);
    assign d_req_data = 256'(d_join[0].req_data.data);
    assign d_is_mailbox = d_req_addr[63:8] == MAILBOX_BASE[63:8];
    assign mailbox_if.req_valid = d_req_valid && d_is_mailbox;
    assign mailbox_if.req_data = d_join[0].req_data;
    assign d_join[0].req_ready = d_is_mailbox ? mailbox_if.req_ready
                                           : sink_ready && d_req_write;
    assign mailbox_receptive = mailbox_if.req_ready && d_return_allow;
    assign d_req_fire = d_req_valid && d_req_ready;
    assign sink_fire = d_req_fire && !d_is_mailbox;

    // A two-sided test hold on the actual tagged data return, not a generator.
    assign d_join[0].rsp_valid = mailbox_if.rsp_valid && d_return_allow;
    assign d_join[0].rsp_data = mailbox_if.rsp_data;
    assign mailbox_if.rsp_ready = d_join[0].rsp_ready && d_return_allow;
    assign d_rsp_valid = mailbox_if.rsp_valid;
    assign d_rsp_ready = mailbox_if.rsp_ready;
    assign d_rsp_data = 256'(mailbox_if.rsp_data.data);
    assign d_rsp_tag = 64'(mailbox_if.rsp_data.tag);
    assign d_rsp_fire = mailbox_if.rsp_valid && mailbox_if.rsp_ready;
    logic d_debt_q;
    always_ff @(posedge clk) begin
        if (reset)
            d_debt_q <= 1'b0;
        else if (d_rsp_fire || (d_req_fire && d_is_mailbox && !d_req_write))
            d_debt_q <= !d_rsp_fire;
    end
    assign d_debt = d_debt_q;

    VX_dxa_req_bus_if dxa_if();
    assign dxa_if.req_ready = 1'b1;
    assign dxa_req_valid = dxa_if.req_valid;
    `UNUSED_VAR (dxa_if.req_data)

    VX_mem_bus_if #(
        .DATA_SIZE(DXA_LMEM_WORD_SIZE), .TAG_WIDTH(DXA_LMEM_OUT_TAG_W),
        .ATTR_WIDTH(DXA_LMEM_ATTR_W), .ADDR_WIDTH(DXA_LMEM_ADDR_W)
    ) dma_if();
    VX_mem_bus_if #(
        .DATA_SIZE(DXA_LMEM_WORD_SIZE), .TAG_WIDTH(DXA_LMEM_OUT_TAG_W),
        .ATTR_WIDTH(DXA_LMEM_ATTR_W), .ADDR_WIDTH(DXA_LMEM_ADDR_W)
    ) service_dma_if[1]();

    // Independent test seed/readback only while no real CPU/service owner.
    // While a lease exists the exact unbuffered production bus owns stock DMA.
    wire probe_allowed = !reset && !lease_active && !pending_launch_q
                       && !kmu_busy && !core_busy && !lsu_busy && !probe_read_pending_q;
    wire probe_offer = probe_allowed && dma_valid;
    assign dma_if.req_valid = probe_offer || service_dma_if[0].req_valid;
    assign dma_if.req_data.rw = probe_offer ? dma_write : service_dma_if[0].req_data.rw;
    assign dma_if.req_data.addr = probe_offer ? dma_row : service_dma_if[0].req_data.addr;
    assign dma_if.req_data.tag = probe_offer ? dma_tag : service_dma_if[0].req_data.tag;
    assign dma_if.req_data.byteen = probe_offer ? dma_strb : service_dma_if[0].req_data.byteen;
    assign dma_if.req_data.data = probe_offer ? dma_data : service_dma_if[0].req_data.data;
    assign dma_if.req_data.attr = probe_offer ? '0 : service_dma_if[0].req_data.attr;
    assign dma_ready = probe_allowed && dma_if.req_ready;
    assign service_dma_if[0].req_ready = !probe_offer && !probe_read_pending_q && dma_if.req_ready;
    assign service_bank_fire = service_dma_if[0].req_valid && service_dma_if[0].req_ready;
    assign dma_if.rsp_ready = probe_read_pending_q ? dma_rsp_ready : service_dma_if[0].rsp_ready;
    assign service_dma_if[0].rsp_valid = !probe_read_pending_q && dma_if.rsp_valid;
    assign service_dma_if[0].rsp_data = dma_if.rsp_data;
    assign dma_rsp_valid = probe_read_pending_q && dma_if.rsp_valid;
    assign dma_rsp_tag = 8'(dma_if.rsp_data.tag);
    assign dma_rsp_data = dma_if.rsp_data.data;
    always_ff @(posedge clk) begin
        if (reset)
            probe_read_pending_q <= 1'b0;
        else if (dma_valid && dma_ready && !dma_write)
            probe_read_pending_q <= 1'b1;
        else if (dma_rsp_valid && dma_rsp_ready)
            probe_read_pending_q <= 1'b0;
    end

    VX_gbar_bus_if gbar_if();
    assign gbar_if.req_ready = 1'b1;
    assign gbar_if.rsp_valid = 1'b0;
    assign gbar_if.rsp_data = '0;
    assign gbar_req_valid = gbar_if.req_valid;
    `UNUSED_VAR ({gbar_if.req_data, gbar_if.rsp_ready})

    wire [`VX_CFG_NUM_LSU_BLOCKS-1:0] core_lsu_busy;
    assign lsu_busy = |core_lsu_busy;
    VX_core_p60_private #(.INSTANCE_ID("p60-rv64-core")) u_core (
        .clk(clk), .reset(reset), .core_id(CORE_ID_WIDTH'(0)),
        .dcr_bus_if(dcr_if), .dcache_bus_if(d_bus), .icache_bus_if(i_bus),
        .dcache_path_drained(!d_debt_q),
        .dxa_req_bus_if(dxa_if), .dxa_lmem_bus_if(dma_if),
        .p60_wctl_if(core_to_p59), .p60_shared_if(p59_to_core), .p60_txbar_if(p59_to_core_txbar),
        .p60_legacy_txbar_valid(legacy_txbar_valid), .p60_legacy_txbar_ready(legacy_txbar_ready),
        .p60_legacy_txbar_addr(legacy_txbar_addr), .p60_legacy_txbar_done(legacy_txbar_done),
        .kmu_bus_if(kmu_core), .gbar_bus_if(gbar_if),
        .lsu_busy(core_lsu_busy), .busy(core_busy)
    );

    // Passive taps from the actual DMA arbitration and LMEM/SRAM ports.
    assign bank_fire = u_core.mem_unit.lmem_unit.dma_fire;
    assign bank_write = u_core.mem_unit.lmem_unit.dma_bus_if.req_data.rw;
    assign bank_row = 16'(u_core.mem_unit.lmem_unit.dma_bus_if.req_data.addr);
    assign local_req_valid = u_core.lsu_lmem_if[0].req_valid;
    assign local_req_ready = u_core.lsu_lmem_if[0].req_ready;
    assign local_req_write = u_core.lsu_lmem_if[0].req_data.rw;
    assign local_req_mask = u_core.lsu_lmem_if[0].req_data.mask;
    assign local_req_tag = 64'(u_core.lsu_lmem_if[0].req_data.tag);
    assign local_rsp_valid = u_core.lsu_lmem_if[0].rsp_valid;
    assign local_rsp_ready = u_core.lsu_lmem_if[0].rsp_ready;
    assign local_rsp_mask = u_core.lsu_lmem_if[0].rsp_data.mask;
    assign local_rsp_tag = 64'(u_core.lsu_lmem_if[0].rsp_data.tag);
    for (genvar b=0; b<4; ++b) begin : g_lmem_taps
        assign bank_wmask[b] = u_core.mem_unit.lmem_unit.g_data_store[b].sram_write;
        assign bank_strb[b*8+:8] = u_core.mem_unit.lmem_unit.g_data_store[b].bank_sram_wren;
        assign bank_data[b*64+:64] = u_core.mem_unit.lmem_unit.g_data_store[b].bank_sram_wdata;
        assign local_req_word[b] = 16'(u_core.lsu_lmem_if[0].req_data.addr[b]);
        assign local_req_strb[b] = u_core.lsu_lmem_if[0].req_data.byteen[b];
        assign local_rsp_data[b] = u_core.lsu_lmem_if[0].rsp_data.data[b];
    end

    wire drain_safe = lease_active && saw_core_busy_q && !core_busy && !lsu_busy
                   && !kmu_busy && !i_debt_q && !d_debt_q
                   && !i_req_valid && !i_rsp_valid && !d_req_valid && !d_rsp_valid
                   && !local_req_valid && !local_rsp_valid && !dma_valid && !dma_rsp_valid
                   && !probe_read_pending_q;
    logic drain_safe_q;
    always_ff @(posedge clk) begin
        if (reset)
            drain_safe_q <= 1'b0;
        else
            drain_safe_q <= drain_safe;
    end
    assign owner_drained = drain_safe && drain_safe_q && acked_q && !receipt_q;

    wire [2:0][1:0] p_req_op, p_rsp_op;
    wire [2:0][24:0] p_req_beat;
    wire [2:0][7:0] p_req_tag, p_rsp_tag;
    wire [2:0][511:0] p_req_data, p_rsp_data;
    wire [2:0][63:0] p_req_strobe;
    for (genvar p=0; p<3; ++p) begin : g_guard_channels
        assign guard_req_op[p] = p_req_op[p];
        assign guard_req_beat[p] = p_req_beat[p];
        assign guard_req_tag[p] = p_req_tag[p];
        assign guard_req_data[p] = p_req_data[p];
        assign guard_req_strobe[p] = p_req_strobe[p];
        assign p_rsp_op[p] = guard_rsp_op[p];
        assign p_rsp_tag[p] = guard_rsp_tag[p];
        assign p_rsp_data[p] = guard_rsp_data[p];
    end

    VX_hbm3e_guarded_top #(.CLIENTS(3), .CLIENT_TAG_BITS(8), .NATIVE_TAG_BITS(8)) u_guarded (
        .clk, .reset,
        .req_valid(guard_req_valid), .req_ready(guard_req_ready), .req_op(guard_req_op),
        .req_beat(guard_req_beat), .req_tag(guard_req_tag), .req_data(guard_req_data),
        .req_strobe(guard_req_strobe), .rsp_valid(guard_rsp_valid), .rsp_ready(guard_rsp_ready),
        .rsp_op(guard_rsp_op), .rsp_tag(guard_rsp_tag), .rsp_data(guard_rsp_data),
        .rsp_corrected(guard_rsp_corrected), .rsp_error(guard_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
        .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token,
        .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault
    );
    assign native_req_valid = u_guarded.native_req_valid;
    assign native_req_ready = u_guarded.native_req_ready;
    assign native_req_write = u_guarded.native_req_write;
    assign native_req_beat = u_guarded.native_req_beat;
    assign native_req_tag = u_guarded.native_req_tag;
    assign native_req_data = u_guarded.native_req_data;
    assign native_rsp_valid = u_guarded.native_rsp_valid;
    assign native_rsp_ready = u_guarded.native_rsp_ready;
    assign native_rsp_write = u_guarded.native_rsp_write;
    assign native_rsp_tag = u_guarded.native_rsp_tag;
    assign native_rsp_data = u_guarded.native_rsp_data;
    assign native_rsp_corrected = u_guarded.native_rsp_corrected;
    assign native_rsp_error = u_guarded.native_rsp_error;

    wire wrong_grant;
    wire service_lease_protocol_fault, publish_fault, fetch_fault, payload_fault;
    wire receiver_fault, dispatch_fault, corrected;
    assign service_protocol_fault = service_lease_protocol_fault || publish_fault || fetch_fault
                                 || payload_fault || receiver_fault || dispatch_fault || corrected || wrong_grant;

    assign lease_active = !reset && lease_q;
    assign lease_seq = lease_active ? pending_seq_q : '0;
    assign lease_claimed = lease_active && claimed_q;
    assign lease_program_acked = lease_active && acked_q;
    assign rsp_valid = lease_active && receipt_q;
    assign {rsp_seq,rsp_status,rsp_bytes} = {lease_seq,status_q,bytes_q};
    assign {rsp_cta_valid,rsp_cta_outcome,rsp_cta_bytes} = {selected_event_q,selected_outcome_q,selected_bytes_q};

    // Real core admission is the only place both leaves bind. The P53
    // program must CLAIM before there can be an offer at the P41 producer.
    wire mailbox_bind_valid = core_launch_fire;
    wire [31:0] mailbox_seq;
    wire [`VX_CFG_LMEM_LOG_SIZE:0] bridge_result_bytes;
    assign result_bytes = 32'(bridge_result_bytes);
    assign claim_ready = lease_active && mailbox_lease_active && mailbox_seq == lease_seq
                      && claim_seq == lease_seq && !claimed_q;
    assign ack_ready = lease_active && program_ack_allow;
    assign result_fire = result_valid && result_ready;
    assign claim_fire = claim_valid && claim_ready;
    assign ack_fire = ack_valid && ack_ready;
    VX_dxa_v2_rv64_cta_mailbox #(
        .BYTE_ADDR_WIDTH(`VX_CFG_MEM_ADDR_WIDTH), .BUS_DATA_BYTES(DCACHE_WORD_SIZE),
        .BUS_TAG_BITS(D_JOIN_TAG_BITS), .MMIO_BASE(`VX_CFG_MEM_ADDR_WIDTH'(MAILBOX_BASE))
    ) u_mailbox (
        .clk, .reset, .bind_valid(mailbox_bind_valid), .bind_ready(mailbox_bind_ready), .bind_seq(pending_seq_q),
        .claim_valid, .claim_ready, .claim_seq, .result_valid, .result_ready, .result_seq, .result_status, .result_bytes,
        .ack_valid, .ack_ready, .ack_seq, .ack_status, .ack_bytes,
        .owner_drained, .lease_active(mailbox_lease_active), .lease_seq(mailbox_seq), .protocol_fault, .lsu_bus_if(mailbox_if)
    );
    assign bind_fire = u_mailbox.bind_fire;
    assign release_fire = u_mailbox.release_fire;
    assign {cpu_claim,cpu_ack,mailbox_bus_fire,result_seq_seen,result_status_seen} =
           {u_mailbox.cpu_claim,u_mailbox.cpu_ack,u_mailbox.bus_fire,u_mailbox.result_seq_seen_q,u_mailbox.result_status_seen_q};

    wire publish_allow, publish_ready, service_cta_valid, service_cta_ready, service_rsp_ready;
    wire [31:0] service_rsp_tag;
    assign service_publish_valid = lease_claimed && !publish_sent_q && publish_allow;
    assign service_publish_fire = service_publish_valid && publish_ready;
    assign service_cta_fire = service_cta_valid && service_cta_ready;
    assign service_rsp_fire = service_rsp_valid && service_rsp_ready;
    VX_dxa_v2_guarded_cta_txbar_bridge #(.TAG_WIDTH(32), .BAR_SLOT(RESERVED_SLOT)) u_txbar_bridge (
        .clk, .reset,
        .bind_valid(core_launch_fire), .bind_ready(txbar_bind_ready), .bind_epoch(pending_seq_q),
        .bind_bar_addr(RESERVED_SLOT), .bind_wid(NW_WIDTH'(0)), .bind_phase(pending_phase_q),
        .bind_expected_bytes((`VX_CFG_LMEM_LOG_SIZE+1)'(8)),
        .wctl_if(core_to_p59[0]), .shared_if(p59_to_core[0]), .txbar_if(p59_to_core_txbar),
        .publish_allow, .publish_valid(service_publish_valid), .publish_fire(service_publish_fire), .publish_tag(lease_seq),
        .cta_valid(service_cta_valid), .cta_ready(service_cta_ready), .cta_tag(service_cta_tag),
        .cta_outcome(service_cta_outcome), .cta_bytes(service_cta_bytes),
        .terminal_valid(service_rsp_valid), .terminal_ready(service_rsp_ready), .terminal_tag(service_rsp_tag),
        .terminal_publish_status(rsp_publish_status), .terminal_publish_committed_bytes(rsp_publish_committed_bytes),
        .terminal_fetch_valid(rsp_fetch_valid), .terminal_fetch_status(rsp_fetch_status),
        .terminal_fetch_meta_beats(rsp_fetch_meta_beats), .terminal_fetch_corrected(rsp_fetch_corrected),
        .terminal_child_valid(rsp_child_valid), .terminal_agg_cta_mask(rsp_agg_cta_mask),
        .terminal_agg_notified_mask(rsp_agg_notified_mask), .terminal_agg_outcome(rsp_agg_outcome),
        .terminal_agg_status(rsp_agg_status), .terminal_agg_codec_status(rsp_agg_codec_status),
        .terminal_agg_bytes(rsp_agg_bytes), .terminal_lease_protocol_fault(rsp_lease_protocol_fault),
        .result_valid, .result_ready, .result_epoch(result_seq), .result_status, .result_bytes(bridge_result_bytes),
        .result_transport_valid(result_transport), .txbar_allow, .owner_drained, .lease_active(txbar_lease),
        .lease_epoch(txbar_epoch), .lease_phase(txbar_phase), .expect_applied, .arrive_applied, .wait_applied,
        .txbar_applied, .quarantined(txbar_quarantined), .protocol_fault(bridge_fault)
    );
    assign bridge_bind_fire = u_txbar_bridge.bind_fire;
    assign {txbar_offer,txbar_done,txbar_slot} =
           {p59_to_core_txbar.valid,p59_to_core_txbar.data.is_done,p59_to_core_txbar.data.addr};
    assign txbar_fire = txbar_offer && p59_to_core_txbar.ready;
    wire stock_is_bar = p59_to_core[0].req_data.kind == WSH_BAR;
    assign stock_bar_fire = p59_to_core[0].req_valid && p59_to_core[0].req_ready && stock_is_bar;
    assign stock_bar_expect = p59_to_core[0].req_data.bar.is_event;
    assign stock_bar_arrive = p59_to_core[0].req_data.bar.is_arrive;
    assign stock_bar_wait = !stock_bar_expect && !stock_bar_arrive;
    assign {stock_bar_rsp_valid,stock_bar_rsp_phase} = {p59_to_core[0].rsp_valid,p59_to_core[0].rsp_phase};
    assign {stock_bar_slot,stock_bar_wid,stock_bar_size_m1,stock_bar_phase} =
           {p59_to_core[0].req_data.bar_addr,p59_to_core[0].req_data.wid,
            p59_to_core[0].req_data.bar.size_m1,p59_to_core[0].req_data.bar.phase};
    assign stock_store_valid = u_core.scheduler.warp_shared_unit.bar_unit.store_state_write;
    assign stock_store_slot = u_core.scheduler.warp_shared_unit.bar_unit.store_waddr;
    assign stock_store_event = u_core.scheduler.warp_shared_unit.bar_unit.req_data.is_event;
    assign stock_store_arrive = u_core.scheduler.warp_shared_unit.bar_unit.req_data.is_arrive;
    assign stock_store_direction = u_core.scheduler.warp_shared_unit.bar_unit.req_data.phase;
    assign stock_old_phase = u_core.scheduler.warp_shared_unit.bar_unit.phase_r;
    assign stock_new_phase = u_core.scheduler.warp_shared_unit.bar_unit.phase_n;
    assign stock_old_debt = 16'(u_core.scheduler.warp_shared_unit.bar_unit.events_r);
    assign stock_new_debt = 16'(u_core.scheduler.warp_shared_unit.bar_unit.events_n);
    assign stock_old_waiters = u_core.scheduler.warp_shared_unit.bar_unit.mask_r;
    assign stock_new_waiters = u_core.scheduler.warp_shared_unit.bar_unit.mask_n;
    assign {stock_unlock,stock_unlock_mask,scheduler_active,scheduler_stalled} =
           {u_core.scheduler.bar_unlock_valid,u_core.scheduler.bar_unlock_mask,
            u_core.scheduler.active_warps,u_core.scheduler.stalled_warps};

    logic provider_fault_q;
    assign provider_protocol_fault = provider_fault_q;
    always_ff @(posedge clk) begin
        if (reset) begin
            lease_q <= 1'b0;
            claimed_q <= 1'b0;
            acked_q <= 1'b0;
            receipt_q <= 1'b0;
            publish_sent_q <= 1'b0;
            status_q <= '0;
            bytes_q <= '0;
            selected_event_q <= 1'b0;
            selected_outcome_q <= '0;
            selected_bytes_q <= '0;
            provider_fault_q <= 1'b0;
        end else if (core_launch_fire) begin
            lease_q <= 1'b1;
            claimed_q <= 1'b0;
            acked_q <= 1'b0;
            receipt_q <= 1'b0;
            publish_sent_q <= 1'b0;
            status_q <= '0;
            bytes_q <= '0;
            selected_event_q <= 1'b0;
            selected_outcome_q <= '0;
            selected_bytes_q <= '0;
        end else begin
            if (claim_fire)
                claimed_q <= 1'b1;
            if (service_publish_fire)
                publish_sent_q <= 1'b1;
            if (service_cta_fire) begin
                selected_event_q <= 1'b1;
                selected_outcome_q <= service_cta_outcome;
                selected_bytes_q <= service_cta_bytes;
            end
            if (result_fire) begin
                status_q <= result_status;
                bytes_q <= result_bytes;
            end
            if (ack_fire)
                acked_q <= 1'b1;
            if (release_fire)
                receipt_q <= 1'b1;
            if (rsp_valid && rsp_ready)
                lease_q <= 1'b0;
            if ((service_cta_fire && (selected_event_q || service_cta_tag != lease_seq))
                || (result_fire && (!result_transport || result_seq != lease_seq))
                || (ack_fire && (acked_q || ack_seq != lease_seq || ack_status != status_q || ack_bytes != bytes_q)))
                provider_fault_q <= 1'b1;
        end
    end

    wire grant_valid, grant_child;
    wire [31:0] grant_tag, grant_desc;
    wire [`VX_CFG_LMEM_LOG_SIZE-1:0] grant_lmem;
    wire [`VX_CFG_LMEM_LOG_SIZE:0] grant_lmem_base, grant_lmem_end;
    wire grant_mask;
    VX_dxa_v2_guarded_descriptor_service #(
        .ADDR_WIDTH(32), .LMEM_ADDR_WIDTH(`VX_CFG_LMEM_LOG_SIZE), .DIM_WIDTH(8), .NUM_CTA(1),
        .TAG_WIDTH(32), .GUARD_TAG_WIDTH(8), .LMEM_ENDPOINT_ROWS(`VX_CFG_LMEM_SIZE/32), .DE_HISTORY_BYTES(512)
    ) u_service (
        .clk, .reset, .publish_valid(service_publish_valid), .publish_ready, .publish_tag(lease_seq),
        .publish_desc_addr(32'h180), .publish_desc_window_base(32'h180), .publish_desc_window_end(32'h200),
        .publish_payload_window_base(payload_base_q), .publish_payload_window_end(payload_end_q),
        .publish_lmem_base('0), .publish_lmem_window_base('0), .publish_lmem_window_end((`VX_CFG_LMEM_LOG_SIZE+1)'(32)),
        .publish_cta_mask(1'b1), .publish_rank(3'd1), .publish_elem_log2(2'd2), .publish_source_base(source_q),
        .publish_shape(40'd2), .publish_extent(40'd2), .publish_origin('0), .publish_strides(160'd4),
        .publish_expected_bytes((`VX_CFG_LMEM_LOG_SIZE+1)'(8)), .publish_oob_fill('0), .publish_swizzle('0),
        .publish_im2col(1'b0), .publish_batch('0), .publish_step('0), .publish_dilation('0), .publish_pad('0),
        .publish_decompress(1'b0), .publish_codec('0), .publish_input_bytes('0),
        .publish_terminal_allow(1'b1), .aggregate_terminal_allow(1'b1),
        .dma_bus_if(service_dma_if), .cta_valid(service_cta_valid), .cta_ready(service_cta_ready),
        .cta_tag(service_cta_tag), .cta_outcome(service_cta_outcome), .cta_bytes(service_cta_bytes),
        .rsp_valid(service_rsp_valid), .rsp_ready(service_rsp_ready), .rsp_tag(service_rsp_tag),
        .rsp_publish_status, .rsp_publish_committed_bytes, .rsp_fetch_valid, .rsp_fetch_status,
        .rsp_fetch_meta_beats, .rsp_fetch_corrected, .rsp_child_valid, .rsp_agg_cta_mask, .rsp_agg_notified_mask,
        .rsp_agg_outcome, .rsp_agg_status, .rsp_agg_codec_status, .rsp_agg_bytes, .rsp_lease_protocol_fault,
        .lease_valid(grant_valid), .lease_tag(grant_tag), .lease_desc_addr(grant_desc),
        .lease_payload_window_base(service_payload_base), .lease_payload_window_end(service_payload_end),
        .lease_lmem_base(grant_lmem), .lease_lmem_window_base(grant_lmem_base),
        .lease_lmem_window_end(grant_lmem_end), .lease_cta_mask(grant_mask), .lease_child_admitted(grant_child),
        .lease_protocol_fault(service_lease_protocol_fault), .publish_protocol_fault(publish_fault),
        .fetch_protocol_fault(fetch_fault), .payload_guard_protocol_fault(payload_fault),
        .receiver_protocol_fault(receiver_fault), .dispatch_protocol_fault(dispatch_fault),
        .payload_hbm_corrected_pulse(corrected),
        .publish_guard_req_valid(guard_req_valid[0]), .publish_guard_req_ready(guard_req_ready[0]),
        .publish_guard_req_op(p_req_op[0]), .publish_guard_req_beat(p_req_beat[0]),
        .publish_guard_req_tag(p_req_tag[0]), .publish_guard_req_data(p_req_data[0]),
        .publish_guard_req_strobe(p_req_strobe[0]), .publish_guard_rsp_valid(guard_rsp_valid[0]),
        .publish_guard_rsp_ready(guard_rsp_ready[0]), .publish_guard_rsp_op(p_rsp_op[0]),
        .publish_guard_rsp_tag(p_rsp_tag[0]), .publish_guard_rsp_data(p_rsp_data[0]),
        .publish_guard_rsp_corrected(guard_rsp_corrected[0]), .publish_guard_rsp_error(guard_rsp_error[0]),
        .fetch_guard_req_valid(guard_req_valid[1]), .fetch_guard_req_ready(guard_req_ready[1]),
        .fetch_guard_req_op(p_req_op[1]), .fetch_guard_req_beat(p_req_beat[1]),
        .fetch_guard_req_tag(p_req_tag[1]), .fetch_guard_req_data(p_req_data[1]),
        .fetch_guard_req_strobe(p_req_strobe[1]), .fetch_guard_rsp_valid(guard_rsp_valid[1]),
        .fetch_guard_rsp_ready(guard_rsp_ready[1]), .fetch_guard_rsp_op(p_rsp_op[1]),
        .fetch_guard_rsp_tag(p_rsp_tag[1]), .fetch_guard_rsp_data(p_rsp_data[1]),
        .fetch_guard_rsp_corrected(guard_rsp_corrected[1]), .fetch_guard_rsp_error(guard_rsp_error[1]),
        .payload_guard_req_valid(guard_req_valid[2]), .payload_guard_req_ready(guard_req_ready[2]),
        .payload_guard_req_op(p_req_op[2]), .payload_guard_req_beat(p_req_beat[2]),
        .payload_guard_req_tag(p_req_tag[2]), .payload_guard_req_data(p_req_data[2]),
        .payload_guard_req_strobe(p_req_strobe[2]), .payload_guard_rsp_valid(guard_rsp_valid[2]),
        .payload_guard_rsp_ready(guard_rsp_ready[2]), .payload_guard_rsp_op(p_rsp_op[2]),
        .payload_guard_rsp_tag(p_rsp_tag[2]), .payload_guard_rsp_data(p_rsp_data[2]),
        .payload_guard_rsp_corrected(guard_rsp_corrected[2]), .payload_guard_rsp_error(guard_rsp_error[2])
    );
    assign wrong_grant = grant_valid && (grant_tag != lease_seq || grant_desc != 32'h180
                                  || grant_lmem != 0 || grant_lmem_base != 0 || grant_lmem_end != 32 || !grant_mask
                                  || (grant_child && !publish_sent_q));
    assign service_launch_valid = u_service.cta_cmd_valid;
    assign service_launch_fire = u_service.dxa_cmd_fire;
    assign service_launch_tag = u_service.dxa_cmd_tag;
    assign service_source_base = u_service.dxa_cmd_source_base;
    assign service_agg_valid = u_service.agg_valid;
    assign service_agg_fire = u_service.agg_fire;
    assign service_commit_fire = u_service.u_cta.row_commit_valid && u_service.u_cta.row_commit_ready;
    assign service_commit_error = u_service.u_cta.row_commit_error;
    assign src_req_valid = u_service.u_cta.u_hbm.gmem_req_valid;
    assign src_req_ready = u_service.u_cta.u_hbm.gmem_req_ready;
    assign src_req_addr = u_service.u_cta.u_hbm.gmem_req_addr;
    assign src_req_size = u_service.u_cta.u_hbm.gmem_req_size;
    assign src_rsp_valid = u_service.u_cta.u_hbm.gmem_rsp_valid;
    assign src_rsp_ready = u_service.u_cta.u_hbm.gmem_rsp_ready;
    assign src_rsp_error = u_service.u_cta.u_hbm.gmem_rsp_error;
    assign src_rsp_corrected = u_service.u_cta.u_hbm.gmem_rsp_corrected;
    assign src_rsp_data = u_service.u_cta.u_hbm.gmem_rsp_data;
endmodule
