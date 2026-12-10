// SPDX-License-Identifier: Apache-2.0
module tb_hbm3e_guarded_boot_rearm_four_state;
    logic clk=0, reset;
    logic transport_ready, transport_fault;
    logic rearm_valid, rearm_ready, lower_idle;
    logic [31:0] rearm_retired_id;
    logic boot_start_valid, boot_start_ready;
    logic [31:0] boot_start_id;
    logic boot_mounted, boot_quarantined, boot_protocol_fault;
    logic guard_rsp_valid, guard_rsp_ready;
    logic boot_data_valid, boot_rsp_ready, guard_req_ready;
    logic [1:0] guard_rsp_op;
    logic [7:0] guard_rsp_tag;
    int checks=0;

    VX_hbm3e_guarded_boot_rearm #(
        .WINDOW_BASE({32'hc0,32'h80,32'h40}), .WINDOW_END({32'h100,32'hc0,32'h80})
    ) dut (
        .clk, .reset, .transport_ready, .transport_fault,
        .rearm_valid, .rearm_ready, .rearm_retired_id, .lower_idle,
        .boot_start_valid, .boot_start_ready, .boot_start_id,
        .boot_data_valid, .boot_data_ready(), .boot_data_id(32'd0), .boot_data_addr(32'd0),
        .boot_data(512'd0), .boot_next_addr(), .boot_rsp_valid(), .boot_rsp_ready, .boot_rsp_id(),
        .boot_rsp_status(), .boot_rsp_committed_beats(), .boot_rsp_verified_beats(), .boot_rsp_fault_addr_valid(),
        .boot_rsp_fault_addr(), .boot_mount_fire(), .boot_mounted, .boot_quarantined, .boot_protocol_fault,
        .boot_guard_active(), .guard_req_valid(), .guard_req_ready, .guard_req_op(), .guard_req_beat(),
        .guard_req_tag(), .guard_req_data(), .guard_req_strobe(), .guard_rsp_valid, .guard_rsp_ready,
        .guard_rsp_op, .guard_rsp_tag, .guard_rsp_data(512'd0), .guard_rsp_corrected(1'b0), .guard_rsp_error(1'b0)
    );

    task automatic tick;
        #1; clk=1; #1; clk=0; #1;
    endtask
    task automatic need(input logic ok,input string why);
        checks++;
        if (ok !== 1'b1) $fatal(1,"%s",why);
    endtask
    task automatic init;
        release dut.leaf_mounted;
        reset=1; transport_ready=1; transport_fault=0;
        rearm_valid=0; rearm_retired_id=31; lower_idle=1;
        boot_start_valid=0; boot_start_id=31;
        guard_rsp_valid=0; guard_rsp_op=0; guard_rsp_tag=0;
        boot_data_valid=0; boot_rsp_ready=0; guard_req_ready=0;
        tick(); reset=0; boot_start_valid=1;
        tick(); boot_start_valid=0;
        force dut.leaf_mounted=1'b1;
        #1;
        need(boot_mounted===1'b1 && boot_protocol_fault===1'b0,"controlled mounted leaf prerequisites");
    endtask
    task automatic reject(input logic valid,input logic [7:0] tag,input logic [1:0] op);
        init();
        guard_rsp_valid=valid; guard_rsp_tag=tag; guard_rsp_op=op;
        rearm_valid=1;
        #1;
        need(guard_rsp_ready===1'b1 && dut.exact_bank_rsp_valid===1'b0,"untrusted raw head must not reach leaf");
        need(boot_protocol_fault===1'b1 && boot_quarantined===1'b1 &&
             rearm_ready===1'b0 && boot_mounted===1'b0,"reject immediately without treating it as quiet");
        tick(); guard_rsp_valid=0;
        #1;
        need(boot_protocol_fault===1'b1 && boot_quarantined===1'b1,"diagnostic sticky after head disappeared");
    endtask
    initial begin
        reject(1'b1,8'bx0000000,2'd1);
        reject(1'b1,8'b000000x0,2'd1);
        reject(1'b1,8'd0,2'bx1);
        reject(1'bx,8'd0,2'd1);
        init();
        lower_idle=1'bx; rearm_valid=1;
        #1;
        need(rearm_ready===1'b0 && boot_protocol_fault===1'b0,"unknown drain witness cannot authorize");
        lower_idle=1; rearm_retired_id=32'bx;
        #1;
        need(rearm_ready===1'b0,"unknown retired ID cannot authorize");
        rearm_retired_id=31;
        #1;
        need(rearm_ready===1'b1,"known exact owned rearm remains available");
        reset=1'bx;
        guard_rsp_valid=1; boot_data_valid=1; boot_rsp_ready=1; guard_req_ready=1;
        #1;
        need(dut.leaf_reset===1'b0 && dut.u_one_image.guard_req_ready===1'b0
             && dut.u_one_image.boot_data_valid===1'b0 && dut.u_one_image.boot_rsp_ready===1'b0
             && dut.exact_bank_rsp_valid===1'b0,"unknown reset freezes handshakes without private reset");
        need(guard_rsp_ready===1'b0 && rearm_ready===1'b0 && boot_mounted===1'b0,
             "unknown platform reset leaks no public handshake");
        tick();
        guard_rsp_valid=0; boot_data_valid=0; boot_rsp_ready=0; guard_req_ready=0;
        reset=0;
        #1;
        need(boot_mounted===1'b1 && dut.accepted_id_q===32'd31 && rearm_ready===1'b1,
             "known reset return retained first-bank mount and original identity");
        $display("P229_GUARDED_BOOT_REARM_4STATE_PASS checks=%0d",checks);
        $finish;
    end
endmodule
