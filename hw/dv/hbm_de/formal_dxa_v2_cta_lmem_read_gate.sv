// SPDX-License-Identifier: Apache-2.0
//
// Bounded proof of the opt-in guarded DXA CTA read gate against its real
// VX_lsu_mem_if ABI. Each setting has independent free inputs and two
// physical 32-byte rows. This is an accepted-record/registered endpoint
// proof, not a DMA, memory-content, stock-barrier, or replay proof.
//
// A binder must source launch from the real shared accepted descriptor,
// and CTA/aggregate pulses from the real dispatcher acceptances. We model
// those records as arbitrary (including wrong tags and bad shapes); do not
// infer DMA just from an abstract success record. The four LSU lanes are
// exclusive to their physical CTA. No eventual readiness, responses,
// truthful acceptance order, or payload contents are assumed.
// Keep cover bits as observable sticky outputs for one SAT model per goal.
module formal_dxa_v2_cta_lmem_read_gate (
    input wire clk,
    input wire [1:0] launch_offer,
    input wire [1:0][1:0] launch_tag,
    input wire [3:0] launch_cta_mask,
    input wire [1:0][2:0] launch_rank,
    input wire [1:0][5:0] launch_lmem_base,
    input wire [1:0][6:0] launch_expected_bytes,
    input wire [1:0][1:0] launch_swizzle,
    input wire [3:0] cta_fire,
    input wire [3:0][1:0] cta_tag,
    input wire [3:0][1:0] cta_outcome,
    input wire [3:0][6:0] cta_bytes,
    input wire [1:0] agg_fire,
    input wire [1:0][1:0] agg_tag,
    input wire [3:0] agg_cta_mask,
    input wire [3:0] agg_notified_mask,
    input wire [1:0][1:0] agg_outcome,
    input wire [1:0][3:0] agg_status,
    input wire [1:0][2:0] agg_codec_status,
    input wire [3:0][6:0] agg_bytes,
    input wire [1:0] release_valid,
    input wire [1:0][1:0] release_tag,
    input wire [3:0] read_req_valid,
    input wire [3:0][1:0] read_req_job_tag,
    input wire [3:0][7:0] read_req_tag,
    input wire [3:0][5:0] read_req_offset,
    input wire [3:0] read_rsp_ready,
    input wire [3:0] raw_req_ready,
    input wire [3:0] raw_rsp_valid,
    input wire [3:0][7:0] raw_rsp_tag,
    input wire [3:0][3:0] raw_rsp_mask,
    input wire [3:0][63:0] raw_rsp_data,
    output wire cover_sparse_reverse,
    output wire cover_foreign_request,
    output wire cover_held_data_release,
    output wire cover_preflight_cancel_reuse,
    output wire cover_full_count_failure,
    output wire cover_malformed_echo_debt,
    output wire cover_out_of_bounds,
    output wire cover_quarantine,
    output wire cover_single_cta
);
    wire [8:0] cover_three, cover_one;
    dxa_cta_read_gate_formal_book #(.CTAS(3)) u_three (
        .clk,
        .launch_offer(launch_offer[0]), .launch_tag(launch_tag[0]),
        .launch_cta_mask(launch_cta_mask[2:0]), .launch_rank(launch_rank[0]),
        .launch_lmem_base(launch_lmem_base[0]), .launch_expected_bytes(launch_expected_bytes[0]),
        .launch_swizzle(launch_swizzle[0]), .cta_fire(cta_fire[2:0]),
        .cta_tag(cta_tag[2:0]), .cta_outcome(cta_outcome[2:0]),
        .cta_bytes(cta_bytes[2:0]), .agg_fire(agg_fire[0]),
        .agg_tag(agg_tag[0]), .agg_cta_mask(agg_cta_mask[2:0]),
        .agg_notified_mask(agg_notified_mask[2:0]), .agg_outcome(agg_outcome[0]),
        .agg_status(agg_status[0]), .agg_codec_status(agg_codec_status[0]),
        .agg_bytes(agg_bytes[2:0]), .release_valid(release_valid[0]),
        .release_tag(release_tag[0]), .read_req_valid(read_req_valid[2:0]),
        .read_req_job_tag(read_req_job_tag[2:0]), .read_req_tag(read_req_tag[2:0]),
        .read_req_offset(read_req_offset[2:0]), .read_rsp_ready(read_rsp_ready[2:0]),
        .raw_req_ready(raw_req_ready[2:0]), .raw_rsp_valid(raw_rsp_valid[2:0]),
        .raw_rsp_tag(raw_rsp_tag[2:0]), .raw_rsp_mask(raw_rsp_mask[2:0]),
        .raw_rsp_data(raw_rsp_data[2:0]),
        .reached(cover_three)
    );
    dxa_cta_read_gate_formal_book #(.CTAS(1)) u_one (
        .clk,
        .launch_offer(launch_offer[1]), .launch_tag(launch_tag[1]),
        .launch_cta_mask(launch_cta_mask[3]), .launch_rank(launch_rank[1]),
        .launch_lmem_base(launch_lmem_base[1]), .launch_expected_bytes(launch_expected_bytes[1]),
        .launch_swizzle(launch_swizzle[1]), .cta_fire(cta_fire[3]),
        .cta_tag(cta_tag[3]), .cta_outcome(cta_outcome[3]),
        .cta_bytes(cta_bytes[3]), .agg_fire(agg_fire[1]),
        .agg_tag(agg_tag[1]), .agg_cta_mask(agg_cta_mask[3]),
        .agg_notified_mask(agg_notified_mask[3]), .agg_outcome(agg_outcome[1]),
        .agg_status(agg_status[1]), .agg_codec_status(agg_codec_status[1]),
        .agg_bytes(agg_bytes[3]), .release_valid(release_valid[1]),
        .release_tag(release_tag[1]), .read_req_valid(read_req_valid[3]),
        .read_req_job_tag(read_req_job_tag[3]), .read_req_tag(read_req_tag[3]),
        .read_req_offset(read_req_offset[3]), .read_rsp_ready(read_rsp_ready[3]),
        .raw_req_ready(raw_req_ready[3]), .raw_rsp_valid(raw_rsp_valid[3]),
        .raw_rsp_tag(raw_rsp_tag[3]), .raw_rsp_mask(raw_rsp_mask[3]),
        .raw_rsp_data(raw_rsp_data[3]),
        .reached(cover_one)
    );
    assign cover_sparse_reverse = cover_three[0];
    assign cover_foreign_request = cover_three[1];
    assign cover_held_data_release = cover_three[2];
    assign cover_preflight_cancel_reuse = cover_three[3];
    assign cover_full_count_failure = cover_three[4];
    assign cover_malformed_echo_debt = cover_three[5];
    assign cover_out_of_bounds = cover_three[6];
    assign cover_quarantine = cover_three[7];
    assign cover_single_cta = cover_one[8];
