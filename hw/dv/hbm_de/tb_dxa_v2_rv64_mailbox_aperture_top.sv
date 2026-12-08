// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Two genuine, unmodified VX_mem_bus_if geometries, actual P53 and an
// optional real stock DCR flush producer. The ordinary cache-facing side
// is a separately accounted memory endpoint in the C++ scoreboard.
module tb_dxa_v2_rv64_mailbox_aperture_top import VX_gpu_pkg::*; (
    input wire clk,
    input wire reset,
    input wire [1:0] cpu_valid, cpu_write, cpu_return_ready,
    input wire [DCACHE_ADDR_WIDTH-1:0] cpu_addr [2],
    input wire [DCACHE_WORD_SIZE*8-1:0] cpu_data [2],
    input wire [DCACHE_WORD_SIZE-1:0] cpu_strobe [2],
    input wire [MEM_ATTR_WIDTH-1:0] cpu_attr [2],
    input wire [DCACHE_TAG_WIDTH-1:0] cpu_tag [2],
    output wire [1:0] src_valid, src_ready, src_write, src_return_valid, src_return_ready,
    output wire [DCACHE_ADDR_WIDTH-1:0] src_addr [2],
    output wire [DCACHE_WORD_SIZE*8-1:0] src_data [2], src_return_data [2],
    output wire [DCACHE_WORD_SIZE-1:0] src_strobe [2],
    output wire [MEM_ATTR_WIDTH-1:0] src_attr [2],
    output wire [DCACHE_TAG_WIDTH-1:0] src_tag [2], src_return_tag [2],

    input wire [1:0] ord_ready, ord_return_valid,
    input wire [DCACHE_WORD_SIZE*8-1:0] ord_return_data [2],
    input wire [DCACHE_TAG_WIDTH-1:0] ord_return_tag [2],
    output wire [1:0] ord_valid, ord_write, ord_return_ready,
    output wire [DCACHE_ADDR_WIDTH-1:0] ord_addr [2],
    output wire [DCACHE_WORD_SIZE*8-1:0] ord_data [2],
    output wire [DCACHE_WORD_SIZE-1:0] ord_strobe [2],
    output wire [MEM_ATTR_WIDTH-1:0] ord_attr [2],
    output wire [DCACHE_TAG_WIDTH-1:0] ord_tag [2],
    input wire ordinary_owner_drained,
    output wire router_idle, owner_transport_drained, router_fault,

    input wire mailbox_request_allow,
    input wire [DCACHE_TAG_WIDTH:0] poison_return_tag,
    output wire mb_valid, mb_ready, mb_write, mb_return_valid, mb_return_ready,
    output wire [DCACHE_ADDR_WIDTH-1:0] mb_addr,
    output wire [DCACHE_WORD_SIZE*8-1:0] mb_data, mb_return_data,
    output wire [DCACHE_WORD_SIZE-1:0] mb_strobe,
    output wire [MEM_ATTR_WIDTH-1:0] mb_attr,
    output wire [DCACHE_TAG_WIDTH:0] mb_tag, mb_return_tag, p53_return_tag,
    output wire p53_request_fire, p53_release, p53_fault,

    input wire bind_valid,
    input wire [31:0] bind_seq,
    output wire bind_ready,
    input wire claim_ready,
    output wire claim_valid,
    output wire [31:0] claim_seq,
    input wire result_valid,
    input wire [31:0] result_seq,
    input wire [7:0] result_status,
    input wire [31:0] result_bytes,
    output wire result_ready,
    input wire ack_ready,
    output wire ack_valid,
    output wire [31:0] ack_seq,
    output wire [7:0] ack_status,
    output wire [31:0] ack_bytes,
    output wire lease_active,
    output wire [31:0] lease_seq,

    input wire use_stock_flush, stock_flush_req, stock_l1_only,
    output wire stock_flush_done, stock_unexpected_core_return
);
    localparam logic [`VX_CFG_MEM_ADDR_WIDTH-1:0] BASE = `VX_CFG_MEM_ADDR_WIDTH'(32'h9000);
    `STATIC_ASSERT(`VX_CFG_XLEN == 64 && `VX_CFG_MEM_ADDR_WIDTH == 48 && DCACHE_NUM_REQS == 2
                   && DCACHE_WORD_SIZE == 16 && DCACHE_TAG_WIDTH == 5 && MEM_ATTR_WIDTH == 15,
                   ("claim only the pinned two-port RV64 D-cache interface"))

    VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(DCACHE_TAG_WIDTH))
        core_bus [2](), ordinary_bus [2]();
    VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(DCACHE_TAG_WIDTH + 1))
        router_mailbox(), p53_bus();

    VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(DCACHE_CORE_TAG_WIDTH)) stock_idle();
    VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(DCACHE_TAG_WIDTH)) stock_cache();
    VX_dcr_flush_if stock_flush();
    assign stock_idle.req_valid = 1'b0;
    assign stock_idle.req_data = '0;
    assign stock_idle.rsp_ready = 1'b1;
    `UNUSED_VAR ({stock_idle.req_ready, stock_idle.rsp_data})
    assign stock_unexpected_core_return = stock_idle.rsp_valid;
    assign stock_flush.req = use_stock_flush && stock_flush_req;
    assign stock_flush_done = stock_flush.done;
    VX_dcr_flush #(
        .WORD_SIZE (DCACHE_WORD_SIZE), .TAG_WIDTH (DCACHE_CORE_TAG_WIDTH), .REQ_OUT_BUF (3)
    ) u_stock_flush (
        .clk(clk), .reset(reset), .dcr_flush_if(stock_flush), .l1_only(stock_l1_only),
        .core_bus_if(stock_idle), .cache_bus_if(stock_cache)
    );
    assign stock_cache.req_ready = use_stock_flush && core_bus[0].req_ready;
    assign stock_cache.rsp_valid = use_stock_flush && core_bus[0].rsp_valid;
    assign stock_cache.rsp_data = core_bus[0].rsp_data;

    for (genvar p = 0; p < 2; ++p) begin : g_port
        wire use_flush = p == 0 && use_stock_flush;
        assign core_bus[p].req_valid = use_flush ? stock_cache.req_valid : cpu_valid[p];
        assign core_bus[p].req_data.rw = use_flush ? stock_cache.req_data.rw : cpu_write[p];
        assign core_bus[p].req_data.addr = use_flush ? stock_cache.req_data.addr : cpu_addr[p];
        assign core_bus[p].req_data.data = use_flush ? stock_cache.req_data.data : cpu_data[p];
        assign core_bus[p].req_data.byteen = use_flush ? stock_cache.req_data.byteen : cpu_strobe[p];
        assign core_bus[p].req_data.attr = use_flush ? stock_cache.req_data.attr : cpu_attr[p];
        assign core_bus[p].req_data.tag = use_flush ? stock_cache.req_data.tag : cpu_tag[p];
        assign core_bus[p].rsp_ready = use_flush ? stock_cache.rsp_ready : cpu_return_ready[p];
        assign src_valid[p] = core_bus[p].req_valid;
        assign src_ready[p] = core_bus[p].req_ready;
        assign src_write[p] = core_bus[p].req_data.rw;
        assign src_addr[p] = core_bus[p].req_data.addr;
        assign src_data[p] = core_bus[p].req_data.data;
        assign src_strobe[p] = core_bus[p].req_data.byteen;
        assign src_attr[p] = core_bus[p].req_data.attr;
        assign src_tag[p] = core_bus[p].req_data.tag;
        assign src_return_valid[p] = core_bus[p].rsp_valid;
        assign src_return_ready[p] = core_bus[p].rsp_ready;
        assign src_return_tag[p] = core_bus[p].rsp_data.tag;
        assign src_return_data[p] = core_bus[p].rsp_data.data;

        assign ordinary_bus[p].req_ready = ord_ready[p];
        assign ordinary_bus[p].rsp_valid = ord_return_valid[p];
        assign ordinary_bus[p].rsp_data.tag = ord_return_tag[p];
        assign ordinary_bus[p].rsp_data.data = ord_return_data[p];
        assign ord_valid[p] = ordinary_bus[p].req_valid;
        assign ord_write[p] = ordinary_bus[p].req_data.rw;
        assign ord_addr[p] = ordinary_bus[p].req_data.addr;
        assign ord_data[p] = ordinary_bus[p].req_data.data;
        assign ord_strobe[p] = ordinary_bus[p].req_data.byteen;
        assign ord_attr[p] = ordinary_bus[p].req_data.attr;
        assign ord_tag[p] = ordinary_bus[p].req_data.tag;
        assign ord_return_ready[p] = ordinary_bus[p].rsp_ready;
    end

    VX_dxa_v2_rv64_mailbox_aperture #(.MMIO_BASE(BASE)) u_router (
        .clk(clk), .reset(reset), .core_bus_if(core_bus), .ordinary_bus_if(ordinary_bus),
        .mailbox_bus_if(router_mailbox), .ordinary_owner_drained(ordinary_owner_drained),
        .router_idle(router_idle), .owner_transport_drained(owner_transport_drained), .protocol_fault(router_fault)
    );

    // Both VALID and READY are cut when testing a held mailbox request.
    // Fault injection only changes an actual P53 response's tag and is
    // enabled before that response is offered, until coordinated reset.
    assign p53_bus.req_valid = router_mailbox.req_valid && mailbox_request_allow;
    assign p53_bus.req_data = router_mailbox.req_data;
    assign router_mailbox.req_ready = p53_bus.req_ready && mailbox_request_allow;
    assign router_mailbox.rsp_valid = p53_bus.rsp_valid;
    assign router_mailbox.rsp_data.tag = p53_bus.rsp_data.tag ^ poison_return_tag;
    assign router_mailbox.rsp_data.data = p53_bus.rsp_data.data;
    assign p53_bus.rsp_ready = router_mailbox.rsp_ready;
    assign {mb_valid, mb_ready, mb_write} = {router_mailbox.req_valid, router_mailbox.req_ready, router_mailbox.req_data.rw};
    assign {mb_addr, mb_data, mb_strobe, mb_attr, mb_tag} = {router_mailbox.req_data.addr, router_mailbox.req_data.data,
        router_mailbox.req_data.byteen, router_mailbox.req_data.attr, router_mailbox.req_data.tag};
    assign {mb_return_valid, mb_return_ready, mb_return_data, mb_return_tag, p53_return_tag} = {router_mailbox.rsp_valid,
        router_mailbox.rsp_ready, router_mailbox.rsp_data.data, router_mailbox.rsp_data.tag, p53_bus.rsp_data.tag};
    assign p53_request_fire = p53_bus.req_valid && p53_bus.req_ready;

    VX_dxa_v2_rv64_cta_mailbox #(.MMIO_BASE(BASE), .BUS_TAG_BITS(DCACHE_TAG_WIDTH + 1)) u_mailbox (
        .clk(clk), .reset(reset), .bind_valid(bind_valid), .bind_ready(bind_ready), .bind_seq(bind_seq),
        .claim_valid(claim_valid), .claim_ready(claim_ready), .claim_seq(claim_seq),
        .result_valid(result_valid), .result_ready(result_ready), .result_seq(result_seq),
        .result_status(result_status), .result_bytes(result_bytes), .ack_valid(ack_valid), .ack_ready(ack_ready),
        .ack_seq(ack_seq), .ack_status(ack_status), .ack_bytes(ack_bytes), .owner_drained(owner_transport_drained),
        .lease_active(lease_active), .lease_seq(lease_seq), .protocol_fault(p53_fault), .lsu_bus_if(p53_bus)
    );
    assign p53_release = u_mailbox.release_fire;
endmodule
