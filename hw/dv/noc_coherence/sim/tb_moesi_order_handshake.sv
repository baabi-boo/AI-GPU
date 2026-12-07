// SPDX-License-Identifier: Apache-2.0
module tb_moesi_order_handshake;
    import VX_l2_moesi_pkg::*;
    bit clk, reset = 1, issue_ready, bypass_ready, active_valid;
    logic issue_valid, bypass_valid, req_ready;
    l2_coh_req_t incoming = '0;
    l2_coh_req_t issued, bypassed;
    int normal_xfers = 0;
    int bypass_xfers = 0;
    int checks = 0;

    VX_l2_coh_order_q #(.Q_DEPTH(4), .ACTIVE_DEPTH(2)) queue (
        .clk, .reset, .req_in(incoming), .req_ready,
        .issue_valid, .issue_ready, .issue_req(issued), .issue_was_requeued(),
        .lookup_pending_valid(1'b0), .lookup_pending_addr('0),
        .evaluation_pending_valid(1'b0), .evaluation_pending_addr('0),
        .fsm_request_valid(1'b0), .fsm_request_addr('0),
        .active_alloc_valid(active_valid), .active_alloc_addr(48'h800),
        .active_alloc_txn_id(8'd1), .active_alloc_state(DIR_ST_IM_AD),
        .active_retire_valid(1'b0), .active_retire_addr('0), .active_retire_txn_id('0),
        .race_bypass_valid(bypass_valid), .race_bypass_ready(bypass_ready), .race_bypass_req(bypassed),
        .q_empty(), .q_full(), .q_occ_count(), .conflict_stalls_out(), .ooo_bypasses_out(), .retired_txns_out()
    );

    task automatic check(input logic good, input string name);
        if (!good) $fatal(1, "%s", name);
        ++checks;
    endtask

    task automatic cycle;
        #1;
        if (issue_valid && issue_ready) begin
            check(issued.txn_id == 8'd7, "unexpected normal transaction");
            ++normal_xfers;
        end
        if (bypass_valid && bypass_ready) begin
            check(bypassed.txn_id == 8'd8, "unexpected bypass transaction");
            ++bypass_xfers;
        end
        clk = 1;
        #1 clk = 0;
        #1;
    endtask

    initial begin
        cycle();
        reset = 0;
        active_valid = 1;
        incoming.valid = 1;
        incoming.op = COH_REQ_GETS;
        incoming.addr = 48'h400;
        incoming.txn_id = 8'd7;
        #1;
        check(req_ready, "normal request can enqueue");
        cycle();

        active_valid = 0;
        incoming.op = COH_REQ_PUTM;
        incoming.addr = 48'h800;
        incoming.txn_id = 8'd8;
        #1;
        check(req_ready, "writeback can enqueue");
        cycle();

        incoming = '0;
        check(issue_valid && !bypass_valid, "normal issue pending as bypass input becomes eligible");
        issue_ready = 1;
        bypass_ready = 1;
        repeat (4) cycle();
        check(normal_xfers == 1 && bypass_xfers == 1, "both output channels transferred exactly once");
        $display("CHECKS_PASSED=%0d CHECKS_FAILED=0 SVA_FAILURES=0", checks);
        $finish;
    end
endmodule
