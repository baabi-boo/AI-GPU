// SPDX-License-Identifier: Apache-2.0
module tb_dxa_paid_source_boot_rearm_owner;
    localparam logic [31:0] BOOT = 32'h51289, EPOCH = 32'hbb106;
    logic clk = 0;
    logic reset, independent_fault, first_boot_paid, first_import_taken, old_source_close_paid;
    logic [31:0] first_boot_id, first_import_epoch, closed_boot_id, closed_import_epoch;
    logic rearm_request_valid, rearm_request_ready, authorized_rearm_valid, authorized_rearm_ready;
    logic [31:0] rearm_retired_id, authorized_retired_id;
    logic second_boot_lifetime, protocol_fault;
    int checks = 0;
    VX_dxa_v2_paid_source_boot_rearm_owner dut (.*);

    task automatic tick;
        #1; clk = 1; #1; clk = 0; #1;
    endtask
    task automatic need(input bit condition, input string reason);
        checks++;
        if (!condition) $fatal(1, "%s", reason);
    endtask
    task automatic init;
        reset=1; independent_fault=0; first_boot_paid=0; first_import_taken=0;
        old_source_close_paid=0; first_boot_id=BOOT; first_import_epoch=EPOCH;
        closed_boot_id=BOOT; closed_import_epoch=EPOCH; rearm_request_valid=0;
        rearm_retired_id=BOOT; authorized_rearm_ready=0;
        tick();
        reset=0;
    endtask
    task automatic own_boot_and_import;
        first_boot_paid=1;
        tick();
        first_boot_paid=0;
        first_import_taken=1;
        tick();
        first_import_taken=0;
        #1;
        need(!protocol_fault && !authorized_rearm_valid && !second_boot_lifetime,
            "prior boot and import alone must not authorize restart");
    endtask
    initial begin
        init(); own_boot_and_import();
        rearm_request_valid=1;
        authorized_rearm_ready=1;
        repeat (3) begin
            #1;
            need(!authorized_rearm_valid && !rearm_request_ready, "unpaid source close cannot unlock rearm");
            tick();
        end
        old_source_close_paid=1;
        #1;
        need(!authorized_rearm_valid && !rearm_request_ready, "same-edge close is not prior payment");
        tick();
        old_source_close_paid=0; authorized_rearm_ready=0;
        repeat (5) begin
            #1;
            need(authorized_rearm_valid && authorized_retired_id==BOOT
                && !rearm_request_ready && !second_boot_lifetime, "stable authorization under lower backpressure");
            tick();
        end
        authorized_rearm_ready=1;
        #1;
        need(rearm_request_ready && authorized_rearm_valid, "authorized exact rearm pays");
        tick();
        need(second_boot_lifetime && !rearm_request_ready && !authorized_rearm_valid,
            "rearm was not single-use");
        independent_fault=1; tick(); independent_fault=0; #1;
        need(protocol_fault && second_boot_lifetime && !rearm_request_ready,
            "late fault must not reroute second boot observations");

        init(); own_boot_and_import();
        old_source_close_paid=1; closed_import_epoch=EPOCH+1;
        tick();
        old_source_close_paid=0;
        rearm_request_valid=1; authorized_rearm_ready=1; #1;
        need(protocol_fault && !rearm_request_ready && !authorized_rearm_valid && !second_boot_lifetime,
            "stale close epoch fabricated an authorization");

        init(); own_boot_and_import();
        old_source_close_paid=1;
        tick();
        old_source_close_paid=0;
        rearm_request_valid=1; rearm_retired_id=BOOT+1; authorized_rearm_ready=1;
        #1;
        need(!protocol_fault && !authorized_rearm_valid && !rearm_request_ready,
            "wrong host identity was accepted or poisoned correct authorization");
        tick();
        rearm_retired_id=BOOT;
        independent_fault=1;
        #1;
        need(!protocol_fault && !authorized_rearm_valid && !rearm_request_ready,
            "same-edge independent fault failed to veto rearm");
        tick();
        need(protocol_fault && !second_boot_lifetime, "vetoed rearm entered second lifetime");

        $display("P230_PAID_SOURCE_BOOT_REARM_OWNER_PASS checks=%0d cases=3",checks);
        $finish;
    end
endmodule
