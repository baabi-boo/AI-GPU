// SPDX-License-Identifier: Apache-2.0

// Pin-level protocol oracle. Both P32 guard traffic and the dedicated AXI
// responder are driven at their pins. No descriptor decode, host memory,
// queue retirement or physical correction is verified by this fixture.
module tb_p164_descriptor_axi_reader;
    localparam logic [63:0] BASE = 64'h7fff_ff00;
    localparam logic [24:0] A0 = 25'h1ff_fffc, A1 = 25'h1ff_fffd,
                             B0 = 25'h1ff_fffe, B1 = 25'h1ff_ffff;
    localparam logic [15:0] ID = 16'hb734;
    localparam logic [1:0] OKAY = 2'd0, SLVERR = 2'd2, DECERR = 2'd3;

    logic clk, reset, slot_valid, slot_select;
    logic guard_req_valid, guard_req_ready;
    logic [1:0] guard_req_op;
    logic [24:0] guard_req_beat;
    logic [7:0] guard_req_tag;
    logic [511:0] guard_req_data;
    logic [63:0] guard_req_strobe;
    logic guard_rsp_valid, guard_rsp_ready;
    logic [1:0] guard_rsp_op;
    logic [7:0] guard_rsp_tag;
    logic [511:0] guard_rsp_data;
    logic guard_rsp_corrected, guard_rsp_error;

    logic axi_arvalid, axi_arready;
    logic [63:0] axi_araddr;
    logic [15:0] axi_arid;
    logic [7:0] axi_arlen;
    logic [2:0] axi_arsize;
    logic [1:0] axi_arburst;
    logic axi_rvalid, axi_rready;
    logic [15:0] axi_rid;
    logic [511:0] axi_rdata;
    logic axi_rlast;
    logic [1:0] axi_rresp;
    logic busy, parked, protocol_fault;

    VX_dxa_v2_b2_descriptor_axi_reader #(
        .META_BASE(BASE), .GUARD_TAG_W(8), .AXI_ID_W(16), .AXI_ID(ID)
    ) u_dut (
        .clk, .reset, .slot_valid, .slot_select,
        .guard_req_valid, .guard_req_ready, .guard_req_op, .guard_req_beat,
        .guard_req_tag, .guard_req_data, .guard_req_strobe,
        .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op, .guard_rsp_tag,
        .guard_rsp_data, .guard_rsp_corrected, .guard_rsp_error,
        .axi_arvalid, .axi_arready, .axi_araddr, .axi_arid, .axi_arlen, .axi_arsize, .axi_arburst,
        .axi_rvalid, .axi_rready, .axi_rid, .axi_rdata, .axi_rlast, .axi_rresp,
        .busy, .parked, .protocol_fault
    );

    typedef logic [92:0] ar_t;
    typedef logic [523:0] guard_t;
    ar_t last_ar;
    guard_t last_guard;

    bit was_ar_held, was_guard_held;
    logic [7:0] tags[4];
    logic [24:0] beats[4];
    logic [511:0] bytes[4];
    bit errors[4];
    int requests, addresses, r_wires, r_matched, guard_pays, checks, cases, cycle;
    string scenario;

    function automatic logic [511:0] pattern(input logic [7:0] salt);
        logic [511:0] data;
        for (int i = 0; i < 64; ++i)
            data[8*i +: 8] = salt ^ 8'(17*i + 9);
        return data;
    endfunction

    task automatic check(input logic ok, input string why);
        checks++;
        if (ok !== 1'b1)
            $fatal(1, "%s c%0d: %s", scenario, cycle, why);
    endtask

    task automatic counts(input int req, ar, raw_r, matched_r, paid);
        check(requests == req && addresses == ar && r_wires == raw_r &&
            r_matched == matched_r && guard_pays == paid, "wrong actual edge ledger");
    endtask

    task automatic expect_address(input logic [63:0] address);
        check(axi_arvalid && ({axi_araddr, axi_arid, axi_arlen, axi_arsize, axi_arburst} ===
            {address, ID, 8'd0, 3'd6, 2'b01}), "exact held full-line AXI address and attributes");
    endtask

    task automatic expect_guard(input logic [7:0] tag, input logic [511:0] data, input bit fail);
        check(guard_rsp_valid && ({guard_rsp_op, guard_rsp_tag, guard_rsp_data,
             guard_rsp_corrected, guard_rsp_error} === {2'd0, tag, data, 1'b0, fail}),
             "exact original typed guard result, not bare RVALID or reconstruction");
    endtask

    // Independent public ledger. A raw R transfer with wrong identity/shape
    // is recorded separately; it does not add expected data for a guard pay.
    task automatic step();
        ar_t observed_ar;
        guard_t observed_guard;
        bit book, accept_ar, accept_r, pay_guard;
        #1;
        if (!reset) begin
            observed_ar = {axi_araddr, axi_arid, axi_arlen, axi_arsize, axi_arburst};
            observed_guard = {guard_rsp_op, guard_rsp_tag, guard_rsp_data,
                              guard_rsp_corrected, guard_rsp_error};
            if (was_ar_held)
                check(axi_arvalid && (observed_ar === last_ar), "old stalled AR changed or disappeared");
            if (was_guard_held)
                check(guard_rsp_valid && (observed_guard === last_guard), "old stalled guard response changed");

            book = guard_req_valid && guard_req_ready;
            accept_ar = axi_arvalid && axi_arready;
            accept_r = axi_rvalid && axi_rready;
            pay_guard = guard_rsp_valid && guard_rsp_ready;
            if (axi_arvalid) begin
                check(addresses < requests, "visible AR lacks earlier guard capture");
                check(observed_ar === {33'd0, beats[addresses], 6'd0, ID, 8'd0, 3'd6, 2'b01},
                    "AXI address must follow same accepted full native beat");
            end
            if (guard_rsp_valid) begin
                check(guard_pays < r_matched && guard_pays < requests,
                    "guard response lacks a prior attributed actual R");
                check(observed_guard === {2'd0, tags[guard_pays], bytes[guard_pays],
                    1'b0, errors[guard_pays]}, "old result mismatches paid R data/status and original guard tag");
            end
            if (accept_r) begin
                check(r_wires < addresses, "physical R transfer requires older accepted AR, not same-edge AR");
                if ((axi_rid === ID) && (axi_rlast === 1'b1)) begin
                    errors[r_matched] = axi_rresp != OKAY;
                    bytes[r_matched] = errors[r_matched] ? '0 : axi_rdata;
                    r_matched++;
                end
                r_wires++;
            end
            if (book) begin
                check(requests < $size(tags), "fixture history overflow");
                check(requests == guard_pays, "guard queue can't borrow a receipt edge");
                beats[requests] = guard_req_beat;
                tags[requests] = guard_req_tag;
                requests++;
            end
            addresses += int'(accept_ar);
            guard_pays += int'(pay_guard);
            was_ar_held = axi_arvalid && !axi_arready;
            was_guard_held = guard_rsp_valid && !guard_rsp_ready;
            last_ar = observed_ar;
            last_guard = observed_guard;
        end
        clk = 1;
        #1;
        clk = 0;
        cycle++;
        #1;
    endtask

    task automatic start_case(input string name);
        scenario = name;
        cases++;
        cycle = 0;
        {requests, addresses, r_wires, r_matched, guard_pays} = '0;
        {was_ar_held, was_guard_held} = '0;
        clk = 0;
        reset = 1;
        {slot_valid, slot_select, guard_req_valid, guard_req_op, guard_req_beat, guard_req_tag,
         guard_req_data, guard_req_strobe, guard_rsp_ready} = '0;
        {axi_arready, axi_rvalid, axi_rid, axi_rdata, axi_rlast, axi_rresp} = '0;
        step();
        check(!guard_req_ready && !guard_rsp_valid && !axi_arvalid && !axi_rready &&
            !busy && !protocol_fault && !parked, "coordinated reset leaves no visible old work");
        reset = 0;
        #1;
        check(!busy && !protocol_fault && !parked && !guard_rsp_valid && !axi_arvalid &&
            !axi_rready, "all earlier transport and scope state cleared");
    endtask

    task automatic authorize(input bit selected);
        slot_valid = 1;
        slot_select = selected;
        #1;
    endtask

    task automatic request_fields(input logic [24:0] beat, input logic [7:0] tag);
        guard_req_op = 0;
        guard_req_beat = beat;
        guard_req_tag = tag;
        {guard_req_data, guard_req_strobe} = '0;
    endtask

    task automatic book_line(input logic [24:0] beat, input logic [7:0] tag);
        request_fields(beat, tag);
        guard_req_valid = 1;
        #1;
        check(guard_req_ready && !axi_arvalid && !axi_rready && !guard_rsp_valid,
            "actual guard acceptance precedes both physical offers");
        step();
        guard_req_valid = 0;
        // The nonvalid source pins may change after the actual handoff.
        request_fields(~beat, ~tag);
        #1;
        check(busy && axi_arvalid && !axi_rready && !guard_rsp_valid, "real guard capture owns only AR offer");
    endtask

    task automatic take_ar(input logic [63:0] addr);
        expect_address(addr);
        axi_arready = 1;
        #1;
        check(!axi_rready, "no RREADY from same-edge nonregistered address take");
        step();
        axi_arready = 0;
        #1;
        check(!axi_arvalid && !guard_rsp_valid, "AR alone may not return guard data");
    endtask

    task automatic drive_reply(input logic [15:0] id, input bit last,
                               input logic [1:0] status, input logic [511:0] data);
        {axi_rvalid, axi_rid, axi_rlast, axi_rresp, axi_rdata} = {1'b1, id, last, status, data};
    endtask

    task automatic take_r(input logic [1:0] status, input logic [511:0] data);
        drive_reply(ID, 1'b1, status, data);
        #1;
        check(axi_rready && !guard_rsp_valid, "pre-existing AR debt can pay one matching live R");
        step();
        axi_rvalid = 0;
        #1;
        check(!axi_rready && guard_rsp_valid, "exact paid R produces one registered guard head");
    endtask

    task automatic pay_guard();
        guard_rsp_ready = 1;
        #1;
        check(guard_rsp_valid && !guard_req_ready && !axi_arvalid, "guard pay is a true final transfer");
        step();
        guard_rsp_ready = 0;
        #1;
        check(!guard_rsp_valid && !axi_arvalid && !axi_rready, "no repeat or new AR from old guard pay");
    endtask

    task automatic delimit();
        slot_valid = 0;
        #1;
        check(busy && !parked && !guard_req_ready, "drop after complete result is only a separator, not early reuse");
        step();
        check(!busy && !parked && !protocol_fault, "separate sampled low clears only completed reader scope");
    endtask

    task automatic good_line(input logic [24:0] beat, input logic [63:0] addr,
                             input logic [7:0] tag, input logic [7:0] salt);
        book_line(beat, tag);
        take_ar(addr);
        take_r(OKAY, pattern(salt));
        expect_guard(tag, pattern(salt), 1'b0);
        pay_guard();
    endtask

    task automatic two_slots();
        start_case("upper-bound two slots, exact sequence and hold chronology");
        authorize(1'b0);
        book_line(A0, 8'ha6);
        expect_address(BASE);
        repeat (3) step();
        counts(1, 0, 0, 0, 0);

        // A correct R is visible on a genuine AR-take edge, but unlike AR
        // it has not transferred. The model holds it to the later real pay.
        drive_reply(ID, 1'b1, OKAY, pattern(8'h31));
        axi_arready = 1;
        #1;
        check(axi_arvalid && axi_arready && axi_rvalid && !axi_rready &&
            !guard_rsp_valid && !protocol_fault, "matching R may be held on actual AR acceptance only");
        step();
        axi_arready = 0;
        counts(1, 1, 0, 0, 0);
        check(axi_rvalid && axi_rready && !guard_rsp_valid,
            "original held R appears to genuinely owed registered receiver");
        step();
        axi_rvalid = 0;
        #1;
        expect_guard(8'ha6, pattern(8'h31), 1'b0);
        repeat (3) step();
        counts(1, 1, 1, 1, 0);
        pay_guard();
        counts(1, 1, 1, 1, 1);

        book_line(A1, 8'hb7);
        take_ar(BASE + 64'd64);
        repeat (2) step();
        check(axi_rready && !guard_rsp_valid && !protocol_fault, "absence of R isn't a terminal");
        take_r(OKAY, pattern(8'hc2));
        expect_guard(8'hb7, pattern(8'hc2), 1'b0);
        pay_guard();
        request_fields(A0, 8'hc8);
        #1;
        check(busy && !guard_req_ready && !parked, "still-held authority cannot begin another two-line read");
        delimit();

        authorize(1'b1);
        good_line(B0, BASE + 64'd128, 8'hc8, 8'h17);
        good_line(B1, BASE + 64'd192, 8'hd9, 8'hf4);
        counts(4, 4, 4, 4, 4);
        delimit();
    endtask

    task automatic matched_error(input bit upper);
        start_case(upper ? "exact upper DECERR" : "exact lower SLVERR");
        authorize(1'b0);
        if (upper)
            good_line(A0, BASE, 8'h79, 8'h6e);
        book_line(upper ? A1 : A0, 8'h9d);
        take_ar(BASE + (upper ? 64'd64 : 64'd0));
        take_r(upper ? DECERR : SLVERR, pattern(8'h2b));
        expect_guard(8'h9d, '0, 1'b1);
        repeat (3) step();
        check(!protocol_fault && !parked, "matched transport error is typed, not malformed ownership");
        pay_guard();
        counts(upper ? 2 : 1, upper ? 2 : 1, upper ? 2 : 1, upper ? 2 : 1, upper ? 2 : 1);
        request_fields(A1, 8'hf3);
        #1;
        check(!guard_req_ready && !axi_arvalid, "typed error closes the pair, no lower retry or upper issue");
        delimit();
    endtask

    task automatic malformed_r(input bit wrong_full_id);
        start_case(wrong_full_id ? "foreign high RID bits while owed" : "missing RLAST while owed");
        authorize(1'b1);
        good_line(B0, BASE + 64'd128, 8'h4e, 8'h8a);
        book_line(B1, 8'hc0);
        take_ar(BASE + 64'd192);
        drive_reply(wrong_full_id ? (ID ^ 16'h8000) : ID, wrong_full_id, OKAY, pattern(8'hbb));
        #1;
        check(axi_rready && protocol_fault && parked && !guard_rsp_valid,
            "bad head can physically transfer under prior READY but cannot provide guard credit");
        step();
        axi_rvalid = 0;
        #1;
        counts(2, 2, 2, 1, 1);
        check(!axi_rready && !guard_rsp_valid && !axi_arvalid && !guard_req_ready && parked && busy,
            "failed old debt parks without returning a fake error or releasing slot");
        drive_reply(ID, 1'b1, OKAY, pattern(8'h67));
        repeat (3) step();
        counts(2, 2, 2, 1, 1);
        check(!axi_rready && !guard_rsp_valid && protocol_fault, "later exact bits cannot repair refused ownership");
    endtask

    task automatic premature_r();
        start_case("early exact R cannot requalify on later AR");
        authorize(1'b0);
        book_line(A0, 8'hd5);
        drive_reply(ID, 1'b1, OKAY, pattern(8'h35));
        #1;
        check(!axi_arready && !axi_rready && protocol_fault && !guard_rsp_valid,
            "same exact bits were visible before any accepted AR");
        step();
        expect_address(BASE);
        take_ar(BASE);
        repeat (3) step();
        counts(1, 1, 0, 0, 0);
        check(protocol_fault && !axi_rready && !guard_rsp_valid && busy,
            "previously early held response stayed unaccepted even after old real AR");
    endtask

    task automatic release_during_ar();
        start_case("premature slot drop cannot withdraw held AR");
        authorize(1'b0);
        book_line(A0, 8'h55);
        step();
        slot_valid = 0;
        #1;
        expect_address(BASE);
        check(protocol_fault && parked && !guard_req_ready, "scope loss closes fresh work");
        repeat (2) step();
        take_ar(BASE);
        take_r(OKAY, pattern(8'h97));
        expect_guard(8'h55, pattern(8'h97), 1'b0);
        repeat (2) step();
        pay_guard();
        authorize(1'b0);
        request_fields(A1, 8'hdd);
        #1;
        check(protocol_fault && busy && !guard_req_ready && !axi_arvalid,
            "no new upper on recovered input pins after sticky scope loss");
        counts(1, 1, 1, 1, 1);
    endtask

    task automatic change_during_reply();
        start_case("premature slot change cannot rewrite held result");
        authorize(1'b0);
        book_line(A0, 8'h61);
        take_ar(BASE);
        take_r(OKAY, pattern(8'hcd));
        step();
        slot_select = 1;
        #1;
        expect_guard(8'h61, pattern(8'hcd), 1'b0);
        check(!guard_req_ready && protocol_fault && parked, "other slot cannot steal previous guard debt");
        repeat (2) step();
        pay_guard();
        request_fields(B0, 8'h88);
        #1;
        check(!guard_req_ready && !axi_arvalid && protocol_fault, "foreign slot remains unable to launch");
        counts(1, 1, 1, 1, 1);
    endtask

    task automatic refused_request(input bit slot, input logic [24:0] beat, input string name);
        start_case(name);
        authorize(slot);
        request_fields(beat, 8'ha2);
        guard_req_valid = 1;
        axi_arready = 1;
        #1;
        check(!guard_req_ready && !axi_arvalid && protocol_fault, "bad native beat cannot leave fixed chosen authority");
        repeat (2) step();
        counts(0, 0, 0, 0, 0);
        check(parked && !guard_rsp_valid, "invalid scope produced no work or terminal");
    endtask

    task automatic missing_delimiter();
        start_case("slot change after both replies but without low separator");
        authorize(1'b0);
        good_line(A0, BASE, 8'hab, 8'h22);
        good_line(A1, BASE + 64'd64, 8'hbc, 8'h33);
        slot_select = 1;
        #1;
        check(busy && parked && !guard_req_ready && !axi_arvalid, "a selected slot cannot change without sampled low");
        step();
        slot_valid = 0;
        repeat (2) step();
        check(busy && parked && protocol_fault, "late low did not clear a proved ownership violation");
        counts(2, 2, 2, 2, 2);
    endtask

    initial begin
        checks = 0;
        cases = 0;
        two_slots();
        matched_error(1'b0);
        matched_error(1'b1);
        malformed_r(1'b0);
        premature_r();
        release_during_ar();
        change_during_reply();
        refused_request(1'b0, 25'd0, "small beat alias below high protected floor");
        refused_request(1'b0, B0, "inside full aperture but outside selected slot");
        refused_request(1'b1, B1, "upper-first not permitted even in selected slot");
        missing_delimiter();
        malformed_r(1'b1);
        start_case("coordinated reset after parked wrong-R debt");
        authorize(1'b1);
        good_line(B0, BASE + 64'd128, 8'ha0, 8'h71);
        good_line(B1, BASE + 64'd192, 8'hb0, 8'h15);
        delimit();
        counts(2, 2, 2, 2, 2);
        check(!busy && !parked && !protocol_fault, "fresh reset-era correctly completed scope");
        $display("PASS p164_descriptor_axi_reader checks=%0d scenarios=%0d", checks, cases);
        $finish;
    end
endmodule
