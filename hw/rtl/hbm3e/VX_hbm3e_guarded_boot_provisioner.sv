// SPDX-License-Identifier: Apache-2.0

// Cold-only host provisioning through one real whole-beat HBM guard
// client. A complete write/read proof and taken host receipt are needed
// for the one-shot mount. This is not a PHY trainer or a runtime writer.
module VX_hbm3e_guarded_boot_provisioner #(
    parameter integer GUARD_TAG_WIDTH = 8,
    parameter logic [2:0][31:0] WINDOW_BASE = '0,
    parameter logic [2:0][31:0] WINDOW_END = '0,
    localparam integer COUNT_WIDTH = GUARD_TAG_WIDTH
) (
    input wire clk,
    input wire reset,

    // Link readiness is not proof that stored data has been prepared.
    // A real transport fault, or readiness loss after start, is fatal.
    input wire transport_ready,
    input wire transport_fault,

    input wire boot_start_valid,
    output wire boot_start_ready,
    input wire [31:0] boot_start_id,

    input wire boot_data_valid,
    output wire boot_data_ready,
    input wire [31:0] boot_data_id,
    input wire [31:0] boot_data_addr,
    input wire [511:0] boot_data,
    output wire [31:0] boot_next_addr,

    output wire boot_rsp_valid,
    input wire boot_rsp_ready,
    output wire [31:0] boot_rsp_id,
    output wire [3:0] boot_rsp_status,
    output wire [COUNT_WIDTH-1:0] boot_rsp_committed_beats,
    output wire [COUNT_WIDTH-1:0] boot_rsp_verified_beats,
    output wire boot_rsp_fault_addr_valid,
    output wire [31:0] boot_rsp_fault_addr,

    output wire boot_mount_fire,
    output wire boot_mounted,
    output wire boot_quarantined,
    output logic boot_protocol_fault,
    output wire boot_guard_active,

    output wire guard_req_valid,
    input wire guard_req_ready,
    output wire [1:0] guard_req_op,
    output wire [24:0] guard_req_beat,
    output wire [GUARD_TAG_WIDTH-1:0] guard_req_tag,
    output wire [511:0] guard_req_data,
    output wire [63:0] guard_req_strobe,
    input wire guard_rsp_valid,
    output wire guard_rsp_ready,
    input wire [1:0] guard_rsp_op,
    input wire [GUARD_TAG_WIDTH-1:0] guard_rsp_tag,
    input wire [511:0] guard_rsp_data,
    input wire guard_rsp_corrected,
    input wire guard_rsp_error
);
    localparam logic [1:0] READ = 2'd0, WRITE = 2'd1;
    localparam logic [3:0] OK = 4'd0, BAD_STREAM = 4'd1,
                          WRITE_MEDIA = 4'd2, READ_MEDIA = 4'd3,
                          READ_CORRECTED = 4'd4, READ_MISMATCH = 4'd5,
                          PROTOCOL = 4'd6, TRANSPORT = 4'd7;
    localparam logic [31:0] HBM_END = 32'h8000_0000;

    function automatic logic window_ok(input logic [31:0] first_byte, end_byte);
        return first_byte[5:0] == 0 && end_byte[5:0] == 0
            && first_byte < end_byte && end_byte <= HBM_END;
    endfunction

    function automatic logic windows_disjoint(input logic [31:0] a, ae, b, be);
        return ae <= b || be <= a;
    endfunction

    function automatic logic [32:0] window_beats(input logic [31:0] first_byte, end_byte);
        return ({1'b0, end_byte} - {1'b0, first_byte}) >> 6;
    endfunction

    localparam logic [32:0] TOTAL_BEATS =
        window_beats(WINDOW_BASE[0], WINDOW_END[0])
        + window_beats(WINDOW_BASE[1], WINDOW_END[1])
        + window_beats(WINDOW_BASE[2], WINDOW_END[2]);
    localparam logic [32:0] MAX_BEATS = 33'd1 << (GUARD_TAG_WIDTH - 1);
    localparam logic SHAPE_OK = GUARD_TAG_WIDTH >= 3 && GUARD_TAG_WIDTH <= 8
        && window_ok(WINDOW_BASE[0], WINDOW_END[0])
        && window_ok(WINDOW_BASE[1], WINDOW_END[1])
        && window_ok(WINDOW_BASE[2], WINDOW_END[2])
        && windows_disjoint(WINDOW_BASE[0], WINDOW_END[0], WINDOW_BASE[1], WINDOW_END[1])
        && windows_disjoint(WINDOW_BASE[0], WINDOW_END[0], WINDOW_BASE[2], WINDOW_END[2])
        && windows_disjoint(WINDOW_BASE[1], WINDOW_END[1], WINDOW_BASE[2], WINDOW_END[2])
        && TOTAL_BEATS <= MAX_BEATS;
    if (!SHAPE_OK) begin : g_bad_configuration
        initial $fatal(1, "guarded HBM boot: invalid windows or too many uniquely tagged beats");
    end

    typedef enum logic [3:0] {
        COLD, RECEIVE_BEAT, WRITE_OFFER, WRITE_WAIT, READ_OFFER, READ_WAIT,
        REPORT, MOUNTED, PARKED
    } phase_t;
    phase_t phase_q;

    logic started_q, fatal_q;
    logic [31:0] boot_id_q, next_addr_q, fault_addr_q;
    logic [1:0] region_q;
    logic [511:0] expected_data_q;
    logic [COUNT_WIDTH-1:0] committed_q, verified_q;
    logic [GUARD_TAG_WIDTH-1:0] owed_tag_q;
    logic [3:0] status_q;
    logic fault_addr_valid_q;

    wire write_offer = phase_q == WRITE_OFFER;
    wire read_offer = phase_q == READ_OFFER;
    wire write_wait = phase_q == WRITE_WAIT;
    wire read_wait = phase_q == READ_WAIT;
    wire offered = write_offer || read_offer;
    wire owed = write_wait || read_wait;
    assign boot_guard_active = !reset && (offered || owed);

    // Each physical beat uses a different tag for its WRITE and READ.
    // The bounded session cannot wrap: its largest offered tag fits.
    wire [GUARD_TAG_WIDTH-1:0] next_write_tag = verified_q << 1;
    assign guard_req_valid = !reset && offered;
    assign guard_req_op = write_offer ? WRITE : READ;
    assign guard_req_beat = guard_req_valid ? next_addr_q[30:6] : '0;
    assign guard_req_tag = guard_req_valid ? (next_write_tag | GUARD_TAG_WIDTH'(read_offer)) : '0;
    assign guard_req_data = write_offer && guard_req_valid ? expected_data_q : '0;
    assign guard_req_strobe = write_offer && guard_req_valid ? '1 : '0;
    wire guard_req_fire = guard_req_valid && guard_req_ready;

    // A genuine lower terminal is registered after admission; even a
    // same-edge lookalike before WAIT cannot spend the accepted debt.
    assign guard_rsp_ready = !reset;
    wire guard_rsp_fire = guard_rsp_valid && guard_rsp_ready;
    wire exact_terminal = guard_rsp_fire && owed && guard_rsp_tag == owed_tag_q
                       && guard_rsp_op == (write_wait ? WRITE : READ);
    wire foreign_echo = guard_rsp_fire && !exact_terminal;
    wire malformed_terminal = exact_terminal
        && (((write_wait || guard_rsp_error) && guard_rsp_data != 0)
            || ((write_wait || guard_rsp_error) && guard_rsp_corrected));
    wire unknown_phase = !(phase_q == COLD || phase_q == RECEIVE_BEAT || offered || owed
                         || phase_q == REPORT || phase_q == MOUNTED || phase_q == PARKED);
    wire protocol_now = foreign_echo || malformed_terminal || unknown_phase;
    wire transport_now = !reset && (transport_fault || (started_q && !transport_ready));

    // Use independent admission conditions, not a failure term that
    // contains the host acceptance itself. A wrong data offer gets an
    // owned failure receipt and never becomes a native memory request.
    wire host_open = !reset && SHAPE_OK && transport_ready && !fatal_q
                  && !transport_now && !guard_rsp_valid;
    assign boot_start_ready = host_open && phase_q == COLD && boot_start_id != 0;
    wire boot_start_fire = boot_start_valid && boot_start_ready;
    assign boot_data_ready = host_open && phase_q == RECEIVE_BEAT;
    assign boot_next_addr = boot_data_ready ? next_addr_q : '0;
    wire boot_data_fire = boot_data_valid && boot_data_ready;
    wire bad_stream = boot_data_fire && (boot_data_id != boot_id_q || boot_data_addr != next_addr_q);

    wire media_now = exact_terminal && guard_rsp_error;
    wire correction_now = exact_terminal && read_wait && !guard_rsp_error && guard_rsp_corrected;
    wire mismatch_now = exact_terminal && read_wait && !guard_rsp_error && !guard_rsp_corrected
                     && guard_rsp_data != expected_data_q;
    wire fatal_now = protocol_now || transport_now || bad_stream || media_now || correction_now || mismatch_now;
    wire unsafe = fatal_q || fatal_now;
    assign boot_quarantined = !reset && unsafe;

    // Counts, identity and status are frozen throughout REPORT, even if
    // the transport later loses qualification while the host holds READY low.
    assign boot_rsp_valid = !reset && phase_q == REPORT;
    assign boot_rsp_id = boot_rsp_valid ? boot_id_q : '0;
    assign boot_rsp_status = boot_rsp_valid ? status_q : '0;
    assign boot_rsp_committed_beats = boot_rsp_valid ? committed_q : '0;
    assign boot_rsp_verified_beats = boot_rsp_valid ? verified_q : '0;
    assign boot_rsp_fault_addr_valid = boot_rsp_valid && fault_addr_valid_q;
    assign boot_rsp_fault_addr = boot_rsp_fault_addr_valid ? fault_addr_q : '0;
    wire boot_rsp_fire = boot_rsp_valid && boot_rsp_ready;
    assign boot_mount_fire = boot_rsp_fire && status_q == OK && !unsafe && transport_ready
                          && committed_q == COUNT_WIDTH'(TOTAL_BEATS)
                          && verified_q == COUNT_WIDTH'(TOTAL_BEATS);
    assign boot_mounted = !reset && phase_q == MOUNTED && !unsafe && transport_ready;

    wire [32:0] next_beat_addr = {1'b0, next_addr_q} + 33'd64;
    wire region_end = next_beat_addr == {1'b0, WINDOW_END[region_q]};
    wire [1:0] next_region = region_q + 2'd1;

    always_ff @(posedge clk) begin
        if (reset) begin
            phase_q <= COLD;
            started_q <= 1'b0;
            fatal_q <= 1'b0;
            boot_protocol_fault <= 1'b0;
            boot_id_q <= '0;
            next_addr_q <= '0;
            fault_addr_q <= '0;
            region_q <= '0;
            expected_data_q <= '0;
            committed_q <= '0;
            verified_q <= '0;
            owed_tag_q <= '0;
            status_q <= OK;
            fault_addr_valid_q <= 1'b0;
        end else begin
            if (protocol_now)
                boot_protocol_fault <= 1'b1;
            if (fatal_now && !fatal_q) begin
                fatal_q <= 1'b1;
                // No receipt for a fault before accepting a session.
                // An already offered receipt is never rewritten.
                if (phase_q == RECEIVE_BEAT || offered || owed) begin
                    status_q <= protocol_now ? PROTOCOL
                              : transport_now ? TRANSPORT
                              : bad_stream ? BAD_STREAM
                              : media_now ? (write_wait ? WRITE_MEDIA : READ_MEDIA)
                              : correction_now ? READ_CORRECTED : READ_MISMATCH;
                    fault_addr_valid_q <= offered || owed || bad_stream;
                    fault_addr_q <= bad_stream ? boot_data_addr : next_addr_q;
                end
            end

            case (phase_q)
                COLD: begin
                    if (unsafe)
                        phase_q <= PARKED;
                    else if (boot_start_fire) begin
                        started_q <= 1'b1;
                        boot_id_q <= boot_start_id;
                        next_addr_q <= WINDOW_BASE[0];
                        phase_q <= RECEIVE_BEAT;
                    end
                end
                RECEIVE_BEAT: begin
                    if (unsafe)
                        phase_q <= REPORT;
                    else if (boot_data_fire) begin
                        expected_data_q <= boot_data;
                        phase_q <= WRITE_OFFER;
                    end
                end
                WRITE_OFFER, READ_OFFER: begin
                    // A fault only closes future admission. Keep the
                    // existing true offer and then drain its own terminal.
                    if (guard_req_fire) begin
                        owed_tag_q <= guard_req_tag;
                        phase_q <= write_offer ? WRITE_WAIT : READ_WAIT;
                    end
                end
                WRITE_WAIT: begin
                    if (exact_terminal) begin
                        if (unsafe)
                            phase_q <= REPORT;
                        else begin
                            committed_q <= committed_q + COUNT_WIDTH'(1);
                            phase_q <= READ_OFFER;
                        end
                    end
                end
                READ_WAIT: begin
                    if (exact_terminal) begin
                        if (unsafe)
                            phase_q <= REPORT;
                        else begin
                            verified_q <= verified_q + COUNT_WIDTH'(1);
                            if (region_end && region_q == 2'd2)
                                phase_q <= REPORT;
                            else begin
                                if (region_end) begin
                                    region_q <= next_region;
                                    next_addr_q <= WINDOW_BASE[next_region];
                                end else begin
                                    next_addr_q <= next_beat_addr[31:0];
                                end
                                phase_q <= RECEIVE_BEAT;
                            end
                        end
                    end
                end
                REPORT: if (boot_rsp_fire)
                    phase_q <= boot_mount_fire ? MOUNTED : PARKED;
                MOUNTED: if (unsafe)
                    phase_q <= PARKED;
                PARKED: begin end
                default: phase_q <= PARKED;
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && !guard_req_ready |=> guard_req_valid
        && $stable({guard_req_op, guard_req_beat, guard_req_tag, guard_req_data, guard_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        boot_rsp_valid && !boot_rsp_ready |=> boot_rsp_valid
        && $stable({boot_rsp_id, boot_rsp_status, boot_rsp_committed_beats, boot_rsp_verified_beats,
                    boot_rsp_fault_addr_valid, boot_rsp_fault_addr}));
    assert property (@(posedge clk) disable iff (reset)
        foreign_echo && owed |=> phase_q == $past(phase_q) && $stable(owed_tag_q));
    assert property (@(posedge clk) disable iff (reset)
        read_offer || read_wait |-> committed_q == verified_q + COUNT_WIDTH'(1));
    assert property (@(posedge clk) disable iff (reset)
        boot_mount_fire |-> boot_rsp_fire && boot_rsp_status == OK && !boot_guard_active
        && boot_rsp_committed_beats == COUNT_WIDTH'(TOTAL_BEATS)
        && boot_rsp_verified_beats == COUNT_WIDTH'(TOTAL_BEATS));
    assert property (@(posedge clk) disable iff (reset)
        boot_mounted |-> !boot_start_ready && !boot_data_ready && !boot_guard_active);
    assert property (@(posedge clk) disable iff (reset)
        boot_quarantined |=> boot_quarantined && !boot_start_ready && !boot_data_ready && !boot_mount_fire);
`endif
endmodule
