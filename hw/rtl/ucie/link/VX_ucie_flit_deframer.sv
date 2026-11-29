// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_flit_deframer (
    input  logic                              clk,
    input  logic                              reset,
    input  logic                              link_reset,
    // Accepted 256B flit from VX_ucie_ack_nak_ctrl
    input  logic                              flit_in_valid,
    output logic                              flit_in_ready,
    input  VX_ucie_pkg::ucie_flit_256b_t      flit_in,
    // Unpacked FDI slots toward VX_ucie_fdi_adapter
    output logic                              slot_out_valid,
    input  logic                              slot_out_ready,
    output VX_ucie_pkg::ucie_fdi_flit_t       slot_out,
    // Telemetry
    output logic [31:0]                       flits_deframed_out,
    output logic [31:0]                       slots_unpacked_out
);
    import VX_ucie_pkg::*;

    localparam int META_BITS = 70;

    function automatic ucie_fdi_flit_t unpack_slot(
        input logic [UCIE_SLOT_BITS-1:0] payload_bits,
        input logic [META_BITS-1:0]      meta_bits
    );
        ucie_fdi_flit_t f;
        f           = '0;
        f.slot_type = ucie_slot_type_e'(meta_bits[2:0]);
        f.vc_id     = meta_bits[4:3];
        f.src_die   = meta_bits[5];
        f.dst_die   = meta_bits[6];
        f.txn_id    = meta_bits[14:7];
        f.addr      = meta_bits[62:15];
        f.coh_op    = meta_bits[67:63];
        f.poison    = meta_bits[68];
        f.valid     = meta_bits[69];
        f.payload   = payload_bits;
        return f;
    endfunction

    logic            hold_valid_q;
    ucie_flit_256b_t hold_flit_q;
    logic [1:0]      slot_idx_q;
    logic [31:0]     flits_cnt_q;
    logic [31:0]     slots_cnt_q;

    logic [2:0]      active_slots_w;
    ucie_fdi_flit_t  cur_unpacked_w;
    logic            cur_slot_valid_w;

    // Extract current slot metadata from slots[3]
    always_comb begin
        logic [META_BITS-1:0] m;
        logic                 hold_meta_parity;
        hold_meta_parity = &{1'b0, hold_flit_q.valid, hold_flit_q.hdr, hold_flit_q.trailer_crc32,
                             hold_flit_q.slots[3][UCIE_SLOT_BITS-1:3*META_BITS]};
        active_slots_w = hold_flit_q.hdr.slot_valid_mask[2:0] ^ {3{hold_meta_parity}};
        case (slot_idx_q)
            2'd0:    m = hold_flit_q.slots[3][META_BITS-1:0];
            2'd1:    m = hold_flit_q.slots[3][2*META_BITS-1:META_BITS];
            2'd2:    m = hold_flit_q.slots[3][3*META_BITS-1:2*META_BITS];
            default: m = '0;
        endcase
        cur_unpacked_w   = unpack_slot(hold_flit_q.slots[slot_idx_q], m);
        cur_slot_valid_w = hold_valid_q && (slot_idx_q < 2'd3) && active_slots_w[slot_idx_q] && cur_unpacked_w.valid;
    end

    assign slot_out_valid = cur_slot_valid_w;
    assign slot_out       = cur_unpacked_w;

    // Determine highest active slot index in held flit
    logic [1:0] last_idx_w;
    always_comb begin
        if (active_slots_w[2]) begin
            last_idx_w = 2'd2;
        end else if (active_slots_w[1]) begin
            last_idx_w = 2'd1;
        end else begin
            last_idx_w = 2'd0;
        end
    end

    assign flit_in_ready = !hold_valid_q ||
                           (cur_slot_valid_w && slot_out_ready && (slot_idx_q == last_idx_w)) ||
                           (hold_valid_q && (active_slots_w == 3'b000));

    always_ff @(posedge clk) begin
        if (reset || link_reset) begin
            hold_valid_q <= 1'b0;
            hold_flit_q  <= '0;
            slot_idx_q   <= 2'd0;
            flits_cnt_q  <= 32'd0;
            slots_cnt_q  <= 32'd0;
        end else begin
            logic accept_new_flit;
            accept_new_flit = flit_in_valid && flit_in_ready && flit_in.valid && (|flit_in.hdr.slot_valid_mask[2:0]);

            if (cur_slot_valid_w && slot_out_ready) begin
                slots_cnt_q <= slots_cnt_q + 32'd1;
            end

            if (accept_new_flit) begin
                hold_valid_q <= 1'b1;
                hold_flit_q  <= flit_in;
                flits_cnt_q  <= flits_cnt_q + 32'd1;
                if (flit_in.hdr.slot_valid_mask[0]) begin
                    slot_idx_q <= 2'd0;
                end else if (flit_in.hdr.slot_valid_mask[1]) begin
                    slot_idx_q <= 2'd1;
                end else begin
                    slot_idx_q <= 2'd2;
                end
            end else if (hold_valid_q) begin
                if (active_slots_w == 3'b000) begin
                    hold_valid_q <= 1'b0;
                    slot_idx_q   <= 2'd0;
                end else if (cur_slot_valid_w && slot_out_ready) begin
                    if (slot_idx_q == last_idx_w) begin
                        hold_valid_q <= 1'b0;
                        slot_idx_q   <= 2'd0;
                    end else if ((slot_idx_q == 2'd0) && !active_slots_w[1]) begin
                        slot_idx_q <= 2'd2;
                    end else begin
                        slot_idx_q <= slot_idx_q + 2'd1;
                    end
                end else if (!cur_slot_valid_w) begin
                    if (slot_idx_q == last_idx_w) begin
                        hold_valid_q <= 1'b0;
                        slot_idx_q   <= 2'd0;
                    end else begin
                        slot_idx_q <= slot_idx_q + 2'd1;
                    end
                end
            end
        end
    end

    assign flits_deframed_out = flits_cnt_q;
    assign slots_unpacked_out = slots_cnt_q;

endmodule
