// SPDX-License-Identifier: Apache-2.0
//
// Optional paired-sector SLC storage for one 4-set, 4-way, 2-bank slice.
// One line tag owns two independently valid and dirty SECDED data rows.
// This is not a core, directory, default P2 path, or persistence protocol.
// Only aligned full-sector reads, clean installs, and dirty writes on a hit
// are accepted. The enclosing profile must enforce coherence and ownership.
//
// Retain the actual old rows until every selected dirty sector has a typed
// matching WRITE commit. The replacement command's ID identifies each
// serialized old WRITE along with its original sector address and partition.
// This does not distinguish an identical old replay after identity reuse.
// Reset must be coordinated; a partial external write is not rolled back.
`include "VX_platform.vh"

module VX_l2_sector_residency (
    input wire clk,
    input wire reset,
    output wire configuration_ok,
    output wire busy,
    output wire parked,
    output wire protocol_fault,

    input wire cmd_valid,
    output wire cmd_ready,
    input wire [1:0] cmd_op,
    input wire [7:0] cmd_id,
    input wire [47:0] cmd_addr,
    input wire [2:0] cmd_partition,
    input wire [511:0] cmd_data,
    input wire [1:0] cmd_repl_way,
    output wire [3:0] cmd_ways_live,

    output wire rsp_valid,
    input wire rsp_ready,
    output wire [3:0] rsp_status,
    output wire [7:0] rsp_id,
    output wire [47:0] rsp_addr,
    output wire [2:0] rsp_partition,
    output wire [1:0] rsp_way,
    output wire [511:0] rsp_data,
    output wire rsp_dirty,
    output wire rsp_ecc_ce,
    output wire rsp_ecc_ue,

    output wire VX_p2_coh_bridge_pkg::p2_backing_mem_req_t wb_req_out,
    input wire wb_req_ready,
    input wire write_receipt_valid,
    output wire write_receipt_ready,
    input wire [7:0] write_receipt_id,
    input wire [47:0] write_receipt_addr,
    input wire [2:0] write_receipt_partition,
    input wire [63:0] write_receipt_strobe,
    input wire [2:0] write_receipt_status
);
    import VX_l2_moesi_pkg::*;
    import VX_p2_coh_bridge_pkg::*;

    localparam int NUM_SETS = 4;
    localparam int LOGICAL_WAYS = 4;
    localparam int NUM_BANKS = 2;
    localparam int SET_W = 2;
    localparam int WAY_W = 2;
    localparam int PHYSICAL_WAY_W = WAY_W + 1;
    localparam int TAG_W = L2_PA_W - 7 - SET_W;
    localparam int CODE_W = 8 * L2_ECC_CODE_W;
    localparam logic [63:0] FULL_STROBE = '1;
    localparam bit GEOMETRY_OK = L2_PA_W == 48 && L2_TXN_ID_W == 8
        && L2_LINE_BYTES == 128 && L2_SECTOR_BYTES == 64 && L2_SECTORS_PER_LINE == 2
        && L2_SECTOR_BITS == 512 && L2_ECC_CODE_W == 72 && $bits(p2_backing_mem_req_t) == 638;

    localparam logic [1:0] READ = 2'd0, INSTALL_CLEAN = 2'd1, WRITE_HIT = 2'd2;
    localparam logic [3:0] READ_HIT = 4'd0, LINE_MISS = 4'd1, SECTOR_MISS = 4'd2,
        INSTALLED = 4'd3, DIRTY_WRITTEN = 4'd4, BAD_CMD = 4'd5, PARTITION_REJECTED = 4'd6,
        ALREADY_PRESENT = 4'd7, TAG_INTEGRITY = 4'd8, BANK_INTEGRITY = 4'd9, WB_FAILED = 4'd10;
    localparam logic [2:0] WRITE_COMMITTED = 3'd0, WRITE_BACKING_ERROR = 3'd2,
        WRITE_LOCAL_REJECT = 3'd3;

    typedef struct packed {
        logic [TAG_W-1:0] tag;
        logic [2:0] partition;
        logic [1:0] valid_mask;
        logic [1:0] dirty_mask;
        logic [1:0] parity;
    } line_meta_t;

    function automatic logic [1:0] tag_parity(
        input logic [TAG_W-1:0] tag,
        input logic [2:0] part,
        input logic [1:0] valid_mask,
        input logic [1:0] dirty_mask
    );
        logic [TAG_W+6:0] bits;
        logic [1:0] parity;
        bits = {tag, part, valid_mask, dirty_mask};
        parity = '0;
        for (int b = 0; b < TAG_W+7; ++b)
            parity[b % 2] ^= bits[b];
        return parity;
    endfunction

    function automatic line_meta_t make_meta(
        input logic [TAG_W-1:0] tag,
        input logic [2:0] part,
        input logic [1:0] valid_mask,
        input logic [1:0] dirty_mask
    );
        return '{tag: tag, partition: part, valid_mask: valid_mask, dirty_mask: dirty_mask,
            parity: tag_parity(tag, part, valid_mask, dirty_mask)};
    endfunction

    typedef enum logic [3:0] {
        IDLE, DEMAND_READ, DEMAND_WAIT, PICK_VICTIM, VICTIM_READ, VICTIM_WAIT,
        OFFER_WB, WAIT_WB, COMMIT_WRITE, COMMIT_WAIT, HOLD_RSP, STOPPED
    } state_t;

    state_t state_q;
    line_meta_t [NUM_SETS-1:0][LOGICAL_WAYS-1:0] meta_q;
    line_meta_t next_meta_q;
    logic parked_q, protocol_fault_q;

    logic [7:0] cmd_id_q;
    logic [47:0] cmd_addr_q;
    logic [2:0] cmd_partition_q;
    logic [511:0] cmd_data_q;
    logic [WAY_W-1:0] way_q;
    logic write_hit_q;
    logic [3:0] status_q;
    logic dirty_q, ecc_ce_q, ecc_ue_q;

    // The only resident payloads are in u_data_bank. One temporary sector
    // register serves the held read result or one outgoing old WRITE.
    logic [511:0] payload_q;
    logic victim_pinned_q, victim_sector_q;
    logic [TAG_W-1:0] victim_tag_q;
    logic [2:0] victim_partition_q;
    logic [1:0] victim_valid_mask_q, victim_dirty_mask_q, victim_paid_mask_q;

    wire [SET_W-1:0] lookup_set = cmd_addr[7 +: SET_W];
    wire [TAG_W-1:0] lookup_tag = cmd_addr[47:7+SET_W];
    wire lookup_sector = cmd_addr[6];
    wire [1:0] lookup_sector_mask = lookup_sector ? 2'b10 : 2'b01;
    logic [LOGICAL_WAYS-1:0] ways_live;
    logic lookup_line, lookup_bad;
    logic [WAY_W-1:0] hit_way;
    wire [2:0] hit_partition = meta_q[lookup_set][hit_way].partition;
    wire [1:0] hit_valid_mask = meta_q[lookup_set][hit_way].valid_mask;
    wire [1:0] hit_dirty_mask = meta_q[lookup_set][hit_way].dirty_mask;
    wire [TAG_W-1:0] repl_tag = meta_q[lookup_set][cmd_repl_way].tag;
    wire [2:0] repl_partition = meta_q[lookup_set][cmd_repl_way].partition;
    wire [1:0] repl_valid_mask = meta_q[lookup_set][cmd_repl_way].valid_mask;
    wire [1:0] repl_dirty_mask = meta_q[lookup_set][cmd_repl_way].dirty_mask;

    // A tag match is distinct from a hit on the requested sector. Since a
    // corrupt line may have lost its last valid bit, check even empty ways.
    always_comb begin
        ways_live = '0;
        lookup_line = 1'b0;
        lookup_bad = 1'b0;
        hit_way = '0;
        for (int w = 0; w < LOGICAL_WAYS; ++w) begin
            line_meta_t entry;
            entry = meta_q[lookup_set][w];
            ways_live[w] = |entry.valid_mask;
            if (entry.parity != tag_parity(entry.tag, entry.partition, entry.valid_mask, entry.dirty_mask)
                || (|(entry.dirty_mask & ~entry.valid_mask)))
                lookup_bad = 1'b1;
            if (ways_live[w] && entry.tag == lookup_tag) begin
                if (lookup_line)
                    lookup_bad = 1'b1;
                lookup_line = 1'b1;
                hit_way = WAY_W'(w);
            end
        end
    end

    wire [SET_W-1:0] owned_set = cmd_addr_q[7 +: SET_W];
    wire owned_bank = owned_set[0];
    wire [47:0] victim_addr = {victim_tag_q, owned_set, victim_sector_q, 6'd0};
    wire [1:0] victim_bit = victim_sector_q ? 2'b10 : 2'b01;
    wire [1:0] victim_unpaid = victim_pinned_q
        ? (victim_valid_mask_q & victim_dirty_mask_q & ~victim_paid_mask_q) : 2'b00;
    wire on_victim_bank = state_q == VICTIM_READ || state_q == VICTIM_WAIT;
    wire [PHYSICAL_WAY_W-1:0] physical_way =
        {way_q, (on_victim_bank ? victim_sector_q : cmd_addr_q[6])};

    logic [NUM_BANKS-1:0] bank_req_valid, bank_req_write;
    logic [NUM_BANKS-1:0][SET_W-1:0] bank_req_set;
    logic [NUM_BANKS-1:0][PHYSICAL_WAY_W-1:0] bank_req_way;
    logic [NUM_BANKS-1:0][7:0] bank_req_word_en;
    logic [NUM_BANKS-1:0][CODE_W-1:0] bank_req_wdata_cw;
    wire [NUM_BANKS-1:0] bank_rsp_valid, bank_rsp_was_write, bank_rsp_was_scrub;
    wire [NUM_BANKS-1:0][SET_W-1:0] bank_rsp_set;
    wire [NUM_BANKS-1:0][PHYSICAL_WAY_W-1:0] bank_rsp_way;
    wire [NUM_BANKS-1:0][CODE_W-1:0] bank_rsp_rdata_cw;

    wire bank_read_wait = state_q == DEMAND_WAIT || state_q == VICTIM_WAIT;
    wire bank_write_wait = state_q == COMMIT_WAIT;
    wire bank_waiting = bank_read_wait || bank_write_wait;
    wire bank_match = bank_rsp_valid[owned_bank] && !bank_rsp_valid[!owned_bank]
        && bank_rsp_was_write[owned_bank] == bank_write_wait && !bank_rsp_was_scrub[owned_bank]
        && bank_rsp_set[owned_bank] == owned_set && bank_rsp_way[owned_bank] == physical_way;
    // The frozen bank accepts each issued pulse, has no READY, and returns
    // exactly one registered ACK. A lost or unexpected ACK is integrity loss.
    wire bank_fault_now = !reset && (bank_waiting ? !bank_match : (|bank_rsp_valid));

    wire receipt_commit = write_receipt_status == WRITE_COMMITTED;
    wire receipt_fail = write_receipt_status == WRITE_BACKING_ERROR
        || write_receipt_status == WRITE_LOCAL_REJECT;
    wire receipt_match = state_q == WAIT_WB && victim_pinned_q && (|(victim_unpaid & victim_bit))
        && !parked_q && !bank_fault_now && (receipt_commit || receipt_fail)
        && write_receipt_id == cmd_id_q && write_receipt_addr == victim_addr
        && write_receipt_partition == victim_partition_q && write_receipt_strobe == FULL_STROBE;
    assign write_receipt_ready = !reset && write_receipt_valid && receipt_match;
    wire receipt_fire = write_receipt_valid && write_receipt_ready;
    wire receipt_fault_now = !reset && write_receipt_valid && !receipt_match;

    wire bank_can_issue = !reset && !parked_q && !receipt_fault_now && !bank_fault_now;
    wire read_fire = bank_can_issue && (state_q == DEMAND_READ || state_q == VICTIM_READ);
    wire commit_fire = bank_can_issue && state_q == COMMIT_WRITE && victim_unpaid == 2'b00;
    wire [CODE_W-1:0] enc_code;
    wire [511:0] dec_data;
    wire dec_valid, dec_ce, dec_ue;

    always_comb begin
        bank_req_valid = '0;
        bank_req_write = '0;
        bank_req_set = '0;
        bank_req_way = '0;
        bank_req_word_en = '0;
        bank_req_wdata_cw = '0;
        if (read_fire || commit_fire) begin
            bank_req_valid[owned_bank] = 1'b1;
            bank_req_write[owned_bank] = commit_fire;
            bank_req_set[owned_bank] = owned_set;
            bank_req_way[owned_bank] = physical_way;
            if (commit_fire) begin
                bank_req_word_en[owned_bank] = '1;
                bank_req_wdata_cw[owned_bank] = enc_code;
            end
        end
    end

    // Keep the original logical set/bank mapping. Widen only physical way
    // so the two sectors become separately addressable rows in the real SRAM.
    VX_l2_data_bank #(
        .NUM_SETS(NUM_SETS), .NUM_WAYS(2 * LOGICAL_WAYS), .NUM_BANKS(NUM_BANKS),
        .CODE_BITS(CODE_W), .SET_W(SET_W), .WAY_W(PHYSICAL_WAY_W), .BANK_W(1)
    ) u_data_bank (
        .clk, .reset, .bank_req_valid, .bank_req_write, .bank_req_is_scrub('0),
        .bank_req_set, .bank_req_way, .bank_req_word_en, .bank_req_wdata_cw,
        .bank_rsp_valid, .bank_rsp_was_write, .bank_rsp_was_scrub,
        .bank_rsp_set, .bank_rsp_way, .bank_rsp_rdata_cw
    );

    VX_l2_ecc_enc #(.NUM_WORDS(8), .OUT_REG(1'b0)) u_ecc_enc (
        .clk, .reset, .valid_in(commit_fire), .data_in(cmd_data_q),
        .inj_en(1'b0), .inj_mask('0), .inj_word_mask('0),
        `UNUSED_PIN (valid_out), .codeword_out(enc_code), `UNUSED_PIN (parity_out)
    );

    VX_l2_ecc_dec #(.NUM_WORDS(8), .OUT_REG(1'b0)) u_ecc_dec (
        .clk, .reset, .valid_in(bank_read_wait && bank_match && !reset),
        .codeword_in(bank_rsp_rdata_cw[owned_bank]), .valid_out(dec_valid), .data_out(dec_data),
        `UNUSED_PIN (corrected_cw_out), `UNUSED_PIN (ce_vec_out), `UNUSED_PIN (ue_vec_out),
        .any_ce_out(dec_ce), .any_ue_out(dec_ue), `UNUSED_PIN (first_syndrome_out)
    );

    assign configuration_ok = GEOMETRY_OK;
    assign busy = !reset && state_q != IDLE;
    assign parked = !reset && parked_q;
    assign protocol_fault = !reset && protocol_fault_q;
    assign cmd_ready = !reset && GEOMETRY_OK && state_q == IDLE && !parked_q
        && !write_receipt_valid && !bank_fault_now;
    assign cmd_ways_live = cmd_ready && !lookup_bad ? ways_live : '0;
    wire cmd_fire = cmd_valid && cmd_ready;

    // Never qualify a previously presented whole offer by a later fault.
    // Request acceptance transfers it, but is not a write commit.
    assign wb_req_out = (!reset && state_q == OFFER_WB)
        ? '{valid: 1'b1, is_write: 1'b1, txn_id: cmd_id_q, addr: victim_addr,
            wdata: payload_q, wstrb: FULL_STROBE, mig_part_id: victim_partition_q, poison: 1'b0}
        : '0;
    wire wb_fire = wb_req_out.valid && wb_req_ready;

    assign rsp_valid = !reset && state_q == HOLD_RSP;
    assign rsp_status = rsp_valid ? status_q : '0;
    assign rsp_id = rsp_valid ? cmd_id_q : '0;
    assign rsp_addr = rsp_valid ? cmd_addr_q : '0;
    assign rsp_partition = rsp_valid ? cmd_partition_q : '0;
    assign rsp_way = rsp_valid ? way_q : '0;
    assign rsp_data = rsp_valid && status_q == READ_HIT ? payload_q : '0;
    assign rsp_dirty = rsp_valid && ((status_q == READ_HIT && dirty_q) || status_q == DIRTY_WRITTEN);
    assign rsp_ecc_ce = rsp_valid && ecc_ce_q;
    assign rsp_ecc_ue = rsp_valid && ecc_ue_q;
    wire rsp_fire = rsp_valid && rsp_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            meta_q <= '0;
            next_meta_q <= '0;
            parked_q <= 1'b0;
            protocol_fault_q <= 1'b0;
            cmd_id_q <= '0;
            cmd_addr_q <= '0;
            cmd_partition_q <= '0;
            cmd_data_q <= '0;
            way_q <= '0;
            write_hit_q <= 1'b0;
            status_q <= '0;
            dirty_q <= 1'b0;
            ecc_ce_q <= 1'b0;
            ecc_ue_q <= 1'b0;
            payload_q <= '0;
            victim_pinned_q <= 1'b0;
            victim_sector_q <= 1'b0;
            victim_tag_q <= '0;
            victim_partition_q <= '0;
            victim_valid_mask_q <= '0;
            victim_dirty_mask_q <= '0;
            victim_paid_mask_q <= '0;
        end else begin
            if (receipt_fault_now || bank_fault_now) begin
                protocol_fault_q <= 1'b1;
                parked_q <= 1'b1;
            end
            if (parked_q || receipt_fault_now || bank_fault_now) begin
                // Refuse foreign or early receipts permanently. Already
                // held heads obey their original ready/valid channels.
                case (state_q)
                    IDLE, WAIT_WB, STOPPED: ;
                    OFFER_WB: if (wb_fire)
                        state_q <= WAIT_WB;
                    HOLD_RSP: if (rsp_fire)
                        state_q <= IDLE;
                    default: begin
                        if (bank_fault_now) begin
                            status_q <= BANK_INTEGRITY;
                            state_q <= HOLD_RSP;
                        end else begin
                            state_q <= STOPPED;
                        end
                    end
                endcase
            end else begin
                case (state_q)
                    IDLE: if (cmd_fire) begin
                        cmd_id_q <= cmd_id;
                        cmd_addr_q <= cmd_addr;
                        cmd_partition_q <= cmd_partition;
                        cmd_data_q <= cmd_op == READ ? '0 : cmd_data;
                        way_q <= '0;
                        write_hit_q <= cmd_op == WRITE_HIT;
                        dirty_q <= 1'b0;
                        ecc_ce_q <= 1'b0;
                        ecc_ue_q <= 1'b0;
                        victim_pinned_q <= 1'b0;
                        victim_valid_mask_q <= '0;
                        victim_dirty_mask_q <= '0;
                        victim_paid_mask_q <= '0;
                        if (cmd_addr[5:0] != 6'd0 || cmd_op == 2'd3) begin
                            status_q <= BAD_CMD;
                            state_q <= HOLD_RSP;
                        end else if (lookup_bad) begin
                            status_q <= TAG_INTEGRITY;
                            parked_q <= 1'b1;
                            state_q <= HOLD_RSP;
                        end else if (lookup_line && hit_partition != cmd_partition) begin
                            status_q <= PARTITION_REJECTED;
                            state_q <= HOLD_RSP;
                        end else if (cmd_op == INSTALL_CLEAN) begin
                            if (lookup_line) begin
                                way_q <= hit_way;
                                if (hit_valid_mask[lookup_sector]) begin
                                    status_q <= ALREADY_PRESENT;
                                    state_q <= HOLD_RSP;
                                end else begin
                                    next_meta_q <= make_meta(lookup_tag, cmd_partition,
                                        hit_valid_mask | lookup_sector_mask, hit_dirty_mask);
                                    state_q <= COMMIT_WRITE;
                                end
                            end else begin
                                way_q <= cmd_repl_way;
                                next_meta_q <= make_meta(lookup_tag, cmd_partition, lookup_sector_mask, 2'b00);
                                victim_pinned_q <= |repl_valid_mask;
                                victim_tag_q <= repl_tag;
                                victim_partition_q <= repl_partition;
                                victim_valid_mask_q <= repl_valid_mask;
                                victim_dirty_mask_q <= repl_dirty_mask;
                                state_q <= (|repl_dirty_mask) ? PICK_VICTIM : COMMIT_WRITE;
                            end
                        end else if (!lookup_line) begin
                            status_q <= LINE_MISS;
                            state_q <= HOLD_RSP;
                        end else begin
                            way_q <= hit_way;
                            if (!hit_valid_mask[lookup_sector]) begin
                                status_q <= SECTOR_MISS;
                                state_q <= HOLD_RSP;
                            end else if (cmd_op == WRITE_HIT) begin
                                next_meta_q <= make_meta(lookup_tag, cmd_partition,
                                    hit_valid_mask, hit_dirty_mask | lookup_sector_mask);
                                state_q <= COMMIT_WRITE;
                            end else begin
                                dirty_q <= hit_dirty_mask[lookup_sector];
                                state_q <= DEMAND_READ;
                            end
                        end
                    end
                    DEMAND_READ: if (read_fire)
                        state_q <= DEMAND_WAIT;
                    DEMAND_WAIT, VICTIM_WAIT: if (dec_valid) begin
                        ecc_ce_q <= ecc_ce_q || dec_ce;
                        ecc_ue_q <= ecc_ue_q || dec_ue;
                        if (dec_ue) begin
                            status_q <= BANK_INTEGRITY;
                            parked_q <= 1'b1;
                            state_q <= HOLD_RSP;
                        end else begin
                            payload_q <= dec_data;
                            if (state_q == VICTIM_WAIT) begin
                                state_q <= OFFER_WB;
                            end else begin
                                status_q <= READ_HIT;
                                state_q <= HOLD_RSP;
                            end
                        end
                    end
                    PICK_VICTIM: begin
                        if (victim_unpaid == 2'b00) begin
                            state_q <= COMMIT_WRITE;
                        end else begin
                            victim_sector_q <= !victim_unpaid[0];
                            state_q <= VICTIM_READ;
                        end
                    end
                    VICTIM_READ: if (read_fire)
                        state_q <= VICTIM_WAIT;
                    OFFER_WB: if (wb_fire)
                        state_q <= WAIT_WB;
                    WAIT_WB: if (receipt_fire) begin
                        if (receipt_commit) begin
                            victim_paid_mask_q <= victim_paid_mask_q | victim_bit;
                            state_q <= PICK_VICTIM;
                        end else begin
                            status_q <= WB_FAILED;
                            parked_q <= 1'b1;
                            state_q <= HOLD_RSP;
                        end
                    end
                    COMMIT_WRITE: if (commit_fire) begin
                        // This is also the actual new bank WRITE edge. All
                        // earlier errors leave victim metadata and rows intact.
                        meta_q[owned_set][way_q] <= next_meta_q;
                        victim_pinned_q <= 1'b0;
                        state_q <= COMMIT_WAIT;
                    end
                    COMMIT_WAIT: begin
                        // The bank ACK was qualified before entering this case.
                        status_q <= write_hit_q ? DIRTY_WRITTEN : INSTALLED;
                        state_q <= HOLD_RSP;
                    end
                    HOLD_RSP: if (rsp_fire)
                        state_q <= IDLE;
                    default: begin
                        parked_q <= 1'b1;
                        protocol_fault_q <= 1'b1;
                        state_q <= STOPPED;
                    end
                endcase
            end
        end
    end

`ifdef ASSERTIONS
    logic check_wb_hold_q, check_rsp_hold_q, check_cmd_q, check_success_q, check_failed_q;
    logic check_commit_q, check_refused_q, check_wb_fire_q;
    logic [1:0] check_paid_q, check_bit_q;
    p2_backing_mem_req_t check_wb_head_q;
    localparam int RSP_W = 4 + 8 + 48 + 3 + 2 + 512 + 3;
    wire [RSP_W-1:0] public_result = {rsp_status, rsp_id, rsp_addr, rsp_partition, rsp_way,
        rsp_data, rsp_dirty, rsp_ecc_ce, rsp_ecc_ue};
    logic [RSP_W-1:0] check_rsp_head_q;
    always_ff @(posedge clk) begin
        if (reset) begin
            check_wb_hold_q <= 1'b0;
            check_rsp_hold_q <= 1'b0;
            check_cmd_q <= 1'b0;
            check_success_q <= 1'b0;
            check_failed_q <= 1'b0;
            check_commit_q <= 1'b0;
            check_refused_q <= 1'b0;
            check_wb_fire_q <= 1'b0;
            check_paid_q <= '0;
            check_bit_q <= '0;
            check_wb_head_q <= '0;
            check_rsp_head_q <= '0;
        end else begin
            check_wb_hold_q <= wb_req_out.valid && !wb_req_ready;
            check_rsp_hold_q <= rsp_valid && !rsp_ready;
            check_cmd_q <= cmd_fire;
            check_success_q <= receipt_fire && receipt_commit;
            check_failed_q <= receipt_fire && receipt_fail;
            check_commit_q <= commit_fire;
            check_refused_q <= receipt_fault_now;
            check_wb_fire_q <= wb_fire;
            check_paid_q <= victim_paid_mask_q;
            check_bit_q <= victim_bit;
            if (wb_req_out.valid && !wb_req_ready)
                check_wb_head_q <= wb_req_out;
            if (rsp_valid && !rsp_ready)
                check_rsp_head_q <= public_result;

            if (check_wb_hold_q)
                assert (wb_req_out.valid && wb_req_out == check_wb_head_q);
            if (check_rsp_hold_q)
                assert (rsp_valid && public_result == check_rsp_head_q);
            if (check_success_q)
                assert (victim_paid_mask_q == (check_paid_q | check_bit_q));
            if (!check_success_q && !check_cmd_q)
                assert (victim_paid_mask_q == check_paid_q);
            if (check_failed_q)
                assert (victim_pinned_q && parked && rsp_valid && rsp_status == WB_FAILED && rsp_data == '0);
            if (check_commit_q)
                assert (state_q == COMMIT_WAIT && meta_q[owned_set][way_q] == next_meta_q && !rsp_valid);
            if (check_refused_q)
                assert (parked && protocol_fault && !write_receipt_ready);
            if (check_wb_fire_q)
                assert (state_q == WAIT_WB);
            if (victim_pinned_q) begin
                assert (meta_q[owned_set][way_q] == make_meta(victim_tag_q, victim_partition_q,
                    victim_valid_mask_q, victim_dirty_mask_q));
                assert ((bank_req_valid & bank_req_write) == '0 || (commit_fire && victim_unpaid == 2'b00));
            end
            if (wb_req_out.valid)
                assert (victim_pinned_q && (|(victim_unpaid & victim_bit))
                    && wb_req_out.addr == victim_addr && wb_req_out.mig_part_id == victim_partition_q);
            if (commit_fire)
                assert (victim_unpaid == 2'b00 && bank_req_valid[owned_bank]
                    && bank_req_write[owned_bank] && !receipt_fire && !rsp_valid);
            if (receipt_fire)
                assert (state_q == WAIT_WB && (|(victim_unpaid & victim_bit)) && !wb_fire && !commit_fire);
            if (rsp_valid && rsp_status != READ_HIT)
                assert (rsp_data == '0);
            assert (!(cmd_fire && (rsp_fire || receipt_fire || wb_fire || commit_fire)));
        end
    end
`endif
endmodule
