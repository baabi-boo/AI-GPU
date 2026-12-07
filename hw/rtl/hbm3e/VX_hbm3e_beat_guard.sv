// SPDX-License-Identifier: Apache-2.0
//
// Common native HBM ingress for clients sharing a physical byte aperture.
// Every caller (including future scrub walkers) must use this guard for the
// same physical beats; correctness does not extend to a bypassing requester.
// An accepted partial write reads, merges, and writes under one reservation.
// Scrub holds the same reservation and rewrites only a corrected read.
// A controller/PHY reset must flush old native responses with this guard.
module VX_hbm3e_beat_guard #(
    parameter integer CLIENTS = 3,
    parameter integer ADDR_BITS = 25,
    parameter integer DATA_BITS = 512,
    parameter integer CLIENT_TAG_BITS = 8,
    parameter integer NATIVE_TAG_BITS = 8,
    parameter integer DEPTH = 8,
    localparam integer BEAT_BYTES = DATA_BITS / 8,
    localparam integer CLIENT_BITS = (CLIENTS > 1 ? $clog2(CLIENTS) : 1),
    localparam integer SLOT_BITS = (DEPTH > 1 ? $clog2(DEPTH) : 1),
    localparam integer GENERATION_BITS = NATIVE_TAG_BITS - SLOT_BITS - 1
) (
    input  wire clk,
    input  wire reset,

    // Operation: 0 read; 1 write; 2 scrub; 3 rejected. Address counts full
    // physical beats after any requester translation, not virtual bytes.
    input  wire [CLIENTS-1:0]        req_valid,
    output reg  [CLIENTS-1:0]        req_ready,
    input  wire [1:0]                req_op [CLIENTS],
    input  wire [ADDR_BITS-1:0]      req_beat [CLIENTS],
    input  wire [CLIENT_TAG_BITS-1:0] req_tag [CLIENTS],
    input  wire [DATA_BITS-1:0]      req_data [CLIENTS],
    input  wire [BEAT_BYTES-1:0]     req_strobe [CLIENTS],

    // Tags are unique while outstanding on each client, not globally.
    // Read returns full corrected data, while write/scrub return no data.
    output reg  [CLIENTS-1:0]        rsp_valid,
    input  wire [CLIENTS-1:0]        rsp_ready,
    output wire [1:0]                rsp_op [CLIENTS],
    output wire [CLIENT_TAG_BITS-1:0] rsp_tag [CLIENTS],
    output wire [DATA_BITS-1:0]      rsp_data [CLIENTS],
    output wire [CLIENTS-1:0]        rsp_corrected,
    output wire [CLIENTS-1:0]        rsp_error,

    // Exclusive gateway into the native controller. Responses must echo
    // this port's tag exactly once. Epoch/phase bits distinguish bounded
    // stale returns but do not permit arbitrary duplicates across wrap.
    // A direction mismatch on a live token does not retire the operation;
    // an eventual proper echo resolves the reservation and reports an error.
    output reg                         native_req_valid,
    input  wire                        native_req_ready,
    output reg                         native_req_write,
    output reg  [ADDR_BITS-1:0]        native_req_beat,
    output reg  [NATIVE_TAG_BITS-1:0]  native_req_tag,
    output reg  [DATA_BITS-1:0]        native_req_data,

    input  wire                        native_rsp_valid,
    output wire                        native_rsp_ready,
    input  wire                        native_rsp_write,
    input  wire [NATIVE_TAG_BITS-1:0]  native_rsp_tag,
    input  wire [DATA_BITS-1:0]        native_rsp_data,
    input  wire                        native_rsp_corrected,
    input  wire                        native_rsp_error,
    output reg                         protocol_fault
);
    localparam [1:0] READ = 2'd0, WRITE = 2'd1, SCRUB = 2'd2, INVALID = 2'd3;
    typedef enum logic [2:0] {
        FREE, PREP_READ, WAIT_READ, PREP_WRITE, WAIT_WRITE, LOCAL, DONE
    } slot_state_t;

    slot_state_t state [DEPTH];
    reg [DEPTH-1:0] blockers [DEPTH];
    reg [ADDR_BITS-1:0] beat [DEPTH];
    reg [CLIENT_BITS-1:0] owner [DEPTH];
    reg [CLIENT_TAG_BITS-1:0] tag [DEPTH];
    reg [GENERATION_BITS-1:0] generation [DEPTH];
    reg [1:0] operation [DEPTH];
    reg [DATA_BITS-1:0] data [DEPTH];
    reg [BEAT_BYTES-1:0] mask [DEPTH];
    reg corrected [DEPTH], failed [DEPTH];
    reg suspect [DEPTH];

    reg [CLIENT_BITS-1:0] admission_rr;
    reg free_valid, client_valid, scrub_pending;
    reg [SLOT_BITS-1:0] free_slot;
    reg [CLIENT_BITS-1:0] admit_client;
    reg [DEPTH-1:0] admit_older;
    reg [CLIENTS-1:0] duplicate_tag;

    always_comb begin
        free_valid = 0;
        free_slot = '0;
        scrub_pending = 0;
        duplicate_tag = '0;
        for (integer s = 0; s < DEPTH; s = s + 1) begin
            if (state[s] == FREE && !free_valid) begin
                free_valid = 1;
                free_slot = SLOT_BITS'(s);
            end
            if (state[s] != FREE) begin
                if (operation[s] == SCRUB) scrub_pending = 1;
                if (tag[s] == req_tag[owner[s]]) duplicate_tag[owner[s]] = 1;
            end
        end
        client_valid = 0;
        admit_client = '0;
        for (integer offset = 0; offset < CLIENTS; offset = offset + 1) begin
            integer index;
            logic [CLIENT_BITS-1:0] c;
            index = int'(admission_rr) + offset;
            if (index >= CLIENTS) index = index - CLIENTS;
            c = CLIENT_BITS'(index);
            if (!client_valid && req_valid[c] && !duplicate_tag[c]
                && !(req_op[c] == SCRUB && scrub_pending)) begin
                client_valid = 1;
                admit_client = c;
            end
        end
        req_ready = '0;
        if (!reset && free_valid && client_valid)
            req_ready[admit_client] = 1;
        for (integer s = 0; s < DEPTH; s = s + 1)
            admit_older[s] = (state[s] != FREE && state[s] != DONE)
                          && beat[s] == req_beat[admit_client];
    end

    wire admit = |(req_valid & req_ready);
    always @(posedge clk) begin
        if (reset) admission_rr <= '0;
        else if (admit)
            admission_rr <= admit_client == CLIENT_BITS'(CLIENTS - 1) ? '0 : admit_client + 1'b1;
    end

    // Read/merge/write and scrub are a native sequencing operation, not
    // two newly admitted requests. Track dependencies by occupied slot,
    // avoiding timestamp rollover when some operations stall indefinitely.
    reg [SLOT_BITS-1:0] dispatch_rr;
    reg dispatch_valid;
    reg [SLOT_BITS-1:0] dispatch_slot;
    reg [SLOT_BITS-1:0] issued_slot;
    always_comb begin
        dispatch_valid = 0;
        dispatch_slot = '0;
        for (integer offset = 0; offset < DEPTH; offset = offset + 1) begin
            integer index;
            logic [SLOT_BITS-1:0] s;
            index = int'(dispatch_rr) + offset;
            if (index >= DEPTH) index = index - DEPTH;
            s = SLOT_BITS'(index);
            if (!dispatch_valid && blockers[s] == 0
                && (state[s] == PREP_READ || state[s] == PREP_WRITE || state[s] == LOCAL)) begin
                dispatch_valid = 1;
                dispatch_slot = s;
            end
        end
    end
    wire dispatch = !native_req_valid && dispatch_valid;
    wire local_finish = dispatch && state[dispatch_slot] == LOCAL;
    wire native_issue = native_req_valid && native_req_ready;
    assign native_rsp_ready = !reset;

    wire [SLOT_BITS-1:0] reply_slot = native_rsp_tag[SLOT_BITS-1:0];
    wire reply_is_write = native_rsp_tag[SLOT_BITS];
    wire [GENERATION_BITS-1:0] reply_generation = native_rsp_tag[NATIVE_TAG_BITS-1:SLOT_BITS+1];
    wire reply_pending = reply_generation == generation[reply_slot]
                      && ((reply_is_write ? state[reply_slot] == WAIT_WRITE : state[reply_slot] == WAIT_READ)
                          || (native_issue && issued_slot == reply_slot && native_req_write == reply_is_write));
    wire live_reply = native_rsp_valid && native_rsp_ready && int'(reply_slot) < DEPTH && reply_pending;
    wire malformed_echo = live_reply && native_rsp_write != reply_is_write;
    wire reply_match = live_reply && !malformed_echo;
    wire reply_bad = native_rsp_error || suspect[reply_slot];
    wire reply_rewrite = !reply_is_write && !reply_bad
                      && (operation[reply_slot] == WRITE
                          || (operation[reply_slot] == SCRUB && native_rsp_corrected));
    wire reply_finish = reply_match && !reply_rewrite;

    reg [DEPTH-1:0] release_slot;
    always_comb begin
        release_slot = '0;
        if (reply_finish) release_slot[reply_slot] = 1;
        if (local_finish) release_slot[dispatch_slot] = 1;
    end

    function automatic [DATA_BITS-1:0] merge_bytes(
        input logic [DATA_BITS-1:0] original,
        input logic [DATA_BITS-1:0] replacement,
        input logic [BEAT_BYTES-1:0] strobe
    );
        for (integer byte_index = 0; byte_index < BEAT_BYTES; byte_index = byte_index + 1)
            merge_bytes[byte_index*8 +: 8] = strobe[byte_index]
                ? replacement[byte_index*8 +: 8] : original[byte_index*8 +: 8];
    endfunction
    wire [DATA_BITS-1:0] merged_data = merge_bytes(native_rsp_data, data[reply_slot], mask[reply_slot]);

    always @(posedge clk) begin
        if (reset) begin
            dispatch_rr <= '0;
            issued_slot <= '0;
            native_req_valid <= 0;
            native_req_write <= 0;
            native_req_beat <= '0;
            native_req_tag <= '0;
            native_req_data <= '0;
            protocol_fault <= 0;
        end else begin
            if (native_issue) native_req_valid <= 0;
            if (dispatch) begin
                dispatch_rr <= dispatch_slot == SLOT_BITS'(DEPTH - 1) ? '0 : dispatch_slot + 1'b1;
                if (!local_finish) begin
                    native_req_valid <= 1;
                    issued_slot <= dispatch_slot;
                    native_req_write <= state[dispatch_slot] == PREP_WRITE;
                    native_req_beat <= beat[dispatch_slot];
                    native_req_tag <= {generation[dispatch_slot], state[dispatch_slot] == PREP_WRITE, dispatch_slot};
                    native_req_data <= state[dispatch_slot] == PREP_WRITE ? data[dispatch_slot] : '0;
                end
            end
            if (native_rsp_valid && !reply_match)
                protocol_fault <= 1;
        end
    end

    wire [SLOT_BITS-1:0] response_slot [CLIENTS];
    for (genvar client = 0; client < CLIENTS; client = client + 1) begin : g_response
        reg [SLOT_BITS-1:0] rr, current, chosen;
        reg found;
        always_comb begin
            found = 0;
            chosen = '0;
            for (integer offset = 0; offset < DEPTH; offset = offset + 1) begin
                integer index;
                logic [SLOT_BITS-1:0] s;
                index = int'(rr) + offset;
                if (index >= DEPTH) index = index - DEPTH;
                s = SLOT_BITS'(index);
                if (!found && state[s] == DONE && owner[s] == CLIENT_BITS'(client)
                    && !(rsp_valid[client] && s == current)) begin
                    found = 1;
                    chosen = s;
                end
            end
        end
        always @(posedge clk) begin
            if (reset) begin
                rsp_valid[client] <= 0;
                current <= '0;
                rr <= '0;
            end else if (!rsp_valid[client] || rsp_ready[client]) begin
                rsp_valid[client] <= found;
                if (found) begin
                    current <= chosen;
                    rr <= chosen == SLOT_BITS'(DEPTH - 1) ? '0 : chosen + 1'b1;
                end
            end
        end
        assign response_slot[client] = current;
        assign rsp_op[client] = operation[current];
        assign rsp_tag[client] = tag[current];
        assign rsp_data[client] = operation[current] == READ && !failed[current] ? data[current] : '0;
        assign rsp_corrected[client] = corrected[current];
        assign rsp_error[client] = failed[current];

