// SPDX-License-Identifier: Apache-2.0
//
// Bounded AXI4 slave bridge for the full-beat VX_hbm3e_controller port.
// Protocol reference: Arm IHI 0022H, A3.2 (handshake), A3.4 (transactions),
// A3.4.1 (bursts/4 KiB boundary), and A3.4.5 (transaction responses).
// Supports aligned, unlocked, full-width INCR bursts. Each of the read and
// write directions holds one burst and one native beat awaiting completion.
// The native port is dedicated; tags 0 and 1 identify the two directions.
// No partial byte update, RMW, FIXED, WRAP, narrow, exclusive, or atomic
// operation is implemented. Cache/protection/QoS arbitration are upstream.
module VX_hbm3e_axi #(
    parameter integer AXI_ADDR_BITS = 48,
    parameter integer AXI_ID_BITS = 8,
    parameter integer NATIVE_ADDR_BITS = 25,
    parameter integer NATIVE_TAG_BITS = 8,
    parameter integer DATA_BITS = 512,
    localparam integer BEAT_BYTES = DATA_BITS / 8,
    localparam integer BEAT_SHIFT = $clog2(BEAT_BYTES)
) (
    input  wire clk,
    input  wire reset,

    input  wire                     s_awvalid,
    output wire                     s_awready,
    input  wire [AXI_ADDR_BITS-1:0]  s_awaddr,
    input  wire [AXI_ID_BITS-1:0]    s_awid,
    input  wire [7:0]               s_awlen,
    input  wire [2:0]               s_awsize,
    input  wire [1:0]               s_awburst,
    input  wire                     s_awlock,

    input  wire                     s_wvalid,
    output wire                     s_wready,
    input  wire [DATA_BITS-1:0]      s_wdata,
    input  wire [BEAT_BYTES-1:0]     s_wstrb,
    input  wire                     s_wlast,

    output wire                     s_bvalid,
    input  wire                     s_bready,
    output wire [AXI_ID_BITS-1:0]    s_bid,
    output wire [1:0]               s_bresp,

    input  wire                     s_arvalid,
    output wire                     s_arready,
    input  wire [AXI_ADDR_BITS-1:0]  s_araddr,
    input  wire [AXI_ID_BITS-1:0]    s_arid,
    input  wire [7:0]               s_arlen,
    input  wire [2:0]               s_arsize,
    input  wire [1:0]               s_arburst,
    input  wire                     s_arlock,

    output wire                     s_rvalid,
    input  wire                     s_rready,
    output wire [AXI_ID_BITS-1:0]    s_rid,
    output wire [DATA_BITS-1:0]      s_rdata,
    output wire                     s_rlast,
    output wire [1:0]               s_rresp,

    output reg                        native_req_valid,
    input  wire                       native_req_ready,
    output reg                        native_req_write,
    output reg  [NATIVE_ADDR_BITS-1:0] native_req_addr,
    output wire [NATIVE_TAG_BITS-1:0]  native_req_tag,
    output reg  [DATA_BITS-1:0]        native_req_wdata,

    input  wire                       native_rsp_valid,
    output wire                       native_rsp_ready,
    input  wire                       native_rsp_write,
    input  wire [NATIVE_TAG_BITS-1:0]  native_rsp_tag,
    input  wire [DATA_BITS-1:0]        native_rsp_rdata,
    input  wire                       native_rsp_error,
    output reg                        native_protocol_fault
);
    localparam [1:0] OKAY = 2'b00, SLVERR = 2'b10, DECERR = 2'b11;
    localparam [NATIVE_TAG_BITS-1:0] RD_TAG = '0, WR_TAG = NATIVE_TAG_BITS'(1);
    localparam integer APERTURE_BITS = NATIVE_ADDR_BITS + BEAT_SHIFT;
    // Maximum span is 256 * BEAT_BYTES. Keep a carry over the larger
    // operand (byte address or span), even for a very narrow aperture.
    localparam integer SPAN_BITS = BEAT_SHIFT + 8;
    localparam integer BOUND_BITS = (AXI_ADDR_BITS > SPAN_BITS ? AXI_ADDR_BITS : SPAN_BITS) + 1;

    function automatic [1:0] validate_burst(
        input logic [AXI_ADDR_BITS-1:0] byte_addr,
        input logic [7:0] length,
        input logic [2:0] size,
        input logic [1:0] burst,
        input logic locked
    );
        // Widen for 256 beats and for addresses at the upper aperture boundary.
        logic [BOUND_BITS-1:0] last_byte, byte_count;
        byte_count = BOUND_BITS'({1'b0, length} + 9'd1) << BEAT_SHIFT;
        last_byte = BOUND_BITS'(byte_addr) + byte_count - 1'b1;
        if (locked || burst != 2'b01 || size != 3'(BEAT_SHIFT)
            || (byte_addr & AXI_ADDR_BITS'(BEAT_BYTES - 1)) != 0)
            validate_burst = SLVERR;
        else if ((BOUND_BITS'(byte_addr) >> APERTURE_BITS) != 0)
            validate_burst = DECERR;
        else if (byte_count > BOUND_BITS'(4096))
            validate_burst = SLVERR;
        else if ((last_byte >> APERTURE_BITS) != 0)
            validate_burst = DECERR;
        else if ((last_byte >> 12) != (BOUND_BITS'(byte_addr) >> 12))
            validate_burst = SLVERR;
        else
            validate_burst = OKAY;
    endfunction

    typedef enum logic [2:0] { W_IDLE, W_DATA, W_ISSUE, W_WAIT, W_RESP } w_state_t;
    typedef enum logic [1:0] { R_IDLE, R_ISSUE, R_WAIT, R_RESP } r_state_t;
    w_state_t wstate;
    r_state_t rstate;
    reg [7:0] write_remaining, read_remaining;
    reg [NATIVE_ADDR_BITS-1:0] write_addr, read_addr;
    reg [AXI_ID_BITS-1:0] write_id, read_id;
    reg [1:0] write_status, read_burst_status, read_beat_status;
    reg [DATA_BITS-1:0] write_data, read_data;

    wire last_write = write_remaining == 0;
    wire last_read = read_remaining == 0;
    wire [1:0] aw_status = validate_burst(s_awaddr, s_awlen, s_awsize, s_awburst, s_awlock);
    wire [1:0] ar_status = validate_burst(s_araddr, s_arlen, s_arsize, s_arburst, s_arlock);
    wire write_malformed = (s_wlast != last_write) || ((|s_wstrb) && !(&s_wstrb));
    wire reject_write = (write_status != OKAY) || write_malformed;

    assign s_awready = !reset && wstate == W_IDLE;
    assign s_wready = !reset && wstate == W_DATA;
    assign s_bvalid = !reset && wstate == W_RESP;
    assign s_bid = write_id;
    assign s_bresp = write_status;

    assign s_arready = !reset && rstate == R_IDLE;
    assign s_rvalid = !reset && rstate == R_RESP;
    assign s_rid = read_id;
    assign s_rlast = last_read;
    assign s_rdata = read_data;
    assign s_rresp = read_beat_status;

    // Hold a registered arbitration decision until the native sink takes it.
    // Each direction has its own completion slot/state even if the other
    // direction's AXI response is stalled.
    reg prefer_write;
    wire native_issue = native_req_valid && native_req_ready;
    wire write_issue = native_issue && native_req_write;
    wire read_issue = native_issue && !native_req_write;
    wire choose_write = wstate == W_ISSUE && (rstate != R_ISSUE || prefer_write);
    assign native_req_tag = native_req_write ? WR_TAG : RD_TAG;
    assign native_rsp_ready = !reset;
    wire native_complete = native_rsp_valid && native_rsp_ready;
    wire write_complete = native_complete && native_rsp_tag == WR_TAG
                       && (wstate == W_WAIT || write_issue);
    wire read_complete = native_complete && native_rsp_tag == RD_TAG
                      && (rstate == R_WAIT || read_issue);

    always @(posedge clk) begin
        if (reset) begin
            native_req_valid <= 0;
            native_req_write <= 0;
            native_req_addr <= '0;
            native_req_wdata <= '0;
            native_protocol_fault <= 0;
            prefer_write <= 0;
        end else begin
            if (native_issue) begin
                native_req_valid <= 0;
                prefer_write <= !native_req_write;
            end else if (!native_req_valid && (wstate == W_ISSUE || rstate == R_ISSUE)) begin
                native_req_valid <= 1;
                native_req_write <= choose_write;
                native_req_addr <= choose_write ? write_addr : read_addr;
                native_req_wdata <= choose_write ? write_data : '0;
            end
            if (native_complete && ((!write_complete && !read_complete)
                || (write_complete && !native_rsp_write) || (read_complete && native_rsp_write)))
                native_protocol_fault <= 1;
        end
    end

    always @(posedge clk) begin
        if (reset) begin
            wstate <= W_IDLE;
            write_remaining <= '0;
            write_addr <= '0;
            write_id <= '0;
            write_status <= OKAY;
            write_data <= '0;
        end else begin
            case (wstate)
                W_IDLE: if (s_awvalid && s_awready) begin
                    write_addr <= NATIVE_ADDR_BITS'(s_awaddr >> BEAT_SHIFT);
                    write_id <= s_awid;
                    write_remaining <= s_awlen;
                    write_status <= aw_status;
                    wstate <= W_DATA;
                end
                W_DATA: if (s_wvalid && s_wready) begin
                    if (reject_write || !(|s_wstrb)) begin
                        if (write_status == OKAY && write_malformed)
                            write_status <= SLVERR;
                        // Drain exactly AWLEN+1 transfers, including requests
                        // already rejected at AW. Zero strobe is a legal no-op
                        // on otherwise valid beats. Earlier writes are not
                        // rolled back after a later beat reports an error.
                        if (last_write) wstate <= W_RESP;
                        else begin
                            write_remaining <= write_remaining - 1'b1;
                            write_addr <= write_addr + 1'b1;
                        end
                    end else begin
                        write_data <= s_wdata;
                        wstate <= W_ISSUE;
                    end
                end
                W_ISSUE: if (write_issue) wstate <= W_WAIT;
                W_WAIT: ;
                W_RESP: if (s_bvalid && s_bready) wstate <= W_IDLE;
                default: wstate <= W_IDLE;
            endcase
            if (write_complete) begin
                if (native_rsp_error || !native_rsp_write)
                    write_status <= SLVERR;
                if (last_write) wstate <= W_RESP;
                else begin
                    write_remaining <= write_remaining - 1'b1;
                    write_addr <= write_addr + 1'b1;
                    wstate <= W_DATA;
                end
            end
        end
    end

    always @(posedge clk) begin
        if (reset) begin
            rstate <= R_IDLE;
            read_remaining <= '0;
            read_addr <= '0;
            read_id <= '0;
            read_burst_status <= OKAY;
            read_beat_status <= OKAY;
            read_data <= '0;
        end else begin
            case (rstate)
                R_IDLE: if (s_arvalid && s_arready) begin
                    read_addr <= NATIVE_ADDR_BITS'(s_araddr >> BEAT_SHIFT);
                    read_id <= s_arid;
                    read_remaining <= s_arlen;
                    read_burst_status <= ar_status;
                    read_beat_status <= ar_status;
                    read_data <= '0;
                    rstate <= ar_status == OKAY ? R_ISSUE : R_RESP;
                end
                R_ISSUE: if (read_issue) rstate <= R_WAIT;
                R_WAIT: ;
                R_RESP: if (s_rvalid && s_rready) begin
                    if (last_read) rstate <= R_IDLE;
                    else begin
                        read_remaining <= read_remaining - 1'b1;
                        read_addr <= read_addr + 1'b1;
                        // An invalid AR emits zero/error for its declared
                        // number of beats, without accessing native memory.
                        if (read_burst_status == OKAY) rstate <= R_ISSUE;
                    end
                end
                default: rstate <= R_IDLE;
            endcase
            if (read_complete) begin
                read_beat_status <= (native_rsp_error || native_rsp_write) ? SLVERR : OKAY;
                read_data <= (native_rsp_error || native_rsp_write) ? '0 : native_rsp_rdata;
                rstate <= R_RESP;
            end
        end
    end

`ifndef SYNTHESIS
    initial begin
        assert (DATA_BITS >= 64 && DATA_BITS % 8 == 0 && (BEAT_BYTES & (BEAT_BYTES - 1)) == 0);
        assert (BEAT_SHIFT <= 7 && AXI_ADDR_BITS >= 12 && APERTURE_BITS <= AXI_ADDR_BITS
                              && NATIVE_ADDR_BITS >= 1 && NATIVE_TAG_BITS >= 1 && AXI_ID_BITS >= 1);
    end
    assert property (@(posedge clk) disable iff (reset)
        native_req_valid && !native_req_ready |=> native_req_valid
        && $stable({native_req_write, native_req_addr, native_req_tag, native_req_wdata}));
    assert property (@(posedge clk) disable iff (reset)
        s_rvalid && !s_rready |=> s_rvalid && $stable({s_rid, s_rlast, s_rresp, s_rdata}));
    assert property (@(posedge clk) disable iff (reset)
        s_bvalid && !s_bready |=> s_bvalid && $stable({s_bid, s_bresp}));
    assert property (@(posedge clk) disable iff (reset)
        native_issue && native_req_write |-> wstate == W_ISSUE && write_status == OKAY);
    assert property (@(posedge clk) disable iff (reset)
        native_issue && !native_req_write |-> rstate == R_ISSUE && read_burst_status == OKAY);
`endif
endmodule
