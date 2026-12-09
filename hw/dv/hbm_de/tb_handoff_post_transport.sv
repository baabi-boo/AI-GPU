// SPDX-License-Identifier: Apache-2.0
module tb_handoff_post_transport;
    logic clk=0, reset=1;
    logic [2:0] selected_lane=3'b100, req_valid=3'b100, result_ready=3'b001;
    wire [2:0] req_ready, taken, result_valid, debt_lane, taken_kind, result_kind;
    wire writer_taken, taken_pair, taken_half_hi, writer_result_valid, result_pair, result_half_hi;
    wire [31:0] taken_scope_epoch, result_scope_epoch;
    wire [63:0] taken_scope_last, result_scope_last;
    wire [1:0] result_bresp, warm_bresp;
    wire book_fire,release_fire,writer_idle,writer_busy,writer_fault,warm_route,handoff_fault;
    wire warm_awvalid,warm_awready,warm_wvalid,warm_wready,warm_bvalid,warm_bready;
    wire [15:0] warm_awaddr;
    wire [31:0] warm_wdata;
    wire [3:0] warm_wstrb;
    VX_cp_axil_s_if cold(), queue();
    VX_dxa_v2_b2_handoff_post_transport dut (
        .clk,.reset,.selected_lane,.req_valid,.req_ready,.fixed_kind(6'b111_110),
        .req_half_hi(1'b0),.req_scope_epoch(32'h412),.req_scope_base(64'd384),
        .req_scope_first(64'd448),.req_scope_last(64'd512),
        .taken,.writer_taken,.taken_kind,.taken_pair,.taken_half_hi,.taken_scope_epoch,.taken_scope_last,
        .result_ready,.result_valid,.writer_result_valid,.result_kind,.result_pair,.result_half_hi,
        .result_scope_epoch,.result_scope_last,.result_bresp,
        .debt_lane,.book_fire,.release_fire,.writer_idle,.writer_busy,.writer_fault,.warm_route,.handoff_fault,
        .warm_awvalid,.warm_awready,.warm_awaddr,.warm_wvalid,.warm_wready,.warm_wdata,.warm_wstrb,
        .warm_bvalid,.warm_bready,.warm_bresp,.cold,.queue
    );
    int checks=0, books=0, pays=0, lockout_samples=0, wrong_return_samples=0;
    task automatic expect_ok(input bit truth,input string label);
        checks++;
        if(!truth) $fatal(1,"%s",label);
    endtask
    task automatic tick;
        #1;
        if (!reset) begin
            if (book_fire) books++;
            if (release_fire) pays++;
        end
        clk=1; #1; clk=0; #1;
    endtask
    task automatic cold_only;
        expect_ok(!warm_route && req_ready==0 && !book_fire && !writer_busy && debt_lane==0 &&
                  !warm_awvalid && !warm_wvalid,
                  "warm live request was admitted without the paid original handoff");
        lockout_samples++;
    endtask
    task automatic cold_aw(input logic[15:0] addr);
        cold.awaddr=addr;cold.awvalid=1;queue.awready=1;#1;
        expect_ok(cold.awready&&queue.awvalid&&queue.awaddr==addr&&!warm_awready,"original AW path lost");
        cold_only();tick();cold.awvalid=0;queue.awready=0;
    endtask
    task automatic cold_w(input logic[31:0] data);
        cold.wdata=data;cold.wstrb=15;cold.wvalid=1;queue.wready=1;#1;
        expect_ok(cold.wready&&queue.wvalid&&queue.wdata==data&&queue.wstrb==15&&!warm_wready,
                  "original W path lost");
        cold_only();tick();cold.wvalid=0;queue.wready=0;
    endtask
    task automatic cold_b;
        queue.bvalid=1;queue.bresp=0;#1;
        repeat(3) begin
            expect_ok(cold.bvalid&&cold.bresp==0&&!queue.bready&&!warm_bvalid,"before pay held B was not cold");
            cold_only();tick();
        end
        cold.bready=1;#1;
        expect_ok(queue.bready&&!warm_bready,"rightful original B did not pay");
        cold_only();tick();
        queue.bvalid=0;cold.bready=0;#1;
    endtask
    task automatic cold_read;
        cold.arvalid=1;cold.araddr=16'h1350;queue.arready=1;
        cold.rready=1;queue.rvalid=1;queue.rdata=32'h76AB3210;queue.rresp=2;#1;
        expect_ok(queue.arvalid&&queue.araddr==16'h1350&&cold.arready&&
                  cold.rvalid&&cold.rdata==32'h76AB3210&&cold.rresp==2&&queue.rready,
                  "independent original read path was not forwarded");
        cold.arvalid=0;queue.arready=0;cold.rready=0;queue.rvalid=0;
    endtask
    initial begin
        {cold.awvalid,cold.awaddr,cold.wvalid,cold.wdata,cold.wstrb,cold.bready}='0;
        {cold.arvalid,cold.araddr,cold.rready}='0;
        {queue.awready,queue.wready,queue.bvalid,queue.bresp}='0;
        {queue.arready,queue.rvalid,queue.rdata,queue.rresp}='0;
        tick(); reset=0; #1;
        cold_only();cold_read();
        cold_aw(16'h0120);cold_w(32'd128);cold_b();
        cold_only();
        cold_w(32'd0);cold_aw(16'h0124);cold_b();
        expect_ok(warm_route&&req_ready==3'b100&&book_fire&&books==0,
                  "actual original HI pay did not authorize the held warm request");
        cold_read();tick();
        req_valid=0;selected_lane=3'b001;
        expect_ok(writer_busy&&debt_lane==3'b100&&books==1,"typed scope was not booked exactly once");
        tick();
        queue.awready=1;#1;
        expect_ok(warm_awvalid&&warm_awready&&warm_awaddr==16'h0120&&queue.awvalid&&queue.awaddr==16'h0120,
                  "physical scoped LO address did not traverse the registered handoff");
        expect_ok(warm_wvalid&&!warm_wready&&warm_wdata==512&&warm_wstrb==15,
                  "physical scoped LO payload did not stay offered while W stalled");
        tick();queue.awready=0;queue.wready=1;#1;
        expect_ok(!queue.awvalid&&queue.wvalid&&queue.wdata==512&&queue.wstrb==15
                  &&warm_wvalid&&warm_wready,"actual W lost after independent AW pay");
        tick();queue.wready=0;
        expect_ok(writer_taken&&taken==3'b100&&taken_pair&&!taken_half_hi&&taken_kind==0&&
                  taken_scope_epoch==32'h412&&taken_scope_last==512,"joined writer emitted a wrong taken identity");
        tick();
        queue.bvalid=1;queue.bresp=2;#1;
        repeat(4) begin
            expect_ok(warm_bvalid&&warm_bresp==2&&writer_result_valid&&result_valid==3'b100&&
                      result_pair&&!result_half_hi&&result_kind==0&&result_scope_epoch==32'h412&&
                      result_scope_last==512&&result_bresp==2&&!queue.bready&&!warm_bready&&
                      !release_fire&&pays==0&&!cold.bvalid,
                      "eager nonowner readiness paid or corrupted the original physical B");
            wrong_return_samples++;
            tick();
        end
        result_ready=3'b101;#1;
        expect_ok(queue.bready&&warm_bready&&release_fire,"rightful owner's B did not pay");
        tick();queue.bvalid=0;result_ready=0;#1;
        expect_ok(books==1&&pays==1&&!writer_busy&&debt_lane==0&&writer_idle&&warm_route
                  &&!handoff_fault&&!writer_fault&&!writer_result_valid,
                  "warm transport did not return idle after the single held result");
        $display("HANDOFF_POST_TRANSPORT_PASS checks=%0d lockout=%0d wrong_return=%0d books=%0d pays=%0d",
                 checks,lockout_samples,wrong_return_samples,books,pays);
        $finish;
    end
endmodule
