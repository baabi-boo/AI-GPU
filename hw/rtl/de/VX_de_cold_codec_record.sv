// SPDX-License-Identifier: Apache-2.0
//
// A codec-selected record source over two shared guarded-reader
// clients. The actual accepted format books both read clients. We store a
// new typed parent result only when the selected child's real terminal
// pays, so later live descriptors and diagnostics cannot relabel it.
module VX_de_cold_codec_record #(
    parameter integer ADDR_WIDTH = 48,
    parameter integer HBM_ADDR_WIDTH = 25,
    parameter integer GUARD_TAG_BITS = 8,
    parameter logic [GUARD_TAG_BITS-1:0] READ_TAG = GUARD_TAG_BITS'(8'hd0),
    parameter bit REUSE_TAGGED_GUARD = 1'b0,
    localparam integer WINDOW_BITS = HBM_ADDR_WIDTH + 7
) (
    input  wire clk,
    input  wire reset,
    input  wire cmd_valid,
    output wire cmd_ready,
    input  wire [1:0] cmd_codec,
    input  wire cmd_crc_present,
    input  wire [31:0] cmd_expected_crc32,
    input  wire [31:0] cmd_epoch,
    input  wire [7:0] cmd_tag,
    input  wire [ADDR_WIDTH-1:0] cmd_base,
    input  wire [31:0] cmd_bytes,
    input  wire [WINDOW_BITS-1:0] cmd_window_base, cmd_window_end,

    input  wire source_terminal_allow, codec_terminal_allow,
    output wire rsp_valid,
    input  wire rsp_ready,
    output wire [1:0] rsp_codec,
    output wire [31:0] rsp_epoch,
    output wire [7:0] rsp_tag,
    output wire [2:0] rsp_status,
    output wire rsp_source_paid,
    output wire [1:0] rsp_source_status,
    output wire [31:0] rsp_source_bytes,
    output wire rsp_source_prefix_corrected,
    output wire rsp_codec_paid,
    output wire [2:0] rsp_codec_status,
    output wire [2:0] rsp_gzip_embedded_error,
    output wire rsp_raw_decoder_paid,
    output wire [2:0] rsp_raw_decoder_status,
    output wire [31:0] rsp_decoded_crc32,
    output wire [7:0] rsp_decoded_bytes,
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

    typedef struct packed {
        logic [1:0] valid;
        logic [1:0][1:0] op;
        logic [1:0][HBM_ADDR_WIDTH-1:0] beat;
        logic [1:0][GUARD_TAG_BITS-1:0] tag;
        logic [1:0][511:0] data;
        logic [1:0][63:0] strobe;
    } requests_t;

    typedef struct packed {
        logic [1:0] codec;
        logic [31:0] epoch;
        logic [7:0] tag;
        logic [2:0] status;
        logic source_paid, source_corrected;
        logic [1:0] source_status;
        logic [31:0] source_bytes;
        logic codec_paid, raw_decoder_paid;
        logic [2:0] codec_status, gzip_embedded_error, raw_decoder_status;
        logic [31:0] decoded_crc32;
        logic [7:0] decoded_bytes;
        logic [1023:0] record;
    } receipt_t;

    wire gzip_cmd_valid, gzip_cmd_ready, raw_cmd_valid, raw_cmd_ready, raw_cmd_snappy;
    wire gzip_rsp_valid, gzip_rsp_ready, raw_rsp_valid, raw_rsp_ready;
    wire gzip_src_paid, gzip_src_corrected, gzip_codec_paid, raw_src_paid, raw_src_corrected;
    wire raw_codec_paid, raw_decoder_paid, raw_echo_snappy;
    wire [1:0] gzip_status, gzip_src_status, raw_src_status;
    wire [2:0] gzip_codec_status, raw_status, raw_codec_status, raw_decoder_status;
    wire [2:0] gzip_embedded_error;
    wire [7:0] gzip_tag, gzip_decoded, raw_tag, raw_decoded;
    wire [31:0] gzip_src_bytes, raw_src_bytes, raw_crc, raw_epoch;
    wire [1023:0] gzip_record, raw_record;
    wire [1:0] gzip_guard_fault, raw_guard_fault, gzip_guard_rsp_ready, raw_guard_rsp_ready;
    wire gzip_source_fault, raw_source_fault, gzip_fault, raw_fault;
    requests_t gzip_req, raw_req, selected_req;
    receipt_t packet_d, packet_q;
    logic [31:0] booked_epoch_q;
    logic [7:0] booked_tag_q;
    logic held_q, local_fault_q;

    wire route_valid, route_rejected, owner_gzip, owner_raw, route_fault, route_cmd_ready;
    wire [1:0] route_codec;
    wire [1:0] routed_req_ready, routed_rsp_valid, routed_rsp_ready;
    wire [1:0][1:0] routed_rsp_op;
    wire [1:0][GUARD_TAG_BITS-1:0] routed_rsp_tag;
    wire [1:0][511:0] routed_rsp_data;
    wire [1:0] routed_rsp_corrected, routed_rsp_error;
    wire tagged_fault, tag_budget_ok, tag_scope_drained;
    wire guard_head_present = routed_rsp_valid !== 2'b00;
    wire off_route_head = !owner_gzip && !owner_raw && guard_head_present;
    wire allow_new_route = !local_fault_q && !off_route_head && !tagged_fault && !reusable_child_fault;
    assign cmd_ready = route_cmd_ready && allow_new_route;
    wire cmd_fire = cmd_valid && cmd_ready;
    wire route_take = route_valid && !held_q;
    wire raw_matches = raw_tag === booked_tag_q && raw_epoch === booked_epoch_q &&
                       raw_echo_snappy === (route_codec == 2'd2);
    wire gzip_matches = gzip_tag === booked_tag_q;

    wire scope_rearm = REUSE_TAGGED_GUARD && (rsp_valid && rsp_ready) &&
                       tag_scope_drained && !protocol_fault && packet_q.status != PROTOCOL;
    VX_de_cold_record_route_owner #(.ALLOW_REUSE(REUSE_TAGGED_GUARD)) u_owner (
        .clk,.reset,.cmd_valid(cmd_valid && allow_new_route),.cmd_ready(route_cmd_ready),.cmd_codec,.cmd_crc_present,
        .gzip_cmd_valid,.gzip_cmd_ready,.raw_cmd_valid,.raw_cmd_ready,.raw_cmd_snappy,
        .gzip_result_valid(gzip_rsp_valid),.gzip_result_ready(gzip_rsp_ready),
        .raw_result_valid(raw_rsp_valid),.raw_result_ready(raw_rsp_ready),
        .result_valid(route_valid),.result_ready(!held_q),.result_codec(route_codec),
        .result_rejected(route_rejected),.owner_gzip,.owner_raw,.protocol_fault(route_fault),
        .cmd_budget_ok(tag_budget_ok),.rearm(scope_rearm)
    );

    wire [55:0] gzip_feed_audit, raw_feed_audit;
    assign source_feed_audit = owner_gzip ? gzip_feed_audit : owner_raw ? raw_feed_audit : '0;
    assign selected_req = owner_gzip ? gzip_req : owner_raw ? raw_req : '0;
    assign routed_rsp_ready = owner_gzip ? gzip_guard_rsp_ready : owner_raw ? raw_guard_rsp_ready : '0;
    if (REUSE_TAGGED_GUARD) begin : g_tagged_guard
        // The aligned reader emits at most floor(bytes/8) full fragments
        // and at most 3 naturally aligned fragments at each end. Charge the
        // entire bound to both lanes conservatively before dispatching.
        localparam integer BUDGET_BITS = GUARD_TAG_BITS > 32 ? GUARD_TAG_BITS : 32;
        wire [31:0] needed_tags = (cmd_bytes >> 3) + 32'd6;
        wire [1:0][GUARD_TAG_BITS-1:0] tags_available;
        wire [1:0] legal_read, tag_read_ready, tags_exhausted;
        wire book_fault;
        for (genvar i=0;i<2;++i) begin : g_read_form
            assign legal_read[i] = ({selected_req.op[i],selected_req.data[i],
                                     selected_req.strobe[i]} === '0);
        end
        wire invalid_read = (selected_req.valid & ~legal_read) != 0;
        assign tagged_fault = book_fault || invalid_read;
        assign tag_budget_ok = ((^cmd_bytes === 1'b1) || (^cmd_bytes === 1'b0)) &&
                               tags_exhausted == 0 &&
                               BUDGET_BITS'(tags_available[0]) >= BUDGET_BITS'(needed_tags) &&
                               BUDGET_BITS'(tags_available[1]) >= BUDGET_BITS'(needed_tags);
        assign routed_req_ready = tag_read_ready & legal_read;
        assign {guard_req_op,guard_req_data,guard_req_strobe,routed_rsp_op} = '0;
        VX_de_guarded_read_epoch_tags #(.ADDR_BITS(HBM_ADDR_WIDTH),.TAG_BITS(GUARD_TAG_BITS)) u_tags (
            .clk,.reset,.allow_fault_drain(owner_gzip || owner_raw),.read_valid(selected_req.valid & legal_read),.read_ready(tag_read_ready),
            .read_addr(selected_req.beat),.read_tag(selected_req.tag),
            .read_reply_valid(routed_rsp_valid),.read_reply_ready(routed_rsp_ready),.read_reply_tag(routed_rsp_tag),
            .read_reply_data(routed_rsp_data),.read_reply_corrected(routed_rsp_corrected),.read_reply_error(routed_rsp_error),
            .guard_valid(guard_req_valid),.guard_ready(guard_req_ready),.guard_addr(guard_req_beat),.guard_tag(guard_req_tag),
            .guard_reply_valid(guard_rsp_valid),.guard_reply_ready(guard_rsp_ready),.guard_reply_op(guard_rsp_op),
            .guard_reply_tag(guard_rsp_tag),.guard_reply_data(guard_rsp_data),.guard_reply_corrected(guard_rsp_corrected),
            .guard_reply_error(guard_rsp_error),.all_drained(tag_scope_drained),.exhausted(tags_exhausted),
            .tags_available,.protocol_fault(book_fault)
        );
    end else begin : g_fixed_guard
        assign {guard_req_valid,guard_req_op,guard_req_beat,guard_req_tag,guard_req_data,guard_req_strobe} = selected_req;
        assign {routed_rsp_valid,routed_rsp_op,routed_rsp_tag,routed_rsp_data,routed_rsp_corrected,routed_rsp_error} =
               {guard_rsp_valid,guard_rsp_op,guard_rsp_tag,guard_rsp_data,guard_rsp_corrected,guard_rsp_error};
        assign routed_req_ready = guard_req_ready;
        assign guard_rsp_ready = routed_rsp_ready;
        assign {tagged_fault,tag_budget_ok,tag_scope_drained} = 3'b011;
    end
    // Both child routes reset together and only the booked child sees lower
    // VALID. Keep sticky diagnostics visible even after its final handshake.
    assign guard_protocol_fault = gzip_guard_fault | raw_guard_fault;
    assign source_protocol_fault = gzip_source_fault || raw_source_fault;
    wire reusable_child_fault = REUSE_TAGGED_GUARD &&
                                ((guard_protocol_fault !== 2'b00) || (source_protocol_fault !== 1'b0));
    // A producer terminal has already drained all legitimate lower read debt.
    // A new lower head on that capture edge must not authorize fresh data.
    wire terminal_guard_head = route_take && guard_head_present;
    wire unowned_guard = (!owner_gzip && (gzip_req.valid !== 2'b00))
                      || (!owner_raw && (raw_req.valid !== 2'b00)) || off_route_head || terminal_guard_head;
    assign protocol_fault = !reset && (local_fault_q || route_fault || unowned_guard ||
                                       gzip_fault || raw_fault || tagged_fault || reusable_child_fault);

    assign rsp_valid = !reset && held_q;
    assign {rsp_codec,rsp_epoch,rsp_tag,rsp_status,rsp_source_paid,rsp_source_prefix_corrected,
            rsp_source_status,rsp_source_bytes,rsp_codec_paid,rsp_raw_decoder_paid,
            rsp_codec_status,rsp_gzip_embedded_error,rsp_raw_decoder_status,rsp_decoded_crc32,rsp_decoded_bytes,rsp_record}
        = rsp_valid ? packet_q : '0;

    always_comb begin
        packet_d = '0;
        packet_d.codec = route_codec;
        packet_d.epoch = booked_epoch_q;
        packet_d.tag = booked_tag_q;
        packet_d.status = PROTOCOL;
        if (route_rejected && !protocol_fault) begin
            packet_d.status = DESCRIPTOR;
        end else if (owner_gzip && gzip_matches) begin
            packet_d = {route_codec,booked_epoch_q,booked_tag_q,PROTOCOL,gzip_src_paid,gzip_src_corrected,
                        gzip_src_status,gzip_src_bytes,gzip_codec_paid,1'b0,
                        gzip_codec_status,gzip_embedded_error,3'b0,32'b0,gzip_decoded,1024'b0};
            if (!protocol_fault) begin
                packet_d.status = (gzip_status == 0) ? OK :
                                  (gzip_status == 1) ? SOURCE : (gzip_status == 2) ? CODEC : PROTOCOL;
                if (packet_d.status == OK)
                    packet_d.record = gzip_record;
            end
        end else if (owner_raw && raw_matches) begin
            packet_d = {route_codec,booked_epoch_q,booked_tag_q,PROTOCOL,raw_src_paid,raw_src_corrected,
                        raw_src_status,raw_src_bytes,raw_codec_paid,raw_decoder_paid,
                        raw_codec_status,3'b0,raw_decoder_status,raw_crc,raw_decoded,1024'b0};
            if (!protocol_fault) begin
                packet_d.status = (raw_status <= CODEC) ? raw_status : PROTOCOL;
                if (packet_d.status == OK)
                    packet_d.record = raw_record;
            end
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            {booked_epoch_q,booked_tag_q,held_q,local_fault_q,packet_q} <= '0;
        end else begin
            if (cmd_fire) begin
                booked_epoch_q <= cmd_epoch;
                booked_tag_q <= cmd_tag;
            end
            if (route_take) begin
                packet_q <= packet_d;
                held_q <= 1'b1;
                if (packet_d.status == PROTOCOL)
                    local_fault_q <= 1'b1;
            end else if (rsp_valid && rsp_ready) begin
                packet_q <= '0;
                held_q <= 1'b0;
            end
            if (unowned_guard || tagged_fault || reusable_child_fault)
                local_fault_q <= 1'b1;
        end
    end

    VX_de_gzip_readahead_record #(
        .ADDR_WIDTH(ADDR_WIDTH),.HBM_ADDR_WIDTH(HBM_ADDR_WIDTH),.JOB_TAG_BITS(8),
        .GUARD_TAG_BITS(GUARD_TAG_BITS),.READ_TAG(READ_TAG),.RECORD_BYTES(128)
    ) u_gzip (
        .source_feed_audit(gzip_feed_audit),
        .clk,.reset,.cmd_valid(gzip_cmd_valid),.cmd_ready(gzip_cmd_ready),
        .cmd_tag,.cmd_base,.cmd_bytes,.cmd_window_base,.cmd_window_end,.source_terminal_allow,
        .gzip_terminal_allow(codec_terminal_allow),.rsp_valid(gzip_rsp_valid),.rsp_ready(gzip_rsp_ready),
        .rsp_tag(gzip_tag),.rsp_status(gzip_status),.rsp_record(gzip_record),
        .rsp_source_valid(gzip_src_paid),.rsp_source_status(gzip_src_status),.rsp_source_bytes(gzip_src_bytes),
        .rsp_source_prefix_corrected(gzip_src_corrected),.rsp_gzip_valid(gzip_codec_paid),
        .rsp_gzip_status(gzip_codec_status),.rsp_raw_error(gzip_embedded_error),
        .rsp_staged_bytes(gzip_decoded),.guard_req_valid(gzip_req.valid),
        .guard_req_ready(owner_gzip ? routed_req_ready : '0),.guard_req_op(gzip_req.op),
        .guard_req_beat(gzip_req.beat),.guard_req_tag(gzip_req.tag),.guard_req_data(gzip_req.data),
        .guard_req_strobe(gzip_req.strobe),.guard_rsp_valid(owner_gzip ? routed_rsp_valid : '0),
        .guard_rsp_ready(gzip_guard_rsp_ready),
        .guard_rsp_op(routed_rsp_op),.guard_rsp_tag(routed_rsp_tag),.guard_rsp_data(routed_rsp_data),
        .guard_rsp_corrected(routed_rsp_corrected),.guard_rsp_error(routed_rsp_error),.guard_protocol_fault(gzip_guard_fault),
        .source_protocol_fault(gzip_source_fault),.protocol_fault(gzip_fault)
    );

    VX_de_verified_raw_readahead_record #(
        .ADDR_WIDTH(ADDR_WIDTH),.HBM_ADDR_WIDTH(HBM_ADDR_WIDTH),
        .GUARD_TAG_BITS(GUARD_TAG_BITS),.READ_TAG(READ_TAG)
    ) u_raw (
        .source_feed_audit(raw_feed_audit),
        .clk,.reset,.cmd_valid(raw_cmd_valid),.cmd_ready(raw_cmd_ready),
        .cmd_epoch,.cmd_tag,.cmd_snappy(raw_cmd_snappy),.cmd_base,.cmd_bytes,.cmd_expected_crc32,
        .cmd_window_base,.cmd_window_end,.source_terminal_allow,.codec_terminal_allow,
        .rsp_valid(raw_rsp_valid),.rsp_ready(raw_rsp_ready),.rsp_epoch(raw_epoch),.rsp_tag(raw_tag),
        .rsp_snappy(raw_echo_snappy),.rsp_status(raw_status),.rsp_source_paid(raw_src_paid),
        .rsp_source_status(raw_src_status),.rsp_source_bytes(raw_src_bytes),
        .rsp_source_prefix_corrected(raw_src_corrected),.rsp_codec_paid(raw_codec_paid),.rsp_codec_status(raw_codec_status),
        .rsp_decoder_paid(raw_decoder_paid),.rsp_decoder_status(raw_decoder_status),
        .rsp_decoded(raw_decoded),.rsp_decoded_crc32(raw_crc),.rsp_record(raw_record),
        .guard_req_valid(raw_req.valid),.guard_req_ready(owner_raw ? routed_req_ready : '0),
        .guard_req_op(raw_req.op),.guard_req_beat(raw_req.beat),.guard_req_tag(raw_req.tag),
        .guard_req_data(raw_req.data),.guard_req_strobe(raw_req.strobe),
        .guard_rsp_valid(owner_raw ? routed_rsp_valid : '0),.guard_rsp_ready(raw_guard_rsp_ready),
        .guard_rsp_op(routed_rsp_op),.guard_rsp_tag(routed_rsp_tag),.guard_rsp_data(routed_rsp_data),
        .guard_rsp_corrected(routed_rsp_corrected),.guard_rsp_error(routed_rsp_error),
        .guard_protocol_fault(raw_guard_fault),.source_protocol_fault(raw_source_fault),
        .protocol_fault(raw_fault)
    );

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid && $stable(packet_q));
    assert property (@(posedge clk) disable iff (reset)
        $rose(rsp_valid) |-> $past(route_take));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && rsp_status==OK |-> rsp_source_paid && rsp_codec_paid &&
        rsp_source_bytes!=0 && rsp_decoded_bytes==8'd128);
    assert property (@(posedge clk) disable iff (reset)
        (!rsp_valid || rsp_status!=OK) |-> rsp_record=='0);
`endif
endmodule
