// SPDX-License-Identifier: Apache-2.0
module tb_second_source_guard_namespace;
    localparam logic [127:0] CONFIG_CLASSES = (128'b1<<7'h58) | (128'b1<<7'h65) |
                                                (128'b1<<7'h5b) | (128'b1<<7'h66);
    logic clk = 0, reset, first_close_take, second_route_live, source_start_take;
    logic [1:0] first_req_valid, first_req_take, first_rsp_valid, first_rsp_take;
    logic [1:0][1:0] first_req_op, first_rsp_op;
    logic [1:0][7:0] first_req_tag, first_rsp_tag;
    logic [31:0] source_bytes;
    logic [127:0] source_cfg_classes;
    wire first_namespace_ready, source_budget_ok, protocol_fault;
    wire [1:0][255:0] retired_guard_full, current_guard_full;
    wire [1:0][127:0] retired_guard_classes;
    wire [1:0] slot_idle, foreign_head;

    logic [1:0] adapter_req_valid, adapter_rsp_ready;
    wire [1:0] adapter_req_ready, adapter_rsp_valid;
    logic [1:0][1:0] adapter_req_op;
    logic [1:0][24:0] adapter_req_beat;
    logic [1:0][7:0] adapter_req_tag;
    logic [1:0][511:0] adapter_req_data;
    logic [1:0][63:0] adapter_req_strobe;
    wire [1:0][1:0] adapter_rsp_op;
    wire [1:0][7:0] adapter_rsp_tag;
    wire [1:0][511:0] adapter_rsp_data;
    wire [1:0] adapter_rsp_corrected, adapter_rsp_error;

    wire [1:0] guard_req_valid, guard_rsp_ready;
    logic [1:0] guard_req_ready, guard_rsp_valid;
    wire [1:0][1:0] guard_req_op;
    wire [1:0][24:0] guard_req_beat;
    wire [1:0][7:0] guard_req_tag;
    wire [1:0][511:0] guard_req_data;
    wire [1:0][63:0] guard_req_strobe;
    logic [1:0][1:0] guard_rsp_op;
    logic [1:0][7:0] guard_rsp_tag;
    logic [1:0][511:0] guard_rsp_data;
    logic [1:0] guard_rsp_corrected, guard_rsp_error;
    VX_dxa_v2_second_source_guard_namespace dut (.*);

    integer checks=0;
    task automatic ck(input bit good,input string msg);
        checks++;
        if (!good) $fatal(1,"%s",msg);
    endtask
    task automatic tick;
        #5 clk=1; #5 clk=0;
    endtask
    task automatic init;
        {reset,first_close_take,second_route_live,source_start_take}=4'b1000;
        {first_req_valid,first_req_take,first_rsp_valid,first_rsp_take,first_req_op,first_rsp_op,
         first_req_tag,first_rsp_tag,adapter_req_valid,adapter_rsp_ready,adapter_req_op,adapter_req_beat,
         adapter_req_tag,adapter_req_data,adapter_req_strobe,guard_req_ready,guard_rsp_valid,
         guard_rsp_op,guard_rsp_tag,guard_rsp_data,guard_rsp_corrected,guard_rsp_error}='0;
        source_bytes=32'd192; source_cfg_classes=CONFIG_CLASSES;
        tick(); reset=0; #1;
    endtask
    task automatic earlier(input logic [7:0] tag);
        first_req_valid=1; first_req_take=1; first_req_tag[0]=tag; tick();
        {first_req_valid,first_req_take}='0;
        first_rsp_valid=1; first_rsp_take=1; first_rsp_tag[0]=tag; tick();
        {first_rsp_valid,first_rsp_take}='0; #1;
    endtask
    task automatic switch_after_close;
        first_close_take=1; tick(); first_close_take=0; second_route_live=1; #1;
    endtask
    task automatic start;
        ck(source_budget_ok===1'b1,"full aperture has conservative budget");
        source_start_take=1; tick(); source_start_take=0; #1;
        ck(source_budget_ok===1'b0,"no second source start");
    endtask

    logic [1:0][7:0] tags;
    initial begin
        init(); earlier(8'h82); earlier(8'hd0); earlier(8'hd0);
        switch_after_close();
        ck(first_namespace_ready===1'b1 && retired_guard_full[0][8'h82]===1'b1
            && retired_guard_full[0][8'hd0]===1'b1 && retired_guard_full[1]==0,
            "actual full ledger including repeated old tag and witnessed empty lane");
        start();
        for (int i=0;i<30;i++) begin
            adapter_rsp_ready=0;
            adapter_req_valid=3; adapter_req_beat={25'(9+i%3),25'(9+(i+1)%3)};
            adapter_req_tag={8'(i),8'(i)}; guard_req_ready=2'bx0; #1;
            tags=guard_req_tag; tick();
            ck(guard_req_valid===2'b11 && guard_req_tag===tags && adapter_req_ready===0
                && guard_req_op===0 && guard_req_beat===adapter_req_beat
                && {guard_req_data,guard_req_strobe}===0,"stable truly offered token/op/span under independent RAW stalls");
            ck(tags[0][0]===0 && tags[1][0]===1 && tags[0]!==8'h82 && tags[0]!==8'hd0,
                "even/odd unique new tag avoids retired class");
            guard_req_ready=3; tick(); adapter_req_valid=0;
            ck(slot_idle===0,"both real requests booked independent debt");
            guard_rsp_valid=3; guard_rsp_tag=tags; guard_rsp_data={512'hcafe,512'hface}; #1;
            ck(adapter_rsp_valid===3 && adapter_rsp_tag===adapter_req_tag &&
                adapter_rsp_data===guard_rsp_data && guard_rsp_ready===0 && {adapter_rsp_corrected,adapter_rsp_error}===0,
                "exact inverse holds under blocked true reply");
            adapter_rsp_ready=3; tick(); guard_rsp_valid=0; #1;
            ck(slot_idle===3 && protocol_fault===0 && current_guard_full[0][tags[0]] &&
                current_guard_full[1][tags[1]],"only actual booked responses and full tag audit");
        end
        ck($countones(current_guard_full[0])==30 && $countones(current_guard_full[1])==30,
            "not capped at three whole-aperture beats; no reuse");

        init(); earlier(8'h82); switch_after_close(); start();
        adapter_req_valid=1; adapter_req_beat[0]=9; adapter_req_tag[0]=0; guard_req_ready=1;
        #1; tags=guard_req_tag; tick(); adapter_req_valid=0; adapter_rsp_ready=1;
        guard_rsp_valid=1; guard_rsp_tag[0]=8'h82; guard_rsp_data[0]=512'hdead; #1;
        ck(foreign_head===1 && adapter_rsp_valid===1 && adapter_rsp_op[0]===3 &&
            adapter_rsp_tag[0]===8'hff && adapter_rsp_data[0]===0,
            "actual old stale head cannot alias adapter internal token");
        tick();
        ck(slot_idle[0]===0 && protocol_fault===1,"stale response did not erase booked debt");
        guard_rsp_tag[0]=tags[0]; guard_rsp_data[0]=512'hface; #1;
        ck(adapter_rsp_op[0]===0 && adapter_rsp_tag[0]===0 && adapter_rsp_data[0]===512'hface,
            "later exact rightful head can drain into faulted stock owner");
        tick(); guard_rsp_valid=0; #1;
        ck(slot_idle===3 && protocol_fault===1,"rightful drain cannot clear sticky fault");

        init();
        for (int i=1;i<=40;i++) earlier(8'(2*i));
        switch_after_close();
        ck(first_namespace_ready===1 && source_budget_ok===0,"finite fresh even space exhausts before source start");

        init(); first_req_valid=1; first_req_take=1; first_req_tag[0]=8'h82; tick();
        first_req_valid=0; first_req_take=0; switch_after_close();
        ck(first_namespace_ready===0 && source_budget_ok===0 && protocol_fault===1,
            "logical close cannot erase real first debt");
        $display("P246_SECOND_SOURCE_GUARD_NAMESPACE_PASS checks=%0d",checks);
        $finish;
    end
endmodule
