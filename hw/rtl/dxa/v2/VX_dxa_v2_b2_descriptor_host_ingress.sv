// SPDX-License-Identifier: Apache-2.0
// Optional protected host metadata front end. A doorbell never grants a
// host read or manufactures an already-staged record. The unchanged P32
// decoder remains the only canonical LE128 validator.
module VX_dxa_v2_b2_descriptor_host_ingress
    import VX_dxa_v2_b2_descriptor_queue_pkg::*;
#(
    parameter logic [31:0] META_BASE = 32'h8000,
    parameter integer AXI_ID_WIDTH = 6,
    parameter logic [AXI_ID_WIDTH-1:0] AXI_ID = '0,
    parameter bit WIDE_LMEM_WINDOW = 1'b0
) (
    input wire clk,
    input wire reset,
    input wire protected_enable,
    input wire stop_new,
    input wire queue_parked,
    input wire [63:0] queue_staged_tail,
    input wire [1:0] queue_slot_live,

    input wire ingest_valid,
    output wire ingest_ready,
    input wire [63:0] ingest_ticket,
    input wire [31:0] ingest_epoch,
    input wire [7:0] ingest_tag,

    output wire staged_valid,
    input wire staged_ready,
    output wire [63:0] staged_ticket,
    output wire [31:0] staged_epoch,
    output stage_desc_t staged_desc,

    output wire ingest_rsp_valid,
    input wire ingest_rsp_ready,
    output wire [63:0] ingest_rsp_ticket,
    output wire [31:0] ingest_rsp_epoch,
    output wire [7:0] ingest_rsp_tag,
    output wire [3:0] ingest_rsp_status,
    output wire [1:0] ingest_rsp_meta_beats,
    output wire ingest_rsp_stage_paid,
    output wire ingress_parked,
    output wire ingress_protocol_fault,

    output wire axi_arvalid,
    input wire axi_arready,
    output wire [63:0] axi_araddr,
    output wire [AXI_ID_WIDTH-1:0] axi_arid,
    output wire [7:0] axi_arlen,
    output wire [2:0] axi_arsize,
    output wire [1:0] axi_arburst,
    input wire axi_rvalid,
    output wire axi_rready,
    input wire [511:0] axi_rdata,
    input wire [AXI_ID_WIDTH-1:0] axi_rid,
    input wire [1:0] axi_rresp,
    input wire axi_rlast
);
    localparam logic [2:0] CTA_MASK = 3'b101;
    localparam logic [3:0] OK = 4'd0, BAD_INGRESS = 4'd6;
    localparam bit META_OK = META_BASE[6:0] == 7'd0 && META_BASE <= 32'h7fff_ff00;
    typedef enum logic [2:0] {IDLE, P32_OFFER, P32_OWNED, RESPOND, PARK} state_t;
    state_t state_q;
    logic [63:0] ticket_q;
    logic [31:0] epoch_q;
    logic [7:0] tag_q;
    logic slot_q, stage_offer_q, stage_paid_q, local_fault_q;
    logic [3:0] status_q;
    logic [1:0] beats_q;

    wire [64:0] next_ticket = {1'b0, queue_staged_tail} + 65'd64;
    wire next_slot = queue_staged_tail[6];
    wire accept_boundary = META_OK && !next_ticket[64]
        && (queue_staged_tail[5:0] == 6'd0)
        && !queue_slot_live[next_slot];
    wire legal_offer = (ingest_ticket === next_ticket[63:0])
        && (((^{ingest_epoch,ingest_tag}) === 1'b0) || ((^{ingest_epoch,ingest_tag}) === 1'b1)) && (ingest_epoch != 32'd0);
    wire p32_fetch_ready, p32_rsp_valid, p32_protocol_fault;
    wire [7:0] p32_rsp_tag;
    wire [2:0] p32_rsp_status;
    wire [1:0] p32_rsp_meta_beats;
    wire p32_rsp_corrected;
    wire p32_cmd_valid, p32_cmd_ready;
    wire [12:0] command_lmem;
    wire [2:0] command_cta_mask;
    wire reader_fault, reader_parked, reader_busy;

    wire [31:0] desc_base = META_BASE + (slot_q ? 32'd128 : 32'd0);
    wire [31:0] payload_base = slot_q ? 32'h480 : 32'h200;
    wire [31:0] payload_end = slot_q ? 32'h600 : 32'h380;
    wire [12:0] lmem_base = slot_q ? 13'h13c : 13'h03c;
    wire [13:0] lmem_start = slot_q ? 14'h120 : 14'h020;
    // Match the fixed publish lease; descriptor bytes cannot enlarge it.
    wire [13:0] lmem_end = WIDE_LMEM_WINDOW
        ? (slot_q ? 14'h19c : 14'h09c) : (slot_q ? 14'h160 : 14'h060);

    wire command_match = (staged_desc.tag === tag_q)
        && (command_lmem === lmem_base) && (command_cta_mask === CTA_MASK);
    wire response_match = (p32_rsp_tag === tag_q) && !p32_rsp_corrected
        && ((p32_rsp_status == 3'd0)
             ? (stage_paid_q && p32_rsp_meta_beats == 2'd2) : !stage_paid_q);
    wire paid_fault = (state_q == P32_OWNED)
        && ((p32_cmd_valid && !command_match) || (p32_rsp_valid && !response_match));
    wire p32_rsp_ready = !reset && (state_q == P32_OWNED) && response_match
        && !p32_protocol_fault && !reader_fault && !local_fault_q;

    assign ingest_ready = !reset && (state_q == IDLE) && protected_enable
        && !stop_new && !queue_parked && !reader_fault && !reader_busy && !reader_parked
        && !local_fault_q && accept_boundary;
    // Only the real validator command can stage; actual stage acceptance
    // is its sole command payment. In particular, result/diagnostic signals
    // cannot make a pending or denied descriptor appear staged. Once a
    // checked offer is registered, the queue denies new acceptance on
    // ingress_protocol_fault; the held offer does not retract.
    assign staged_valid = !reset && (state_q == P32_OWNED) && stage_offer_q;
    assign p32_cmd_ready = staged_valid && staged_ready;
    assign staged_ticket = ticket_q;
    assign staged_epoch = epoch_q;
    assign ingest_rsp_valid = !reset && (state_q == RESPOND);
    assign ingest_rsp_ticket = ticket_q;
    assign ingest_rsp_epoch = epoch_q;
    assign ingest_rsp_tag = tag_q;
    assign ingest_rsp_status = status_q;
    assign ingest_rsp_meta_beats = beats_q;
    assign ingest_rsp_stage_paid = stage_paid_q;
    assign ingress_protocol_fault = local_fault_q || p32_protocol_fault || reader_fault;
    assign ingress_parked = !reset && ((state_q == PARK) || ingress_protocol_fault || reader_parked);

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            ticket_q <= '0;
            epoch_q <= '0;
            tag_q <= '0;
            slot_q <= 1'b0;
            stage_offer_q <= 1'b0;
            stage_paid_q <= 1'b0;
            local_fault_q <= 1'b0;
            status_q <= BAD_INGRESS;
            beats_q <= '0;
        end else begin
            if (paid_fault)
                local_fault_q <= 1'b1;
            case (state_q)
                IDLE: begin
                    if (ingest_valid && ingest_ready) begin
                        ticket_q <= ingest_ticket;
                        epoch_q <= ingest_epoch;
                        tag_q <= ingest_tag;
                        slot_q <= next_slot;
                        stage_offer_q <= 1'b0;
                        stage_paid_q <= 1'b0;
                        beats_q <= '0;
                        status_q <= BAD_INGRESS;
                        state_q <= legal_offer ? P32_OFFER : RESPOND;
                    end
                end
                P32_OFFER: begin
                    if (p32_fetch_ready)
                        state_q <= P32_OWNED;
                end
                P32_OWNED: begin
                    if (p32_cmd_valid && command_match && !ingress_protocol_fault
                        && !queue_parked && !stage_paid_q && !stage_offer_q)
                        stage_offer_q <= 1'b1;
                    if (p32_cmd_ready) begin
                        stage_offer_q <= 1'b0;
                        stage_paid_q <= 1'b1;
                    end
                    if (p32_rsp_valid && p32_rsp_ready) begin
                        status_q <= {1'b0,p32_rsp_status};
                        beats_q <= p32_rsp_meta_beats;
                        state_q <= RESPOND;
                    end else if (ingress_protocol_fault && !staged_valid) begin
                        state_q <= PARK;
                    end
                end
                RESPOND: begin
                    if (ingest_rsp_valid && ingest_rsp_ready)
                        state_q <= ingress_protocol_fault ? PARK : IDLE;
                end
                PARK: begin end
                default: begin
                    local_fault_q <= 1'b1;
                    state_q <= PARK;
                end
            endcase
        end
    end

    wire req_valid, req_ready, rsp_valid, rsp_ready;
    wire [1:0] req_op, rsp_op;
    wire [24:0] req_beat;
    wire [7:0] req_tag, rsp_tag;
    wire [511:0] req_data, rsp_data;
    wire [63:0] req_strb;
    wire rsp_error, rsp_corrected;
    VX_dxa_v2_guarded_descriptor_fetch #(
        .ADDR_WIDTH(32), .LMEM_ADDR_WIDTH(13), .DIM_WIDTH(8),
        .NUM_CTA(3), .TAG_WIDTH(8), .GUARD_TAG_WIDTH(8), .LMEM_ENDPOINT_ROWS(128)
    ) validator (
        .clk, .reset, .fetch_valid(state_q == P32_OFFER), .fetch_ready(p32_fetch_ready),
        .fetch_tag(tag_q), .fetch_desc_addr(desc_base), .fetch_desc_window_base(desc_base),
        .fetch_desc_window_end(desc_base + 32'd128), .fetch_payload_window_base(payload_base),
        .fetch_payload_window_end(payload_end), .fetch_lmem_base(lmem_base),
        .fetch_lmem_window_base(lmem_start), .fetch_lmem_window_end(lmem_end), .fetch_cta_mask(CTA_MASK),
        .fetch_rsp_valid(p32_rsp_valid), .fetch_rsp_ready(p32_rsp_ready), .fetch_rsp_tag(p32_rsp_tag),
        .fetch_rsp_status(p32_rsp_status), .fetch_rsp_meta_beats(p32_rsp_meta_beats),
        .fetch_rsp_corrected(p32_rsp_corrected), .protocol_fault(p32_protocol_fault),
        .dxa_cmd_valid(p32_cmd_valid), .dxa_cmd_ready(p32_cmd_ready),
        .dxa_cmd_lmem_base(command_lmem), .dxa_cmd_cta_mask(command_cta_mask),
        .dxa_cmd_tag(staged_desc.tag),
        .dxa_cmd_rank(staged_desc.rank),
        .dxa_cmd_elem_log2(staged_desc.elem_log2),
        .dxa_cmd_source_base(staged_desc.source_base),
        .dxa_cmd_shape(staged_desc.shape),
        .dxa_cmd_extent(staged_desc.extent),
        .dxa_cmd_origin(staged_desc.origin),
        .dxa_cmd_strides(staged_desc.strides),
        .dxa_cmd_expected_bytes(staged_desc.expected_bytes),
        .dxa_cmd_oob_fill(staged_desc.oob_fill),
        .dxa_cmd_swizzle(staged_desc.swizzle),
        .dxa_cmd_im2col(staged_desc.im2col),
        .dxa_cmd_batch(staged_desc.batch),
        .dxa_cmd_step(staged_desc.step),
        .dxa_cmd_dilation(staged_desc.dilation),
        .dxa_cmd_pad(staged_desc.pad),
        .dxa_cmd_decompress(staged_desc.decompress),
        .dxa_cmd_codec(staged_desc.codec),
        .dxa_cmd_input_bytes(staged_desc.input_bytes),
        .guard_req_valid(req_valid), .guard_req_ready(req_ready), .guard_req_op(req_op),
        .guard_req_beat(req_beat), .guard_req_tag(req_tag), .guard_req_data(req_data),
        .guard_req_strobe(req_strb), .guard_rsp_valid(rsp_valid), .guard_rsp_ready(rsp_ready),
        .guard_rsp_op(rsp_op), .guard_rsp_tag(rsp_tag), .guard_rsp_data(rsp_data),
        .guard_rsp_corrected(rsp_corrected), .guard_rsp_error(rsp_error)
    );

    VX_dxa_v2_b2_descriptor_axi_reader #(
        .META_BASE({32'd0,META_BASE}), .GUARD_TAG_W(8), .AXI_ID_W(AXI_ID_WIDTH), .AXI_ID(AXI_ID)
    ) reader (
        .clk, .reset, .slot_valid((state_q == P32_OFFER) || (state_q == P32_OWNED)),
        .slot_select(slot_q),
        .guard_req_valid(req_valid), .guard_req_ready(req_ready), .guard_req_op(req_op),
        .guard_req_beat(req_beat), .guard_req_tag(req_tag), .guard_req_data(req_data),
        .guard_req_strobe(req_strb), .guard_rsp_valid(rsp_valid), .guard_rsp_ready(rsp_ready),
        .guard_rsp_op(rsp_op), .guard_rsp_tag(rsp_tag), .guard_rsp_data(rsp_data),
        .guard_rsp_corrected(rsp_corrected), .guard_rsp_error(rsp_error),
        .axi_arvalid, .axi_arready, .axi_araddr, .axi_arid, .axi_arlen, .axi_arsize, .axi_arburst,
        .axi_rvalid, .axi_rready, .axi_rdata, .axi_rid, .axi_rresp, .axi_rlast,
        .busy(reader_busy), .parked(reader_parked), .protocol_fault(reader_fault)
    );

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        staged_valid && !staged_ready |=> staged_valid
        && $stable({staged_ticket,staged_epoch,staged_desc}));
    assert property (@(posedge clk) disable iff (reset)
        ingest_rsp_valid && !ingest_rsp_ready |=> ingest_rsp_valid
        && $stable({ingest_rsp_ticket,ingest_rsp_epoch,ingest_rsp_tag,
                    ingest_rsp_status,ingest_rsp_meta_beats,ingest_rsp_stage_paid}));
    assert property (@(posedge clk) disable iff (reset)
        ingest_rsp_valid && ingest_rsp_status == OK |-> ingest_rsp_stage_paid
        && ingest_rsp_meta_beats == 2'd2);
`endif
endmodule
