// SPDX-License-Identifier: Apache-2.0
// Opt-in single-core test binding. The stock KMU, RV64 decoder/LSU, and
// core LMEM/SRAM are live. Only instruction memory, one passive posted-SD
// sink, and the typed provider are driven by the verification transactors.
`include "VX_define.vh"

module tb_dxa_v2_rv64_cta_mailbox_top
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

    output wire claim_valid,
    input  wire claim_ready,
    output wire [31:0] claim_seq,
    input  wire result_valid,
    output wire result_ready,
    input  wire [31:0] result_seq,
    input  wire [7:0] result_status,
    input  wire [31:0] result_bytes,
    output wire ack_valid,
    input  wire ack_ready,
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
    output wire bank_fire, bank_write,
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
    logic pending_launch_q, saw_core_busy_q;
    logic [31:0] pending_seq_q;
    assign launch_ready = !reset && launch_seq != 0 && !pending_launch_q
                       && !lease_active && !kmu_busy && !core_busy && !lsu_busy;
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

    VX_kmu #(.INSTANCE_ID("p53-kmu")) u_kmu (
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
    assign dma_if.req_valid = dma_valid;
    assign dma_if.req_data.rw = dma_write;
    assign dma_if.req_data.addr = DXA_LMEM_ADDR_W'(dma_row);
    assign dma_if.req_data.tag = DXA_LMEM_OUT_TAG_W'(dma_tag);
    assign dma_if.req_data.byteen = dma_strb;
    assign dma_if.req_data.data = dma_data;
    assign dma_if.req_data.attr = '0; // test writes, no invented txbar completion
    assign dma_ready = dma_if.req_ready;
    assign dma_if.rsp_ready = dma_rsp_ready;
    assign dma_rsp_valid = dma_if.rsp_valid;
    assign dma_rsp_tag = 8'(dma_if.rsp_data.tag);
    assign dma_rsp_data = dma_if.rsp_data.data;

    VX_gbar_bus_if gbar_if();
    assign gbar_if.req_ready = 1'b1;
    assign gbar_if.rsp_valid = 1'b0;
    assign gbar_if.rsp_data = '0;
    assign gbar_req_valid = gbar_if.req_valid;
    `UNUSED_VAR ({gbar_if.req_data, gbar_if.rsp_ready})

    wire [`VX_CFG_NUM_LSU_BLOCKS-1:0] core_lsu_busy;
    assign lsu_busy = |core_lsu_busy;
    VX_core #(.INSTANCE_ID("p53-rv64-core")) u_core (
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
                   && !local_req_valid && !local_rsp_valid && !dma_valid && !dma_rsp_valid;
    logic drain_safe_q;
    always_ff @(posedge clk) begin
        if (reset)
            drain_safe_q <= 1'b0;
        else
            drain_safe_q <= drain_safe;
    end
    assign owner_drained = drain_safe && drain_safe_q;

    VX_dxa_v2_rv64_cta_mailbox #(
        .BYTE_ADDR_WIDTH(`VX_CFG_MEM_ADDR_WIDTH), .BUS_DATA_BYTES(DCACHE_WORD_SIZE),
        .BUS_TAG_BITS(D_JOIN_TAG_BITS), .MMIO_BASE(`VX_CFG_MEM_ADDR_WIDTH'(MAILBOX_BASE))
    ) u_mailbox (
        .clk(clk), .reset(reset),
        .bind_valid(pending_launch_q && kmu_source.valid && kmu_core.ready),
        .bind_ready(mailbox_bind_ready), .bind_seq(pending_seq_q),
        .claim_valid(claim_valid), .claim_ready(claim_ready), .claim_seq(claim_seq),
        .result_valid(result_valid), .result_ready(result_ready), .result_seq(result_seq),
        .result_status(result_status), .result_bytes(result_bytes),
        .ack_valid(ack_valid), .ack_ready(ack_ready), .ack_seq(ack_seq),
        .ack_status(ack_status), .ack_bytes(ack_bytes), .owner_drained(owner_drained),
        .lease_active(lease_active), .lease_seq(lease_seq), .protocol_fault(protocol_fault),
        .lsu_bus_if(mailbox_if)
    );
    assign bind_fire = u_mailbox.bind_fire;
    assign release_fire = u_mailbox.release_fire;
    assign claim_fire = u_mailbox.claim_fire;
    assign result_fire = u_mailbox.result_fire;
    assign ack_fire = u_mailbox.ack_fire;
    assign cpu_claim = u_mailbox.cpu_claim;
    assign cpu_ack = u_mailbox.cpu_ack;
    assign result_seq_seen = u_mailbox.result_seq_seen_q;
    assign result_status_seen = u_mailbox.result_status_seen_q;
    assign mailbox_bus_fire = u_mailbox.bus_fire;
endmodule
