// SPDX-License-Identifier: Apache-2.0
//
// One opt-in, ordered slice endpoint for a dedicated P52 foreground port.
// A trusted binder owns the fixed partition and byte window and wires each
// slice to its own guard client. This is not the coherent P2 integration,
// an inter-slice access policy, a memory fence or a physical media claim.
//
// media_open is the actual monotonic P52 mount result. Coordinate reset
// with the guard and requester. A registered backend supplies exactly one
// canonical direction/tag result per accepted request. Finite echoed tags
// cannot distinguish exact replays after reuse. No timeout or cancellation.
// PARTITION_BITS must be positive. For a supported width, an invalid or
// default byte window leaves this endpoint inert.
module VX_hbm3e_rs_slice_backing_port #(
    parameter integer PARTITION_BITS = 8,
    parameter logic [PARTITION_BITS-1:0] TRUSTED_PARTITION = '0,
    parameter logic [47:0] WINDOW_BASE = '0,
    parameter logic [47:0] WINDOW_END = '0
) (
    input  wire                         clk,
    input  wire                         reset,
    input  wire                         media_open,

    input  wire                         slice_req_valid,
    output wire                         slice_req_ready,
    input  wire                         slice_req_write,
    input  wire [7:0]                   slice_req_id,
    input  wire [47:0]                  slice_req_addr,
    input  wire [511:0]                 slice_req_data,
    input  wire [63:0]                  slice_req_strobe,
    input  wire [PARTITION_BITS-1:0]    slice_req_partition,
    input  wire                         slice_req_poison,

    output wire                         slice_rsp_valid,
    input  wire                         slice_rsp_ready,
    output wire [7:0]                   slice_rsp_id,
    output wire [47:0]                  slice_rsp_addr,
    output wire [511:0]                 slice_rsp_data,
    output wire                         slice_rsp_error,
    output wire                         slice_rsp_poison,

    output wire                         fg_req_valid,
    input  wire                         fg_req_ready,
    output wire                         fg_req_write,
    output wire [24:0]                  fg_req_beat,
    output wire [7:0]                   fg_req_tag,
    output wire [511:0]                 fg_req_data,
    output wire [63:0]                  fg_req_strobe,
    input  wire                         fg_rsp_valid,
    output wire                         fg_rsp_ready,
    input  wire                         fg_rsp_write,
    input  wire [7:0]                   fg_rsp_tag,
    input  wire [511:0]                 fg_rsp_data,
    input  wire                         fg_rsp_corrected,
    input  wire                         fg_rsp_error,

    output logic                        protocol_fault
);
    // P52 accepts 25 physical 64-byte beat bits. Compare an entire aligned
    // beat using all 48 byte bits and a carry bit before deriving that index.
    localparam [48:0] APERTURE_END = 49'd2147483648;
    localparam bit WINDOW_CONFIGURED = PARTITION_BITS > 0
                                    && WINDOW_BASE[5:0] == 0 && WINDOW_END[5:0] == 0
                                    && WINDOW_BASE < WINDOW_END && {1'b0, WINDOW_END} <= APERTURE_END;

    typedef enum logic [1:0] { S_IDLE, S_OFFER, S_WAIT, S_HELD } state_t;
    state_t state_q;
    logic write_q, suspect_q, error_q;
    logic [7:0] id_q;
    logic [47:0] addr_q;
    logic [24:0] beat_q;
    logic [511:0] write_data_q, read_data_q;
    logic [63:0] write_strobe_q;

    wire [48:0] req_end = {1'b0, slice_req_addr} + 49'd64;
    wire request_legal = !slice_req_poison && slice_req_partition == TRUSTED_PARTITION
                      && slice_req_addr[5:0] == 0 && slice_req_addr >= WINDOW_BASE
                      && req_end <= {1'b0, WINDOW_END} && req_end <= APERTURE_END;
    assign slice_req_ready = !reset && media_open && WINDOW_CONFIGURED && state_q == S_IDLE;
    wire slice_req_fire = slice_req_valid && slice_req_ready;

    // Capture once. No incoming address, strobe, poison or partition can
    // change an offered transaction under lower backpressure. A zero WRITE
    // mask still goes to P52 for its genuine logical no-op result.
    assign fg_req_valid = !reset && state_q == S_OFFER;
    assign fg_req_write = write_q;
    assign fg_req_beat = beat_q;
    assign fg_req_tag = id_q;
    assign fg_req_data = write_data_q;
    assign fg_req_strobe = write_strobe_q;
    wire fg_req_fire = fg_req_valid && fg_req_ready;

    // P52's foreground result is registered. A malformed/unowned/early
    // echo can be drained but it never settles a real accepted request.
    // A successful WRITE has no read payload. Only a genuinely masked RMW
    // WRITE may report correction; full and zero masks cannot. Every genuine
    // error has zero data and no correction.
    assign fg_rsp_ready = !reset;
    wire fg_rsp_fire = fg_rsp_valid && fg_rsp_ready;
    wire write_rmw = (|write_strobe_q) && !(&write_strobe_q);
    wire fg_rsp_canonical = fg_rsp_error ? (fg_rsp_data == '0 && !fg_rsp_corrected)
                                        : (!write_q || (fg_rsp_data == '0
                                            && (!fg_rsp_corrected || write_rmw)));
    wire fg_rsp_match = fg_rsp_fire && state_q == S_WAIT
                     && fg_rsp_write == write_q && fg_rsp_tag == id_q && fg_rsp_canonical;
    wire fg_rsp_unowned = fg_rsp_fire && !fg_rsp_match;
    wire failed_response = suspect_q || fg_rsp_error;

    assign slice_rsp_valid = !reset && state_q == S_HELD;
    assign slice_rsp_id = id_q;
    assign slice_rsp_addr = addr_q;
    assign slice_rsp_data = read_data_q;
    assign slice_rsp_error = error_q;
    assign slice_rsp_poison = error_q;
    wire slice_rsp_fire = slice_rsp_valid && slice_rsp_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= S_IDLE;
            write_q <= 1'b0;
            suspect_q <= 1'b0;
            error_q <= 1'b0;
            id_q <= '0;
            addr_q <= '0;
            beat_q <= '0;
            write_data_q <= '0;
            write_strobe_q <= '0;
            read_data_q <= '0;
            protocol_fault <= 1'b0;
        end else begin
            if (fg_rsp_unowned) begin
                protocol_fault <= 1'b1;
                if (state_q == S_OFFER || state_q == S_WAIT)
                    suspect_q <= 1'b1;
            end
            case (state_q)
                S_IDLE: if (slice_req_fire) begin
                    id_q <= slice_req_id;
                    addr_q <= slice_req_addr;
                    write_q <= slice_req_write;
                    beat_q <= request_legal ? slice_req_addr[30:6] : '0;
                    write_data_q <= request_legal && slice_req_write ? slice_req_data : '0;
                    write_strobe_q <= request_legal && slice_req_write ? slice_req_strobe : '0;
                    read_data_q <= '0;
                    error_q <= !request_legal;
                    suspect_q <= request_legal && fg_rsp_unowned;
                    state_q <= request_legal ? S_OFFER : S_HELD;
                end
                S_OFFER: if (fg_req_fire)
                    state_q <= S_WAIT;
                S_WAIT: if (fg_rsp_match) begin
                    error_q <= failed_response;
                    read_data_q <= failed_response || write_q ? '0 : fg_rsp_data;
                    state_q <= S_HELD;
                end
                S_HELD: if (slice_rsp_fire)
                    state_q <= S_IDLE;
                default: begin
                    protocol_fault <= 1'b1;
                    state_q <= S_IDLE;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        (!media_open || !WINDOW_CONFIGURED) |-> !slice_req_ready);
    assert property (@(posedge clk) disable iff (reset)
        slice_req_fire && !request_legal |=> slice_rsp_valid && !fg_req_valid
        && slice_rsp_error && slice_rsp_poison && slice_rsp_data == '0);
    assert property (@(posedge clk) disable iff (reset)
        slice_req_fire |=> slice_rsp_id == $past(slice_req_id) && slice_rsp_addr == $past(slice_req_addr));
    assert property (@(posedge clk) disable iff (reset)
        fg_req_valid |-> addr_q[5:0] == 0 && addr_q >= WINDOW_BASE
        && ({1'b0, addr_q} + 49'd64) <= {1'b0, WINDOW_END}
        && ({1'b0, addr_q} + 49'd64) <= APERTURE_END && fg_req_beat == addr_q[30:6]);
    assert property (@(posedge clk) disable iff (reset)
        fg_req_valid && !fg_req_ready |=> fg_req_valid
        && $stable({fg_req_write, fg_req_beat, fg_req_tag, fg_req_data, fg_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        fg_req_valid && !fg_req_write |-> fg_req_data == '0 && fg_req_strobe == '0);
    assert property (@(posedge clk) disable iff (reset)
        state_q == S_WAIT && !fg_rsp_match |=> state_q == S_WAIT);
    assert property (@(posedge clk) disable iff (reset)
        fg_req_fire && fg_rsp_fire |=> state_q == S_WAIT && suspect_q && !slice_rsp_valid);
    assert property (@(posedge clk) disable iff (reset)
        fg_rsp_match && failed_response |=> slice_rsp_valid && slice_rsp_error
        && slice_rsp_poison && slice_rsp_data == '0);
    assert property (@(posedge clk) disable iff (reset)
        fg_rsp_match && !failed_response && !write_q |=> slice_rsp_valid && !slice_rsp_error
        && !slice_rsp_poison && slice_rsp_data == $past(fg_rsp_data));
    assert property (@(posedge clk) disable iff (reset)
        slice_rsp_valid |-> !slice_req_ready && !fg_req_valid);
    assert property (@(posedge clk) disable iff (reset)
        slice_rsp_valid && !slice_rsp_ready |=> slice_rsp_valid
        && $stable({slice_rsp_id, slice_rsp_addr, slice_rsp_data, slice_rsp_error, slice_rsp_poison}));
`endif
endmodule
