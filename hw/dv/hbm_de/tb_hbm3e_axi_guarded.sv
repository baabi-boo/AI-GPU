// SPDX-License-Identifier: Apache-2.0
// AXI4 -> shared beat guard -> native HBM + SECDED -> modeled dual PHY.
module tb_hbm3e_axi_guarded;
    localparam [24:0] A = 25'd6, B = 25'd7;
    localparam [1:0] READ = 0, WRITE = 1, OKAY = 0, SLVERR = 2;
    localparam [2:0] ACT = 0, PRE = 1, RD = 2, WR = 3, REF = 4;
    localparam [63:0] LANES_A = 64'h8000_0001_8000_8181;
    localparam [63:0] LANES_B = 64'h0188_2400_0002_0040;
    logic clk = 0, reset = 1;
    logic s_awvalid = 0, s_wvalid = 0, s_bready = 0, s_arvalid = 0, s_rready = 0;
    logic [47:0] s_awaddr = 0, s_araddr = 0;
    logic [7:0] s_awid = 0, s_arid = 0, s_awlen = 0, s_arlen = 0;
    logic [2:0] s_awsize = 6, s_arsize = 6;
    logic [511:0] s_wdata = '0;
    logic [63:0] s_wstrb = '0;
    logic s_wlast = 0;
    wire s_awready, s_wready, s_bvalid, s_arready, s_rvalid, s_rlast;
    wire [7:0] s_bid, s_rid;
    wire [1:0] s_bresp, s_rresp;
    wire [511:0] s_rdata;

    wire [1:0] req_valid, req_ready, rsp_valid, rsp_ready;
    wire [1:0] req_op [2], rsp_op [2];
    wire [24:0] req_beat [2];
    wire [7:0] req_tag [2], rsp_tag [2];
    wire [511:0] req_data [2], rsp_data [2];
    wire [63:0] req_strobe [2];
    wire [1:0] rsp_corrected, rsp_error;
    wire axi_protocol_fault, guard_protocol_fault;
    logic fg_valid = 0, fg_ready_for_response = 0;
    logic [24:0] fg_beat = 0;
    logic [7:0] fg_tag = 0;
    assign req_valid[1] = fg_valid;
    assign req_op[1] = READ;
    assign req_beat[1] = fg_beat;
    assign req_tag[1] = fg_tag;
    assign req_data[1] = '0;
    assign req_strobe[1] = '0;
    assign rsp_ready[1] = fg_ready_for_response;

    VX_hbm3e_axi_guarded u_axi (
        .clk, .reset,
        .s_awvalid, .s_awready, .s_awaddr, .s_awid, .s_awlen, .s_awsize, .s_awburst(2'b01), .s_awlock(1'b0),
        .s_wvalid, .s_wready, .s_wdata, .s_wstrb, .s_wlast, .s_bvalid, .s_bready, .s_bid, .s_bresp,
        .s_arvalid, .s_arready, .s_araddr, .s_arid, .s_arlen, .s_arsize, .s_arburst(2'b01), .s_arlock(1'b0),
        .s_rvalid, .s_rready, .s_rid, .s_rdata, .s_rlast, .s_rresp,
        .guard_req_valid(req_valid[0]), .guard_req_ready(req_ready[0]), .guard_req_op(req_op[0]),
        .guard_req_beat(req_beat[0]), .guard_req_tag(req_tag[0]), .guard_req_data(req_data[0]),
        .guard_req_strobe(req_strobe[0]), .guard_rsp_valid(rsp_valid[0]), .guard_rsp_ready(rsp_ready[0]),
        .guard_rsp_op(rsp_op[0]), .guard_rsp_tag(rsp_tag[0]), .guard_rsp_data(rsp_data[0]),
        .guard_rsp_error(rsp_error[0]), .axi_protocol_fault
    );

    wire [1:0] cmd_valid, cmd_ready, cpl_valid, cpl_ready, cpl_error, refresh_overdue, phy_protocol_fault;
    wire [2:0] cmd_op [2], cmd_bank [2];
    wire [14:0] cmd_row [2];
    wire [5:0] cmd_col [2], cmd_token [2], cpl_token [2];
    wire [575:0] cmd_code [2], cpl_code [2];
    VX_hbm3e_guarded_top #(.CLIENTS(2), .GUARD_DEPTH(4)) u_top (
        .clk, .reset, .req_valid, .req_ready, .req_op, .req_beat, .req_tag, .req_data, .req_strobe,
        .rsp_valid, .rsp_ready, .rsp_op, .rsp_tag, .rsp_data, .rsp_corrected, .rsp_error,
        .phy_cmd_valid(cmd_valid), .phy_cmd_ready(cmd_ready), .phy_cmd_op(cmd_op),
        .phy_cmd_bank(cmd_bank), .phy_cmd_row(cmd_row), .phy_cmd_col(cmd_col), .phy_cmd_token(cmd_token),
        .phy_cmd_wcode(cmd_code), .phy_cpl_valid(cpl_valid), .phy_cpl_ready(cpl_ready),
        .phy_cpl_token(cpl_token), .phy_cpl_rcode(cpl_code), .phy_cpl_error(cpl_error),
        .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault
    );

    logic [575:0] storage [16], reply_data [2];
    logic [1:0] holding, writing, failed_reply;
    logic [7:0] open_bank [2];
    logic [14:0] open_row [2][8];
    logic [3:0] reply_beat [2];
    logic [5:0] reply_token [2];
    logic [2:0] delay_count [2];
    logic hold_a_write_ack = 0, hold_b_read_ack = 0, inject = 0;
    logic fail_b_read = 0, fail_b_write = 0;
    logic [3:0] inject_beat;
    logic [575:0] inject_mask;
    int unsigned phy_reads [16], phy_writes [16], commits [16];
    int unsigned axi_reads, axi_writes, held_mask_cycles, corrected_writes, r_count, b_count;
    int unsigned checks = 0;

    // A command and its independent echoed-token completion have separate
    // handshakes. This model delays completion, retains the raw ECC code,
    // and commits at the accepted, non-error write response only.
    for (genvar ch = 0; ch < 2; ++ch) begin : g_phy
        assign cmd_ready[ch] = !holding[ch];
        assign cpl_valid[ch] = holding[ch] && delay_count[ch] == 0
                            && !(hold_a_write_ack && writing[ch] && reply_beat[ch] == 4'(A))
                            && !(hold_b_read_ack && !writing[ch] && reply_beat[ch] == 4'(B));
        assign cpl_token[ch] = reply_token[ch];
        assign cpl_code[ch] = reply_data[ch];
        assign cpl_error[ch] = failed_reply[ch];
    end

    always @(posedge clk) begin
        if (reset) begin
            holding <= '0;
            writing <= '0;
            failed_reply <= '0;
            axi_reads <= 0;
            axi_writes <= 0;
            held_mask_cycles <= 0;
            corrected_writes <= 0;
            r_count <= 0;
            b_count <= 0;
            for (int a = 0; a < 16; ++a) begin
                storage[a] <= '0;
                phy_reads[a] <= 0;
                phy_writes[a] <= 0;
                commits[a] <= 0;
            end
            for (int ch = 0; ch < 2; ++ch) begin
                open_bank[ch] <= '0;
                reply_beat[ch] <= '0;
                reply_data[ch] <= '0;
                reply_token[ch] <= '0;
                delay_count[ch] <= '0;
                for (int b = 0; b < 8; ++b) open_row[ch][b] <= '0;
            end
        end else begin
            if (req_valid[0] && req_ready[0]) begin
                if (req_op[0] == WRITE) axi_writes <= axi_writes + 1;
                else axi_reads <= axi_reads + 1;
            end
            if (req_valid[0] && !req_ready[0] && req_op[0] == WRITE
                && req_strobe[0] != 0 && !(&req_strobe[0])) held_mask_cycles <= held_mask_cycles + 1;
            if (rsp_valid[0] && rsp_ready[0] && rsp_op[0] == WRITE && rsp_corrected[0] && !rsp_error[0])
                corrected_writes <= corrected_writes + 1;
            if (s_bvalid && s_bready) b_count <= b_count + 1;
            if (s_rvalid && s_rready) r_count <= r_count + 1;
            if (inject) storage[inject_beat] <= storage[inject_beat] ^ inject_mask;

            for (int ch = 0; ch < 2; ++ch) begin
                if (delay_count[ch] != 0) delay_count[ch] <= delay_count[ch] - 1'b1;
                if (cmd_valid[ch] && cmd_ready[ch]) begin
                    logic [24:0] beat;
                    beat = {cmd_row[ch], cmd_bank[ch], cmd_col[ch], 1'(ch)};
                    case (cmd_op[ch])
                        ACT: begin
                            assert (!open_bank[ch][cmd_bank[ch]]);
                            open_bank[ch][cmd_bank[ch]] <= 1;
                            open_row[ch][cmd_bank[ch]] <= cmd_row[ch];
                        end
                        PRE: begin
                            assert (open_bank[ch][cmd_bank[ch]]);
                            open_bank[ch][cmd_bank[ch]] <= 0;
                        end
                        REF: assert (!open_bank[ch][cmd_bank[ch]]);
                        RD, WR: begin
                            assert (beat < 16 && open_bank[ch][cmd_bank[ch]]
                                    && open_row[ch][cmd_bank[ch]] == cmd_row[ch]);
                            holding[ch] <= 1;
                            writing[ch] <= cmd_op[ch] == WR;
                            reply_beat[ch] <= 4'(beat);
                            reply_token[ch] <= cmd_token[ch];
                            reply_data[ch] <= cmd_op[ch] == WR ? cmd_code[ch] : storage[4'(beat)];
                            failed_reply[ch] <= (beat == B) && (cmd_op[ch] == WR ? fail_b_write : fail_b_read);
                            delay_count[ch] <= ch == 0 ? 3'd4 : 3'd2;
                            if (cmd_op[ch] == WR) phy_writes[4'(beat)] <= phy_writes[4'(beat)] + 1;
                            else phy_reads[4'(beat)] <= phy_reads[4'(beat)] + 1;
                        end
                        default: $fatal(1, "unrecognized PHY opcode");
                    endcase
                end
                if (cpl_valid[ch] && cpl_ready[ch]) begin
                    holding[ch] <= 0;
                    if (writing[ch] && !cpl_error[ch]) begin
                        storage[reply_beat[ch]] <= reply_data[ch];
                        commits[reply_beat[ch]] <= commits[reply_beat[ch]] + 1;
                    end
                end
            end
        end
    end

    function automatic [511:0] pattern(input int seed);
        for (int b = 0; b < 64; ++b) pattern[8*b+:8] = 8'(seed + 117*b + 13*(b/8));
    endfunction

    // Independent right-shift/byte scoreboard. 'strobe b' addresses data
    // bits b*8 through b*8+7 at byte address (beat*64+b), not SECDED bits.
    function automatic [511:0] expected_merge(input logic [511:0] base, incoming, input logic [63:0] mask);
        for (int offset = 63; offset >= 0; --offset)
            expected_merge[8*offset+:8] = mask[offset] ? 8'(incoming >> (8*offset)) : 8'(base >> (8*offset));
    endfunction

    task automatic check(input logic condition, input string detail);
        if (!condition) $fatal(1, "%s", detail);
        checks++;
    endtask

    task automatic tick;
        #1 clk = 1;
        #1 clk = 0;
        #1;
    endtask

    task automatic send_aw(input logic [47:0] addr, input logic [7:0] id, length, input logic [2:0] size = 6);
        s_awvalid = 1;
        s_awaddr = addr;
        s_awid = id;
        s_awlen = length;
        s_awsize = size;
        #1;
        for (int i = 0; i < 420 && !s_awready; ++i) tick();
        check(s_awready, "AW acceptance timeout");
        tick();
        s_awvalid = 0;
    endtask

    task automatic offer_w(input logic [511:0] data, input logic [63:0] mask, input logic last);
        s_wvalid = 1;
        s_wdata = data;
        s_wstrb = mask;
        s_wlast = last;
        #1;
    endtask

    task automatic accept_w;
        for (int i = 0; i < 420 && !s_wready; ++i) tick();
        check(s_wready && !s_bvalid, "W timeout, or B appeared before last W transfer");
        tick();
        s_wvalid = 0;
    endtask

    task automatic send_w(input logic [511:0] data, input logic [63:0] mask, input logic last);
        offer_w(data, mask, last);
        accept_w();
    endtask

    task automatic expect_b(input logic [7:0] id, input logic [1:0] status);
        for (int i = 0; i < 420 && !s_bvalid; ++i) tick();
        repeat (4) begin
            check(s_bvalid && s_bid == id && s_bresp == status, "B timeout, ID, or status mismatch under stall");
            tick();
        end
        s_bready = 1;
        tick();
        s_bready = 0;
    endtask

    task automatic send_ar(input logic [47:0] addr, input logic [7:0] id, length);
        s_arvalid = 1;
        s_araddr = addr;
        s_arid = id;
        s_arlen = length;
        #1;
        for (int i = 0; i < 420 && !s_arready; ++i) tick();
        check(s_arready, "AR acceptance timeout");
        tick();
        s_arvalid = 0;
    endtask

    task automatic expect_r(input logic [7:0] id, input logic [511:0] data,
                            input logic last, input logic [1:0] status = OKAY);
        for (int i = 0; i < 420 && !s_rvalid; ++i) tick();
        repeat (4) begin
            check(s_rvalid && s_rid == id && s_rlast == last && s_rresp == status && s_rdata == data,
                  "R timeout, lane data, RLAST, ID, or status mismatch under stall");
            tick();
        end
        s_rready = 1;
        tick();
        s_rready = 0;
    endtask

    task automatic send_fg(input logic [24:0] beat, input logic [7:0] tag);
        fg_valid = 1;
        fg_beat = beat;
        fg_tag = tag;
        #1;
        for (int i = 0; i < 420 && !req_ready[1]; ++i) tick();
        check(req_ready[1], "foreground admission timeout");
        tick();
        fg_valid = 0;
    endtask

    task automatic expect_fg(input logic [7:0] tag, input logic [511:0] data);
        for (int i = 0; i < 420 && !rsp_valid[1]; ++i) tick();
        check(rsp_valid[1] && rsp_op[1] == READ && rsp_tag[1] == tag && !rsp_error[1]
              && !rsp_corrected[1] && rsp_data[1] == data, "foreground response did not match requested tag/data");
        fg_ready_for_response = 1;
        tick();
        fg_ready_for_response = 0;
    endtask

    task automatic corrupt(input logic [3:0] beat, input logic [575:0] mask);
        inject = 1;
        inject_beat = beat;
        inject_mask = mask;
        tick();
        inject = 0;
    endtask

    function automatic [47:0] byte_addr(input logic [24:0] beat);
        return 48'(beat) << 6;
    endfunction

    logic [511:0] original_a, original_b, replacement_a, replacement_b, updated_a, updated_b;
    logic [575:0] saved_a, saved_b;
    int unsigned a_reads_before, b_reads_before, b_writes_before, req_writes_before, req_reads_before;
    initial begin
        tick();
        reset = 0;
        original_a = pattern(29);
        original_b = pattern(137);
        replacement_a = pattern(71);
        replacement_b = pattern(193);
        updated_a = expected_merge(original_a, replacement_a, LANES_A);
        updated_b = expected_merge(original_b, replacement_b, LANES_B);
        send_aw(byte_addr(A), 8'h14, 1);
        send_w(original_a, '1, 0);
        send_w(original_b, '1, 1);
        expect_b(8'h14, OKAY);
        check(axi_writes == 2 && commits[4'(A)] == 1 && commits[4'(B)] == 1
              && phy_reads[4'(A)] == 0 && phy_reads[4'(B)] == 0, "full beats must not read for merge");
        send_ar(byte_addr(A), 8'h42, 1);
        expect_r(8'h42, original_a, 0);
        expect_r(8'h42, original_b, 1);
        saved_a = storage[4'(A)];
        saved_b = storage[4'(B)];
        a_reads_before = phy_reads[4'(A)];

        // Fill every real guard entry with foreground reads. While the
        // partial W waits at guard ingress, AXI already presents the next
        // valid zero-mask W, which must not overwrite the saved mask.
        for (int i = 0; i < 4; ++i) send_fg(B, 8'h20 + 8'(i));
        send_aw(byte_addr(A), 8'h61, 1);
        send_w(replacement_a, LANES_A, 0);
        offer_w(pattern(233), 0, 1);
        for (int i = 0; i < 40 && !req_valid[0]; ++i) tick();
        repeat (8) begin
            check(req_valid[0] && !req_ready[0] && req_op[0] == WRITE && req_tag[0] == 1 && req_beat[0] == A
                  && req_data[0] == replacement_a && req_strobe[0] == LANES_A && !s_wready && !s_bvalid,
                  "mask must be from accepted W and held with its request while the true guard is full");
            tick();
        end
        hold_a_write_ack = 1;
        for (int i = 0; i < 4; ++i) expect_fg(8'h20 + 8'(i), original_b);
        check(axi_writes == 3, "first partial guard request did not admit after releasing a guard slot");

        // Present an AXI AR and a different guard client's read to A
        // together, after the partial accepted but before its physical ACK.
        // Order guaranteed here is real guard admission, not AW versus AR.
        s_araddr = byte_addr(A);
        s_arid = 8'he2;
        s_arlen = 0;
        s_arvalid = 1;
        fg_beat = A;
        fg_tag = 0;  // Equal numerical tags are OK on different guard ports.
        fg_valid = 1;
        #1;
        check(s_arready && req_ready[1], "concurrent AXI/foreground read admissions did not overlap the write");
        tick();
        s_arvalid = 0;
        fg_valid = 0;
        send_fg(B, 8'h31);
        expect_fg(8'h31, original_b);

        for (int i = 0; i < 420 && !(holding[0] && writing[0] && reply_beat[0] == 4'(A)); ++i) tick();
        repeat (10) begin
            check(holding[0] && writing[0] && reply_beat[0] == 4'(A) && !cpl_valid[0]
                  && axi_reads == 3 && !s_rvalid && !rsp_valid[1] && !s_bvalid && !s_wready
                  && storage[4'(A)] == saved_a && phy_reads[4'(A)] == a_reads_before + 1,
                  "younger same-beat readers, next W, or B advanced before true masked write ACK");
            tick();
        end
        hold_a_write_ack = 0;
        accept_w();
        expect_b(8'h61, OKAY);  // R and foreground response remain backpressured.
        expect_r(8'he2, updated_a, 1);
        expect_fg(0, updated_a);
        check(axi_writes == 3 && commits[4'(A)] == 2 && phy_reads[4'(A)] == a_reads_before + 3
              && phy_writes[4'(B)] == 1 && storage[4'(B)] == saved_b,
              "one RMW for A, two younger full reads, no access/write from zero-mask B");

        // An already admitted read of B must still see the old beat. The
        // masked writer later consumes corrected data, keeping untouched
        // bytes even when their lane contains the single-bit input fault.
        hold_b_read_ack = 1;
        send_fg(B, 8'h7b);
        for (int i = 0; i < 420 && !(holding[1] && !writing[1]); ++i) tick();
        check(holding[1] && !writing[1] && reply_beat[1] == 4'(B), "older foreground read did not issue");
        corrupt(4'(B), 576'd1 << 15);
        send_aw(byte_addr(B), 8'h5c, 0);
        send_w(replacement_b, LANES_B, 1);
        repeat (12) begin
            check(!s_bvalid && phy_writes[4'(B)] == 1 && !rsp_valid[1], "younger write crossed older read ACK");
            tick();
        end
        hold_b_read_ack = 0;
        expect_fg(8'h7b, original_b);  // PHY had captured data before the bit flip.
        expect_b(8'h5c, OKAY);
        send_ar(byte_addr(B), 8'h94, 0);
        expect_r(8'h94, updated_b, 1);
        check(corrected_writes == 1 && commits[4'(B)] == 2, "corrected RMW did not commit exactly once");

        // An isolated zero mask does not reserve, access, or mutate even a
        // beat for which a real physical read would return a transport error.
        saved_b = storage[4'(B)];
        fail_b_read = 1;
        req_writes_before = axi_writes;
        b_reads_before = phy_reads[4'(B)];
        b_writes_before = phy_writes[4'(B)];
        send_aw(byte_addr(B), 8'ha2, 0);
        send_w(pattern(240), 0, 1);
        expect_b(8'ha2, OKAY);
        check(axi_writes == req_writes_before && phy_reads[4'(B)] == b_reads_before
              && phy_writes[4'(B)] == b_writes_before && storage[4'(B)] == saved_b,
              "isolated zero-mask W must stay local without any guard request or PHY command");

        send_aw(byte_addr(B), 8'ha3, 0);
        send_w(pattern(201), LANES_B, 1);
        expect_b(8'ha3, SLVERR);
        check(phy_reads[4'(B)] == b_reads_before + 1 && phy_writes[4'(B)] == b_writes_before
              && storage[4'(B)] == saved_b, "transport-failed RMW read must not rewrite");
        fail_b_read = 0;

        fail_b_write = 1;
        send_aw(byte_addr(B), 8'ha4, 0);
        send_w(pattern(212), LANES_A, 1);
        expect_b(8'ha4, SLVERR);
        check(phy_writes[4'(B)] == b_writes_before + 1 && storage[4'(B)] == saved_b
              && commits[4'(B)] == 2, "write-completion error not propagated to AXI B");
        fail_b_write = 0;

        corrupt(4'(A), (576'd1 << (2*72 + 17)) | (576'd1 << (2*72 + 28)));
        saved_a = storage[4'(A)];
        a_reads_before = phy_reads[4'(A)];
        send_aw(byte_addr(A), 8'hbf, 0);
        send_w(pattern(222), LANES_A, 1);
        expect_b(8'hbf, SLVERR);
        check(phy_reads[4'(A)] == a_reads_before + 1 && phy_writes[4'(A)] == 2 && storage[4'(A)] == saved_a,
              "uncorrectable RMW read must not rewrite a damaged beat");
        send_ar(byte_addr(A), 8'hbd, 0);
        expect_r(8'hbd, '0, 1, SLVERR);

        // Strobe opt-in never relaxes shape, alignment, 4KiB, or WLAST.
        req_writes_before = axi_writes;
        req_reads_before = axi_reads;
        send_aw(byte_addr(A) + 1, 8'hb0, 0);
        send_w(pattern(18), LANES_A, 1);
        expect_b(8'hb0, SLVERR);
        send_aw(byte_addr(B), 8'hb1, 0, 5);
        send_w(pattern(19), LANES_A, 1);
        expect_b(8'hb1, SLVERR);
        send_aw(48'd4032, 8'hb2, 1);
        send_w(pattern(20), LANES_A, 0);
        send_w(pattern(21), LANES_B, 1);
        expect_b(8'hb2, SLVERR);
        send_aw(byte_addr(B), 8'hb3, 1);
        send_w(pattern(22), LANES_A, 1);
        send_w(pattern(23), LANES_B, 1);
        expect_b(8'hb3, SLVERR);
        send_ar(48'd4032, 8'hb7, 1);
        expect_r(8'hb7, '0, 0, SLVERR);
        expect_r(8'hb7, '0, 1, SLVERR);

        check(axi_writes == req_writes_before && axi_reads == req_reads_before
              && storage[4'(A)] == saved_a && storage[4'(B)] == saved_b,
              "rejected policies must not escape onto the guard port");
        check(!axi_protocol_fault && !guard_protocol_fault && phy_protocol_fault == 0 && refresh_overdue == 0,
              "unexpected protocol/refresh issue on the conforming stack");
        check(held_mask_cycles >= 8 && corrected_writes == 1 && b_count == 11 && r_count == 7,
              "coverage path or terminal handshake missing");
        $display("PASS hbm3e_axi_guarded checks=%0d guard_writes=%0d held_mask_cycles=%0d b_responses=%0d r_beats=%0d corrected_writes=%0d",
                 checks, axi_writes, held_mask_cycles, b_count, r_count, corrected_writes);
        $finish;
    end
endmodule
