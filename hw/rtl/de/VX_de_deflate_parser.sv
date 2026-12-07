// SPDX-License-Identifier: Apache-2.0

// RFC 1951 raw DEFLATE parser. It accepts a single stream of stored, fixed
// and dynamic blocks, outputting literals and LZ77 references in order.
// History persists across block boundaries in the containing engine.
module VX_de_deflate_parser (
    input  wire        clk,
    input  wire        reset,
    input  wire        start,
    input  wire        step,
    input  wire [31:0] input_remaining,
    input  wire [31:0] output_remaining,
    input  wire        in_valid,
    output wire        in_ready,
    input  wire [7:0]  in_data,
    output wire        op_valid,
    input  wire        op_ready,
    output wire        op_copy,
    output wire [7:0]  op_literal,
    output wire [31:0] op_length,
    output wire [31:0] op_distance,
    output wire        done,
    output reg  [2:0]  error
);
    localparam [2:0] OK = 0, FORMAT = 1, SIZE = 2;
    localparam [1:0] META = 0, LIT = 1, DIST = 2;
    typedef enum logic [4:0] {
        IDLE, HEADER, BLOCK_END, DONE,
        STORED_ALIGN, STORED_LEN, STORED_NLEN, STORED_BYTE,
        DYN_HEADER, DYN_CLEN, DYN_REPEAT, DYN_WRITE,
        BUILD_CLEAR, BUILD_COUNT, BUILD_CODES, BUILD_SORT,
        DECODE, SYMBOL, LENGTH_EXTRA, DIST_EXTRA, EMIT_LITERAL, EMIT_COPY
    } state_t;
    state_t state;

    reg final_block, use_fixed, empty_distance;
    reg [23:0] bitbuf;
    reg [4:0] buffered;
    reg [4:0] bits_needed;
    reg need_field;
    reg [15:0] stored_left;
    reg [8:0] lit_count, list_pos;
    reg [5:0] dist_count;
    reg [4:0] clen_count, clen_pos;
    reg [3:0] clen_lengths [0:18];
    reg [3:0] dynamic_lengths [0:317];
    reg [3:0] prev_length, write_length;
    reg [7:0] repeat_count;

    // Canonical-code lookup by length. Symbol lists are ordered by (length,
    // ordinal). They are built sequentially, so there is no parallel decoder
    // comparing a prefix against every symbol in the alphabet.
    reg [1:0] build_tree, decode_tree;
    reg [8:0] build_scan, build_symbols;
    reg [3:0] build_len;
    reg [8:0] histogram [0:15];
    reg [8:0] sort_cursor [0:15];
    reg [15:0] build_first;
    reg [8:0] build_base, nonzero_count;
    reg [3:0] max_code_len;
    reg [15:0] first_code [0:2][0:15];
    reg [8:0] code_count [0:2][0:15];
    reg [8:0] base_index [0:2][0:15];
    reg [4:0] meta_sorted [0:18];
    reg [8:0] lit_sorted [0:285];
    reg [4:0] dist_sorted [0:31];

    reg [3:0] prefix_len;
    reg [13:0] prefix;
    reg [8:0] symbol;
    reg [8:0] match_length;
    reg [15:0] match_distance;
    reg [3:0] extra_width;

    function automatic [4:0] clen_symbol(input [4:0] pos);
        case (pos)
             0: clen_symbol = 16;
             1: clen_symbol = 17;
             2: clen_symbol = 18;
             3: clen_symbol = 0;
             4: clen_symbol = 8;
             5: clen_symbol = 7;
             6: clen_symbol = 9;
             7: clen_symbol = 6;
             8: clen_symbol = 10;
             9: clen_symbol = 5;
            10: clen_symbol = 11;
            11: clen_symbol = 4;
            12: clen_symbol = 12;
            13: clen_symbol = 3;
            14: clen_symbol = 13;
            15: clen_symbol = 2;
            16: clen_symbol = 14;
            17: clen_symbol = 1;
            default: clen_symbol = 15;
        endcase
    endfunction

    function automatic [3:0] length_bits(input [8:0] code);
        if (code < 265 || code == 285)
            length_bits = 0;
        else
            length_bits = 4'(((code - 9'd265) >> 2) + 9'd1);
    endfunction

    function automatic [8:0] length_base(input [8:0] code);
        reg [1:0] n;
        begin
            n = 2'(code - 9'd265);
            if (code < 265)
                length_base = code - 9'd254;
            else if (code == 285)
                length_base = 258;
            else
                length_base = ((9'd4 + {7'b0, n}) << length_bits(code)) + 9'd3;
        end
    endfunction

    function automatic [3:0] distance_bits(input [4:0] code);
        if (code < 4)
            distance_bits = 0;
        else
            distance_bits = 4'((code - 5'd2) >> 1);
    endfunction

    function automatic [15:0] distance_base(input [4:0] code);
        if (code < 4)
            distance_base = {11'b0, code} + 16'd1;
        else
            distance_base = ({14'b0, 1'b1, code[0]} << distance_bits(code)) + 16'd1;
    endfunction

    wire [15:0] field_mask = (16'd1 << bits_needed) - 16'd1;
    wire [15:0] field = bitbuf[15:0] & field_mask;
    wire field_available = buffered >= bits_needed;
    wire in_fire = in_valid && in_ready;
    wire op_fire = op_valid && op_ready;
    wire advance_field = step && need_field && field_available
                          && (state != STORED_BYTE || op_ready);

    assign in_ready = step && need_field && !field_available && input_remaining != 0;
    assign op_valid = step && (state == EMIT_LITERAL || state == EMIT_COPY ||
                               (state == STORED_BYTE && field_available));
    assign op_copy = (state == EMIT_COPY);
    assign op_literal = (state == STORED_BYTE) ? bitbuf[7:0] : symbol[7:0];
    assign op_length = {23'b0, match_length};
    assign op_distance = {16'b0, match_distance};
    assign done = (state == DONE);

    always_comb begin
        bits_needed = 0;
        need_field = 1;
        case (state)
            HEADER:       bits_needed = 3;
            STORED_ALIGN: bits_needed = {2'b0, buffered[2:0]};
            STORED_LEN,
            STORED_NLEN:  bits_needed = 16;
            STORED_BYTE:  bits_needed = 8;
            DYN_HEADER:   bits_needed = 14;
            DYN_CLEN:     bits_needed = 3;
            DYN_REPEAT:   bits_needed = (symbol == 16) ? 5'd2 : (symbol == 17) ? 5'd3 : 5'd7;
            DECODE:       bits_needed = 1;
            LENGTH_EXTRA,
            DIST_EXTRA:   bits_needed = {1'b0, extra_width};
            default:      need_field = 0;
        endcase
    end

    wire [8:0] total_lengths = lit_count + {3'b0, dist_count};
    wire [8:0] length_index = (build_tree == DIST) ? lit_count + build_scan : build_scan;
    wire [3:0] scanned_len = (build_tree == META)
                           ? clen_lengths[build_scan[4:0]] : dynamic_lengths[length_index];
    wire [16:0] code_end = {1'b0, build_first} + {8'b0, histogram[build_len]};
    wire [16:0] code_limit = 17'd1 << build_len;
    wire incomplete_tree = (code_end != code_limit) &&
                           !(build_tree != META && nonzero_count == 1 && max_code_len == 1) &&
                           !(build_tree == DIST && nonzero_count == 0);
    wire [7:0] extra_repeat = {1'b0, field[6:0]} + ((symbol == 18) ? 8'd11 : 8'd3);

    wire [3:0] next_prefix_len = prefix_len + 4'd1;
    wire [14:0] next_prefix = {prefix[13:0], bitbuf[0]};
    wire [15:0] first = first_code[decode_tree][next_prefix_len];
    wire [15:0] delta = {1'b0, next_prefix} - first;
    wire [8:0] symbol_index = base_index[decode_tree][next_prefix_len] + delta[8:0];
    reg [8:0] picked_symbol;
    reg found_symbol;
    reg [3:0] last_prefix_len;

    always_comb begin
        found_symbol = 0;
        picked_symbol = 0;
        last_prefix_len = (decode_tree == META) ? 4'd7 : 4'd15;
        if (use_fixed) begin
            if (decode_tree == DIST) begin
                last_prefix_len = 5;
                found_symbol = (next_prefix_len == 5);
                picked_symbol = {4'b0, next_prefix[4:0]};
            end else begin
                last_prefix_len = 9;
                if (next_prefix_len == 7 && next_prefix < 24) begin
                    found_symbol = 1;
                    picked_symbol = 9'd256 + next_prefix[8:0];
                end else if (next_prefix_len == 8 && next_prefix >= 48 && next_prefix < 192) begin
                    found_symbol = 1;
                    picked_symbol = next_prefix[8:0] - 9'd48;
                end else if (next_prefix_len == 8 && next_prefix >= 192 && next_prefix < 200) begin
                    found_symbol = 1;
                    picked_symbol = 9'd280 + (next_prefix[8:0] - 9'd192);
                end else if (next_prefix_len == 9 && next_prefix >= 400) begin
                    found_symbol = 1;
                    picked_symbol = 9'd144 + (next_prefix[8:0] - 9'd400);
                end
            end
        end else if ({1'b0, next_prefix} >= first &&
                     delta < {7'b0, code_count[decode_tree][next_prefix_len]}) begin
            found_symbol = 1;
            case (decode_tree)
                META: picked_symbol = {4'b0, meta_sorted[symbol_index[4:0]]};
                LIT:  picked_symbol = lit_sorted[symbol_index];
                DIST: picked_symbol = {4'b0, dist_sorted[symbol_index[4:0]]};
                default: picked_symbol = 0;
            endcase
        end
    end

    always_ff @(posedge clk) begin
        if (reset || start) begin
            state          <= !start ? IDLE : HEADER;
            error          <= OK;
            final_block    <= 0;
            use_fixed      <= 0;
            empty_distance <= 0;
            bitbuf         <= 0;
            buffered       <= 0;
            stored_left    <= 0;
            lit_count      <= 0;
            dist_count     <= 0;
            clen_count     <= 0;
            clen_pos       <= 0;
            list_pos       <= 0;
            repeat_count   <= 0;
            prev_length    <= 0;
            write_length   <= 0;
            build_tree     <= META;
            decode_tree    <= META;
            build_scan     <= 0;
            build_symbols  <= 0;
            build_len      <= 0;
            build_first    <= 0;
            build_base     <= 0;
            nonzero_count  <= 0;
            max_code_len   <= 0;
            prefix         <= 0;
            prefix_len     <= 0;
            symbol         <= 0;
            match_length   <= 0;
            match_distance <= 0;
            extra_width    <= 0;
        end else if (step) begin
            if (in_fire) begin
                bitbuf <= bitbuf | ({16'b0, in_data} << buffered);
                buffered <= buffered + 5'd8;
            end else if (advance_field) begin
                bitbuf <= bitbuf >> bits_needed;
                buffered <= buffered - bits_needed;
            end

            if (need_field && !field_available && input_remaining == 0) begin
                error <= FORMAT;
                state <= DONE;
            end else begin
                case (state)
                    HEADER: if (advance_field) begin
                        final_block <= field[0];
                        case (field[2:1])
                            2'd0: state <= STORED_ALIGN;
                            2'd1: begin
                                use_fixed <= 1;
                                decode_tree <= LIT;
                                state <= DECODE;
                            end
                            2'd2: begin
                                use_fixed <= 0;
                                state <= DYN_HEADER;
                            end
                            default: begin
                                error <= FORMAT;
                                state <= DONE;
                            end
                        endcase
                    end
                    BLOCK_END: state <= final_block ? DONE : HEADER;
                    STORED_ALIGN: if (advance_field) state <= STORED_LEN;
                    STORED_LEN: if (advance_field) begin
                        stored_left <= field;
                        state <= STORED_NLEN;
                    end
                    STORED_NLEN: if (advance_field) begin
                        if (field != ~stored_left) begin
                            error <= FORMAT;
                            state <= DONE;
                        end else if ({16'b0, stored_left} > output_remaining) begin
                            error <= SIZE;
                            state <= DONE;
                        end else begin
                            state <= stored_left == 0 ? BLOCK_END : STORED_BYTE;
                        end
                    end
                    STORED_BYTE: if (op_fire) begin
                        stored_left <= stored_left - 16'd1;
                        if (stored_left == 1) state <= BLOCK_END;
                    end
                    DYN_HEADER: if (advance_field) begin
                        if (field[4:0] > 29) begin
                            error <= FORMAT;
                            state <= DONE;
                        end else begin
                            lit_count <= {4'b0, field[4:0]} + 9'd257;
                            dist_count <= {1'b0, field[9:5]} + 6'd1;
                            clen_count <= {1'b0, field[13:10]} + 5'd4;
                            clen_pos <= 0;
                            for (integer i = 0; i < 19; ++i) clen_lengths[i] <= 0;
                            state <= DYN_CLEN;
                        end
                    end
                    DYN_CLEN: if (advance_field) begin
                        clen_lengths[clen_symbol(clen_pos)] <= {1'b0, field[2:0]};
                        clen_pos <= clen_pos + 5'd1;
                        if (clen_pos + 5'd1 == clen_count) begin
                            build_tree <= META;
                            build_symbols <= 9'd19;
                            state <= BUILD_CLEAR;
                        end
                    end
                    BUILD_CLEAR: begin
                        for (integer i = 0; i < 16; ++i) histogram[i] <= 0;
                        build_scan <= 0;
                        nonzero_count <= 0;
                        max_code_len <= 0;
                        state <= BUILD_COUNT;
                    end
                    BUILD_COUNT: begin
                        if (scanned_len != 0) begin
                            histogram[scanned_len] <= histogram[scanned_len] + 9'd1;
                            nonzero_count <= nonzero_count + 9'd1;
                            if (scanned_len > max_code_len) max_code_len <= scanned_len;
                        end
                        build_scan <= build_scan + 9'd1;
                        if (build_scan + 9'd1 == build_symbols) begin
                            build_len <= 4'd1;
                            build_first <= 0;
                            build_base <= 0;
                            state <= BUILD_CODES;
                        end
                    end
                    BUILD_CODES: begin
                        if (code_end > code_limit || (build_len == 15 && incomplete_tree)) begin
                            error <= FORMAT;
                            state <= DONE;
                        end else begin
                            code_count[build_tree][build_len] <= histogram[build_len];
                            first_code[build_tree][build_len] <= build_first;
                            base_index[build_tree][build_len] <= build_base;
                            sort_cursor[build_len] <= build_base;
                            build_first <= {code_end[14:0], 1'b0};
                            build_base <= build_base + histogram[build_len];
                            build_len <= build_len + 4'd1;
                            if (build_len == 15) begin
                                build_scan <= 0;
                                state <= BUILD_SORT;
                            end
                        end
                    end
                    BUILD_SORT: begin
                        if (scanned_len != 0) begin
                            case (build_tree)
                                META: meta_sorted[sort_cursor[scanned_len][4:0]] <= build_scan[4:0];
                                LIT:  lit_sorted[sort_cursor[scanned_len]] <= build_scan;
                                DIST: dist_sorted[sort_cursor[scanned_len][4:0]] <= build_scan[4:0];
                                default: begin end
                            endcase
                            sort_cursor[scanned_len] <= sort_cursor[scanned_len] + 9'd1;
                        end
                        build_scan <= build_scan + 9'd1;
                        if (build_scan + 9'd1 == build_symbols) begin
                            case (build_tree)
                                META: begin
                                    decode_tree <= META;
                                    list_pos <= 0;
                                    prev_length <= 0;
                                    state <= DECODE;
                                end
                                LIT: begin
                                    build_tree <= DIST;
                                    build_symbols <= {3'b0, dist_count};
                                    state <= BUILD_CLEAR;
                                end
                                default: begin
                                    empty_distance <= nonzero_count == 0;
                                    decode_tree <= LIT;
                                    state <= DECODE;
                                end
                            endcase
                        end
                    end
                    DECODE: if (advance_field) begin
                        if (found_symbol) begin
                            symbol <= picked_symbol;
                            prefix <= 0;
                            prefix_len <= 0;
                            state <= SYMBOL;
                        end else if (next_prefix_len == last_prefix_len) begin
                            error <= FORMAT;
                            state <= DONE;
                        end else begin
                            prefix <= next_prefix[13:0];
                            prefix_len <= next_prefix_len;
                        end
                    end
                    SYMBOL: begin
                        case (decode_tree)
                            META: begin
                                if (symbol < 16) begin
                                    write_length <= symbol[3:0];
                                    repeat_count <= 1;
                                    state <= DYN_WRITE;
                                end else if (symbol == 16 && list_pos == 0) begin
                                    error <= FORMAT;
                                    state <= DONE;
                                end else begin
                                    write_length <= (symbol == 16) ? prev_length : 4'd0;
                                    state <= DYN_REPEAT;
                                end
                            end
                            LIT: begin
                                if (symbol < 256) begin
                                    state <= EMIT_LITERAL;
                                end else if (symbol == 256) begin
                                    state <= BLOCK_END;
                                end else if (symbol > 285 || (!use_fixed && empty_distance)) begin
                                    error <= FORMAT;
                                    state <= DONE;
                                end else begin
                                    match_length <= length_base(symbol);
                                    extra_width <= length_bits(symbol);
                                    state <= LENGTH_EXTRA;
                                end
                            end
                            default: begin
                                if (symbol > 29) begin
                                    error <= FORMAT;
                                    state <= DONE;
                                end else begin
                                    match_distance <= distance_base(symbol[4:0]);
                                    extra_width <= distance_bits(symbol[4:0]);
                                    state <= DIST_EXTRA;
                                end
                            end
                        endcase
                    end
                    DYN_REPEAT: if (advance_field) begin
                        if ({1'b0, list_pos} + {2'b0, extra_repeat} > {1'b0, total_lengths}) begin
                            error <= FORMAT;
                            state <= DONE;
                        end else begin
                            repeat_count <= extra_repeat;
                            state <= DYN_WRITE;
                        end
                    end
                    DYN_WRITE: begin
                        dynamic_lengths[list_pos] <= write_length;
                        prev_length <= write_length;
                        repeat_count <= repeat_count - 8'd1;
                        list_pos <= list_pos + 9'd1;
                        if (list_pos + 9'd1 == total_lengths) begin
                            // An end-of-block symbol is mandatory even for
                            // literal-only (empty distance tree) blocks.
                            if (dynamic_lengths[256] == 0) begin
                                error <= FORMAT;
                                state <= DONE;
                            end else begin
                                build_tree <= LIT;
                                build_symbols <= lit_count;
                                state <= BUILD_CLEAR;
                            end
                        end else if (repeat_count == 1) begin
                            state <= DECODE;
                        end
                    end
                    LENGTH_EXTRA: if (advance_field) begin
                        if (symbol == 284 && field[4:0] == 31) begin
                            error <= FORMAT;
                            state <= DONE;
                        end else begin
                            match_length <= match_length + field[8:0];
                            decode_tree <= DIST;
                            state <= DECODE;
                        end
                    end
                    DIST_EXTRA: if (advance_field) begin
                        match_distance <= match_distance + field;
                        state <= EMIT_COPY;
                    end
                    EMIT_LITERAL, EMIT_COPY: if (op_fire) begin
                        decode_tree <= LIT;
                        state <= DECODE;
                    end
                    default: begin end
                endcase
            end
        end
    end
endmodule
