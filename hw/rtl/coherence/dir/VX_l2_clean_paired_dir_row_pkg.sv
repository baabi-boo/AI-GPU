// SPDX-License-Identifier: Apache-2.0
//
// Compact permission payload for two clean local readers per sector.
// This is a distinct 64-bit data word, not the stock l2_dir_entry_t
// encoding. It does not encode dirty ownership, a transient or a grant.
// The real SRAM/SECDED user supplies decoded_ue; a zero returned payload
// with UE (or unknown integrity) must not become a free row.
package VX_l2_clean_paired_dir_row_pkg;
    typedef struct packed {
        logic [13:0] reserved;       // [63:50], always zero
        logic [40:0] line_tag;       // [49:9], full physical addr[47:7]
        logic [2:0] partition;       // [8:6], one partition for the line
        logic [1:0] half_live;       // [5:4], exact per-half reader nonempty
        logic [1:0][1:0] readers;    // [3:2] upper, [1:0] lower; bit n = core n
    } l2_clean_paired_dir_row_t;

    typedef enum logic [2:0] {
        L2_CLEAN_PAIR_EDIT_WRITE      = 3'd0,
        L2_CLEAN_PAIR_EDIT_UNCHANGED  = 3'd1,
        L2_CLEAN_PAIR_EDIT_NOT_READER = 3'd2,
        L2_CLEAN_PAIR_EDIT_WRONG_KEY  = 3'd3,
        L2_CLEAN_PAIR_EDIT_BAD_FIELDS = 3'd4,
        L2_CLEAN_PAIR_EDIT_INTEGRITY  = 3'd5
    } l2_clean_pair_edit_status_e;

    typedef struct packed {
        l2_clean_pair_edit_status_e status;
        l2_clean_paired_dir_row_t next_row;
    } l2_clean_pair_edit_t;

    function automatic bit l2_clean_pair_known_bit(input logic value);
        return (value === 1'b0) || (value === 1'b1);
    endfunction

    function automatic bit l2_clean_pair_row_canonical(
        input l2_clean_paired_dir_row_t row,
        input logic decoded_ue
    );
        logic [1:0] reader_live;
        reader_live = {|row.readers[1], |row.readers[0]};
        return (decoded_ue === 1'b0) && l2_clean_pair_known_bit(^row)
            && row.reserved == '0 && row.half_live == reader_live
            && (row.half_live != '0 || row == '0);
    endfunction

    function automatic bit l2_clean_pair_row_empty(
        input l2_clean_paired_dir_row_t row,
        input logic decoded_ue
    );
        return (decoded_ue === 1'b0) && (row === '0);
    endfunction

    function automatic bit l2_clean_pair_row_matches(
        input l2_clean_paired_dir_row_t row,
        input logic decoded_ue,
        input logic [40:0] line_tag,
        input logic [2:0] partition
    );
        return l2_clean_pair_row_canonical(row, decoded_ue) && row.half_live != '0
            && row.line_tag == line_tag && row.partition == partition;
    endfunction

    // Zero can mean either no reader or an invalid lookup. Check row
    // integrity and key separately before using this accessor.
    function automatic logic [1:0] l2_clean_pair_half_readers(
        input l2_clean_paired_dir_row_t row,
        input logic decoded_ue,
        input logic half
    );
        if (!l2_clean_pair_row_canonical(row, decoded_ue) || !l2_clean_pair_known_bit(half))
            return '0;
        return row.readers[half];
    endfunction

    // Form a proposed row edit for an already selected physical way.
    // Only EDIT_WRITE is a request to store next_row. Address admission,
    // tag uniqueness across ways, ECC CE policy, commit and response
    // payment belong to the caller and are not inferred by this function.
    function automatic l2_clean_pair_edit_t l2_clean_pair_edit(
        input l2_clean_paired_dir_row_t row,
        input logic decoded_ue,
        input logic [40:0] line_tag,
        input logic [2:0] partition,
        input logic half,
        input logic [4:0] requester,
        input logic add_reader
    );
        l2_clean_pair_edit_t result;
        logic [1:0] reader_bit;
        logic [1:0] selected;
        bit empty;

        result.next_row = row;
        result.status = L2_CLEAN_PAIR_EDIT_INTEGRITY;
        if (!l2_clean_pair_row_canonical(row, decoded_ue))
            return result;

        result.status = L2_CLEAN_PAIR_EDIT_BAD_FIELDS;
        if (!l2_clean_pair_known_bit(^{line_tag, partition})
            || !l2_clean_pair_known_bit(half) || !l2_clean_pair_known_bit(add_reader))
            return result;
        case (requester)
            5'd0: reader_bit = 2'b01;
            5'd1: reader_bit = 2'b10;
            default: return result;
        endcase

        empty = l2_clean_pair_row_empty(row, decoded_ue);
        if (!empty && !l2_clean_pair_row_matches(row, decoded_ue, line_tag, partition)) begin
            result.status = L2_CLEAN_PAIR_EDIT_WRONG_KEY;
            return result;
        end

        selected = l2_clean_pair_half_readers(row, decoded_ue, half);
        if (add_reader) begin
            if ((selected & reader_bit) != '0) begin
                result.status = L2_CLEAN_PAIR_EDIT_UNCHANGED;
                return result;
            end
            if (empty) begin
                result.next_row.line_tag = line_tag;
                result.next_row.partition = partition;
            end
            result.next_row.readers[half] = selected | reader_bit;
        end else begin
            if ((selected & reader_bit) == '0) begin
                result.status = L2_CLEAN_PAIR_EDIT_NOT_READER;
                return result;
            end
            result.next_row.readers[half] = selected & ~reader_bit;
        end
        result.next_row.half_live[half] = |result.next_row.readers[half];
        if (result.next_row.half_live == '0)
            result.next_row = '0;
        result.status = L2_CLEAN_PAIR_EDIT_WRITE;
        return result;
    endfunction
endpackage
