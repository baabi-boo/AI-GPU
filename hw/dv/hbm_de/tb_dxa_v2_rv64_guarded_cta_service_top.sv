// SPDX-License-Identifier: Apache-2.0
// Opt-in single-core test binding. Stock KMU/Core and the real guarded
// descriptor/CTA service share only the selected stock LMEM DMA port.
// Code, posted output sink and encoded PHY backing have separate models.
`include "VX_define.vh"

module tb_dxa_v2_rv64_guarded_cta_service_top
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
    output wire dxa_req_valid, gbar_req_valid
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

    wire mailbox_bind_ready;
    logic pending_launch_q, saw_core_busy_q, probe_read_pending_q;
    logic [31:0] pending_seq_q;
    assign launch_ready = !reset && launch_seq != 0 && !pending_launch_q
                       && !lease_active && !kmu_busy && !core_busy && !lsu_busy
                       && !dma_valid && !probe_read_pending_q;
    assign launch_start_fire = launch_valid && launch_ready;
    assign kmu_source.ready = pending_launch_q && mailbox_bind_ready && kmu_core.ready;
    assign kmu_core.valid = pending_launch_q && mailbox_bind_ready && kmu_source.valid;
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
            saw_core_busy_q <= 1'b0;
        end else begin
            if (launch_start_fire) begin
                pending_launch_q <= 1'b1;
                pending_seq_q <= launch_seq;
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
    VX_core #(.INSTANCE_ID("p54-rv64-core")) u_core (
        .clk(clk), .reset(reset), .core_id(CORE_ID_WIDTH'(0)),
        .dcr_bus_if(dcr_if), .dcache_bus_if(d_bus), .icache_bus_if(i_bus),
        .dcache_path_drained(!d_debt_q),
        .dxa_req_bus_if(dxa_if), .dxa_lmem_bus_if(dma_if),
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
    assign owner_drained = drain_safe && drain_safe_q;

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

    wire service_lease_protocol_fault, publish_fault, fetch_fault, payload_fault;
    wire receiver_fault, dispatch_fault, corrected;
    assign service_protocol_fault = service_lease_protocol_fault || publish_fault || fetch_fault
                                 || payload_fault || receiver_fault || dispatch_fault || corrected;

    VX_dxa_v2_rv64_guarded_cta_service #(
        .BYTE_ADDR_WIDTH(`VX_CFG_MEM_ADDR_WIDTH), .BUS_DATA_BYTES(DCACHE_WORD_SIZE),
        .BUS_TAG_BITS(D_JOIN_TAG_BITS), .MMIO_BASE(`VX_CFG_MEM_ADDR_WIDTH'(MAILBOX_BASE)),
        .ADDR_WIDTH(32), .LMEM_ADDR_WIDTH(`VX_CFG_LMEM_LOG_SIZE), .DIM_WIDTH(8),
        .GUARD_TAG_WIDTH(8), .LMEM_ENDPOINT_ROWS(`VX_CFG_LMEM_SIZE/32), .DE_HISTORY_BYTES(512)
    ) u_dut (
        .clk, .reset,
        .bind_valid(pending_launch_q && kmu_source.valid && kmu_core.ready),
        .bind_ready(mailbox_bind_ready), .bind_seq(pending_seq_q),
        .bind_desc_addr(32'h180), .bind_desc_window_base(32'h180), .bind_desc_window_end(32'h200),
        .bind_payload_window_base(launch_payload_base), .bind_payload_window_end(launch_payload_end),
        .bind_lmem_base('0), .bind_lmem_window_base('0), .bind_lmem_window_end(15'h20),
        .bind_rank(3'd1), .bind_elem_log2(2'd2), .bind_source_base(launch_source_base),
        .bind_shape(40'h2), .bind_extent(40'h2), .bind_origin('0), .bind_strides(160'h4),
        .bind_expected_bytes(15'd8), .bind_oob_fill('0), .bind_swizzle('0),
        .bind_im2col(1'b0), .bind_batch('0), .bind_step('0), .bind_dilation('0), .bind_pad('0),
        .bind_decompress(1'b0), .bind_codec('0), .bind_input_bytes('0),
        .lsu_bus_if(mailbox_if), .dma_bus_if(service_dma_if),
        .owner_drained, .program_ack_allow,
        .lease_active, .lease_seq, .lease_claimed, .lease_program_acked,
        .rsp_valid, .rsp_ready, .rsp_seq, .rsp_status, .rsp_bytes,
        .rsp_publish_status, .rsp_publish_committed_bytes,
        .rsp_fetch_valid, .rsp_fetch_status, .rsp_fetch_meta_beats, .rsp_fetch_corrected, .rsp_child_valid,
        .rsp_agg_cta_mask, .rsp_agg_notified_mask, .rsp_agg_outcome, .rsp_agg_status,
        .rsp_agg_codec_status, .rsp_agg_bytes, .rsp_lease_protocol_fault,
        .rsp_cta_valid, .rsp_cta_outcome, .rsp_cta_bytes,
        .guard_req_valid, .guard_req_ready, .guard_req_op(p_req_op), .guard_req_beat(p_req_beat),
        .guard_req_tag(p_req_tag), .guard_req_data(p_req_data), .guard_req_strobe(p_req_strobe),
        .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op(p_rsp_op), .guard_rsp_tag(p_rsp_tag),
        .guard_rsp_data(p_rsp_data), .guard_rsp_corrected, .guard_rsp_error,
        .mailbox_protocol_fault(protocol_fault), .provider_protocol_fault, .service_lease_protocol_fault,
        .publish_protocol_fault(publish_fault), .fetch_protocol_fault(fetch_fault),
        .payload_guard_protocol_fault(payload_fault), .receiver_protocol_fault(receiver_fault),
        .dispatch_protocol_fault(dispatch_fault), .payload_hbm_corrected_pulse(corrected)
    );

    assign bind_fire = u_dut.bind_fire;
    assign release_fire = u_dut.u_mailbox.release_fire;
    assign mailbox_lease_active = u_dut.mailbox_lease_active;
    assign {claim_valid,claim_ready,claim_seq,claim_fire} =
        {u_dut.u_mailbox.claim_valid,u_dut.u_mailbox.claim_ready,u_dut.u_mailbox.claim_seq,u_dut.claim_fire};
    assign {result_valid,result_ready,result_seq,result_status,result_bytes,result_fire} =
        {u_dut.u_mailbox.result_valid,u_dut.u_mailbox.result_ready,u_dut.u_mailbox.result_seq,
         u_dut.u_mailbox.result_status,u_dut.u_mailbox.result_bytes,u_dut.mailbox_result_fire};
    assign {ack_valid,ack_ready,ack_seq,ack_status,ack_bytes,ack_fire} =
        {u_dut.program_ack_valid,u_dut.u_mailbox.ack_ready,u_dut.u_mailbox.ack_seq,
         u_dut.u_mailbox.ack_status,u_dut.u_mailbox.ack_bytes,u_dut.program_ack_fire};
    assign cpu_claim = u_dut.u_mailbox.cpu_claim;
    assign cpu_ack = u_dut.u_mailbox.cpu_ack;
    assign result_seq_seen = u_dut.u_mailbox.result_seq_seen_q;
    assign result_status_seen = u_dut.u_mailbox.result_status_seen_q;
    assign mailbox_bus_fire = u_dut.u_mailbox.bus_fire;

    assign service_publish_valid = u_dut.publish_valid;
    assign service_publish_fire = u_dut.publish_fire;
    assign service_launch_valid = u_dut.u_service.cta_cmd_valid;
    assign service_launch_fire = u_dut.u_service.dxa_cmd_fire;
    assign service_launch_tag = u_dut.u_service.dxa_cmd_tag;
    assign service_source_base = u_dut.u_service.dxa_cmd_source_base;
    assign service_payload_base = u_dut.u_service.lease_payload_window_base;
    assign service_payload_end = u_dut.u_service.lease_payload_window_end;
    assign service_rsp_valid = u_dut.u_service.rsp_valid;
    assign service_rsp_fire = u_dut.service_rsp_fire;
    assign service_agg_valid = u_dut.u_service.agg_valid;
    assign service_agg_fire = u_dut.u_service.agg_fire;
    assign service_cta_fire = u_dut.cta_fire;
    assign service_cta_tag = u_dut.u_service.cta_tag[0];
    assign service_cta_outcome = u_dut.u_service.cta_outcome[0];
    assign service_cta_bytes = u_dut.u_service.cta_bytes[0];
    assign service_commit_fire = u_dut.u_service.u_cta.row_commit_valid
                              && u_dut.u_service.u_cta.row_commit_ready;
    assign service_commit_error = u_dut.u_service.u_cta.row_commit_error;
    assign src_req_valid = u_dut.u_service.u_cta.u_hbm.gmem_req_valid;
    assign src_req_ready = u_dut.u_service.u_cta.u_hbm.gmem_req_ready;
    assign src_req_addr = u_dut.u_service.u_cta.u_hbm.gmem_req_addr;
    assign src_req_size = u_dut.u_service.u_cta.u_hbm.gmem_req_size;
    assign src_rsp_valid = u_dut.u_service.u_cta.u_hbm.gmem_rsp_valid;
    assign src_rsp_ready = u_dut.u_service.u_cta.u_hbm.gmem_rsp_ready;
    assign src_rsp_error = u_dut.u_service.u_cta.u_hbm.gmem_rsp_error;
    assign src_rsp_corrected = u_dut.u_service.u_cta.u_hbm.gmem_rsp_corrected;
    assign src_rsp_data = u_dut.u_service.u_cta.u_hbm.gmem_rsp_data;
endmodule
