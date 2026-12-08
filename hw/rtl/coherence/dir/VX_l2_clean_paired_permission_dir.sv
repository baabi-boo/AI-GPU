// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Optional trusted metadata client for two independent clean reader sets
// in one physical line. A single ECC-protected SRAM codeword owns the
// tag, partition and both half permissions. No replacement, CPU grant,
// writes to data storage, snoop authority or in-band recovery is implied.
module VX_l2_clean_paired_permission_dir import VX_l2_clean_paired_dir_row_pkg::*; #(
    parameter int NUM_SETS = 8,
    parameter int NUM_WAYS = 4,
    parameter logic [47:0] WINDOW_BASE = 48'h0000_0000_2000,
    parameter logic [47:0] WINDOW_END = 48'h0000_0000_3000
) (
    input wire clk,
    input wire reset,
    output wire configuration_ok,
    output wire init_done,
    output wire busy,
    output wire parked,

    input wire cmd_valid,
    output wire cmd_ready,
    input wire [1:0] cmd_op,  // 0 GETS, 1 PUTS, 2 INSPECT
    input wire [7:0] cmd_id,
    input wire [47:0] cmd_addr,
    input wire [2:0] cmd_partition,
    input wire [4:0] cmd_requester,
    input wire [1:0] cmd_sector_mask,

    output wire rsp_valid,
    input wire rsp_ready,
    output wire [1:0] rsp_op,
    output wire [7:0] rsp_id,
    output wire [47:0] rsp_addr,
    output wire [2:0] rsp_partition,
    output wire [4:0] rsp_requester,
    output wire [1:0] rsp_sector_mask,
    output wire [3:0] rsp_status,
    output wire rsp_way_valid,
    output wire [$clog2(NUM_WAYS > 1 ? NUM_WAYS : 2)-1:0] rsp_way,
    output wire l2_clean_paired_dir_row_t rsp_before_row,
    output wire l2_clean_paired_dir_row_t rsp_after_row,
    output wire rsp_commit_verified,
    output wire rsp_fault_valid,
    output wire [$clog2(NUM_WAYS > 1 ? NUM_WAYS : 2)-1:0] rsp_fault_way,
    output wire rsp_ecc_ce,
    output wire rsp_ecc_ue,
    output wire [7:0] rsp_ecc_syndrome
);
    import VX_l2_moesi_pkg::*;

    localparam int SET_W = $clog2(NUM_SETS > 1 ? NUM_SETS : 2);
    localparam int WAY_W = $clog2(NUM_WAYS > 1 ? NUM_WAYS : 2);
    localparam logic [48:0] PHYSICAL_END = 49'h1_0000_0000;
    localparam logic [36:0] LAST_PAGE = 37'(({1'b0, WINDOW_END} - 49'd1) >> 12);
    localparam bit PROFILE_OK = NUM_SETS >= 2 && NUM_SETS <= 64 && (NUM_SETS & (NUM_SETS - 1)) == 0
        && NUM_WAYS >= 1 && NUM_WAYS <= 8 && $bits(l2_clean_paired_dir_row_t) == 64
        && L2_DATA_WORD_W == 64 && L2_ECC_CODE_W == 72 && L2_ECC_PARITY_W == 8
        && WINDOW_BASE[6:0] == '0 && WINDOW_END[6:0] == '0 && WINDOW_BASE < WINDOW_END
        && {1'b0, WINDOW_END} <= PHYSICAL_END && {1'b0, WINDOW_BASE[47:12]} == LAST_PAGE;

    localparam logic [1:0] CMD_GETS = 2'd0, CMD_PUTS = 2'd1, CMD_INSPECT = 2'd2;
    localparam logic [3:0] RSP_APPLIED = 4'd0, RSP_ALREADY_READER = 4'd1, RSP_BAD_COMMAND = 4'd2,
        RSP_NO_VACANCY = 4'd3, RSP_NO_LINE = 4'd4, RSP_PARTITION_CONFLICT = 4'd5, RSP_NOT_READER = 4'd6,
        RSP_CORRECTABLE = 4'd7, RSP_UNCORRECTABLE = 4'd8, RSP_INTEGRITY = 4'd9,
        RSP_COMMIT_UNVERIFIED = 4'd10, RSP_INSPECT_OK = 4'd11;

    typedef enum logic [3:0] {
        S_INIT, S_IDLE, S_LOOKUP_READ, S_LOOKUP_DECODE, S_LOOKUP_WAIT,
        S_ENCODE, S_ENCODE_WAIT, S_WRITE, S_VERIFY_READ, S_VERIFY_DECODE, S_VERIFY_WAIT, S_HOLD
    } state_t;
    typedef struct packed {
        logic [1:0] op;
        logic [7:0] id;
        logic [47:0] addr;
        logic [2:0] partition;
        logic [4:0] requester;
        logic [1:0] sector_mask;
    } cmd_t;
    typedef struct packed {
        logic [3:0] status;
        logic way_valid;
        logic [WAY_W-1:0] way;
        l2_clean_paired_dir_row_t before_row;
        l2_clean_paired_dir_row_t after_row;
        logic commit_verified;
        logic fault_valid;
        logic [WAY_W-1:0] fault_way;
        logic ce;
        logic ue;
        logic [7:0] syndrome;
    } reply_t;

    function automatic reply_t simple_reply(input logic [3:0] status);
        reply_t reply;
        reply = '0;
        reply.status = status;
        return reply;
    endfunction

    function automatic reply_t row_reply(
        input logic [3:0] status, input logic [WAY_W-1:0] way,
        input l2_clean_paired_dir_row_t before_row, input l2_clean_paired_dir_row_t after_row,
        input logic verified
    );
        reply_t reply;
        reply = simple_reply(status);
        reply.way_valid = 1'b1;
        reply.way = way;
        reply.before_row = before_row;
        reply.after_row = after_row;
        reply.commit_verified = verified;
        return reply;
    endfunction

    function automatic reply_t fault_reply(
        input logic [3:0] status, input logic [WAY_W-1:0] way,
        input logic ce, input logic ue, input logic [7:0] syndrome
    );
        reply_t reply;
        reply = simple_reply(status);
        reply.fault_valid = 1'b1;
        reply.fault_way = way;
        reply.ce = ce;
        reply.ue = ue;
        reply.syndrome = syndrome;
        return reply;
    endfunction

    // A retained row must still describe a line in this fixed aperture.
    // The configuration guarantees both bounds are full-line aligned.
    function automatic bit row_in_window(input logic [40:0] line_tag);
        return line_tag >= WINDOW_BASE[47:7] && line_tag < WINDOW_END[47:7];
    endfunction

    state_t state_q;
    cmd_t req_q;
    reply_t result_q;
    logic init_done_q, parked_q;
    logic [SET_W-1:0] init_set_q;
    logic [WAY_W-1:0] commit_way_q;
    l2_clean_paired_dir_row_t commit_before_q, commit_after_q;
    logic [71:0] commit_codeword_q;

    wire [SET_W-1:0] req_set = req_q.addr[7 +: SET_W];
    wire [40:0] req_tag = req_q.addr[47:7];
    wire req_half = req_q.addr[6];
    wire [48:0] cmd_end = {1'b0, cmd_addr} + 49'd64;
    wire cmd_shape = cmd_op inside {CMD_GETS, CMD_PUTS, CMD_INSPECT}
        && cmd_requester < 5'd2 && cmd_addr[5:0] == '0
        && l2_clean_pair_known_bit(^cmd_partition)
        && cmd_sector_mask == (cmd_addr[6] ? 2'b10 : 2'b01)
        && {1'b0, cmd_addr} >= {1'b0, WINDOW_BASE}
        && cmd_end <= {1'b0, WINDOW_END} && cmd_end <= PHYSICAL_END;

    assign configuration_ok = PROFILE_OK;
    assign init_done = !reset && init_done_q;
    assign busy = !reset && configuration_ok && state_q != S_IDLE;
    assign parked = !reset && parked_q;
    assign cmd_ready = init_done && !parked_q && state_q == S_IDLE;
    assign rsp_valid = !reset && state_q == S_HOLD;
    wire cmd_take = cmd_valid && cmd_ready;
    wire rsp_take = rsp_valid && rsp_ready;

    cmd_t shown_command;
    reply_t shown_reply;
    assign shown_command = rsp_valid ? req_q : '0;
    assign shown_reply = rsp_valid ? result_q : '0;
    assign {rsp_op, rsp_id, rsp_addr, rsp_partition, rsp_requester, rsp_sector_mask} = shown_command;
    assign {rsp_status, rsp_way_valid, rsp_way, rsp_before_row, rsp_after_row, rsp_commit_verified,
            rsp_fault_valid, rsp_fault_way, rsp_ecc_ce, rsp_ecc_ue, rsp_ecc_syndrome} = shown_reply;

    // These are the actual RAM clock-edge controls. Read and write
    // never overlap; no simulation initialization is relied on.
    wire init_scrub = !reset && configuration_ok && state_q == S_INIT;
    wire lookup_read = !reset && state_q == S_LOOKUP_READ;
    wire lookup_decode = !reset && state_q == S_LOOKUP_DECODE;
    wire verify_read = !reset && state_q == S_VERIFY_READ;
    wire verify_decode = !reset && state_q == S_VERIFY_DECODE;
    wire commit_write = !reset && state_q == S_WRITE;
    wire [NUM_WAYS-1:0] commit_way_mask = NUM_WAYS'(1) << commit_way_q;
    wire [NUM_WAYS-1:0] ram_read_en = lookup_read ? '1 : (verify_read ? commit_way_mask : '0);
    wire [NUM_WAYS-1:0] ram_write_en = init_scrub ? '1 : (commit_write ? commit_way_mask : '0);
    wire [SET_W-1:0] ram_raddr = req_set;
    wire [SET_W-1:0] ram_waddr = init_scrub ? init_set_q : req_set;
    wire [71:0] ram_wdata = init_scrub ? '0 : commit_codeword_q;

    wire [NUM_WAYS-1:0][71:0] way_raw_cw;
    wire [NUM_WAYS-1:0] way_decode_in = lookup_decode ? '1 : (verify_decode ? commit_way_mask : '0);
    wire [NUM_WAYS-1:0] way_decode_valid, way_ce, way_ue;
    wire [NUM_WAYS-1:0][7:0] way_syndrome;
    wire l2_clean_paired_dir_row_t [NUM_WAYS-1:0] way_decoded;
    wire [NUM_WAYS-1:0] way_canonical, way_empty, way_live_here;
    wire [NUM_WAYS-1:0] way_clean;
    for (genvar w = 0; w < NUM_WAYS; ++w) begin : g_way
        VX_dp_ram #(
            .DATAW(72), .SIZE(NUM_SETS), .WRENW(1), .OUT_REG(1), .RDW_MODE("R"),
            .RESET_RAM(0), .INIT_ENABLE(0), .ADDRW(SET_W)
        ) u_dir_way_ram (
            .clk, .reset, .read(ram_read_en[w]), .write(ram_write_en[w]), .wren(1'b1),
            .waddr(ram_waddr), .wdata(ram_wdata), .raddr(ram_raddr), .rdata(way_raw_cw[w])
        );
        VX_l2_ecc_dec #(.NUM_WORDS(1), .OUT_REG(1'b1)) u_way_decoder (
            .clk, .reset, .valid_in(way_decode_in[w]), .codeword_in(way_raw_cw[w]),
            .valid_out(way_decode_valid[w]), .data_out(way_decoded[w]),
            `UNUSED_PIN (corrected_cw_out), .ce_vec_out(way_ce[w]), .ue_vec_out(way_ue[w]),
            `UNUSED_PIN (any_ce_out), `UNUSED_PIN (any_ue_out), .first_syndrome_out(way_syndrome[w])
        );
        assign way_clean[w] = !way_ce[w] && !way_ue[w];
        assign way_canonical[w] = l2_clean_pair_row_canonical(way_decoded[w], way_ue[w]);
        assign way_empty[w] = way_clean[w] && l2_clean_pair_row_empty(way_decoded[w], way_ue[w]);
        assign way_live_here[w] = way_clean[w] && way_canonical[w] && !way_empty[w]
            && row_in_window(way_decoded[w].line_tag) && way_decoded[w].line_tag[SET_W-1:0] == req_set;
    end

    wire enc_valid_in = !reset && state_q == S_ENCODE;
    wire enc_valid_out;
    wire [71:0] enc_codeword;
    VX_l2_ecc_enc #(.NUM_WORDS(1), .OUT_REG(1'b1)) u_write_encoder (
        .clk, .reset, .valid_in(enc_valid_in), .data_in(commit_after_q),
        .inj_en(1'b0), .inj_mask(72'd0), .inj_word_mask(1'b0),
        .valid_out(enc_valid_out), .codeword_out(enc_codeword), `UNUSED_PIN (parity_out)
    );

    // Find a full-tag match before considering partition or allocating.
    // Every scanned way must be trusted. A UE, noncanonical clean row,
    // duplicate tag or wrong physical set cannot be treated as free.
    logic hit_found, free_found, bad_found, ue_found, ce_found;
    logic [WAY_W-1:0] hit_way, free_way, bad_way, ue_way, ce_way;
    always_comb begin
        hit_found = 1'b0; hit_way = '0;
        free_found = 1'b0; free_way = '0;
        bad_found = 1'b0; bad_way = '0;
        ue_found = 1'b0; ue_way = '0;
        ce_found = 1'b0; ce_way = '0;
        for (int w = 0; w < NUM_WAYS; ++w) begin
            // Only a known clean, canonical empty result is allocatable.
            // Unknown decoder/shape combinations also fail closed in simulation.
            case ({way_ue[w], way_ce[w], way_empty[w], way_live_here[w]})
                4'b1000, 4'b1100: if (!ue_found) begin
                    ue_found = 1'b1;
                    ue_way = WAY_W'(w);
                end
                4'b0100: if (!ce_found) begin
                    ce_found = 1'b1;
                    ce_way = WAY_W'(w);
                end
                4'b0010: if (!free_found) begin
                    free_found = 1'b1;
                    free_way = WAY_W'(w);
                end
                4'b0001: begin
                    if (way_decoded[w].line_tag == req_tag && !hit_found) begin
                        hit_found = 1'b1;
                        hit_way = WAY_W'(w);
                    end
                    for (int earlier = 0; earlier < NUM_WAYS; ++earlier) begin
                        if (earlier < w && way_live_here[earlier] && !bad_found
                            && way_decoded[earlier].line_tag == way_decoded[w].line_tag) begin
                            bad_found = 1'b1;
                            bad_way = WAY_W'(w);
                        end
                    end
                end
                default: if (!bad_found) begin
                    bad_found = 1'b1;
                    bad_way = WAY_W'(w);
                end
            endcase
        end
    end

    wire [WAY_W-1:0] candidate_way = hit_found ? hit_way : free_way;
    wire l2_clean_paired_dir_row_t candidate_row = way_decoded[candidate_way];
    wire l2_clean_pair_edit_t edit = l2_clean_pair_edit(candidate_row, way_ue[candidate_way],
        req_tag, req_q.partition, req_half, req_q.requester, req_q.op == CMD_GETS);

    logic plan_mutate, plan_park;
    reply_t plan_reply;
    always_comb begin
        plan_mutate = 1'b0;
        plan_park = 1'b0;
        if (ue_found) begin
            plan_reply = fault_reply(RSP_UNCORRECTABLE, ue_way, way_ce[ue_way], 1'b1, way_syndrome[ue_way]);
            plan_park = 1'b1;
        end else if (bad_found) begin
            plan_reply = fault_reply(RSP_INTEGRITY, bad_way, 1'b0, 1'b0, 8'd0);
            plan_park = 1'b1;
        end else if (ce_found) begin
            // Conservative single-transaction refusal, not writeback,
            // clearing, or an assertion that the bad bit was repaired.
            plan_reply = fault_reply(RSP_CORRECTABLE, ce_way, 1'b1, 1'b0, way_syndrome[ce_way]);
        end else if (hit_found && candidate_row.partition != req_q.partition) begin
            plan_reply = simple_reply(RSP_PARTITION_CONFLICT);
        end else if (!hit_found && (req_q.op != CMD_GETS || !free_found)) begin
            plan_reply = simple_reply(req_q.op == CMD_GETS ? RSP_NO_VACANCY : RSP_NO_LINE);
        end else if (req_q.op == CMD_INSPECT) begin
            plan_reply = row_reply(RSP_INSPECT_OK, candidate_way, candidate_row, candidate_row, 1'b0);
        end else begin
            case (edit.status)
                L2_CLEAN_PAIR_EDIT_WRITE: begin
                    plan_reply = row_reply(RSP_APPLIED, candidate_way, candidate_row, edit.next_row, 1'b0);
                    plan_mutate = 1'b1;
                end
                L2_CLEAN_PAIR_EDIT_UNCHANGED:
                    plan_reply = row_reply(RSP_ALREADY_READER, candidate_way, candidate_row, candidate_row, 1'b0);
                L2_CLEAN_PAIR_EDIT_NOT_READER:
                    plan_reply = simple_reply(RSP_NOT_READER);
                default: begin
                    plan_reply = fault_reply(RSP_INTEGRITY, candidate_way, 1'b0, 1'b0, 8'd0);
                    plan_park = 1'b1;
                end
            endcase
        end
    end

    wire verify_exact = !way_ce[commit_way_q] && !way_ue[commit_way_q] && way_canonical[commit_way_q]
        && way_raw_cw[commit_way_q] == commit_codeword_q && way_decoded[commit_way_q] == commit_after_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= S_INIT;
            req_q <= '0;
            result_q <= '0;
            init_done_q <= 1'b0;
            parked_q <= 1'b0;
            init_set_q <= '0;
            commit_way_q <= '0;
            commit_before_q <= '0;
            commit_after_q <= '0;
            commit_codeword_q <= '0;
        end else begin
            case (state_q)
                S_INIT: if (init_scrub) begin
                    if (init_set_q == SET_W'(NUM_SETS - 1)) begin
                        init_done_q <= 1'b1;
                        state_q <= S_IDLE;
                    end else begin
                        init_set_q <= init_set_q + 1'b1;
                    end
                end
                S_IDLE: if (cmd_take) begin
                    req_q <= '{op: cmd_op, id: cmd_id, addr: cmd_addr, partition: cmd_partition,
                        requester: cmd_requester, sector_mask: cmd_sector_mask};
                    if (cmd_shape) begin
                        state_q <= S_LOOKUP_READ;
                    end else begin
                        result_q <= simple_reply(RSP_BAD_COMMAND);
                        state_q <= S_HOLD;
                    end
                end
                S_LOOKUP_READ: state_q <= S_LOOKUP_DECODE;
                S_LOOKUP_DECODE: state_q <= S_LOOKUP_WAIT;
                S_LOOKUP_WAIT: if (&way_decode_valid) begin
                    if (plan_mutate) begin
                        commit_way_q <= plan_reply.way;
                        commit_before_q <= plan_reply.before_row;
                        commit_after_q <= plan_reply.after_row;
                        state_q <= S_ENCODE;
                    end else begin
                        result_q <= plan_reply;
                        if (plan_park)
                            parked_q <= 1'b1;
                        state_q <= S_HOLD;
                    end
                end
                S_ENCODE: state_q <= S_ENCODE_WAIT;
                S_ENCODE_WAIT: if (enc_valid_out) begin
                    commit_codeword_q <= enc_codeword;
                    state_q <= S_WRITE;
                end
                S_WRITE: state_q <= S_VERIFY_READ;
                S_VERIFY_READ: state_q <= S_VERIFY_DECODE;
                S_VERIFY_DECODE: state_q <= S_VERIFY_WAIT;
                S_VERIFY_WAIT: if (way_decode_valid[commit_way_q]) begin
                    if (verify_exact) begin
                        result_q <= row_reply(RSP_APPLIED, commit_way_q, commit_before_q,
                            way_decoded[commit_way_q], 1'b1);
                    end else begin
                        // A physical write already happened; this does
                        // not verify it and does not claim rollback.
                        parked_q <= 1'b1;
                        result_q <= fault_reply(RSP_COMMIT_UNVERIFIED, commit_way_q,
                            way_ce[commit_way_q], way_ue[commit_way_q], way_syndrome[commit_way_q]);
                    end
                    state_q <= S_HOLD;
                end
                S_HOLD: if (rsp_take)
                    state_q <= S_IDLE;
                default: begin
                    parked_q <= 1'b1;
                    state_q <= S_IDLE;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    logic [NUM_WAYS-1:0] proof_read_q, proof_decode_q;
    logic proof_enc_input_q, proof_encoded_q, proof_written_q, proof_verified_q, proof_hold_q;
    cmd_t proof_hold_command_q;
    reply_t proof_hold_reply_q;
    always_ff @(posedge clk) begin
        if (reset) begin
            proof_read_q <= '0;
            proof_decode_q <= '0;
            proof_enc_input_q <= 1'b0;
            proof_encoded_q <= 1'b0;
            proof_written_q <= 1'b0;
            proof_verified_q <= 1'b0;
            proof_hold_q <= 1'b0;
            proof_hold_command_q <= '0;
            proof_hold_reply_q <= '0;
        end else begin
            proof_read_q <= ram_read_en;
            proof_decode_q <= way_decode_in;
            proof_enc_input_q <= enc_valid_in;
            proof_hold_q <= rsp_valid && !rsp_ready;
            if (rsp_valid && !rsp_ready) begin
                proof_hold_command_q <= shown_command;
                proof_hold_reply_q <= shown_reply;
            end
            if (cmd_take) begin
                proof_encoded_q <= 1'b0;
                proof_written_q <= 1'b0;
                proof_verified_q <= 1'b0;
            end
            if (state_q == S_ENCODE_WAIT && enc_valid_out)
                proof_encoded_q <= 1'b1;
            if (|ram_write_en && commit_write)
                proof_written_q <= 1'b1;
            if (state_q == S_VERIFY_WAIT && way_decode_valid[commit_way_q] && verify_exact)
                proof_verified_q <= 1'b1;

            assert (!(|ram_read_en && |ram_write_en));
            if (init_scrub)
                assert (ram_write_en == '1 && ram_wdata == l2_ecc_encode(64'd0) && !init_done && !cmd_ready);
            if (|way_decode_in)
                assert (way_decode_in == proof_read_q);
            assert (way_decode_valid == proof_decode_q);
            assert (enc_valid_out == proof_enc_input_q);
            if (enc_valid_out)
                assert (enc_codeword == l2_ecc_encode(commit_after_q));
            if (commit_write) begin
                assert (proof_encoded_q && !proof_written_q && $onehot(ram_write_en));
                assert (ram_waddr == req_set && ram_wdata == commit_codeword_q && req_q.op != CMD_INSPECT);
                assert (commit_after_q.readers[!req_half] == commit_before_q.readers[!req_half]
                    && commit_after_q.half_live[!req_half] == commit_before_q.half_live[!req_half]);
            end
            if (verify_read)
                assert (proof_written_q && $onehot(ram_read_en) && ram_raddr == req_set);
            if (rsp_valid) begin
                assert (!cmd_ready && !(|ram_write_en));
                assert (rsp_commit_verified == (rsp_status == RSP_APPLIED));
                if (rsp_commit_verified)
                    assert (proof_written_q && proof_verified_q && rsp_way_valid);
                if (rsp_status inside {RSP_INSPECT_OK, RSP_ALREADY_READER})
                    assert (!proof_written_q && rsp_before_row == rsp_after_row && rsp_way_valid);
            end
            if (proof_hold_q)
                assert (rsp_valid && shown_command == proof_hold_command_q && shown_reply == proof_hold_reply_q);
        end
    end
`endif
endmodule
