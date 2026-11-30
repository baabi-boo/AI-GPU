// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_flit_framer #(
    parameter int FLUSH_IDLE_CYCLES = 1
) (
    input  logic                              clk,
    input  logic                              reset,
    input  logic                              link_up,
    input  logic                              link_reset,
    // Incoming FDI slot stream
    input  logic                              slot_valid,
    output logic                              slot_ready,
    input  VX_ucie_pkg::ucie_fdi_flit_t       slot_in,
    input  VX_ucie_pkg::ucie_proto_e          proto_in,
    // Link-layer header control inputs (sequence, ACK/NAK, credit return)
    input  logic [VX_ucie_pkg::UCIE_SEQ_W-1:0] next_seq_num,
    input  logic [VX_ucie_pkg::UCIE_SEQ_W-1:0] local_ack_seq,
    input  logic                              piggy_ack_valid,
    output logic                              piggy_ack_consumed,
    input  logic [VX_ucie_pkg::UCIE_CREDIT_VCS-1:0][3:0] hdr_cred_ret_vec,
    output logic                              hdr_cred_ret_ack,
    // Standalone ACK/NAK/Credit control flit trigger
    input  logic                              ctrl_flit_valid,
    output logic                              ctrl_flit_ready,
    input  logic                              ctrl_flit_is_nak,
    input  logic [VX_ucie_pkg::UCIE_SEQ_W-1:0] ctrl_flit_seq,
    input  logic                              credit_ret_urgent,
    // Framed 256B flit output toward CRC generator & replay buffer
    output logic                              flit_out_valid,
    input  logic                              flit_out_ready,
    output VX_ucie_pkg::ucie_flit_256b_t      flit_out,
    output logic                              flit_is_data_out,
    output logic [31:0]                       flits_framed_out
);
    import VX_ucie_pkg::*;

    // Pack 70-bit FDI metadata per payload slot into slots[3]
    // [2:0] slot_type, [4:3] vc_id, [5] src_die, [6] dst_die,
    // [14:7] txn_id, [62:15] addr, [67:63] coh_op, [68] poison, [69] valid
    localparam int META_BITS = 70;

    function automatic logic [META_BITS-1:0] pack_slot_meta(
        input ucie_fdi_flit_t f
    );
        logic fdi_meta_inv;
        fdi_meta_inv = &{1'b0, f.valid, f.payload};
        return {
            !fdi_meta_inv,
            f.poison,
            f.coh_op,
            f.addr,
            f.txn_id,
            f.dst_die,
            f.src_die,
            f.vc_id,
            f.slot_type
        };
    endfunction

    logic [UCIE_SLOT_BITS-1:0]      acc_payload_q [3];
    logic [META_BITS-1:0]           acc_meta_q    [3];
    logic [2:0]                     acc_types_q   [3];
    logic [1:0]                     acc_cnt_q;
    ucie_proto_e                    acc_proto_q;
    logic [3:0]                     idle_cnt_q;
    logic [31:0]                    framed_cnt_q;

    logic [UCIE_SEQ_W-1:0]          framer_seq_q;
    logic                           out_valid_q;
    ucie_flit_256b_t                out_flit_q;
    logic                           out_is_data_q;

    logic                           can_accept_slot_w;
    logic                           do_accept_slot_w;
    logic                           flush_due_w;
    logic                           emit_data_flit_w;
    logic                           emit_ctrl_flit_w;
    logic                           consume_out_w;

    assign consume_out_w     = out_valid_q && flit_out_ready;
    assign can_accept_slot_w = link_up && (acc_cnt_q < 2'd3) && (!out_valid_q || flit_out_ready || (acc_cnt_q < 2'd2));
    assign slot_ready        = can_accept_slot_w;
    assign do_accept_slot_w  = slot_valid && slot_ready && slot_in.valid;

    // Immediate single-slot low-latency flush if no back-to-back slot arrives,
    // or immediately when 3 payload slots (full 256B flit) are packed.
    assign flush_due_w      = (acc_cnt_q != 2'd0) && !do_accept_slot_w &&
                              ((FLUSH_IDLE_CYCLES <= 1) ? 1'b1 : (idle_cnt_q >= 4'(FLUSH_IDLE_CYCLES - 1)));
    assign emit_data_flit_w = (!out_valid_q || consume_out_w) &&
                              ((acc_cnt_q == 2'd3) ||
                               ((acc_cnt_q == 2'd2) && do_accept_slot_w) ||
                               flush_due_w);

    // Emit standalone control flit (ACK/NAK/urgent credit return) when no data flit is emitting
    logic want_credit_ctrl_w;
    assign want_credit_ctrl_w = credit_ret_urgent && !do_accept_slot_w && (acc_cnt_q == 2'd0);
    assign emit_ctrl_flit_w   = link_up && (!out_valid_q || consume_out_w) && !emit_data_flit_w &&
                                (ctrl_flit_valid || want_credit_ctrl_w);
    assign ctrl_flit_ready    = emit_ctrl_flit_w && ctrl_flit_valid;

    assign piggy_ack_consumed = emit_data_flit_w && piggy_ack_valid;
    assign hdr_cred_ret_ack   = emit_data_flit_w || emit_ctrl_flit_w;
    `UNUSED_VAR (next_seq_num)

    assign flit_out_valid   = out_valid_q;
    assign flit_out         = out_flit_q;
    assign flit_is_data_out = out_is_data_q;
    assign flits_framed_out = framed_cnt_q;

    always_ff @(posedge clk) begin
        if (reset || link_reset) begin
            for (int i = 0; i < 3; ++i) begin
                acc_payload_q[i] <= '0;
                acc_meta_q[i]    <= '0;
                acc_types_q[i]   <= 3'd0;
            end
            acc_cnt_q     <= 2'd0;
            acc_proto_q   <= UCIE_PROTO_CXL_CACHE;
            idle_cnt_q    <= 4'd0;
            framed_cnt_q  <= 32'd0;
            framer_seq_q  <= 8'd0;
            out_valid_q   <= 1'b0;
            out_flit_q    <= '0;
            out_is_data_q <= 1'b0;
        end else begin
            if (consume_out_w && !emit_data_flit_w && !emit_ctrl_flit_w) begin
                out_valid_q <= 1'b0;
            end

            if (emit_data_flit_w) begin
                ucie_flit_256b_t           f;
                logic [UCIE_SLOT_BITS-1:0] p0, p1, p2, p3;
                logic [META_BITS-1:0]      m0, m1, m2;
                logic [2:0]                t0, t1, t2;
                logic [3:0]                vmask;

                p0 = acc_payload_q[0];
                p1 = acc_payload_q[1];
                p2 = acc_payload_q[2];
                m0 = acc_meta_q[0];
                m1 = acc_meta_q[1];
                m2 = acc_meta_q[2];
                t0 = acc_types_q[0];
                t1 = acc_types_q[1];
                t2 = acc_types_q[2];

                if ((acc_cnt_q == 2'd2) && do_accept_slot_w) begin
                    p2 = slot_in.payload;
                    m2 = pack_slot_meta(slot_in);
                    t2 = slot_in.slot_type;
                    vmask = 4'b1111;
                end else if (acc_cnt_q == 2'd3) begin
                    vmask = 4'b1111;
                end else if (acc_cnt_q == 2'd2) begin
                    p2 = '0;
                    m2 = '0;
                    t2 = 3'd0;
                    vmask = 4'b1011;
                end else begin
                    p1 = '0;
                    p2 = '0;
                    m1 = '0;
                    m2 = '0;
                    t1 = 3'd0;
                    t2 = 3'd0;
                    vmask = 4'b1001;
                end

                f                     = '0;
                f.valid               = 1'b1;
                f.hdr.proto           = (acc_cnt_q == 2'd0) ? proto_in : acc_proto_q;
                f.hdr.seq_num         = framer_seq_q;
                f.hdr.ack_seq         = local_ack_seq;
                f.hdr.ack_valid       = piggy_ack_valid;
                f.hdr.nak_valid       = 1'b0;
                f.hdr.slot_valid_mask = vmask;
                f.hdr.slot_types[0]   = t0;
                f.hdr.slot_types[1]   = t1;
                f.hdr.slot_types[2]   = t2;
                f.hdr.slot_types[3]   = 3'(UCIE_SLOT_CREDIT);
                f.hdr.credit_return   = hdr_cred_ret_vec;

                p3                    = '0;
                p3[META_BITS-1:0]     = m0;
                p3[2*META_BITS-1:META_BITS]     = m1;
                p3[3*META_BITS-1:2*META_BITS]   = m2;
                p3[254:236]           = {f.hdr.proto, f.hdr.slot_valid_mask, f.hdr.slot_types};

                f.slots[0]            = p0;
                f.slots[1]            = p1;
                f.slots[2]            = p2;
                f.slots[3]            = p3;

                out_flit_q            <= f;
                out_valid_q           <= 1'b1;
                out_is_data_q         <= 1'b1;
                framed_cnt_q          <= framed_cnt_q + 32'd1;
                framer_seq_q          <= framer_seq_q + 8'd1;

                // Reset or seed accumulator if a 3rd slot wasn't consumed above
                if ((acc_cnt_q == 2'd3) && do_accept_slot_w) begin
                    acc_payload_q[0] <= slot_in.payload;
                    acc_meta_q[0]    <= pack_slot_meta(slot_in);
                    acc_types_q[0]   <= slot_in.slot_type;
                    acc_proto_q      <= proto_in;
                    acc_cnt_q        <= 2'd1;
                    idle_cnt_q       <= 4'd0;
                end else begin
                    acc_cnt_q        <= 2'd0;
                    idle_cnt_q       <= 4'd0;
                end
            end else begin
                if (do_accept_slot_w) begin
                    acc_payload_q[acc_cnt_q] <= slot_in.payload;
                    acc_meta_q[acc_cnt_q]    <= pack_slot_meta(slot_in);
                    acc_types_q[acc_cnt_q]   <= slot_in.slot_type;
                    if (acc_cnt_q == 2'd0) begin
                        acc_proto_q <= proto_in;
                    end
                    acc_cnt_q  <= acc_cnt_q + 2'd1;
                    idle_cnt_q <= 4'd0;
                end else if (acc_cnt_q != 2'd0) begin
                    idle_cnt_q <= idle_cnt_q + 4'd1;
                end

                if (emit_ctrl_flit_w) begin
                    ucie_flit_256b_t cf;
                    cf                   = '0;
                    cf.valid             = 1'b1;
                    cf.hdr.proto         = UCIE_PROTO_MGMT;
                    cf.hdr.seq_num       = 8'd0;
                    cf.hdr.ack_seq       = ctrl_flit_valid ? ctrl_flit_seq : local_ack_seq;
                    cf.hdr.ack_valid     = ctrl_flit_valid ? !ctrl_flit_is_nak : 1'b1;
                    cf.hdr.nak_valid     = ctrl_flit_valid && ctrl_flit_is_nak;
                    cf.hdr.credit_return = hdr_cred_ret_vec;
                    out_flit_q           <= cf;
                    out_valid_q          <= 1'b1;
                    out_is_data_q        <= 1'b0;
                    framed_cnt_q         <= framed_cnt_q + 32'd1;
                end
            end
        end
    end

endmodule
