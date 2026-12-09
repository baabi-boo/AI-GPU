// SPDX-License-Identifier: Apache-2.0

// Standalone digital pin oracle. The old authority/P161 events, cfg and
// window client stand in for other components; this is not a media model.
module tb_p162_kpair_result_verify_owner;
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;

    localparam logic [31:0] EPOCH = 32'hc16a_942e;
    localparam logic [TCU_V2_DESC_ID_W-1:0] DESC = TCU_V2_DESC_ID_W'(8'h4b);
    localparam logic [7:0] PUBLIC_TAG = 8'h9b, RAW_C2_TAG = 8'h06, VERIFY_TAG = 8'h52, CFG = 8'h9e;
    localparam logic [63:0] DST = 64'h300, END_BEAT = 64'h0000_0000_7fff_ffc0;
    localparam logic [511:0] ORIGINAL = {
        64'h49b24100_fc006725, 64'h11223344_0000eedd, 64'h88776655_cd010203, 64'h0edca913_023384e7,
        64'hb0b1b2b3_01004007, 64'h7fffffff_80000000, 64'h81526374_0000fffe, 64'hfedcba98_01020304
    };

    logic clk, reset, independent_fault;
    logic dest_grant_live;
    logic [31:0] dest_grant_epoch;
    logic [63:0] dest_grant_base, dest_grant_end;
    logic p161_cmd_fire;
    logic [31:0] p161_cmd_epoch;
    logic [TCU_V2_DESC_ID_W-1:0] p161_cmd_desc_id;
    logic [7:0] p161_cmd_tag;
    logic [63:0] p161_cmd_dst;

    logic p161_guard_req_fire, p161_guard_rsp_fire;
    logic [1:0] p161_guard_req_op, p161_guard_rsp_op;
    logic [24:0] p161_guard_req_beat;
    logic [7:0] p161_guard_req_tag, p161_guard_rsp_tag;
    logic [511:0] p161_guard_req_data, p161_guard_rsp_data;
    logic [63:0] p161_guard_req_strobe;
    logic p161_guard_rsp_corrected, p161_guard_rsp_error;

    logic p161_result_fire;
    logic [31:0] p161_result_epoch;
    logic [TCU_V2_DESC_ID_W-1:0] p161_result_desc_id;
    logic [7:0] p161_result_tag;
    logic [63:0] p161_result_dst;
    logic [2:0] p161_result_status, p161_result_write_status;
    logic [6:0] p161_result_verified_bytes;
    logic p161_result_read_paid, p161_result_ld_paid, p161_result_write_paid;
    logic [1:0] p161_result_read_status;
    tmem_status_e p161_result_ld_status;
    logic [7:0] p161_result_ld_lane_mask;
    logic p161_result_ld_ecc_ce, p161_result_ld_ecc_ue, p161_result_write_error, p161_result_write_corrected;

    logic verify_cmd_valid;
    wire verify_cmd_ready;
    logic [31:0] verify_cmd_epoch;
    logic [TCU_V2_DESC_ID_W-1:0] verify_cmd_desc_id;
    logic [7:0] verify_cmd_export_tag, verify_cmd_tag;
    logic [63:0] verify_cmd_dst;
    logic cfg_ready, cfg_terminal_allow, cfg_rsp_valid;
    logic [7:0] cfg_rsp_tag;
    logic [1:0] cfg_rsp_status;
    wire cfg_valid, cfg_enable, cfg_allow_read, cfg_allow_write, cfg_rsp_ready;
    wire [31:0] cfg_window_base, cfg_window_end;
    wire [7:0] cfg_tag;

    logic client_req_ready, read_terminal_allow, client_rsp_valid;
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

    logic verify_rsp_ready;
    wire verify_rsp_valid, busy, parked, protocol_fault;
    wire [31:0] verify_rsp_epoch;
    wire [TCU_V2_DESC_ID_W-1:0] verify_rsp_desc_id;
    wire [7:0] verify_rsp_export_tag, verify_rsp_verify_tag;
    wire [63:0] verify_rsp_dst;
    wire [2:0] verify_rsp_status, verify_rsp_read_status;
    wire [6:0] verify_rsp_verified_bytes;
    wire verify_rsp_cfg_paid, verify_rsp_read_paid, verify_rsp_read_error, verify_rsp_read_corrected;
    wire [1:0] verify_rsp_cfg_status;

    VX_dxa_v2_guarded_kpair_result_verify_owner u_dut (.*);
    int unsigned checks = 0, scenarios = 0, cycle = 0;
    int unsigned old_cmds, old_writes, old_replies, old_reports;
    int unsigned commands, configurations, config_replies, reads, read_replies, reports;
    string case_name;

    task automatic check(input logic ok, input string why);
        checks++;
        if (ok !== 1'b1) $fatal(1, "%s c%0d: %s", case_name, cycle, why);
    endtask

    task automatic step;
        #1;
        if (!reset) begin
            if (p161_cmd_fire) old_cmds++;
            if (p161_guard_req_fire) old_writes++;
            if (p161_guard_rsp_fire) old_replies++;
            if (p161_result_fire) old_reports++;
            if (verify_cmd_valid && verify_cmd_ready) commands++;
            if (cfg_valid && cfg_ready) configurations++;
            if (cfg_rsp_valid && cfg_rsp_ready) config_replies++;
            if (client_req_valid && client_req_ready) reads++;
            if (client_rsp_valid && client_rsp_ready) read_replies++;
            if (verify_rsp_valid && verify_rsp_ready) reports++;
        end
        clk = 1;
        #1;
        clk = 0;
        cycle++;
        #1;
    endtask

    task automatic init_case(input string name, input logic [63:0] address);
        case_name = name;
        scenarios++;
        cycle = 0;
        {old_cmds, old_writes, old_replies, old_reports} = '0;
        {commands, configurations, config_replies, reads, read_replies, reports} = '0;
        reset = 1;
        clk = 0;
        independent_fault = 0;
        dest_grant_live = 0;
        dest_grant_epoch = EPOCH;
        dest_grant_base = address;
        dest_grant_end = address + 64'd64;
        p161_cmd_fire = 0;
        p161_cmd_epoch = EPOCH;
        p161_cmd_desc_id = DESC;
        p161_cmd_tag = PUBLIC_TAG;
        p161_cmd_dst = address;

        p161_guard_req_fire = 0;
        p161_guard_req_op = 2'd1;
        p161_guard_req_beat = address[30:6];
        p161_guard_req_tag = RAW_C2_TAG;
        p161_guard_req_data = ORIGINAL;
        p161_guard_req_strobe = '1;
        p161_guard_rsp_fire = 0;
        p161_guard_rsp_op = 2'd1;
        p161_guard_rsp_tag = RAW_C2_TAG;
        p161_guard_rsp_data = '0;
        p161_guard_rsp_error = 0;
        p161_guard_rsp_corrected = 0;

        p161_result_fire = 0;
        p161_result_epoch = EPOCH;
        p161_result_desc_id = DESC;
        p161_result_tag = PUBLIC_TAG;
        p161_result_dst = address;
        p161_result_status = 0;
        p161_result_verified_bytes = 7'd64;
        p161_result_read_paid = 1;
        p161_result_read_status = 0;
        p161_result_ld_paid = 1;
        p161_result_ld_status = TMEM_STATUS_OK;
        p161_result_ld_lane_mask = 8'hff;
        p161_result_ld_ecc_ce = 0;
        p161_result_ld_ecc_ue = 0;
        p161_result_write_paid = 1;
        p161_result_write_status = 0;
        p161_result_write_error = 0;
        p161_result_write_corrected = 0;

        verify_cmd_valid = 0;
        verify_cmd_epoch = EPOCH;
        verify_cmd_desc_id = DESC;
        verify_cmd_export_tag = PUBLIC_TAG;
        verify_cmd_tag = VERIFY_TAG;
        verify_cmd_dst = address;
        cfg_ready = 0;
        cfg_terminal_allow = 0;
        cfg_rsp_valid = 0;
        cfg_rsp_tag = CFG;
        cfg_rsp_status = 0;
        client_req_ready = 0;
        read_terminal_allow = 0;
        client_rsp_valid = 0;
        client_rsp_op = 2'd0;
        client_rsp_tag = VERIFY_TAG;
        client_rsp_data = ORIGINAL;
        client_rsp_corrected = 0;
        client_rsp_error = 0;
        client_rsp_status = 0;
        verify_rsp_ready = 0;
        repeat (2) step();
        reset = 0;
        #1;
    endtask

    task automatic quiet(input string why);
        check(!verify_cmd_ready && !cfg_valid && !client_req_valid && !verify_rsp_valid
              && verify_rsp_verified_bytes == 7'd0 && commands == 0 && configurations == 0
              && reads == 0 && reports == 0, why);
    endtask

    task automatic no_terminal(input string why);
        check(!verify_rsp_valid && verify_rsp_verified_bytes == 7'd0 && !verify_rsp_cfg_paid
              && !verify_rsp_read_paid && reports == 0, why);
    endtask

    task automatic pulse_old(input int unsigned stage_no);
        p161_cmd_fire = stage_no == 0;
        p161_guard_req_fire = stage_no == 1;
        p161_guard_rsp_fire = stage_no == 2;
        p161_result_fire = stage_no == 3;
        step();
        {p161_cmd_fire, p161_guard_req_fire, p161_guard_rsp_fire, p161_result_fire} = '0;
        #1;
    endtask

    task automatic prepare_old;
        // The new caller may keep an early, exact verify command offered
        // before the old chain pays. This creates no ownership.
        verify_cmd_valid = 1;
        #1;
        quiet("no accepted old command or authorization");
        dest_grant_live = 1;
        pulse_old(0);
        quiet("old command alone unlocked verification");
        pulse_old(1);
        quiet("old raw WRITE alone unlocked verification");
        // Later unaccepted request payload is different. It is not the
        // immutable expectation of the earlier accepted raw c2 WRITE.
        p161_guard_req_data = ~ORIGINAL;
        pulse_old(2);
        repeat (2) begin
            quiet("old raw guard terminal / unaccepted public fields unlocked verification");
            step();
        end
    endtask

    task automatic start_verify;
        prepare_old();
        p161_result_fire = 1;
        #1;
        quiet("same edge old report prematurely accepted new authorized command");
        step();
        p161_result_fire = 0;
        #1;
        check(old_cmds == 1 && old_writes == 1 && old_replies == 1 && old_reports == 1
              && verify_cmd_ready && !cfg_valid && !client_req_valid && !protocol_fault,
              "true original paid ordered chain did not arm exactly one new command");
        step();
        verify_cmd_valid = 0;
        #1;
        check(commands == 1 && busy && !verify_cmd_ready, "new verify command not uniquely accepted");
    endtask

    task automatic check_config(input logic [31:0] lo, hi);
        check(cfg_valid && cfg_enable && cfg_allow_read && !cfg_allow_write
              && cfg_window_base == lo && cfg_window_end == hi && cfg_tag == CFG
              && !client_req_valid, "c3 config isn't the exact one-beat READ-only authority");
    endtask

    task automatic accept_config(input logic [31:0] lo, hi);
        repeat (2) begin
            check_config(lo, hi);
            check(configurations == 0 && !cfg_rsp_ready, "held c3 config counted or prematurely owed");
            no_terminal("unaccepted cfg exposed result");
            step();
        end
        cfg_ready = 1;
        step();
        cfg_ready = 0;
        #1;
        check(configurations == 1 && !cfg_valid && !client_req_valid, "cfg offer repeated or READ before cfg pay");
    endtask

    task automatic pay_config(input logic [1:0] status);
        cfg_rsp_status = status;
        cfg_rsp_valid = 1;
        repeat (2) begin
            #1;
            check(!cfg_rsp_ready && !client_req_valid && config_replies == 0, "held cfg response enabled READ");
            no_terminal("prospective cfg response was counted as paid");
            step();
        end
        cfg_terminal_allow = 1;
        #1;
        check(cfg_rsp_ready && !client_req_valid, "matching cfg not accepted or READ offered same edge");
        step();
        cfg_rsp_valid = 0;
        #1;
        check(config_replies == 1, "paired cfg receipt counted incorrectly");
    endtask

    task automatic check_read(input logic [24:0] beat);
        check(client_req_valid && client_req_op == 2'd0 && client_req_beat == beat
              && client_req_tag == VERIFY_TAG && client_req_data == '0 && client_req_strobe == '0
              && !cfg_valid, "new original READ changed or leaked data/strobe");
    endtask

    task automatic accept_read(input logic [24:0] beat);
        repeat (2) begin
            check_read(beat);
            check(reads == 0 && !client_rsp_ready, "held READ incorrectly booked or terminal allowed");
            no_terminal("held READ generated outward evidence early");
            step();
        end
        client_req_ready = 1;
        step();
        client_req_ready = 0;
        #1;
        check(reads == 1 && !client_req_valid && busy, "read admission not singular");
    endtask

    task automatic check_report(
        input logic [63:0] address, input logic [2:0] status, input logic [6:0] bytes_checked,
        input logic [1:0] raw_cfg, input logic read_paid
    );
        check(verify_rsp_valid && verify_rsp_epoch == EPOCH && verify_rsp_desc_id == DESC
              && verify_rsp_export_tag == PUBLIC_TAG && verify_rsp_verify_tag == VERIFY_TAG
              && verify_rsp_dst == address && verify_rsp_status == status && verify_rsp_verified_bytes == bytes_checked,
              "incorrect outward identity/class/byte count");
        check(verify_rsp_cfg_paid && verify_rsp_cfg_status == raw_cfg && verify_rsp_read_paid == read_paid
              && verify_rsp_read_status == (read_paid ? client_rsp_status : 3'd0)
              && verify_rsp_read_error == (read_paid && client_rsp_error)
              && verify_rsp_read_corrected == (read_paid && client_rsp_corrected),
              "incorrect exact accepted cfg/native audit");
    endtask

    task automatic finish_report(input int unsigned expected_reads);
        check(reports == 0 && busy, "held output already counted or ownership gone");
        verify_rsp_ready = 1;
        step();
        verify_cmd_valid = 1;
        step();
        check(reports == 1 && commands == 1 && configurations == 1 && config_replies == 1
              && reads == expected_reads && read_replies == expected_reads && !verify_cmd_ready
              && !busy && !cfg_valid && !client_req_valid && !verify_rsp_valid && verify_rsp_verified_bytes == 7'd0,
              "owed transaction was duplicated or completed early");
    endtask

    // Type map: 0 match, 1 clean mismatch, 2 media, 3 corrected, 5 protocol.
    task automatic read_case(input string name, input logic [63:0] address, input logic [2:0] kind,
                             input logic late_result_fault, input int unsigned unpaid_cycles);
        logic [31:0] cfg_end32;
        cfg_end32 = address[31:0] + 32'd64;
        init_case(name, address);
        start_verify();
        accept_config(address[31:0], cfg_end32);
        pay_config(2'd0);
        if (kind == 3'd5) begin
            check_read(address[30:6]);
            step();
            independent_fault = 1;
            #1;
            check(protocol_fault && parked, "late fault while sampled READ held not recorded");
        end
        accept_read(address[30:6]);
        repeat (unpaid_cycles) begin
            check(!cfg_valid && !client_req_valid && busy && read_replies == 0, "owed cold READ changed while waiting");
            no_terminal("no actual lower receipt, so no timeout completion or bytes");
            step();
        end
        client_rsp_valid = 1;
        client_rsp_status = kind == 3'd2 ? 3'd5 : 3'd0;
        client_rsp_error = kind == 3'd2;
        client_rsp_corrected = kind == 3'd3;
        client_rsp_data = kind == 3'd2 ? '0 : (kind == 3'd1 ? (ORIGINAL ^ (512'd1 << 511)) : ORIGINAL);
        repeat (2) begin
            #1;
            check(!client_rsp_ready && read_replies == 0, "held actual native window response counted early");
            no_terminal("comparison was credited before paid cold READ");
            step();
        end
        read_terminal_allow = 1;
        #1;
        check(client_rsp_ready, "owned matching READ not drainable");
        step();
        client_rsp_valid = 0;
        #1;
        check_report(address, kind, kind == 3'd0 ? 7'd64 : 7'd0, 2'd0, 1'b1);
        if (late_result_fault) begin
            // The immutable historical MATCH remains bytes64; a later hard
            // fault still parks admission and cannot rewrite that old report.
            step();
            independent_fault = 1;
            #1;
        end
        repeat (3) begin
            check_report(address, kind, kind == 3'd0 ? 7'd64 : 7'd0, 2'd0, 1'b1);
            check(protocol_fault == ((kind == 3'd5) || late_result_fault), "typed outcome conflated with protocol");
            step();
        end
        finish_report(1);
    endtask

    task automatic cfg_reject_case;
        init_case("actual_typed_cfg_rejection", DST);
        start_verify();
        accept_config(32'h300, 32'h340);
        client_req_ready = 1;
        pay_config(2'd2);
        check_report(DST, 3'd4, 7'd0, 2'd2, 1'b0);
        check(!protocol_fault && !client_req_valid, "typed cfg rejection leaked READ or conflated protocol");
        finish_report(0);
    endtask

    task automatic legitimate_old_failure(input logic had_write);
        init_case(had_write ? "old_matched_write_media" : "old_upstream_read_mismatch", DST);
        dest_grant_live = 1;
        verify_cmd_valid = 1;
        pulse_old(0);
        if (had_write) begin
            pulse_old(1);
            p161_guard_rsp_error = 1;
            pulse_old(2);
        end
        p161_result_status = had_write ? 3'd4 : 3'd3;
        p161_result_verified_bytes = 7'd0;
        p161_result_read_status = had_write ? 2'd0 : 2'd2;
        p161_result_write_paid = had_write;
        p161_result_write_status = had_write ? 3'd5 : 3'd0;
        p161_result_write_error = had_write;
        pulse_old(3);
        repeat (3) begin
            quiet("matching old negative response booked a new verify");
            check(parked && !protocol_fault && !busy, "old typed failure not an ordinary no-READ terminal");
            step();
        end
    endtask

    task automatic reject_old(input int unsigned kind);
        init_case($sformatf("old_provenance_violation_%0d", kind), DST);
        dest_grant_live = 1;
        verify_cmd_valid = 1;
        pulse_old(0);
        case (kind)
            0: begin
                // Correct-looking terminal before an actual c2 WRITE.
                pulse_old(2);
            end
            1: begin
                // A public tag is never the raw retagged guard token.
                pulse_old(1);
                p161_guard_rsp_tag = PUBLIC_TAG;
                pulse_old(2);
            end
            2: begin
                pulse_old(1);
                pulse_old(3);
            end
            3: begin
                pulse_old(1);
                pulse_old(2);
                dest_grant_end = 64'h380;
                pulse_old(3);
            end
            4: begin
                // No same-cycle request/result admission, even if all
                // fields of both apparent guard records happen to match.
                p161_guard_req_fire = 1;
                p161_guard_rsp_fire = 1;
                step();
                p161_guard_req_fire = 0;
                p161_guard_rsp_fire = 0;
                #1;
            end
            5: begin
                pulse_old(1);
                pulse_old(2);
                dest_grant_live = 0;
                pulse_old(3);
            end
            6: begin
                pulse_old(1);
                pulse_old(2);
                p161_result_ld_paid = 0;
                pulse_old(3);
            end
            default: $fatal(1, "unknown old-observer scenario");
        endcase
        check(protocol_fault && parked, "old provenance violation was not diagnosed");
        repeat (3) begin
            quiet("old provenance violation opened the c3 window");
            step();
        end
    endtask

    task automatic foreign_verify_identity;
        init_case("foreign_full_width_verify_dst", DST);
        verify_cmd_dst = DST ^ 64'h8000_0000_0000_0000;
        prepare_old();
        pulse_old(3);
        cfg_ready = 1;
        client_req_ready = 1;
        repeat (3) begin
            quiet("wrong full verify dst consumed prior successful P161 transaction");
            check(!protocol_fault && !busy && old_reports == 1, "foreign offer was confused with old transport");
            step();
        end
    endtask

    task automatic reject_alias;
        init_case("unrepresentable_high_grant", 64'h0000_0000_8000_0300);
        dest_grant_live = 1;
        verify_cmd_valid = 1;
        pulse_old(0);
        check(protocol_fault && parked && old_cmds == 1, "independent geometry let low-bit alias through");
        quiet("high alias opened c3");
    endtask

    task automatic early_client(input logic read_channel);
        init_case(read_channel ? "early_c3_read_reply" : "early_c3_cfg_reply", DST);
        start_verify();
        if (read_channel) begin
            accept_config(32'h300, 32'h340);
            pay_config(2'd0);
            check_read(25'd12);
            step(); // the true request was sampled and held before the fault
            client_req_ready = 1;
            client_rsp_valid = 1;
            read_terminal_allow = 1;
            #1;
            check_read(25'd12);
            check(!client_rsp_ready && protocol_fault, "early READ reply paid on original issue edge");
            step();
            client_req_ready = 0;
        end else begin
            check_config(32'h300, 32'h340);
            step();
            cfg_ready = 1;
            cfg_rsp_valid = 1;
            cfg_terminal_allow = 1;
            #1;
            check_config(32'h300, 32'h340);
            check(!cfg_rsp_ready && protocol_fault, "early cfg reply paid on original issue edge");
            step();
            cfg_ready = 0;
        end
        repeat (8) begin
            #1;
            check(configurations == 1 && config_replies == int'(read_channel) && reads == int'(read_channel)
                  && read_replies == 0 && !cfg_rsp_ready && !client_rsp_ready && busy,
                  "already refused same held return requalified or debt vanished");
            no_terminal("refused head minted terminal or timeout bytes");
            step();
        end
    endtask

    initial begin
        read_case("cold_match_held_late_fault", DST, 3'd0, 1'b1, 16);
        read_case("last_representable_beat", END_BEAT, 3'd0, 1'b0, 0);
        read_case("clean_data_mismatch", DST, 3'd1, 1'b0, 0);
        read_case("matched_read_media", DST, 3'd2, 1'b0, 0);
        read_case("matching_but_corrected_read", DST, 3'd3, 1'b0, 0);
        read_case("late_fault_after_held_read_offer", DST, 3'd5, 1'b0, 0);
        cfg_reject_case();
        legitimate_old_failure(1'b1);
        legitimate_old_failure(1'b0);
        for (int unsigned n = 0; n < 7; n++) reject_old(n);
        foreign_verify_identity();
        reject_alias();
        early_client(1'b0);
        early_client(1'b1);
        $display("PASS p162_kpair_result_verify_owner checks=%0d scenarios=%0d", checks, scenarios);
        $finish;
    end
endmodule
