// SPDX-License-Identifier: Apache-2.0

// Pin-level verification of the egress owner. The driver supplies modeled
// prior receipts, TMEM words and AXI/window completions, not a mounted stack.
module tb_dxa_v2_tmem_result_egress_owner;
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;

    localparam logic [7:0] COMPUTE_ID = 8'hba, EXPORT_ID = 8'he3;
    localparam logic [1:0] OKAY = 2'b00, SLVERR = 2'b10;
    localparam logic [2:0] WINDOW_OK = 3'd0, WINDOW_MEDIA_ERROR = 3'd5;

    logic clk, reset, p146_protocol_fault, p146_result_access;
    logic window_installed, window_protocol_fault;
    logic compute_fire, p146_result_fire;
    logic [7:0] compute_tag, p146_result_tag;
    logic [1:0] p146_result_status, p146_result_tile_status;
    logic p146_result_tile_paid, p146_result_tmem_paid;
    tcu_v2_fp_flags_t p146_result_tile_flags;
    tmem_status_e p146_result_tmem_status;
    logic [7:0] p146_result_write_mask;

    logic export_cmd_valid, export_cmd_ready;
    logic [7:0] export_cmd_result_tag, export_cmd_tag;
    logic ld_terminal_allow, b_terminal_allow;
    logic result_ld_valid, result_ld_ready;
    logic [7:0] result_ld_tag, result_ld_rsp_tag, result_ld_rsp_lane_mask;
    logic result_ld_rsp_valid, result_ld_rsp_ready, result_ld_rsp_last;
    logic result_ld_rsp_ecc_ce, result_ld_rsp_ecc_ue;
    tmem_status_e result_ld_rsp_status;
    logic [7:0][63:0] result_ld_rsp_data;

    logic s_awvalid, s_awready, s_awlock;
    logic [47:0] s_awaddr;
    logic [7:0] s_awid, s_awlen;
    logic [2:0] s_awsize;
    logic [1:0] s_awburst;
    logic s_wvalid, s_wready, s_wlast;
    logic [511:0] s_wdata;
    logic [63:0] s_wstrb;
    logic s_bvalid, s_bready;
    logic [7:0] s_bid;
    logic [1:0] s_bresp;

    logic window_result_valid, window_result_corrected;
    logic [1:0] window_result_op;
    logic [7:0] window_result_tag;
    logic [2:0] window_result_status;
    logic export_rsp_valid, export_rsp_ready, export_rsp_ld_paid;
    logic [7:0] export_rsp_tag, export_rsp_result_tag;
    logic [1:0] export_rsp_status;
    tmem_status_e export_rsp_ld_status;
    logic export_rsp_ld_ecc_ce, export_rsp_ld_ecc_ue, export_rsp_write_paid;
    logic [2:0] export_rsp_write_status;
    logic export_rsp_b_paid;
    logic [1:0] export_rsp_b_status;
    logic busy, parked, protocol_fault;

    VX_dxa_v2_tmem_result_egress_owner u_dut (.*);

    int unsigned checks, cycles, scenarios;
    int unsigned orig_compute, orig_result, exp_cmd, ld_requests, ld_returns;
    int unsigned aw_count, w_count, b_count, window_writes, window_reads, public_count;

    function automatic logic [63:0] expected_word(input int i);
        return 64'hfc7005b983c1472e ^ (64'h10516a38b272c60d * 64'(i + 1));
    endfunction

    task automatic ck(input logic ok, input string reason);
        if (ok !== 1'b1)
            $fatal(1, "P147 unit case=%0d cycle=%0d: %s", scenarios+1, cycles, reason);
        checks++;
    endtask

    task automatic tick;
        #1;
        if (!reset) begin
            if (compute_fire) orig_compute++;
            if (p146_result_fire) orig_result++;
            if (export_cmd_valid && export_cmd_ready) exp_cmd++;
            if (result_ld_valid && result_ld_ready) ld_requests++;
            if (result_ld_rsp_valid && result_ld_rsp_ready) ld_returns++;
            if (s_awvalid && s_awready) aw_count++;
            if (s_wvalid && s_wready) w_count++;
            if (s_bvalid && s_bready) b_count++;
            if (window_result_valid && window_result_op == 2'd1) window_writes++;
            if (window_result_valid && window_result_op == 2'd0) window_reads++;
            if (export_rsp_valid && export_rsp_ready) public_count++;
        end
        cycles++;
        clk = 1;
        #1;
        clk = 0;
    endtask

    task automatic reset_case;
        reset = 1;
        p146_protocol_fault = 0;
        p146_result_access = 0;
        window_installed = 0;
        window_protocol_fault = 0;
        compute_fire = 0;
        compute_tag = COMPUTE_ID;
        p146_result_fire = 0;
        p146_result_tag = COMPUTE_ID;
        p146_result_status = 2'd0;
        p146_result_tile_paid = 1;
        p146_result_tile_status = 2'd0;
        p146_result_tile_flags = '0;
        p146_result_tmem_paid = 1;
        p146_result_tmem_status = TMEM_STATUS_OK;
        p146_result_write_mask = 8'hff;
        export_cmd_valid = 0;
        export_cmd_result_tag = COMPUTE_ID;
        export_cmd_tag = EXPORT_ID;
        ld_terminal_allow = 0;
        b_terminal_allow = 0;
        result_ld_ready = 0;
        result_ld_rsp_valid = 0;
        result_ld_rsp_tag = EXPORT_ID;
        result_ld_rsp_status = TMEM_STATUS_OK;
        for (int i = 0; i < 8; ++i) result_ld_rsp_data[i] = expected_word(i);
        result_ld_rsp_lane_mask = 8'hff;
        result_ld_rsp_last = 1;
        result_ld_rsp_ecc_ce = 0;
        result_ld_rsp_ecc_ue = 0;
        s_awready = 0;
        s_wready = 0;
        s_bvalid = 0;
        s_bid = EXPORT_ID;
        s_bresp = OKAY;
        window_result_valid = 0;
        window_result_op = 2'd1;
        window_result_tag = 8'd1;
        window_result_status = WINDOW_OK;
        window_result_corrected = 0;
        export_rsp_ready = 0;
        orig_compute = 0; orig_result = 0;
        exp_cmd = 0; ld_requests = 0; ld_returns = 0;
        aw_count = 0; w_count = 0; b_count = 0;
        window_writes = 0; window_reads = 0; public_count = 0;
        repeat (2) tick();
        reset = 0;
        export_cmd_valid = 1;
        #1;
        ck(!busy && !parked && !protocol_fault, "reset did not open original idle bookkeeping");
    endtask

    task automatic no_export;
        ck(!export_cmd_ready && !result_ld_valid && !s_awvalid && !s_wvalid
            && !s_bready && !export_rsp_valid, "unqualified authority leaked active egress");
    endtask

    task automatic compute_book;
        compute_fire = 1;
        #1;
        no_export();
        tick();
        compute_fire = 0;
        #1;
        ck(busy && !protocol_fault && orig_compute == 1 && orig_result == 0,
            "prior actual compute edge not booked alone");
    endtask

    task automatic check_aw;
        ck(s_awvalid && !s_wvalid && s_awaddr == 48'h340 && s_awid == EXPORT_ID
            && s_awlen == 8'd0 && s_awsize == 3'd6 && s_awburst == 2'b01
            && !s_awlock && !export_rsp_valid, "held AW geometry, ID, or W order changed");
    endtask

    task automatic write_request(input bit late_after_aw);
        reset_case();
        compute_book();
        repeat (2) begin
            no_export(); // Prior receipt fields are plausible but no payment observed.
            tick();
        end
        p146_result_fire = 1;
        #1;
        no_export(); // Cannot spend the original result on its own sampled edge.
        tick();
        p146_result_fire = 0;
        p146_result_access = 1;
        #1;
        no_export(); // Paid result still does not establish the actual window.
        tick();
        window_installed = 1;
        #1;
        ck(export_cmd_ready && !result_ld_valid && !protocol_fault,
            "separate accepted export did not use prior receipt and window authority");
        tick();
        export_cmd_valid = 0;
        repeat (2) begin
            #1;
            ck(result_ld_valid && result_ld_tag == EXPORT_ID && !result_ld_ready
                && !s_awvalid && !export_rsp_valid, "held row-4 load lost its own export tag");
            tick();
        end
        result_ld_ready = 1;
        #1;
        ck(result_ld_valid && !result_ld_rsp_ready, "LD receipt accepted on request edge");
        tick();
        result_ld_ready = 0;
        result_ld_rsp_valid = 1;
        #1;
        ck(!result_ld_rsp_ready && !s_awvalid && !s_wvalid, "LD offer used without its permit");
        tick();
        ld_terminal_allow = 1;
        #1;
        ck(result_ld_rsp_ready && !s_awvalid, "unpaid matching LD authorized AW");
        tick();
        result_ld_rsp_valid = 0;
        result_ld_rsp_data = ~result_ld_rsp_data; // Idle bus cannot provide operands.
        repeat (2) begin
            #1;
            check_aw();
            ck(!s_awready && !s_bready, "AW was not independently held");
            tick();
        end
        s_awready = 1;
        #1;
        check_aw();
        tick();
        s_awready = 0;
        if (late_after_aw) begin
            // No W edge has yet been sampled since the real AW acceptance.
            p146_protocol_fault = 1;
            p146_result_access = 0;
        end
        repeat (2) begin
            #1;
            ck(!s_awvalid && s_wvalid && !s_wready && s_wlast && s_wstrb == '1
                && !s_bready && !export_rsp_valid && protocol_fault == late_after_aw,
                "late fault revoked old W debt or generated premature result");
            for (int i = 0; i < 8; ++i)
                ck(s_wdata[64*i +: 64] == expected_word(i), "W is not exact accepted LD data");
            tick();
        end
        s_wready = 1;
        #1;
        ck(s_wvalid && !s_bready, "owed W withdrawn on its actual payment edge");
        tick();
        s_wready = 0;
        #1;
        ck(!s_wvalid && !s_awvalid && !export_rsp_valid && aw_count == 1 && w_count == 1,
            "stock request edges repeated or prematurely resolved");
    endtask

    task automatic private_window_payment(input logic [2:0] status);
        window_result_valid = 1;
        window_result_status = status;
        #1;
        ck(!s_bvalid && !s_bready && !export_rsp_valid,
            "private window pulse counted as public result or AXI B");
        tick();
        window_result_valid = 0;
        #1;
        ck(!export_rsp_valid && window_writes == 1, "private result alone retired AXI");
    endtask

    task automatic b_payment(input logic [1:0] b_status, input bit fault_expected);
        s_bresp = b_status;
        s_bvalid = 1;
        repeat (2) begin
            #1;
            ck(!s_bready && !export_rsp_valid && protocol_fault == fault_expected,
                "held B paid before permit or lost its fault distinction");
            tick();
        end
        b_terminal_allow = 1;
        #1;
        ck(s_bready && !export_rsp_valid && s_bid == EXPORT_ID,
            "original exact B could not drain or qualified before its payment");
        tick();
        s_bvalid = 0;
        s_bid = 8'h0;
        s_bresp = 2'b11;
        #1;
    endtask

    task automatic expect_result(input logic [1:0] status, input bit fault_expected, win_paid,
        input logic [2:0] win_status, input logic [1:0] b_status);
        ck(export_rsp_valid && export_rsp_tag == EXPORT_ID && export_rsp_result_tag == COMPUTE_ID
            && export_rsp_status == status && export_rsp_ld_paid
            && export_rsp_ld_status == TMEM_STATUS_OK && !export_rsp_ld_ecc_ce && !export_rsp_ld_ecc_ue
            && export_rsp_write_paid == win_paid && export_rsp_write_status == win_status
            && export_rsp_b_paid && export_rsp_b_status == b_status
            && protocol_fault == fault_expected && parked == (status != 2'd0 || fault_expected),
            "wrong held outward status or debt record");
    endtask

    task automatic finish_result(input bit with_window);
        export_rsp_ready = 1;
        #1;
        ck(export_rsp_valid, "older public result withdrawn on its actual debit");
        tick();
        export_rsp_ready = 0;
        export_cmd_valid = 1; // Test coordinated-reset-only reuse, without withdrawing it.
        #1;
        no_export();
        ck(orig_compute == 1 && orig_result == 1 && exp_cmd == 1
            && ld_requests == 1 && ld_returns == 1 && aw_count == 1 && w_count == 1
            && window_writes == int'(with_window) && b_count == 1 && public_count == 1,
            "not exactly one paid edge per owned stage (or missing-window was counted)");
    endtask

    task automatic incomplete_old_result;
        reset_case();
        compute_book();
        // These advisory open pins cannot stand in for the true receipt.
        window_installed = 1;
        p146_result_access = 1;
        repeat (3) begin
            #1;
            no_export();
            ck(!protocol_fault && orig_result == 0, "plausible held prior fields misclassified as pay");
            tick();
        end
        p146_result_write_mask = 8'h7f;
        p146_result_fire = 1;
        #1;
        no_export();
        ck(protocol_fault, "paid malformed prior success lacked diagnostic");
        tick();
        p146_result_fire = 0;
        repeat (3) begin
            #1;
            no_export();
            ck(parked && protocol_fault && orig_result == 1 && exp_cmd == 0 && ld_requests == 0
                && aw_count == 0 && w_count == 0 && public_count == 0,
                "incomplete old write mask opened a fresh destination effect");
            tick();
        end
        scenarios++;
    endtask

    task automatic naked_b;
        write_request(0);
        ck(!protocol_fault && window_writes == 0, "preexisting fault would mask missing-window proof");
        b_payment(OKAY, 1);
        expect_result(2'd3, 1, 0, WINDOW_OK, OKAY);
        finish_result(0);
        scenarios++;
    endtask

    task automatic owed_w_after_fault;
        write_request(1);
        private_window_payment(WINDOW_OK);
        b_payment(OKAY, 1);
        expect_result(2'd3, 1, 1, WINDOW_OK, OKAY);
        finish_result(1);
        scenarios++;
    endtask

    task automatic held_media;
        write_request(0);
        private_window_payment(WINDOW_MEDIA_ERROR);
        b_payment(SLVERR, 0);
        expect_result(2'd2, 0, 1, WINDOW_MEDIA_ERROR, SLVERR);
        tick();
        window_protocol_fault = 1;
        repeat (3) begin
            #1;
            expect_result(2'd2, 1, 1, WINDOW_MEDIA_ERROR, SLVERR);
            tick();
        end
        finish_result(1);
        scenarios++;
    endtask

    task automatic foreign_b;
        write_request(0);
        private_window_payment(WINDOW_OK);
        s_bvalid = 1;
        s_bresp = OKAY;
        s_bid = EXPORT_ID ^ 8'h40;
        b_terminal_allow = 1;
        repeat (4) begin
            #1;
            ck(!s_bready && !export_rsp_valid && parked && protocol_fault,
                "held wrong BID spent the original W debt");
            tick();
        end
        ck(window_writes == 1 && b_count == 0 && public_count == 0,
            "wrong B was accepted despite genuine private receipt");
        // The invalid B remains held until coordinated reset.
        scenarios++;
    endtask

    task automatic paid_success;
        write_request(0);
        private_window_payment(WINDOW_OK);
        b_payment(OKAY, 0);
        expect_result(2'd0, 0, 1, WINDOW_OK, OKAY);
        tick();
        expect_result(2'd0, 0, 1, WINDOW_OK, OKAY);
        finish_result(1);
        window_result_valid = 1; // Later real host route's correctly typed pulse.
        window_result_op = 2'd0;
        window_result_tag = 8'd0;
        #1;
        ck(!protocol_fault && !busy && !parked && !export_cmd_ready,
            "legitimate later READ became fresh write evidence or a false fault");
        tick();
        window_result_valid = 0;
        #1;
        ck(!protocol_fault && window_reads == 1 && window_writes == 1 && public_count == 1,
            "host read pulse altered the single paid export");
        scenarios++;
    endtask

    initial begin
        clk = 0; checks = 0; cycles = 0; scenarios = 0;
        incomplete_old_result();
        naked_b();
        owed_w_after_fault();
        held_media();
        foreign_b();
        paid_success();
        $display("PASS p147_tmem_result_egress_boundary scenarios=%0d checks=%0d cycles=%0d",
            scenarios, checks, cycles);
        $finish;
    end
endmodule
