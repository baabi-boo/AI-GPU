// SPDX-License-Identifier: Apache-2.0

// Isolated seed-owner pin oracle. Configuration and WRITE responses are
// modeled at the port; no stock window, SRAM, SECDED, AXI or PHY is simulated
// here. The scoreboard records only actual accepted pins, not offers.
module tb_p165_descriptor_media_seed_owner;
    localparam logic [63:0] META_BASE = 64'h7fff_ff00;
    localparam logic [24:0] BASE_BEAT = 25'h1ff_fffc;
    localparam logic [31:0] BASE = 32'h7fff_ff00, LIMIT = 32'h8000_0000;
    localparam logic [7:0] WCFG = 8'had, RCFG = 8'hae, WTAG = 8'hb0;
    localparam logic [31:0] EPOCH = 32'h1357_2468, RESTART = 32'h8468_e3e1;
    localparam logic [1:0] INSTALLED = 2'd0, BAD_WINDOW = 2'd2, BAD_PERMISSION = 2'd3;
    localparam logic [2:0] W_OK = 3'd0, W_DENIED = 3'd3, W_MEDIA = 3'd5;
    localparam logic [3:0] OK = 4'd0, BAD_SEED = 4'd1, WRITE_CFG_DENIED = 4'd2,
        WRITE_MEDIA = 4'd3, WRITE_DENIED = 4'd4, READ_CFG_DENIED = 4'd5,
        PROTOCOL = 4'd6, TRANSPORT = 4'd7;

    logic clk, reset, independent_fault, read_window_open;
    logic model_allow_open;
    logic boot_valid, boot_ready;
    logic [31:0] boot_epoch;
    logic seed_valid, seed_ready;
    logic [31:0] seed_epoch;
    logic [2:0] seed_index;
    logic [511:0] seed_data;

    logic boot_rsp_valid, boot_rsp_ready;
    logic [31:0] boot_rsp_epoch;
    logic [3:0] boot_rsp_status, boot_rsp_paid_mask;
    logic boot_rsp_write_cfg_paid, boot_rsp_read_cfg_paid;
    logic activate_fire, activated, busy, parked, protocol_fault;

    logic wr_cfg_valid, wr_cfg_ready, wr_cfg_enable, wr_cfg_allow_read, wr_cfg_allow_write;
    logic [31:0] wr_cfg_window_base, wr_cfg_window_end;
    logic [7:0] wr_cfg_tag;
    logic wr_cfg_rsp_valid, wr_cfg_rsp_ready;
    logic [7:0] wr_cfg_rsp_tag;
    logic [1:0] wr_cfg_rsp_status;

    logic rd_cfg_valid, rd_cfg_ready, rd_cfg_enable, rd_cfg_allow_read, rd_cfg_allow_write;
    logic [31:0] rd_cfg_window_base, rd_cfg_window_end;
    logic [7:0] rd_cfg_tag;
    logic rd_cfg_rsp_valid, rd_cfg_rsp_ready;
    logic [7:0] rd_cfg_rsp_tag;
    logic [1:0] rd_cfg_rsp_status;

    logic wr_req_valid, wr_req_ready;
    logic [1:0] wr_req_op;
    logic [24:0] wr_req_beat;
    logic [7:0] wr_req_tag;
    logic [511:0] wr_req_data;
    logic [63:0] wr_req_strobe;
    logic wr_rsp_valid, wr_rsp_ready;
    logic [1:0] wr_rsp_op;
    logic [7:0] wr_rsp_tag;
    logic [511:0] wr_rsp_data;
    logic wr_rsp_corrected, wr_rsp_error;
    logic [2:0] wr_rsp_status;

    VX_dxa_v2_b2_descriptor_media_seed_owner #(.ADDR_BITS(26), .META_BASE(META_BASE)) u_dut (
        .clk, .reset, .independent_fault, .read_window_open, .boot_valid, .boot_ready, .boot_epoch,
        .seed_valid, .seed_ready, .seed_epoch, .seed_index, .seed_data,
        .boot_rsp_valid, .boot_rsp_ready, .boot_rsp_epoch, .boot_rsp_status, .boot_rsp_paid_mask,
        .boot_rsp_write_cfg_paid, .boot_rsp_read_cfg_paid, .activate_fire, .activated, .busy, .parked,
        .protocol_fault,
        .wr_cfg_valid, .wr_cfg_ready, .wr_cfg_enable, .wr_cfg_allow_read, .wr_cfg_allow_write,
        .wr_cfg_window_base, .wr_cfg_window_end, .wr_cfg_tag, .wr_cfg_rsp_valid, .wr_cfg_rsp_ready,
        .wr_cfg_rsp_tag, .wr_cfg_rsp_status,
        .rd_cfg_valid, .rd_cfg_ready, .rd_cfg_enable, .rd_cfg_allow_read, .rd_cfg_allow_write,
        .rd_cfg_window_base, .rd_cfg_window_end, .rd_cfg_tag, .rd_cfg_rsp_valid, .rd_cfg_rsp_ready,
        .rd_cfg_rsp_tag, .rd_cfg_rsp_status,
        .wr_req_valid, .wr_req_ready, .wr_req_op, .wr_req_beat, .wr_req_tag, .wr_req_data, .wr_req_strobe,
        .wr_rsp_valid, .wr_rsp_ready, .wr_rsp_op, .wr_rsp_tag, .wr_rsp_data, .wr_rsp_corrected,
        .wr_rsp_error, .wr_rsp_status
    );

    // The stock window opens only after paying an installed reply. The
    // explicit model holdback case distinguishes this fact from the reply.
    always_ff @(posedge clk) begin
        if (reset)
            read_window_open <= 0;
        else if (model_allow_open && rd_cfg_rsp_valid && rd_cfg_rsp_ready &&
                 rd_cfg_rsp_status == INSTALLED)
            read_window_open <= 1;
    end

    typedef logic [74:0] cfg_t;
    typedef logic [610:0] write_t;
    typedef logic [41:0] report_t;
    cfg_t last_wcfg, last_rcfg;
    write_t last_write;
    report_t last_report;
    bit wcfg_held, rcfg_held, write_held, report_held;

    logic [31:0] accepted_boot;
    logic [2:0] accepted_index [4];
    logic [511:0] accepted_data [4];
    bit wr_granted, rd_granted;
    logic [3:0] actual_mask;
    int boot_takes, seed_takes, wcfg_takes, wcfg_pays, write_takes, write_pays;
    int rcfg_takes, rcfg_pays, reports, activations, checks, cases, cycle;
    string scenario;

    function automatic logic [511:0] pattern(input logic [7:0] salt);
        logic [511:0] word_data;
        for (int i=0; i<64; ++i)
            word_data[8*i +: 8] = salt ^ 8'(13*i + 7);
        return word_data;
    endfunction

    task automatic check(input logic ok, input string why);
        checks++;
        if (ok !== 1'b1)
            $fatal(1, "%s c%0d: %s", scenario, cycle, why);
    endtask

    task automatic expect_report(input logic [3:0] status, mask, input bit write_cfg, read_cfg);
        check(boot_rsp_valid && ({boot_rsp_status, boot_rsp_paid_mask,
              boot_rsp_write_cfg_paid, boot_rsp_read_cfg_paid} === {status, mask, write_cfg, read_cfg}),
              "held typed proof differs from expected scope/result");
    endtask

    task automatic expect_counts(input int seeds, writes, paid_writes, read_configs,
                                 input int paid_read_configs, host, activ);
        check(boot_takes == 1 && seed_takes == seeds && write_takes == writes && write_pays == paid_writes
            && rcfg_takes == read_configs && rcfg_pays == paid_read_configs &&
            reports == host && activations == activ, "unexpected actual transfers");
    endtask

    // Sample settled pins once before each actual shared clock edge.
    event sample_edge;
    always @(sample_edge) begin
        cfg_t wc, rc;
        write_t wr;
        report_t report;
        bit wcfg_fire, wcfg_rsp_fire, rcfg_fire, rcfg_rsp_fire, wr_fire, wr_rsp_fire;
        bit seeding, booting, reporting;
        if (!reset) begin
            wc = {wr_cfg_enable, wr_cfg_allow_read, wr_cfg_allow_write, wr_cfg_window_base,
                  wr_cfg_window_end, wr_cfg_tag};
            rc = {rd_cfg_enable, rd_cfg_allow_read, rd_cfg_allow_write, rd_cfg_window_base,
                  rd_cfg_window_end, rd_cfg_tag};
            wr = {wr_req_op, wr_req_beat, wr_req_tag, wr_req_data, wr_req_strobe};
            report = {boot_rsp_epoch, boot_rsp_status, boot_rsp_paid_mask,
                      boot_rsp_write_cfg_paid, boot_rsp_read_cfg_paid};
            if (wcfg_held)
                check(wr_cfg_valid && (wc === last_wcfg), "old stalled write cfg was withdrawn/changed");
            if (rcfg_held)
                check(rd_cfg_valid && (rc === last_rcfg), "old stalled read cfg was withdrawn/changed");
            if (write_held)
                check(wr_req_valid && (wr === last_write), "old stalled WRITE was withdrawn/changed");
            if (report_held)
                check(boot_rsp_valid && (report === last_report), "old held boot proof was rewritten");

            booting = boot_valid && boot_ready;
            seeding = seed_valid && seed_ready;
            wcfg_fire = wr_cfg_valid && wr_cfg_ready;
            wcfg_rsp_fire = wr_cfg_rsp_valid && wr_cfg_rsp_ready;
            rcfg_fire = rd_cfg_valid && rd_cfg_ready;
            rcfg_rsp_fire = rd_cfg_rsp_valid && rd_cfg_rsp_ready;
            wr_fire = wr_req_valid && wr_req_ready;
            wr_rsp_fire = wr_rsp_valid && wr_rsp_ready;
            reporting = boot_rsp_valid && boot_rsp_ready;

            if (wr_cfg_valid)
                check(boot_takes == 1 && wcfg_takes == 0 &&
                    (wc === {3'b101, BASE, LIMIT, WCFG}), "write-only request needs prior boot");
            if (rd_cfg_valid)
                check(wr_granted && actual_mask == 4'hf && write_pays == 4 && rcfg_takes == 0 &&
                    (rc === {3'b110, BASE, LIMIT, RCFG}), "read-only cfg needs four older successful paid writes");
            if (wr_req_valid) begin
                check(wr_granted && write_takes < seed_takes && write_takes == write_pays,
                    "WRITE must own an earlier immutable input and installed writer grant");
                check(wr === {2'd1, (BASE_BEAT + 25'(accepted_index[write_takes])),
                    (WTAG + 8'(accepted_index[write_takes])), accepted_data[write_takes], {64{1'b1}}},
                    "offered WRITE identity/full strobe/payload differs from accepted input");
            end
            if (boot_rsp_valid) begin
                check(boot_takes == 1 && reports == 0 && (boot_rsp_epoch === accepted_boot) &&
                    (boot_rsp_paid_mask === actual_mask) && (boot_rsp_write_cfg_paid == wr_granted) &&
                    (boot_rsp_read_cfg_paid == rd_granted), "public report lost true scope or payment history");
                check(!activated, "held boot report isn't permission");
            end
            if (activate_fire)
                check(reporting && boot_rsp_status == OK && read_window_open && actual_mask == 4'hf &&
                    wr_granted && rd_granted && !independent_fault, "activation lacked exact real payments");

            if (wcfg_rsp_fire) begin
                check(wcfg_takes > wcfg_pays && wr_cfg_rsp_tag == WCFG,
                    "write cfg response paid before matching prior config");
                wr_granted = wr_cfg_rsp_status == INSTALLED;
            end
            if (rcfg_rsp_fire) begin
                check(rcfg_takes > rcfg_pays && rd_cfg_rsp_tag == RCFG,
                    "read cfg response paid before matching prior config");
                rd_granted = rd_cfg_rsp_status == INSTALLED;
            end
            if (wr_rsp_fire) begin
                check(write_takes > write_pays && wr_rsp_op == 2'd1 &&
                      wr_rsp_tag == (WTAG + 8'(accepted_index[write_pays])) &&
                      !wr_rsp_corrected && wr_rsp_data == 0 && wr_rsp_error == (wr_rsp_status != W_OK),
                    "an unattributable or noncanonical lower reply touched credit");
                if (wr_rsp_status == W_OK)
                    actual_mask[accepted_index[write_pays][1:0]] = 1;
            end
            if (seeding) begin
                check(seed_takes < $size(accepted_data), "fixture seed history overflow");
                accepted_index[seed_takes] = seed_index;
                accepted_data[seed_takes] = seed_data;
            end
            if (booting)
                accepted_boot = boot_epoch;
            boot_takes += int'(booting);
            seed_takes += int'(seeding);
            wcfg_takes += int'(wcfg_fire);
            wcfg_pays += int'(wcfg_rsp_fire);
            rcfg_takes += int'(rcfg_fire);
            rcfg_pays += int'(rcfg_rsp_fire);
            write_takes += int'(wr_fire);
            write_pays += int'(wr_rsp_fire);
            reports += int'(reporting);
            activations += int'(activate_fire);
            wcfg_held = wr_cfg_valid && !wr_cfg_ready;
            rcfg_held = rd_cfg_valid && !rd_cfg_ready;
            write_held = wr_req_valid && !wr_req_ready;
            report_held = boot_rsp_valid && !boot_rsp_ready;
            {last_wcfg, last_rcfg, last_write, last_report} = {wc, rc, wr, report};
        end
    end

    task automatic step();
        #1;
        -> sample_edge;
        #1;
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
        {boot_takes, seed_takes, wcfg_takes, wcfg_pays, rcfg_takes, rcfg_pays,
         write_takes, write_pays, reports, activations, actual_mask, wr_granted, rd_granted,
         wcfg_held, rcfg_held, write_held, report_held} = '0;
        clk = 0;
        reset = 1;
        model_allow_open = 1;
        independent_fault = 0;
        {boot_valid, boot_epoch, seed_valid, seed_epoch, seed_index, seed_data, boot_rsp_ready} = '0;
        {wr_cfg_ready, wr_cfg_rsp_valid, wr_cfg_rsp_tag, wr_cfg_rsp_status} = '0;
        {rd_cfg_ready, rd_cfg_rsp_valid, rd_cfg_rsp_tag, rd_cfg_rsp_status} = '0;
        {wr_req_ready, wr_rsp_valid, wr_rsp_op, wr_rsp_tag, wr_rsp_data, wr_rsp_corrected,
         wr_rsp_error, wr_rsp_status} = '0;
        step();
        check(!boot_ready && !seed_ready && !boot_rsp_valid && !activate_fire && !activated &&
            !wr_cfg_valid && !rd_cfg_valid && !wr_req_valid && !read_window_open && !busy &&
            !protocol_fault && !parked, "common reset invalidated all old ownership");
        reset = 0;
        #1;
        check(!busy && !parked && !protocol_fault && !read_window_open,
            "clean reset-era reader and writer boundary");
    endtask

    task automatic begin_boot(input logic [31:0] epoch);
        boot_valid = 1;
        boot_epoch = epoch;
        #1;
        check(boot_ready && !seed_ready && !activated && !wr_cfg_valid, "fresh boot has no old authority");
        step();
        boot_valid = 0;
        #1;
        check(wr_cfg_valid && !seed_ready && !boot_rsp_valid && !read_window_open, "write-only cfg offered after boot");
    endtask

    task automatic accept_cfg(input bit read_path);
        if (read_path)
            rd_cfg_ready = 1;
        else
            wr_cfg_ready = 1;
        #1;
        check(read_path ? (rd_cfg_valid && !rd_cfg_rsp_ready) : (wr_cfg_valid && !wr_cfg_rsp_ready),
            "configuration offer cannot pre-pay its receipt");
        step();
        {wr_cfg_ready, rd_cfg_ready} = '0;
        #1;
        check(!wr_cfg_valid && !rd_cfg_valid && !boot_rsp_valid && !seed_ready,
            "accepted cfg awaits real response");
    endtask

    task automatic cfg_result(input bit read_path, input logic [1:0] status);
        if (read_path)
            {rd_cfg_rsp_valid, rd_cfg_rsp_tag, rd_cfg_rsp_status} = {1'b1, RCFG, status};
        else
            {wr_cfg_rsp_valid, wr_cfg_rsp_tag, wr_cfg_rsp_status} = {1'b1, WCFG, status};
        #1;
        check((read_path ? rd_cfg_rsp_ready : wr_cfg_rsp_ready) && !read_window_open &&
            !activated && !boot_rsp_valid, "pay exact already-owned configuration");
        step();
        {wr_cfg_rsp_valid, rd_cfg_rsp_valid} = '0;
        #1;
    endtask

    task automatic writer_ready(input logic [31:0] epoch);
        begin_boot(epoch);
        repeat (2) step();
        accept_cfg(1'b0);
        repeat (2) step();
        check(!seed_ready && !wr_req_valid, "no seed acceptance before paid write cfg");
        cfg_result(1'b0, INSTALLED);
        check(seed_ready && !read_window_open && !activated, "only writer installed");
    endtask

    task automatic offer_seed(input logic [31:0] epoch, input logic [2:0] index, input logic [7:0] salt);
        {seed_valid, seed_epoch, seed_index, seed_data} = {1'b1, epoch, index, pattern(salt)};
        #1;
        check(seed_ready && !wr_req_valid && !rd_cfg_valid, "actual seed capture before any offer");
        step();
        seed_valid = 0;
        seed_data = ~seed_data;
        #1;
    endtask

    task automatic accept_write();
        wr_req_ready = 1;
        #1;
        check(wr_req_valid && !wr_rsp_ready && !rd_cfg_valid, "old immutable WRITE acceptance isn't payment");
        step();
        wr_req_ready = 0;
        #1;
        check(!wr_req_valid && !rd_cfg_valid && !seed_ready && !boot_rsp_valid,
            "genuine WRITE debt awaits its return");
    endtask

    task automatic drive_write_reply(input logic [7:0] tag, input logic [2:0] status);
        {wr_rsp_valid, wr_rsp_op, wr_rsp_tag, wr_rsp_data, wr_rsp_corrected,
         wr_rsp_error, wr_rsp_status} = {1'b1, 2'd1, tag, 512'd0, 1'b0, (status != W_OK), status};
    endtask

    task automatic write_result(input logic [2:0] index, input logic [2:0] status);
        drive_write_reply(WTAG + 8'(index), status);
        #1;
        check(wr_rsp_ready && !rd_cfg_valid && !boot_rsp_valid, "later actual matching writer receipt");
        step();
        wr_rsp_valid = 0;
        #1;
    endtask

    task automatic good_line(input logic [31:0] epoch, input logic [2:0] index);
        offer_seed(epoch, index, (8'h39 + 8'(index) * 8'd47));
        repeat (2) step();
        accept_write();
        if (index == 3'd3) begin
            repeat (3) step();
            check(write_takes == 4 && write_pays == 3 && actual_mask == 4'h7 &&
                !rd_cfg_valid && !read_window_open && !boot_rsp_valid && !activate_fire && !activated,
                "outstanding final write cannot configure or activate the reader");
        end
        write_result(index, W_OK);
    endtask

    task automatic seed_all(input logic [31:0] epoch);
        writer_ready(epoch);
        for (int i=0; i<4; ++i)
            good_line(epoch,3'(i));
        check(rd_cfg_valid && !read_window_open && !boot_rsp_valid && !activated, "all writes precede read cfg");
        repeat (2) step();
        accept_cfg(1'b1);
    endtask

    task automatic pay_report(input bit should_activate);
        boot_rsp_ready = 1;
        #1;
        check(boot_rsp_valid && (activate_fire == should_activate) && !activated,
            "activation is exactly an eligible accepted boot report");
        step();
        boot_rsp_ready = 0;
        #1;
        check(!boot_rsp_valid && (activated == should_activate) && !boot_ready && !seed_ready,
            "activation or sealed park is permanent until coordinated reset");
    endtask

    task automatic normal(input logic [31:0] epoch, input bit hard_on_pay);
        seed_all(epoch);
        repeat (2) step();
        cfg_result(1'b1, INSTALLED);
        check(read_window_open && !boot_rsp_valid && !activated, "observe open only after paid configuration");
        step();
        expect_report(OK, 4'hf, 1'b1, 1'b1);
        repeat (3) step();
        check(!activate_fire && !activated && !boot_ready && !seed_ready, "held grant proof is not permission");
        if (hard_on_pay)
            independent_fault = 1;
        #1;
        expect_report(OK, 4'hf, 1'b1, 1'b1);
        pay_report(!hard_on_pay);
        independent_fault = 0;
        #1;
        expect_counts(4, 4, 4, 1, 1, 1, int'(!hard_on_pay));
        check(wcfg_takes == 1 && wcfg_pays == 1 && !protocol_fault && (parked == hard_on_pay),
            "late independent fault neither writes protocol history nor reopens permission");
        {boot_valid, boot_epoch, seed_valid, seed_epoch, seed_index, seed_data} =
            {1'b1, RESTART, 1'b1, RESTART, 3'd0, pattern(8'h55)};
        repeat (2) step();
        check(!boot_ready && !seed_ready && !wr_cfg_valid && !rd_cfg_valid && !wr_req_valid &&
            !boot_rsp_valid && (activated != hard_on_pay), "one-shot owner cannot be reused");
    endtask

    task automatic bad_seed(input bit wrong_epoch);
        start_case(wrong_epoch ? "wrong full seed epoch" : "out-of-range seed index sharing low bits");
        writer_ready(EPOCH);
        if (wrong_epoch)
            good_line(EPOCH, 3'd0);
        offer_seed(wrong_epoch ? (EPOCH ^ 32'h8000_0000) : EPOCH,
            wrong_epoch ? 3'd1 : 3'd4, 8'h31);
        expect_report(BAD_SEED, wrong_epoch ? 4'h1 : 4'h0, 1'b1, 1'b0);
        repeat (2) step();
        check(!wr_req_valid && !rd_cfg_valid && !protocol_fault, "bad seed typed local rejection, not actual write");
        pay_report(1'b0);
        expect_counts(wrong_epoch ? 2 : 1, int'(wrong_epoch), int'(wrong_epoch), 0, 0, 1, 0);
    endtask

    task automatic failed_write(input bit media);
        start_case(media ? "matched final media error retains first three payments" : "matched writer policy denial");
        writer_ready(EPOCH);
        if (media)
            for (int i=0; i<3; ++i)
                good_line(EPOCH,3'(i));
        offer_seed(EPOCH, media ? 3'd3 : 3'd0, 8'hef);
        accept_write();
        write_result(media ? 3'd3 : 3'd0, media ? W_MEDIA : W_DENIED);
        expect_report(media ? WRITE_MEDIA : WRITE_DENIED, media ? 4'h7 : 4'h0, 1'b1, 1'b0);
        repeat (2) step();
        check(!rd_cfg_valid && !read_window_open && !protocol_fault, "known writer failure isn't a read grant");
        pay_report(1'b0);
        expect_counts(media ? 4 : 1, media ? 4 : 1, media ? 4 : 1, 0, 0, 1, 0);
    endtask

    task automatic cfg_denied(input bit read_path);
        start_case(read_path ? "paid read cfg denial" : "paid write cfg denial");
        if (read_path)
            seed_all(EPOCH);
        else begin
            begin_boot(EPOCH);
            accept_cfg(1'b0);
        end
        cfg_result(read_path, read_path ? BAD_PERMISSION : BAD_WINDOW);
        expect_report(read_path ? READ_CFG_DENIED : WRITE_CFG_DENIED, read_path ? 4'hf : 4'h0, read_path, 1'b0);
        repeat (2) step();
        check(!read_window_open && !protocol_fault && !seed_ready, "denied cfg is typed and opens no authority");
        pay_report(1'b0);
        expect_counts(read_path ? 4 : 0, read_path ? 4 : 0, read_path ? 4 : 0,
            int'(read_path), int'(read_path), 1, 0);
        check(wcfg_takes == 1 && wcfg_pays == 1, "a known cfg denial still consumed an attributed response");
    endtask

    task automatic early_cfg();
        start_case("premature exact cfg reply cannot requalify while old offer drains");
        begin_boot(EPOCH);
        step();
        {wr_cfg_rsp_valid, wr_cfg_rsp_tag, wr_cfg_rsp_status} = {1'b1, WCFG, INSTALLED};
        #1;
        check(wr_cfg_valid && !wr_cfg_rsp_ready && protocol_fault && parked, "early exact echo cannot spend cfg");
        step();
        accept_cfg(1'b0);
        repeat (3) step();
        check(!wr_cfg_rsp_ready && !boot_rsp_valid && !seed_ready && protocol_fault && busy,
            "previously refused held cfg remains uncredited after old real take");
        expect_counts(0, 0, 0, 0, 0, 0, 0);
        check(wcfg_takes == 1 && wcfg_pays == 0, "only genuine old cfg request transferred");
    endtask

    task automatic foreign_write();
        start_case("wrong full writer tag cannot pay already owed write");
        writer_ready(EPOCH);
        offer_seed(EPOCH, 3'd0, 8'h4d);
        accept_write();
        drive_write_reply(WTAG ^ 8'h80, W_OK);
        #1;
        check(!wr_rsp_ready && protocol_fault && parked && !boot_rsp_valid, "wrong high tag bit isn't a payment");
        step();
        // Adversarial later pin change is not permission to reuse the refused head.
        drive_write_reply(WTAG, W_OK);
        repeat (2) step();
        check(!wr_rsp_ready && !rd_cfg_valid && !boot_rsp_valid && busy, "forged then corrected pins cannot pay");
        expect_counts(1, 1, 0, 0, 0, 0, 0);
    endtask

    task automatic faulted_write();
        start_case("independent fault after old WRITE is exposed, still exact settled prefix");
        writer_ready(EPOCH);
        offer_seed(EPOCH, 3'd0, 8'h5a);
        step();
        independent_fault = 1;
        #1;
        check(wr_req_valid && !seed_ready && !protocol_fault && parked, "late hard transport retained old offer");
        repeat (2) step();
        accept_write();
        write_result(3'd0, W_OK);
        expect_report(TRANSPORT, 4'h1, 1'b1, 1'b0);
        pay_report(1'b0);
        expect_counts(1, 1, 1, 0, 0, 1, 0);
    endtask

    task automatic no_live_window();
        start_case("paid installed report but no actual registered open");
        seed_all(EPOCH);
        model_allow_open = 0;
        cfg_result(1'b1, INSTALLED);
        check(!read_window_open && !boot_rsp_valid && !activated && protocol_fault,
            "naked installed reply without subsequent live open cannot authorize");
        step();
        expect_report(PROTOCOL, 4'hf, 1'b1, 1'b1);
        pay_report(1'b0);
        expect_counts(4, 4, 4, 1, 1, 1, 0);
    endtask

    task automatic foreign_read_cfg();
        start_case("wrong read cfg identity after four real writes");
        seed_all(EPOCH);
        {rd_cfg_rsp_valid, rd_cfg_rsp_tag, rd_cfg_rsp_status} = {1'b1, (RCFG ^ 8'h80), INSTALLED};
        #1;
        check(!rd_cfg_rsp_ready && protocol_fault && parked && !read_window_open, "foreign read cfg cannot pay");
        step();
        rd_cfg_rsp_tag = RCFG;
        repeat (2) step();
        check(!rd_cfg_rsp_ready && !read_window_open && !boot_rsp_valid && busy,
            "later exact config pins do not repair stale owner");
        expect_counts(4, 4, 4, 1, 0, 0, 0);
    endtask

    initial begin
        checks = 0;
        cases = 0;
        start_case("four writes, independent cfg and held activation");
        normal(EPOCH, 1'b0);
        bad_seed(1'b0);
        bad_seed(1'b1);
        failed_write(1'b1);
        failed_write(1'b0);
        cfg_denied(1'b0);
        cfg_denied(1'b1);
        early_cfg();
        foreign_write();
        faulted_write();
        start_case("independent current fault at actual held boot-report payment");
        normal(EPOCH, 1'b1);
        no_live_window();
        foreign_read_cfg();
        start_case("common reset after real old read cfg debt");
        normal(RESTART, 1'b0);
        $display("PASS p165_descriptor_media_seed_owner checks=%0d scenarios=%0d", checks, cases);
        $finish;
    end
endmodule
