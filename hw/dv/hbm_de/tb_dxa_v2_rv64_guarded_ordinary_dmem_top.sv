// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

module tb_dxa_v2_rv64_guarded_ordinary_dmem_top import VX_gpu_pkg::*; (
    input wire clk, reset,
    input wire [1:0] cpu_valid, cpu_write, cpu_return_ready,
    input wire [DCACHE_ADDR_WIDTH-1:0] cpu_word [2],
    input wire [DCACHE_WORD_SIZE*8-1:0] cpu_data [2],
    input wire [DCACHE_WORD_SIZE-1:0] cpu_strobe [2],
    input wire [MEM_ATTR_WIDTH-1:0] cpu_attr [2],
    input wire [DCACHE_TAG_WIDTH-1:0] cpu_tag [2],
    output wire [1:0] stock_valid, stock_ready, stock_write, stock_rsp_valid, stock_rsp_ready,
    output wire [DCACHE_ADDR_WIDTH-1:0] stock_word [2],
    output wire [DCACHE_WORD_SIZE*8-1:0] stock_data [2], stock_rsp_data [2],
    output wire [DCACHE_WORD_SIZE-1:0] stock_strobe [2],
    output wire [MEM_ATTR_WIDTH-1:0] stock_attr [2],
    output wire [DCACHE_TAG_WIDTH-1:0] stock_tag [2], stock_rsp_tag [2],
    input wire use_stock_flush, flush_req,
    output wire flush_done, flush_unexpected_cpu_rsp,

    output wire ingress_empty, owner_drained, quarantined, protocol_fault,
    output wire corrected_pulse, write_commit_pulse,
    output wire fault_valid,
    input wire fault_ready,
    output wire [3:0] fault_status,
    output wire fault_port,
    output wire [DCACHE_TAG_WIDTH-1:0] fault_tag,
    output wire [`VX_CFG_MEM_ADDR_WIDTH-1:0] fault_addr,
    output wire [1:0] fault_op,

    input wire guard_request_allow,
    output wire mem_req_valid, mem_req_ready, mem_req_fire,
    output wire [1:0] mem_req_op,
    output wire [24:0] mem_req_beat,
    output wire [7:0] mem_req_tag,
    output wire [511:0] mem_req_data,
    output wire [63:0] mem_req_strobe,
    input wire injected_echo_valid,
    input wire [1:0] injected_echo_op,
    input wire [7:0] injected_echo_tag,
    output wire injected_echo_fire,
    output wire real_rsp_valid, real_rsp_ready, real_rsp_error, real_rsp_corrected,
    output wire [1:0] real_rsp_op,
    output wire [7:0] real_rsp_tag,
    output wire [511:0] real_rsp_data,
    input wire audit_valid, audit_rsp_ready,
    input wire [24:0] audit_beat,
    input wire [7:0] audit_tag,
    output wire audit_ready, audit_rsp_valid, audit_rsp_error, audit_rsp_corrected,
    output wire [1:0] audit_rsp_op,
    output wire [7:0] audit_rsp_tag,
    output wire [511:0] audit_rsp_data,

    output wire native_req_valid, native_req_ready, native_req_write,
    output wire [24:0] native_req_beat,
    output wire [7:0] native_req_tag,
    output wire [511:0] native_req_data,
    output wire native_rsp_valid, native_rsp_ready, native_rsp_write, native_rsp_error, native_rsp_corrected,
    output wire [7:0] native_rsp_tag,
    output wire [511:0] native_rsp_data,
    output wire [1:0] phy_cmd_valid, phy_cpl_ready, refresh_overdue, phy_protocol_fault,
    input wire [1:0] phy_cmd_ready, phy_cpl_valid, phy_cpl_error,
    output wire [2:0] phy_cmd_op [2], phy_cmd_bank [2],
    output wire [14:0] phy_cmd_row [2],
    output wire [5:0] phy_cmd_col [2], phy_cmd_token [2],
    output wire [575:0] phy_cmd_wcode [2],
    input wire [5:0] phy_cpl_token [2],
    input wire [575:0] phy_cpl_rcode [2],
    output wire guard_protocol_fault
);
    `STATIC_ASSERT(`VX_CFG_XLEN == 64 && `VX_CFG_MEM_ADDR_WIDTH == 48 && DCACHE_NUM_REQS == 2
                   && DCACHE_WORD_SIZE == 16 && DCACHE_TAG_WIDTH == 5 && MEM_ATTR_WIDTH == 15,
                   ("pinned P67 two-port stock RV64 pre-cache geometry required"))
    VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(DCACHE_TAG_WIDTH)) stock_if[2](), flush_native();
    VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(DCACHE_CORE_TAG_WIDTH)) unused_live_lsu();
    VX_dcr_flush_if flush_if();
    assign flush_if.req = use_stock_flush && flush_req;
    assign flush_done = flush_if.done;
    assign unused_live_lsu.req_valid = 1'b0;
    assign unused_live_lsu.req_data = '0;
    assign unused_live_lsu.rsp_ready = 1'b1;
    assign flush_unexpected_cpu_rsp = unused_live_lsu.rsp_valid;
    `UNUSED_VAR ({unused_live_lsu.req_ready,unused_live_lsu.rsp_data})
    VX_dcr_flush #(.WORD_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(DCACHE_CORE_TAG_WIDTH), .REQ_OUT_BUF(3)) u_flush (
        .clk, .reset, .dcr_flush_if(flush_if), .l1_only(1'b1), .core_bus_if(unused_live_lsu), .cache_bus_if(flush_native)
    );
    assign flush_native.req_ready = use_stock_flush && stock_if[1].req_ready;
    assign flush_native.rsp_valid = use_stock_flush && stock_if[1].rsp_valid;
    assign flush_native.rsp_data = stock_if[1].rsp_data;

    for (genvar p=0;p<2;++p) begin : g_stock
        wire f = p==1 && use_stock_flush;
        assign stock_if[p].req_valid = f ? flush_native.req_valid : cpu_valid[p];
        assign stock_if[p].req_data.rw = f ? flush_native.req_data.rw : cpu_write[p];
        assign stock_if[p].req_data.addr = f ? flush_native.req_data.addr : cpu_word[p];
        assign stock_if[p].req_data.data = f ? flush_native.req_data.data : cpu_data[p];
        assign stock_if[p].req_data.byteen = f ? flush_native.req_data.byteen : cpu_strobe[p];
        assign stock_if[p].req_data.attr = f ? flush_native.req_data.attr : cpu_attr[p];
        assign stock_if[p].req_data.tag = f ? flush_native.req_data.tag : cpu_tag[p];
        assign stock_if[p].rsp_ready = f ? flush_native.rsp_ready : cpu_return_ready[p];
        assign stock_valid[p] = stock_if[p].req_valid;
        assign stock_ready[p] = stock_if[p].req_ready;
        assign stock_write[p] = stock_if[p].req_data.rw;
        assign stock_word[p] = stock_if[p].req_data.addr;
        assign stock_data[p] = stock_if[p].req_data.data;
        assign stock_strobe[p] = stock_if[p].req_data.byteen;
        assign stock_attr[p] = stock_if[p].req_data.attr;
        assign stock_tag[p] = stock_if[p].req_data.tag;
        assign stock_rsp_valid[p] = stock_if[p].rsp_valid;
        assign stock_rsp_ready[p] = stock_if[p].rsp_ready;
        assign stock_rsp_data[p] = stock_if[p].rsp_data.data;
        assign stock_rsp_tag[p] = stock_if[p].rsp_data.tag;
    end

    wire [1:0] guard_req_valid, guard_req_ready, guard_rsp_valid, guard_rsp_ready, guard_rsp_error, guard_rsp_corrected;
    wire [1:0] guard_op[2], guard_rsp_op[2];
    wire [24:0] guard_beat[2];
    wire [7:0] guard_tag[2], guard_rsp_tag[2];
    wire [511:0] guard_data[2], guard_rsp_data[2];
    wire [63:0] guard_strobe[2];
    assign guard_req_valid = {audit_valid,mem_req_valid && guard_request_allow};
    assign {guard_op[1],guard_beat[1],guard_tag[1],guard_data[1],guard_strobe[1]} = {2'b0,audit_beat,audit_tag,512'b0,64'b0};
    assign {guard_op[0],guard_beat[0],guard_tag[0],guard_data[0],guard_strobe[0]} = {mem_req_op,mem_req_beat,mem_req_tag,mem_req_data,mem_req_strobe};
    assign audit_ready = guard_req_ready[1];
    assign mem_req_ready = guard_req_ready[0] && guard_request_allow;
    assign mem_req_fire = mem_req_valid && mem_req_ready;
    assign {audit_rsp_valid,audit_rsp_error,audit_rsp_corrected,audit_rsp_op,audit_rsp_tag,audit_rsp_data} =
           {guard_rsp_valid[1],guard_rsp_error[1],guard_rsp_corrected[1],guard_rsp_op[1],guard_rsp_tag[1],guard_rsp_data[1]};
    assign {real_rsp_valid,real_rsp_error,real_rsp_corrected,real_rsp_op,real_rsp_tag,real_rsp_data} =
           {guard_rsp_valid[0],guard_rsp_error[0],guard_rsp_corrected[0],guard_rsp_op[0],guard_rsp_tag[0],guard_rsp_data[0]};
    wire dmem_rsp_ready;
    assign real_rsp_ready = !injected_echo_valid && dmem_rsp_ready;
    assign injected_echo_fire = injected_echo_valid && dmem_rsp_ready;
    assign guard_rsp_ready = {audit_rsp_ready,real_rsp_ready};

    VX_dxa_v2_rv64_guarded_ordinary_dmem #(.WINDOW_BASE(32'h20000), .WINDOW_END(32'h20400)) u_dmem (
        .clk, .reset, .ordinary_bus_if(stock_if),
        .guard_req_valid(mem_req_valid), .guard_req_ready(mem_req_ready), .guard_req_op(mem_req_op),
        .guard_req_beat(mem_req_beat), .guard_req_tag(mem_req_tag), .guard_req_data(mem_req_data), .guard_req_strobe(mem_req_strobe),
        .guard_rsp_valid(injected_echo_valid || real_rsp_valid), .guard_rsp_ready(dmem_rsp_ready),
        .guard_rsp_op(injected_echo_valid ? injected_echo_op : real_rsp_op),
        .guard_rsp_tag(injected_echo_valid ? injected_echo_tag : real_rsp_tag),
        .guard_rsp_data(injected_echo_valid ? 512'b0 : real_rsp_data),
        .guard_rsp_corrected(!injected_echo_valid && real_rsp_corrected), .guard_rsp_error(!injected_echo_valid && real_rsp_error),
        .ingress_empty, .owner_drained, .quarantined, .protocol_fault, .corrected_pulse, .write_commit_pulse,
        .fault_valid, .fault_ready, .fault_status, .fault_port, .fault_tag, .fault_addr, .fault_op
    );
    VX_hbm3e_guarded_top #(.CLIENTS(2), .CLIENT_TAG_BITS(8), .NATIVE_TAG_BITS(8)) u_guard (
        .clk, .reset, .req_valid(guard_req_valid), .req_ready(guard_req_ready), .req_op(guard_op),
        .req_beat(guard_beat), .req_tag(guard_tag), .req_data(guard_data), .req_strobe(guard_strobe),
        .rsp_valid(guard_rsp_valid), .rsp_ready(guard_rsp_ready), .rsp_op(guard_rsp_op), .rsp_tag(guard_rsp_tag),
        .rsp_data(guard_rsp_data), .rsp_corrected(guard_rsp_corrected), .rsp_error(guard_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode,
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error,
        .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault
    );
    assign {native_req_valid,native_req_ready,native_req_write,native_req_beat,native_req_tag,native_req_data} =
           {u_guard.native_req_valid,u_guard.native_req_ready,u_guard.native_req_write,u_guard.native_req_beat,u_guard.native_req_tag,u_guard.native_req_data};
    assign {native_rsp_valid,native_rsp_ready,native_rsp_write,native_rsp_error,native_rsp_corrected,native_rsp_tag,native_rsp_data} =
           {u_guard.native_rsp_valid,u_guard.native_rsp_ready,u_guard.native_rsp_write,u_guard.native_rsp_error,
            u_guard.native_rsp_corrected,u_guard.native_rsp_tag,u_guard.native_rsp_data};
endmodule
