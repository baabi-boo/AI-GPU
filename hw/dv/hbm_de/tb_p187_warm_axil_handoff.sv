// SPDX-License-Identifier: Apache-2.0
module tb_p187_warm_axil_handoff;
    logic clk=0;
    logic reset;
    wire warm_route, protocol_fault;
    VX_cp_axil_s_if cold(), warm(), queue();
    VX_dxa_v2_b2_warm_axil_handoff dut (
        .clk,.reset,.warm_route,.protocol_fault,.cold,.warm,.queue
    );
    int checks=0;
    task automatic verify(input bit expected, input string reason);
        checks++;
        if (!expected) $fatal(1,"%s",reason);
    endtask
    task automatic tick;
        #1;clk=1;#1;clk=0;#1;
    endtask
    task automatic settle;
        #1;
    endtask
    task automatic clear;
        reset=1;
        {cold.awvalid,cold.awaddr,cold.wvalid,cold.wdata,cold.wstrb,cold.bready}='0;
        {cold.arvalid,cold.araddr,cold.rready}='0;
        {warm.awvalid,warm.awaddr,warm.wvalid,warm.wdata,warm.wstrb,warm.bready}='0;
        {warm.arvalid,warm.araddr,warm.rready}='0;
        {queue.awready,queue.wready,queue.bvalid,queue.bresp}='0;
        {queue.arready,queue.rvalid,queue.rdata,queue.rresp}='0;
        tick();
        reset=0;settle();
        verify(!warm_route&&!protocol_fault,"clear must restore cold master");
    endtask
    task automatic early_addr(input logic[15:0] addr);
        cold.awvalid=1;cold.awaddr=addr;queue.awready=1;
        settle();
        verify(queue.awvalid&&queue.awaddr==addr&&cold.awready&&!warm.awready,
              "cold AW not solely retained");
        tick();cold.awvalid=0;queue.awready=0;
    endtask
    task automatic early_data(input logic[31:0] data, input logic[3:0] strb);
        cold.wvalid=1;cold.wdata=data;cold.wstrb=strb;queue.wready=1;
        settle();
        verify(queue.wvalid&&queue.wdata==data&&queue.wstrb==strb&&cold.wready&&!warm.wready,
              "cold W not solely retained");
        tick();cold.wvalid=0;queue.wready=0;
    endtask
    task automatic response(input logic[1:0] b);
        queue.bvalid=1;queue.bresp=b;settle();
        verify(cold.bvalid&&cold.bresp==b&&!warm.bvalid&&!queue.bready&&!warm_route,
              "held cold B was not attributed to cold");
        tick();
        verify(!warm_route,"write route changed on visible unaccepted B");
        cold.bready=1;settle();
        verify(queue.bready,"rightful old B did not pass");
        tick();
        cold.bready=0;queue.bvalid=0;settle();
    endtask

    initial begin
        clear();
        early_data(128,15);early_addr(16'h0120);response(0);
        verify(!warm_route&&!protocol_fault,"cold LO alone must not switch");
        early_addr(16'h0124);early_data(0,15);response(0);
        verify(warm_route&&!protocol_fault,"joined, paid exact old HI must switch");
        cold.awvalid=1;cold.awaddr=16'h0080;cold.wvalid=1;cold.wdata=33;
        cold.bready=1;
        warm.awvalid=1;warm.awaddr=16'h0120;warm.wvalid=1;warm.wdata=256;warm.wstrb=15;
        queue.awready=1;queue.wready=0;settle();
        verify(queue.awaddr==16'h0120&&queue.wdata==256&&queue.wstrb==15&&
              queue.awvalid&&queue.wvalid&&warm.awready&&!cold.awready&&!cold.wready,
              "an obsolete cold half interleaved the warm write");
        tick();warm.awvalid=0;queue.wready=1;settle();
        verify(!queue.awvalid&&queue.wvalid&&warm.wready&&!cold.wready,"warm split data ownership");
        tick();warm.wvalid=0;queue.bvalid=1;queue.bresp=2;settle();
        verify(warm.bvalid&&warm.bresp==2&&!cold.bvalid&&!queue.bready,"old B-ready stole warm B");
        warm.bready=1;settle();verify(queue.bready,"warm current B-ready not routed");tick();
        queue.bvalid=0;warm.bready=0;
        cold.arvalid=1;cold.araddr=16'h0014;queue.arready=1;settle();
        verify(queue.arvalid&&queue.araddr==16'h0014&&cold.arready&&!warm.arready,
              "independent cold read channel stopped after handoff");
        tick();cold.arvalid=0;queue.rvalid=1;queue.rdata=32'h1abe;queue.rresp=0;
        cold.rready=1;settle();
        verify(cold.rvalid&&cold.rdata==32'h1abe&&cold.rresp==0&&queue.rready&&
              !warm.rvalid&&(warm.rdata=='0)&&(warm.rresp=='0),"cold read response sent to warm writer");
        tick();
        clear();
        early_addr(16'h0124);early_data(0,15);response(0);
        verify(!warm_route&&!protocol_fault,"unpaired HI opened warm ownership");
        clear();
        early_addr(16'h0120);early_data(128,7);response(0);
        early_addr(16'h0124);early_data(0,15);response(0);
        verify(!warm_route&&!protocol_fault,"partial old LO opened warm ownership");
        clear();
        early_addr(16'h0120);early_data(128,15);response(0);
        early_data(0,15);early_addr(16'h0124);response(2);
        verify(!warm_route&&!protocol_fault,"failed exact old HI opened warm ownership");
        clear();
        queue.bvalid=1;tick();settle();
        verify(protocol_fault&&!warm_route,"unattributed response not flagged");
        $display("P187_WARM_AXIL_HANDOFF_PASS checks=%0d cases=5",checks);
        $finish;
    end

    wire unused_fixture = ^{warm.araddr};
endmodule
