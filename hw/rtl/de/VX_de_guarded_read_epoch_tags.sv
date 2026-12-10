// SPDX-License-Identifier: Apache-2.0
// Two guarded read lanes with a non-repeating lower tag namespace per
// coordinated reset. Internal reader tags remain untouched at the boundary.
// No lower reply is attributable until its lower request has been accepted.
module VX_de_guarded_read_epoch_tags #(
    parameter int ADDR_BITS = 25,
    parameter int TAG_BITS = 8,
    parameter int DATA_BITS = 512
) (
    input  wire clk,
    input  wire reset,
    input  wire allow_fault_drain,
    input  wire [1:0] read_valid,
    output wire [1:0] read_ready,
    input  wire [1:0][ADDR_BITS-1:0] read_addr,
    input  wire [1:0][TAG_BITS-1:0] read_tag,
    output wire [1:0] read_reply_valid,
    input  wire [1:0] read_reply_ready,
    output wire [1:0][TAG_BITS-1:0] read_reply_tag,
    output wire [1:0][DATA_BITS-1:0] read_reply_data,
    output wire [1:0] read_reply_corrected,
    output wire [1:0] read_reply_error,
    output wire [1:0] guard_valid,
    input  wire [1:0] guard_ready,
    output wire [1:0][ADDR_BITS-1:0] guard_addr,
    output wire [1:0][TAG_BITS-1:0] guard_tag,
    input  wire [1:0] guard_reply_valid,
    output wire [1:0] guard_reply_ready,
    input  wire [1:0][1:0] guard_reply_op,
    input  wire [1:0][TAG_BITS-1:0] guard_reply_tag,
    input  wire [1:0][DATA_BITS-1:0] guard_reply_data,
    input  wire [1:0] guard_reply_corrected,
    input  wire [1:0] guard_reply_error,
    output wire all_drained,
    output wire [1:0] exhausted,
    output wire [1:0][TAG_BITS-1:0] tags_available,
    output wire protocol_fault
);
    if (ADDR_BITS <= 0 || TAG_BITS < 2 || DATA_BITS <= 0) begin : g_invalid
        initial $fatal(1, "invalid guarded read tag geometry");
    end

    localparam int SEQUENCE_BITS = TAG_BITS > 1 ? TAG_BITS-1 : 1;
    localparam logic [1:0] READ = 2'd0;
    typedef enum logic [1:0] {EMPTY, OFFER, WAIT_REPLY, HOLD_REPLY} phase_t;
    wire live = reset === 1'b0;
    wire [1:0] lane_empty, foreign_reply, bad_admission;
    logic fault_q;
    wire may_finish_booked = !fault_q || (allow_fault_drain === 1'b1);
    wire fresh_allowed = live && may_finish_booked && foreign_reply == 2'b00 && bad_admission == 2'b00;
    assign protocol_fault = live && (fault_q || foreign_reply != 2'b00 || bad_admission != 2'b00);
    assign all_drained = live && (&lane_empty);
    assign guard_reply_ready = {2{live}};

    function automatic bit known(input logic reduction);
        return (reduction === 1'b0) || (reduction === 1'b1);
    endfunction

    always_ff @(posedge clk) begin
        if (reset)
            fault_q <= 1'b0;
        else if (|foreign_reply || |bad_admission)
            fault_q <= 1'b1;
    end

    for (genvar lane=0; lane<2; ++lane) begin : g_lane
        localparam logic LANE_BIT = lane == 1;
        phase_t phase_q;
        logic [SEQUENCE_BITS-1:0] sequence_q;
        logic exhausted_q;
        logic [ADDR_BITS-1:0] addr_q;
        logic [TAG_BITS-1:0] local_tag_q, booked_tag_q;
        logic [DATA_BITS-1:0] data_q;
        logic corrected_q, error_q;

        assign lane_empty[lane] = phase_q == EMPTY;
        assign exhausted[lane] = live && exhausted_q;
        localparam logic [TAG_BITS-1:0] CAPACITY = TAG_BITS'(1) << SEQUENCE_BITS;
        assign tags_available[lane] = live && !exhausted_q ? CAPACITY - TAG_BITS'(sequence_q) : '0;
        wire legal_read = known(^{read_addr[lane],read_tag[lane]});
        assign read_ready[lane] = fresh_allowed && lane_empty[lane] && !exhausted_q && legal_read;
        assign bad_admission[lane] = live && may_finish_booked && lane_empty[lane] && !exhausted_q &&
                                     ((read_valid[lane] !== 1'b0) &&
                                      ((read_valid[lane] !== 1'b1) || !legal_read));
        wire read_take = (read_valid[lane] === 1'b1) && read_ready[lane];

        assign guard_valid[lane] = live && phase_q == OFFER;
        assign guard_addr[lane] = guard_valid[lane] ? addr_q : '0;
        assign guard_tag[lane] = guard_valid[lane] ? booked_tag_q : '0;
        wire guard_take = guard_valid[lane] && (guard_ready[lane] === 1'b1);

        wire reply_head = live && (guard_reply_valid[lane] !== 1'b0);
        wire good_bits = known(^{guard_reply_corrected[lane],guard_reply_error[lane]})
            && !(guard_reply_corrected[lane] && guard_reply_error[lane])
            && (guard_reply_error[lane] ? (guard_reply_data[lane] === '0)
                                       : known(^guard_reply_data[lane]));
        wire matching_reply = reply_head && (guard_reply_valid[lane] === 1'b1) &&
            phase_q == WAIT_REPLY && (guard_reply_op[lane] === READ) &&
            (guard_reply_tag[lane] === booked_tag_q) && good_bits;
        assign foreign_reply[lane] = reply_head && !matching_reply;

        assign read_reply_valid[lane] = live && phase_q == HOLD_REPLY;
        assign read_reply_tag[lane] = read_reply_valid[lane] ? local_tag_q : '0;
        assign read_reply_data[lane] = read_reply_valid[lane] ? data_q : '0;
        assign read_reply_corrected[lane] = read_reply_valid[lane] && corrected_q;
        assign read_reply_error[lane] = read_reply_valid[lane] && error_q;
        wire reply_take = read_reply_valid[lane] && (read_reply_ready[lane] === 1'b1);

        always_ff @(posedge clk) begin
            if (reset) begin
                phase_q <= EMPTY;
                {sequence_q,exhausted_q,addr_q,local_tag_q,booked_tag_q,data_q,corrected_q,error_q} <= '0;
            end else begin
                case (phase_q)
                    EMPTY: if (read_take) begin
                        phase_q <= OFFER;
                        addr_q <= read_addr[lane];
                        local_tag_q <= read_tag[lane];
                        booked_tag_q <= TAG_BITS'({LANE_BIT,sequence_q});
                        if (&sequence_q)
                            exhausted_q <= 1'b1;
                        else
                            sequence_q <= sequence_q + SEQUENCE_BITS'(1);
                    end
                    OFFER: if (guard_take) phase_q <= WAIT_REPLY;
                    WAIT_REPLY: if (matching_reply) begin
                        phase_q <= HOLD_REPLY;
                        data_q <= guard_reply_error[lane] ? '0 : guard_reply_data[lane];
                        corrected_q <= guard_reply_corrected[lane];
                        error_q <= guard_reply_error[lane];
                    end
                    HOLD_REPLY: if (reply_take) begin
                        phase_q <= EMPTY;
                        {addr_q,local_tag_q,booked_tag_q,data_q,corrected_q,error_q} <= '0;
                    end
                    default: phase_q <= EMPTY;
                endcase
            end
        end

`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset)
            guard_valid[lane] && !guard_ready[lane]
            |=> guard_valid[lane] && $stable({guard_addr[lane],guard_tag[lane]}));
        assert property (@(posedge clk) disable iff (reset)
            read_reply_valid[lane] && !read_reply_ready[lane]
            |=> read_reply_valid[lane] && $stable({read_reply_tag[lane],read_reply_data[lane],
                                                  read_reply_corrected[lane],read_reply_error[lane]}));
        assert property (@(posedge clk) disable iff (reset)
            matching_reply |-> phase_q == WAIT_REPLY && guard_reply_ready[lane]);
        assert property (@(posedge clk) disable iff (reset)
            exhausted_q |=> exhausted_q && !read_ready[lane]);
`endif
    end
endmodule
