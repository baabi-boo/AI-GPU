// SPDX-License-Identifier: Apache-2.0
module tb_p200_scoped_axil_writer;
    logic clk = 0, reset = 1, req_valid, req_pair, req_half_hi, result_ready;
    logic [2:0] req_kind;
    logic [31:0] req_scope_epoch;
    logic [63:0] req_scope_base, req_scope_first, req_scope_last;
    wire req_ready, taken, taken_pair, taken_half_hi, result_valid, result_pair, result_half_hi, idle, protocol_fault;
    wire [2:0] taken_kind, result_kind;
    wire [31:0] taken_scope_epoch, result_scope_epoch;
    wire [63:0] taken_scope_last, result_scope_last;
    wire [1:0] result_bresp;
    VX_cp_axil_s_if axil();
    VX_dxa_v2_b2_scoped_transport_axil_writer #(.ENABLE_WARM_FIXED_KINDS(1'b1)) dut (.axil, .*);

    int unsigned checks, cases, accepted_aw, accepted_w, accepted_b, true_taken;
    task automatic check(input bit ok, input string label);
        ++checks;
        if (!ok) $fatal(1, "P200 scoped AXI-Lite writer: %s",label);
    endtask
    task automatic step();
        #1;
        check({axil.arvalid,axil.araddr,axil.rready} === '0,"never accesses read channel");
        check(axil.bready === (result_valid && result_ready),"same true B handshake on both edges");
        if (!reset) begin
            if (axil.awvalid && axil.awready) ++accepted_aw;
            if (axil.wvalid && axil.wready) ++accepted_w;
            if (axil.bvalid && axil.bready) ++accepted_b;
            if (taken) ++true_taken;
        end
        #1; clk=1;
        #1; clk=0;
        #1;
    endtask
    task automatic no_effect();
        check({axil.awvalid,axil.wvalid,axil.bready,taken,result_valid} === '0,"unowned command had lower effect");
    endtask
    task automatic initialize();
        ++cases;
        reset=1; req_valid=0; req_pair=0; req_half_hi=0; req_kind=0; result_ready=0;
        req_scope_epoch=0; req_scope_base=0; req_scope_first=0; req_scope_last=0;
        axil.awready=0; axil.wready=0; axil.bvalid=0; axil.bresp=0;
        axil.arready=1; axil.rvalid=0; axil.rdata=0; axil.rresp=0;
        step();
        reset=0;
        #1;
        check(idle && req_ready && !protocol_fault,"initial empty fixed slot");
    endtask
    task automatic set_scope(input bit hi);
        req_kind=3'd7; req_pair=1; req_half_hi=hi; req_scope_epoch=32'd19;
        req_scope_base=64'h0000_0000_ffff_ffc0;
        req_scope_first=64'h0000_0001_0000_0000;
        req_scope_last=64'h0000_0001_0000_0040;
    endtask
    task automatic offer(input logic [15:0] address,input logic [31:0] data);
        req_valid=1;
        #1;
        check(req_ready,"typed or fixed legal request");
        no_effect();
        step();
        req_valid=0; req_kind=3'd2;
        // Shake every live input after the actual upper booking.
        req_pair=0; req_half_hi=0; req_scope_epoch=32'd51;
        req_scope_base='0; req_scope_first='1; req_scope_last=64'd99;
        #1;
        no_effect();
        step();
        repeat (2) begin
            check(axil.awvalid && axil.wvalid && !result_valid && !taken,"registered independent first offers");
            check(axil.awaddr===address && axil.wdata===data && axil.wstrb===4'hf,"captured fixed/typed word and full strobe");
            step();
        end
    endtask
    task automatic split(input bit w_first,input logic [15:0] address,input logic [31:0] data);
        axil.awready=!w_first; axil.wready=w_first;
        step();
        axil.awready=0; axil.wready=0;
        repeat (3) begin
            check(axil.awvalid===w_first && axil.wvalid===!w_first && !taken && !result_valid,
                  "one accepted half cannot take or pay the command");
            if (w_first) check(axil.awaddr===address,"held immutable AW");
            else check(axil.wdata===data && axil.wstrb===4'hf,"held immutable W");
            step();
        end
        axil.awready=w_first; axil.wready=!w_first;
        step();
        axil.awready=0; axil.wready=0;
    endtask
    task automatic genuine_result(input bit typed,input bit hi,input logic [2:0] kind,
                                  input logic [1:0] code,input bit late_read_fault);
        logic [31:0] epoch;
        logic [63:0] last_ticket;
        epoch=typed ? 32'd19 : '0;
        last_ticket=typed ? 64'h0000_0001_0000_0040 : '0;
        check(taken && taken_pair===typed && taken_half_hi===(typed && hi) &&
              taken_kind===(typed ? 3'd0 : kind) && taken_scope_epoch===epoch && taken_scope_last===last_ticket,
              "exact registered taken identity");
        axil.bvalid=1; axil.bresp=code; result_ready=1;
        #1;
        check(!result_valid && !axil.bready && !protocol_fault,"owned B in TAKEN cycle does not pay");
        step();
        result_ready=0;
        if (late_read_fault) axil.rvalid=1;
        repeat (3) begin
            #1;
            check(!taken && result_valid && !axil.bready && !req_ready &&
                  result_pair===typed && result_half_hi===(typed && hi) &&
                  result_kind===(typed ? 3'd0 : kind) && result_scope_epoch===epoch &&
                  result_scope_last===last_ticket && result_bresp===code,"old exact B held under new pins");
            step();
        end
        req_valid=1; result_ready=1;
        #1;
        check(axil.bready && !req_ready,"true result pays without same-edge rebooking");
        step();
        axil.bvalid=0; axil.rvalid=0; req_valid=0; result_ready=0;
        #1;
        no_effect();
        check(idle===!late_read_fault && protocol_fault===late_read_fault,"late unrelated fault parks only after old B pays");
    endtask
    task automatic refused(input bit carry);
        initialize();
        set_scope(0);
        if (carry) begin
            req_scope_base=64'hffff_ffff_ffff_ffc0; req_scope_first='0; req_scope_last=64'd64;
        end else req_scope_first=req_scope_last;
        req_valid=1;
        #1;
        check(!req_ready,"invalid full tuple never books even if low word looks legal");
        no_effect();
        step();
        req_valid=0;
        repeat (3) begin
            no_effect();
            check(protocol_fault && !idle && !req_ready,"invalid active tuple parks sticky");
            step();
        end
    endtask
    initial begin
        initialize();
        for (int unsigned k=6;k<8;++k) begin
            req_kind=3'(k);
            offer(16'h0120,k==6 ? 32'd256 : 32'd384);
            split(k==6,16'h0120,k==6 ? 32'd256 : 32'd384);
            genuine_result(0,0,3'(k),2'b00,0);
        end
        initialize();
        set_scope(0); offer(16'h0120,32'h40); split(1,16'h0120,32'h40);
        genuine_result(1,0,0,2'b00,0);
        set_scope(1); offer(16'h0124,32'd1); split(0,16'h0124,32'd1);
        genuine_result(1,1,0,2'b10,1);
        refused(0);
        refused(1);

        initialize();
        set_scope(0); offer(16'h0120,32'h40);
        axil.awready=1; step(); axil.awready=0;
        // Response at the final W acceptance edge is premature: the pair
        // is NOT registered as physically joined before that sampled edge.
        axil.bvalid=1; axil.wready=1; result_ready=1;
        #1;
        check(axil.wvalid && !axil.awvalid && !axil.bready,"raw premature B is not paid");
        step();
        axil.wready=0; axil.bvalid=0;
        check(taken && protocol_fault && !result_valid,"joined old halves do not authenticate premature B");
        step();
        axil.bvalid=1; axil.bresp=2'b00;
        repeat (3) begin
            no_effect();
            check(protocol_fault && !idle && !req_ready,"no arbitrary replacement of poisoned ID-less B");
            step();
        end
        check({accepted_aw,accepted_w,accepted_b,true_taken}==={32'd5,32'd5,32'd4,32'd5},
              "actual debt accounting across independently reset cases");
        $display("P200_SCOPED_AXIL_WRITER_PASS cases=%0d checks=%0d aw=%0d w=%0d b=%0d taken=%0d",
                 cases,checks,accepted_aw,accepted_w,accepted_b,true_taken);
        $finish;
    end
endmodule
