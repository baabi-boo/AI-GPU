// SPDX-License-Identifier: Apache-2.0
module tb_p168_transport_axil_writer;
    logic clk = 0, reset = 1;
    logic req_valid = 0, result_ready = 0;
    logic [2:0] req_kind = 0;
    wire req_ready, taken, result_valid, idle, protocol_fault;
    wire [2:0] taken_kind, result_kind;
    wire [1:0] result_bresp;
    VX_cp_axil_s_if axil();

    VX_dxa_v2_b2_transport_axil_writer dut (
        .clk, .reset, .req_valid, .req_ready, .req_kind, .taken, .taken_kind,
        .result_valid, .result_ready, .result_kind, .result_bresp,
        .idle, .protocol_fault, .axil
    );

    // Independent stock fixed-word reference, indexed only by actual upper take.
    localparam logic [15:0] ADDRS [6] = '{16'h110,16'h114,16'h000,16'h11c,16'h120,16'h124};
    localparam logic [31:0] WORDS [6] = '{32'h1000,32'd0,32'd1,32'd1,32'd128,32'd0};
    int unsigned checks, cycles, scenarios;
    string current_case;
    event sample_edge;
    bit have_book, aw_seen, w_seen, expect_taken;
    logic [2:0] booked_kind;
    int unsigned books, aw_pays, w_pays, takes, b_pays;

    task automatic check(input bit good, input string why);
        ++checks;
        if (!good)
            $fatal(1, "p168 AXIL writer cycle=%0d case=%s: %s", cycles,current_case,why);
    endtask

    // Pre-edge ledger has no access to writer internals. VALID alone never
    // advances it, and the exact B handshake must agree on both boundaries.
    always @(sample_edge) begin : g_ledger
        bit previous_pair, pay;
        ++cycles;
        check({axil.arvalid,axil.araddr,axil.rready} === '0, "write-only route opened a read");
        if (reset) begin
            check({req_ready,taken,result_valid,axil.awvalid,axil.wvalid,axil.bready} === '0,
                  "reset asserted a transaction");
            {have_book,aw_seen,w_seen,expect_taken} = '0;
            booked_kind = '0;
            books = 0; aw_pays = 0; w_pays = 0; takes = 0; b_pays = 0;
        end else begin
            check(taken === expect_taken, "taken is not exactly one cycle after the actual split pair");
            if (taken) begin
                check(have_book && aw_seen && w_seen && taken_kind === booked_kind,
                      "taken omitted or substituted the old original kind");
                check(!result_valid && !axil.bready, "taken pulse also exposed/paid a B");
                ++takes;
            end
            previous_pair = aw_seen && w_seen;
            if (req_valid && req_ready) begin
                check(!have_book && req_kind < 3'd6 && !taken && !result_valid
                      && !axil.awvalid && !axil.wvalid, "upper booking spent or reused lower work");
                booked_kind = req_kind;
                have_book = 1;
                ++books;
            end
            if (axil.awvalid) begin
                check(have_book && !aw_seen, "extra/unowned address offer");
                check(axil.awaddr === ADDRS[booked_kind], "address changed or decoded to the wrong stock word");
                if (axil.awready) begin
                    aw_seen = 1;
                    ++aw_pays;
                end
            end
            if (axil.wvalid) begin
                check(have_book && !w_seen, "extra/unowned write data offer");
                check(axil.wdata === WORDS[booked_kind] && axil.wstrb === 4'hf,
                      "original data/strobe changed or decoded to the wrong stock word");
                if (axil.wready) begin
                    w_seen = 1;
                    ++w_pays;
                end
            end
            expect_taken = have_book && !previous_pair && aw_seen && w_seen;
            if (result_valid)
                check(have_book && previous_pair && !taken && axil.bvalid === 1'b1
                      && result_kind === booked_kind && result_bresp === axil.bresp,
                      "typed B was fabricated or substituted");
            pay = (result_valid === 1'b1) && (result_ready === 1'b1);
            check(axil.bready === pay, "lower B READY did not equal the true upper typed payment");
            if (axil.bvalid && axil.bready) begin
                check(have_book && previous_pair && pay, "lower B paid without its old exact typed owner");
                ++b_pays;
                {have_book,aw_seen,w_seen} = '0;
            end
        end
    end

    task automatic tick();
        #1;
        -> sample_edge;
        #1; clk = 1;
        #1; clk = 0;
        #1;
    endtask

    task automatic select_case(input string name);
        current_case = name;
        ++scenarios;
    endtask

    task automatic coordinated_reset();
        reset = 1;
        req_valid = 0; req_kind = 0; result_ready = 0;
        axil.awready = 0; axil.wready = 0;
        axil.bvalid = 0; axil.bresp = 0;
        axil.arready = 1; axil.rvalid = 0; axil.rresp = 0; axil.rdata = 0;
        tick();
        reset = 0;
        #1;
        check(idle && !protocol_fault && req_ready, "clean coordinated reset did not restore idle");
    endtask

    task automatic no_lower_effect();
        check({axil.awvalid,axil.wvalid,axil.bready,taken,result_valid} === '0,
              "a refusal or a book produced lower effects");
    endtask

    task automatic book(input logic [2:0] kind);
        int unsigned before_books;
        before_books = books;
        req_kind = kind; req_valid = 1;
        #1;
        check(req_ready, "real command could not be booked");
        no_lower_effect();
        tick();
        req_valid = 0;
        #1;
        check(books == before_books + 1 && !req_ready && !idle,
              "capture never booked or immediately re-used the slot");
        no_lower_effect();
    endtask

    task automatic open_pair();
        tick();
        check(axil.awvalid && axil.wvalid && !taken && !result_valid,
              "fixed original AW/W were not exposed after the separate book edge");
    endtask

    task automatic split_pair(input bit w_first);
        int unsigned before_aw, before_w, before_taken;
        before_aw = aw_pays;
        before_w = w_pays;
        before_taken = takes;
        repeat (2) begin
            tick();
            check(axil.awvalid && axil.wvalid && !taken, "initial independent AW/W hold withdrew");
        end
        axil.awready = !w_first;
        axil.wready = w_first;
        tick();
        axil.awready = 0; axil.wready = 0;
        repeat (2) begin
            check(axil.awvalid === w_first && axil.wvalid === !w_first && !taken && !result_valid,
                  "wrong remaining half or early joined credit");
            check(aw_pays == before_aw + int'(!w_first) && w_pays == before_w + int'(w_first),
                  "split first half did not truly pay exactly once");
            tick();
        end
        axil.awready = w_first;
        axil.wready = !w_first;
        tick();
        axil.awready = 0; axil.wready = 0;
        check(aw_pays == before_aw + 1 && w_pays == before_w + 1
              && taken && takes == before_taken && !result_valid,
              "joined pair did not earn a newly registered, separate take notification");
    endtask

    task automatic wait_b(input logic [1:0] code);
        // An already-owned response can be visible during registered TAKEN,
        // but the true typed result is a later phase and must not pay yet.
        axil.bvalid = 1; axil.bresp = code; result_ready = 1;
        #1;
        check(taken && !result_valid && !axil.bready, "early B paid on taken notification");
        tick();
        result_ready = 0;
        #1;
        check(!taken && result_valid && !axil.bready && result_bresp === code,
              "genuine older B did not reach separate held typed output");
    endtask

    task automatic pay_b(input logic [1:0] code, input bit next_valid, input logic [2:0] next_kind);
        int unsigned before_b;
        before_b = b_pays;
        req_valid = next_valid;
        req_kind = next_kind;
        result_ready = 1;
        #1;
        check(result_valid && axil.bready && !req_ready && result_bresp === code,
              "old B was not truly payable, or a new book reused the paying edge");
        tick();
        axil.bvalid = 0; result_ready = 0;
        #1;
        check(!result_valid && !axil.bready && b_pays == before_b + 1, "B did not pay exactly once");
    endtask

    task automatic all_words();
        logic [1:0] code;
        select_case("all six stock words; both splits, held true OK and DECERR");
        coordinated_reset();
        for (int unsigned i = 0; i < 6; ++i) begin
            book(3'(i));
            open_pair();
            split_pair(i[0] == 1'b0);
            code = i == 2 ? 2'b11 : 2'b00; // Preserve real errors, do not reinterpret as success.
            wait_b(code);
            req_kind = 3'(5-i);
            repeat (3) begin
                tick();
                check(result_valid && !axil.bready && !req_ready && !idle
                      && result_kind === 3'(i) && result_bresp === code,
                      "held typed B changed with an unrelated request input");
            end
            pay_b(code,i < 5,3'(i+1));
            check(idle && !protocol_fault, "typed known B permanently faulted the transport");
        end
        check(books == 6 && aw_pays == 6 && w_pays == 6 && takes == 6 && b_pays == 6,
              "fixed words did not each have one real paid chain");
    endtask

    task automatic invalid_kind(input logic [2:0] kind, input string name);
        select_case(name);
        coordinated_reset();
        req_kind = kind; req_valid = 1;
        axil.awready = 1; axil.wready = 1;
        #1;
        check(!req_ready, "invalid kind was accepted at the upper edge");
        no_lower_effect();
        tick();
        check(protocol_fault && !idle && !req_ready, "invalid kind did not park");
        req_kind = 3'd0;
        repeat (3) begin
            tick();
            no_lower_effect();
            check(!req_ready && books == 0, "corrected malformed head escaped the park");
        end
    endtask

    task automatic orphan_cold();
        select_case("cold orphan B wins against fresh upper booking");
        coordinated_reset();
        req_kind = 3'd2; req_valid = 1; result_ready = 1;
        axil.awready = 1; axil.wready = 1; axil.bvalid = 1;
        #1;
        check(!req_ready && !idle, "cold unexpected B left a book edge live");
        no_lower_effect();
        tick();
        axil.bvalid = 0;
        repeat (2) begin
            tick();
            no_lower_effect();
            check(protocol_fault && !req_ready && books == 0, "cold orphan later requalified");
        end
    endtask

    task automatic orphan_before_issue();
        select_case("orphan after local book but before either stock offer");
        coordinated_reset();
        book(3'd0);
        axil.awready = 1; axil.wready = 1; axil.bvalid = 1; result_ready = 1;
        tick();
        axil.bvalid = 0;
        repeat (2) begin
            tick();
            no_lower_effect();
            check(books == 1 && aw_pays == 0 && w_pays == 0 && takes == 0 && b_pays == 0
                  && protocol_fault && !idle, "parked pre-effect book leaked or forged a take/response");
        end
    endtask

    task automatic premature_with_old_halves(input logic invalid_b, input string name);
        select_case(name);
        coordinated_reset();
        book(3'd4);
        open_pair();
        axil.wready = 1;
        tick();
        axil.wready = 0; axil.bvalid = invalid_b; result_ready = 1;
        #1;
        check(aw_pays == 0 && w_pays == 1 && axil.awvalid && !axil.wvalid
              && !result_valid && !axil.bready && !taken,
              "early B paid or revoked the exposed old address");
        tick();
        check(protocol_fault && axil.awvalid && axil.awaddr === 16'h120 && !taken,
              "latched early B displaced the original address offer");
        axil.awready = 1;
        tick();
        axil.awready = 0;
        check(taken && aw_pays == 1 && w_pays == 1 && !result_valid,
              "authentic remaining address did not independently finish the W-first join");
        tick();   // Same invalid B is still present after the registered join.
        check(takes == 1 && b_pays == 0 && !result_valid && !axil.bready,
              "previously refused B became attributable after the join");
        axil.bvalid = 0;
        tick();
        axil.bvalid = 1; axil.bresp = 2'b00;
        repeat (2) begin
            tick();
            no_lower_effect();
            check(protocol_fault && !req_ready && b_pays == 0 && takes == 1,
                  "unattributable replacement resurrected the old response");
        end
    endtask

    task automatic held_good_b_and_stray_r();
        select_case("unrelated read fault does not revoke an exact exposed old B");
        coordinated_reset();
        book(3'd5);
        open_pair();
        split_pair(0);
        wait_b(2'b11);
        axil.rvalid = 1;
        repeat (2) begin
            tick();
            check(protocol_fault && result_valid && !axil.bready && result_kind === 3'd5
                  && result_bresp === 2'b11, "unrelated read fault rewrote/blocked legitimate old B");
        end
        pay_b(2'b11,1,3'd0);
        axil.rvalid = 0;
        repeat (2) begin
            tick();
            no_lower_effect();
            check(protocol_fault && !req_ready && !idle && books == 1 && b_pays == 1,
                  "old B payment incorrectly rearmed the faulted writer");
        end
    endtask

    task automatic reset_with_partial_pair();
        select_case("coordinated reset and peer flush after only one actual old half");
        coordinated_reset();
        book(3'd1);
        open_pair();
        axil.awready = 1;
        tick();
        axil.awready = 0;
        check(aw_pays == 1 && w_pays == 0 && axil.wvalid && !axil.awvalid && !taken,
              "reset test lacked a genuine partial AW-first debt");
        coordinated_reset(); // Both local writer and modeled slave; do not replay old B.
        check(books == 0 && aw_pays == 0 && w_pays == 0 && takes == 0 && b_pays == 0,
              "coordinated reset created or retained a false prior transaction");
        book(3'd1);
        open_pair();
        split_pair(1);
        wait_b(2'b00);
        pay_b(2'b00,0,0);
        check(books == 1 && aw_pays == 1 && w_pays == 1 && takes == 1 && b_pays == 1 && idle,
              "fresh real transfer did not succeed after coordinated reset");
    endtask

`ifdef P168_REAL_FOUR_STATE
    // Do not enable these runtime credit cases on a 2-state simulation.
    localparam bit REAL_FOUR_STATE = 1;
    task automatic unknown_owned_response();
        select_case("unknown BRESP on first owned head cannot pay or later become known");
        coordinated_reset();
        book(3'd0);
        open_pair();
        split_pair(1);
        tick();
        axil.bvalid = 1; axil.bresp = 2'bx1; result_ready = 1;
        tick();
        check(protocol_fault && !result_valid && !axil.bready && b_pays == 0,
              "unknown owned response crossed the typed boundary");
        axil.bresp = 2'b00;
        repeat (2) begin
            tick();
            no_lower_effect();
            check(protocol_fault && b_pays == 0, "late known response cleared refused X head");
        end
    endtask
`else
    localparam bit REAL_FOUR_STATE = 0;
`endif

    initial begin
        checks = 0; cycles = 0; scenarios = 0;
        all_words();
        invalid_kind(3'd6,"invalid known kind six");
        invalid_kind(3'd7,"invalid known kind seven");
        orphan_cold();
        orphan_before_issue();
        premature_with_old_halves(1'b1,"early known B while exposed old W-first address drains");
        held_good_b_and_stray_r();
        reset_with_partial_pair();
`ifdef P168_REAL_FOUR_STATE
        check($isunknown(1'bx), "four-state cases need actual 4-state behavior");
        invalid_kind(3'b0x1,"unknown kind must not alias a genuine fixed write");
        premature_with_old_halves(1'bx,"unknown BVALID while exposed old W-first address drains");
        unknown_owned_response();
`endif
        $display("PASS p168_transport_axil_writer checks=%0d scenarios=%0d four_state=%0d",
                 checks,scenarios,REAL_FOUR_STATE);
        $finish;
    end
endmodule
