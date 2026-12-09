// SPDX-License-Identifier: Apache-2.0
module tb_p201_post_writer_debt_lane;
    logic clk = 0, reset = 1;
    logic [2:0] selected_lane;
    logic writer_req_valid, writer_req_ready, writer_taken, writer_result_valid, writer_result_ready;
    wire request_allowed, book_fire, release_fire, busy, protocol_fault;
    wire [2:0] debt_lane;
    VX_dxa_v2_b2_post_writer_debt_lane #(.LANES(3)) dut (.*);

    int unsigned checks, books, releases, cases;
    int unsigned four_state_checks = 0;
    // Executable return-routing contract: a live new lane is not a B owner.
    wire [2:0] receipt_valid = writer_result_valid ? debt_lane : 3'b000;
    wire [2:0] taken_lane = writer_taken ? debt_lane : 3'b000;
    task automatic check(input bit ok,input string why);
        ++checks;
        if (!ok) $fatal(1,"P201 actual writer debt route: %s",why);
    endtask
    task automatic tick();
        #1;
        if (book_fire) ++books;
        if (release_fire) ++releases;
        #1; clk=1;
        #1; clk=0;
        #1;
    endtask
    task automatic begin_case();
        ++cases;
        reset=1; selected_lane=3'b001; writer_req_valid=0; writer_req_ready=0;
        writer_taken=0; writer_result_valid=0; writer_result_ready=0;
        tick(); reset=0; #1;
        check(request_allowed && !busy && debt_lane===3'b000 && !protocol_fault,"coordinated reset restored empty custody");
    endtask
    task automatic capture(input logic [2:0] lane);
        selected_lane=lane; writer_req_valid=1; writer_req_ready=0;
        repeat (2) begin
            #1; check(request_allowed && !book_fire && !busy && debt_lane===3'b000,"presented request with READY low cannot book");
            tick();
        end
        writer_req_ready=1; #1;
        check(book_fire && request_allowed && !busy && debt_lane===3'b000,"true writer acceptance, before storage edge");
        tick(); writer_req_ready=0; writer_req_valid=0; #1;
        check(!book_fire && busy && debt_lane===lane && !request_allowed,"only captured lane owns debt");
    endtask
    task automatic held_case(input logic [2:0] saved,input logic [2:0] other);
        begin_case();
        capture(saved);
        selected_lane=other; writer_req_valid=1; writer_req_ready=0;
        writer_taken=1; #1;
        check(taken_lane===saved && !release_fire && !book_fire,"taken goes only to the accepted requester and cannot release");
        tick(); writer_taken=0; writer_result_valid=1;
        repeat (3) begin
            #1;
            check(receipt_valid===saved && debt_lane===saved && busy && !request_allowed && !release_fire && !book_fire,
                  "held typed B stays with its accepted lane despite conflicting fresh selector");
            tick();
        end
        writer_result_ready=1; #1;
        check(release_fire && !book_fire && !request_allowed && receipt_valid===saved,
              "the old payment cannot admit a fresh same-edge booking");
        tick(); writer_result_valid=0; writer_result_ready=0; writer_req_ready=0; #1;
        check(request_allowed && !busy && debt_lane===3'b000 && !book_fire,"lane released only after actual typed payment");
    endtask
    initial begin
        held_case(3'b001,3'b010);
        held_case(3'b010,3'b100);
        held_case(3'b100,3'b001);
        begin_case();
        // A known two-lane request cannot become the owner even if the raw
        // requester pins are both high; old lane remains empty.
        selected_lane=3'b011; writer_req_valid=1; writer_req_ready=1;
        #1; check(!request_allowed && !book_fire && !busy,"multi-hot selector is never an owner");
        tick(); writer_req_valid=0; writer_req_ready=0;
        #1; check(debt_lane===3'b000 && !busy,"malformed selection did not capture a lane");

        begin_case(); capture(3'b001);
        selected_lane=3'b100; writer_req_valid=1; writer_req_ready=1;
        #1;
        check(!request_allowed && !book_fire && debt_lane===3'b001,"impossible lower double booking cannot replace old debt");
        tick(); writer_req_valid=0; writer_req_ready=0;
        check(protocol_fault && busy && debt_lane===3'b001,"diagnostic cannot discard original owed transaction");
        writer_result_valid=1; writer_result_ready=1; #1;
        check(release_fire && receipt_valid===3'b001,"authentic old payment survives sticky diagnostic");
        tick(); writer_result_valid=0; writer_result_ready=0; #1;
        check(protocol_fault && !busy && !request_allowed,"sticky fault blocks new work after authentic debt pays");

        begin_case();
        writer_result_valid=1; writer_result_ready=0;
        #1; check(!request_allowed && !release_fire && receipt_valid===3'b000,"orphan result cannot become payable");
        tick(); writer_result_valid=0; #1;
        check(protocol_fault && !request_allowed && !busy,"orphan diagnostic blocks future fresh work");

`ifdef P201_TRUE_FOUR_STATE
        begin_case();
        selected_lane=3'bx01; writer_req_valid=1; writer_req_ready=1;
        #1;
        check(!request_allowed && !book_fire && !busy,"real mixed-X one-hot lookalike cannot book");
        ++four_state_checks;
        tick(); writer_req_valid=0; writer_req_ready=0;
        #1; check(debt_lane===3'b000,"four-state malformed selector left no owner");
        ++four_state_checks;
        begin_case(); capture(3'b010);
        selected_lane=3'b100; writer_result_valid=1; writer_result_ready=1'bx;
        #1; check(!release_fire && receipt_valid===3'b010,"unknown result READY cannot pay or retag known debt");
        ++four_state_checks;
        tick();
        reset=1'bx; writer_result_ready=1; #1;
        check(!release_fire && !book_fire && debt_lane===3'b000,"unknown reset masks interaction, not a coordinated release");
        ++four_state_checks;
        tick(); reset=1'bz; tick(); reset=0; #1;
        check(debt_lane===3'b010 && release_fire,"original owed lane survives both ambiguous resets");
        ++four_state_checks;
        tick(); writer_result_valid=0; writer_result_ready=0; #1;
        check(!busy && debt_lane===3'b000,"real final B paid original depth-one token");
        ++four_state_checks;
`endif
        $display("P201_POST_WRITER_DEBT_LANE_PASS cases=%0d checks=%0d books=%0d releases=%0d four_state=%0d",
                 cases,checks,books,releases,four_state_checks);
        $finish;
    end
endmodule
