// SPDX-License-Identifier: Apache-2.0

// The two owners and the shared router are RTL under test. Upstream codec,
// compute, and downstream TMEM are modeled typed pins, not a mounted datapath.
`define P146_STORE_PINS(SLOT) \
        .st_req_valid          (owner_st_valid[SLOT]), \
        .st_req_ready          (owner_st_ready[SLOT]), \
        .st_req_tag            (owner_st[SLOT].tag), \
        .st_req_region_id      (owner_st[SLOT].region_id), \
        .st_req_warp_id        (owner_st[SLOT].warp_id), \
        .st_req_row_base       (owner_st[SLOT].row_base), \
        .st_req_col_base       (owner_st[SLOT].col_base), \
        .st_req_num_rows       (owner_st[SLOT].num_rows), \
        .st_req_num_cols       (owner_st[SLOT].num_cols), \
        .st_req_col_major      (owner_st[SLOT].col_major), \
        .st_req_cell32_mode    (owner_st[SLOT].cell32_mode), \
        .st_req_data           (owner_st[SLOT].data), \
        .st_req_be             (owner_st[SLOT].byte_en), \
        .st_req_last           (owner_st[SLOT].last), \
        .st_ack_valid          (owner_st_ack_valid[SLOT]), \
        .st_ack_ready          (owner_st_ack_ready[SLOT]), \
        .st_ack_tag            (owner_st_ack[SLOT].tag), \
        .st_ack_warp_id        (owner_st_ack[SLOT].warp_id), \
        .st_ack_status         (owner_st_ack[SLOT].status), \
        .full_write_commit_valid (owner_commit[SLOT].valid), \
        .full_write_commit_addr  (owner_commit[SLOT].addr), \
        .full_write_commit_data  (owner_commit[SLOT].data)

module tb_dxa_v2_tmem_i32_tile_writeback_owner;
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;
    import VX_dxa_v2_tmem_shared_ports_pkg::*;

    // These two owners deliberately share the same numeric ST tag.
    localparam logic [7:0] SHARED_TAG = 8'hb5;
    localparam logic [7:0] HOST_TAG = 8'hc6;
    localparam logic [31:0] BODY_BYTES = 32'd73;
    logic clk, reset;

    logic old_begin, old_ready, old_record_valid, old_record_ready;
    logic [511:0] old_record;
    logic old_result_valid, old_result_ready, old_busy, old_parked, old_fault;
    logic old_tmem_paid, old_corrected;
    logic [7:0] old_result_tag, old_mask;
    logic [1:0] old_status, old_de_status;
    logic [2:0] old_gzip_status, old_raw_error;
    tmem_status_e old_tmem_status;

    logic published_q, tile_source_fault, compute_valid, forged_begin, writer_ready;
    logic tile_terminal_allow, tile_rsp_valid, tile_rsp_ready;
    logic [3:0][3:0][31:0] tile_rsp_data;
    logic result_valid, result_ready, result_tile_paid, result_tmem_paid;
    logic result_busy, result_parked, result_fault;
    logic [7:0] result_tag, result_write_mask;
    logic [1:0] result_status, result_tile_status;
    tcu_v2_fp_flags_t result_tile_flags;
    tmem_status_e result_tmem_status;

    logic [1:0] owner_st_valid, owner_st_ready, owner_st_ack_valid, owner_st_ack_ready;
    tile_store_t [1:0] owner_st;
    tile_store_ack_t [1:0] owner_st_ack;
    tile_full_commit_t [1:0] owner_commit;
    logic stock_st_valid, stock_st_ready, stock_st_ack_valid, stock_st_ack_ready;
    tile_store_t stock_st;
    tile_store_ack_t stock_st_ack;
    tile_full_commit_t stock_commit;
    logic [1:0] owner_ld_valid, owner_ld_ready, owner_ld_rsp_valid, owner_ld_rsp_ready;
    tile_load_t [1:0] owner_ld;
    tile_load_rsp_t [1:0] owner_ld_rsp;
    logic stock_ld_valid, stock_ld_ready, stock_ld_rsp_valid, stock_ld_rsp_ready;
    tile_load_t stock_ld;
    tile_load_rsp_t stock_ld_rsp;
    logic result_access, route_protocol_fault;

    wire block_new = old_fault || tile_source_fault || result_fault;
    wire published = !reset && published_q && !old_fault && !route_protocol_fault;
    wire import_retired = old_result_valid && old_result_ready && old_status == 2'd0
                       && !old_fault && !route_protocol_fault;
    wire result_retired = result_valid && result_ready && result_status == 2'd0
                       && !block_new && !route_protocol_fault;
    wire compute_ready = published && writer_ready && !tile_source_fault;
    wire compute_take = compute_valid && compute_ready;

    always_ff @(posedge clk) begin
        if (reset) published_q <= 0;
        else if (import_retired) published_q <= 1;
    end

    VX_de_gzip64_tmem_import_owner u_import (
        .clk, .reset, .begin_ready(old_ready), .begin_fire(old_begin && old_ready),
        .begin_tag(SHARED_TAG), .begin_source_bytes(BODY_BYTES), .de_protocol_fault(1'b0),
        .de_rsp_valid(old_record_valid), .de_rsp_ready(old_record_ready),
        .de_rsp_tag(SHARED_TAG), .de_rsp_status(2'd0), .de_rsp_record(old_record),
        .de_rsp_source_valid(1'b1), .de_rsp_source_status(2'd0),
        .de_rsp_source_bytes(BODY_BYTES), .de_rsp_source_prefix_corrected(1'b0),
        .de_rsp_gzip_valid(1'b1), .de_rsp_gzip_status(3'd0),
        .de_rsp_raw_error(3'd0), .de_rsp_staged_bytes(7'd64),
        .result_valid(old_result_valid), .result_ready(old_result_ready),
        .result_tag(old_result_tag), .result_status(old_status),
        .result_de_status(old_de_status), .result_gzip_status(old_gzip_status),
        .result_raw_error(old_raw_error), .result_source_prefix_corrected(old_corrected),
        .result_tmem_paid(old_tmem_paid), .result_tmem_status(old_tmem_status),
        .result_write_mask(old_mask), .busy(old_busy), .parked(old_parked),
        .protocol_fault(old_fault),
        `P146_STORE_PINS(0)
    );

    VX_dxa_v2_tmem_i32_tile_writeback_owner u_result (
        .clk, .reset, .published, .tile_protocol_fault(tile_source_fault || route_protocol_fault),
        .begin_ready(writer_ready), .begin_fire(compute_take || forged_begin), .begin_tag(SHARED_TAG),
        .tile_terminal_allow, .tile_rsp_valid, .tile_rsp_ready,
        .tile_rsp_tag(SHARED_TAG), .tile_rsp_status(2'd0), .tile_rsp_data, .tile_rsp_flags('0),
        .tile_rsp_ld_paid(1'b1), .tile_rsp_ld_status(TMEM_STATUS_OK),
        .tile_rsp_ld_ecc_ce(1'b0), .tile_rsp_ld_ecc_ue(1'b0),
        .result_valid, .result_ready, .result_tag, .result_status, .result_tile_paid,
        .result_tile_status, .result_tile_flags, .result_tmem_paid, .result_tmem_status,
        .result_write_mask, .busy(result_busy), .parked(result_parked), .protocol_fault(result_fault),
        `P146_STORE_PINS(1)
    );

    VX_dxa_v2_tmem_tile_router u_router (.*);

    int unsigned checks, cycles, scenarios;
    int unsigned stores[2], acks[2], writes[2], loads[2], reads[2], public_paid[2];
    int unsigned stock_st_count, stock_ld_count, compute_count, tile_count;

    function automatic logic [31:0] cell_bits(input int r, input int c);
        return (32'ha37e58b6 >> (r + c)) ^ (32'h4a91f000 + 32'(r * 4967 + c * 83));
    endfunction

    function automatic logic [63:0] expected_word(input int slot, input int bank);
        if (slot == 0)
            return 64'hf13778dda034c254 ^ (64'h6f34c170e0de7a9 * 64'(bank + 1));
        return {cell_bits(bank / 2, 2 * (bank % 2) + 1), cell_bits(bank / 2, 2 * (bank % 2))};
    endfunction

    task automatic ck(input logic ok, input string why);
        if (ok !== 1'b1) $fatal(1, "P146 unit scenario=%0d cycle=%0d: %s", scenarios+1, cycles, why);
        checks++;
    endtask

    task automatic tick;
        #1;
        if (!reset) begin
            if (stock_st_valid && stock_st_ready) stock_st_count++;
            if (stock_ld_valid && stock_ld_ready) stock_ld_count++;
            if (compute_take) compute_count++;
            if (tile_rsp_valid && tile_rsp_ready) tile_count++;
            if (old_result_valid && old_result_ready) public_paid[0]++;
            if (result_valid && result_ready) public_paid[1]++;
            for (int i = 0; i < 2; ++i) begin
                if (owner_st_valid[i] && owner_st_ready[i]) stores[i]++;
                if (owner_st_ack_valid[i] && owner_st_ack_ready[i]) acks[i]++;
                writes[i] += $countones(owner_commit[i].valid);
                if (owner_ld_valid[i] && owner_ld_ready[i]) loads[i]++;
                if (owner_ld_rsp_valid[i] && owner_ld_rsp_ready[i]) reads[i]++;
            end
        end
        cycles++;
        clk = 1;
        #1;
        clk = 0;
    endtask

    task automatic reset_case;
        reset = 1;
        old_begin = 0; old_record_valid = 0; old_result_ready = 0;
        for (int b = 0; b < 8; ++b) old_record[64*b +: 64] = expected_word(0, b);
        tile_source_fault = 0; compute_valid = 0; forged_begin = 0;
        tile_terminal_allow = 0; tile_rsp_valid = 0; result_ready = 0;
        for (int r = 0; r < 4; ++r)
            for (int c = 0; c < 4; ++c) tile_rsp_data[r][c] = cell_bits(r, c);
        stock_st_ready = 1; stock_st_ack_valid = 0; stock_st_ack = '0; stock_commit = '0;
        stock_ld_ready = 1; stock_ld_rsp_valid = 0; stock_ld_rsp = '0;
        owner_ld_valid = 2'b10;
        owner_ld[0] = '{tag: SHARED_TAG, row: 7'd3, col: 9'd0};
        owner_ld[1] = '{tag: HOST_TAG, row: 7'd4, col: 9'd0};
        owner_ld_rsp_ready = '0;
        for (int i = 0; i < 2; ++i) begin
            stores[i] = 0; acks[i] = 0; writes[i] = 0;
            loads[i] = 0; reads[i] = 0; public_paid[i] = 0;
        end
        stock_st_count = 0; stock_ld_count = 0; compute_count = 0; tile_count = 0;
        repeat (2) tick();
        reset = 0;
        compute_valid = 1;
        #1;
    endtask

    task automatic host_closed;
        ck(!result_access && !owner_ld_ready[1] && !owner_ld_rsp_valid[1]
            && (!stock_ld_valid || stock_ld.row == 7'd3),
            "offered read of result row reached native route before checked payment");
    endtask

    task automatic check_store(input int slot);
        ck(stock_st_valid && owner_st_valid[slot] && (stock_st === owner_st[slot])
            && stock_st.tag == SHARED_TAG && stock_st.region_id == 4'd1 && stock_st.warp_id == 5'd2
            && stock_st.row_base == (slot == 0 ? 7'd3 : 7'd4) && stock_st.col_base == 9'd0
            && stock_st.num_rows == 8'd1 && stock_st.num_cols == 10'd8
            && !stock_st.col_major && !stock_st.cell32_mode && stock_st.last
            && stock_st.byte_en == '1, "actual routed ST identity, scope, or descriptor changed");
        for (int b = 0; b < 8; ++b)
            ck(stock_st.data[b] == expected_word(slot, b), "routed byte pair not the expected word");
    endtask

    task automatic pay_ack(input int slot);
        stock_st_ack = '{tag: SHARED_TAG, warp_id: 5'd2, status: TMEM_STATUS_OK};
        stock_st_ack_valid = 1;
        #1;
        ck(stock_st_ack_ready && owner_st_ack_ready[slot]
            && owner_st_ack_valid == (slot == 0 ? 2'b01 : 2'b10)
            && (owner_st_ack[slot] === stock_st_ack), "real old ACK did not select exactly its route");
        tick();
        stock_st_ack_valid = 0;
        #1;
    endtask

    task automatic send_banks(input int slot, input logic [7:0] mask);
        stock_commit = '0;
        stock_commit.valid = {24'd0, mask};
        for (int b = 0; b < 8; ++b) begin
            if (mask[b]) begin
                stock_commit.addr[b] = slot == 0 ? 10'd24 : 10'd32;
                stock_commit.data[b] = expected_word(slot, b);
            end
        end
        #1;
        ck((owner_commit[slot] === stock_commit) && owner_commit[1-slot].valid == '0,
            "native bank payments leaked or changed");
        ck(!(slot == 0 ? old_result_valid : result_valid),
            "new bank commitment was counted before its sampled edge");
        tick();
        stock_commit = '0;
        #1;
    endtask

    task automatic route_load(input int slot);
        ck(stock_ld_valid && stock_ld_ready && owner_ld_ready[slot]
            && !owner_ld_ready[1-slot] && (stock_ld === owner_ld[slot]),
            "stock LD owned by wrong phase or wrong exact descriptor");
        tick();
        owner_ld_valid[slot] = 0;
        stock_ld_rsp = '{tag: (slot == 0 ? SHARED_TAG : HOST_TAG), warp_id: 5'd2,
            status: TMEM_STATUS_OK, data: '0, lane_mask: 8'hff, last: 1'b1, ecc_ce: 1'b0, ecc_ue: 1'b0};
        for (int b = 0; b < 8; ++b) stock_ld_rsp.data[b] = expected_word(slot, b);
        stock_ld_rsp_valid = 1;
        #1;
        ck(!stock_ld_rsp_ready && owner_ld_rsp_valid == (slot == 0 ? 2'b01 : 2'b10)
            && (owner_ld_rsp[slot] === stock_ld_rsp), "held native LD response leaked to a peer");
        tick();
        owner_ld_rsp_ready[slot] = 1;
        #1;
        ck(stock_ld_rsp_ready && (owner_ld_rsp[slot] === stock_ld_rsp),
            "matching held old LD result did not pay");
        tick();
        owner_ld_rsp_ready[slot] = 0;
        stock_ld_rsp_valid = 0;
        #1;
    endtask

    task automatic offer_import_store;
        ck(!writer_ready && !compute_ready && !owner_st_valid[1] && !result_valid, "cold result owner armed");
        host_closed();
        old_begin = 1;
        #1;
        ck(old_ready, "actual original owner could not take its first command");
        tick();
        old_begin = 0; old_record_valid = 1;
        #1;
        ck(old_record_ready && !stock_st_valid && !published, "old owner lost referred typed record");
        tick();
        old_record_valid = 0;
        #1;
        check_store(0);
    endtask

    task automatic import_then_book;
        offer_import_store();
        tick();
        send_banks(0, 8'hff);
        ck(writes[0] == 8 && !old_result_valid && !published && !compute_take,
            "old physical observations alone retired import");
        pay_ack(0);
        ck(old_result_valid && old_busy && !old_parked && old_result_tag == SHARED_TAG
            && old_status == 2'd0 && old_de_status == 2'd0 && old_gzip_status == 3'd0 && old_raw_error == 3'd0
            && !old_corrected && old_tmem_paid && old_tmem_status == TMEM_STATUS_OK && old_mask == 8'hff,
            "first held receipt not grounded in actual old owner payments");
        ck(!published && !compute_ready && !stock_st_valid, "held old success opened the next writer");
        host_closed();
        tick();
        old_result_ready = 1;
        #1;
        ck(import_retired && !compute_ready && !published && !stock_ld_valid,
            "same old public pay edge granted new authority");
        tick();
        old_result_ready = 0;
        #1;
        ck(published && compute_take && !owner_st_valid[1] && !stock_ld_valid && !tile_rsp_ready,
            "new command was not a distinct joint booking");
        tick();
        compute_valid = 0;
        owner_ld_valid[0] = 1;
        #1;
        host_closed();
        route_load(0);
        ck(!route_protocol_fault && !tile_rsp_ready && result_busy && !result_valid,
            "operand LD route changed new writer ownership");
        tile_rsp_valid = 1;
        #1;
        ck(!tile_rsp_ready && !owner_st_valid[1] && !result_valid, "private tile offer counted while held");
        tick();
        tile_terminal_allow = 1;
        #1;
        ck(tile_rsp_ready && !stock_st_valid, "true tile payment not distinct from new ST");
        tick();
        tile_rsp_valid = 0;
        tile_rsp_data = ~tile_rsp_data;
        #1;
        check_store(1);
    endtask

    task automatic expect_write_result(input bit faulted);
        ck(result_valid && result_busy && result_tag == SHARED_TAG
            && result_status == (faulted ? 2'd3 : 2'd0) && result_tile_paid
            && result_tile_status == 2'd0 && result_tile_flags == '0 && result_tmem_paid
            && result_tmem_status == TMEM_STATUS_OK && result_write_mask == 8'hff,
            "held result differs from true checked write or typed failure");
        ck(result_fault == faulted && result_parked == faulted && !route_protocol_fault && !old_fault,
            "late fault misattributed across owners");
        host_closed();
    endtask

    task automatic two_owners(input bit faulted);
        reset_case();
        // Stall the result store only; this is observed by both real interfaces.
        import_then_book();
        stock_st_ready = 0;
        #1;
        check_store(1);
        ck(!owner_st_ready[1], "new ST did not genuinely stall");
        tick();
        if (faulted) tile_source_fault = 1;
        repeat (2) begin
            #1;
            check_store(1);
            host_closed();
            ck(result_fault == faulted && !owner_st_ready[1] && !result_valid,
                "late fault revoked, paid, or replaced older held ST");
            tick();
        end
        stock_st_ready = 1;
        #1;
        check_store(1);
        tick();
        #1;
        if (faulted) send_banks(1, 8'h03);
        pay_ack(1);
        ck(acks[1] == 1 && !result_valid, "ACK alone retired the second writer");
        host_closed();
        tick();
        send_banks(1, faulted ? 8'hfc : 8'h0f);
        if (!faulted) begin
            ck(writes[1] == 4 && !result_valid, "partial bank payments qualified writeback");
            host_closed();
            tick();
            send_banks(1, 8'hf0);
        end
        expect_write_result(faulted);
        repeat (2) begin
            tick();
            expect_write_result(faulted);
        end
        result_ready = 1;
        #1;
        ck(result_retired == !faulted, "failure accidentally authorized result-row read");
        host_closed();
        tick();
        result_ready = 0;
        #1;
        if (faulted) begin
            host_closed();
            ck(!stock_ld_valid && result_parked, "paid failure re-enabled row read");
            tick();
        end else begin
            ck(result_access && stock_ld_valid && !result_valid, "actual paid success did not release fresh read");
            route_load(1);
        end
        ck(stock_st_count == 2 && compute_count == 1 && tile_count == 1
            && stock_ld_count == (faulted ? 1 : 2), "stock/model accepted wrong number of commands");
        for (int i = 0; i < 2; ++i) begin
            ck(stores[i] == 1 && acks[i] == 1 && writes[i] == 8 && public_paid[i] == 1,
                "per-writer paid request, ACK, bank, or outward edges changed");
            ck(loads[i] == ((i == 1 && faulted) ? 0 : 1) && loads[i] == reads[i],
                "independent native LD and response counts changed");
        end
        scenarios++;
    endtask

    task automatic orphan_ack_stays_refused;
        reset_case();
        stock_st_ready = 0;
        offer_import_store();
        ck(stock_st_valid && !stock_st_ready && !owner_st_ready[0],
            "old ST had no actual held route before orphan challenge");
        tick();

        // Even this exact tag, warp and direction is too early. The
        // identical VALID and tuple stay offered through the later ST take.
        stock_st_ack = '{tag: SHARED_TAG, warp_id: 5'd2, status: TMEM_STATUS_OK};
        stock_st_ack_valid = 1;
        #1;
        ck(!stock_st_ack_ready && owner_st_ack_valid == 2'b00 && stores[0] == 0,
            "premature ACK routed before any actual accepted store");
        tick();
        stock_st_ready = 1;
        #1;
        ck(route_protocol_fault && !stock_st_ack_ready && owner_st_ack_valid == 2'b00,
            "pretend matching ACK not sticky-refused while older held ST remains owed");
        check_store(0);
        tick();
        send_banks(0, 8'hff); // Independent real owner-bank view is still paid.
        repeat (3) begin
            ck(stock_st_ack_valid && !stock_st_ack_ready && owner_st_ack_valid == 2'b00
                && route_protocol_fault && !old_result_valid && !result_valid && !published,
                "same early head was requalified by the first true stock ST take");
            host_closed();
            tick();
        end
        ck(stock_st_count == 1 && stores[0] == 1 && acks[0] == 0 && writes[0] == 8
            && acks[1] == 0 && public_paid[0] == 0 && compute_count == 0 && stock_ld_count == 0,
            "early head spent the later owner's term or revoked a genuine held ST");
        scenarios++;
    endtask

    task automatic fresh_offer_rejects_orphan;
        reset_case();
        stock_st_ready = 1;
        offer_import_store();
        #1;
        ck(owner_st_valid[0] && stock_st_valid && owner_st_ready[0] && stores[0] == 0,
            "fresh old ST not offered while stock is ready");
        // No prior sampled lower stall: this very edge must be denied.
        stock_st_ack = '{tag: SHARED_TAG, warp_id: 5'd2, status: TMEM_STATUS_OK};
        stock_st_ack_valid = 1;
        #1;
        ck(route_protocol_fault && owner_st_valid[0]
            && !stock_st_valid && !owner_st_ready[0] && !stock_st_ack_ready,
            "fresh physical ST was admitted on the first orphan edge");
        tick();
        repeat (3) begin
            #1;
            ck(route_protocol_fault && !stock_st_valid && !stock_st_ack_ready
                && owner_st_ack_valid == 2'b00 && stock_st_count == 0 && stores[0] == 0 && acks[0] == 0,
                "quarantined fresh ST or orphan requalified after its first edge");
            host_closed();
            tick();
        end
        scenarios++;
    endtask

    task automatic premature_claim;
        reset_case();
        host_closed();
        ck(!writer_ready && !compute_ready && !result_busy && !result_fault,
            "no old import paid but writer ready or parked");
        forged_begin = 1; // No public handshake; this must not create state debt.
        #1;
        ck(!writer_ready && !compute_take && result_fault, "unauthorized pulse falsely booked");
        tick();
        forged_begin = 0;
        tile_terminal_allow = 1;
        tile_rsp_valid = 1; // Exact tag, wrong phase; hold VALID until reset.
        repeat (3) begin
            #1;
            host_closed();
            ck(!tile_rsp_ready && !result_tile_paid && !owner_st_valid[1] && !result_valid
                && result_parked && result_fault && !route_protocol_fault,
                "premature exact tile acquired authority");
            tick();
        end
        ck(compute_count == 0 && tile_count == 0 && stock_st_count == 0 && stock_ld_count == 0,
            "unauthorized claim spent a real edge");
        scenarios++;
    endtask

    initial begin
        clk = 0; checks = 0; cycles = 0; scenarios = 0;
        premature_claim();
        two_owners(0);
        two_owners(1);
        orphan_ack_stays_refused();
        fresh_offer_rejects_orphan();
        $display("PASS p146_tmem_i32_writeback_boundary scenarios=%0d checks=%0d cycles=%0d",
            scenarios, checks, cycles);
        $finish;
    end
endmodule

`undef P146_STORE_PINS