endmodule

module dxa_cta_read_gate_formal_book #(parameter integer CTAS = 3) (
    input wire clk,
    input wire launch_offer,
    input wire [1:0] launch_tag,
    input wire [CTAS-1:0] launch_cta_mask,
    input wire [2:0] launch_rank,
    input wire [5:0] launch_lmem_base,
    input wire [6:0] launch_expected_bytes,
    input wire [1:0] launch_swizzle,
    input wire [CTAS-1:0] cta_fire,
    input wire [CTAS-1:0][1:0] cta_tag,
    input wire [CTAS-1:0][1:0] cta_outcome,
    input wire [CTAS-1:0][6:0] cta_bytes,
    input wire agg_fire,
    input wire [1:0] agg_tag,
    input wire [CTAS-1:0] agg_cta_mask,
    input wire [CTAS-1:0] agg_notified_mask,
    input wire [1:0] agg_outcome,
    input wire [3:0] agg_status,
    input wire [2:0] agg_codec_status,
    input wire [CTAS-1:0][6:0] agg_bytes,
    input wire release_valid,
    input wire [1:0] release_tag,
    input wire [CTAS-1:0] read_req_valid,
    input wire [CTAS-1:0][1:0] read_req_job_tag,
    input wire [CTAS-1:0][7:0] read_req_tag,
    input wire [CTAS-1:0][5:0] read_req_offset,
    input wire [CTAS-1:0] read_rsp_ready,
    input wire [CTAS-1:0] raw_req_ready,
    input wire [CTAS-1:0] raw_rsp_valid,
    input wire [CTAS-1:0][7:0] raw_rsp_tag,
    input wire [CTAS-1:0][3:0] raw_rsp_mask,
    input wire [CTAS-1:0][63:0] raw_rsp_data,
    output reg [8:0] reached
);
    localparam [1:0] OK = 2'd0, PREFLIGHT = 2'd1, TRANSFER = 2'd2, PROTOCOL = 2'd3;
    localparam [2:0] GOOD_DATA = 3'd0, NO_CONTEXT = 3'd1, BAD_SPAN = 3'd2,
                     CANCELLED = 3'd3, BAD_PROTOCOL = 3'd4, SPENT = 3'd5;
    localparam integer HIGH = CTAS == 3 ? 2 : 0;
    reg [1:0] reset_age = 0;
    wire reset = reset_age < 2;
    always @(posedge clk) if (reset) reset_age <= reset_age + 2'd1;

    wire launch_ready, release_ready, protocol_fault;
    wire launch_fire = launch_offer && launch_ready;
    wire [CTAS-1:0] read_req_ready, read_rsp_valid;
    wire [CTAS-1:0][1:0] read_rsp_job_tag;
    wire [CTAS-1:0][7:0] read_rsp_tag;
    wire [CTAS-1:0][2:0] read_rsp_status;
    wire [CTAS-1:0][63:0] read_rsp_data;

    VX_lsu_mem_if #(.NUM_LANES(4), .DATA_SIZE(8), .TAG_WIDTH(8), .ADDR_WIDTH(3)) lsu[CTAS] ();
    VX_dxa_v2_cta_lmem_read_gate #(
        .NUM_CTA(CTAS), .TAG_WIDTH(2), .LMEM_ADDR_WIDTH(6), .ENDPOINT_ROWS(2), .LSU_TAG_WIDTH(8)
    ) dut (
        .clk, .reset, .launch_ready, .launch_fire, .launch_tag, .launch_cta_mask,
        .launch_rank, .launch_lmem_base, .launch_expected_bytes, .launch_swizzle,
        .cta_fire, .cta_tag, .cta_outcome, .cta_bytes,
        .agg_fire, .agg_tag, .agg_cta_mask, .agg_notified_mask,
        .agg_outcome, .agg_status, .agg_codec_status, .agg_bytes,
        .release_valid, .release_ready, .release_tag,
        .read_req_valid, .read_req_ready, .read_req_job_tag, .read_req_tag, .read_req_offset,
        .read_rsp_valid, .read_rsp_ready, .read_rsp_job_tag, .read_rsp_tag, .read_rsp_status, .read_rsp_data,
        .protocol_fault, .lsu_m(lsu)
    );

    // Independent booking records are derived from interface events only.
    // No DUT state, classified signal, or implementation address is read.
    // The reference bounds the *relative* request before testing alignment
    // in the widened absolute address, and compares to an actual LSU word.
    localparam [1:0] NO_TERMINAL = 2'd0, KEEP_OPEN = 2'd1, CLEANUP = 2'd2, LOCKED = 2'd3;
    reg lease_live, fault_expected;
    reg [1:0] kept_job, terminal_kind;
    reg [CTAS-1:0] kept_mask;
    reg [5:0] kept_base;
    reg [6:0] kept_quota;
    reg spatial_lease;
    reg [CTAS-1:0] reserved, offered, debt, local_pending, used, poison;
    reg [CTAS-1:0] event_recorded, credit, typed_transfer, typed_protocol, broken_event;
    reg [CTAS-1:0][1:0] stored_job;
    reg [CTAS-1:0][7:0] stored_token, stored_absolute;
    reg [CTAS-1:0][2:0] local_status;
    reg [CTAS-1:0] prior_public_hold;
    wire [CTAS-1:0] waiting = reserved & ~(offered | debt | local_pending);
    wire [CTAS-1:0] event_broken_now, event_matches, event_any_fault;
    wire [CTAS-1:0] event_credit_now, event_transfer_now, event_protocol_now;
    wire [CTAS-1:0] count_exact, count_bounded;
    wire [CTAS-1:0] request_fire, response_fire, lsu_request_fire, lsu_response_fire;
    wire [CTAS-1:0] raw_offered, raw_match, raw_unexpected;
    wire permit = lease_live && (terminal_kind == NO_TERMINAL || terminal_kind == KEEP_OPEN);
    wire owner_end = lease_live && terminal_kind == NO_TERMINAL && agg_fire && agg_tag == kept_job;
    wire end_header = agg_cta_mask == kept_mask && agg_notified_mask == event_recorded && !(|cta_fire);
    wire end_success = end_header && agg_outcome == OK && (|kept_mask) && credit == kept_mask
                    && (&count_exact) && agg_status == 0 && agg_codec_status == 0;
    wire end_no_arm = end_header && agg_outcome == PREFLIGHT && agg_notified_mask == 0
                   && agg_status == 1 && agg_codec_status == 0 && agg_bytes == 0;
    wire end_transfer = end_header && agg_outcome == TRANSFER && (|kept_mask) && typed_transfer == kept_mask
                     && (&count_bounded) && agg_status >= 2 && agg_status <= 6;
    wire end_protocol = end_header && agg_outcome == PROTOCOL
                     && (agg_notified_mask == 0 || agg_notified_mask == kept_mask)
                     && typed_protocol == agg_notified_mask && agg_bytes == 0;
    wire end_failed = end_no_arm || end_transfer || end_protocol;
    wire enter_cleanup = owner_end && end_failed;
    wire enter_lock = owner_end && !end_success && !end_failed;
    wire owned_release = permit && release_tag == kept_job;
    wire release_fire = release_valid && release_ready;
    wire take_release = release_fire && owned_release;

    reg last_release_stalled;
    reg [1:0] last_release_tag;

    always @(posedge clk) begin
        if (reset) begin
            lease_live <= 0;
            fault_expected <= 0;
            kept_job <= 0;
            kept_mask <= 0;
            kept_base <= 0;
            kept_quota <= 0;
            spatial_lease <= 0;
            terminal_kind <= NO_TERMINAL;
            last_release_stalled <= 0;
            last_release_tag <= 0;
        end else begin
            // Ordinary producer hold only. Neither the receiving readiness
            // nor any DUT output is assumed; accepted records are pulses.
            if (last_release_stalled)
                assume (release_valid && release_tag == last_release_tag);
            last_release_stalled <= release_valid && !release_ready;
            last_release_tag <= release_tag;

            assert (launch_ready == (!lease_live && reserved == 0));
            assert (release_ready == (!owned_release || (terminal_kind == KEEP_OPEN && reserved == 0)));
            assert (protocol_fault == fault_expected);
            if (launch_fire || take_release) begin
                assert (reserved == 0 && offered == 0 && debt == 0);
                assert (request_fire == 0 && lsu_request_fire == 0 && response_fire == 0);
            end
            if (take_release)
                assert (lease_live && terminal_kind == KEEP_OPEN && release_tag == kept_job);
            if (terminal_kind == LOCKED && lease_live) begin
                assert (!launch_ready && !take_release && read_req_ready == 0);
            end
            if (owner_end && end_no_arm) begin
                assert (offered == 0 && debt == 0);
                assert (raw_offered == 0 && lsu_request_fire == 0);
            end

            if ((release_fire && !owned_release) || (agg_fire && !owner_end) || enter_lock
                    || (|event_any_fault) || (|raw_unexpected))
                fault_expected <= 1;
            if (launch_fire) begin
                lease_live <= 1;
                kept_job <= launch_tag;
                kept_mask <= launch_cta_mask;
                kept_base <= launch_lmem_base;
                kept_quota <= launch_expected_bytes;
                spatial_lease <= launch_rank == 1 && launch_swizzle == 0
                              && launch_expected_bytes != 0
                              && 9'(launch_lmem_base) + 9'(launch_expected_bytes) <= 9'd64;
                terminal_kind <= NO_TERMINAL;
            end else if (owner_end) begin
                terminal_kind <= end_success ? KEEP_OPEN : end_failed ? CLEANUP : LOCKED;
            end else if (take_release || (lease_live && terminal_kind == CLEANUP && reserved == 0)) begin
                lease_live <= 0;
                terminal_kind <= NO_TERMINAL;
            end
        end
    end

    for (genvar c = 0; c < CTAS; ++c) begin : g_port
        // Four true lanes; unrelated lane bytes deliberately differ from lane zero.
        assign lsu[c].req_ready = raw_req_ready[c];
        assign lsu[c].rsp_valid = raw_rsp_valid[c];
        assign lsu[c].rsp_data.tag = raw_rsp_tag[c];
        assign lsu[c].rsp_data.mask = raw_rsp_mask[c];
        assign lsu[c].rsp_data.data = {64'hb6c52562a4ba74ee, 64'h1234d4beacd67031,
                                      ~raw_rsp_data[c], raw_rsp_data[c]};
        assign raw_offered[c] = lsu[c].req_valid;
        assign request_fire[c] = read_req_valid[c] && read_req_ready[c];
        assign response_fire[c] = read_rsp_valid[c] && read_rsp_ready[c];
        assign lsu_request_fire[c] = lsu[c].req_valid && lsu[c].req_ready;
        assign lsu_response_fire[c] = lsu[c].rsp_valid && lsu[c].rsp_ready;
        assign raw_match[c] = debt[c] && raw_rsp_tag[c] == stored_token[c] && raw_rsp_mask[c] == 4'b0001;
        assign raw_unexpected[c] = lsu_response_fire[c] && !raw_match[c];

        wire unseen = !event_recorded[c];
        assign event_matches[c] = permit && terminal_kind == NO_TERMINAL && kept_mask[c]
                               && cta_fire[c] && cta_tag[c] == kept_job;
        assign event_credit_now[c] = cta_outcome[c] == OK && kept_quota != 0 && cta_bytes[c] == kept_quota;
        assign event_transfer_now[c] = cta_outcome[c] == TRANSFER && cta_bytes[c] <= kept_quota;
        assign event_protocol_now[c] = cta_outcome[c] == PROTOCOL && cta_bytes[c] == 0;
        assign event_broken_now[c] = event_matches[c] && (!unseen
                                   || !(event_credit_now[c] || event_transfer_now[c] || event_protocol_now[c]));
        assign event_any_fault[c] = cta_fire[c] && (!event_matches[c] || event_broken_now[c]);
        assign count_exact[c] = kept_mask[c] ? agg_bytes[c] == kept_quota : agg_bytes[c] == 0;
        assign count_bounded[c] = kept_mask[c] ? agg_bytes[c] <= kept_quota : agg_bytes[c] == 0;

        wire [7:0] full_address = {2'b0, kept_base} + {2'b0, read_req_offset[c]};
        wire relative_interval = {2'b0, read_req_offset[c]} + 8'd8 <= {1'b0, kept_quota};
        wire permitted_context = permit && kept_mask[c] && read_req_job_tag[c] == kept_job;
        wire permitted_word = spatial_lease && relative_interval && full_address[2:0] == 0;
        wire [2:0] admission_status = !permitted_context ? NO_CONTEXT : !permitted_word ? BAD_SPAN
                                    : used[c] ? SPENT : GOOD_DATA;
        wire block_bad = enter_lock || terminal_kind == LOCKED || broken_event[c] || event_broken_now[c];
        wire block_cancel = enter_cleanup || terminal_kind == CLEANUP || typed_transfer[c] || typed_protocol[c];

        reg prior_input_hold, prior_raw_hold, prior_offer_hold;
        reg [15:0] prior_input;
        reg [75:0] prior_raw;
        reg [10:0] prior_offer;
        reg [76:0] prior_output;
        reg [5:0] booked_total, retired_total, issued_total, matched_total;

        always @(posedge clk) begin
            if (reset) begin
                reserved[c] <= 0;
                offered[c] <= 0;
                debt[c] <= 0;
                local_pending[c] <= 0;
                used[c] <= 0;
                poison[c] <= 0;
                event_recorded[c] <= 0;
                credit[c] <= 0;
                typed_transfer[c] <= 0;
                typed_protocol[c] <= 0;
                broken_event[c] <= 0;
                stored_job[c] <= 0;
                stored_token[c] <= 0;
                stored_absolute[c] <= 0;
                local_status[c] <= 0;
                prior_input_hold <= 0;
                prior_raw_hold <= 0;
                prior_offer_hold <= 0;
                prior_public_hold[c] <= 0;
                prior_input <= 0;
                prior_raw <= 0;
                prior_offer <= 0;
                prior_output <= 0;
                booked_total <= 0;
                retired_total <= 0;
                issued_total <= 0;
                matched_total <= 0;
            end else begin
                // Only external producer valid/payload retention. Raw malformed
                // or premature packets remain symbolic, even during real debt.
                if (prior_input_hold)
                    assume (read_req_valid[c]
                        && {read_req_job_tag[c], read_req_tag[c], read_req_offset[c]} == prior_input);
                if (prior_raw_hold)
                    assume (raw_rsp_valid[c]
                        && {raw_rsp_tag[c], raw_rsp_mask[c], raw_rsp_data[c]} == prior_raw);
                prior_input_hold <= read_req_valid[c] && !read_req_ready[c];
                prior_raw_hold <= raw_rsp_valid[c] && !lsu[c].rsp_ready;
                prior_input <= {read_req_job_tag[c], read_req_tag[c], read_req_offset[c]};
                prior_raw <= {raw_rsp_tag[c], raw_rsp_mask[c], raw_rsp_data[c]};

                assert (read_req_ready[c] == (!reserved[c] && !launch_fire
                        && !(release_valid && owned_release) && !enter_lock && !enter_cleanup
                        && terminal_kind != CLEANUP && terminal_kind != LOCKED));
                assert (lsu[c].req_valid == offered[c]);
                assert (lsu[c].rsp_ready == (!raw_match[c] || read_rsp_ready[c]));
                assert (read_rsp_valid[c] == (local_pending[c] || (raw_match[c] && raw_rsp_valid[c])));
                assert ((booked_total - retired_total) == 6'(reserved[c]));
                assert ((issued_total - matched_total) == 6'(debt[c]));
                assert (!(offered[c] && debt[c]) && !(local_pending[c] && (offered[c] || debt[c])));

                if (prior_offer_hold)
                    assert (lsu[c].req_valid && {lsu[c].req_data.tag, lsu[c].req_data.addr[0]} == prior_offer);
                prior_offer_hold <= lsu[c].req_valid && !raw_req_ready[c];
                prior_offer <= {lsu[c].req_data.tag, lsu[c].req_data.addr[0]};

                if (prior_public_hold[c])
                    assert (read_rsp_valid[c] && {read_rsp_job_tag[c], read_rsp_tag[c],
                            read_rsp_status[c], read_rsp_data[c]} == prior_output);
                prior_public_hold[c] <= read_rsp_valid[c] && !read_rsp_ready[c];
                prior_output <= {read_rsp_job_tag[c], read_rsp_tag[c], read_rsp_status[c], read_rsp_data[c]};

                if (lsu[c].req_valid) begin
                    assert (reserved[c] && !debt[c] && !local_pending[c] && !used[c]);
                    assert (lease_live && kept_mask[c] && spatial_lease && stored_job[c] == kept_job);
                    assert (stored_absolute[c] <= 8'd56);
                    assert ({2'b0, lsu[c].req_data.addr[0], 3'b000} == stored_absolute[c]);
                    assert (lsu[c].req_data.tag == stored_token[c] && lsu[c].req_data.mask == 4'b0001);
                    assert (!lsu[c].req_data.rw && lsu[c].req_data.addr[3:1] == 0
                         && lsu[c].req_data.data == 0 && lsu[c].req_data.user == 0
                         && lsu[c].req_data.byteen == 32'h000000ff);
                end
                if (read_rsp_valid[c]) begin
                    assert (reserved[c] && {read_rsp_job_tag[c], read_rsp_tag[c]} == {stored_job[c], stored_token[c]});
                    if (local_pending[c]) begin
                        assert (read_rsp_status[c] == local_status[c] && read_rsp_data[c] == 0);
                    end else if (poison[c]) begin
                        assert (debt[c] && raw_match[c] && read_rsp_status[c] == BAD_PROTOCOL && read_rsp_data[c] == 0);
                    end else begin
                        assert (debt[c] && raw_match[c] && read_rsp_status[c] == GOOD_DATA
                             && read_rsp_data[c] == raw_rsp_data[c]);
                    end
                end
                if (raw_unexpected[c] && debt[c])
                    assert (!read_rsp_valid[c] && !response_fire[c]);

                if (launch_fire) begin
                    event_recorded[c] <= 0;
                    credit[c] <= 0;
                    typed_transfer[c] <= 0;
                    typed_protocol[c] <= 0;
                    broken_event[c] <= 0;
                    used[c] <= 0;
                end else if (event_matches[c]) begin
                    event_recorded[c] <= 1;
                    credit[c] <= !event_broken_now[c] && event_credit_now[c];
                    typed_transfer[c] <= !event_broken_now[c] && event_transfer_now[c];
                    typed_protocol[c] <= !event_broken_now[c] && event_protocol_now[c];
                    broken_event[c] <= event_broken_now[c];
                end

                if (request_fire[c]) begin
                    assert (!reserved[c]);
                    booked_total <= booked_total + 6'd1;
                    reserved[c] <= 1;
                    local_pending[c] <= admission_status != GOOD_DATA;
                    local_status[c] <= admission_status;
                    stored_job[c] <= read_req_job_tag[c];
                    stored_token[c] <= read_req_tag[c];
                    stored_absolute[c] <= full_address;
                    poison[c] <= 0;
                end else if (response_fire[c]) begin
                    retired_total <= retired_total + 6'd1;
                    reserved[c] <= 0;
                    local_pending[c] <= 0;
                    if (debt[c]) begin
                        assert (raw_match[c] && lsu_response_fire[c]);
                        debt[c] <= 0;
                        matched_total <= matched_total + 6'd1;
                    end
                end else begin
                    if (waiting[c]) begin
                        if (block_bad || block_cancel) begin
                            local_pending[c] <= 1;
                            local_status[c] <= block_bad ? BAD_PROTOCOL : CANCELLED;
                        end else if (credit[c]) begin
                            // Old accepted per-CTA receipt allocates the sole offer.
                            // It cannot authorize anyone else on the same lease.
                            offered[c] <= 1;
                        end
                    end
                    if (lsu_request_fire[c]) begin
                        offered[c] <= 0;
                        debt[c] <= 1;
                        used[c] <= 1;
                        poison[c] <= raw_unexpected[c];
                        issued_total <= issued_total + 6'd1;
                    end else if (debt[c] && raw_unexpected[c]) begin
                        poison[c] <= 1;
                    end
                end
            end
        end
    end

    // All witnesses require actual interface transfers. Checking a goal at
    // step 32 is meaningful because the goal stays set only after its full
    // history has occurred. None of these flags is used in an assumption.
    wire zero_good = response_fire[0] && read_rsp_status[0] == GOOD_DATA
                  && raw_match[0] && lsu_response_fire[0];
    wire high_good = response_fire[HIGH] && read_rsp_status[HIGH] == GOOD_DATA
                  && raw_match[HIGH] && lsu_response_fire[HIGH];
    wire zero_local = response_fire[0] && local_pending[0] && !lsu_request_fire[0];
    reg high_read_before_zero_event, wrong_offer_retired;
    reg held_with_release_twice, held_word_retired;
    reg preflight_had_waiter, await_reuse, on_reused_lease;
    reg [1:0] cancelled_lease_tag;
    reg full_cta_receipt, full_cancel_retired, full_agg_received;
    reg saw_wrong_mask, saw_wrong_token;
    reg quarantine_pending, quarantine_result;
    reg top_word_retired;

    always @(posedge clk) begin
        if (reset) begin
            reached <= 0;
            high_read_before_zero_event <= 0;
            wrong_offer_retired <= 0;
            held_with_release_twice <= 0;
            held_word_retired <= 0;
            preflight_had_waiter <= 0;
            await_reuse <= 0;
            on_reused_lease <= 0;
            cancelled_lease_tag <= 0;
            full_cta_receipt <= 0;
            full_cancel_retired <= 0;
            full_agg_received <= 0;
            saw_wrong_mask <= 0;
            saw_wrong_token <= 0;
            quarantine_pending <= 0;
            quarantine_result <= 0;
            top_word_retired <= 0;
        end else begin
            if (launch_fire) begin
                high_read_before_zero_event <= 0;
                wrong_offer_retired <= 0;
                held_with_release_twice <= 0;
                held_word_retired <= 0;
                preflight_had_waiter <= 0;
                await_reuse <= 0;
                on_reused_lease <= await_reuse && launch_tag == cancelled_lease_tag;
                full_cta_receipt <= 0;
                full_cancel_retired <= 0;
                full_agg_received <= 0;
                quarantine_pending <= 0;
                quarantine_result <= 0;
                top_word_retired <= 0;
            end

            // A real CTA 2 word (with the same LSU token) can complete
            // while CTA 0 still waits for its own accepted credit.
            if (CTAS == 3 && kept_mask == CTAS'(5) && high_good && waiting[0]
                && !event_recorded[0] && !cta_fire[0] && stored_token[0] == stored_token[HIGH])
                high_read_before_zero_event <= 1;
            if (zero_good && high_read_before_zero_event)
                reached[0] <= 1;

            // Foreign job-tagged read, then a real authorized read on
            // the same selected port of the same live booking.
            if (zero_local && read_rsp_status[0] == NO_CONTEXT && permit && kept_mask[0]
                && read_rsp_job_tag[0] != kept_job && !used[0])
                wrong_offer_retired <= 1;
            if (zero_good && wrong_offer_retired)
                reached[1] <= 1;

            // Two sampled stalls of a real echoed word with a matching
            // release already offered. Consume the word before release.
            if (prior_public_hold[0] && last_release_stalled
                && read_rsp_valid[0] && !read_rsp_ready[0] && read_rsp_status[0] == GOOD_DATA
                && raw_match[0] && read_rsp_data[0] != 0 && release_valid && owned_release
                && terminal_kind == KEEP_OPEN && !release_ready)
                held_with_release_twice <= 1;
            if (zero_good && held_with_release_twice && owned_release && release_valid && !release_ready)
                held_word_retired <= 1;
            if (take_release && held_word_retired)
                reached[2] <= 1;

            // True accepted no-arm preflight, exact typed cancellation,
            // then an actual new same-tag booking and read (not replay).
            if (owner_end && end_no_arm && waiting[0] && !event_recorded[0])
                preflight_had_waiter <= 1;
            if (zero_local && read_rsp_status[0] == CANCELLED && preflight_had_waiter && !used[0]) begin
                await_reuse <= 1;
                cancelled_lease_tag <= kept_job;
            end
            if (zero_good && on_reused_lease)
                reached[3] <= 1;

            // Full committed counts are not successful authorization.
            // Witness a real transfer failure receipt and aggregate with
            // raw decoder status 5/2 and no physical access for the read.
            if (waiting[0] && event_matches[0] && !event_broken_now[0]
                && event_transfer_now[0] && cta_bytes[0] == kept_quota && kept_quota >= 8)
                full_cta_receipt <= 1;
            if (zero_local && read_rsp_status[0] == CANCELLED && full_cta_receipt && !used[0])
                full_cancel_retired <= 1;
            if (owner_end && end_transfer && (&count_exact) && agg_status == 5 && agg_codec_status == 2)
                full_agg_received <= 1;
            if (full_cancel_retired && full_agg_received)
                reached[4] <= 1;

            // Both a same-token wrong mask and a wrong-token exact mask
            // may be drained while a real read is owed; neither is a
            // completion. The actual matching terminal settles zero data.
            if (lsu_request_fire[0]) begin
                saw_wrong_mask <= 0;
                saw_wrong_token <= 0;
            end
            if (debt[0] && raw_unexpected[0]) begin
                if (raw_rsp_tag[0] == stored_token[0] && raw_rsp_mask[0] != 4'b0001)
                    saw_wrong_mask <= 1;
                if (raw_rsp_tag[0] != stored_token[0] && raw_rsp_mask[0] == 4'b0001)
                    saw_wrong_token <= 1;
            end
            if (response_fire[0] && raw_match[0] && lsu_response_fire[0] && saw_wrong_mask && saw_wrong_token
                && read_rsp_status[0] == BAD_PROTOCOL && read_rsp_data[0] == 0)
                reached[5] <= 1;

            // Valid lease base 48 plus invalid relative offset 32 must
            // reject the widened absolute 80, not alias a physical word.
            if (zero_local && read_rsp_status[0] == BAD_SPAN && permit && spatial_lease && kept_mask[0]
                && kept_base == 6'd48 && kept_quota == 7'd16 && stored_absolute[0] == 8'd80 && !used[0])
                reached[6] <= 1;

            // An owned but contradictory aggregate squashes unoffered
            // work and keeps the mapping unavailable even after it drains.
            if (enter_lock && waiting[0] && !event_recorded[0] && agg_outcome == OK)
                quarantine_pending <= 1;
            if (zero_local && read_rsp_status[0] == BAD_PROTOCOL && quarantine_pending && !used[0])
                quarantine_result <= 1;
            if (quarantine_result && reserved == 0 && launch_offer && !launch_ready && protocol_fault)
                reached[7] <= 1;

            // One-CTA independent instance, last word of actual geometry.
            if (CTAS == 1 && zero_good && stored_absolute[0] == 8'd56 && read_rsp_data[0] != 0)
                top_word_retired <= 1;
            if (take_release && top_word_retired)
                reached[8] <= 1;
        end
    end
endmodule
