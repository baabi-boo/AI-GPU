// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

//
// Opt-in read-only consumer for one exclusively mapped guarded DXA job.
// Observe its actual joined launch and accepted dispatcher records. A
// receipt grants one aligned word read only on that physical CTA's LSU
// port. This is not a stock barrier, cache, or isolation interface.
module VX_dxa_v2_cta_lmem_read_gate #(
    parameter integer NUM_CTA = 8,
    parameter integer TAG_WIDTH = 8,
    parameter integer LMEM_ADDR_WIDTH = 18,
    parameter integer ENDPOINT_ROWS = 128,
    parameter integer LSU_TAG_WIDTH = 8,
    localparam integer COUNT_WIDTH = LMEM_ADDR_WIDTH + 1,
    localparam integer WORD_ADDR_WIDTH = $clog2(ENDPOINT_ROWS * 4)
) (
    input  wire                                               clk,
    input  wire                                               reset,

    output wire                                               launch_ready,
    input  wire                                               launch_fire,
    input  wire [TAG_WIDTH-1:0]                               launch_tag,
    input  wire [NUM_CTA-1:0]                                 launch_cta_mask,
    input  wire [2:0]                                         launch_rank,
    input  wire [LMEM_ADDR_WIDTH-1:0]                         launch_lmem_base,
    input  wire [COUNT_WIDTH-1:0]                             launch_expected_bytes,
    input  wire [1:0]                                         launch_swizzle,

    input  wire [NUM_CTA-1:0]                                 cta_fire,
    input  wire [NUM_CTA-1:0][TAG_WIDTH-1:0]                  cta_tag,
    input  wire [NUM_CTA-1:0][1:0]                            cta_outcome,
    input  wire [NUM_CTA-1:0][COUNT_WIDTH-1:0]                cta_bytes,
    input  wire                                               agg_fire,
    input  wire [TAG_WIDTH-1:0]                               agg_tag,
    input  wire [NUM_CTA-1:0]                                 agg_cta_mask,
    input  wire [NUM_CTA-1:0]                                 agg_notified_mask,
    input  wire [1:0]                                         agg_outcome,
    input  wire [3:0]                                         agg_status,
    input  wire [2:0]                                         agg_codec_status,
    input  wire [NUM_CTA-1:0][COUNT_WIDTH-1:0]                agg_bytes,

    input  wire                                               release_valid,
    output wire                                               release_ready,
    input  wire [TAG_WIDTH-1:0]                               release_tag,

    input  wire [NUM_CTA-1:0]                                 read_req_valid,
    output wire [NUM_CTA-1:0]                                 read_req_ready,
    input  wire [NUM_CTA-1:0][TAG_WIDTH-1:0]                  read_req_job_tag,
    input  wire [NUM_CTA-1:0][LSU_TAG_WIDTH-1:0]              read_req_tag,
    input  wire [NUM_CTA-1:0][LMEM_ADDR_WIDTH-1:0]            read_req_offset,
    output wire [NUM_CTA-1:0]                                 read_rsp_valid,
    input  wire [NUM_CTA-1:0]                                 read_rsp_ready,
    output wire [NUM_CTA-1:0][TAG_WIDTH-1:0]                  read_rsp_job_tag,
    output wire [NUM_CTA-1:0][LSU_TAG_WIDTH-1:0]              read_rsp_tag,
    output wire [NUM_CTA-1:0][2:0]                            read_rsp_status,
    output wire [NUM_CTA-1:0][63:0]                           read_rsp_data,
    output logic                                              protocol_fault,

    VX_lsu_mem_if.master                                     lsu_m [NUM_CTA]
);
    localparam integer SPAN_WIDTH = LMEM_ADDR_WIDTH + 2;
    localparam [SPAN_WIDTH-1:0] ENDPOINT_BYTES = SPAN_WIDTH'(ENDPOINT_ROWS * 32);
    localparam [1:0] SUCCESS = 2'd0, PREFLIGHT_FAIL = 2'd1, TRANSFER_FAIL = 2'd2, PROTOCOL_FAIL = 2'd3;
    localparam [2:0] READ_OK = 3'd0, NO_CONTEXT = 3'd1, BAD_SPAN = 3'd2,
                     CANCELLED = 3'd3, PROTOCOL_ERROR = 3'd4, ALREADY_USED = 3'd5;
    typedef enum logic [2:0] {LEASE_IDLE, LEASE_OWNED, LEASE_OPEN, LEASE_FAILED, LEASE_FAULT} lease_state_t;
    typedef enum logic [2:0] {EVENT_WAIT, EVENT_OK, EVENT_FAILED, EVENT_PROTOCOL, EVENT_BAD} event_state_t;
    typedef enum logic [2:0] {READ_IDLE, READ_WAIT, READ_OFFER, READ_RESPONSE, READ_LOCAL} read_state_t;

    lease_state_t lease_state;
    logic [TAG_WIDTH-1:0] job_tag;
    logic [NUM_CTA-1:0] job_mask;
    logic [LMEM_ADDR_WIDTH-1:0] job_base;
    logic [SPAN_WIDTH-1:0] job_end;
    logic [COUNT_WIDTH-1:0] job_bytes;
    logic contiguous_span;

    wire [SPAN_WIDTH-1:0] launch_end = SPAN_WIDTH'(launch_lmem_base) + SPAN_WIDTH'(launch_expected_bytes);
    // The binder supplies the real descriptor's fields and exclusive CTA
    // mapping. Only rank-one unswizzled successful transfers prove this
    // contiguous physical interval; a reported byte count alone does not.
    wire launch_span_ok = launch_rank == 3'd1 && launch_swizzle == 0
                       && launch_expected_bytes != 0 && launch_end <= ENDPOINT_BYTES;
    wire permit_requests = lease_state == LEASE_OWNED || lease_state == LEASE_OPEN;
    wire [NUM_CTA-1:0] read_idle, event_seen, event_ok, event_failed, event_protocol;
    wire [NUM_CTA-1:0] bad_cta_event, bad_lsu_event, complete_count, bounded_count;
    wire all_reads_idle = &read_idle;
    assign launch_ready = !reset && lease_state == LEASE_IDLE && all_reads_idle;
    wire accept_launch = launch_fire && launch_ready;

    // These are passive observations of real acceptance, never ready
    // signals for the existing CTA mailboxes or the aggregate.
    wire owner_aggregate = !reset && agg_fire && lease_state == LEASE_OWNED && agg_tag == job_tag;
    wire aggregate_shape = agg_cta_mask == job_mask && agg_notified_mask == event_seen && cta_fire == '0;
    wire successful_aggregate = aggregate_shape && agg_outcome == SUCCESS && job_mask != '0
                              && event_ok == job_mask && (&complete_count)
                              && agg_status == 0 && agg_codec_status == 0;
    wire failed_preflight = aggregate_shape && agg_outcome == PREFLIGHT_FAIL
                         && agg_notified_mask == '0 && agg_status == 4'd1
                         && agg_codec_status == 0 && agg_bytes == '0;
    wire failed_transfer = aggregate_shape && agg_outcome == TRANSFER_FAIL && job_mask != '0
                        && event_failed == job_mask && (&bounded_count)
                        && agg_status >= 4'd2 && agg_status <= 4'd6;
    wire failed_protocol = aggregate_shape && agg_outcome == PROTOCOL_FAIL
                        && (agg_notified_mask == '0 || agg_notified_mask == job_mask)
                        && event_protocol == agg_notified_mask && agg_bytes == '0;
    wire known_failure = failed_preflight || failed_transfer || failed_protocol;
    wire cancel_now = owner_aggregate && known_failure;
    wire quarantine_now = owner_aggregate && !successful_aggregate && !known_failure;

    wire owner_release = permit_requests && release_tag == job_tag;
    wire release_intent = release_valid && owner_release;
    assign release_ready = !reset && (!owner_release || (lease_state == LEASE_OPEN && all_reads_idle));
    wire release_fire = release_valid && release_ready;
    wire accept_release = release_fire && owner_release;

    always_ff @(posedge clk) begin
        if (reset) begin
            lease_state <= LEASE_IDLE;
            job_tag <= '0;
            job_mask <= '0;
            job_base <= '0;
            job_end <= '0;
            job_bytes <= '0;
            contiguous_span <= 0;
            protocol_fault <= 0;
        end else begin
            if ((launch_fire && !launch_ready) || (release_fire && !owner_release)
                  || (agg_fire && !owner_aggregate) || quarantine_now
                  || (|bad_cta_event) || (|bad_lsu_event))
                protocol_fault <= 1;
            case (lease_state)
                LEASE_IDLE: if (accept_launch) begin
                    job_tag <= launch_tag;
                    job_mask <= launch_cta_mask;
                    job_base <= launch_lmem_base;
                    job_end <= launch_end;
                    job_bytes <= launch_expected_bytes;
                    contiguous_span <= launch_span_ok;
                    lease_state <= LEASE_OWNED;
                end
                LEASE_OWNED: if (owner_aggregate) begin
                    if (successful_aggregate)
                        lease_state <= LEASE_OPEN;
                    else if (known_failure)
                        lease_state <= LEASE_FAILED;
                    else
                        lease_state <= LEASE_FAULT;
                end
                LEASE_OPEN: if (accept_release)
                    lease_state <= LEASE_IDLE;
                LEASE_FAILED: if (all_reads_idle)
                    lease_state <= LEASE_IDLE;
                // An inconsistent owned terminal cannot prove that it is
                // safe to recycle the mapping. Coordinated reset is required.
                LEASE_FAULT: ;
                default: lease_state <= LEASE_FAULT;
            endcase
        end
    end

    for (genvar c = 0; c < NUM_CTA; ++c) begin : g_cta
        event_state_t event_state, incoming_event;
        read_state_t read_state;
        logic [WORD_ADDR_WIDTH-1:0] word_addr_r;
        logic [TAG_WIDTH-1:0] read_job_r;
        logic [LSU_TAG_WIDTH-1:0] read_tag_r;
        logic [2:0] local_result_r;
        logic read_used_r, lsu_suspect_r;

        wire owner_cta = cta_fire[c] && lease_state == LEASE_OWNED && job_mask[c] && cta_tag[c] == job_tag;
        always_comb begin
            incoming_event = EVENT_BAD;
            case (cta_outcome[c])
                SUCCESS: if (job_bytes != 0 && cta_bytes[c] == job_bytes)
                    incoming_event = EVENT_OK;
                TRANSFER_FAIL: if (cta_bytes[c] <= job_bytes)
                    incoming_event = EVENT_FAILED;
                PROTOCOL_FAIL: if (cta_bytes[c] == 0)
                    incoming_event = EVENT_PROTOCOL;
                default: ;
            endcase
        end
        wire malformed_owner_cta = owner_cta && (event_state != EVENT_WAIT || incoming_event == EVENT_BAD);
        assign bad_cta_event[c] = cta_fire[c] && (!owner_cta || malformed_owner_cta);
        assign event_seen[c] = event_state != EVENT_WAIT;
        assign event_ok[c] = event_state == EVENT_OK;
        assign event_failed[c] = event_state == EVENT_FAILED;
        assign event_protocol[c] = event_state == EVENT_PROTOCOL;
        assign complete_count[c] = agg_bytes[c] == (job_mask[c] ? job_bytes : '0);
        assign bounded_count[c] = job_mask[c] ? agg_bytes[c] <= job_bytes : agg_bytes[c] == 0;

        wire context_ok = permit_requests && job_mask[c] && read_req_job_tag[c] == job_tag;
        wire [SPAN_WIDTH-1:0] absolute_addr = SPAN_WIDTH'(job_base) + SPAN_WIDTH'(read_req_offset[c]);
        wire word_in_span = contiguous_span && absolute_addr[2:0] == 0
                         && absolute_addr + SPAN_WIDTH'(8) <= job_end;
        assign read_idle[c] = read_state == READ_IDLE;
        assign read_req_ready[c] = !reset && read_idle[c] && !accept_launch && !release_intent
                                && !cancel_now && !quarantine_now
                                && lease_state != LEASE_FAILED && lease_state != LEASE_FAULT;
        wire take_read = read_req_valid[c] && read_req_ready[c];

        assign lsu_m[c].req_valid = !reset && read_state == READ_OFFER;
        assign lsu_m[c].req_data.mask = 4'b0001;
        assign lsu_m[c].req_data.rw = 1'b0;
        assign lsu_m[c].req_data.addr = {{(3 * WORD_ADDR_WIDTH){1'b0}}, word_addr_r};
        assign lsu_m[c].req_data.data = '0;
        assign lsu_m[c].req_data.byteen = 32'h0000_00ff;
        assign lsu_m[c].req_data.user = '0;
        assign lsu_m[c].req_data.tag = read_tag_r;
        wire lsu_issue = lsu_m[c].req_valid && lsu_m[c].req_ready;

        // The exclusive stock LSU has a registered response. An echo
        // arriving before registered admission (including the issue edge)
        // does not settle debt. Only a matching tag and exact scalar mask
        // can produce an accepted read result. Exact-tag replay is not
        // distinguishable after reuse; reset must flush the mapped ports.
        wire lsu_owned = read_state == READ_RESPONSE
                      && lsu_m[c].rsp_data.tag == read_tag_r && lsu_m[c].rsp_data.mask == 4'b0001;
        assign lsu_m[c].rsp_ready = !reset && (!lsu_owned || read_rsp_ready[c]);
        assign bad_lsu_event[c] = lsu_m[c].rsp_valid && lsu_m[c].rsp_ready && !lsu_owned;
        wire real_result = lsu_owned && lsu_m[c].rsp_valid;
        assign read_rsp_valid[c] = !reset && (read_state == READ_LOCAL || real_result);
        assign read_rsp_job_tag[c] = read_job_r;
        assign read_rsp_tag[c] = read_tag_r;
        assign read_rsp_status[c] = read_state == READ_LOCAL ? local_result_r
                                 : lsu_suspect_r ? PROTOCOL_ERROR : READ_OK;
        assign read_rsp_data[c] = real_result && !lsu_suspect_r ? lsu_m[c].rsp_data.data[0] : '0;
        wire take_result = read_rsp_valid[c] && read_rsp_ready[c];

        always_ff @(posedge clk) begin
            if (reset) begin
                event_state <= EVENT_WAIT;
                read_state <= READ_IDLE;
                word_addr_r <= '0;
                read_job_r <= '0;
                read_tag_r <= '0;
                local_result_r <= READ_OK;
                read_used_r <= 0;
                lsu_suspect_r <= 0;
            end else begin
                if (accept_launch) begin
                    event_state <= EVENT_WAIT;
                    read_used_r <= 0;
                end else if (owner_cta) begin
                    event_state <= malformed_owner_cta ? EVENT_BAD : incoming_event;
                end

                case (read_state)
                    READ_IDLE: if (take_read) begin
                        read_job_r <= read_req_job_tag[c];
                        read_tag_r <= read_req_tag[c];
                        lsu_suspect_r <= 0;
                        if (!context_ok) begin
                            local_result_r <= NO_CONTEXT;
                            read_state <= READ_LOCAL;
                        end else if (!word_in_span) begin
                            local_result_r <= BAD_SPAN;
                            read_state <= READ_LOCAL;
                        end else if (read_used_r) begin
                            local_result_r <= ALREADY_USED;
                            read_state <= READ_LOCAL;
                        end else begin
                            word_addr_r <= WORD_ADDR_WIDTH'(absolute_addr >> 3);
                            read_state <= READ_WAIT;
                        end
                    end
                    READ_WAIT: begin
                        if (quarantine_now || lease_state == LEASE_FAULT
                            || event_state == EVENT_BAD || malformed_owner_cta) begin
                            local_result_r <= PROTOCOL_ERROR;
                            read_state <= READ_LOCAL;
                        end else if (cancel_now || lease_state == LEASE_FAILED
                                     || event_state == EVENT_FAILED || event_state == EVENT_PROTOCOL) begin
                            local_result_r <= CANCELLED;
                            read_state <= READ_LOCAL;
                        end else if (event_state == EVENT_OK) begin
                            read_state <= READ_OFFER;
                        end
                    end
                    // An already authorized offered request cannot be
                    // withdrawn later. Drain it and any held result first.
                    READ_OFFER: if (lsu_issue) begin
                        read_used_r <= 1;
                        lsu_suspect_r <= bad_lsu_event[c];
                        read_state <= READ_RESPONSE;
                    end
                    READ_RESPONSE: begin
                        if (bad_lsu_event[c])
                            lsu_suspect_r <= 1;
                        if (take_result)
                            read_state <= READ_IDLE;
                    end
                    READ_LOCAL: if (take_result)
                        read_state <= READ_IDLE;
                    default: read_state <= READ_IDLE;
                endcase
            end
        end

        `UNUSED_VAR (lsu_m[c].rsp_data.data[3:1])
`ifndef SYNTHESIS
        initial begin
            if ($bits(lsu_m[c].req_data.mask) != 4 || $bits(lsu_m[c].rsp_data.mask) != 4
                || $bits(lsu_m[c].req_data.data[0]) != 64 || $bits(lsu_m[c].rsp_data.data[0]) != 64
                || $bits(lsu_m[c].req_data.addr[0]) != WORD_ADDR_WIDTH
                || $bits(lsu_m[c].req_data.tag) != LSU_TAG_WIDTH
                || $bits(lsu_m[c].rsp_data.tag) != LSU_TAG_WIDTH)
                $fatal(1, "VX_dxa_v2_cta_lmem_read_gate: unsupported physical LSU geometry");
        end
`endif
`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset)
            lsu_m[c].req_valid && !lsu_m[c].req_ready |=>
            lsu_m[c].req_valid && $stable(lsu_m[c].req_data));
        assert property (@(posedge clk) disable iff (reset)
            lsu_issue |-> !read_used_r && job_mask[c] && contiguous_span);
        assert property (@(posedge clk) disable iff (reset)
            real_result |-> read_used_r && read_state == READ_RESPONSE);
        assert property (@(posedge clk) disable iff (reset)
            read_rsp_valid[c] && !read_rsp_ready[c] |=> read_rsp_valid[c]
            && $stable({read_rsp_job_tag[c], read_rsp_tag[c], read_rsp_status[c], read_rsp_data[c]}));
        assert property (@(posedge clk) disable iff (reset)
            cancel_now && failed_preflight |-> !lsu_m[c].req_valid && !real_result);
`endif
    end

`ifndef SYNTHESIS
    initial begin
        if ((NUM_CTA != 1 && NUM_CTA != 3 && NUM_CTA != 8) || TAG_WIDTH < 1 || LSU_TAG_WIDTH < 1
            || LMEM_ADDR_WIDTH < 6 || LMEM_ADDR_WIDTH > 30 || ENDPOINT_ROWS < 1
            || (ENDPOINT_ROWS & (ENDPOINT_ROWS - 1)) != 0 || ENDPOINT_ROWS > (1 << (LMEM_ADDR_WIDTH - 5)))
            $fatal(1, "VX_dxa_v2_cta_lmem_read_gate: unsupported endpoint or lease geometry");
    end
`endif
`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        accept_release |-> all_reads_idle && ((read_req_valid & read_req_ready) == '0));
    assert property (@(posedge clk) disable iff (reset)
        accept_launch |-> all_reads_idle && ((read_req_valid & read_req_ready) == '0));
`endif
endmodule