`ifndef SYNTHESIS
        assert property (@(posedge clk) disable iff (reset)
            rsp_valid[client] && !rsp_ready[client] |=> rsp_valid[client]
            && $stable({rsp_op[client], rsp_tag[client], rsp_data[client], rsp_corrected[client], rsp_error[client]}));
`endif
    end

    // Use static per-slot writes. The only dynamic selectors are read
    // multiplexers; large data arrays need not simulate multiple write ports.
    for (genvar s = 0; s < DEPTH; s = s + 1) begin : g_slot
        always @(posedge clk) begin
            if (reset) begin
                state[s] <= FREE;
                blockers[s] <= '0;
                beat[s] <= '0;
                owner[s] <= '0;
                tag[s] <= '0;
                generation[s] <= '0;
                operation[s] <= INVALID;
                data[s] <= '0;
                mask[s] <= '0;
                corrected[s] <= 0;
                failed[s] <= 0;
                suspect[s] <= 0;
            end else begin
                blockers[s] <= blockers[s] & ~release_slot;
                if (rsp_valid[owner[s]] && rsp_ready[owner[s]] && response_slot[owner[s]] == SLOT_BITS'(s))
                    state[s] <= FREE;
                if (admit && free_slot == SLOT_BITS'(s)) begin
                    beat[s] <= req_beat[admit_client];
                    owner[s] <= admit_client;
                    tag[s] <= req_tag[admit_client];
                    generation[s] <= generation[s] + 1'b1;
                    operation[s] <= req_op[admit_client];
                    data[s] <= req_op[admit_client] == WRITE ? req_data[admit_client] : '0;
                    mask[s] <= req_strobe[admit_client];
                    blockers[s] <= admit_older & ~release_slot;
                    corrected[s] <= 0;
                    failed[s] <= req_op[admit_client] == INVALID;
                    suspect[s] <= 0;
                    case (req_op[admit_client])
                        READ, SCRUB: state[s] <= PREP_READ;
                        WRITE: begin
                            if (&req_strobe[admit_client]) state[s] <= PREP_WRITE;
                            else if (|req_strobe[admit_client]) state[s] <= PREP_READ;
                            else state[s] <= LOCAL;
                        end
                        default: state[s] <= LOCAL;
                    endcase
                end
                if (native_issue && issued_slot == SLOT_BITS'(s))
                    state[s] <= native_req_write ? WAIT_WRITE : WAIT_READ;
                if (local_finish && dispatch_slot == SLOT_BITS'(s))
                    state[s] <= DONE;
                if (malformed_echo && reply_slot == SLOT_BITS'(s))
                    // Keep the physical beat locked until a trusted echo.
                    // A suspect READ must still fail even if that later echo
                    // has no transport error; it cannot trigger a rewrite.
                    suspect[s] <= 1;
                if (reply_match && reply_slot == SLOT_BITS'(s)) begin
                    if (reply_rewrite) begin
                        // A corrected scrub writes its entire repaired beat.
                        // A masked client writes the full merged, re-encoded beat.
                        data[s] <= operation[s] == SCRUB ? native_rsp_data : merged_data;
                        corrected[s] <= native_rsp_corrected;
                        state[s] <= PREP_WRITE;
                    end else begin
                        if (reply_is_write)
                            corrected[s] <= corrected[s] && !reply_bad;
                        else begin
                            corrected[s] <= native_rsp_corrected && !reply_bad;
                            data[s] <= reply_bad ? '0 : native_rsp_data;
                        end
                        failed[s] <= reply_bad;
                        state[s] <= DONE;
                    end
                end
            end
        end

`ifndef SYNTHESIS
        assert property (@(posedge clk) disable iff (reset)
            native_issue && issued_slot == SLOT_BITS'(s) |-> blockers[s] == 0);
        assert property (@(posedge clk) disable iff (reset)
            state[s] != FREE && state[s] != DONE |-> !blockers[s][s]);
        assert property (@(posedge clk) disable iff (reset)
            malformed_echo && reply_slot == SLOT_BITS'(s) && (state[s] == WAIT_READ || state[s] == WAIT_WRITE)
            |=> state[s] == $past(state[s]));
`endif
    end

`ifndef SYNTHESIS
    initial begin
        assert (CLIENTS >= 1 && DEPTH >= 1 && GENERATION_BITS >= 1);
        assert (DATA_BITS >= 64 && DATA_BITS % 64 == 0 && CLIENT_TAG_BITS >= 1 && ADDR_BITS >= 1);
    end
    assert property (@(posedge clk) disable iff (reset) $onehot0(req_ready));
    assert property (@(posedge clk) disable iff (reset)
        native_req_valid && !native_req_ready |=> native_req_valid
        && $stable({native_req_write, native_req_beat, native_req_tag, native_req_data}));
`endif
endmodule
