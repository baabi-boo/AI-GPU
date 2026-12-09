// SPDX-License-Identifier: Apache-2.0
module tb_p185_lmem64_lsu_lease;
    logic clk=0, reset=0;
    logic acquire_valid=0;
    wire acquire_ready, snapshot_start_valid;
    logic snapshot_start_ready=0, snapshot_result_paid=0;
    wire snapshot_owns;
    logic host_req_valid=0, host_native_ready=0, host_response_paid=0;
    wire host_request_open, host_response_owned, protocol_fault;
    int checks=0;

    VX_dxa_v2_lmem64_lsu_lease dut(.*);

    task automatic ck(input bit ok,input string why);
        if(!ok)$fatal(1,"%s",why);
        ++checks;
    endtask

    task automatic tick();
        #1 clk=1; #1 clk=0; #1;
    endtask

    task automatic restart();
        reset=1;
        acquire_valid=0; snapshot_start_ready=0; snapshot_result_paid=0;
        host_req_valid=0;host_native_ready=0;host_response_paid=0;
        tick();reset=0;#1;
        ck(!snapshot_owns && host_request_open && !host_response_owned && !protocol_fault,"reset left old debt");
    endtask

    initial begin
        restart();
        acquire_valid=1;host_req_valid=1;host_native_ready=1;#1;
        ck(snapshot_start_valid && !acquire_ready && !host_request_open,"fresh competing request exposed");
        tick();
        ck(snapshot_start_valid && !snapshot_owns,"unaccepted lease took ownership");
        snapshot_start_ready=1;tick();acquire_valid=0; #1;
        ck(snapshot_owns && !host_request_open && !host_response_owned,"snapshot not exclusive");
        snapshot_result_paid=1;tick();snapshot_result_paid=0;#1;
        ck(!snapshot_owns && host_request_open,"paid snapshot did not restore host route");

        restart();
        host_req_valid=1;host_native_ready=0;tick();
        acquire_valid=1;snapshot_start_ready=1;#1;
        ck(host_request_open && !snapshot_start_valid && !acquire_ready,"stalled native host offer retracted");
        repeat(3)begin tick();ck(host_request_open && !snapshot_owns,"stall changed lease topology");end
        host_native_ready=1;tick();host_req_valid=0;#1;
        ck(!host_request_open && host_response_owned && !snapshot_start_valid,"host debt not owned");
        host_response_paid=1;tick();host_response_paid=0;#1;
        ck(!host_response_owned && snapshot_start_valid && !snapshot_owns,"prior payment did not open lease");
        tick();acquire_valid=0;#1;
        ck(snapshot_owns && !host_response_owned && !protocol_fault,"lease ignored closed debt");

        restart();
        snapshot_result_paid=1;tick();snapshot_result_paid=0;
        acquire_valid=1;snapshot_start_ready=1;#1;
        ck(protocol_fault && !snapshot_owns && !acquire_ready && !host_request_open,"unowned result opened route");

        restart();
        host_req_valid=1;host_native_ready=0;tick();
        host_req_valid=0;tick();
        ck(protocol_fault && host_request_open && !acquire_ready,"withdrawn visible offer hid a fault");
        host_req_valid=1;host_native_ready=1;tick();host_req_valid=0;
        host_response_paid=1;tick();host_response_paid=0;
        acquire_valid=1;snapshot_start_ready=1;#1;
        ck(protocol_fault && !host_response_owned && !snapshot_owns && !acquire_ready,
           "fault erased older debt or opened new work");

        $display("P185_LMEM64_LSU_LEASE_PASS checks=%0d cases=4",checks);
        $finish;
    end
endmodule
