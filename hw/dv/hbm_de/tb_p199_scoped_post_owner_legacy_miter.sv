// SPDX-License-Identifier: Apache-2.0

module tb_p199_scoped_post_owner_legacy_miter;
    typedef struct packed {
        logic post_ready, writer_req_valid;
        logic [2:0] writer_req_kind;
        logic writer_result_ready, post_rsp_valid;
        logic [31:0] rsp_epoch;
        logic [3:0] rsp_status;
        logic [1:0] paid_mask, lo_bresp, hi_bresp;
        logic host_allow, busy, parked, protocol_fault;
    } outputs_t;

    localparam logic [31:0] BOOK_EPOCH = 32'h9000_0a1b;
    localparam logic [1:0] LO = 2'd0, HI = 2'd1, FOREIGN = 2'd2, UNKNOWN = 2'd3;
    logic clk = 1'b0, reset, independent_fault;
    logic page_active, full_stage, new_qualified;
    logic [31:0] page_epoch, post_page_epoch;
    logic post_valid, writer_req_ready, writer_taken, writer_result_valid, post_rsp_ready;
    logic [1:0] taken_choice, result_choice, writer_result_bresp;
    wire outputs_t gold[2], observed[2];
    int unsigned checked_edges = 0, checks = 0, cases = 0, unknown_cases = 0;

    function automatic logic [2:0] decode(
        input logic [1:0] choice, input logic [2:0] fixed_lo
    );
        case (choice)
            LO: return fixed_lo;
            HI: return 3'd5;
            FOREIGN: return 3'd4;
            UNKNOWN: return 3'b11x;
            default: return 3'bxxx;
        endcase
    endfunction

