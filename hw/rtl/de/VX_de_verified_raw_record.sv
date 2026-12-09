// SPDX-License-Identifier: Apache-2.0
//
// Checked adapter for one raw LZ4 or Snappy block. A raw decoder's byte
// output is speculative until its original terminal and this descriptor's
// independent decoded CRC qualify the entire fixed record.
module VX_de_verified_raw_record #(
    parameter integer MAX_INPUT_BYTES = 161
) (
    input  wire clk,
    input  wire reset,

    input  wire cmd_valid,
    output wire cmd_ready,
    input  wire [31:0] cmd_epoch,
    input  wire [7:0] cmd_tag,
    input  wire cmd_snappy,
    input  wire [7:0] cmd_bytes,
    input  wire [31:0] cmd_expected_crc32,

    input  wire byte_valid,
    output wire byte_ready,
    input  wire [7:0] byte_data,

    output wire rsp_valid,
    input  wire rsp_ready,
    output wire [31:0] rsp_epoch,
    output wire [7:0] rsp_tag,
    output wire rsp_snappy,
    output wire [2:0] rsp_status,
    output wire [2:0] rsp_decoder_status,
    output wire rsp_decoder_paid,
    output wire [7:0] rsp_consumed,
    output wire [7:0] rsp_decoded,
    output wire [31:0] rsp_crc32,
    output wire [1023:0] rsp_record
);
    localparam logic [2:0] OK=3'd0, DESCRIPTOR=3'd1, DECODE=3'd2, SIZE=3'd3, CRC=3'd4;
    typedef enum logic [1:0] {IDLE, OFFER, STREAM, HOLD} phase_t;
    phase_t phase_q;
    logic [31:0] epoch_q, want_crc_q, crc_q;
    logic [7:0] tag_q, count_q, consumed_q, emitted_q;
    logic snappy_q, decoder_paid_q, wrong_last_q;
    logic [2:0] status_q, decoder_status_q;
    logic [1023:0] private_record_q;

    if (MAX_INPUT_BYTES < 1 || MAX_INPUT_BYTES > 255) begin : g_bad_bound
        initial $fatal(1,"verified raw record needs a valid input range");
    end

    function automatic bit known(input logic reduced_value);
        return (reduced_value === 1'b0) || (reduced_value === 1'b1);
    endfunction

    // Reflected IEEE CRC-32, matching the externally specified decoded CRC.
    function automatic logic [31:0] crc32_byte(input logic [31:0] prior,
                                              input logic [7:0] octet);
        logic [31:0] work;
        work = prior ^ {24'b0,octet};
        for (int k=0;k<8;++k)
            work = (work >> 1) ^ (work[0] ? 32'hedb88320 : 32'b0);
        return work;
    endfunction

    wire live = reset === 1'b0;
    wire descriptor_ok = known(^{cmd_epoch,cmd_tag,cmd_snappy,cmd_bytes,cmd_expected_crc32})
        && cmd_epoch != 0 && cmd_bytes != 0 && cmd_bytes <= 8'(MAX_INPUT_BYTES);
    assign cmd_ready = live && phase_q == IDLE;
    wire cmd_pay = cmd_ready && (cmd_valid === 1'b1);

    wire decoder_req_ready, decoder_in_ready, output_valid, output_last;
    wire [7:0] output_octet;
    wire decoder_terminal_valid;
    wire [2:0] decoder_status;

    wire offer_request = live && phase_q == OFFER;
    wire can_stream = live && phase_q == STREAM;
    // Never accept a byte outside the lifetime of the booked command.
    wire offer_input = can_stream && (byte_valid === 1'b1);
    assign byte_ready = can_stream && decoder_in_ready;
    wire input_pay = byte_ready && offer_input;
    wire output_pay = can_stream && output_valid;
    wire decoder_pay = can_stream && decoder_terminal_valid;
    wire [7:0] cur_consumed = consumed_q + {7'b0,input_pay};
    wire [7:0] cur_emitted = emitted_q + {7'b0,output_pay};
    wire [31:0] cur_crc = output_pay ? crc32_byte(crc_q,output_octet) : crc_q;
    wire last_mismatch = output_pay && (output_last !== (emitted_q == 8'd127));
    wire count_wrong = wrong_last_q || last_mismatch || cur_consumed != count_q || cur_emitted != 8'd128;
    wire crc_wrong = (~cur_crc) !== want_crc_q;

    // For a 128-byte frame, history farther back than the committed
    // output is illegal regardless of the nominal raw codec window size.
    VX_de_top #(.HISTORY_BYTES(128)) u_decoder (
        .clk, .reset, .req_valid(offer_request), .req_ready(decoder_req_ready),
        .req_codec({1'b0,snappy_q}), .req_input_bytes({24'b0,count_q}),
        .req_output_bytes(32'd128), .in_valid(offer_input), .in_ready(decoder_in_ready), .in_data(byte_data),
        .out_valid(output_valid), .out_ready(can_stream), .out_data(output_octet), .out_last(output_last),
        .rsp_valid(decoder_terminal_valid), .rsp_ready(can_stream), .rsp_error(decoder_status)
    );

    assign rsp_valid = live && phase_q == HOLD;
    assign rsp_epoch = rsp_valid ? epoch_q : '0;
    assign rsp_tag = rsp_valid ? tag_q : '0;
    assign rsp_snappy = rsp_valid && snappy_q;
    assign rsp_status = rsp_valid ? status_q : OK;
    assign rsp_decoder_paid = rsp_valid && decoder_paid_q;
    assign rsp_decoder_status = rsp_decoder_paid ? decoder_status_q : OK;
    assign rsp_consumed = rsp_decoder_paid ? consumed_q : '0;
    assign rsp_decoded = rsp_decoder_paid ? emitted_q : '0;
    assign rsp_crc32 = rsp_decoder_paid ? ~crc_q : '0;
    assign rsp_record = rsp_valid && status_q == OK ? private_record_q : '0;

    always_ff @(posedge clk) begin
        if (reset) begin
            phase_q <= IDLE;
            {epoch_q, want_crc_q, tag_q, count_q, consumed_q, emitted_q} <= '0;
            crc_q <= '1;
            {snappy_q, decoder_paid_q, wrong_last_q} <= '0;
            {status_q, decoder_status_q} <= '0;
            private_record_q <= '0;
        end else begin
            case (phase_q)
                IDLE: if (cmd_pay) begin
                    epoch_q <= cmd_epoch;
                    tag_q <= cmd_tag;
                    snappy_q <= cmd_snappy;
                    count_q <= cmd_bytes;
                    want_crc_q <= cmd_expected_crc32;
                    crc_q <= '1;
                    {consumed_q, emitted_q, decoder_paid_q, wrong_last_q, decoder_status_q} <= '0;
                    private_record_q <= '0;
                    status_q <= descriptor_ok ? OK : DESCRIPTOR;
                    phase_q <= descriptor_ok ? OFFER : HOLD;
                end
                OFFER: if (decoder_req_ready) begin
                    phase_q <= STREAM;
                end
                STREAM: begin
                    consumed_q <= cur_consumed;
                    emitted_q <= cur_emitted;
                    crc_q <= cur_crc;
                    if (output_pay) begin
                        if (emitted_q < 8'd128)
                            private_record_q[{emitted_q[6:0],3'b000} +: 8] <= output_octet;
                        if (emitted_q >= 8'd128 || last_mismatch)
                            wrong_last_q <= 1'b1;
                    end
                    if (decoder_pay) begin
                        decoder_paid_q <= 1'b1;
                        decoder_status_q <= decoder_status;
                        status_q <= (decoder_status != OK) ? DECODE : count_wrong ? SIZE : crc_wrong ? CRC : OK;
                        phase_q <= HOLD;
                    end
                end
                HOLD: if (rsp_ready === 1'b1) begin
                    private_record_q <= '0;
                    phase_q <= IDLE;
                end
                default: phase_q <= IDLE;
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=>
            rsp_valid && $stable({rsp_epoch,rsp_tag,rsp_snappy,rsp_status,rsp_decoder_status,
                                 rsp_decoder_paid,rsp_consumed,rsp_decoded,rsp_crc32,rsp_record}));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && rsp_status==OK |-> rsp_decoder_paid && rsp_decoder_status==OK &&
        rsp_consumed==count_q && rsp_decoded==8'd128 && rsp_crc32==want_crc_q);
    assert property (@(posedge clk) disable iff (reset)
        (!rsp_valid || rsp_status!=OK) |-> rsp_record=='0);
`endif
endmodule
