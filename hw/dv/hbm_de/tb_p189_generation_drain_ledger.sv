// SPDX-License-Identifier: Apache-2.0

// Isolated accepted-edge oracle. The input frontiers model the stock queue
// taps; this does not itself instantiate or qualify the stock queue/PHY.
module tb_p189_generation_drain_ledger;
    logic clk;
    logic reset;
    logic independent_fault;
    logic generation_fire;
    logic [31:0] generation_from_epoch;
    logic [31:0] generation_epoch;
    logic [63:0] generation_base_ticket;
    logic ingress_fire;
    logic [31:0] ingress_page_epoch;
    logic [63:0] ingress_ticket;
    logic [31:0] ingress_epoch;
    logic [7:0] ingress_tag;
    logic meta_ar_valid;
    logic meta_ar_ready;
    logic [63:0] meta_ar_addr;
    logic [5:0] meta_ar_id;
    logic [7:0] meta_ar_len;
    logic [2:0] meta_ar_size;
    logic [1:0] meta_ar_burst;
    logic meta_r_valid;
    logic meta_r_ready;
    logic [5:0] meta_r_id;
    logic meta_r_last;
    logic [1:0] meta_r_resp;
    logic stage_valid;
    logic stage_ready;
    logic [63:0] stage_ticket;
    logic [31:0] stage_epoch;
    logic [7:0] stage_tag;
    logic ingest_rsp_valid;
    logic ingest_rsp_ready;
    logic [63:0] ingest_rsp_ticket;
    logic [31:0] ingest_rsp_epoch;
    logic [7:0] ingest_rsp_tag;
    logic [3:0] ingest_rsp_status;
    logic [1:0] ingest_rsp_meta_beats;
    logic ingest_rsp_stage_paid;
    logic dispatch_valid;
    logic dispatch_ready;
    logic [63:0] dispatch_ticket;
    logic [31:0] dispatch_epoch;
    logic [7:0] dispatch_tag;
    logic host_valid;
    logic host_ready;
    logic [63:0] host_ticket;
    logic [31:0] host_epoch;
    logic [7:0] host_tag;
    logic host_success;
    logic [1:0] host_first_bresp;
    logic [1:0] host_second_bresp;
    logic host_lease_protocol_fault;
    logic retire_fire;
    logic [63:0] retire_ticket;
    logic [31:0] retire_epoch;
    logic [63:0] staged_tail;
    logic [63:0] qualified_tail;
    logic [63:0] retired_tail;
    logic [1:0] slot_live;
    logic dispatch_owed;
    logic queue_busy;
    wire booked;
    wire [31:0] booked_epoch;
    wire [63:0] booked_base;
    wire [63:0] first_ticket;
    wire [63:0] last_ticket;
    wire [1:0] ingress_seen;
    wire [1:0][1:0] metadata_paid;
    wire [1:0] stage_seen;
    wire [1:0] ingest_paid;
    wire [1:0] dispatched;
    wire [1:0] host_paid;
    wire [1:0] retire_seen;
    wire drained_now;
    wire sealed_valid;
    wire [31:0] sealed_epoch;
    wire [63:0] sealed_end_ticket;
    wire protocol_fault;
    wire transport_fault;
    wire terminal_failed;

    VX_dxa_v2_b2_generation_drain_ledger dut (.*);

    localparam logic [7:0] SHARED_TAG = 8'd0;
    localparam logic [5:0] META_ID = 6'h19;
    localparam logic [63:0] LAST_BASE = 64'hffff_ffff_ffff_ff00;
    localparam logic [63:0] WRAP_BASE = 64'hffff_ffff_ffff_ff80;
    int unsigned checks = 0;
    int unsigned cases = 0;
    string scenario;
    logic [63:0] expected_base;
    logic [31:0] expected_page;

    function automatic logic [63:0] ticket(input bit slot);
        return expected_base + (slot ? 64'd128 : 64'd64);
    endfunction
    function automatic logic [31:0] job_epoch(input bit slot);
        return slot ? 32'h0248 : 32'h0147;
    endfunction
    function automatic logic [63:0] metadata_addr(input bit slot, input bit upper);
        return 64'h8000 + (slot ? 64'd128 : 64'd0) + (upper ? 64'd64 : 64'd0);
    endfunction

    task automatic check(input bit predicate, input string label);
        checks++;
        if (!predicate) $fatal(1, "%s: %s", scenario, label);
    endtask

    task automatic tick();
        #1 clk = 1'b1;
        #1 clk = 1'b0;
        #1;
    endtask

    task automatic new_case(input string label, input logic [63:0] start_frontier = 64'd0);
        cases++;
        scenario = label;
        clk = 1'b0;
        reset = 1'b1;
        independent_fault = '0;
        generation_fire = '0;
        generation_from_epoch = '0;
        generation_epoch = '0;
        generation_base_ticket = '0;
        ingress_fire = '0;
        ingress_page_epoch = '0;
        ingress_ticket = '0;
        ingress_epoch = '0;
        ingress_tag = '0;
        meta_ar_valid = '0;
        meta_ar_ready = '0;
        meta_ar_addr = '0;
        meta_ar_id = '0;
        meta_ar_len = '0;
        meta_ar_size = '0;
        meta_ar_burst = '0;
        meta_r_valid = '0;
        meta_r_ready = '0;
        meta_r_id = '0;
        meta_r_last = '0;
        meta_r_resp = '0;
        stage_valid = '0;
        stage_ready = '0;
        stage_ticket = '0;
        stage_epoch = '0;
        stage_tag = '0;
        ingest_rsp_valid = '0;
        ingest_rsp_ready = '0;
        ingest_rsp_ticket = '0;
        ingest_rsp_epoch = '0;
        ingest_rsp_tag = '0;
        ingest_rsp_status = '0;
        ingest_rsp_meta_beats = '0;
        ingest_rsp_stage_paid = '0;
        dispatch_valid = '0;
        dispatch_ready = '0;
        dispatch_ticket = '0;
        dispatch_epoch = '0;
        dispatch_tag = '0;
        host_valid = '0;
        host_ready = '0;
        host_ticket = '0;
        host_epoch = '0;
        host_tag = '0;
        host_success = '0;
        host_first_bresp = '0;
        host_second_bresp = '0;
        host_lease_protocol_fault = '0;
        retire_fire = '0;
        retire_ticket = '0;
        retire_epoch = '0;
        staged_tail = '0;
        qualified_tail = '0;
        retired_tail = '0;
        slot_live = '0;
        dispatch_owed = '0;
        queue_busy = '0;
        {staged_tail, qualified_tail, retired_tail} = {3{start_frontier}};
        expected_page = '0;
        expected_base = start_frontier;
        tick();
        tick();
        reset = 1'b0;
        #1;
        check(!booked && !drained_now && !sealed_valid &&
              !(protocol_fault || transport_fault || terminal_failed), "coordinated reset");
    endtask

    task automatic arm(input logic [31:0] from_epoch, input logic [31:0] to_epoch,
                       input logic [63:0] next_base, input bit accepted = 1'b1);
        generation_from_epoch = from_epoch;
        generation_epoch = to_epoch;
        generation_base_ticket = next_base;
        tick();
        if (!booked) check(first_ticket == 0 && last_ticket == 0, "raw generation fields are not activation");
        generation_fire = 1'b1;
        tick();
        generation_fire = 1'b0;
        #1;
        if (accepted) begin
            expected_base = next_base;
            expected_page = to_epoch;
            check(booked && booked_epoch == to_epoch && booked_base == next_base &&
                  first_ticket == ticket(0) && last_ticket == ticket(1), "whole interval booked");
            check({ingress_seen, metadata_paid, stage_seen, ingest_paid, dispatched, host_paid, retire_seen} == '0,
                  "new scope starts with zero local receipts");
            check(!drained_now && !(protocol_fault || transport_fault || terminal_failed), "no inferred clean drain");
        end
    endtask

    task automatic drive_ingress(input bit slot);
        ingress_page_epoch = expected_page;
        ingress_ticket = ticket(slot);
        ingress_epoch = job_epoch(slot);
        ingress_tag = SHARED_TAG;
    endtask

    task automatic take_ingress(input bit slot);
        drive_ingress(slot);
        ingress_fire = 1'b1;
        tick();
        ingress_fire = 1'b0;
        check(ingress_seen == (slot ? 2'b11 : 2'b01), "accepted ordered ingress identity only");
    endtask

    task automatic drive_ar(input bit slot, input bit upper);
        meta_ar_valid = 1'b1;
        meta_ar_addr = metadata_addr(slot, upper);
        meta_ar_id = META_ID;
        meta_ar_len = 0;
        meta_ar_size = 6;
        meta_ar_burst = 1;
    endtask

    task automatic drive_r(input logic [5:0] id = META_ID, input logic [1:0] response = 0);
        meta_r_valid = 1'b1;
        meta_r_id = id;
        meta_r_last = 1'b1;
        meta_r_resp = response;
    endtask

    task automatic read_owned(input bit slot, input bit upper, input bit hold_edges = 1'b0);
        const logic [1:0] before_reads = {1'b0, upper};
        drive_ar(slot, upper);
        if (hold_edges) begin
            tick();
            check(metadata_paid[slot] == before_reads && !protocol_fault, "held AR gives no receipt");
            drive_r();
        end
        meta_ar_ready = 1'b1;
        tick();
        meta_ar_valid = 1'b0;
        meta_ar_ready = 1'b0;
        drive_r();
        tick();
        check(metadata_paid[slot] == before_reads && !protocol_fault, "unpaid R on/after AR edge gives no receipt");
        meta_r_ready = 1'b1;
        tick();
        meta_r_valid = 1'b0;
        meta_r_ready = 1'b0;
        check(metadata_paid[slot] == before_reads + 2'd1 && !protocol_fault, "one previously owned READ paid");
    endtask

    task automatic drive_stage(input bit slot);
        stage_valid = 1'b1;
        stage_ticket = ticket(slot);
        stage_epoch = job_epoch(slot);
        stage_tag = SHARED_TAG;
    endtask

    task automatic take_stage(input bit slot);
        drive_stage(slot);
        tick();
        check(!stage_seen[slot], "held stage gives no receipt");
        stage_ready = 1'b1;
        tick();
        {stage_valid, stage_ready} = '0;
        staged_tail = ticket(slot);
        slot_live[slot] = 1'b1;
        queue_busy = 1'b1;
        #1;
        check(stage_seen[slot] && !ingest_paid[slot], "real stage before separate report");
    endtask

    task automatic drive_ingest_report(input bit slot, input logic [3:0] status = 0,
                                       input logic [1:0] beats = 2);
        ingest_rsp_valid = 1'b1;
        ingest_rsp_ticket = ticket(slot);
        ingest_rsp_epoch = job_epoch(slot);
        ingest_rsp_tag = SHARED_TAG;
        ingest_rsp_status = status;
        ingest_rsp_meta_beats = beats;
        ingest_rsp_stage_paid = (status == 0);
    endtask

    task automatic take_ingest_report(input bit slot);
        drive_ingest_report(slot);
        tick();
        check(!ingest_paid[slot], "held checked report gives no receipt");
        ingest_rsp_ready = 1'b1;
        tick();
        {ingest_rsp_valid, ingest_rsp_ready} = '0;
        check(ingest_paid[slot] && !dispatched[slot], "checked report actually paid");
    endtask

    task automatic prepare_slot(input bit slot);
        take_ingress(slot);
        read_owned(slot, 0, 1);
        read_owned(slot, 1);
        take_stage(slot);
        take_ingest_report(slot);
    endtask

    task automatic prepare_pair();
        prepare_slot(0);
        prepare_slot(1);
        qualified_tail = ticket(1);
        tick();
        check(dispatched == 0 && host_paid == 0 && retire_seen == 0 && !drained_now,
              "qualified tail is not a dispatch, host pay or retirement");
    endtask

    task automatic take_dispatch(input bit slot);
        dispatch_valid = 1'b1;
        dispatch_ticket = ticket(slot);
        dispatch_epoch = job_epoch(slot);
        dispatch_tag = SHARED_TAG;
        tick();
        check(!dispatched[slot], "held original dispatch gives no receipt");
        dispatch_ready = 1'b1;
        tick();
        {dispatch_valid, dispatch_ready} = '0;
        dispatch_owed = 1'b1;
        #1;
        check(dispatched[slot] && !host_paid[slot], "actual matching original dispatch");
    endtask

    task automatic drive_host(input bit slot, input bit success = 1'b1, input logic [1:0] b1 = 0);
        host_valid = 1'b1;
        host_ticket = ticket(slot);
        host_epoch = job_epoch(slot);
        host_tag = SHARED_TAG;
        host_success = success;
        host_first_bresp = 0;
        host_second_bresp = b1;
        host_lease_protocol_fault = 1'b0;
    endtask

    task automatic pay_host(input bit slot, input bit success = 1'b1,
                            input logic [1:0] b1 = 0, input bit true_retire = 1'b1);
        drive_host(slot, success, b1);
        tick();
        check(!host_paid[slot] && !retire_seen[slot] && !drained_now, "held original public report cannot drain");
        host_ready = 1'b1;
        retire_fire = true_retire;
        retire_ticket = ticket(slot);
        retire_epoch = job_epoch(slot);
        tick();
        {host_valid, host_ready, retire_fire} = '0;
        if (true_retire) begin
            retired_tail = ticket(slot);
            slot_live[slot] = 1'b0;
            queue_busy = |slot_live;
            dispatch_owed = 1'b0;
        end
        #1;
        check(host_paid[slot] && retire_seen[slot] == true_retire, "original pay and actual retirement remain distinct");
    endtask

    task automatic clean_tail(input logic [31:0] epoch, input logic [63:0] end_ticket);
        take_dispatch(0);
        pay_host(0);
        check(!drained_now && retire_seen == 2'b01, "first owned slot is not the pair");
        take_dispatch(1);
        pay_host(1);
        check(drained_now && !protocol_fault && !transport_fault && !terminal_failed &&
              ingress_seen == 2'b11 && metadata_paid == {2'd2,2'd2} &&
              stage_seen == 2'b11 && ingest_paid == 2'b11 &&
              dispatched == 2'b11 && host_paid == 2'b11 && retire_seen == 2'b11,
              "complete matched two-slot proof at the true empty boundary");
        tick();
        check(sealed_valid && sealed_epoch == epoch && sealed_end_ticket == end_ticket,
              "historic certificate captures the completed generation");
    endtask

    initial begin
        new_case("adjacent bounded generations and rearm only at actual activation", 64'd128);
        arm(32'd0, 32'd16, 64'd128);
        check(first_ticket == 64'd192 && last_ticket == 64'd256, "first exact ticket pair");
        prepare_pair();
        clean_tail(32'd16, 64'd256);
        arm(32'd16, 32'd17, 64'd256);
        check(first_ticket == 64'd320 && last_ticket == 64'd384, "second exact ticket pair");
        prepare_pair();
        check(sealed_valid && sealed_epoch == 32'd16 && sealed_end_ticket == 64'd256 &&
              slot_live == 2'b11 && !drained_now, "seal survives fresh live slots without fresh authority");
        clean_tail(32'd17, 64'd384);
        independent_fault = 1'b1;
        #1;
        check(!drained_now && sealed_valid && sealed_epoch == 32'd17, "live fault vetoes new authority not history");
        tick();
        independent_fault = 1'b0;
        arm(32'd17, 32'd18, 64'd384, 1'b0);
        check(transport_fault && !drained_now && booked_epoch == 32'd17 && sealed_end_ticket == 64'd384,
              "paid-looking later activation cannot reuse a parked ledger");

        new_case("largest complete aligned scope", LAST_BASE);
        arm(32'd0, 32'd1, LAST_BASE);
        check(first_ticket == 64'hffff_ffff_ffff_ff40 && last_ticket == 64'hffff_ffff_ffff_ff80,
              "arithmetic is not truncated to low bits");
        prepare_pair();
        clean_tail(32'd1, 64'hffff_ffff_ffff_ff80);

        new_case("whole interval rejected if only first end ticket fits", WRAP_BASE);
        arm(32'd0, 32'd1, WRAP_BASE, 1'b0);
        check(protocol_fault && !booked && !sealed_valid && first_ticket == 0 && last_ticket == 0,
              "second-ticket overflow rejects the entire handoff");
        ingress_fire = 1'b1;
        ingress_ticket = 64'hffff_ffff_ffff_ffc0;
        tick();
        check(!booked && ingress_seen == 0 && !drained_now, "no first-ticket booking after overflow");

        new_case("initial scope cannot claim an unmeasured predecessor", 64'd128);
        arm(32'd15, 32'd16, 64'd128, 1'b0);
        check(protocol_fault && !booked && first_ticket == 0 && !sealed_valid,
              "nonzero initial from epoch cannot claim predecessor history");

        new_case("non-paired slot parity is rejected", 64'd64);
        arm(32'd0, 32'd1, 64'd64, 1'b0);
        check(protocol_fault && !booked && first_ticket == 0, "64-byte but not paired alignment was refused");

        new_case("same-edge AR cannot borrow a new ingest identity");
        arm(32'd0, 32'd1, 64'd0);
        drive_ingress(0);
        ingress_fire = 1'b1;
        drive_ar(0, 0);
        meta_ar_ready = 1'b1;
        tick();
        {ingress_fire, meta_ar_valid, meta_ar_ready} = '0;
        check(ingress_seen == 2'b01 && metadata_paid == '0 && protocol_fault && !drained_now,
              "real ingress recorded; simultaneous unowned AR refused");

        new_case("same-edge R and AR do not produce a paid read");
        arm(32'd0, 32'd1, 64'd0);
        take_ingress(0);
        drive_ar(0, 0);
        drive_r();
        meta_ar_ready = 1'b1;
        meta_r_ready = 1'b1;
        tick();
        {meta_ar_valid, meta_ar_ready, meta_r_valid, meta_r_ready} = '0;
        check(metadata_paid == '0 && protocol_fault && !drained_now, "unowed same-edge R not credited");

        new_case("wrong protected slot address cannot borrow aggregate read count");
        arm(32'd0, 32'd1, 64'd0);
        take_ingress(0);
        drive_ar(1, 0);
        meta_ar_ready = 1'b1;
        tick();
        {meta_ar_valid, meta_ar_ready} = '0;
        check(protocol_fault && !transport_fault && metadata_paid == '0, "wrong physical slot refused");

        new_case("foreign RID does not pay metadata debt");
        arm(32'd0, 32'd1, 64'd0);
        take_ingress(0);
        drive_ar(0, 0);
        meta_ar_ready = 1'b1;
        tick();
        {meta_ar_valid, meta_ar_ready} = '0;
        drive_r(6'h29);
        meta_r_ready = 1'b1;
        tick();
        {meta_r_valid, meta_r_ready} = '0;
        check(protocol_fault && !transport_fault && metadata_paid == '0, "wrong full RID refused");

        new_case("actual matching metadata R media error pays no clean beat");
        arm(32'd0, 32'd1, 64'd0);
        take_ingress(0);
        read_owned(0, 0);
        drive_ar(0, 1);
        meta_ar_ready = 1'b1;
        tick();
        {meta_ar_valid, meta_ar_ready} = '0;
        drive_r(META_ID, 2'd2);
        meta_r_ready = 1'b1;
        tick();
        {meta_r_valid, meta_r_ready} = '0;
        drive_ingest_report(0, 4'd2, 2'd1);
        ingest_rsp_ready = 1'b1;
        tick();
        {ingest_rsp_valid, ingest_rsp_ready} = '0;
        check(!protocol_fault && transport_fault && terminal_failed && metadata_paid[0] == 2'd1 &&
              ingest_paid == 2'b01 && stage_seen == 0 && !drained_now, "matched failure and exact preceding prefix retained");

        new_case("true stage with foreign epoch cannot use a matching address or tag");
        arm(32'd0, 32'd1, 64'd0);
        take_ingress(0);
        read_owned(0, 0);
        read_owned(0, 1);
        drive_stage(0);
        stage_epoch = job_epoch(1);
        tick();
        check(!protocol_fault && stage_seen == 0, "held malformed snapshot not a take");
        stage_ready = 1'b1;
        tick();
        {stage_valid, stage_ready} = '0;
        check(protocol_fault && stage_seen == 0 && ingest_paid == 0, "real foreign stage excluded");

        new_case("foreign checked report cannot mint second intake authority");
        arm(32'd0, 32'd1, 64'd0);
        take_ingress(0);
        read_owned(0, 0);
        read_owned(0, 1);
        take_stage(0);
        drive_ingest_report(0);
        ingest_rsp_tag = SHARED_TAG + 8'd1;
        ingest_rsp_ready = 1'b1;
        tick();
        {ingest_rsp_valid, ingest_rsp_ready} = '0;
        check(protocol_fault && stage_seen == 2'b01 && ingest_paid == 0, "foreign report refused without erasing stage");

        new_case("no stock retirement from a held private/public host head");
        arm(32'd0, 32'd1, 64'd0);
        prepare_pair();
        take_dispatch(0);
        drive_host(0);
        retire_ticket = ticket(0);
        retire_epoch = job_epoch(0);
        retire_fire = 1'b1;
        tick();
        retire_fire = 1'b0;
        check(protocol_fault && host_paid == 0 && retire_seen == 0 && dispatch_owed,
              "retirement lacked original public fire");
        pay_host(0);
        check(host_paid == 2'b01 && retire_seen == 2'b01 && protocol_fault && !drained_now,
              "independently genuine old host/retire still recorded after refusal");

        new_case("real completion transport failure preserves retained slots");
        arm(32'd0, 32'd1, 64'd0);
        prepare_pair();
        take_dispatch(0);
        pay_host(0, 1'b0, 2'd2, 1'b0);
        check(transport_fault && terminal_failed && !protocol_fault && host_paid == 2'b01 &&
              retire_seen == 0 && slot_live == 2'b11 && dispatch_owed && !drained_now && !sealed_valid,
              "failed B keeps real owned queue custody");

        new_case("a genuine reusable stock service denial is not a new page proof");
        arm(32'd0, 32'd1, 64'd0);
        prepare_pair();
        take_dispatch(0);
        pay_host(0, 1'b0);
        take_dispatch(1);
        pay_host(1);
        check(terminal_failed && !transport_fault && !protocol_fault && host_paid == 2'b11 &&
              retire_seen == 2'b11 && !drained_now && !sealed_valid,
              "both real retirements cannot hide prior typed service denial");

        new_case("successor cannot coincide with the last original host and retire edge");
        arm(32'd0, 32'd1, 64'd0);
        prepare_pair();
        take_dispatch(0);
        pay_host(0);
        take_dispatch(1);
        drive_host(1);
        host_ready = 1'b1;
        retire_ticket = ticket(1);
        retire_epoch = job_epoch(1);
        retire_fire = 1'b1;
        generation_fire = 1'b1;
        generation_from_epoch = 32'd1;
        generation_epoch = 32'd2;
        generation_base_ticket = 64'd128;
        tick();
        {host_valid, host_ready, retire_fire, generation_fire} = '0;
        retired_tail = 64'd128;
        {slot_live, dispatch_owed, queue_busy} = '0;
        #1;
        check(protocol_fault && booked_epoch == 32'd1 && host_paid == 2'b11 &&
              retire_seen == 2'b11 && !drained_now && !sealed_valid, "rearm refused without erasing actual old payments");

        $display("P189_GENERATION_DRAIN_LEDGER_PASS checks=%0d cases=%0d", checks, cases);
        $finish;
    end
endmodule
