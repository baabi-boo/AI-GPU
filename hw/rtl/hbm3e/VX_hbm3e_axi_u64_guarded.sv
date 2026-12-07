// SPDX-License-Identifier: Apache-2.0
//
// Opt-in AXI4 subset: one naturally aligned 64-bit transfer in the
// addressed lane of a 512-bit data bus. Unsupported bursts are drained or
// answered without media traffic, not truncated to a legal first beat.
// Attach one dedicated client of the unchanged shared beat guard. It
// owns byte merge and same-beat order from actual guard admission, not
// from AXI address acceptance. No atomicity across transactions/clients.
module VX_hbm3e_axi_u64_guarded #(
    parameter integer AXI_ADDR_BITS = 48,
    parameter integer AXI_ID_BITS = 8,
    parameter integer GUARD_ADDR_BITS = 25,
    parameter integer GUARD_TAG_BITS = 8,
    parameter integer DATA_BITS = 512,
    localparam integer BEAT_BYTES = DATA_BITS / 8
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

    // Zero-based physical beat address and client-local tags. This is not a
    // plain controller port: the sink must honor the byte mask atomically.
    output wire                        guard_req_valid,
    input  wire                        guard_req_ready,
    output wire [1:0]                  guard_req_op,
    output wire [GUARD_ADDR_BITS-1:0]   guard_req_beat,
    output wire [GUARD_TAG_BITS-1:0]    guard_req_tag,
    output wire [DATA_BITS-1:0]        guard_req_data,
    output wire [BEAT_BYTES-1:0]       guard_req_strobe,

    input  wire                        guard_rsp_valid,
    output wire                        guard_rsp_ready,
    input  wire [1:0]                  guard_rsp_op,
    input  wire [GUARD_TAG_BITS-1:0]    guard_rsp_tag,
    input  wire [DATA_BITS-1:0]        guard_rsp_data,
    input  wire                        guard_rsp_error,
    output wire                        axi_protocol_fault
);
    localparam [1:0] OKAY = 2'b00, SLVERR = 2'b10, DECERR = 2'b11;
    localparam [1:0] READ = 2'd0, WRITE = 2'd1;
    localparam integer APERTURE_BITS = GUARD_ADDR_BITS + 6;
    localparam integer BOUND_BITS =
        (AXI_ADDR_BITS > APERTURE_BITS ? AXI_ADDR_BITS : APERTURE_BITS) + 1;
    localparam [BOUND_BITS-1:0] APERTURE_END = BOUND_BITS'(1) << APERTURE_BITS;

    if (DATA_BITS != 512 || AXI_ADDR_BITS < 6 || AXI_ADDR_BITS > 64
        || AXI_ID_BITS < 1 || GUARD_ADDR_BITS < 1 || GUARD_ADDR_BITS > 25 || GUARD_TAG_BITS < 1) begin : g_bad_geometry
        initial $fatal(1, "VX_hbm3e_axi_u64_guarded: unsupported AXI or guard geometry");
    end

    function automatic [1:0] classify_address(
        input logic [AXI_ADDR_BITS-1:0] byte_addr,
        input logic [7:0] length,
        input logic [2:0] size,
        input logic [1:0] burst,
        input logic locked
    );
        logic [BOUND_BITS-1:0] byte_end;
        // Natural alignment and a single 8-byte transfer exclude both a
        // bus-beat crossing and a 4-KiB crossing. Check the whole physical
        // span before any truncation to the guard's beat index.
        byte_end = BOUND_BITS'(byte_addr) + BOUND_BITS'(8);
        if (length != 0 || size != 3'd3 || burst != 2'b01 || locked || byte_addr[2:0] != 0)
            classify_address = SLVERR;
        else if (byte_end > APERTURE_END)
            classify_address = DECERR;
        else
            classify_address = OKAY;
    endfunction

    typedef enum logic [2:0] {W_IDLE, W_DATA, W_QUEUE, W_WAIT, W_RESPONSE} write_state_t;
    typedef enum logic [1:0] {R_IDLE, R_QUEUE, R_WAIT, R_RESPONSE} read_state_t;
    write_state_t write_state_q;
    read_state_t read_state_q;

    reg [AXI_ID_BITS-1:0] write_id_q, read_id_q;
    reg [GUARD_ADDR_BITS-1:0] write_beat_q, read_beat_q;
    reg [2:0] write_lane_q, read_lane_q;
    reg [8:0] write_remaining_q, read_remaining_q;
    reg [1:0] write_status_q, read_status_q;
    reg [DATA_BITS-1:0] read_data_q;

    // The sole W slot is available before AW as well as while draining a
    // rejected burst. In this AXI subset W has no ID/interleave, so a
    // captured early W belongs to the next accepted AW. After consuming a
    // legal W, the stored payload is frozen through its actual guard offer.
    reg w_buffer_valid_q, w_last_q;
    reg [DATA_BITS-1:0] w_data_q;
    reg [BEAT_BYTES-1:0] w_strobe_q;
    wire [BEAT_BYTES-1:0] addressed_strobes = BEAT_BYTES'(8'hff) << {write_lane_q, 3'b000};
    wire buffered_write_bad = !w_last_q || |(w_strobe_q & ~addressed_strobes);
    wire consume_w = !reset && write_state_q == W_DATA && w_buffer_valid_q;
    wire [1:0] aw_status = classify_address(s_awaddr, s_awlen, s_awsize, s_awburst, s_awlock);
    wire [1:0] ar_status = classify_address(s_araddr, s_arlen, s_arsize, s_arburst, s_arlock);

    assign s_awready = !reset && write_state_q == W_IDLE;
    assign s_wready = !reset && !w_buffer_valid_q && (write_state_q == W_IDLE || write_state_q == W_DATA);
    assign s_bvalid = !reset && write_state_q == W_RESPONSE;
    assign s_bid = write_id_q;
    assign s_bresp = write_status_q;
    assign s_arready = !reset && read_state_q == R_IDLE;
    assign s_rvalid = !reset && read_state_q == R_RESPONSE;
    assign s_rid = read_id_q;
    assign s_rdata = read_data_q;
    assign s_rlast = s_rvalid && read_remaining_q == 9'd1;
    assign s_rresp = read_status_q;

    wire aw_fire = s_awvalid && s_awready;
    wire w_fire = s_wvalid && s_wready;
    wire b_fire = s_bvalid && s_bready;
    wire ar_fire = s_arvalid && s_arready;
    wire r_fire = s_rvalid && s_rready;

    // One guard offer/debt. Choosing from registered requests cannot
    // depend on downstream READY; latch the selected direction through
    // stalls and prefer the opposite direction after actual admission.
    reg guard_offer_q, offered_write_q, prefer_write_q;
    reg guard_owed_q, owner_write_q, guard_suspect_q, protocol_fault_q;
    reg [GUARD_TAG_BITS-1:0] next_tag_q, owner_tag_q;
    wire read_waiting = read_state_q == R_QUEUE;
    wire write_waiting = write_state_q == W_QUEUE;
    wire choose_offer = !reset && !guard_offer_q && !guard_owed_q && (read_waiting || write_waiting);
    wire choose_write = write_waiting && (!read_waiting || prefer_write_q);
    assign guard_req_valid = !reset && guard_offer_q;
    assign guard_req_op = guard_req_valid && offered_write_q ? WRITE : READ;
    assign guard_req_beat = guard_req_valid ? (offered_write_q ? write_beat_q : read_beat_q) : '0;
    assign guard_req_tag = guard_req_valid ? next_tag_q : '0;
    // The byte enables select the original lane. The guard alone merges
    // enabled bytes; inactive bytes of the preserved AXI WDATA are ignored.
    assign guard_req_data = guard_req_valid && offered_write_q ? w_data_q : '0;
    assign guard_req_strobe = guard_req_valid && offered_write_q ? w_strobe_q : '0;
    wire guard_req_fire = guard_req_valid && guard_req_ready;

    // The shared guard's client result is registered. A reply before or
    // on the admission edge cannot satisfy the new debt. Drain unrelated
    // replies, recording a fault; if a real operation is owed, a foreign
    // reply poisons it but cannot settle it. Fixed-width tags do not give
    // replay protection after wrap. Reset must flush both ends and media.
    assign guard_rsp_ready = !reset;
    wire guard_rsp_fire = guard_rsp_valid && guard_rsp_ready;
    wire guard_terminal = guard_rsp_fire && guard_owed_q && guard_rsp_tag == owner_tag_q
                       && guard_rsp_op == (owner_write_q ? WRITE : READ);
    wire guard_foreign = guard_rsp_fire && !guard_terminal;
    // In the unchanged guard, write and failed read results carry zero
    // data. Exact op/tag with a bad payload retires only as a protocol
    // error (identity relies on the dedicated guard contract, not an epoch).
    wire impossible_payload = guard_terminal && (owner_write_q || guard_rsp_error) && (|guard_rsp_data);
    wire guard_failed = guard_rsp_error || guard_suspect_q || impossible_payload;
    assign axi_protocol_fault = protocol_fault_q;

    function automatic [DATA_BITS-1:0] addressed_word(
        input logic [DATA_BITS-1:0] data,
        input logic [2:0] lane
    );
        // Byte lane is relative to the 512-bit beat on AXI. Do not
        // right-justify active bytes or leak the other seven read lanes.
        logic [8:0] offset;
        offset = {lane, 6'b0};
        addressed_word = '0;
        addressed_word[offset +: 64] = data[offset +: 64];
    endfunction

    always_ff @(posedge clk) begin
        if (reset) begin
            write_state_q <= W_IDLE;
            write_id_q <= '0;
            write_beat_q <= '0;
            write_lane_q <= '0;
            write_remaining_q <= '0;
            write_status_q <= OKAY;
            w_buffer_valid_q <= 0;
            w_last_q <= 0;
            w_data_q <= '0;
            w_strobe_q <= '0;
        end else begin
            if (w_fire) begin
                w_buffer_valid_q <= 1;
                w_last_q <= s_wlast;
                w_data_q <= s_wdata;
                w_strobe_q <= s_wstrb;
            end
            case (write_state_q)
                W_IDLE: if (aw_fire) begin
                    write_id_q <= s_awid;
                    write_beat_q <= aw_status == OKAY ? GUARD_ADDR_BITS'(s_awaddr >> 6) : '0;
                    write_lane_q <= s_awaddr[5:3];
                    write_remaining_q <= {1'b0, s_awlen} + 9'd1;
                    write_status_q <= aw_status;
                    write_state_q <= W_DATA;
                end
                W_DATA: if (consume_w) begin
                    w_buffer_valid_q <= 0;
                    write_remaining_q <= write_remaining_q - 9'd1;
                    // Even an early WLAST cannot finish an unsupported
                    // burst. Consume exactly the count declared by AW.
                    if (write_remaining_q == 9'd1) begin
                        if (write_status_q != OKAY) begin
                            write_state_q <= W_RESPONSE;
                        end else if (buffered_write_bad) begin
                            write_status_q <= SLVERR;
                            write_state_q <= W_RESPONSE;
                        end else if (w_strobe_q == 0) begin
                            write_state_q <= W_RESPONSE;
                        end else begin
                            write_state_q <= W_QUEUE;
                        end
                    end
                end
                W_QUEUE: if (guard_req_fire && offered_write_q)
                    write_state_q <= W_WAIT;
                W_WAIT: if (guard_terminal && owner_write_q) begin
                    write_status_q <= guard_failed ? SLVERR : OKAY;
                    write_state_q <= W_RESPONSE;
                end
                W_RESPONSE: if (b_fire)
                    write_state_q <= W_IDLE;
                default: write_state_q <= W_IDLE;
            endcase
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            read_state_q <= R_IDLE;
            read_id_q <= '0;
            read_beat_q <= '0;
            read_lane_q <= '0;
            read_remaining_q <= '0;
            read_status_q <= OKAY;
            read_data_q <= '0;
        end else begin
            case (read_state_q)
                R_IDLE: if (ar_fire) begin
                    read_id_q <= s_arid;
                    read_beat_q <= ar_status == OKAY ? GUARD_ADDR_BITS'(s_araddr >> 6) : '0;
                    read_lane_q <= s_araddr[5:3];
                    read_remaining_q <= {1'b0, s_arlen} + 9'd1;
                    read_status_q <= ar_status;
                    read_data_q <= '0;
                    read_state_q <= ar_status == OKAY ? R_QUEUE : R_RESPONSE;
                end
                R_QUEUE: if (guard_req_fire && !offered_write_q)
                    read_state_q <= R_WAIT;
                R_WAIT: if (guard_terminal && !owner_write_q) begin
                    read_status_q <= guard_failed ? SLVERR : OKAY;
                    read_data_q <= guard_failed ? '0 : addressed_word(guard_rsp_data, read_lane_q);
                    read_state_q <= R_RESPONSE;
                end
                R_RESPONSE: if (r_fire) begin
                    read_remaining_q <= read_remaining_q - 9'd1;
                    if (read_remaining_q == 9'd1)
                        read_state_q <= R_IDLE;
                end
                default: read_state_q <= R_IDLE;
            endcase
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            guard_offer_q <= 0;
            offered_write_q <= 0;
            prefer_write_q <= 0;
            guard_owed_q <= 0;
            owner_write_q <= 0;
            guard_suspect_q <= 0;
            protocol_fault_q <= 0;
            next_tag_q <= '0;
            owner_tag_q <= '0;
        end else begin
            if (guard_foreign || impossible_payload)
                protocol_fault_q <= 1;
            if (choose_offer) begin
                guard_offer_q <= 1;
                offered_write_q <= choose_write;
                guard_suspect_q <= guard_foreign;
            end else if (guard_req_fire) begin
                guard_offer_q <= 0;
                guard_owed_q <= 1;
                owner_write_q <= offered_write_q;
                owner_tag_q <= next_tag_q;
                next_tag_q <= next_tag_q + GUARD_TAG_BITS'(1);
                prefer_write_q <= !offered_write_q;
                guard_suspect_q <= guard_suspect_q || guard_foreign;
            end else if (guard_terminal) begin
                guard_owed_q <= 0;
                guard_suspect_q <= 0;
            end else if (guard_foreign && (guard_offer_q || guard_owed_q)) begin
                guard_suspect_q <= 1;
            end
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && !guard_req_ready |=> guard_req_valid
        && $stable({guard_req_op, guard_req_beat, guard_req_tag, guard_req_data, guard_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && offered_write_q |-> write_waiting && (|guard_req_strobe)
        && ((guard_req_strobe & ~addressed_strobes) == 0));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && !offered_write_q |-> read_waiting && guard_req_strobe == 0);
    assert property (@(posedge clk) disable iff (reset)
        guard_req_fire |-> !guard_owed_q);
    assert property (@(posedge clk) disable iff (reset)
        guard_owed_q && !guard_terminal |=> guard_owed_q && $stable({owner_write_q, owner_tag_q}));
    assert property (@(posedge clk) disable iff (reset)
        guard_terminal |-> (owner_write_q ? write_state_q == W_WAIT : read_state_q == R_WAIT));
    assert property (@(posedge clk) disable iff (reset)
        guard_foreign && (guard_offer_q || guard_owed_q || choose_offer) |=> guard_suspect_q);
    assert property (@(posedge clk) disable iff (reset)
        consume_w |-> write_remaining_q != 0);
    assert property (@(posedge clk) disable iff (reset)
        s_bvalid && !s_bready |=> s_bvalid && $stable({s_bid, s_bresp}));
    assert property (@(posedge clk) disable iff (reset)
        s_rvalid && !s_rready |=> s_rvalid && $stable({s_rid, s_rdata, s_rresp, s_rlast}));
`endif
endmodule
