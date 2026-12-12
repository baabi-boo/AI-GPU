// SPDX-License-Identifier: Apache-2.0
//
// Own a guarded source descriptor and a checked raw decoder on the same
// launch. An exact stock source terminal is necessary in addition to the
// decoder's independent checked-record receipt. Neither side can authorize
// a younger publication on the other's behalf.
module VX_de_verified_raw_readahead_record #(
    parameter integer ADDR_WIDTH = 48,
    parameter integer HBM_ADDR_WIDTH = 25,
    parameter integer GUARD_TAG_BITS = 8,
    parameter logic [GUARD_TAG_BITS-1:0] READ_TAG = GUARD_TAG_BITS'(8'hd0),
    parameter integer MAX_INPUT_BYTES = 161,
    localparam integer WINDOW_BITS = HBM_ADDR_WIDTH + 7
) (
    input  wire clk,
    input  wire reset,
    input  wire cmd_valid,
    output wire cmd_ready,
    input  wire [31:0] cmd_epoch,
    input  wire [7:0] cmd_tag,
    input  wire cmd_snappy,
    input  wire [ADDR_WIDTH-1:0] cmd_base,
    input  wire [31:0] cmd_bytes,
    input  wire [31:0] cmd_expected_crc32,
    input  wire [WINDOW_BITS-1:0] cmd_window_base, cmd_window_end,

    input  wire source_terminal_allow, codec_terminal_allow,
    output wire rsp_valid,
    input  wire rsp_ready,
    output wire [31:0] rsp_epoch,
    output wire [7:0] rsp_tag,
    output wire rsp_snappy,
    output wire [2:0] rsp_status,
    output wire rsp_source_paid,
    output wire [1:0] rsp_source_status,
    output wire [31:0] rsp_source_bytes,
    output wire rsp_source_prefix_corrected,
    output wire rsp_codec_paid,
    output wire [2:0] rsp_codec_status,
    output wire rsp_decoder_paid,
    output wire [2:0] rsp_decoder_status,
    output wire [7:0] rsp_decoded,
    output wire [31:0] rsp_decoded_crc32,
    output wire [1023:0] rsp_record,

    output wire [1:0] guard_req_valid,
    input  wire [1:0] guard_req_ready,
    output wire [1:0][1:0] guard_req_op,
    output wire [1:0][HBM_ADDR_WIDTH-1:0] guard_req_beat,
    output wire [1:0][GUARD_TAG_BITS-1:0] guard_req_tag,
    output wire [1:0][511:0] guard_req_data,
    output wire [1:0][63:0] guard_req_strobe,
    input  wire [1:0] guard_rsp_valid,
    output wire [1:0] guard_rsp_ready,
    input  wire [1:0][1:0] guard_rsp_op,
    input  wire [1:0][GUARD_TAG_BITS-1:0] guard_rsp_tag,
    input  wire [1:0][511:0] guard_rsp_data,
    input  wire [1:0] guard_rsp_corrected,
    input  wire [1:0] guard_rsp_error,
    output wire [1:0] guard_protocol_fault,
    output wire source_protocol_fault,
    output wire protocol_fault,
    // Raw feeder observation only, never used by the producer to authorize work.
    output wire [55:0] source_feed_audit
);
    localparam logic [2:0] OK=3'd0, DESCRIPTOR=3'd1, SOURCE=3'd2, CODEC=3'd3, PROTOCOL=3'd4;
    localparam logic [1:0] SOURCE_OK=2'd0, SOURCE_BAD_SPAN=2'd1, SOURCE_READ_ERROR=2'd2;
    typedef enum logic [2:0] {IDLE, STREAM, ABORT_CODEC, CLEAR_CODEC, HOLD, PARK} phase_t;
    phase_t phase_q;

    logic [31:0] epoch_q, want_crc_q, source_report_bytes_q, crc_q;
    logic [7:0] tag_q, limit_q, decoded_q;
    logic [8:0] offered_q, delivered_q;
    logic snappy_q, source_last_q, source_paid_q, codec_paid_q, decoder_paid_q;
    logic corrected_q, framing_fault_q, protocol_fault_q;
    logic [1:0] source_status_q;
    logic [2:0] status_q, codec_status_q, decoder_status_q;
    logic [1023:0] private_record_q;

    function automatic bit known(input logic reduced_value);
        return (reduced_value === 1'b0) || (reduced_value === 1'b1);
    endfunction

    wire live = reset === 1'b0;
    wire run = live && phase_q == STREAM;
    wire abort_codec = live && phase_q == ABORT_CODEC;
    wire descriptor_ok = known(^{cmd_epoch,cmd_tag,cmd_snappy,cmd_base,cmd_bytes,
                                 cmd_expected_crc32,cmd_window_base,cmd_window_end})
        && cmd_epoch != 0 && cmd_bytes != 0 && cmd_bytes <= 32'(MAX_INPUT_BYTES);
    wire source_cmd_ready, raw_cmd_ready;
    wire open_for_launch = live && phase_q == IDLE && !protocol_fault_q;
    wire launch_offer = open_for_launch && (cmd_valid === 1'b1) && descriptor_ok;
    assign cmd_ready = open_for_launch && (!descriptor_ok || (source_cmd_ready && raw_cmd_ready));
    wire cmd_pay = cmd_ready && (cmd_valid === 1'b1);

    wire feed_valid, feed_ready, feed_last;
    wire [7:0] feed_data;
    wire feed_rsp_valid, feed_rsp_ready, feed_corrected;
    wire [7:0] feed_tag;
    wire [1:0] feed_status;
    wire [31:0] feed_bytes;

    wire raw_in_valid, raw_in_ready, raw_rsp_valid, raw_rsp_ready, raw_rsp_snappy, raw_decoder_paid;
    wire [31:0] raw_rsp_epoch, raw_crc;
    wire [7:0] raw_rsp_tag, raw_consumed, raw_decoded;
    wire [2:0] raw_status, raw_decoder_status;
    wire [1023:0] raw_record;

    // Only a still-running instance may receive more data; if its terminal
    // is already visible, retire any remaining source bytes privately.
    wire raw_input_open = run && !codec_paid_q && !raw_rsp_valid;
    assign raw_in_valid = raw_input_open && feed_valid;
    assign feed_ready = run && (raw_in_ready || !raw_input_open);
    wire feed_pay = feed_valid && feed_ready;
    wire raw_byte_pay = raw_in_valid && raw_in_ready;
    wire [8:0] source_after = offered_q + {8'b0,feed_pay};
    wire [8:0] codec_after = delivered_q + {8'b0,raw_byte_pay};
    wire [8:0] length = {1'b0,limit_q};
    wire source_last_after = source_last_q || (feed_pay && feed_last);
    wire byte_framing_fault = feed_pay && ((source_after > length)
        || (feed_last !== (source_after == length)));

    wire feed_owned = run && !source_paid_q && (feed_tag === tag_q);
    assign feed_rsp_ready = feed_owned && source_terminal_allow;
    wire feed_terminal = feed_rsp_valid && feed_rsp_ready;
    wire [1:0] raw_reader_busy;
    assign source_feed_audit = {raw_reader_busy,feed_pay, feed_pay && feed_last,
        feed_pay ? feed_data : 8'b0, feed_terminal, feed_terminal ?
        {feed_tag,feed_status,feed_bytes,feed_corrected} : 43'b0};
    wire feed_shape = known(^{feed_bytes,feed_status,feed_corrected})
        && (feed_bytes == {23'b0,source_after})
        && ((feed_status == SOURCE_OK && source_after == length && source_last_after)
            || (feed_status == SOURCE_BAD_SPAN && source_after == 0 && !source_last_after)
            || (feed_status == SOURCE_READ_ERROR && source_after < length && !source_last_after))
        && (source_after != 0 || !feed_corrected);

    wire raw_owned = (run || abort_codec) && !codec_paid_q &&
        ({raw_rsp_epoch,raw_rsp_tag,raw_rsp_snappy} === {epoch_q,tag_q,snappy_q});
    assign raw_rsp_ready = raw_owned && codec_terminal_allow;
    wire raw_terminal = raw_rsp_valid && raw_rsp_ready;
    wire raw_terminal_known = known(^{raw_status,raw_decoder_status,raw_decoder_paid,
                                     raw_consumed,raw_decoded,raw_crc});
    wire raw_full_input = raw_decoder_paid && raw_consumed == limit_q && codec_after == length;
    wire raw_shape = raw_terminal_known && raw_full_input &&
        ((raw_status == OK && raw_decoder_status == OK && raw_decoded == 8'd128 &&
          raw_crc == want_crc_q && known(^raw_record))
         || (raw_status == 3'd2 && raw_decoder_status != OK)
         || (raw_status == 3'd3 && raw_decoder_status == OK)
         || (raw_status == 3'd4 && raw_decoder_status == OK && raw_decoded == 8'd128 &&
             raw_crc != want_crc_q));
    wire unowned_terminal = (feed_rsp_valid && !feed_owned) || (raw_rsp_valid && !raw_owned);
    wire feed_bad = feed_terminal && !feed_shape;
    wire raw_bad = raw_terminal && !raw_shape;

    assign rsp_valid = live && phase_q == HOLD;
    assign rsp_epoch = rsp_valid ? epoch_q : '0;
    assign rsp_tag = rsp_valid ? tag_q : '0;
    assign rsp_snappy = rsp_valid && snappy_q;
    assign rsp_status = rsp_valid ? status_q : OK;
    assign rsp_source_paid = rsp_valid && source_paid_q;
    assign rsp_source_status = rsp_source_paid ? source_status_q : SOURCE_OK;
    assign rsp_source_bytes = rsp_source_paid ? source_report_bytes_q : '0;
    assign rsp_source_prefix_corrected = rsp_source_paid && corrected_q;
    assign rsp_codec_paid = rsp_valid && codec_paid_q;
    assign rsp_codec_status = rsp_codec_paid ? codec_status_q : OK;
    assign rsp_decoder_paid = rsp_codec_paid && decoder_paid_q;
    assign rsp_decoder_status = rsp_decoder_paid ? decoder_status_q : OK;
    assign rsp_decoded = rsp_decoder_paid ? decoded_q : '0;
    assign rsp_decoded_crc32 = rsp_decoder_paid ? crc_q : '0;
    assign rsp_record = rsp_valid && status_q == OK ? private_record_q : '0;
    assign protocol_fault = live && protocol_fault_q;

    VX_dxa_v2_hbm_two_slot_frame_feed #(
        .ADDR_WIDTH(ADDR_WIDTH), .HBM_ADDR_WIDTH(HBM_ADDR_WIDTH), .JOB_TAG_BITS(8),
        .GUARD_TAG_BITS(GUARD_TAG_BITS), .READ_TAG(READ_TAG)
    ) u_feed (
        .reader_slot_busy(raw_reader_busy),
        .clk, .reset, .cmd_valid(launch_offer && raw_cmd_ready), .cmd_ready(source_cmd_ready),
        .cmd_tag, .cmd_base, .cmd_bytes, .cmd_window_base, .cmd_window_end,
        .out_valid(feed_valid), .out_ready(feed_ready), .out_data(feed_data), .out_last(feed_last),
        .rsp_valid(feed_rsp_valid), .rsp_ready(feed_rsp_ready), .rsp_tag(feed_tag),
        .rsp_status(feed_status), .rsp_bytes(feed_bytes), .rsp_prefix_corrected(feed_corrected),
        .guard_req_valid, .guard_req_ready, .guard_req_op, .guard_req_beat, .guard_req_tag,
        .guard_req_data, .guard_req_strobe, .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op,
        .guard_rsp_tag, .guard_rsp_data, .guard_rsp_corrected, .guard_rsp_error,
        .guard_protocol_fault, .protocol_fault(source_protocol_fault)
    );

    // The feeder and guard never see this private reset. Once their genuine
    // terminal has paid, a truncated codec may be discarded without inventing
    // a decoder terminal or authorizing a record.
    VX_de_verified_raw_record #(.MAX_INPUT_BYTES(MAX_INPUT_BYTES)) u_raw (
        .clk, .reset(reset || phase_q==CLEAR_CODEC),
        .cmd_valid(launch_offer && source_cmd_ready), .cmd_ready(raw_cmd_ready),
        .cmd_epoch, .cmd_tag, .cmd_snappy, .cmd_bytes(cmd_bytes[7:0]), .cmd_expected_crc32,
        .byte_valid(raw_in_valid), .byte_ready(raw_in_ready), .byte_data(feed_data),
        .rsp_valid(raw_rsp_valid), .rsp_ready(raw_rsp_ready), .rsp_epoch(raw_rsp_epoch),
        .rsp_tag(raw_rsp_tag), .rsp_snappy(raw_rsp_snappy), .rsp_status(raw_status),
        .rsp_decoder_status(raw_decoder_status), .rsp_decoder_paid(raw_decoder_paid),
        .rsp_consumed(raw_consumed), .rsp_decoded(raw_decoded), .rsp_crc32(raw_crc), .rsp_record(raw_record)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            phase_q <= IDLE;
            {epoch_q,want_crc_q,source_report_bytes_q,crc_q,tag_q,limit_q,decoded_q} <= '0;
            {offered_q,delivered_q,snappy_q,source_last_q,source_paid_q,codec_paid_q,decoder_paid_q} <= '0;
            {corrected_q,framing_fault_q,protocol_fault_q,source_status_q,status_q,codec_status_q,decoder_status_q} <= '0;
            private_record_q <= '0;
        end else begin
            if (byte_framing_fault || feed_bad || raw_bad)
                framing_fault_q <= 1'b1;
            if (unowned_terminal || byte_framing_fault || feed_bad || raw_bad || source_protocol_fault)
                protocol_fault_q <= 1'b1;
            if (feed_pay) begin
                offered_q <= source_after;
                source_last_q <= source_last_after;
            end
            if (raw_byte_pay)
                delivered_q <= codec_after;
            if (feed_terminal) begin
                source_paid_q <= 1'b1;
                source_status_q <= feed_status;
                source_report_bytes_q <= feed_bytes;
                corrected_q <= feed_corrected;
            end
            if (raw_terminal) begin
                codec_paid_q <= 1'b1;
                codec_status_q <= raw_status;
                decoder_paid_q <= raw_decoder_paid;
                decoder_status_q <= raw_decoder_status;
                crc_q <= raw_crc;
                decoded_q <= raw_decoded;
                if (raw_status == OK && raw_shape)
                    private_record_q <= raw_record;
            end
            case (phase_q)
                IDLE: if (cmd_pay) begin
                    {epoch_q,tag_q,limit_q,want_crc_q,snappy_q} <=
                        {cmd_epoch,cmd_tag,cmd_bytes[7:0],cmd_expected_crc32,cmd_snappy};
                    {offered_q,delivered_q,source_last_q,source_paid_q,codec_paid_q,decoder_paid_q} <= '0;
                    {corrected_q,framing_fault_q,source_status_q,codec_status_q,decoder_status_q} <= '0;
                    {source_report_bytes_q,decoded_q,crc_q,private_record_q} <= '0;
                    status_q <= descriptor_ok ? OK : DESCRIPTOR;
                    phase_q <= descriptor_ok ? STREAM : HOLD;
                end
                STREAM: begin
                    if (unowned_terminal || source_protocol_fault) begin
                        status_q <= PROTOCOL;
                        phase_q <= PARK;
                    end else if (feed_terminal && (feed_bad || feed_status!=SOURCE_OK)) begin
                        status_q <= feed_bad ? PROTOCOL : SOURCE;
                        phase_q <= ABORT_CODEC;
                    end else if (source_paid_q && codec_paid_q) begin
                        status_q <= (protocol_fault_q || framing_fault_q || source_status_q !== SOURCE_OK) ? PROTOCOL :
                                     codec_status_q != OK ? CODEC :
                                     !decoder_paid_q ? PROTOCOL : OK;
                        if (codec_status_q == OK && !decoder_paid_q)
                            protocol_fault_q <= 1'b1;
                        phase_q <= HOLD;
                    end
                end
                ABORT_CODEC: begin
                    if (unowned_terminal) begin
                        status_q <= PROTOCOL;
                        phase_q <= PARK;
                    end else if (!raw_rsp_valid && (codec_paid_q || delivered_q < length)) begin
                        private_record_q <= '0;
                        phase_q <= CLEAR_CODEC;
                    end
                end
                CLEAR_CODEC: phase_q <= HOLD;
                HOLD: if (rsp_ready === 1'b1) begin
                    private_record_q <= '0;
                    phase_q <= protocol_fault_q ? PARK : IDLE;
                end
                PARK: begin end
                default: begin
                    protocol_fault_q <= 1'b1;
                    phase_q <= PARK;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && rsp_status==OK |-> rsp_source_paid && rsp_source_status==SOURCE_OK &&
        rsp_source_bytes=={24'b0,limit_q} && rsp_codec_paid && rsp_codec_status==OK &&
        rsp_decoder_paid && rsp_decoder_status==OK && rsp_decoded==8'd128 &&
        rsp_decoded_crc32==want_crc_q);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=>
            rsp_valid && $stable({rsp_epoch,rsp_tag,rsp_snappy,rsp_status,rsp_source_paid,
                rsp_source_status,rsp_source_bytes,rsp_source_prefix_corrected,rsp_codec_paid,
                rsp_codec_status,rsp_decoder_paid,rsp_decoder_status,rsp_decoded,rsp_decoded_crc32,rsp_record}));
    assert property (@(posedge clk) disable iff (reset)
        (!rsp_valid || rsp_status!=OK) |-> rsp_record=='0);
`endif
endmodule
