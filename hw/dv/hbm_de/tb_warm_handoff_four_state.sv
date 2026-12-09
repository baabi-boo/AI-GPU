// SPDX-License-Identifier: Apache-2.0
module tb_warm_handoff_four_state;
    logic clk=0, reset=1;
    wire warm_route, protocol_fault;
    VX_cp_axil_s_if cold(), warm(), queue();
    VX_dxa_v2_b2_warm_axil_handoff dut (
        .clk,.reset,.warm_route,.protocol_fault,.cold,.warm,.queue
    );
    int checks=0;
    task automatic verify(input bit expected, input string subject);
        checks++;
        if (!expected) $fatal(1,"%s",subject);
    endtask
    task automatic tick;
        #1; clk=1; #1; clk=0; #1;
    endtask
    task automatic fresh;
        reset=1;
        {cold.awvalid,cold.awaddr,cold.wvalid,cold.wdata,cold.wstrb,cold.bready}='0;
        {cold.arvalid,cold.araddr,cold.rready}='0;
        {warm.awvalid,warm.awaddr,warm.wvalid,warm.wdata,warm.wstrb,warm.bready}='0;
        {warm.arvalid,warm.araddr,warm.rready}='0;
        {queue.awready,queue.wready,queue.bvalid,queue.bresp}='0;
        {queue.arready,queue.rvalid,queue.rdata,queue.rresp}='0;
        tick();
        reset=0; #1;
        verify(warm_route===0 && protocol_fault===0,"reset did not restore cold path");
    endtask
    task automatic offer(input logic[15:0] addr, input logic[31:0] value);
        cold.awaddr=addr; cold.awvalid=1;
        cold.wdata=value; cold.wstrb=15; cold.wvalid=1;
        queue.awready=1; queue.wready=1; #1;
        verify(queue.awvalid===1 && queue.wvalid===1 &&
               cold.awready===1 && cold.wready===1,"cold word not accepted");
        tick();
        cold.awvalid=0; cold.wvalid=0;
        queue.awready=0; queue.wready=0;
    endtask
    task automatic prepare_hi;
        fresh();
        offer(16'h0120,32'd128);
        queue.bvalid=1; queue.bresp=0; cold.bready=1;
        tick();
        queue.bvalid=0; cold.bready=0;
        verify(warm_route===0 && protocol_fault===0,"good LO should not open route");
        offer(16'h0124,0);
    endtask
    function automatic logic symbol(input int index);
        case(index)
            0: return 1'b0;
            1: return 1'b1;
            2: return 1'bx;
            default: return 1'bz;
        endcase
    endfunction
    initial begin
        for(int i=0;i<4;i++) begin
            for(int j=0;j<4;j++) begin
                prepare_hi();
                queue.bvalid=1; queue.bresp={symbol(i),symbol(j)}; #1;
                verify(cold.bvalid===1 && warm.bvalid===0 && queue.bready===0,
                       "held original B not routed to cold");
                tick();
                verify(warm_route===0 && protocol_fault===(i>=2||j>=2),
                       "held B classification disagrees with original");
                cold.bready=1; #1;
                verify(queue.bready===1,"raw rightful B-ready stopped");
                tick();
                queue.bvalid=0; cold.bready=0; #1;
                verify(warm_route===(i==0&&j==0) && protocol_fault===(i>=2||j>=2),
                       "only paid exact known OKAY can hand off");
            end
        end
        for(int k=2;k<4;k++) begin
            prepare_hi();
            queue.bvalid=symbol(k); queue.bresp=0; #1;
            verify(queue.bready===0,"unknown BVALID cannot qualify a held B");
            tick();
            verify(warm_route===0 && protocol_fault===1,"unknown BVALID not flagged");
            queue.bvalid=1; cold.bready=1; tick();
            verify(warm_route===0 && protocol_fault===1,"prior bad BVALID requalified");
        end
        $display("WARM_HANDOFF_FOUR_STATE_PASS checks=%0d vectors=18",checks);
        $finish;
    end
endmodule
