// SPDX-License-Identifier: Apache-2.0
module tb_dxa_second_stock_lease_authority;
    logic clk=0, reset, independent_fault, first_close_paid, second_boot_paid;
    logic [31:0] first_close_id, second_boot_id;
    logic prepare_valid, prepare_ready, stock_prepare_valid, stock_prepare_ready, stock_allocation_live;
    logic [31:0] prepare_id, stock_prepare_rsp_id, confirmed_prepare_id, confirmed_boot_id;
    logic stock_prepare_rsp_paid, second_lease_confirmed, protocol_fault;
    logic [1:0] stock_prepare_rsp_status, stock_prepare_rsp_seen;
    int checks=0;
    VX_dxa_v2_second_stock_lease_authority dut(.*);

    task automatic tick;
        #1;clk=1;#1;clk=0;#1;
    endtask
    task automatic need(input logic ok, input string msg);
        checks++;
        if(ok!==1'b1) $fatal(1,"%s",msg);
    endtask
    task automatic init;
        reset=1; independent_fault=0; first_close_paid=0; first_close_id=7;
        second_boot_paid=0; second_boot_id=237;
        prepare_valid=0; prepare_id=8; stock_prepare_ready=1; stock_allocation_live=0;
        stock_prepare_rsp_paid=0; stock_prepare_rsp_id=8; stock_prepare_rsp_status=0; stock_prepare_rsp_seen=3;
        tick();reset=0;
    endtask
    task automatic authorize;
        first_close_paid=1;tick();first_close_paid=0;
        prepare_valid=1;#1;
        need(!prepare_ready && !stock_prepare_valid,"retired lease alone cannot arm a new setup");
        second_boot_paid=1;#1;
        need(!prepare_ready && !stock_prepare_valid,"no same-edge implication from unpaid/being paid boot");
        tick();second_boot_paid=0;
    endtask
    initial begin
        init();authorize();
        prepare_id=7;#1;
        need(!prepare_ready && !stock_prepare_valid,"old allocated cookie was recycled");
        prepare_id=8;stock_prepare_ready=0;
        repeat(4) begin tick();need(stock_prepare_valid && !prepare_ready,"real stock backpressure lost offer");end
        stock_prepare_ready=1;#1;
        need(stock_prepare_valid && prepare_ready,"new cookie should pay only at true stock admission");
        tick();prepare_valid=0;
        repeat(3) begin tick();need(!prepare_ready && !second_lease_confirmed,"unpaid stock proof published lease");end
        stock_prepare_rsp_paid=1;tick();stock_prepare_rsp_paid=0;
        #1;need(!second_lease_confirmed && !protocol_fault,"before actual stock live the new receipt is not enough");
        stock_allocation_live=1;tick();
        need(second_lease_confirmed && confirmed_prepare_id==8 && confirmed_boot_id==237 && !prepare_ready,
             "independent actual stock live failed to qualify exact second lease");

        init();authorize();tick();prepare_valid=0;
        stock_prepare_rsp_paid=1;stock_prepare_rsp_id=9;tick();stock_prepare_rsp_paid=0;
        stock_allocation_live=1;tick();
        need(protocol_fault && !second_lease_confirmed,"foreign paid stock tuple manufactured confirmation");

        init();authorize();tick();prepare_valid=0;
        stock_prepare_rsp_paid=1;tick();stock_prepare_rsp_paid=0;tick();
        need(protocol_fault && !second_lease_confirmed,"nominal receipt without actual allocation was trusted");

        init();authorize();
        independent_fault=1;#1;
        need(!prepare_ready && !stock_prepare_valid && !protocol_fault,"live fault failed local veto");
        tick();
        need(protocol_fault && !prepare_ready,"fault not recorded after veto");
        $display("P231_SECOND_STOCK_LEASE_AUTH_PASS checks=%0d cases=4",checks);
        $finish;
    end
endmodule
