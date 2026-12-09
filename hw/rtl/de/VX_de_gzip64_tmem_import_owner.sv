// SPDX-License-Identifier: Apache-2.0
//
// Optional exclusive 64-byte gzip import into the stock TMEM full-word ST port.
// The wrapper owns coordinated reset and one genuine codec launch per reset.
// It keeps region 1 exclusive: warp 2, plain single buffer at columns 0..63,
// including row 3, with no other writer. A bank pulse is evidence only from
// the real full-write observer. No allocation, readback or rollback is implied.
module VX_de_gzip64_tmem_import_owner
    import VX_tmem_pkg::*;
(
    input  wire                                   clk,
    input  wire                                   reset,

    output wire                                   begin_ready,
    input  wire                                   begin_fire,
    input  wire [TMEM_TAG_W-1:0]                  begin_tag,
    input  wire [31:0]                            begin_source_bytes,

    input  wire                                   de_protocol_fault,
    input  wire                                   de_rsp_valid,
    output wire                                   de_rsp_ready,
    input  wire [TMEM_TAG_W-1:0]                  de_rsp_tag,
    input  wire [1:0]                             de_rsp_status,
    input  wire [511:0]                           de_rsp_record,
    input  wire                                   de_rsp_source_valid,
    input  wire [1:0]                             de_rsp_source_status,
    input  wire [31:0]                            de_rsp_source_bytes,
    input  wire                                   de_rsp_source_prefix_corrected,
    input  wire                                   de_rsp_gzip_valid,
    input  wire [2:0]                             de_rsp_gzip_status,
    input  wire [2:0]                             de_rsp_raw_error,
    input  wire [6:0]                             de_rsp_staged_bytes,

    output wire                                   st_req_valid,
    input  wire                                   st_req_ready,
    output wire [TMEM_TAG_W-1:0]                  st_req_tag,
    output wire [TMEM_REGION_ID_W-1:0]            st_req_region_id,
    output wire [4:0]                             st_req_warp_id,
    output wire [TMEM_ROW_W-1:0]                  st_req_row_base,
    output wire [TMEM_COL_W-1:0]                  st_req_col_base,
    output wire [7:0]                             st_req_num_rows,
    output wire [9:0]                             st_req_num_cols,
    output wire                                   st_req_col_major,
    output wire                                   st_req_cell32_mode,
    output wire [7:0][63:0]                       st_req_data,
    output wire [7:0][7:0]                        st_req_be,
    output wire                                   st_req_last,
    input  wire                                   st_ack_valid,
    output wire                                   st_ack_ready,
    input  wire [TMEM_TAG_W-1:0]                  st_ack_tag,
    input  wire [4:0]                             st_ack_warp_id,
    input  tmem_status_e                          st_ack_status,

    input  wire [TMEM_NUM_BANKS-1:0]              full_write_commit_valid,
    input  wire [7:0][TMEM_BANK_ADDR_W-1:0] full_write_commit_addr,
    input  wire [7:0][63:0]        full_write_commit_data,

    output wire                                   result_valid,
    input  wire                                   result_ready,
    output wire [TMEM_TAG_W-1:0]                  result_tag,
    output wire [1:0]                             result_status,
    output wire [1:0]                             result_de_status,
    output wire [2:0]                             result_gzip_status,
    output wire [2:0]                             result_raw_error,
    output wire                                   result_source_prefix_corrected,
    output wire                                   result_tmem_paid,
    output wire tmem_status_e                     result_tmem_status,
    output wire [7:0]                             result_write_mask,
    output wire                                   busy,
    output wire                                   parked,
    output wire                                   protocol_fault
);
    localparam logic [1:0] IMPORT_OK = 2'd0, DE_FAIL = 2'd1,
        STORE_FAIL = 2'd2, PROTOCOL_FAIL = 2'd3;
    localparam logic [1:0] DE_OK = 2'd0, DE_SOURCE_FAIL = 2'd1, DE_GZIP_FAIL = 2'd2;
    localparam logic [1:0] SOURCE_OK = 2'd0, SOURCE_BAD_SPAN = 2'd1, SOURCE_READ_ERROR = 2'd2;
    localparam logic [2:0] GZIP_OK = 3'd0, GZIP_RAW_ERROR = 3'd4;
    localparam logic [TMEM_REGION_ID_W-1:0] REGION = TMEM_REGION_ID_W'(1);
    localparam logic [4:0] WARP = 5'd2;
    localparam logic [TMEM_ROW_W-1:0] ROW = TMEM_ROW_W'(3);
    localparam logic [TMEM_COL_W-1:0] COLUMN = '0;
    localparam logic [TMEM_BANK_ADDR_W-1:0] WORD_ADDR = tmem_bank_word_addr(ROW, COLUMN);

    if (TMEM_TAG_W != 8 || TMEM_REGION_ID_W != 4 || TMEM_ROW_W != 7 || TMEM_COL_W != 9
        || TMEM_NUM_BANKS != 32 || TMEM_BANK_ADDR_W != 10 || TMEM_BANK_DEPTH_WORDS != 1024
        || TMEM_BANK_WIDTH_BITS != 64 || TMEM_BANK_WIDTH_BYTES != 8 || WORD_ADDR != 10'd24)
        begin : g_bad_geometry
        initial $fatal(1, "VX_de_gzip64_tmem_import_owner: incompatible fixed TMEM profile");
    end

    typedef enum logic [2:0] {IDLE, WAIT_DE, OFFER_STORE, WAIT_STORE, HOLD, PARK} state_t;
    state_t state_q;
    logic [TMEM_TAG_W-1:0] tag_q;
    logic [31:0] source_bytes_q;
    logic [511:0] record_q;
    logic [7:0] write_mask_q;
    logic [1:0] status_q, de_status_q;
    logic [2:0] gzip_status_q, raw_error_q;
    logic source_prefix_corrected_q, ack_paid_q;
    tmem_status_e ack_status_q;
    logic fault_q, de_refused_q, ack_refused_q;

    function automatic bit known_bit(input logic value);
        return (value === 1'b0) || (value === 1'b1);
    endfunction

    wire live = reset === 1'b0;
    wire de_owned = live && state_q == WAIT_DE && !de_refused_q
        && de_rsp_tag === tag_q && known_bit(^de_rsp_status);
    assign de_rsp_ready = de_owned && (de_rsp_valid === 1'b1);
    wire de_take = de_rsp_ready && de_rsp_valid;
    wire bad_de_head = live && (de_rsp_valid !== 1'b0) && !de_take;

    wire de_details_known = known_bit(^{de_rsp_source_valid, de_rsp_source_status,
        de_rsp_source_bytes, de_rsp_source_prefix_corrected, de_rsp_gzip_valid,
        de_rsp_gzip_status, de_rsp_raw_error, de_rsp_staged_bytes});
    wire de_complete_source = de_rsp_source_valid && de_rsp_source_status == SOURCE_OK
        && source_bytes_q != 32'd0 && de_rsp_source_bytes == source_bytes_q;
    wire de_complete_good = de_details_known && de_rsp_status == DE_OK && de_complete_source
        && de_rsp_gzip_valid && de_rsp_gzip_status == GZIP_OK && de_rsp_raw_error == 3'd0
        && de_rsp_staged_bytes == 7'd64 && known_bit(^de_rsp_record);
    wire de_source_failure = de_rsp_status == DE_SOURCE_FAIL && de_rsp_source_valid
        && ((!de_rsp_source_prefix_corrected || de_rsp_source_bytes != 32'd0)
            && ((de_rsp_source_status == SOURCE_BAD_SPAN && de_rsp_source_bytes == 32'd0)
                || (de_rsp_source_status == SOURCE_READ_ERROR && de_rsp_source_bytes < source_bytes_q)));
    wire de_gzip_failure = de_rsp_status == DE_GZIP_FAIL && de_complete_source
        && de_rsp_gzip_valid && de_rsp_gzip_status != GZIP_OK;
    wire de_clean_failure = de_details_known && (de_rsp_record === 512'd0) && de_rsp_staged_bytes <= 7'd64
        && (!de_rsp_gzip_valid || ((de_rsp_gzip_status == GZIP_RAW_ERROR) == (de_rsp_raw_error != 3'd0)))
        && (de_source_failure || de_gzip_failure);
    wire bad_de_record = de_take && !de_complete_good && !de_clean_failure;

    // Offer only a previously booked, checked DE record. A later fault
    // cannot retract the full offered ST or consume its receipt early.
    assign st_req_valid = live && state_q == OFFER_STORE;
    assign st_req_tag = tag_q;
    assign st_req_region_id = REGION;
    assign st_req_warp_id = WARP;
    assign st_req_row_base = ROW;
    assign st_req_col_base = COLUMN;
    assign st_req_num_rows = 8'd1;
    assign st_req_num_cols = 10'd8;
    assign st_req_col_major = 1'b0;
    assign st_req_cell32_mode = 1'b0;
    assign st_req_be = {8{8'hff}};
    assign st_req_last = 1'b1;
    wire store_take = st_req_valid && st_req_ready;

    wire store_owned = live && state_q == WAIT_STORE;
    wire ack_match = store_owned && !ack_paid_q && !ack_refused_q
        && st_ack_tag === tag_q && st_ack_warp_id === WARP && known_bit(^st_ack_status);
    assign st_ack_ready = ack_match && (st_ack_valid === 1'b1);
    wire ack_take = st_ack_valid && st_ack_ready;
    wire bad_ack_head = live && (st_ack_valid !== 1'b0) && !ack_take;
    wire ack_paid_after = ack_paid_q || ack_take;
    wire tmem_status_e ack_status_after = ack_take ? st_ack_status : ack_status_q;

    wire [7:0] write_take, bad_write;
    for (genvar b = 0; b < 8; ++b) begin : g_import_lane
        // The stock codec stages byte zero at the least-significant end.
        // Plain row 3, columns 0..7 select these same eight banks.
        assign st_req_data[b] = record_q[64*b +: 64];
        assign write_take[b] = store_owned && (full_write_commit_valid[b] === 1'b1)
            && !write_mask_q[b] && full_write_commit_addr[b] === WORD_ADDR
            && full_write_commit_data[b] === st_req_data[b];
        assign bad_write[b] = (full_write_commit_valid[b] !== 1'b0) && !write_take[b];
    end
    wire [7:0] write_mask_after = write_mask_q | write_take;
    wire bad_write_observer = live && ((|bad_write) || full_write_commit_valid[31:8] !== 24'd0);
    wire bad_store_failure = store_owned && ack_paid_after && ack_status_after != TMEM_STATUS_OK
        && write_mask_after != 8'd0;
    wire prior_fault_now = live && (de_protocol_fault !== 1'b0 || bad_de_head || bad_de_record
        || bad_ack_head || bad_write_observer || bad_store_failure);
    // Readiness is independent of begin_fire: the wrapper may directly
    // gate the real codec command with this readiness.
    assign begin_ready = live && state_q == IDLE && !fault_q && !prior_fault_now
        && known_bit(^{begin_tag, begin_source_bytes});
    wire begin_take = (begin_fire === 1'b1) && begin_ready;
    wire bad_begin = live && (begin_fire !== 1'b0) && !begin_take;
    wire fault_now = prior_fault_now || bad_begin;
    assign protocol_fault = live && (fault_q || fault_now);

    assign result_valid = live && state_q == HOLD;
    assign result_tag = result_valid ? tag_q : '0;
    assign result_status = result_valid ? status_q : IMPORT_OK;
    assign result_de_status = result_valid ? de_status_q : DE_OK;
    assign result_gzip_status = result_valid ? gzip_status_q : GZIP_OK;
    assign result_raw_error = result_valid ? raw_error_q : '0;
    assign result_source_prefix_corrected = result_valid && source_prefix_corrected_q;
    assign result_tmem_paid = result_valid && ack_paid_q;
    assign result_tmem_status = result_tmem_paid ? ack_status_q : TMEM_STATUS_OK;
    assign result_write_mask = result_valid ? write_mask_q : '0;
    wire result_take = result_valid && result_ready;
    assign busy = live && (state_q != IDLE || protocol_fault);
    assign parked = live && (protocol_fault || state_q == PARK
        || (state_q == HOLD && (status_q == STORE_FAIL || status_q == PROTOCOL_FAIL)));

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            tag_q <= '0;
            source_bytes_q <= '0;
            record_q <= '0;
            write_mask_q <= '0;
            status_q <= IMPORT_OK;
            de_status_q <= DE_OK;
            gzip_status_q <= GZIP_OK;
            raw_error_q <= '0;
            source_prefix_corrected_q <= 1'b0;
            ack_paid_q <= 1'b0;
            ack_status_q <= TMEM_STATUS_OK;
            fault_q <= 1'b0;
            de_refused_q <= 1'b0;
            ack_refused_q <= 1'b0;
        end else begin
            if (fault_now)
                fault_q <= 1'b1;
            if (bad_de_head)
                de_refused_q <= 1'b1;
            if (bad_ack_head)
                ack_refused_q <= 1'b1;

            case (state_q)
                IDLE: if (begin_take) begin
                    tag_q <= begin_tag;
                    source_bytes_q <= begin_source_bytes;
                    record_q <= '0;
                    write_mask_q <= '0;
                    status_q <= IMPORT_OK;
                    de_status_q <= DE_OK;
                    gzip_status_q <= GZIP_OK;
                    raw_error_q <= '0;
                    source_prefix_corrected_q <= 1'b0;
                    ack_paid_q <= 1'b0;
                    ack_status_q <= TMEM_STATUS_OK;
                    state_q <= WAIT_DE;
                end else if (fault_q || fault_now) begin
                    state_q <= PARK;
                end
                WAIT_DE: if (de_take) begin
                    de_status_q <= de_rsp_status;
                    if (de_details_known) begin
                        gzip_status_q <= de_rsp_gzip_valid ? de_rsp_gzip_status : GZIP_OK;
                        raw_error_q <= de_rsp_gzip_valid ? de_rsp_raw_error : 3'd0;
                        source_prefix_corrected_q <= de_rsp_source_valid && de_rsp_source_prefix_corrected;
                    end
                    if (fault_q || fault_now) begin
                        status_q <= PROTOCOL_FAIL;
                        state_q <= HOLD;
                    end else if (de_clean_failure) begin
                        status_q <= DE_FAIL;
                        state_q <= HOLD;
                    end else begin
                        record_q <= de_rsp_record;
                        state_q <= OFFER_STORE;
                    end
                end
                OFFER_STORE: if (store_take)
                    state_q <= WAIT_STORE;
                WAIT_STORE: begin
                    write_mask_q <= write_mask_after;
                    if (ack_take) begin
                        ack_paid_q <= 1'b1;
                        ack_status_q <= st_ack_status;
                    end
                    if (ack_paid_after) begin
                        if (fault_q || fault_now) begin
                            status_q <= PROTOCOL_FAIL;
                            state_q <= HOLD;
                        end else if (ack_status_after != TMEM_STATUS_OK) begin
                            status_q <= STORE_FAIL;
                            state_q <= HOLD;
                        end else if (&write_mask_after) begin
                            status_q <= IMPORT_OK;
                            state_q <= HOLD;
                        end
                    end
                end
                HOLD: if (result_take) begin
                    state_q <= parked ? PARK : IDLE;
                end
                PARK: begin end
                default: begin
                    fault_q <= 1'b1;
                    state_q <= PARK;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        st_req_valid && !st_req_ready |=> st_req_valid && $stable({st_req_tag, st_req_data}));
    assert property (@(posedge clk) disable iff (reset)
        result_valid && !result_ready |=> result_valid && $stable({
            result_tag, result_status, result_de_status, result_gzip_status, result_raw_error,
            result_source_prefix_corrected, result_tmem_paid, result_tmem_status, result_write_mask}));
    assert property (@(posedge clk) disable iff (reset)
        st_req_valid |-> de_status_q == DE_OK && !result_valid);
    assert property (@(posedge clk) disable iff (reset)
        (ack_take || |write_take) |-> store_owned);
    assert property (@(posedge clk) disable iff (reset)
        result_valid && result_status == IMPORT_OK |-> result_tmem_paid
        && result_tmem_status == TMEM_STATUS_OK && result_write_mask == 8'hff);
    assert property (@(posedge clk) disable iff (reset)
        result_valid && result_status == DE_FAIL |-> !result_tmem_paid && result_write_mask == 8'd0);
`endif
endmodule