`define P199_MITER_PORTS(o) \
        .clk,.reset,.independent_fault,.page_active,.page_epoch,.staged_tail,.qualified_tail,.retired_tail, \
        .slot_live(2'b11),.post_valid,.post_ready(o.post_ready),.post_page_epoch, \
        .writer_req_valid(o.writer_req_valid),.writer_req_ready,.writer_req_kind(o.writer_req_kind), \
        .writer_taken,.writer_taken_kind,.writer_result_valid,.writer_result_ready(o.writer_result_ready), \
        .writer_result_kind,.writer_result_bresp,.post_rsp_valid(o.post_rsp_valid),.post_rsp_ready, \
        .post_rsp_page_epoch(o.rsp_epoch),.post_rsp_status(o.rsp_status),.post_rsp_paid_mask(o.paid_mask), \
        .post_rsp_lo_bresp(o.lo_bresp),.post_rsp_hi_bresp(o.hi_bresp),.warm_host_allow(o.host_allow), \
        .busy(o.busy),.parked(o.parked),.protocol_fault(o.protocol_fault)

    for (genvar g = 0; g < 2; ++g) begin : g_legacy
        localparam logic [63:0] BASE = (g == 0) ? 64'd128 : 64'd256;
        localparam logic [63:0] TAIL = (g == 0) ? 64'd256 : 64'd384;
        localparam logic [2:0] KIND = (g == 0) ? 3'd6 : 3'd7;
        wire [63:0] staged_tail = full_stage ? TAIL : BASE + 64'd64;
        wire [63:0] qualified_tail = new_qualified ? TAIL : BASE;
        wire [63:0] retired_tail = BASE;
        wire [2:0] writer_taken_kind = decode(taken_choice,KIND);
        wire [2:0] writer_result_kind = decode(result_choice,KIND);
        if (g == 0) begin : g_original_default
            VX_dxa_v2_b2_warm_post_owner_ref_default original (`P199_MITER_PORTS(gold[g]));
            VX_dxa_v2_b2_warm_post_owner current (`P199_MITER_PORTS(observed[g]));
        end else begin : g_original_third
            VX_dxa_v2_b2_warm_post_owner_ref_third #(.OLD_TAIL(BASE),.WARM_TAIL(TAIL),.POST_LO(KIND))
                original (`P199_MITER_PORTS(gold[g]));
            VX_dxa_v2_b2_warm_post_owner #(.OLD_TAIL(BASE),.WARM_TAIL(TAIL),.POST_LO(KIND))
                current (`P199_MITER_PORTS(observed[g]));
        end
    end
`undef P199_MITER_PORTS

    task automatic require(input bit condition, input string label);
        ++checks;
        if (!condition)
            $fatal(1,"%s: older fixed routes did not exercise the intended boundary",label);
    endtask

    task automatic sample(input string label);
        #1;
        for (int lane = 0; lane < 2; ++lane) begin
            ++checked_edges;
            if (gold[lane] !== observed[lane])
                $fatal(1,"%s: legacy shape %0d differs: original=%h tracked=%h",label,lane,gold[lane],observed[lane]);
        end
    endtask

    task automatic pulse;
        #1;
        clk = 1'b1;
        #1;
        clk = 1'b0;
    endtask

    task automatic begin_case;
        ++cases;
        reset = 1'b1;
        independent_fault = 1'b0;
        page_active = 1'b1;
        page_epoch = BOOK_EPOCH;
        post_page_epoch = BOOK_EPOCH;
        full_stage = 1'b1;
        new_qualified = 1'b0;
        post_valid = 1'b0;
        writer_req_ready = 1'b0;
        writer_taken = 1'b0;
        taken_choice = LO;
        writer_result_valid = 1'b0;
        result_choice = LO;
        writer_result_bresp = 2'd0;
        post_rsp_ready = 1'b0;
        pulse();
        sample("coordinated reset");
        reset = 1'b0;
        sample("quiescent legacy readiness");
        require(observed[0].post_ready && observed[1].post_ready,"real exact quiet eligibility");
    endtask

    task automatic book;
        post_valid = 1'b1;
        sample("upper fixed POST offer");
        require(observed[0].post_ready && observed[1].post_ready &&
                !observed[0].writer_req_valid && !observed[1].writer_req_valid,
                "real upper take does not pay or expose its lower immediately");
        pulse();
        post_valid = 1'b0;
        pulse();
        sample("first registered lower LO held");
        require(observed[0].writer_req_valid && observed[1].writer_req_valid &&
                observed[0].writer_req_kind == 3'd6 && observed[1].writer_req_kind == 3'd7,
                "legacy fixed low kind in each actual profile");
    endtask

    task automatic join_halves(input logic [1:0] choice);
        writer_req_ready = 1'b1;
        sample("real lower typed request accept");
        require(observed[0].writer_req_valid && observed[1].writer_req_valid,
                "old exposed offer genuinely takes");
        pulse();
        writer_req_ready = 1'b0;
        writer_taken = 1'b1;
        taken_choice = choice;
        sample("separate actual lower joined notification");
        require(!observed[0].writer_result_ready && !observed[1].writer_result_ready,
                "joined notification does not pay a B");
        pulse();
        writer_taken = 1'b0;
        if (choice == HI) new_qualified = 1'b1;
        sample("edge after real lower join");
    endtask

    task automatic pay_b(input logic [1:0] choice, response);
        result_choice = choice;
        writer_result_bresp = response;
        sample("matching owned B kind before VALID");
        require(observed[0].writer_result_ready && observed[1].writer_result_ready,
                "legacy B READY uses raw exact kind independently of VALID");
        writer_result_valid = 1'b1;
        sample("genuine matching old B payment");
        require(observed[0].writer_result_ready && observed[1].writer_result_ready &&
                !observed[0].post_rsp_valid && !observed[1].post_rsp_valid,
                "old B take is not outward report pay");
        pulse();
        writer_result_valid = 1'b0;
        sample("edge after owned old B pay");
    endtask

    task automatic open_high;
        pulse();
        sample("stable HI offer after paid low B");
        require(observed[0].writer_req_valid && observed[1].writer_req_valid &&
                observed[0].writer_req_kind == 3'd5 && observed[1].writer_req_kind == 3'd5,
                "old HI kind is exactly 5 in both geometries");
        pulse();
        sample("HI held while lower not ready");
        require(observed[0].writer_req_kind == 3'd5 && observed[1].writer_req_kind == 3'd5,
                "old held HI is immutable");
    endtask

    task automatic report_and_pay(
        input logic [3:0] status,
        input logic [1:0] mask, low_b, high_b,
        input logic grant
    );
        pulse();
        for (int hold_cycle = 0; hold_cycle < 3; ++hold_cycle) begin
            sample("held original upper POST result");
            for (int lane = 0; lane < 2; ++lane)
                require(observed[lane].post_rsp_valid && !observed[lane].host_allow &&
                        !observed[lane].writer_req_valid &&
                        {observed[lane].rsp_epoch,observed[lane].rsp_status,observed[lane].paid_mask,
                         observed[lane].lo_bresp,observed[lane].hi_bresp} ===
                        {BOOK_EPOCH,status,mask,low_b,high_b},
                        "exact paid-prefix failure/success stays held and carries original epoch");
            pulse();
        end
        post_rsp_ready = 1'b1;
        sample("true original upper result pay");
        pulse();
        post_rsp_ready = 1'b0;
        sample("post result paid, new output only on earned host grant");
        for (int lane = 0; lane < 2; ++lane)
            require(!observed[lane].post_rsp_valid && !observed[lane].post_ready &&
                    (observed[lane].host_allow === grant) && (observed[lane].parked === !grant),
                    "exact grant or park and no automatic legacy replay");
    endtask

    initial begin
        begin_case();
        post_page_epoch = BOOK_EPOCH + 32'd1;
        post_valid = 1'b1;
        sample("wrong public page echo is not admission");
        require(!observed[0].post_ready && !observed[1].post_ready,"wrong epoch refused");
        pulse();
        post_page_epoch = BOOK_EPOCH;
        full_stage = 1'b0;
        sample("only one staged ticket is not a legacy pair");
        require(!observed[0].post_ready && !observed[1].post_ready,"unpaid stage cannot capture");
        pulse();
        full_stage = 1'b1;
        book();
        pulse();
        sample("LO offer held across real stall");
        join_halves(LO);
        pay_b(LO,2'd0);
        open_high();
        join_halves(HI);
        pay_b(HI,2'd0);
        report_and_pay(4'd0,2'b11,2'd0,2'd0,1'b1);
        independent_fault = 1'b1;
        pulse();
        sample("old earned reporting permission survives late fault");
        require(observed[0].host_allow && observed[1].host_allow &&
                observed[0].parked && observed[1].parked,"no retraction or fresh reuse after late transport stop");

        begin_case();
        book();
        join_halves(LO);
        page_epoch = BOOK_EPOCH + 32'd1;
        sample("live page changes after original command is physically owed");
        require(observed[0].parked && observed[1].parked,"late page drift fenced fresh work");
        pay_b(LO,2'd0);
        report_and_pay(4'd3,2'b01,2'd0,2'd0,1'b0);
        require(observed[0].protocol_fault && observed[1].protocol_fault,"original old fault after genuine old B");

        begin_case();
        book();
        join_halves(LO);
        pay_b(LO,2'd2);
        report_and_pay(4'd1,2'b01,2'd2,2'd0,1'b0);

        begin_case();
        book();
        join_halves(LO);
        pay_b(LO,2'd0);
        open_high();
        join_halves(HI);
        pay_b(HI,2'd3);
        report_and_pay(4'd2,2'b11,2'd0,2'd3,1'b0);

        begin_case();
        book();
        independent_fault = 1'b1;
        sample("late independent fault with previously held LO offer");
        require(observed[0].writer_req_valid && observed[1].writer_req_valid,"older offer cannot retract");
        join_halves(LO);
        pay_b(LO,2'd0);
        report_and_pay(4'd4,2'b01,2'd0,2'd0,1'b0);

        begin_case();
        book();
        join_halves(LO);
        writer_result_valid = 1'b1;
        result_choice = FOREIGN;
        sample("real unowned lower kind exposed, not hidden by translation");
        require(!observed[0].writer_result_ready && !observed[1].writer_result_ready,"foreign B cannot pay");
        pulse();
        require(observed[0].protocol_fault && observed[1].protocol_fault,"raw foreign B causes sticky owner diagnostic");
        result_choice = LO;
        sample("same maliciously changed head cannot requalify");
        require(!observed[0].writer_result_ready && !observed[1].writer_result_ready,"no same-head retry credit");
        pulse();
        writer_result_valid = 1'b0;
        pulse();
        pay_b(LO,2'd0);
        report_and_pay(4'd3,2'b01,2'd0,2'd0,1'b0);

`ifdef P199_TRUE_FOUR_STATE
        begin_case();
        ++unknown_cases;
        book();
        join_halves(LO);
        writer_result_valid = 1'b1;
        result_choice = UNKNOWN;
        sample("real unknown kind from old raw writer port");
        require(!observed[0].writer_result_ready && !observed[1].writer_result_ready,"unknown old kind cannot pay");
        pulse();
        require(observed[0].protocol_fault && observed[1].protocol_fault,"unknown raw head is not hidden");
        writer_result_valid = 1'b0;
        pulse();
        pay_b(LO,2'd0);
        report_and_pay(4'd3,2'b01,2'd0,2'd0,1'b0);
`endif

        $display("P199_SCOPED_POST_OWNER_LEGACY_MITER_PASS cases=%0d pin_comparisons=%0d checks=%0d unknown_cases=%0d",
            cases,checked_edges,checks,unknown_cases);
        $finish;
    end
endmodule
