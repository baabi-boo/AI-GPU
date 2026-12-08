// SPDX-License-Identifier: Apache-2.0
// Real raw LZ4 into two private stock RV64 compute islands. The middle
// endpoint is a real banked scratchpad, never selected by this service.
// Stock I/D, guarded physical media, and fixture row audits stay separate.
`include "VX_define.vh"
module tb_dxa_v2_rv64_guarded_cta_pair_lz4_top
    import VX_gpu_pkg::*;
    import VX_dxa_pkg::*;
(
    input wire clk, reset,
    input wire bind_valid,
    output wire bind_ready,
    input wire [31:0] group_tag, member_seq [2],
    input wire [31:0] source, payload_base, payload_limit, frame_bytes,
    input wire [`VX_CFG_LMEM_LOG_SIZE-1:0] destination,
    input wire [1:0] dcr_valid, kmu_start, event_allow, ack_allow, sink_ready, d_return_allow,
    input wire [VX_DCR_ADDR_WIDTH-1:0] dcr_addr,
    input wire [31:0] dcr_data,
    output wire [1:0] kmu_valid, kmu_busy, kmu_eop, kmu_fire, core_launch, launch_shape,
    output wire [63:0] kmu_param [2], kmu_pc [2], kmu_entry [2],
    output wire [31:0] kmu_lmem_size [2],
    output wire [7:0] kmu_context [2],
    output wire [1:0] core_busy, lsu_busy, owner_drained, i_debt, d_debt,
    output wire [1:0] i_valid, i_write, i_rsp_ready,
    input wire [1:0] i_ready, i_rsp_valid,
    output wire [63:0] i_addr [2], i_tag [2],
    output wire [3:0] i_strb [2],
    input wire [ICACHE_TAG_WIDTH-1:0] i_rsp_tag [2],
    input wire [31:0] i_rsp_data [2],
    output wire [1:0] d_valid, d_ready, d_write, d_mailbox, d_rsp_valid, d_rsp_ready,
    output wire [63:0] d_addr [2], d_tag [2], d_rsp_tag [2],
    output wire [31:0] d_strb [2], d_attr [2],
    output wire [255:0] d_data [2], d_rsp_data [2],
    output wire [1:0] local_valid, local_ready, local_write, local_rsp_valid, local_rsp_ready,
    output wire [3:0] local_mask [2], local_rsp_mask [2],
    output wire [15:0] local_word [2],
    output wire [7:0] local_strb [2],
    output wire [63:0] local_tag [2], local_rsp_tag [2], local_rsp_data [2],
    output wire [1:0] unused_traffic,

    input wire probe_valid, probe_write, probe_rsp_ready,
    input wire [1:0] probe_slot,
    input wire [DXA_LMEM_ADDR_W-1:0] probe_row,
    input wire [DXA_LMEM_OUT_TAG_W-1:0] probe_tag,
    input wire [255:0] probe_data,
    output wire probe_ready, probe_rsp_valid,
    output wire [7:0] probe_rsp_tag,
    output wire [255:0] probe_rsp_data,
    output wire [2:0] bank_fire, service_dma_valid, service_dma_fire, bank_write,
    output wire [15:0] bank_row [3],
    output wire [3:0] bank_wmask [3],
    output wire [31:0] bank_strb [3],
    output wire [255:0] bank_data [3],

    output wire lease_active,
    output wire [31:0] lease_seq, lease_member [2],
    output wire [1:0] lease_admitted, lease_claimed, lease_program_acked, lease_drained,
    output wire [1:0] nested_active, mailbox_fault,
    output wire [1:0] cpu_claim, cpu_ack, claim_fire, result_valid, result_ready, ack_valid, ack_ready, release_fire,
    output wire [31:0] claim_seq [2], result_seq [2], result_bytes [2], ack_seq [2], ack_bytes [2],
    output wire [7:0] result_status [2], ack_status [2],
    output wire [1:0] seen_seq, seen_status,
    output wire publish_valid, publish_fire, child_valid, child_fire,
    output wire [31:0] child_tag, child_source, child_input_bytes, child_expected_bytes,
    output wire [2:0] child_rank,
    output wire [1:0] child_elem_log2, child_codec,
    output wire child_decompress, child_im2col,
    output wire [2:0] child_mask, event_valid, event_ready,
    output wire [31:0] event_tag [3],
    output wire [1:0] event_outcome [3],
    output wire [`VX_CFG_LMEM_LOG_SIZE:0] event_bytes [3], agg_bytes [3],
    output wire agg_valid, agg_ready,
    output wire [31:0] agg_tag,
    output wire [2:0] agg_mask, agg_notified,
    output wire [1:0] agg_outcome,
    output wire [3:0] agg_status,
    output wire [2:0] agg_codec,
    output wire commit_valid, commit_ready, commit_error,
    output wire [1:0] commit_slot,
    output wire narrow_valid, narrow_ready, narrow_rsp_valid, narrow_rsp_ready, narrow_error, narrow_corrected,
    output wire [31:0] narrow_addr,
    output wire [1:0] narrow_size,
    output wire [63:0] narrow_data,
    output wire raw_req_valid, raw_req_ready, raw_input_valid, raw_input_ready,
    output wire raw_output_valid, raw_output_ready, raw_output_last,
    output wire raw_rsp_valid, raw_rsp_ready,
    output wire [1:0] raw_req_codec,
    output wire [31:0] raw_req_input_bytes, raw_req_output_bytes,
    output wire [7:0] raw_input, raw_output,
    output wire [2:0] raw_rsp_error,
    output wire engine_done_valid, engine_done_ready,
    output wire [31:0] engine_done_tag,
    output wire [2:0] engine_done_mask, engine_done_codec_status,
    output wire [3:0] engine_done_status,
    output wire [`VX_CFG_LMEM_LOG_SIZE:0] engine_done_bytes [3],
    output wire service_valid, service_ready, service_fault, provider_fault,
    output wire rsp_valid,
    input wire rsp_ready,
    output wire [31:0] rsp_seq, rsp_bytes [2],
    output wire [7:0] rsp_status, rsp_publish_committed_bytes,
    output wire [2:0] rsp_publish_status, rsp_fetch_status, rsp_agg_cta_mask, rsp_agg_notified_mask,
    output wire rsp_fetch_valid, rsp_fetch_corrected, rsp_child_valid, rsp_lease_protocol_fault,
    output wire [1:0] rsp_fetch_meta_beats, rsp_agg_outcome,
    output wire [3:0] rsp_agg_status,
    output wire [2:0] rsp_agg_codec_status, rsp_cta_valid,
    output wire [`VX_CFG_LMEM_LOG_SIZE:0] rsp_agg_bytes [3], rsp_cta_bytes [3],
    output wire [1:0] rsp_cta_outcome [3],

    output wire [2:0] guard_req_valid, guard_req_ready, guard_rsp_valid, guard_rsp_ready,
    output wire [1:0] guard_req_op [3], guard_rsp_op [3],
    output wire [24:0] guard_req_beat [3],
    output wire [7:0] guard_req_tag [3], guard_rsp_tag [3],
    output wire [511:0] guard_req_data [3], guard_rsp_data [3],
    output wire [63:0] guard_req_strobe [3],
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
    output wire [2:0] phy_cmd_op [2], phy_cmd_bank [2],
    output wire [14:0] phy_cmd_row [2],
    output wire [5:0] phy_cmd_col [2], phy_cmd_token [2],
    output wire [575:0] phy_cmd_wcode [2],
    input wire [1:0] phy_cpl_valid,
    output wire [1:0] phy_cpl_ready,
    input wire [5:0] phy_cpl_token [2],
    input wire [575:0] phy_cpl_rcode [2],
    input wire [1:0] phy_cpl_error,
    output wire [1:0] refresh_overdue, phy_protocol_fault
);
    localparam integer D_JOIN_TAG_BITS = DCACHE_TAG_WIDTH + `ARB_SEL_BITS(DCACHE_NUM_REQS, 1);
    localparam integer COUNT_W = `VX_CFG_LMEM_LOG_SIZE+1;
    localparam [63:0] MM_BASE = 64'h9000;
    `STATIC_ASSERT(`VX_CFG_XLEN == 64 && ICACHE_NUM_REQS == 1 && `VX_CFG_NUM_LSU_BLOCKS == 1
                && `VX_CFG_NUM_LSU_LANES == 4 && `VX_CFG_LMEM_NUM_BANKS == 4 && DXA_LMEM_WORD_SIZE == 32,
                ("requires the stock RV64 four-bank profile"))

    VX_kmu_bus_if real_kmu[2]();
    VX_kmu_bus_if real_core[2]();
    VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(D_JOIN_TAG_BITS)) mbox[2]();
    VX_mem_bus_if #(.DATA_SIZE(DXA_LMEM_WORD_SIZE), .TAG_WIDTH(DXA_LMEM_OUT_TAG_W),
        .ATTR_WIDTH(DXA_LMEM_ATTR_W), .ADDR_WIDTH(DXA_LMEM_ADDR_W)) service_dma[3](), physical[3]();
    wire [2:0] probe_accept, probe_return;
    wire [7:0] probe_tags [3];
    wire [255:0] probe_rows [3];
    logic [2:0] probe_owed;
    wire idle_for_audit = !reset && !lease_active && !bind_valid && kmu_busy==0 && core_busy==0 && lsu_busy==0;
    assign probe_ready = |probe_accept;
    assign probe_rsp_valid = |probe_return;
    assign probe_rsp_tag = probe_return[0] ? probe_tags[0] : probe_return[1] ? probe_tags[1] : probe_tags[2];
    assign probe_rsp_data = probe_return[0] ? probe_rows[0] : probe_return[1] ? probe_rows[1] : probe_rows[2];
    for (genvar s=0;s<3;++s) begin : g_dma
        wire select_probe = idle_for_audit && probe_owed==0 && probe_slot==2'(s);
        wire p = select_probe && probe_valid;
        assign physical[s].req_valid = service_dma[s].req_valid || p;
        assign physical[s].req_data.rw = p ? probe_write : service_dma[s].req_data.rw;
        assign physical[s].req_data.addr = p ? probe_row : service_dma[s].req_data.addr;
        assign physical[s].req_data.byteen = p ? '1 : service_dma[s].req_data.byteen;
        assign physical[s].req_data.data = p ? probe_data : service_dma[s].req_data.data;
        assign physical[s].req_data.tag = p ? probe_tag : service_dma[s].req_data.tag;
        assign physical[s].req_data.attr = p ? '0 : service_dma[s].req_data.attr;
        assign probe_accept[s] = select_probe && physical[s].req_ready;
        assign service_dma[s].req_ready = !p && !probe_owed[s] && physical[s].req_ready;
        assign service_dma_valid[s] = service_dma[s].req_valid;
        assign service_dma_fire[s] = service_dma[s].req_ready && service_dma[s].req_valid;
        assign physical[s].rsp_ready = probe_owed[s] ? probe_rsp_ready : service_dma[s].rsp_ready;
        assign service_dma[s].rsp_valid = !probe_owed[s] && physical[s].rsp_valid;
        assign service_dma[s].rsp_data = physical[s].rsp_data;
        assign probe_return[s] = probe_owed[s] && physical[s].rsp_valid;
        assign probe_rows[s] = physical[s].rsp_data.data;
        assign probe_tags[s] = 8'(physical[s].rsp_data.tag);
        always_ff @(posedge clk) begin
            if (reset) probe_owed[s] <= 1'b0;
            else if (p && physical[s].req_ready && !probe_write) probe_owed[s] <= 1'b1;
            else if (probe_return[s] && probe_rsp_ready) probe_owed[s] <= 1'b0;
        end
        assign bank_write[s] = physical[s].req_data.rw;
        assign bank_row[s] = 16'(physical[s].req_data.addr);
    end
    for (genvar i=0;i<2;++i) begin : g_island
        localparam integer SLOT = 2*i;
        VX_dcr_bus_if cfg();
        assign cfg.req_valid = dcr_valid[i] && !reset;
        assign cfg.req_data = '{rw:1'b1, addr:dcr_addr, data:dcr_data};
        `UNUSED_VAR (cfg.rsp_data)
        VX_kmu #(.INSTANCE_ID("p56-private-kmu")) u_kmu (
            .clk, .reset, .dcr_req_valid(cfg.req_valid), .dcr_req_rw(cfg.req_data.rw),
            .dcr_req_addr(cfg.req_data.addr), .dcr_req_data(cfg.req_data.data),
            .start(kmu_start[i]), .busy(kmu_busy[i]), .kmu_bus_if(real_kmu[i]));
        kmu_req_t packet;
        assign packet = kmu_req_t'(real_kmu[i].data);
        `UNUSED_VAR (packet)
        assign kmu_valid[i] = real_kmu[i].valid;
        assign kmu_eop[i] = real_kmu[i].eop;
        assign kmu_fire[i] = real_kmu[i].valid && real_kmu[i].ready;
        assign core_launch[i] = real_core[i].valid && real_core[i].ready;
        assign kmu_pc[i] = 64'(to_fullPC(packet.PC));
        assign kmu_entry[i] = 64'(to_fullPC(packet.entry));
        assign kmu_param[i] = 64'(packet.param);
        assign kmu_lmem_size[i] = 32'(packet.aligned_lmem_size);
        assign kmu_context[i] = packet.ctx_id;
        assign launch_shape[i] = real_kmu[i].kind == KMU_KIND_COMPUTE && packet.kind == KMU_KIND_COMPUTE
                && packet.args.compute.grid_dim == {3{32'd1}} && packet.args.compute.block_idx == '0
                && packet.args.compute.block_dim == {3{(CTA_TID_WIDTH+1)'(1)}}
                && packet.args.compute.block_size == (CTA_TID_WIDTH+1)'(1)
                && packet.args.compute.cluster_size == (NW_WIDTH+1)'(1) && packet.args.compute.is_first_of_cluster;
        VX_mem_bus_if #(.DATA_SIZE(ICACHE_WORD_SIZE), .TAG_WIDTH(ICACHE_TAG_WIDTH)) ib[ICACHE_NUM_REQS]();
        assign i_valid[i] = ib[0].req_valid;
        assign i_write[i] = ib[0].req_data.rw;
        assign i_addr[i] = 64'(ib[0].req_data.addr) << 2;
        assign i_tag[i] = 64'(ib[0].req_data.tag);
        assign i_strb[i] = ib[0].req_data.byteen;
        `UNUSED_VAR ({ib[0].req_data.attr, ib[0].req_data.data})
        assign ib[0].req_ready = i_ready[i];
        assign ib[0].rsp_valid = i_rsp_valid[i];
        assign ib[0].rsp_data.tag = i_rsp_tag[i];
        assign ib[0].rsp_data.data = i_rsp_data[i];
        assign i_rsp_ready[i] = ib[0].rsp_ready;
        wire i_recv = ib[0].rsp_valid && ib[0].rsp_ready;
        wire i_issue = ib[0].req_valid && ib[0].req_ready;
        logic ir_q, dr_q, saw_q, quiet_q;
        always_ff @(posedge clk) begin
            if (reset) ir_q <= 1'b0;
            else if (i_issue != i_recv) ir_q <= i_issue;
        end
        assign i_debt[i] = ir_q;
        VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(DCACHE_TAG_WIDTH)) db[DCACHE_NUM_REQS]();
        VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(D_JOIN_TAG_BITS)) joined[1]();
        VX_mem_bus_arb #(.NUM_INPUTS(DCACHE_NUM_REQS), .NUM_OUTPUTS(1), .DATA_SIZE(DCACHE_WORD_SIZE),
            .TAG_WIDTH(DCACHE_TAG_WIDTH), .REQ_OUT_BUF(0), .RSP_OUT_BUF(0)) u_d_join
            (.clk, .reset, .bus_in_if(db), .bus_out_if(joined));
        assign d_valid[i] = joined[0].req_valid;
        assign d_ready[i] = joined[0].req_ready;
        assign d_write[i] = joined[0].req_data.rw;
        assign d_addr[i] = 64'(joined[0].req_data.addr) << $clog2(DCACHE_WORD_SIZE);
        assign d_tag[i] = 64'(joined[0].req_data.tag);
        assign d_strb[i] = 32'(joined[0].req_data.byteen);
        assign d_attr[i] = 32'(joined[0].req_data.attr);
        assign d_data[i] = 256'(joined[0].req_data.data);
        assign d_mailbox[i] = d_addr[i][63:8]==MM_BASE[63:8];
        assign mbox[i].req_data = joined[0].req_data;
        assign mbox[i].req_valid = d_valid[i] && d_mailbox[i];
        assign joined[0].req_ready = d_mailbox[i] ? mbox[i].req_ready : d_write[i] && sink_ready[i];
        assign joined[0].rsp_valid = mbox[i].rsp_valid && d_return_allow[i];
        assign joined[0].rsp_data = mbox[i].rsp_data;
        assign mbox[i].rsp_ready = joined[0].rsp_ready && d_return_allow[i];
        assign d_rsp_valid[i] = mbox[i].rsp_valid;
        assign d_rsp_ready[i] = mbox[i].rsp_ready;
        assign d_rsp_tag[i] = 64'(mbox[i].rsp_data.tag);
        assign d_rsp_data[i] = 256'(mbox[i].rsp_data.data);
        wire d_issue = d_ready[i] && d_valid[i] && !d_write[i];
        wire d_recv = d_rsp_valid[i] && d_rsp_ready[i];
        always_ff @(posedge clk) begin
            if (reset) dr_q <= 1'b0;
            else if (d_issue || d_recv) dr_q <= !d_recv;
        end
        assign d_debt[i] = dr_q;

        VX_gbar_bus_if gbar();
        assign gbar.req_ready = 1'b1;
        assign gbar.rsp_valid = 1'b0;
        assign gbar.rsp_data = '0;
        `UNUSED_VAR ({gbar.req_data, gbar.rsp_ready})
        VX_dxa_req_bus_if dx();
        assign dx.req_ready = 1'b1;
        `UNUSED_VAR (dx.req_data)
        assign unused_traffic[i] = gbar.req_valid || dx.req_valid || cfg.rsp_valid;
        wire [`VX_CFG_NUM_LSU_BLOCKS-1:0] blocks_busy;
        assign lsu_busy[i] = |blocks_busy;
        VX_core #(.INSTANCE_ID("p56-private-core")) u_core (
            .clk, .reset, .core_id(CORE_ID_WIDTH'(0)), .dcr_bus_if(cfg), .icache_bus_if(ib), .dcache_bus_if(db),
            .dcache_path_drained(!dr_q), .dxa_req_bus_if(dx), .dxa_lmem_bus_if(physical[SLOT]),
            .lsu_busy(blocks_busy), .busy(core_busy[i]), .kmu_bus_if(real_core[i]), .gbar_bus_if(gbar));
        assign bank_fire[SLOT] = u_core.mem_unit.lmem_unit.dma_fire;
        assign local_valid[i] = u_core.lsu_lmem_if[0].req_valid;
        assign local_ready[i] = u_core.lsu_lmem_if[0].req_ready;
        assign local_write[i] = u_core.lsu_lmem_if[0].req_data.rw;
        assign local_mask[i] = u_core.lsu_lmem_if[0].req_data.mask;
        assign local_word[i] = 16'(u_core.lsu_lmem_if[0].req_data.addr[0]);
        assign local_tag[i] = 64'(u_core.lsu_lmem_if[0].req_data.tag);
        assign local_strb[i] = u_core.lsu_lmem_if[0].req_data.byteen[0];
        assign local_rsp_valid[i] = u_core.lsu_lmem_if[0].rsp_valid;
        assign local_rsp_ready[i] = u_core.lsu_lmem_if[0].rsp_ready;
        assign local_rsp_mask[i] = u_core.lsu_lmem_if[0].rsp_data.mask;
        assign local_rsp_tag[i] = 64'(u_core.lsu_lmem_if[0].rsp_data.tag);
        assign local_rsp_data[i] = u_core.lsu_lmem_if[0].rsp_data.data[0];
        for (genvar b=0;b<4;++b) begin : g_bank
            assign bank_wmask[SLOT][b] = u_core.mem_unit.lmem_unit.g_data_store[b].sram_write;
            assign bank_strb[SLOT][8*b+:8] = u_core.mem_unit.lmem_unit.g_data_store[b].bank_sram_wren;
            assign bank_data[SLOT][64*b+:64] = u_core.mem_unit.lmem_unit.g_data_store[b].bank_sram_wdata;
        end
        wire quiet_now = nested_active[i] && saw_q && !core_busy[i] && !lsu_busy[i] && !kmu_busy[i]
                && !ir_q && !dr_q && !i_valid[i] && !i_rsp_valid[i] && !d_valid[i] && !d_rsp_valid[i]
                && !local_valid[i] && !local_rsp_valid[i] && !physical[SLOT].req_valid && !physical[SLOT].rsp_valid;
        always_ff @(posedge clk) begin
            if (reset) begin saw_q<=1'b0; quiet_q<=1'b0; end
            else begin
                if (core_launch[i]) saw_q<=1'b0;
                else if (nested_active[i] && core_busy[i]) saw_q<=1'b1;
                quiet_q<=quiet_now;
            end
        end
        assign owner_drained[i] = quiet_now && quiet_q;
    end
    // No global core is needed to audit the physical inactivity of slot 1.
    localparam integer QUIET_A = $clog2(`VX_CFG_LMEM_SIZE/8);
    VX_lsu_mem_if #(.NUM_LANES(4), .DATA_SIZE(8), .TAG_WIDTH(8), .ADDR_WIDTH(QUIET_A)) quiet_lsu[1]();
    assign quiet_lsu[0].req_valid = 1'b0;
    assign quiet_lsu[0].req_data = '0;
    assign quiet_lsu[0].rsp_ready = 1'b1;
    `UNUSED_VAR ({quiet_lsu[0].req_ready,quiet_lsu[0].rsp_valid,quiet_lsu[0].rsp_data})
    VX_lmem_unit #(.INSTANCE_ID("p56-unselected"),.SIZE(`VX_CFG_LMEM_SIZE),.NUM_BLOCKS(1),.NUM_LANES(4),
        .NUM_BANKS(4),.WORD_SIZE(8),.ADDR_WIDTH(QUIET_A),.TAG_WIDTH(8),.DMA_ENABLE(1),
        .DMA_TAG_WIDTH(DXA_LMEM_OUT_TAG_W),.AMO_ENABLE(0)) u_quiet (.clk,.reset,
`ifdef PERF_ENABLE
        `UNUSED_PIN (lmem_perf),
`endif
        .lsu_mem_if(quiet_lsu),.dma_bus_if(physical[1]));
    assign bank_fire[1] = u_quiet.dma_fire;
    for (genvar b=0;b<4;++b) begin : g_quiet_bank
        assign bank_wmask[1][b] = u_quiet.g_data_store[b].sram_write;
        assign bank_strb[1][b*8+:8] = u_quiet.g_data_store[b].bank_sram_wren;
        assign bank_data[1][b*64+:64] = u_quiet.g_data_store[b].bank_sram_wdata;
    end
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

    wire [1:0][31:0] members_p, result_p, lease_p;
    wire [2:0][COUNT_W-1:0] summary_p, counts_p;
    wire [2:0][1:0] outcomes_p;
    wire lease_fault, publish_fault, fetch_fault, payload_fault, recv_fault, dispatch_fault, corrected;
    assign service_fault = lease_fault || publish_fault || fetch_fault || payload_fault || recv_fault
                        || dispatch_fault || corrected;
    VX_dxa_v2_rv64_guarded_cta_pair_service #(
        .BYTE_ADDR_WIDTH(`VX_CFG_MEM_ADDR_WIDTH), .BUS_DATA_BYTES(DCACHE_WORD_SIZE),
        .BUS_TAG_BITS(D_JOIN_TAG_BITS), .MMIO_BASE(`VX_CFG_MEM_ADDR_WIDTH'(MM_BASE)),
        .ADDR_WIDTH(32), .LMEM_ADDR_WIDTH(`VX_CFG_LMEM_LOG_SIZE), .DIM_WIDTH(8),
        .GUARD_TAG_WIDTH(8), .LMEM_ENDPOINT_ROWS(`VX_CFG_LMEM_SIZE/32), .DE_HISTORY_BYTES(512)
    ) u_pair (
        .clk, .reset, .bind_valid, .bind_ready, .bind_tag(group_tag), .bind_seq(members_p),
        .bind_desc_addr(32'h600), .bind_desc_window_base(32'h600), .bind_desc_window_end(32'h680),
        .bind_payload_window_base(payload_base), .bind_payload_window_end(payload_limit),
        .bind_lmem_base(destination), .bind_lmem_window_base({1'b0,destination}),
        .bind_lmem_window_end({1'b0,destination}+COUNT_W'(64)),
        .bind_rank(3'd1), .bind_elem_log2(2'd3), .bind_source_base(source),
        .bind_shape('0), .bind_extent(40'h6), .bind_origin('0), .bind_strides('0),
        .bind_expected_bytes(COUNT_W'(48)), .bind_oob_fill('0), .bind_swizzle('0), .bind_im2col(1'b0),
        .bind_batch('0), .bind_step('0), .bind_dilation('0), .bind_pad('0),
        .bind_decompress(1'b1), .bind_codec(2'd0), .bind_input_bytes(frame_bytes),
        .kmu_in_if(real_kmu), .kmu_out_if(real_core), .lsu_bus_if(mbox), .dma_bus_if(service_dma),
        .owner_drained, .program_ack_allow(ack_allow), .cta_event_allow(event_allow),
        .lease_active, .lease_seq, .lease_member_seq(lease_p),
        .lease_admitted, .lease_claimed, .lease_program_acked, .lease_drained,
        .rsp_valid, .rsp_ready, .rsp_seq, .rsp_status, .rsp_bytes(result_p),
        .rsp_publish_status, .rsp_publish_committed_bytes, .rsp_fetch_valid, .rsp_fetch_status,
        .rsp_fetch_meta_beats, .rsp_fetch_corrected, .rsp_child_valid, .rsp_agg_cta_mask,
        .rsp_agg_notified_mask, .rsp_agg_outcome, .rsp_agg_status, .rsp_agg_codec_status,
        .rsp_agg_bytes(summary_p), .rsp_lease_protocol_fault, .rsp_cta_valid,
        .rsp_cta_outcome(outcomes_p), .rsp_cta_bytes(counts_p),
        .guard_req_valid, .guard_req_ready, .guard_req_op(p_req_op), .guard_req_beat(p_req_beat),
        .guard_req_tag(p_req_tag), .guard_req_data(p_req_data), .guard_req_strobe(p_req_strobe),
        .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op(p_rsp_op), .guard_rsp_tag(p_rsp_tag),
        .guard_rsp_data(p_rsp_data), .guard_rsp_corrected, .guard_rsp_error,
        .mailbox_protocol_fault(mailbox_fault), .provider_protocol_fault(provider_fault),
        .service_lease_protocol_fault(lease_fault), .publish_protocol_fault(publish_fault),
        .fetch_protocol_fault(fetch_fault), .payload_guard_protocol_fault(payload_fault),
        .receiver_protocol_fault(recv_fault), .dispatch_protocol_fault(dispatch_fault),
        .payload_hbm_corrected_pulse(corrected)
    );
    for (genvar i=0;i<2;++i) begin : g_observe_owner
        assign members_p[i] = member_seq[i];
        assign lease_member[i] = lease_p[i];
        assign rsp_bytes[i] = result_p[i];
        assign nested_active[i] = u_pair.g_owner[i].u_mailbox.lease_active;
        assign cpu_claim[i] = u_pair.g_owner[i].u_mailbox.cpu_claim;
        assign cpu_ack[i] = u_pair.g_owner[i].u_mailbox.cpu_ack;
        assign claim_fire[i] = u_pair.g_owner[i].u_mailbox.claim_fire;
        assign claim_seq[i] = u_pair.g_owner[i].u_mailbox.claim_seq;
        assign result_valid[i] = u_pair.g_owner[i].u_mailbox.result_valid;
        assign result_ready[i] = u_pair.g_owner[i].u_mailbox.result_ready;
        assign result_seq[i] = u_pair.g_owner[i].u_mailbox.result_seq;
        assign result_status[i] = u_pair.g_owner[i].u_mailbox.result_status;
        assign result_bytes[i] = u_pair.g_owner[i].u_mailbox.result_bytes;
        assign ack_valid[i] = u_pair.g_owner[i].u_mailbox.ack_valid;
        assign ack_ready[i] = u_pair.g_owner[i].u_mailbox.ack_ready;
        assign ack_seq[i] = u_pair.g_owner[i].u_mailbox.ack_seq;
        assign ack_status[i] = u_pair.g_owner[i].u_mailbox.ack_status;
        assign ack_bytes[i] = u_pair.g_owner[i].u_mailbox.ack_bytes;
        assign seen_seq[i] = u_pair.g_owner[i].u_mailbox.result_seq_seen_q;
        assign seen_status[i] = u_pair.g_owner[i].u_mailbox.result_status_seen_q;
        assign release_fire[i] = u_pair.g_owner[i].u_mailbox.release_fire;
    end
    assign publish_valid = u_pair.u_service.publish_valid;
    assign publish_fire = publish_valid && u_pair.u_service.publish_ready;
    assign child_valid = u_pair.u_service.cta_cmd_valid;
    assign child_fire = u_pair.u_service.dxa_cmd_fire;
    assign child_tag = u_pair.u_service.dxa_cmd_tag;
    assign child_source = u_pair.u_service.dxa_cmd_source_base;
    assign child_input_bytes = u_pair.u_service.dxa_cmd_input_bytes;
    assign child_expected_bytes = 32'(u_pair.u_service.dxa_cmd_expected_bytes);
    assign child_rank = u_pair.u_service.dxa_cmd_rank;
    assign child_elem_log2 = u_pair.u_service.dxa_cmd_elem_log2;
    assign child_codec = u_pair.u_service.dxa_cmd_codec;
    assign child_decompress = u_pair.u_service.dxa_cmd_decompress;
    assign child_im2col = u_pair.u_service.dxa_cmd_im2col;
    assign child_mask = u_pair.u_service.dxa_cmd_cta_mask;
    assign event_valid = u_pair.u_service.cta_valid;
    assign event_ready = u_pair.u_service.cta_ready;
    for (genvar i=0;i<3;++i) begin : g_observe_service
        assign rsp_cta_outcome[i] = outcomes_p[i];
        assign rsp_agg_bytes[i] = summary_p[i];
        assign rsp_cta_bytes[i] = counts_p[i];
        assign event_tag[i] = u_pair.u_service.cta_tag[i];
        assign event_outcome[i] = u_pair.u_service.cta_outcome[i];
        assign event_bytes[i] = u_pair.u_service.cta_bytes[i];
        assign agg_bytes[i] = u_pair.u_service.agg_bytes[i];
        assign engine_done_bytes[i] = u_pair.u_service.u_cta.terminal_bytes[i];
    end
    assign agg_valid = u_pair.u_service.agg_valid;
    assign agg_ready = u_pair.u_service.agg_ready;
    assign agg_tag = u_pair.u_service.agg_tag;
    assign agg_mask = u_pair.u_service.agg_cta_mask;
    assign agg_notified = u_pair.u_service.agg_notified_mask;
    assign agg_outcome = u_pair.u_service.agg_outcome;
    assign agg_status = u_pair.u_service.agg_status;
    assign agg_codec = u_pair.u_service.agg_codec_status;
    assign service_valid = u_pair.u_service.rsp_valid;
    assign service_ready = u_pair.u_service.rsp_ready;
    assign commit_valid = u_pair.u_service.u_cta.row_commit_valid;
    assign commit_ready = u_pair.u_service.u_cta.row_commit_ready;
    assign commit_error = u_pair.u_service.u_cta.row_commit_error;
    assign commit_slot = u_pair.u_service.u_cta.row_commit_id;
    assign narrow_valid = u_pair.u_service.u_cta.u_hbm.gmem_req_valid;
    assign narrow_ready = u_pair.u_service.u_cta.u_hbm.gmem_req_ready;
    assign narrow_addr = u_pair.u_service.u_cta.u_hbm.gmem_req_addr;
    assign narrow_size = u_pair.u_service.u_cta.u_hbm.gmem_req_size;
    assign narrow_rsp_valid = u_pair.u_service.u_cta.u_hbm.gmem_rsp_valid;
    assign narrow_rsp_ready = u_pair.u_service.u_cta.u_hbm.gmem_rsp_ready;
    assign narrow_error = u_pair.u_service.u_cta.u_hbm.gmem_rsp_error;
    assign narrow_corrected = u_pair.u_service.u_cta.u_hbm.gmem_rsp_corrected;
    assign narrow_data = u_pair.u_service.u_cta.u_hbm.gmem_rsp_data;

    // Passive taps on the actual raw engine handshake. The fixture drives
    // only stock buses and the real encoded-media model, never these signals.
    assign {raw_req_valid,raw_req_ready,raw_req_codec,raw_req_input_bytes,raw_req_output_bytes} = {
        u_pair.u_service.u_cta.u_hbm.u_dxa.de_req_valid, u_pair.u_service.u_cta.u_hbm.u_dxa.de_req_ready,
        u_pair.u_service.u_cta.u_hbm.u_dxa.de_req_codec, u_pair.u_service.u_cta.u_hbm.u_dxa.de_req_input_bytes,
        u_pair.u_service.u_cta.u_hbm.u_dxa.de_req_output_bytes};
    assign {raw_input_valid,raw_input_ready,raw_input} = {
        u_pair.u_service.u_cta.u_hbm.u_dxa.de_in_valid, u_pair.u_service.u_cta.u_hbm.u_dxa.de_in_ready,
        u_pair.u_service.u_cta.u_hbm.u_dxa.de_in_data};
    assign {raw_output_valid,raw_output_ready,raw_output_last,raw_output} = {
        u_pair.u_service.u_cta.u_hbm.u_dxa.de_out_valid, u_pair.u_service.u_cta.u_hbm.u_dxa.de_out_ready,
        u_pair.u_service.u_cta.u_hbm.u_dxa.de_out_last, u_pair.u_service.u_cta.u_hbm.u_dxa.de_out_data};
    assign {raw_rsp_valid,raw_rsp_ready,raw_rsp_error} = {
        u_pair.u_service.u_cta.u_hbm.u_dxa.de_rsp_valid, u_pair.u_service.u_cta.u_hbm.u_dxa.de_rsp_ready,
        u_pair.u_service.u_cta.u_hbm.u_dxa.de_rsp_error};
    assign {engine_done_valid,engine_done_ready,engine_done_tag,engine_done_mask,
            engine_done_status,engine_done_codec_status} = {
        u_pair.u_service.u_cta.terminal_valid, u_pair.u_service.u_cta.terminal_ready,
        u_pair.u_service.u_cta.terminal_tag, u_pair.u_service.u_cta.terminal_cta_mask,
        u_pair.u_service.u_cta.terminal_status, u_pair.u_service.u_cta.terminal_codec_status};
endmodule
