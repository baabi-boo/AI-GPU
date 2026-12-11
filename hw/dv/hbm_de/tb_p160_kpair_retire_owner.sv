// SPDX-License-Identifier: Apache-2.0

// Pin-level ownership oracle. The Kpair, ACK, mirror, and LD pins below
// are modeled inputs; this fixture does not instantiate stock storage/TCU.
module tb_p160_kpair_retire_owner #(
    parameter bit REQUIRE_RESULT_WRITE_ORIGIN = 1'b0
);
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;
    import VX_dxa_v2_tmem_shared_ports_pkg::*;

    logic clk, reset, published, route_protocol_fault, tile_protocol_fault, begin_fire;
    logic [31:0] published_epoch, begin_epoch, tile_epoch, read_cmd_epoch;
    logic [7:0] begin_desc_id, begin_import_tag, tile_desc_id, read_cmd_desc_id;
    logic tile_terminal_allow, tile_valid, tile_array_paid;
    logic [1:0] tile_status, tile_ld_paid, tile_ld_ecc_ce, tile_ld_ecc_ue, tile_uop_paid;
    logic [3:0][3:0][31:0] tile_data;
    tcu_v2_fp_flags_t tile_flags;
    tmem_status_e [1:0] tile_ld_status;
    logic st_req_ready, st_terminal_allow, st_ack_valid, write_rsp_ready;
    tile_store_ack_t st_ack;
    tile_full_commit_t full_write_commit;
    tile_commit_origin_t full_write_origin;
    logic [7:0] begin_result_store_tag;
    logic [127:0] begin_used_store_classes, begin_used_load_classes;
    logic read_cmd_valid, ld_ready, ld_terminal_allow, ld_rsp_valid, read_rsp_ready;
    tile_load_rsp_t ld_rsp;

    wire begin_ready, tile_ready, st_req_valid, st_ack_ready, write_rsp_valid;
    wire write_rsp_tile_paid, write_rsp_tile_array_paid, write_rsp_st_paid, write_retired, result_access;
    wire [31:0] write_rsp_epoch, read_rsp_epoch;
    wire [7:0] write_rsp_desc_id, read_rsp_desc_id, write_rsp_write_mask, read_rsp_ld_lane_mask;
    wire [1:0] write_rsp_status, write_rsp_tile_status, write_rsp_tile_ld_paid;
    wire [1:0] write_rsp_tile_ld_ecc_ce, write_rsp_tile_ld_ecc_ue, write_rsp_tile_uop_paid, read_rsp_status;
    wire tcu_v2_fp_flags_t write_rsp_tile_flags;
    wire tmem_status_e [1:0] write_rsp_tile_ld_status;
    wire tmem_status_e write_rsp_st_status, read_rsp_ld_status;
    wire tile_store_t st_req;
    wire tile_load_t ld_req;
    wire read_cmd_ready, ld_valid, ld_rsp_ready, read_rsp_valid, read_rsp_ld_paid;
    wire read_rsp_ld_ecc_ce, read_rsp_ld_ecc_ue, busy, parked, protocol_fault;
    wire [7:0][63:0] read_rsp_data;

    localparam logic [31:0] EPOCH = 32'h83d1_65c2;
    localparam logic [7:0] DESC = 8'hbb, IMPORT_TAG = 8'h23, ST_TAG = 8'h63, LD_TAG = 8'hfb;
    localparam logic [4:0] WARP = 5'd2;
    localparam logic [3:0][3:0][31:0] TILE = {
        32'h17, 32'hffff_ffef, 32'h13, 32'hffff_fff3,
        32'hffff_fff5, 32'h0a, 32'hffff_fff9, 32'h06,
        32'h05, 32'hffff_fffc, 32'h03, 32'hffff_fffe,
        32'hffff_ffff, 32'h00, 32'h09, 32'hffff_fff8
    };
    // Literal packing oracle independent of the DUT's row/column loops.
    localparam logic [7:0][63:0] WORDS = {
        64'h00000017_ffffffef, 64'h00000013_fffffff3,
        64'hfffffff5_0000000a, 64'hfffffff9_00000006,
        64'h00000005_fffffffc, 64'h00000003_fffffffe,
        64'hffffffff_00000000, 64'h00000009_fffffff8
    };
    int unsigned checks, cases;
    int unsigned begins, tiles, stores, acks, writes, read_cmds, loads, ld_pays, reads;
    string label_q;
    wire terminal_take=1'b0;
    wire [31:0] terminal_epoch=32'b0;
    wire terminal_ready;
    wire unused_terminal_ready=&{1'b0,terminal_ready};
    VX_dxa_v2_tmem_i32_kpair_retire_owner #(
        .REQUIRE_RESULT_WRITE_ORIGIN(REQUIRE_RESULT_WRITE_ORIGIN)
    ) dut (.*);

    always_ff @(posedge clk) begin
        if (reset) begin
            begins <= 0; tiles <= 0; stores <= 0; acks <= 0; writes <= 0;
            read_cmds <= 0; loads <= 0; ld_pays <= 0; reads <= 0;
        end else begin
            if (begin_fire && begin_ready) begins <= begins + 1;
            if (tile_valid && tile_ready) tiles <= tiles + 1;
            if (st_req_valid && st_req_ready) stores <= stores + 1;
            if (st_ack_valid && st_ack_ready) acks <= acks + 1;
            if (write_rsp_valid && write_rsp_ready) writes <= writes + 1;
            if (read_cmd_valid && read_cmd_ready) read_cmds <= read_cmds + 1;
            if (ld_valid && ld_ready) loads <= loads + 1;
            if (ld_rsp_valid && ld_rsp_ready) ld_pays <= ld_pays + 1;
            if (read_rsp_valid && read_rsp_ready) reads <= reads + 1;
        end
    end

    task automatic ck(input logic ok, input string why);
        ++checks;
        if (ok !== 1'b1) $fatal(1, "P160 %s check %0d: %s", label_q, checks, why);
    endtask
    task automatic tick;
        #1; clk = 1;
        #1; clk = 0;
        #1;
    endtask
    task automatic init(input string label_text);
        label_q = label_text;
        ++cases;
        reset = 1; published = 0; published_epoch = EPOCH;
        route_protocol_fault = 0; tile_protocol_fault = 0;
        begin_fire = 0; begin_epoch = EPOCH; begin_desc_id = DESC; begin_import_tag = IMPORT_TAG;
        tile_terminal_allow = 1; tile_valid = 0;
        tile_epoch = EPOCH; tile_desc_id = DESC; tile_status = 0;
        tile_data = TILE; tile_flags = '0; tile_ld_paid = 2'b11;
        tile_ld_status = '{default: TMEM_STATUS_OK};
        tile_ld_ecc_ce = 0; tile_ld_ecc_ue = 0; tile_uop_paid = 2'b11; tile_array_paid = 1;
        st_req_ready = 0; st_terminal_allow = 1; st_ack_valid = 0;
        st_ack = '{tag: ST_TAG, warp_id: WARP, status: TMEM_STATUS_OK};
        full_write_commit = '0; full_write_origin = '0; write_rsp_ready = 0;
        begin_result_store_tag = ST_TAG;
        begin_used_store_classes = '0;
        begin_used_load_classes = '0;
        begin_used_store_classes[IMPORT_TAG[6:0]] = 1'b1;
        read_cmd_valid = 0; read_cmd_epoch = EPOCH; read_cmd_desc_id = DESC;
        ld_ready = 0; ld_terminal_allow = 1; ld_rsp_valid = 0;
        ld_rsp = '{tag: LD_TAG, warp_id: WARP, status: TMEM_STATUS_OK, data: WORDS,
                   lane_mask: 8'hff, last: 1'b1, ecc_ce: 1'b0, ecc_ue: 1'b0};
        read_rsp_ready = 0;
        tick();
        ck(!begin_ready && !busy && !parked && !protocol_fault && !write_retired
           && !result_access && !write_rsp_valid && !read_rsp_valid, "invalid reset state");
        reset = 0;
        #1;
    endtask

    task automatic claim;
        ck(!begin_ready && !busy, "no real publication yet");
        published = 1;
        begin_epoch = EPOCH ^ 32'h8000_0000;
        #1;
        ck(!begin_ready && !protocol_fault, "known foreign launch epoch was not a clean refusal");
        begin_epoch = EPOCH;
        begin_fire = 1;
        #1;
        ck(begin_ready && !tile_ready && !st_req_valid, "joint launch did not precede debt");
        tick();
        begin_fire = 0;
        #1;
        ck(begins == 1 && busy && !begin_ready && !st_req_valid && !read_cmd_ready,
           "no exact registered compute debt");
    endtask
    task automatic take_tile;
        ck(tile_valid && tile_ready && !st_req_valid && !write_rsp_valid, "missing exact tile pay");
        tick();
        tile_valid = 0;
        tile_data = '0; // No path from idle raw data pins to a booked store.
        #1;
        ck(tiles == 1, "tile debt did not pay once");
    endtask
    task automatic good_tile(input bit stall);
        claim();
        tile_terminal_allow = !stall;
        tile_valid = 1;
        #1;
        if (stall) begin
            repeat (2) begin
                ck(!tile_ready && tiles == 0 && !st_req_valid && !protocol_fault,
                   "merely offered tile was used or refused");
                tick();
            end
            tile_terminal_allow = 1;
            #1;
        end
        take_tile();
    endtask
    task automatic check_store;
        ck(st_req_valid && st_req === tile_store_t'{tag: ST_TAG, region_id: TMEM_REGION_ID_W'(1), warp_id: WARP,
           row_base: TMEM_ROW_W'(4), col_base: '0, num_rows: 8'd1, num_cols: 10'd8,
           col_major: 1'b0, cell32_mode: 1'b0, data: WORDS, byte_en: '1, last: 1'b1},
           "store changed original tag, row4 shape, or signed word pairing");
    endtask
    task automatic take_store;
        check_store();
        st_req_ready = 1;
        tick();
        st_req_ready = 0;
        #1;
        ck(stores == 1 && !st_req_valid && !write_rsp_valid && !result_access, "wrong store ownership");
    endtask
    task automatic mirror(input logic [7:0] mask);
        full_write_commit = '{valid: {24'd0, mask}, addr: {8{10'd32}}, data: WORDS};
        if (REQUIRE_RESULT_WRITE_ORIGIN) begin
            full_write_origin.valid = {24'd0,mask};
            full_write_origin.token = {8{{WARP,ST_TAG}}};
        end
        tick();
        full_write_commit.valid = '0;
        full_write_origin = '0;
        #1;
    endtask
    task automatic take_ack;
        ck(st_ack_valid && st_ack_ready && !write_rsp_valid && !result_access, "old matching ACK could not pay");
        tick();
        st_ack_valid = 0;
        #1;
        ck(acks == 1, "ACK did not pay once");
    endtask

    task automatic write_wait(input logic [1:0] status, input bit st_paid, input tmem_status_e st_status,
                              input logic [7:0] mask);
        ck(write_rsp_valid && write_rsp_epoch == EPOCH && write_rsp_desc_id == DESC
           && write_rsp_status == status && write_rsp_st_paid == st_paid && write_rsp_st_status == st_status
           && write_rsp_write_mask == mask && writes == 0 && !write_retired && !result_access
           && !read_cmd_ready && !ld_valid, "held write result changed or authorized an early load");
        ck(write_rsp_tile_paid && {
            write_rsp_tile_status, write_rsp_tile_flags, write_rsp_tile_ld_paid, write_rsp_tile_ld_status,
            write_rsp_tile_ld_ecc_ce, write_rsp_tile_ld_ecc_ue, write_rsp_tile_uop_paid, write_rsp_tile_array_paid
        } === {tile_status, tile_flags, tile_ld_paid, tile_ld_status,
               tile_ld_ecc_ce, tile_ld_ecc_ue, tile_uop_paid, tile_array_paid},
           "original Kpair vector or flags were altered or collapsed");
    endtask
    task automatic pay_write(input bit good);
        write_rsp_ready = 1;
        #1;
        ck(write_rsp_valid && !read_cmd_ready && !ld_valid && !write_retired,
           "read shared the prior write payment edge");
        tick();
        write_rsp_ready = 0;
        #1;
        ck(writes == 1 && !write_rsp_valid && !ld_valid && read_cmds == 0
           && write_retired == good && result_access == good, "wrong publication after actual write pay");
    endtask
    task automatic good_store(input bit stall_ack);
        take_store();
        st_terminal_allow = !stall_ack;
        st_ack_valid = 1;
        #1;
        if (stall_ack) begin
            ck(!st_ack_ready && !protocol_fault && !write_rsp_valid, "matching held ACK faulted");
            tick();
            st_terminal_allow = 1;
            #1;
        end
        take_ack(); // Deliberately pay ACK before any bank evidence.
        ck(!write_rsp_valid && !read_cmd_ready && !ld_valid, "naked ACK yielded success");
        mirror(8'h7f);
        ck(!write_rsp_valid && !read_cmd_ready && !ld_valid, "partial mirror mask yielded success");
        mirror(8'h80);
    endtask

    task automatic take_read_cmd;
        ck(read_cmd_valid && read_cmd_ready && writes == 1 && write_retired && result_access && !ld_valid,
           "missing separately authorized read request");
        tick();
        read_cmd_valid = 0;
        #1;
        ck(read_cmds == 1 && !read_cmd_ready && ld_valid && !ld_rsp_ready,
           "wrong registered read offer");
    endtask
    task automatic check_load;
        ck(ld_valid && ld_req === tile_load_t'{tag: LD_TAG, row: TMEM_ROW_W'(4), col: '0},
           "result LD was not the distinct row4 request");
    endtask
    task automatic take_load;
        check_load();
        ld_ready = 1;
        tick();
        ld_ready = 0;
        #1;
        ck(loads == 1 && !ld_valid && !read_rsp_valid, "unpaid result LD completed");
    endtask
    task automatic take_ld;
        ck(ld_rsp_valid && ld_rsp_ready && !read_rsp_valid, "old exact result LD could not pay");
        tick();
        ld_rsp_valid = 0;
        ld_rsp.data = '1;
        #1;
        ck(ld_pays == 1, "result LD paid other than once");
    endtask
    task automatic read_wait(input logic [1:0] status);
        ck(read_rsp_valid && read_rsp_epoch == EPOCH && read_rsp_desc_id == DESC
           && read_rsp_status == status && read_rsp_ld_paid && read_rsp_ld_status == ld_rsp.status
           && read_rsp_ld_lane_mask == ld_rsp.lane_mask && read_rsp_ld_ecc_ce == ld_rsp.ecc_ce
           && read_rsp_ld_ecc_ue == ld_rsp.ecc_ue && write_retired && !read_cmd_ready
           && read_rsp_data === (status == 0 ? WORDS : 512'd0),
           "held read lost actual debt, exact data, or failure type");
    endtask
    task automatic pay_read;
        read_rsp_ready = 1;
        tick();
        read_rsp_ready = 0;
        #1;
        ck(reads == 1 && !read_rsp_valid && !read_cmd_ready && !busy && write_retired,
           "old read result did not retire one-shot");
    endtask

    task automatic malformed(input int k);
        init($sformatf("missing or malformed original Kpair evidence %0d", k));
        claim();
        case (k)
            0: tile_ld_paid = 2'b01;
            1: tile_ld_paid = 2'b10;
            2: tile_uop_paid = 2'b01;
            3: tile_uop_paid = 2'b10;
            4: tile_array_paid = 0;
            default: tile_flags = '1;
        endcase
        tile_valid = 1;
        #1;
        ck(protocol_fault && tile_ready && !st_req_valid, "malformed matching result did not close fresh ST");
        take_tile();
        write_wait(3, 1'b0, TMEM_STATUS_OK, 0);
        ck(stores == 0 && acks == 0 && parked && protocol_fault, "malformed vector acquired a store");
        pay_write(1'b0);
    endtask
    task automatic operand_failure(input bit allocation_failed);
        init(allocation_failed ? "typed upper operand NOT_ALLOCED" : "typed upper operand UE");
        claim();
        tile_status = 1; tile_data = '0; tile_uop_paid = 0; tile_array_paid = 0;
        tile_ld_status[1] = allocation_failed ? TMEM_STATUS_NOT_ALLOCED : TMEM_STATUS_ECC_UE;
        tile_ld_ecc_ue[1] = !allocation_failed;
        tile_valid = 1;
        #1;
        take_tile();
        write_wait(1, 1'b0, TMEM_STATUS_OK, 0);
        ck(!protocol_fault && parked && stores == 0 && acks == 0, "typed operand failure changed class");
        pay_write(1'b0);
    endtask
    task automatic foreign_epoch;
        init("foreign result epoch, otherwise exact complete tile");
        claim();
        tile_epoch ^= 32'h8000_0000;
        tile_valid = 1;
        #1;
        ck(!tile_ready && protocol_fault, "matching descriptor borrowed a different epoch");
        tick();
        tile_epoch = EPOCH; // Adversarial mutation of a refused, still-held head.
        #1;
        ck(!tile_ready && tiles == 0 && stores == 0 && busy && parked && !write_rsp_valid,
           "refused foreign epoch aged into a receipt");
        tick();
    endtask
    task automatic store_failure;
        init("modeled paid result store NOT_ALLOCED");
        good_tile(1'b0);
        take_store();
        st_ack.status = TMEM_STATUS_NOT_ALLOCED;
        st_ack_valid = 1;
        #1;
        take_ack();
        write_wait(2, 1'b1, TMEM_STATUS_NOT_ALLOCED, 0);
        ck(!protocol_fault && parked, "typed failed ST was manufactured into a route fault");
        pay_write(1'b0);
    endtask
    task automatic foreign_ack;
        init("earlier import tag cannot pay row4 store");
        good_tile(1'b0);
        take_store();
        st_ack.tag = IMPORT_TAG;
        st_ack_valid = 1;
        #1;
        ck(!st_ack_ready && protocol_fault, "old import ACK paid destination debt");
        tick();
        st_ack.tag = ST_TAG; // Same refused head cannot requalify.
        #1;
        ck(!st_ack_ready, "foreign ACK aged into matching ownership");
        mirror(8'hff);
        ck(stores == 1 && acks == 0 && busy && parked && !write_rsp_valid, "mirrors canceled unpaid ACK");
    endtask
    task automatic late_store;
        init("held destination store survives independent late fault");
        good_tile(1'b0);
        check_store();
        tick();
        route_protocol_fault = 1;
        #1;
        ck(protocol_fault && parked, "late fault on sampled store was hidden");
        take_store();
        st_ack_valid = 1;
        #1;
        take_ack();
        mirror(8'h7f);
        ck(!write_rsp_valid && acks == 1, "fault canceled still owed mirror");
        mirror(8'h80);
        write_wait(3, 1'b1, TMEM_STATUS_OK, 8'hff);
        pay_write(1'b0);
    endtask

    // Closed, local, one-shot read. 'Which' is a fixture choice, never a DUT pin.
    task automatic read_cases(input int which);
        init($sformatf("read or write publication order, scenario %0d", which));
        good_tile(1'b1);
        good_store(1'b1);
        read_cmd_valid = 1; // The exact read is held across the write pay edge.
        repeat (2) begin
            #1;
            write_wait(0, 1'b1, TMEM_STATUS_OK, 8'hff);
            ck(!protocol_fault && read_cmds == 0 && loads == 0, "read ran under a held write report");
            tick();
        end
        if (which == 3) begin
            tile_protocol_fault = 1;
            #1;
            write_wait(0, 1'b1, TMEM_STATUS_OK, 8'hff);
            ck(protocol_fault && parked, "late fault was not applied to the permission fence");
            tick();
            write_wait(0, 1'b1, TMEM_STATUS_OK, 8'hff);
            pay_write(1'b0);
        end else begin
            pay_write(1'b1);
            take_read_cmd();
            if (which == 4) begin
                check_load();
                tick(); // Actual LD offer sampled with READY low.
                published = 0;
                #1;
                ck(protocol_fault && write_retired && !result_access, "late fault/scope loss erased history or grant");
            end
            take_load();
            if (which == 5) ld_rsp.warp_id = WARP ^ 5'd1;
            if (which == 1) ld_rsp.data[2] ^= 64'd1;
            if (which == 2) begin
                ld_rsp.status = TMEM_STATUS_ECC_UE;
                ld_rsp.ecc_ue = 1;
            end
            ld_terminal_allow = 0;
            ld_rsp_valid = 1;
            #1;
            ck(!ld_rsp_ready && !read_rsp_valid && ld_pays == 0
               && protocol_fault == ((which == 4) || (which == 5)), "held raw LD was misclassified");
            tick();
            ld_terminal_allow = 1;
            #1;
            if (which == 5) begin
                ck(!ld_rsp_ready && protocol_fault, "wrong warp paid result LD");
                tick();
                ld_rsp.warp_id = WARP;
                #1;
                ck(!ld_rsp_ready && ld_pays == 0 && !read_rsp_valid && parked && busy,
                   "wrong held warp requalified upon mutation");
                tick();
            end else begin
                take_ld();
                read_wait(which == 4 ? 2'd3 : (which == 1 ? 2'd2 : (which == 2 ? 2'd1 : 2'd0)));
                ck(protocol_fault == (which == 4) && parked == (which != 0),
                   "mismatch/error did not remain a distinct paid read type");
                tick();
                read_wait(which == 4 ? 2'd3 : (which == 1 ? 2'd2 : (which == 2 ? 2'd1 : 2'd0)));
                pay_read();
            end
        end
    endtask

    task automatic stale_result_origin(input int kind);
        init("fresh tile with otherwise exact retired or unowned bank evidence");
        good_tile(1'b0);
        take_store();
        st_ack_valid=1; #1; take_ack();
        full_write_commit = '{valid:32'h1, addr:{8{10'd32}}, data:WORDS};
        full_write_origin.valid[0]=1;
        full_write_origin.token[0]={WARP,ST_TAG};
        case(kind)
            0: full_write_origin.token[0]={WARP,IMPORT_TAG};
            1: full_write_origin.valid[0]=0;
            2: full_write_origin.conflict[0]=1;
            default: full_write_commit.valid[0]=0;
        endcase
        #1;
        ck(protocol_fault && !write_rsp_valid && !result_access,
           "wrong/missing/conflicting/orphan provenance cannot credit an actual result");
        tick();
        full_write_commit='0;full_write_origin='0;
        mirror(8'hfe);
        ck(!write_rsp_valid && protocol_fault && !result_access,
           "foreign bank pulse never fills the genuine bank mask");
        mirror(8'h01);
        write_wait(2'd3,1'b1,TMEM_STATUS_OK,8'hff);
        pay_write(1'b0);
    endtask

    task automatic bad_tag_class(input int which);
        init("reject new job with old or live read/write tag class");
        published=1;
        if(which==0) begin_used_store_classes[ST_TAG[6:0]]=1;
        else if(which==1) begin_result_store_tag=IMPORT_TAG ^ 8'h80;
        else begin_used_load_classes[LD_TAG[6:0]]=1;
        #1;
        ck(!begin_ready && !busy && !protocol_fault && !st_req_valid,
           "known aliased request is not eligible");
        begin_fire=1;tick();begin_fire=0;
        ck(protocol_fault && begins==0 && !tile_ready && !st_req_valid,
           "fabricated acknowledgement cannot book stale tag debt");
    endtask

    initial begin
        clk = 0;
        checks = 0;
        cases = 0;
        for (int i = 0; i < 6; ++i) malformed(i);
        operand_failure(1'b0);
        operand_failure(1'b1);
        foreign_epoch();
        store_failure();
        foreign_ack();
        late_store();
        for (int i = 0; i < 6; ++i) read_cases(i);
        if (REQUIRE_RESULT_WRITE_ORIGIN) begin
            for (int i=0;i<4;++i) stale_result_origin(i);
            for (int i=0;i<3;++i) bad_tag_class(i);
        end
        ck(cases == (REQUIRE_RESULT_WRITE_ORIGIN ? 25 : 18), "scenario roster changed");
        $display("PASS p160_kpair_retire_owner checks=%0d scenarios=%0d", checks, cases);
        $finish;
    end
endmodule
