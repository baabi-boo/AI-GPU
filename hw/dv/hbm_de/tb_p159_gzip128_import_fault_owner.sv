// SPDX-License-Identifier: Apache-2.0

// Isolated digital boundary oracle: the fixture supplies codec/stock-shaped
// pins. It does not instantiate gzip, a TMEM bank, or a tensor array.
module tb_p159_gzip128_import_fault_owner #(
    parameter bit REQUIRE_WRITE_ORIGIN = 1'b0
);
    import VX_tmem_pkg::*;

    logic clk, reset, allocation_live, begin_fire, de_protocol_fault;
    logic de_terminal_allow, de_rsp_valid, de_rsp_source_valid;
    logic de_rsp_source_prefix_corrected, de_rsp_gzip_valid;
    logic st_req_ready, st_terminal_allow, st_ack_valid, result_ready;
    logic [31:0] begin_epoch, begin_source_bytes, de_rsp_source_bytes;
    logic [TMEM_TAG_W-1:0] begin_tag, de_rsp_tag, st_ack_tag;
    logic [1:0] de_rsp_status, de_rsp_source_status;
    logic [2:0] de_rsp_gzip_status, de_rsp_raw_error;
    logic [7:0] de_rsp_staged_bytes;
    logic [1023:0] de_rsp_record;
    logic [4:0] st_ack_warp_id;
    tmem_status_e st_ack_status;
    logic [TMEM_NUM_BANKS-1:0] full_write_commit_valid;
    logic [7:0][TMEM_BANK_ADDR_W-1:0] full_write_commit_addr;
    logic [7:0][63:0] full_write_commit_data;
    logic [TMEM_NUM_BANKS-1:0] full_write_origin_valid, full_write_origin_conflict;
    logic [7:0][TMEM_TAG_W+4:0] full_write_origin_token;

    wire begin_ready, de_rsp_ready, st_req_valid, st_ack_ready;
    wire st_req_col_major, st_req_cell32_mode, st_req_last;
    wire result_valid, result_de_paid, result_source_prefix_corrected;
    wire published, busy, parked, protocol_fault;
    wire [TMEM_TAG_W-1:0] st_req_tag, result_tag;
    wire [TMEM_REGION_ID_W-1:0] st_req_region_id;
    wire [4:0] st_req_warp_id;
    wire [TMEM_ROW_W-1:0] st_req_row_base;
    wire [TMEM_COL_W-1:0] st_req_col_base;
    wire [7:0] st_req_num_rows;
    wire [9:0] st_req_num_cols;
    wire [7:0][63:0] st_req_data;
    wire [7:0][7:0] st_req_be;
    wire [31:0] result_epoch, published_epoch;
    wire [1:0] result_status, result_de_status, result_tmem_paid, result_row_qualified;
    wire [2:0] result_gzip_status, result_raw_error;
    wire tmem_status_e [1:0] result_tmem_status;
    wire [1:0][7:0] result_write_mask;

    localparam logic [31:0] EPOCH = 32'h91fe_e162, SOURCE_BYTES = 32'd151;
    localparam logic [TMEM_TAG_W-1:0] TAG = 8'h39, UPPER_TAG = 8'hb9;
    localparam logic [4:0] WARP = 5'd2;
    localparam logic [TMEM_BANK_ADDR_W-1:0] LOWER_WORD = 10'd24, UPPER_WORD = 10'd48;

    int unsigned checks, scenarios;
    int unsigned launches, de_pays, store_takes, ack_pays, result_pays;
    string scenario_name;

    wire terminal_take=1'b0;
    wire [31:0] terminal_epoch=32'b0;
    wire terminal_ready;
    wire unused_terminal_ready=&{1'b0,terminal_ready};
    wire unused_codec_paid, unused_decoder_paid;
    wire [2:0] unused_codec_status, unused_decoder_status;
    wire [1:0] unused_record_codec;
    VX_de_gzip128_tmem_import_owner #(.REQUIRE_WRITE_ORIGIN(REQUIRE_WRITE_ORIGIN)) dut (
        .begin_expected_crc32('0), .verified_raw_epoch('0),
        .verified_raw_codec_paid(1'b0), .verified_raw_codec_status('0),
        .verified_raw_decoder_paid(1'b0), .verified_raw_decoder_status('0), .verified_raw_crc32('0),
        .result_verified_raw_codec_paid(unused_codec_paid), .result_verified_raw_codec_status(unused_codec_status),
        .result_verified_raw_decoder_paid(unused_decoder_paid), .result_verified_raw_decoder_status(unused_decoder_status),
        .begin_record_codec('0), .de_rsp_record_codec('0), .de_rsp_local_rejected(1'b0),
        .result_record_codec(unused_record_codec), .*
    );

    // Count only sampled handshakes, independently of any DUT phase.
    always_ff @(posedge clk) begin
        if (reset) begin
            launches <= 0;
            de_pays <= 0;
            store_takes <= 0;
            ack_pays <= 0;
            result_pays <= 0;
        end else begin
            if (begin_fire && begin_ready) launches <= launches + 1;
            if (de_rsp_valid && de_rsp_ready) de_pays <= de_pays + 1;
            if (st_req_valid && st_req_ready) store_takes <= store_takes + 1;
            if (st_ack_valid && st_ack_ready) ack_pays <= ack_pays + 1;
            if (result_valid && result_ready) result_pays <= result_pays + 1;
        end
    end

    function automatic logic [7:0][63:0] row_pattern(input bit upper);
        logic [7:0][63:0] data;
        for (int b = 0; b < 8; ++b)
            for (int i = 0; i < 8; ++i)
                data[b][8*i +: 8] = (upper ? 8'hb7 : 8'h12) ^ 8'(8*b + i);
        return data;
    endfunction

    task automatic ck(input logic ok, input string reason);
        ++checks;
        if (ok !== 1'b1)
            $fatal(1, "P159 %s check %0d: %s", scenario_name, checks, reason);
    endtask

    task automatic tick;
        #1; clk = 1;
        #1; clk = 0;
        #1;
    endtask

    task automatic reset_all(input string name);
        scenario_name = name;
        ++scenarios;
        reset = 1;
        allocation_live = 0;
        begin_fire = 0;
        begin_epoch = EPOCH;
        begin_tag = TAG;
        begin_source_bytes = SOURCE_BYTES;
        de_protocol_fault = 0;
        de_terminal_allow = 1;
        de_rsp_valid = 0;
        de_rsp_tag = TAG;
        de_rsp_status = 0;
        de_rsp_record = {row_pattern(1'b1), row_pattern(1'b0)};
        de_rsp_source_valid = 1;
        de_rsp_source_status = 0;
        de_rsp_source_bytes = SOURCE_BYTES;
        de_rsp_source_prefix_corrected = 1;
        de_rsp_gzip_valid = 1;
        de_rsp_gzip_status = 0;
        de_rsp_raw_error = 0;
        de_rsp_staged_bytes = 8'd128;
        st_req_ready = 0;
        st_terminal_allow = 1;
        st_ack_valid = 0;
        st_ack_tag = TAG;
        st_ack_warp_id = WARP;
        st_ack_status = TMEM_STATUS_OK;
        full_write_commit_valid = '0;
        full_write_commit_addr = '0;
        full_write_commit_data = '0;
        full_write_origin_valid = '0;
        full_write_origin_conflict = '0;
        full_write_origin_token = '0;
        result_ready = 0;
        tick();
        ck(!begin_ready && !st_req_valid && !result_valid && !protocol_fault
           && !busy && !parked && !published && published_epoch == 0, "reset was not quiescent");
        reset = 0;
        #1;
    endtask

    task automatic claim;
        ck(!begin_ready && !busy && !published && !protocol_fault, "no allocator receipt yet");
        allocation_live = 1;
        begin_epoch = 0;
        #1;
        ck(!begin_ready && !busy && !protocol_fault, "zero source epoch was exposed");
        begin_epoch = EPOCH;
        begin_fire = 1;
        #1;
        ck(begin_ready && !de_rsp_ready && !st_req_valid && !result_valid,
           "exact joint launch unavailable or speculative DE/store credit");
        tick();
        begin_fire = 0;
        #1;
        ck(launches == 1 && busy && !begin_ready && !st_req_valid && !result_valid && !published,
           "real launch did not book only the original DE debt");
    endtask

    task automatic pay_de;
        ck(de_rsp_valid && de_rsp_ready && !st_req_valid && !result_valid, "missing exact DE payment");
        tick();
        de_rsp_valid = 0;
        #1;
        ck(de_pays == 1 && !published, "DE paid twice or granted publication");
    endtask

    task automatic start_good(input bit hold_record);
        claim();
        de_terminal_allow = !hold_record;
        de_rsp_valid = 1;
        #1;
        if (hold_record) begin
            repeat (2) begin
                ck(!de_rsp_ready && de_pays == 0 && !protocol_fault && !st_req_valid
                   && !result_valid && !published, "held valid was misread as accepted record or fault");
                tick();
            end
            de_terminal_allow = 1;
            #1;
        end
        pay_de();
    endtask

    task automatic check_offer(input bit upper);
        ck(st_req_valid && st_req_tag == (upper ? UPPER_TAG : TAG)
           && st_req_region_id == TMEM_REGION_ID_W'(1) && st_req_warp_id == WARP
           && st_req_row_base == (upper ? TMEM_ROW_W'(6) : TMEM_ROW_W'(3))
           && st_req_col_base == 0 && st_req_num_rows == 1 && st_req_num_cols == 8
           && !st_req_col_major && !st_req_cell32_mode && st_req_last && st_req_be == '1,
           "store geometry/tag changed or wrong row was offered");
        ck(st_req_data === row_pattern(upper), "record half, lane, or byte order changed");
        ck(!result_valid && !published, "unaccepted store authorized a result");
    endtask

    task automatic take_store(input bit upper);
        check_offer(upper);
        st_req_ready = 1;
        tick();
        st_req_ready = 0;
        #1;
        ck(store_takes == (upper ? 32'd2 : 32'd1) && !st_req_valid && !st_ack_ready
           && !result_valid && !published, "real store take did not create exact registered debt");
    endtask

    task automatic offer_ack(input logic [TMEM_TAG_W-1:0] tag, input logic [4:0] warp,
                             input tmem_status_e status);
        st_ack_tag = tag;
        st_ack_warp_id = warp;
        st_ack_status = status;
        st_ack_valid = 1;
        #1;
    endtask

    task automatic pay_ack;
        ck(st_ack_valid && st_ack_ready && !result_valid && !published, "wrong or missing actual ACK payment");
        tick();
        st_ack_valid = 0;
        #1;
    endtask

    task automatic drive_mirrors(input logic [7:0] mask, input logic [TMEM_BANK_ADDR_W-1:0] word,
                                 input bit upper);
        full_write_commit_valid = {24'd0, mask};
        full_write_commit_addr = {8{word}};
        full_write_commit_data = row_pattern(upper);
        full_write_origin_valid = REQUIRE_WRITE_ORIGIN ? {24'd0, mask} : '0;
        full_write_origin_token = REQUIRE_WRITE_ORIGIN ? {8{{WARP, upper ? UPPER_TAG : TAG}}} : '0;
    endtask

    task automatic sample_mirrors;
        tick();
        full_write_commit_valid = 0;
        full_write_origin_valid = 0;
        full_write_origin_conflict = 0;
        full_write_origin_token = 0;
        #1;
    endtask

    task automatic mirrors(input bit upper, input logic [7:0] mask);
        drive_mirrors(mask, upper ? UPPER_WORD : LOWER_WORD, upper);
        sample_mirrors();
    endtask

    task automatic quiet_debt(input int unsigned stores, input int unsigned acks);
        ck(store_takes == stores && ack_pays == acks && busy && !st_req_valid
           && !result_valid && result_pays == 0 && !published, "owed evidence was spent early");
    endtask

    task automatic lower_complete;
        take_store(1'b0);
        mirrors(1'b0, 8'hff);
        quiet_debt(1, 0);
        offer_ack(TAG, WARP, TMEM_STATUS_OK);
        pay_ack();
        ck(ack_pays == 1 && !protocol_fault, "lower store did not independently qualify");
        check_offer(1'b1);
    endtask

    task automatic check_report(input logic [1:0] status, input logic [1:0] de_status,
                                input logic [2:0] gzip_status, input logic [1:0] paid,
                                input tmem_status_e upper_status, input logic [15:0] masks,
                                input logic [1:0] qualified);
        ck(result_valid && result_epoch == EPOCH && result_tag == TAG && result_status == status
           && busy && !st_req_valid && !published && published_epoch == 0 && result_pays == 0,
           "public report changed identity or issued permission before payment");
        ck(result_de_paid && result_de_status == de_status && result_gzip_status == gzip_status
           && result_raw_error == 0 && result_source_prefix_corrected, "wrong owned DE receipt");
        ck(result_tmem_paid == paid && result_tmem_status[0] == TMEM_STATUS_OK
           && result_tmem_status[1] == upper_status && result_write_mask == masks
           && result_row_qualified == qualified, "one row borrowed the other row's evidence");
    endtask

    task automatic finish_report(input bit allow_publication);
        result_ready = 1;
        #1;
        ck(result_valid && !published, "legacy held report must pay before any publication");
        tick();
        result_ready = 0;
        #1;
        ck(result_pays == 1 && !result_valid && !begin_ready && !busy && !st_req_valid
           && published == allow_publication && published_epoch == (allow_publication ? EPOCH : 32'd0),
           "public receipt did not retire exactly once or report payment falsely authorized use");
    endtask

    task automatic healthy(input bit late_fault);
        reset_all(late_fault ? "late fault on old public pay" : "opposite store payment orders");
        start_good(1'b1);
        take_store(1'b0);
        offer_ack(TAG, WARP, TMEM_STATUS_OK);
        pay_ack();
        quiet_debt(1, 1);
        mirrors(1'b0, 8'h55);
        quiet_debt(1, 1);
        mirrors(1'b0, 8'haa);
        take_store(1'b1);
        mirrors(1'b1, 8'hff);
        quiet_debt(2, 1);
        st_terminal_allow = 0;
        offer_ack(UPPER_TAG, WARP, TMEM_STATUS_OK);
        repeat (2) begin
            ck(!st_ack_ready && !protocol_fault, "held matching ACK was misclassified");
            quiet_debt(2, 1);
            tick();
        end
        st_terminal_allow = 1;
        #1;
        pay_ack();

        repeat (2) begin
            check_report(0, 0, 0, 2'b11, TMEM_STATUS_OK, 16'hffff, 2'b11);
            ck(!protocol_fault && !parked && ack_pays == 2, "both healthy owned stores did not pay");
            tick();
        end
        if (late_fault) begin
            // Current fault wins publication on that very outward paid edge.
            de_protocol_fault = 1;
            #1;
            ck(protocol_fault && parked, "same-edge fault qualification missing");
            check_report(0, 0, 0, 2'b11, TMEM_STATUS_OK, 16'hffff, 2'b11);
        end
        finish_report(!late_fault);
        if (!late_fault) begin
            allocation_live = 0;
            #1;
            ck(!published && published_epoch == 0 && protocol_fault && result_pays == 1,
               "lost allocation did not close fresh use, or erased an old pay");
            tick();
            allocation_live = 1;
            #1;
            ck(!published && parked && !begin_ready, "restored raw allocation reopened one-shot scope");
        end
    endtask

    task automatic de_failures(input bit malformed);
        reset_all(malformed ? "matching malformed record" : "canonical modeled CRC failure");
        claim();
        de_terminal_allow = 0;
        if (malformed) begin
            de_rsp_staged_bytes = 8'd127;
        end else begin
            de_rsp_status = 2;
            de_rsp_gzip_status = 5;
            de_rsp_record = 0;
        end
        de_rsp_valid = 1;
        #1;
        ck(!de_rsp_ready && protocol_fault == malformed && de_pays == 0
           && !st_req_valid && !result_valid, "classification spent a held DE transport");
        tick();
        de_terminal_allow = 1;
        #1;
        pay_de();
        check_report(malformed ? 2'd3 : 2'd1, malformed ? 2'd0 : 2'd2,
                     malformed ? 3'd0 : 3'd5, 2'b00, TMEM_STATUS_OK, 16'd0, 2'b00);
        ck(protocol_fault == malformed && parked && store_takes == 0 && ack_pays == 0,
           "codec failure created work or lost its exact type");
        tick();
        check_report(malformed ? 2'd3 : 2'd1, malformed ? 2'd0 : 2'd2,
                     malformed ? 3'd0 : 3'd5, 2'b00, TMEM_STATUS_OK, 16'd0, 2'b00);
        finish_report(1'b0);
    endtask

    task automatic foreign_de;
        reset_all("foreign codec transport");
        claim();
        de_rsp_tag = UPPER_TAG;
        de_rsp_valid = 1;
        #1;
        ck(!de_rsp_ready && protocol_fault && parked, "foreign codec tag was accepted");
        tick();
        // Deliberately mutate the refused head to test stickiness, not a legal producer.
        de_rsp_tag = TAG;
        #1;
        ck(!de_rsp_ready && de_pays == 0, "foreign held DE transport requalified after mutation");
        quiet_debt(0, 0);
        tick();
    endtask

    task automatic upper_failure;
        reset_all("paid lower then exact upper NOT_ALLOCED");
        start_good(1'b0);
        lower_complete();
        take_store(1'b1);
        st_terminal_allow = 0;
        offer_ack(UPPER_TAG, WARP, TMEM_STATUS_NOT_ALLOCED);
        ck(!st_ack_ready && !protocol_fault, "withheld exact upper failure was spent");
        quiet_debt(2, 1);
        tick();
        st_terminal_allow = 1;
        #1;
        pay_ack();
        check_report(2, 0, 0, 2'b11, TMEM_STATUS_NOT_ALLOCED, 16'h00ff, 2'b01);
        ck(ack_pays == 2 && !protocol_fault && parked, "upper typed failure wrongly faulted or reopened");
        tick();
        check_report(2, 0, 0, 2'b11, TMEM_STATUS_NOT_ALLOCED, 16'h00ff, 2'b01);
        finish_report(1'b0);
    endtask

    task automatic fault_around_upper(input bit exposed);
        reset_all(exposed ? "sampled upper offer drains despite fault" : "fault before first upper offer edge");
        start_good(1'b0);
        lower_complete();
        if (exposed) begin
            tick(); // Upper VALID sampled with READY low.
            de_protocol_fault = 1;
            #1;
            ck(protocol_fault && parked && store_takes == 1, "fault did not retain booked ownership");
            check_offer(1'b1);
            tick();
            take_store(1'b1);
            offer_ack(UPPER_TAG, WARP, TMEM_STATUS_OK);
            pay_ack();
            quiet_debt(2, 2);
            mirrors(1'b1, 8'h7f);
            quiet_debt(2, 2);
            mirrors(1'b1, 8'h80);
            check_report(3, 0, 0, 2'b11, TMEM_STATUS_OK, 16'hffff, 2'b01);
        end else begin
            // No sampled upper VALID yet: READY high must not create a new store.
            allocation_live = 0;
            st_req_ready = 1;
            #1;
            ck(protocol_fault && !st_req_valid && !result_valid, "fault launched a fresh upper store");
            tick();
            st_req_ready = 0;
            #1;
            ck(store_takes == 1 && ack_pays == 1, "forbidden upper or new ACK debt was booked");
            check_report(3, 0, 0, 2'b01, TMEM_STATUS_OK, 16'h00ff, 2'b01);
        end
        finish_report(1'b0);
    endtask

    task automatic foreign_ack(input bit wrong_warp);
        reset_all(wrong_warp ? "right tag wrong warp" : "old lower tag cannot pay upper");
        start_good(1'b0);
        lower_complete();
        take_store(1'b1);
        offer_ack(wrong_warp ? UPPER_TAG : TAG, wrong_warp ? 5'd3 : WARP, TMEM_STATUS_OK);
        ck(!st_ack_ready && protocol_fault && parked, "wrong upper ACK identity was accepted");
        tick();
        // An already refused and mutated head may not acquire the current debt.
        st_ack_tag = UPPER_TAG;
        st_ack_warp_id = WARP;
        #1;
        ck(!st_ack_ready, "wrong ACK became payable after mutation");
        mirrors(1'b1, 8'hff);
        quiet_debt(2, 1);
    endtask

    task automatic early_ack;
        reset_all("early matching ACK across later ST take");
        start_good(1'b0);
        check_offer(1'b0);
        tick(); // Sample the held store before the early head is shown.
        st_req_ready = 1;
        offer_ack(TAG, WARP, TMEM_STATUS_OK);
        ck(st_req_valid && !st_ack_ready && protocol_fault, "early ACK withdrew the held offer or spent prospective debt");
        tick();
        st_req_ready = 0;
        #1;
        ck(!st_ack_ready && protocol_fault, "held early ACK aged into genuine lower ownership");
        quiet_debt(1, 0);
        mirrors(1'b0, 8'hff);
        quiet_debt(1, 0);
    endtask

    task automatic orphan_mirrors;
        reset_all("orphan high bank before launch");
        allocation_live = 1;
        full_write_commit_valid[8] = 1;
        #1;
        ck(!begin_ready && protocol_fault && parked && !busy && !result_valid && !published,
           "orphan physical-bank pulse did not close fresh launch");
        sample_mirrors();
        ck(!begin_ready && launches == 0 && store_takes == 0 && ack_pays == 0 && !result_valid,
           "orphan pulse invented ownership");

        reset_all("exact mirror pulse on request acceptance is not owned");
        start_good(1'b0);
        check_offer(1'b0);
        tick(); // Old stalled offer must survive the false simultaneous pulse.
        st_req_ready = 1;
        drive_mirrors(8'h01, LOWER_WORD, 1'b0);
        #1;
        ck(st_req_valid && protocol_fault, "boundary pulse did not preserve old store or quarantine");
        sample_mirrors();
        st_req_ready = 0;
        #1;
        offer_ack(TAG, WARP, TMEM_STATUS_OK);
        pay_ack();
        mirrors(1'b0, 8'hfe);
        quiet_debt(1, 1);
        mirrors(1'b0, 8'h01);
        check_report(3, 0, 0, 2'b01, TMEM_STATUS_OK, 16'h00ff, 2'b00);
        finish_report(1'b0);
    endtask

    task automatic bad_mirrors;
        reset_all("duplicate and alien mirror payloads cannot complete row");
        start_good(1'b0);
        take_store(1'b0);
        mirrors(1'b0, 8'h01);
        ck(!protocol_fault, "first exact bank pulse was rejected");
        drive_mirrors(8'h01, LOWER_WORD, 1'b0);
        #1;
        ck(protocol_fault, "duplicate bank pulse did not fault");
        sample_mirrors();
        drive_mirrors(8'h02, UPPER_WORD, 1'b0);
        sample_mirrors();
        drive_mirrors(8'h04, LOWER_WORD, 1'b0);
        full_write_commit_data[2] ^= 64'd1;
        sample_mirrors();
        mirrors(1'b0, 8'hf8);
        offer_ack(TAG, WARP, TMEM_STATUS_OK);
        pay_ack();
        quiet_debt(1, 1);
        mirrors(1'b0, 8'h02);
        quiet_debt(1, 1);
        mirrors(1'b0, 8'h04);
        check_report(3, 0, 0, 2'b01, TMEM_STATUS_OK, 16'h00ff, 2'b00);
        finish_report(1'b0);
    endtask

    task automatic wrong_origin(input int mode);
        reset_all("same address and data with invalid origin");
        start_good(1'b0);
        lower_complete();
        take_store(1'b1);
        // A paid upper ACK plus seven genuine banks cannot make the eighth
        // commit attributable, even when its address and data are exact.
        offer_ack(UPPER_TAG, WARP, TMEM_STATUS_OK);
        pay_ack();
        drive_mirrors(8'h01, UPPER_WORD, 1'b1);
        case (mode)
            0: full_write_origin_token[0] = {WARP, TAG}; // stale lower row
            1: full_write_origin_token[0] = {(WARP ^ 5'd1), UPPER_TAG};
            2: full_write_origin_valid[0] = 1'b0;
            3: full_write_origin_conflict[0] = 1'b1;
            default: full_write_commit_valid[0] = 1'b0; // orphan sideband
        endcase
        #1;
        ck(protocol_fault, "invalid origin did not quarantine the operation");
        sample_mirrors();
        mirrors(1'b1, 8'hfe);
        quiet_debt(2, 2);
        mirrors(1'b1, 8'h01);
        check_report(3, 0, 0, 2'b11, TMEM_STATUS_OK, 16'hffff, 2'b01);
        finish_report(1'b0);
    endtask

    initial begin
        clk = 0;
        checks = 0;
        scenarios = 0;
        healthy(1'b0);
        healthy(1'b1);
        de_failures(1'b0);
        de_failures(1'b1);
        foreign_de();
        upper_failure();
        fault_around_upper(1'b0);
        fault_around_upper(1'b1);
        foreign_ack(1'b0);
        foreign_ack(1'b1);
        early_ack();
        orphan_mirrors();
        bad_mirrors();
        if (REQUIRE_WRITE_ORIGIN)
            for (int mode = 0; mode < 5; ++mode)
                wrong_origin(mode);
        ck(scenarios == (REQUIRE_WRITE_ORIGIN ? 19 : 14), "scenario roster changed");
        $display("PASS p159_gzip128_import_fault_owner checks=%0d scenarios=%0d", checks, scenarios);
        $finish;
    end
endmodule
