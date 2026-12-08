// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Real stock port-0 DCR flush arbiter and unchanged guarded HBM path.
// The source is a directed I-bus driver, not a CPU, cache, or firmware run.
module tb_dxa_v2_rv64_guarded_instruction_mem_top import VX_gpu_pkg::*; (
    input wire clk, reset, direct_stock,
    input wire cpu_valid, cpu_write, cpu_rsp_ready,
    input wire [ICACHE_ADDR_WIDTH-1:0] cpu_word,
    input wire [31:0] cpu_data,
    input wire [3:0] cpu_strobe,
    input wire [MEM_ATTR_WIDTH-1:0] cpu_attr,
    input wire [ICACHE_TAG_WIDTH-1:0] cpu_tag,
    output wire cpu_ready, cpu_rsp_valid,
    output wire [ICACHE_TAG_WIDTH-1:0] cpu_rsp_tag,
    output wire [31:0] cpu_rsp_data,

    input wire flush_req, flush_l1_only,
    output wire flush_done,
    output wire stock_valid, stock_ready, stock_write, stock_rsp_valid, stock_rsp_ready,
    output wire [ICACHE_ADDR_WIDTH-1:0] stock_word,
    output wire [31:0] stock_data, stock_rsp_data,
    output wire [3:0] stock_strobe,
    output wire [MEM_ATTR_WIDTH-1:0] stock_attr,
    output wire [ICACHE_TAG_WIDTH-1:0] stock_tag, stock_rsp_tag,

    output wire ingress_empty, owner_drained, quarantined, protocol_fault, corrected_pulse,
    output wire fault_valid,
    input wire fault_ready,
    output wire [3:0] fault_status,
    output wire [ICACHE_TAG_WIDTH-1:0] fault_tag,
    output wire [47:0] fault_addr,
    output wire [1:0] fault_op,

    input wire guard_request_allow, guard_return_allow,
    input wire extra_valid,
    input wire [1:0] extra_op,
    input wire [7:0] extra_tag,
    output wire extra_fire,
    output wire mem_req_valid, mem_req_ready,
    output wire [1:0] mem_req_op,
    output wire [24:0] mem_req_beat,
    output wire [7:0] mem_req_tag,
    output wire [511:0] mem_req_data,
    output wire [63:0] mem_req_strobe,
    output wire real_rsp_valid, real_rsp_ready, real_rsp_corrected, real_rsp_error,
    output wire [1:0] real_rsp_op,
    output wire [7:0] real_rsp_tag,
    output wire [511:0] real_rsp_data,

    output wire native_req_valid, native_req_ready, native_req_write,
    output wire [24:0] native_req_beat,
    output wire [7:0] native_req_tag,
    output wire [511:0] native_req_data,
    output wire native_rsp_valid, native_rsp_ready, native_rsp_write, native_rsp_corrected, native_rsp_error,
    output wire [7:0] native_rsp_tag,
    output wire [511:0] native_rsp_data,
    output wire [1:0] phy_cmd_valid, phy_cpl_ready, refresh_overdue, phy_protocol_fault,
    input wire [1:0] phy_cmd_ready, phy_cpl_valid, phy_cpl_error,
    output wire [2:0] phy_cmd_op[2], phy_cmd_bank[2],
    output wire [14:0] phy_cmd_row[2],
    output wire [5:0] phy_cmd_col[2], phy_cmd_token[2],
    output wire [575:0] phy_cmd_wcode[2],
    input wire [5:0] phy_cpl_token[2],
    input wire [575:0] phy_cpl_rcode[2],
    output wire guard_protocol_fault
);
    `STATIC_ASSERT(`VX_CFG_XLEN == 64 && `VX_CFG_MEM_ADDR_WIDTH == 48 && ICACHE_ADDR_WIDTH == 46
                   && ICACHE_NUM_REQS == 1 && ICACHE_WORD_SIZE == 4 && ICACHE_TAG_WIDTH == 4
                   && ICACHE_FETCH_TAG_WIDTH == 3 && MEM_ATTR_WIDTH == 15,
                   ("P71 requires the pinned scalar stock RV64 I-cache transport"))

    VX_mem_bus_if #(.DATA_SIZE(ICACHE_WORD_SIZE), .TAG_WIDTH(ICACHE_FETCH_TAG_WIDTH)) fetch_source();
    VX_mem_bus_if #(.DATA_SIZE(ICACHE_WORD_SIZE), .TAG_WIDTH(ICACHE_TAG_WIDTH)) from_flush(), stock();
    VX_dcr_flush_if flush_control();
    assign flush_control.req = flush_req && !direct_stock;
    assign flush_done = flush_control.done;
    VX_dcr_flush #(.WORD_SIZE(ICACHE_WORD_SIZE), .TAG_WIDTH(ICACHE_FETCH_TAG_WIDTH), .REQ_OUT_BUF(3)) u_stock_flush (
        .clk, .reset, .dcr_flush_if(flush_control), .l1_only(flush_l1_only),
        .core_bus_if(fetch_source), .cache_bus_if(from_flush)
    );

    assign fetch_source.req_valid = cpu_valid && !direct_stock;
    assign fetch_source.req_data = '{rw:cpu_write, addr:cpu_word, data:cpu_data, byteen:cpu_strobe,
                                      attr:cpu_attr, tag:cpu_tag[ICACHE_TAG_WIDTH-1:1]};
    assign fetch_source.rsp_ready = cpu_rsp_ready && !direct_stock;
    assign from_flush.req_ready = stock.req_ready && !direct_stock;
    assign from_flush.rsp_valid = stock.rsp_valid && !direct_stock;
    assign from_flush.rsp_data = stock.rsp_data;
    // Direct mode is only for isolated malformed stock shape/range stimuli;
    // the healthy ordering and failure-behind-DCR tests use real stock logic.
    assign stock.req_valid = direct_stock ? cpu_valid : from_flush.req_valid;
    assign stock.req_data = direct_stock
        ? {cpu_write,cpu_word,cpu_data,cpu_strobe,cpu_attr,cpu_tag} : from_flush.req_data;
    assign stock.rsp_ready = direct_stock ? cpu_rsp_ready : from_flush.rsp_ready;
    assign cpu_ready = direct_stock ? stock.req_ready : fetch_source.req_ready;
    assign cpu_rsp_valid = direct_stock ? stock.rsp_valid : fetch_source.rsp_valid;
    assign cpu_rsp_tag = direct_stock ? stock.rsp_data.tag : {fetch_source.rsp_data.tag,1'b0};
    assign cpu_rsp_data = direct_stock ? stock.rsp_data.data : fetch_source.rsp_data.data;

    assign {stock_valid,stock_ready,stock_write,stock_word,stock_data,stock_strobe,stock_attr,stock_tag} =
           {stock.req_valid,stock.req_ready,stock.req_data};
    assign {stock_rsp_valid,stock_rsp_ready,stock_rsp_tag,stock_rsp_data} =
           {stock.rsp_valid,stock.rsp_ready,stock.rsp_data.tag,stock.rsp_data.data};

    wire [0:0] request_valid, request_ready, return_valid, return_ready, return_corrected, return_error;
    wire [1:0] request_op[1], return_op[1];
    wire [24:0] request_beat[1];
    wire [7:0] request_tag[1], return_tag[1];
    wire [511:0] request_data[1], return_data[1];
    wire [63:0] request_strobe[1];

    assign request_valid[0] = mem_req_valid && guard_request_allow;
    assign mem_req_ready = request_ready[0] && guard_request_allow;
    assign {request_op[0],request_beat[0],request_tag[0],request_data[0],request_strobe[0]} =
           {mem_req_op,mem_req_beat,mem_req_tag,mem_req_data,mem_req_strobe};
    assign {real_rsp_valid,real_rsp_corrected,real_rsp_error,real_rsp_op,real_rsp_tag,real_rsp_data} =
           {return_valid[0],return_corrected[0],return_error[0],return_op[0],return_tag[0],return_data[0]};
    wire leaf_rsp_ready;
    assign real_rsp_ready = leaf_rsp_ready && guard_return_allow && !extra_valid;
    assign return_ready[0] = real_rsp_ready;
    assign extra_fire = extra_valid && leaf_rsp_ready;

    VX_dxa_v2_rv64_guarded_instruction_mem #(
        .WINDOW_BASE(32'h20000), .WINDOW_END(32'h20400)
    ) u_instruction (
        .clk, .reset, .instruction_bus_if(stock),
        .ingress_empty, .owner_drained, .quarantined, .protocol_fault, .corrected_pulse,
        .fault_valid, .fault_ready, .fault_status, .fault_tag, .fault_addr, .fault_op,
        .guard_req_valid(mem_req_valid), .guard_req_ready(mem_req_ready), .guard_req_op(mem_req_op),
        .guard_req_beat(mem_req_beat), .guard_req_tag(mem_req_tag), .guard_req_data(mem_req_data),
        .guard_req_strobe(mem_req_strobe),
        .guard_rsp_valid(extra_valid || (real_rsp_valid && guard_return_allow)), .guard_rsp_ready(leaf_rsp_ready),
        .guard_rsp_op(extra_valid ? extra_op : real_rsp_op), .guard_rsp_tag(extra_valid ? extra_tag : real_rsp_tag),
        .guard_rsp_data(extra_valid ? 512'b0 : real_rsp_data),
        .guard_rsp_corrected(!extra_valid && real_rsp_corrected), .guard_rsp_error(!extra_valid && real_rsp_error)
    );

    VX_hbm3e_guarded_top #(.CLIENTS(1), .CLIENT_TAG_BITS(8), .NATIVE_TAG_BITS(8)) u_guard (
        .clk, .reset, .req_valid(request_valid), .req_ready(request_ready), .req_op(request_op),
        .req_beat(request_beat), .req_tag(request_tag), .req_data(request_data), .req_strobe(request_strobe),
        .rsp_valid(return_valid), .rsp_ready(return_ready), .rsp_op(return_op), .rsp_tag(return_tag),
        .rsp_data(return_data), .rsp_corrected(return_corrected), .rsp_error(return_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode,
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error,
        .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault
    );

    assign {native_req_valid,native_req_ready,native_req_write,native_req_beat,native_req_tag,native_req_data} =
           {u_guard.native_req_valid,u_guard.native_req_ready,u_guard.native_req_write,u_guard.native_req_beat,
            u_guard.native_req_tag,u_guard.native_req_data};
    assign {native_rsp_valid,native_rsp_ready,native_rsp_write,native_rsp_corrected,native_rsp_error,native_rsp_tag,native_rsp_data} =
           {u_guard.native_rsp_valid,u_guard.native_rsp_ready,u_guard.native_rsp_write,u_guard.native_rsp_corrected,
            u_guard.native_rsp_error,u_guard.native_rsp_tag,u_guard.native_rsp_data};
endmodule
