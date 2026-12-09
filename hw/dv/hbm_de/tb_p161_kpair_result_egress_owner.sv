// SPDX-License-Identifier: Apache-2.0

// Abstract pins only. The driver stands in for the admitted P160 service and
// the stock window client; it does not claim any TMEM, guard, or media work.
module tb_p161_kpair_result_egress_owner;
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;

    localparam logic [31:0] EPOCH = 32'h9b63_1452;
    localparam logic [TCU_V2_DESC_ID_W-1:0] DESC = TCU_V2_DESC_ID_W'(8'h93);
    localparam logic [7:0] TAG = 8'h64;
    localparam logic [63:0] SRC_FIRST = 64'h240, SRC_END = 64'h300, DEST = 64'h340;
    localparam logic [511:0] ROW = {
        64'h89abcdef_0000fffe, 64'h00404040_01ff0000, 64'hb75300ca_cddd0102, 64'h01234567_76543210,
        64'h0045ff33_01ddee77, 64'h7fffffff_80000000, 64'hf1200166_00003e49, 64'hfedcba98_01020304
    };

    logic clk, reset, allocation_live, transport_protocol_fault, p160_protocol_fault;
    logic source_booked, dest_grant_live;
    logic [31:0] booked_source_epoch, dest_grant_epoch;
    logic [63:0] booked_source_base, booked_source_end, dest_grant_base, dest_grant_end;
    logic p160_write_fire, p160_write_retired;
    logic [31:0] p160_write_epoch;
    logic [TCU_V2_DESC_ID_W-1:0] p160_write_desc_id;
    logic [1:0] p160_write_status;

    logic export_cmd_valid, row_read_cmd_ready, read_terminal_allow, row_read_rsp_valid;
    logic [31:0] export_cmd_epoch, row_read_rsp_epoch;
    logic [TCU_V2_DESC_ID_W-1:0] export_cmd_desc_id, row_read_rsp_desc_id;
    logic [7:0] export_cmd_tag;
    logic [63:0] export_cmd_dst;
    logic [1:0] row_read_rsp_status;
    logic [7:0][63:0] row_read_rsp_data;
    logic row_read_rsp_ld_paid, row_read_rsp_ld_ecc_ce, row_read_rsp_ld_ecc_ue;
    tmem_status_e row_read_rsp_ld_status;
    logic [7:0] row_read_rsp_ld_lane_mask;
    wire export_cmd_ready, row_read_cmd_valid, row_read_rsp_ready;
    wire [31:0] row_read_cmd_epoch;
    wire [TCU_V2_DESC_ID_W-1:0] row_read_cmd_desc_id;

    logic client_req_ready, write_terminal_allow, client_rsp_valid;
    logic [1:0] client_rsp_op;
    logic [7:0] client_rsp_tag;
    logic [511:0] client_rsp_data;
    logic client_rsp_corrected, client_rsp_error;
    logic [2:0] client_rsp_status;
    wire client_req_valid, client_rsp_ready;
    wire [1:0] client_req_op;
    wire [24:0] client_req_beat;
    wire [7:0] client_req_tag;
    wire [511:0] client_req_data;
    wire [63:0] client_req_strobe;

    logic export_rsp_ready;
    wire export_rsp_valid, busy, parked, protocol_fault;
    wire [31:0] export_rsp_epoch;
    wire [TCU_V2_DESC_ID_W-1:0] export_rsp_desc_id;
    wire [7:0] export_rsp_tag;
    wire [63:0] export_rsp_dst;
    wire [2:0] export_rsp_status;
    wire [6:0] export_rsp_verified_bytes;
    wire export_rsp_read_paid, export_rsp_ld_paid, export_rsp_ld_ecc_ce, export_rsp_ld_ecc_ue;
    wire [1:0] export_rsp_read_status;
    wire tmem_status_e export_rsp_ld_status;
    wire [7:0] export_rsp_ld_lane_mask;
    wire export_rsp_write_paid, export_rsp_write_error, export_rsp_write_corrected;
    wire [2:0] export_rsp_write_status;

    VX_dxa_v2_guarded_kpair_result_egress_owner u_dut (.*);
    int unsigned checks = 0, scenarios = 0, cycle = 0;
    int unsigned commands, row_requests, row_returns, write_requests, write_returns, reports;
    string test_name;

    task automatic check(input logic ok, input string explanation);
        checks++;
        if (ok !== 1'b1) $fatal(1, "%s c%0d: %s", test_name, cycle, explanation);
    endtask

    // Sample the six actual transfers just before the only active edge.
    task automatic step;
        #1;
        if (!reset) begin
            if (export_cmd_valid && export_cmd_ready) commands++;
            if (row_read_cmd_valid && row_read_cmd_ready) row_requests++;
            if (row_read_rsp_valid && row_read_rsp_ready) row_returns++;
            if (client_req_valid && client_req_ready) write_requests++;
            if (client_rsp_valid && client_rsp_ready) write_returns++;
            if (export_rsp_valid && export_rsp_ready) reports++;
        end
        clk = 1;
        #1;
        clk = 0;
        cycle++;
        #1;
    endtask

    task automatic nothing_owed(input string why);
        check(!export_rsp_valid && (export_rsp_verified_bytes == 7'd0) && !client_req_valid
              && !export_rsp_read_paid && !export_rsp_write_paid, why);
    endtask

    task automatic init_case(input string name);
        test_name = name;
        scenarios++;
        cycle = 0;
        commands = 0;
        row_requests = 0;
        row_returns = 0;
        write_requests = 0;
        write_returns = 0;
        reports = 0;
        reset = 1;
        clk = 0;
        allocation_live = 0;
        transport_protocol_fault = 0;
        p160_protocol_fault = 0;
        source_booked = 0;
        booked_source_epoch = EPOCH;
        booked_source_base = SRC_FIRST;
        booked_source_end = SRC_END;
        dest_grant_live = 0;
        dest_grant_epoch = EPOCH;
        dest_grant_base = DEST;
        dest_grant_end = DEST + 64'd64;
        p160_write_fire = 0;
        p160_write_retired = 0;
        p160_write_epoch = EPOCH;
        p160_write_desc_id = DESC;
        p160_write_status = 0;
        export_cmd_valid = 0;
        export_cmd_epoch = EPOCH;
        export_cmd_desc_id = DESC;
        export_cmd_tag = TAG;
        export_cmd_dst = DEST;
        row_read_cmd_ready = 0;
        read_terminal_allow = 0;
        row_read_rsp_valid = 0;
        row_read_rsp_epoch = EPOCH;
        row_read_rsp_desc_id = DESC;
        row_read_rsp_status = 0;
        row_read_rsp_data = ROW;
        row_read_rsp_ld_paid = 1;
        row_read_rsp_ld_status = TMEM_STATUS_OK;
        row_read_rsp_ld_lane_mask = 8'hff;
        row_read_rsp_ld_ecc_ce = 0;
        row_read_rsp_ld_ecc_ue = 0;
        client_req_ready = 0;
        write_terminal_allow = 0;
        client_rsp_valid = 0;
        client_rsp_op = 2'd1;
        client_rsp_tag = TAG;
        client_rsp_data = 0;
        client_rsp_corrected = 0;
        client_rsp_error = 0;
        client_rsp_status = 0;
        export_rsp_ready = 0;
        repeat (2) step();
        reset = 0;
        #1;
    endtask

    task automatic authorise(
        input logic [63:0] grant_lo, grant_hi, request_address, input logic check_cold_offer
    );
        allocation_live = 1;
        source_booked = 1;
        dest_grant_base = grant_lo;
        dest_grant_end = grant_hi;
        export_cmd_dst = request_address;
        if (check_cold_offer) begin
            // A grant-looking level alone can't replace the original
            // accepted P160 write receipt or its later retirement.
            export_cmd_valid = 1;
            row_read_cmd_ready = 1;
            dest_grant_live = 1;
            #1;
            check(!row_read_cmd_valid && !export_cmd_ready && !busy, "unpaid prior write exposed work");
            step();
            dest_grant_live = 0;
            row_read_cmd_ready = 0;
        end
        p160_write_fire = 1;
        step();
        p160_write_fire = 0;
        if (check_cold_offer) begin
            dest_grant_live = 1;
            #1;
            check(!row_read_cmd_valid && !export_cmd_ready, "write payment substituted for retirement");
            step();
            dest_grant_live = 0;
        end
        p160_write_retired = 1;
        #1;
        check(!row_read_cmd_valid && !export_cmd_ready && commands == 0, "unpaid grant opened export");
        step();
        dest_grant_live = 1;
        export_cmd_valid = 1;
        #1;
    endtask

    task automatic start_good(input logic [63:0] address, input logic check_cold_offer);
        authorise(address, address + 64'd64, address, check_cold_offer);
        repeat (2) begin
            check(row_read_cmd_valid && row_read_cmd_epoch == EPOCH && row_read_cmd_desc_id == DESC
                  && !export_cmd_ready && row_requests == 0 && commands == 0,
                  "wrong held original row command or credited before actual readiness");
            nothing_owed("unexpected outward work before joined read admission");
            step();
        end
        row_read_cmd_ready = 1;
        #1;
        check(row_read_cmd_valid && export_cmd_ready, "missing true joined read admission");
        step();
        export_cmd_valid = 0;
        row_read_cmd_ready = 0;
        #1;
        check(row_requests == 1 && commands == 1 && busy && !row_read_cmd_valid && !protocol_fault,
              "the registered original row and command did not take exactly once");
    endtask

    task automatic pay_row(input logic hold_original);
        row_read_rsp_valid = 1;
        if (hold_original) repeat (2) begin
            #1;
            check(!row_read_rsp_ready && row_returns == 0, "unaccepted original row response was credited");
            nothing_owed("outward work before original row response payment");
            step();
        end
        read_terminal_allow = 1;
        #1;
        check(row_read_rsp_ready, "exact original row not accepted");
        step();
        row_read_rsp_valid = 0;
        #1;
        check(row_returns == 1, "original row response pay count");
    endtask

    task automatic check_write(input logic [24:0] beat);
        check(client_req_valid && client_req_op == 2'd1 && client_req_tag == TAG
              && client_req_beat == beat && client_req_data == ROW && client_req_strobe == '1,
              "incorrect full-beat WRITE or cached substitute");
    endtask

    task automatic pay_write_request(input logic [24:0] beat);
        repeat (2) begin
            check_write(beat);
            check(!export_rsp_valid && (export_rsp_verified_bytes == 7'd0) && write_requests == 0,
                  "WRITE offer counted before its own handshake");
            step();
        end
        client_req_ready = 1;
        step();
        client_req_ready = 0;
        #1;
        check(write_requests == 1 && !client_req_valid, "missing unique WRITE admission");
        nothing_owed("WRITE admission alone fabricated result");
    endtask

    task automatic check_report(input logic [63:0] address, input logic [2:0] status,
                                input logic [6:0] verified_bytes);
        check(export_rsp_valid && export_rsp_epoch == EPOCH && export_rsp_desc_id == DESC
              && export_rsp_tag == TAG && export_rsp_dst == address && export_rsp_status == status
              && export_rsp_verified_bytes == verified_bytes && busy, "wrong held outward result");
    endtask

    task automatic check_read_audit(input logic [1:0] raw_status, input tmem_status_e ld_status,
                                    input logic ue);
        check(export_rsp_read_paid && export_rsp_read_status == raw_status && export_rsp_ld_paid
              && export_rsp_ld_status == ld_status && export_rsp_ld_lane_mask == 8'hff
              && !export_rsp_ld_ecc_ce && export_rsp_ld_ecc_ue == ue, "wrong original row audit");
    endtask

    task automatic end_report(input int unsigned expected_row_count, expected_write_count);
        check(reports == 0, "held report counted as paid");
        export_rsp_ready = 1;
        step();
        export_cmd_valid = 1; // same numerical identity still cannot reenter
        step();
        check(!export_cmd_ready && commands == 1 && row_requests == expected_row_count && row_returns == expected_row_count
              && write_requests == expected_write_count && write_returns == expected_write_count
              && reports == 1 && !busy && !export_rsp_valid && (export_rsp_verified_bytes == 7'd0)
              && !client_req_valid && !row_read_cmd_valid, "wrong paid totals or repeated work");
    endtask

    task automatic terminal_case(
        input string name, input logic [63:0] address, input logic [24:0] beat,
        input logic error_value, corrected_value, late_owned, late_report
    );
        init_case(name);
        start_good(address, late_report);
        pay_row(late_report);
        if (late_owned) begin
            // It was visibly stalled on the earlier sampled edge; losing
            // current authority does not cancel this already exposed WRITE.
            check_write(beat);
            step();
            dest_grant_live = 0;
            transport_protocol_fault = 1;
            #1;
            check(protocol_fault && parked, "lost authority not diagnosed");
        end
        pay_write_request(beat);
        client_rsp_status = error_value ? 3'd5 : 3'd0;
        client_rsp_error = error_value;
        client_rsp_corrected = corrected_value;
        client_rsp_valid = 1;
        repeat (2) begin
            #1;
            check(!client_rsp_ready && write_returns == 0, "window return counted while held");
            nothing_owed("unaccepted WINDOW client return fabricated bytes");
            step();
        end
        write_terminal_allow = 1;
        #1;
        check(client_rsp_ready, "matching original window terminal not drainable");
        step();
        client_rsp_valid = 0;
        #1;
        if (late_report) begin
            check_report(address, 3'd0, 7'd64);
            step();
            transport_protocol_fault = 1;
            #1;
            check(protocol_fault && parked, "late held-result fault not reported");
        end
        repeat (2) begin
            check_report(address, (corrected_value || late_owned) ? 3'd5 : (error_value ? 3'd4 : 3'd0),
                         (corrected_value || late_owned || error_value) ? 7'd0 : 7'd64);
            check_read_audit(2'd0, TMEM_STATUS_OK, 1'b0);
            check(export_rsp_write_paid && export_rsp_write_status == client_rsp_status
                  && export_rsp_write_error == error_value && export_rsp_write_corrected == corrected_value,
                  "wrong exact original WINDOW status/flags");
            check(protocol_fault == (corrected_value || late_owned || late_report),
                  "typed media error conflated with protocol fault or vice versa");
            step();
        end
        end_report(1, 1);
    endtask

    task automatic bad_destination(
        input string name, input logic [63:0] grant_lo, grant_hi, offered_dst
    );
        init_case(name);
        // Deliberately inject bad trusted pins where applicable, to test
        // the owner's independent widen-before-project check.
        authorise(grant_lo, grant_hi, offered_dst, 1'b0);
        check(export_cmd_ready && !row_read_cmd_valid, "canonical BAD_DEST was not local only");
        step();
        export_cmd_valid = 0;
        #1;
        check_report(offered_dst, 3'd1, 7'd0);
        check(!export_rsp_read_paid && !export_rsp_ld_paid && !export_rsp_write_paid && !protocol_fault,
              "bad destination fabricated a lower receipt or protocol");
        end_report(0, 0);
    endtask

    task automatic row_failure(input string name, input logic [1:0] raw_kind,
                               input logic [2:0] expected, input logic bad_body);
        init_case(name);
        start_good(DEST, 1'b0);
        row_read_rsp_status = raw_kind;
        row_read_rsp_data = bad_body ? ROW : '0;
        row_read_rsp_ld_status = raw_kind == 2'd1 ? TMEM_STATUS_ECC_UE : TMEM_STATUS_OK;
        row_read_rsp_ld_ecc_ue = raw_kind == 2'd1;
        pay_row(1'b1);
        check_report(DEST, expected, 7'd0);
        check_read_audit(raw_kind, row_read_rsp_ld_status, row_read_rsp_ld_ecc_ue);
        check(!export_rsp_write_paid && !client_req_valid && protocol_fault == bad_body,
              "upstream row failure minted a WRITE or wrong protocol classification");
        end_report(1, 0);
    endtask

    task automatic foreign_export_epoch;
        init_case("foreign_export_epoch");
        export_cmd_epoch = EPOCH ^ 32'h8000_0000;
        authorise(DEST, DEST + 64'd64, DEST, 1'b0);
        row_read_cmd_ready = 1;
        repeat (3) begin
            #1;
            check(!export_cmd_ready && !row_read_cmd_valid && !busy && !protocol_fault && commands == 0,
                  "foreign epoch consumed or faulted an unowned request");
            nothing_owed("foreign export epoch manufactured row or window work");
            step();
        end
    endtask

    task automatic rejected_row_head;
        init_case("foreign_row_header");
        start_good(DEST, 1'b0);
        read_terminal_allow = 1;
        row_read_rsp_valid = 1;
        row_read_rsp_epoch = EPOCH ^ 32'h8000_0000;
        #1;
        check(!row_read_rsp_ready && protocol_fault && parked && busy, "foreign epoch paid original row");
        step();
        row_read_rsp_epoch = EPOCH;
        repeat (3) begin
            #1;
            check(!row_read_rsp_ready && row_returns == 0 && row_requests == 1 && busy,
                  "already refused held row requalified after changing identity");
            nothing_owed("foreign row manufactured a report or WRITE");
            step();
        end
    endtask

    task automatic early_window_head;
        init_case("early_window_header");
        start_good(DEST, 1'b0);
        pay_row(1'b0);
        check_write(25'd13);
        step();
        // Exact op/tag but no registered WRITE admission yet. The existing
        // sampled held request still pays; this impossible reply cannot.
        client_rsp_valid = 1;
        write_terminal_allow = 1;
        client_req_ready = 1;
        #1;
        check_write(25'd13);
        check(!client_rsp_ready && protocol_fault, "early exact head paid or revoked original offer");
        step();
        client_req_ready = 0;
        repeat (3) begin
            #1;
            check(write_requests == 1 && write_returns == 0 && !client_rsp_ready && busy,
                  "the same early head was laundered by later request admission");
            nothing_owed("early client head manufactured a report");
            step();
        end
    endtask

    task automatic foreign_window_head;
        init_case("foreign_window_header");
        start_good(DEST, 1'b0);
        pay_row(1'b0);
        pay_write_request(25'd13);
        client_rsp_op = 2'd0;
        client_rsp_tag = TAG ^ 8'h80;
        write_terminal_allow = 1;
        client_rsp_valid = 1;
        #1;
        check(!client_rsp_ready && protocol_fault && parked, "foreign window paid original write");
        step();
        client_rsp_op = 2'd1;
        client_rsp_tag = TAG;
        repeat (2) begin
            #1;
            check(!client_rsp_ready && write_returns == 0 && busy, "refused window head requalified");
            nothing_owed("foreign window head minted bytes");
            step();
        end
    endtask

    initial begin
        terminal_case("clean_late_public_fault", DEST, 25'd13, 1'b0, 1'b0, 1'b0, 1'b1);
        terminal_case("left_abutting", 64'h200, 25'd8, 1'b0, 1'b0, 1'b0, 1'b0);
        terminal_case("last_physical_beat", 64'h7fff_ffc0, 25'h1ff_ffff, 1'b0, 1'b0, 1'b0, 1'b0);
        terminal_case("matched_media", DEST, 25'd13, 1'b1, 1'b0, 1'b0, 1'b0);
        terminal_case("unsupported_corrected_write", DEST, 25'd13, 1'b0, 1'b1, 1'b0, 1'b0);
        terminal_case("late_revoked_scope_after_offer", DEST, 25'd13, 1'b0, 1'b0, 1'b1, 1'b0);
        bad_destination("overlapping_grant", 64'h2c0, 64'h300, 64'h2c0);
        bad_destination("untrusted_high_beat_alias", 64'h8000_0340, 64'h8000_0380, 64'h8000_0340);
        bad_destination("full_uint64_end_wrap", 64'hffff_ffff_ffff_ffc0, 64'd0, 64'hffff_ffff_ffff_ffc0);
        bad_destination("wrong_offered_address", DEST, 64'h380, 64'h380);
        row_failure("clean_row_mismatch", 2'd2, 3'd3, 1'b0);
        row_failure("typed_lower_ue", 2'd1, 3'd2, 1'b0);
        row_failure("nonzero_mismatch_payload", 2'd2, 3'd5, 1'b1);
        foreign_export_epoch();
        rejected_row_head();
        early_window_head();
        foreign_window_head();
        $display("PASS p161_kpair_result_egress_owner checks=%0d scenarios=%0d", checks, scenarios);
        $finish;
    end
endmodule
