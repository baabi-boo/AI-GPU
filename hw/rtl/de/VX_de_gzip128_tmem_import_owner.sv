// SPDX-License-Identifier: Apache-2.0

// Optional one-shot import from a checked 128-byte gzip record. The mount
// supplies the actual codec launch and an exclusive plain region 1 / warp 2
// allocation. This block owns two serial stock stores, not allocation, media
// readback, rollback, or recovery. Dedicated registered terminal routes and
// the same coordinated reset are required; stock ACKs do not carry epochs.
// An unowned terminal quarantines that return route. Missing matching
// evidence can leave the accepted job parked with debt, not an invented pay.
module VX_de_gzip128_tmem_import_owner
    import VX_tmem_pkg::*;
#(
    parameter bit USE_VERIFIED_RAW_RECORD = 1'b0,
    parameter bit DYNAMIC_RECORD_CODEC = 1'b0,
    parameter bit REQUIRE_WRITE_ORIGIN = 1'b0
)
(
    input  wire                                  clk,
    input  wire                                  reset,
    input  wire                                  allocation_live,
    output wire                                  begin_ready,
    input  wire                                  begin_fire,
    input  wire [31:0]                           begin_epoch,
    input  wire [TMEM_TAG_W-1:0]                  begin_tag,
    input  wire [31:0]                           begin_source_bytes,

    input  wire                                  de_protocol_fault,
    input  wire                                  de_terminal_allow,
    input  wire                                  de_rsp_valid,
    output wire                                  de_rsp_ready,
    input  wire [TMEM_TAG_W-1:0]                  de_rsp_tag,
    input  wire [1:0]                            de_rsp_status,
    input  wire [1023:0]                         de_rsp_record,
    input  wire                                  de_rsp_source_valid,
    input  wire [1:0]                            de_rsp_source_status,
    input  wire [31:0]                           de_rsp_source_bytes,
    input  wire                                  de_rsp_source_prefix_corrected,
    input  wire                                  de_rsp_gzip_valid,
    input  wire [2:0]                            de_rsp_gzip_status,
    input  wire [2:0]                            de_rsp_raw_error,
    input  wire [7:0]                            de_rsp_staged_bytes,

    output wire                                  st_req_valid,
    input  wire                                  st_req_ready,
    output wire [TMEM_TAG_W-1:0]                  st_req_tag,
    output wire [TMEM_REGION_ID_W-1:0]            st_req_region_id,
    output wire [4:0]                            st_req_warp_id,
    output wire [TMEM_ROW_W-1:0]                  st_req_row_base,
    output wire [TMEM_COL_W-1:0]                  st_req_col_base,
    output wire [7:0]                            st_req_num_rows,
    output wire [9:0]                            st_req_num_cols,
    output wire                                  st_req_col_major,
    output wire                                  st_req_cell32_mode,
    output wire [7:0][63:0]                      st_req_data,
    output wire [7:0][7:0]                       st_req_be,
    output wire                                  st_req_last,
    input  wire                                  st_terminal_allow,
    input  wire                                  st_ack_valid,
    output wire                                  st_ack_ready,
    input  wire [TMEM_TAG_W-1:0]                  st_ack_tag,
    input  wire [4:0]                            st_ack_warp_id,
    input  tmem_status_e                         st_ack_status,

    input  wire [TMEM_NUM_BANKS-1:0]             full_write_commit_valid,
    input  wire [7:0][TMEM_BANK_ADDR_W-1:0]       full_write_commit_addr,
    input  wire [7:0][63:0]                      full_write_commit_data,
    input  wire [TMEM_NUM_BANKS-1:0]             full_write_origin_valid,
    input  wire [TMEM_NUM_BANKS-1:0]             full_write_origin_conflict,
    input  wire [7:0][TMEM_TAG_W+4:0]            full_write_origin_token,

    output wire                                  result_valid,
    input  wire                                  result_ready,
    output wire [31:0]                           result_epoch,
    output wire [TMEM_TAG_W-1:0]                  result_tag,
    output wire [1:0]                            result_status,
    output wire                                  result_de_paid,
    output wire [1:0]                            result_de_status,
    output wire [2:0]                            result_gzip_status,
    output wire [2:0]                            result_raw_error,
    output wire                                  result_source_prefix_corrected,
    output wire [1:0]                            result_tmem_paid,
    output wire tmem_status_e [1:0]               result_tmem_status,
    output wire [1:0][7:0]                       result_write_mask,
    output wire [1:0]                            result_row_qualified,
    output wire                                  published,
    output wire [31:0]                           published_epoch,
    output wire                                  busy,
    output wire                                  parked,
    output wire                                  protocol_fault,

    // Appended optional checked raw path. Do not reinterpret a raw codec
    // terminal as a GZIP verdict or reuse the old embedded-deflate status.
    input  wire [31:0]                           begin_expected_crc32,
    input  wire [31:0]                           verified_raw_epoch,
    input  wire                                  verified_raw_codec_paid,
    input  wire [2:0]                            verified_raw_codec_status,
    input  wire                                  verified_raw_decoder_paid,
    input  wire [2:0]                            verified_raw_decoder_status,
    input  wire [31:0]                           verified_raw_crc32,
    output wire                                  result_verified_raw_codec_paid,
    output wire [2:0]                            result_verified_raw_codec_status,
    output wire                                  result_verified_raw_decoder_paid,
    output wire [2:0]                            result_verified_raw_decoder_status,
    input  wire [1:0]                            begin_record_codec,
    input  wire [1:0]                            de_rsp_record_codec,
    input  wire                                  de_rsp_local_rejected,
    output wire [1:0]                            result_record_codec,
    input wire terminal_take,
    input wire [31:0] terminal_epoch,
    output wire terminal_ready
);
    localparam logic [1:0] IMPORT_OK = 2'd0, DE_FAIL = 2'd1,
        STORE_FAIL = 2'd2, PROTOCOL_FAIL = 2'd3;
    localparam logic [1:0] DE_OK = 2'd0, DE_SOURCE_FAIL = 2'd1, DE_GZIP_FAIL = 2'd2;
    localparam logic [1:0] SOURCE_OK = 2'd0, SOURCE_BAD_SPAN = 2'd1, SOURCE_READ_ERROR = 2'd2;
    localparam logic [2:0] GZIP_OK = 3'd0, GZIP_BAD_LENGTH = 3'd1, GZIP_RAW_ERROR = 3'd4;
    localparam logic [31:0] MIN_GZIP_BYTES = 32'd20;

    localparam logic [TMEM_REGION_ID_W-1:0] REGION = TMEM_REGION_ID_W'(1);
    localparam logic [4:0] WARP = 5'd2;
    localparam logic [TMEM_ROW_W-1:0] LOWER_ROW = TMEM_ROW_W'(3), UPPER_ROW = TMEM_ROW_W'(6);
    localparam logic [TMEM_COL_W-1:0] COLUMN = '0;
    localparam logic [TMEM_BANK_ADDR_W-1:0] LOWER_WORD = tmem_bank_word_addr(LOWER_ROW, COLUMN);
    localparam logic [TMEM_BANK_ADDR_W-1:0] UPPER_WORD = tmem_bank_word_addr(UPPER_ROW, COLUMN);

    function automatic bit plain_row_ok(input logic [TMEM_ROW_W-1:0] row);
        for (int i = 0; i < 8; ++i) begin
            if (tmem_swizzled_bank(row, TMEM_COL_W'(i), TMEM_SWIZZLE_NONE) != TMEM_BANK_ID_W'(i)
                || tmem_bank_word_addr(row, TMEM_COL_W'(i)) != tmem_bank_word_addr(row, COLUMN))
                return 1'b0;
        end
        return 1'b1;
    endfunction
    if (TMEM_TAG_W != 8 || TMEM_REGION_ID_W != 4 || TMEM_ROW_W != 7 || TMEM_COL_W != 9
        || TMEM_NUM_BANKS != 32 || TMEM_BANK_ADDR_W != 10 || TMEM_BANK_DEPTH_WORDS != 1024
        || TMEM_BANK_WIDTH_BITS != 64 || TMEM_BANK_WIDTH_BYTES != 8
        || LOWER_WORD != 10'd24 || UPPER_WORD != 10'd48
        || !plain_row_ok(LOWER_ROW) || !plain_row_ok(UPPER_ROW))
        begin : g_bad_geometry
        initial $fatal(1, "VX_de_gzip128_tmem_import_owner: incompatible fixed TMEM profile");
    end

    typedef enum logic [2:0] {IDLE, WAIT_DE, OFFER_ST, WAIT_ST, HOLD, DONE, PARK} phase_t;
    phase_t phase_q;
    logic [31:0] epoch_q, source_bytes_q;
    logic [TMEM_TAG_W-1:0] tag_q;
    logic upper_q;
    logic [1:0][7:0][63:0] rows_q;
    logic [1:0][7:0] write_mask_q;
    logic [1:0] ack_paid_q, row_qualified_q;
    tmem_status_e [1:0] ack_status_q;
    logic [1:0] status_q, de_status_q;
    logic [2:0] gzip_status_q, raw_error_q;
    logic [31:0] expected_crc_q;
    logic use_raw_q;
    logic [1:0] record_codec_q;
    logic verified_raw_codec_paid_q, verified_raw_decoder_paid_q;
    logic [2:0] verified_raw_codec_status_q, verified_raw_decoder_status_q;
    logic de_paid_q, source_prefix_corrected_q, published_q;
    logic fault_q, de_refused_q, ack_refused_q, st_held_q;

    function automatic bit known_bit(input logic value);
        return (value === 1'b0) || (value === 1'b1);
    endfunction

    wire live = reset === 1'b0;
    wire active_scope = phase_q == WAIT_DE || phase_q == OFFER_ST || phase_q == WAIT_ST || phase_q == HOLD;
    wire allocation_ok = allocation_live === 1'b1;
    wire bad_allocation = (active_scope || published_q) && !allocation_ok;
    wire terminal_owned = (terminal_take === 1'b1) && terminal_ready;
    wire bad_terminal = live && (terminal_take !== 1'b0) && !terminal_owned;

    // A matching known transport terminal can pay even if its contents are
    // unusable. The record itself is captured only after all checks pass.
    wire de_offered = de_rsp_valid === 1'b1;
    wire de_owned = phase_q == WAIT_DE && !de_refused_q
        && (de_rsp_tag === tag_q) && known_bit(^de_rsp_status);
    assign de_rsp_ready = live && de_offered && de_owned && (de_terminal_allow === 1'b1);
    wire de_take = de_offered && de_rsp_ready;
    wire bad_de_head = (de_rsp_valid !== 1'b0) && (!de_offered || !de_owned);

    wire de_details_known = known_bit(^{de_rsp_source_valid, de_rsp_source_status,
        de_rsp_source_bytes, de_rsp_source_prefix_corrected, de_rsp_gzip_valid,
        de_rsp_gzip_status, de_rsp_raw_error, de_rsp_staged_bytes});
    wire codec_scope_ok = !DYNAMIC_RECORD_CODEC || (de_rsp_record_codec === record_codec_q);
    wire de_complete_source = de_rsp_source_valid && de_rsp_source_status == SOURCE_OK
        && de_rsp_source_bytes == source_bytes_q;
    wire gzip_good = de_details_known && de_rsp_status == DE_OK && de_complete_source
        && source_bytes_q >= MIN_GZIP_BYTES && de_rsp_gzip_valid && de_rsp_gzip_status == GZIP_OK
        && de_rsp_raw_error == 3'd0 && de_rsp_staged_bytes == 8'd128 && known_bit(^de_rsp_record);
    wire de_source_failure = de_rsp_status == DE_SOURCE_FAIL && de_rsp_source_valid
        && (de_rsp_source_bytes != 32'd0 || !de_rsp_source_prefix_corrected)
        && ((de_rsp_source_status == SOURCE_BAD_SPAN && de_rsp_source_bytes == 32'd0)
            || (de_rsp_source_status == SOURCE_READ_ERROR && de_rsp_source_bytes < source_bytes_q));
    wire de_gzip_failure = de_rsp_status == DE_GZIP_FAIL && de_complete_source && de_rsp_gzip_valid
        && de_rsp_gzip_status != GZIP_OK
        && ((de_rsp_gzip_status == GZIP_BAD_LENGTH) == (source_bytes_q < MIN_GZIP_BYTES))
        && (de_rsp_source_bytes != 32'd0 || !de_rsp_source_prefix_corrected);
    wire gzip_consistent = de_rsp_gzip_valid
        ? ((de_rsp_gzip_status == GZIP_RAW_ERROR) == (de_rsp_raw_error != 3'd0))
        : (de_rsp_gzip_status == GZIP_OK && de_rsp_raw_error == 3'd0);
    wire gzip_clean_failure = de_details_known && (de_rsp_record === 1024'd0)
        && de_rsp_staged_bytes <= 8'd128 && gzip_consistent
        && (de_source_failure || de_gzip_failure);
    wire verified_raw_details_known = known_bit(^{verified_raw_epoch,verified_raw_codec_paid,
        verified_raw_codec_status,verified_raw_decoder_paid,verified_raw_decoder_status,verified_raw_crc32});
    wire raw_metadata = verified_raw_details_known && codec_scope_ok && (verified_raw_epoch === epoch_q)
        && de_details_known && !de_rsp_gzip_valid && gzip_consistent;
    wire raw_good = raw_metadata && de_rsp_status == DE_OK && de_complete_source &&
        verified_raw_codec_paid && verified_raw_codec_status == 3'd0 &&
        verified_raw_decoder_paid && verified_raw_decoder_status == 3'd0 &&
        verified_raw_crc32 == expected_crc_q && de_rsp_staged_bytes == 8'd128 && known_bit(^de_rsp_record);
    wire raw_codec_failure = de_rsp_status == DE_GZIP_FAIL && de_complete_source &&
        verified_raw_codec_paid && verified_raw_decoder_paid &&
        ((verified_raw_codec_status == 3'd2 && verified_raw_decoder_status != 3'd0) ||
         (verified_raw_codec_status == 3'd3 && verified_raw_decoder_status == 3'd0) ||
         (verified_raw_codec_status == 3'd4 && verified_raw_decoder_status == 3'd0 &&
          de_rsp_staged_bytes == 8'd128 && verified_raw_crc32 != expected_crc_q));
    wire raw_source_failure = de_source_failure && !verified_raw_codec_paid && !verified_raw_decoder_paid &&
        verified_raw_codec_status == 3'd0 && verified_raw_decoder_status == 3'd0 &&
        verified_raw_crc32 == 0 && de_rsp_staged_bytes == 0;
    wire raw_clean_failure = raw_metadata && (de_rsp_record === 1024'd0) &&
        de_rsp_staged_bytes <= 8'd128 && (raw_codec_failure || raw_source_failure);
    wire local_descriptor_failure = DYNAMIC_RECORD_CODEC && (de_rsp_local_rejected === 1'b1)
        && codec_scope_ok && de_rsp_status==2'd3 && !de_rsp_source_valid && !de_rsp_gzip_valid
        && !verified_raw_codec_paid && !verified_raw_decoder_paid && (de_rsp_record === '0);
    wire accepted_mode_raw = USE_VERIFIED_RAW_RECORD || (DYNAMIC_RECORD_CODEC && use_raw_q);
    wire de_good = codec_scope_ok && (accepted_mode_raw ? raw_good : gzip_good);
    wire de_clean_failure = local_descriptor_failure ||
        (codec_scope_ok && (accepted_mode_raw ? raw_clean_failure : gzip_clean_failure));
    wire bad_de_record = de_offered && de_owned && !de_good && !de_clean_failure;

    assign st_req_tag = tag_q ^ (upper_q ? 8'h80 : 8'h00);
    assign st_req_region_id = REGION;
    assign st_req_warp_id = WARP;
    assign st_req_row_base = upper_q ? UPPER_ROW : LOWER_ROW;
    assign st_req_col_base = COLUMN;
    assign st_req_num_rows = 8'd1;
    assign st_req_num_cols = 10'd8;
    assign st_req_col_major = 1'b0;
    assign st_req_cell32_mode = 1'b0;
    assign st_req_data = rows_q[upper_q]; // Byte zero is the LSB of lane zero.
    assign st_req_be = '1;
    assign st_req_last = 1'b1;

    // Debt begins only after a prior stock ST acceptance. The actual bank
    // pulses have no epoch. The optional stock token must additionally
    // identify this accepted row's ST warp and distinct per-row tag.
    // The captured import epoch owns the offer, not the SRAM pulse.
    // Raw ACK and mirror order is not assumed to be the same.
    wire st_owned = phase_q == WAIT_ST;
    wire st_ack_offered = st_ack_valid === 1'b1;
    wire ack_owned = st_owned && !ack_paid_q[upper_q] && !ack_refused_q
        && (st_ack_tag === st_req_tag) && (st_ack_warp_id === WARP)
        && ((st_ack_status === TMEM_STATUS_OK) || (st_ack_status === TMEM_STATUS_NOT_ALLOCED));
    assign st_ack_ready = live && st_ack_offered && ack_owned && (st_terminal_allow === 1'b1);
    wire ack_take = st_ack_offered && st_ack_ready;
    wire bad_ack_head = (st_ack_valid !== 1'b0) && (!st_ack_offered || !ack_owned);
    wire ack_paid_after = ack_paid_q[upper_q] || ack_take;
    wire tmem_status_e ack_status_after = ack_take ? st_ack_status : ack_status_q[upper_q];

    wire [TMEM_BANK_ADDR_W-1:0] word_addr = upper_q ? UPPER_WORD : LOWER_WORD;
    wire [7:0] write_take, bad_write, orphan_origin;
    for (genvar b = 0; b < 8; ++b) begin : g_commit
        wire owned_origin = !REQUIRE_WRITE_ORIGIN ||
            ((full_write_origin_valid[b] === 1'b1) && (full_write_origin_conflict[b] === 1'b0)
             && (full_write_origin_token[b] === {WARP, st_req_tag}));
        assign orphan_origin[b] = REQUIRE_WRITE_ORIGIN && (full_write_commit_valid[b] !== 1'b1)
            && ((full_write_origin_valid[b] !== 1'b0) || (full_write_origin_conflict[b] !== 1'b0));
        assign write_take[b] = live && st_owned && (full_write_commit_valid[b] === 1'b1)
            && !write_mask_q[upper_q][b] && (full_write_commit_addr[b] === word_addr)
            && (full_write_commit_data[b] === st_req_data[b]) && owned_origin;
        assign bad_write[b] = (full_write_commit_valid[b] !== 1'b0) && !write_take[b];
    end
    wire [7:0] write_mask_after = write_mask_q[upper_q] | write_take;
    wire bad_write_observer = (|bad_write) || (full_write_commit_valid[31:8] !== 24'd0)
        || (|orphan_origin) || (REQUIRE_WRITE_ORIGIN
             && ({full_write_origin_valid[31:8],full_write_origin_conflict[31:8]} !== 48'd0));
    wire bad_store_failure = st_ack_offered && ack_owned && (st_ack_status == TMEM_STATUS_NOT_ALLOCED)
        && (write_mask_after != 8'd0);

    wire prior_fault_now = live && ((de_protocol_fault !== 1'b0) || bad_allocation
        || bad_de_head || bad_de_record || bad_ack_head || bad_write_observer || bad_store_failure);
    // The binder uses begin_ready to gate the actual record request. Do not
    // depend on begin_fire (the returned joint handshake) in this predicate.
    assign begin_ready = live && phase_q == IDLE && allocation_ok && !fault_q && !prior_fault_now
        && known_bit(^{begin_epoch, begin_tag, begin_source_bytes}) && (begin_epoch != 32'd0)
        && ((!USE_VERIFIED_RAW_RECORD && !DYNAMIC_RECORD_CODEC) || known_bit(^begin_expected_crc32))
        && (!DYNAMIC_RECORD_CODEC || known_bit(^begin_record_codec));
    wire begin_take = (begin_fire === 1'b1) && begin_ready;
    wire bad_begin = live && (begin_fire !== 1'b0) && !begin_take;
    wire fault_now = prior_fault_now || bad_begin;
    assign terminal_ready = live && phase_q == DONE && published_q && allocation_ok &&
                            !fault_q && !prior_fault_now && (terminal_epoch === epoch_q);
    wire fault_active = fault_q || fault_now;
    assign protocol_fault = live && fault_active;
    assign st_req_valid = live && phase_q == OFFER_ST && (st_held_q || !fault_active);
    wire store_take = st_req_valid && (st_req_ready === 1'b1);

    assign result_valid = live && phase_q == HOLD;
    assign result_epoch = result_valid ? epoch_q : '0;
    assign result_tag = result_valid ? tag_q : '0;
    assign result_status = result_valid ? status_q : IMPORT_OK;
    assign result_de_paid = result_valid && de_paid_q;
    assign result_de_status = result_de_paid ? de_status_q : DE_OK;
    assign result_gzip_status = result_de_paid ? gzip_status_q : GZIP_OK;
    assign result_raw_error = result_de_paid ? raw_error_q : '0;
    assign result_record_codec = result_valid ? record_codec_q : '0;
    assign result_verified_raw_codec_paid = accepted_mode_raw && result_de_paid && verified_raw_codec_paid_q;
    assign result_verified_raw_codec_status = result_verified_raw_codec_paid ? verified_raw_codec_status_q : '0;
    assign result_verified_raw_decoder_paid = result_verified_raw_codec_paid && verified_raw_decoder_paid_q;
    assign result_verified_raw_decoder_status = result_verified_raw_decoder_paid ? verified_raw_decoder_status_q : '0;
    assign result_source_prefix_corrected = result_de_paid && source_prefix_corrected_q;
    assign result_tmem_paid = result_valid ? ack_paid_q : '0;
    assign result_tmem_status[0] = result_tmem_paid[0] ? ack_status_q[0] : TMEM_STATUS_OK;
    assign result_tmem_status[1] = result_tmem_paid[1] ? ack_status_q[1] : TMEM_STATUS_OK;
    assign result_write_mask = result_valid ? write_mask_q : '0;
    assign result_row_qualified = result_valid ? row_qualified_q : '0;
    wire result_take = result_valid && (result_ready === 1'b1);

    // Separate historical payment from current permission. A fault may close
    // fresh consumers without changing a held result or its earlier payment.
    assign published = live && published_q && !fault_active;
    assign published_epoch = published ? epoch_q : '0;
    assign busy = live && active_scope;
    assign parked = live && (fault_active || phase_q == PARK
        || (result_valid && status_q != IMPORT_OK));

    always_ff @(posedge clk) begin
        if (reset) begin
            phase_q <= IDLE;
            epoch_q <= '0;
            source_bytes_q <= '0;
            tag_q <= '0;
            upper_q <= 1'b0;
            rows_q <= '0;
            write_mask_q <= '0;
            ack_paid_q <= '0;
            row_qualified_q <= '0;
            ack_status_q <= '{default: TMEM_STATUS_OK};
            status_q <= IMPORT_OK;
            de_status_q <= DE_OK;
            gzip_status_q <= GZIP_OK;
            raw_error_q <= '0;
            expected_crc_q <= '0;
            {record_codec_q,use_raw_q} <= '0;
            {verified_raw_codec_paid_q,verified_raw_decoder_paid_q,
                verified_raw_codec_status_q,verified_raw_decoder_status_q} <= '0;
            de_paid_q <= 1'b0;
            source_prefix_corrected_q <= 1'b0;
            published_q <= 1'b0;
            fault_q <= 1'b0;
            de_refused_q <= 1'b0;
            ack_refused_q <= 1'b0;
            st_held_q <= 1'b0;
        end else if (live) begin
            if (fault_now || bad_terminal) fault_q <= 1'b1;
            if (bad_de_head) de_refused_q <= 1'b1;
            if (bad_ack_head) ack_refused_q <= 1'b1;
            st_held_q <= st_req_valid && !store_take;

            case (phase_q)
                IDLE: if (begin_take) begin
                    epoch_q <= begin_epoch;
                    tag_q <= begin_tag;
                    source_bytes_q <= begin_source_bytes;
                    if (USE_VERIFIED_RAW_RECORD || DYNAMIC_RECORD_CODEC) begin
                        expected_crc_q <= begin_expected_crc32;
                        record_codec_q <= begin_record_codec;
                        use_raw_q <= begin_record_codec != 2'd0;
                    end
                    phase_q <= WAIT_DE;
                end else if (fault_active) begin
                    phase_q <= PARK;
                end
                WAIT_DE: if (de_take) begin
                    de_paid_q <= 1'b1;
                    de_status_q <= de_rsp_status;
                    if (de_details_known) begin
                        gzip_status_q <= de_rsp_gzip_valid ? de_rsp_gzip_status : GZIP_OK;
                        raw_error_q <= de_rsp_gzip_valid ? de_rsp_raw_error : 3'd0;
                        source_prefix_corrected_q <= de_rsp_source_valid && de_rsp_source_prefix_corrected;
                    end
                    if (accepted_mode_raw && codec_scope_ok && verified_raw_details_known &&
                        (verified_raw_epoch === epoch_q)) begin
                        verified_raw_codec_paid_q <= verified_raw_codec_paid;
                        verified_raw_codec_status_q <= verified_raw_codec_status;
                        verified_raw_decoder_paid_q <= verified_raw_decoder_paid;
                        verified_raw_decoder_status_q <= verified_raw_decoder_status;
                    end
                    if (fault_active || !de_good) begin
                        status_q <= fault_active ? PROTOCOL_FAIL : DE_FAIL;
                        phase_q <= HOLD;
                    end else begin
                        rows_q <= de_rsp_record;
                        phase_q <= OFFER_ST;
                    end
                end
                OFFER_ST: if (store_take) begin
                    phase_q <= WAIT_ST;
                end else if (fault_active && !st_held_q) begin
                    status_q <= PROTOCOL_FAIL;
                    phase_q <= HOLD;
                end
                WAIT_ST: begin
                    write_mask_q[upper_q] <= write_mask_after;
                    if (ack_take) begin
                        ack_paid_q[upper_q] <= 1'b1;
                        ack_status_q[upper_q] <= st_ack_status;
                    end
                    if (ack_paid_after) begin
                        if (ack_status_after == TMEM_STATUS_NOT_ALLOCED) begin
                            // The genuine stock failed terminal has no writes.
                            status_q <= fault_active ? PROTOCOL_FAIL : STORE_FAIL;
                            phase_q <= HOLD;
                        end else if (&write_mask_after) begin
                            if (fault_active) begin
                                status_q <= PROTOCOL_FAIL;
                                phase_q <= HOLD;
                            end else begin
                                row_qualified_q[upper_q] <= 1'b1;
                                if (upper_q) begin
                                    status_q <= IMPORT_OK;
                                    phase_q <= HOLD;
                                end else begin
                                    upper_q <= 1'b1;
                                    phase_q <= OFFER_ST;
                                end
                            end
                        end
                    end
                end
                HOLD: if (result_take) begin
                    if (status_q == IMPORT_OK && !fault_active) begin
                        published_q <= 1'b1;
                        phase_q <= DONE;
                    end else begin
                        phase_q <= PARK;
                    end
                end
                DONE: if (terminal_owned) begin
                    published_q <= 1'b0;
                end
                PARK: begin end
                default: begin
                    fault_q <= 1'b1;
                    phase_q <= PARK;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        terminal_owned |=> phase_q == DONE && !published);
    assert property (@(posedge clk) disable iff (reset)
        begin_take |=> phase_q == WAIT_DE && {epoch_q, tag_q, source_bytes_q}
        == $past({begin_epoch, begin_tag, begin_source_bytes}));
    assert property (@(posedge clk) disable iff (reset)
        de_take && de_good && !fault_active |=> phase_q == OFFER_ST && rows_q == $past(de_rsp_record));
    assert property (@(posedge clk) disable iff (reset)
        st_req_valid && !store_take |=> st_req_valid
        && $stable({st_req_tag, st_req_row_base, st_req_data, st_req_be}));
    assert property (@(posedge clk) disable iff (reset)
        st_req_valid && upper_q |-> row_qualified_q[0] && ack_paid_q[0]
        && ack_status_q[0] == TMEM_STATUS_OK && write_mask_q[0] == 8'hff);
    assert property (@(posedge clk) disable iff (reset)
        (ack_take || (|write_take)) |-> st_owned);
    assert property (@(posedge clk) disable iff (reset)
        st_owned && ack_paid_after && ack_status_after == TMEM_STATUS_OK && write_mask_after != 8'hff
        |=> phase_q == WAIT_ST);
    assert property (@(posedge clk) disable iff (reset)
        result_valid && result_status == IMPORT_OK |-> de_paid_q && result_row_qualified == 2'b11
        && result_tmem_paid == 2'b11 && result_write_mask == 16'hffff
        && result_tmem_status[0] == TMEM_STATUS_OK && result_tmem_status[1] == TMEM_STATUS_OK);
    assert property (@(posedge clk) disable iff (reset)
        result_valid && result_status == DE_FAIL |-> result_tmem_paid == 2'b00 && result_write_mask == 16'd0);
    assert property (@(posedge clk) disable iff (reset)
        result_valid && !result_take |=> result_valid && $stable({result_epoch, result_tag, result_status,
            result_de_paid, result_de_status, result_gzip_status, result_raw_error,
            result_source_prefix_corrected, result_tmem_paid, result_tmem_status,
            result_write_mask, result_row_qualified}));
    assert property (@(posedge clk) disable iff (reset)
        published |-> phase_q == DONE && allocation_ok && row_qualified_q == 2'b11);
    assert property (@(posedge clk) disable iff (reset)
        $rose(published_q) |-> $past(result_take && result_status == IMPORT_OK && !fault_active));
`endif
endmodule
