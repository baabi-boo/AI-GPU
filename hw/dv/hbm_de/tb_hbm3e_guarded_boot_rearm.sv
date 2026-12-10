// SPDX-License-Identifier: Apache-2.0
module tb_hbm3e_guarded_boot_rearm;
    logic clk = 0;
    logic reset, transport_ready, transport_fault;
    logic rearm_valid, rearm_ready, lower_idle;
    logic [31:0] rearm_retired_id;
    logic boot_start_valid, boot_start_ready;
    logic [31:0] boot_start_id;
    logic boot_data_valid, boot_data_ready;
    logic [31:0] boot_data_id, boot_data_addr, boot_next_addr;
    logic [511:0] boot_data;
    logic boot_rsp_valid, boot_rsp_ready, boot_rsp_fault_addr_valid;
    logic [31:0] boot_rsp_id, boot_rsp_fault_addr;
    logic [3:0] boot_rsp_status;
    logic [7:0] boot_rsp_committed_beats, boot_rsp_verified_beats;
    logic boot_mount_fire, boot_mounted, boot_quarantined, boot_protocol_fault, boot_guard_active;
    logic guard_req_valid, guard_req_ready;
    logic [1:0] guard_req_op, guard_rsp_op;
    logic [24:0] guard_req_beat;
    logic [7:0] guard_req_tag, guard_rsp_tag;
    logic [511:0] guard_req_data, guard_rsp_data;
    logic [63:0] guard_req_strobe;
    logic guard_rsp_valid, guard_rsp_ready, guard_rsp_corrected, guard_rsp_error;
    int checks = 0;
    int cases = 0;
    int req_count = 0;

    VX_hbm3e_guarded_boot_rearm #(
        .WINDOW_BASE({32'hc0,32'h80,32'h40}),
        .WINDOW_END({32'h100,32'hc0,32'h80})
    ) dut (.*);

    task automatic tick;
        #1; clk = 1; #1; clk = 0; #1;
    endtask
    task automatic need(input bit condition, input string why);
        checks++;
        if (!condition) $fatal(1, "%s", why);
    endtask
    task automatic init;
        reset = 1; transport_ready = 1; transport_fault = 0;
        rearm_valid = 0; rearm_retired_id = 0; lower_idle = 0;
        boot_start_valid = 0; boot_start_id = 0;
        boot_data_valid = 0; boot_data_id = 0; boot_data_addr = 0; boot_data = 0;
        boot_rsp_ready = 0; guard_req_ready = 0;
        guard_rsp_valid = 0; guard_rsp_op = 0; guard_rsp_tag = 0;
        guard_rsp_corrected = 0; guard_rsp_error = 0; guard_rsp_data = 0;
        tick();
        reset = 0;
        #1;
        need(!boot_mounted && !boot_quarantined && !rearm_ready, "reset state");
    endtask
    task automatic start(input logic [31:0] id);
        boot_start_id = id; boot_start_valid = 1; #1;
        need(boot_start_ready && !boot_mounted, "start accepted only off mount");
        tick();
        boot_start_valid = 0;
    endtask
    task automatic data_beat(input logic [31:0] id, addr, input logic [511:0] data);
        boot_data_id = id; boot_data_addr = addr; boot_data = data;
        boot_data_valid = 1; #1;
        need(boot_data_ready && boot_next_addr == addr, "exact stream address");
        tick();
        boot_data_valid = 0;
    endtask
    task automatic request(input bit wr, input logic [7:0] tag, input logic [24:0] beat,
                           input logic [511:0] value);
        repeat (3) begin
            #1;
            need(guard_req_valid && boot_guard_active && guard_req_op == (wr ? 2'd1 : 2'd0)
                && guard_req_tag == tag && guard_req_beat == beat,
                "guard offer identity survives backpressure");
            need(guard_req_data == (wr ? value : 512'd0)
                && guard_req_strobe == (wr ? '1 : '0), "exact whole beat versus read");
            tick();
        end
        guard_req_ready = 1;
        tick();
        guard_req_ready = 0;
        req_count++;
        need(!guard_req_valid && boot_guard_active, "registered debt after request");
    endtask
    task automatic echo(input bit wr, input logic [7:0] tag, input logic [511:0] data);
        guard_rsp_op = wr ? 2'd1 : 2'd0; guard_rsp_tag = tag;
        guard_rsp_data = data; guard_rsp_valid = 1; #1;
        need(guard_rsp_ready, "owned or explicitly diagnosed echo drained");
        tick();
        guard_rsp_valid = 0;
        #1;
    endtask
    task automatic image(input logic [31:0] id, input logic [7:0] bank);
        start(id);
        for (int j=0; j<3; ++j) begin
            logic [31:0] addr;
            logic [511:0] value;
            logic [7:0] tag;
            addr = 64 * (j + 1); tag = bank + 8'(2*j);
            value = {16{id ^ addr}};
            data_beat(id, addr, value);
            request(1, tag, addr[30:6], value);
            echo(1, tag, 0);
            request(0, tag + 1, addr[30:6], value);
            echo(0, tag + 1, value);
        end
    endtask
    task automatic pay_image(input logic [31:0] id);
        rearm_retired_id = id; rearm_valid = 1; lower_idle = 1;
        repeat (3) begin
            #1;
            need(boot_rsp_valid && boot_rsp_id == id && boot_rsp_status == 0
                && boot_rsp_committed_beats == 3 && boot_rsp_verified_beats == 3
                && !boot_rsp_fault_addr_valid && boot_rsp_fault_addr == 0
                && !boot_mounted && !rearm_ready && !boot_mount_fire, "held fresh proof");
            tick();
        end
        rearm_valid = 0; lower_idle = 0;
        boot_rsp_ready = 1; #1;
        need(boot_mount_fire, "paid exact mount");
        tick();
        boot_rsp_ready = 0;
        #1;
        need(boot_mounted && !boot_rsp_valid && !boot_guard_active, "mounted exact image");
    endtask
    task automatic rearm_first(input logic [31:0] id);
        rearm_valid = 1; rearm_retired_id = id;
        #1; need(!rearm_ready, "unproven lower idle rejected");
        tick();
        lower_idle = 1; rearm_retired_id = id - 1;
        #1; need(!rearm_ready && boot_mounted, "wrong retired ID rejected");
        tick();
        rearm_retired_id = id;
        #1; need(rearm_ready && boot_mounted, "exact paid first retirement accepted");
        tick();
        rearm_valid = 0;
        #1; need(!boot_mounted && !boot_start_ready && !guard_req_valid, "private reinit cycle fenced");
        tick();
        boot_start_valid = 1;
        boot_start_id = id; #1; need(!boot_start_ready, "equal new boot ID rejected");
        tick();
        boot_start_id = id - 1; #1; need(!boot_start_ready, "older new boot ID rejected");
        tick();
        boot_start_valid = 0;
    endtask

    initial begin
        init();
        image(31, 0); pay_image(31); rearm_first(31);
        image(32, 8'h80); pay_image(32);
        lower_idle = 1; rearm_valid = 1; rearm_retired_id = 32;
        boot_start_valid = 1; boot_start_id = 33;
        #1;
        need(!rearm_ready && !boot_start_ready && boot_mounted, "third image cannot recycle tags");
        tick();
        cases++;

        init();
        image(70, 0); pay_image(70); rearm_first(70);
        start(71); data_beat(71, 32'h40, 512'hab);
        request(1, 8'h80, 1, 512'hab);
        echo(1, 0, 0);
        need(boot_protocol_fault && boot_quarantined && boot_guard_active && !boot_rsp_valid,
            "stale first-bank echo never pays current write");
        echo(1, 8'h80, 0);
        need(boot_rsp_valid && boot_rsp_id == 71 && boot_rsp_status != 0
            && boot_rsp_committed_beats == 0 && boot_rsp_verified_beats == 0
            && !boot_mount_fire, "real current echo drains without fabricating proof");
        boot_rsp_ready = 1; tick();
        need(!boot_mounted && !boot_start_ready && !rearm_ready, "sticky fault");
        cases++;

        init();
        image(91, 0); pay_image(91);
        rearm_retired_id = 91; rearm_valid = 1; lower_idle = 1;
        #1; need(rearm_ready, "healthy exact rearm precondition");
        tick();
        transport_ready = 0;
        tick();
        transport_ready = 1; boot_start_id = 92; boot_start_valid = 1;
        #1; need(boot_quarantined && !boot_start_ready && !boot_mounted, "lifetime fault across private reinit");
        cases++;

        $display("P229_GUARDED_BOOT_REARM_PASS checks=%0d cases=%0d guard_requests=%0d",checks,cases,req_count);
        $finish;
    end
endmodule
