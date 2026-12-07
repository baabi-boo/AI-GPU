// SPDX-License-Identifier: Apache-2.0
module tb_noc_collective_framing;
    import VX_noc_pkg::*;
    import VX_l2_moesi_pkg::*;

    logic clk = 0;
    logic reset = 1;
    logic cfg_valid = 0;
    noc_flit_t in_flit = '0;
    logic in_ready, coll_out_valid;
    noc_flit_t coll_out_flit;
    logic [7:0] group_active, group_err, group_timeout;
    logic [31:0] reductions, completions;
    int checks_passed = 0;

    VX_noc_coll_tree_engine #(.MESH_X(2), .MESH_Y(2)) dut (
        .clk(clk), .reset(reset), .die_id(1'b0),
        .cfg_valid(cfg_valid), .cfg_group_id(3'd6), .cfg_coll_op(2'd0),
        .cfg_red_op(2'd0), .cfg_dtype(L2_DTYPE_INT32),
        .cfg_child_mask(NOC_MAX_NODES'(2)), .cfg_member_mask('0),
        .cfg_parent_coord('0), .cfg_is_root(1'b1), .cfg_scatter_slice('0),
        .cfg_tree_depth('0), .cfg_timeout_cycles(16'd8),
        .local_contrib_valid(1'b0), .local_contrib_group_id('0), .local_contrib_payload('0),
        .in_flit(in_flit), .in_ready(in_ready), .coll_out_valid(coll_out_valid),
        .coll_out_flit(coll_out_flit), .coll_out_ready(1'b0),
        .group_active_out(group_active), .group_done_pulse_out(),
        .group_err_out(group_err), .group_timeout_out(group_timeout), .group_age_out(),
        .coll_ops_done_out(completions), .coll_flits_reduced_out(reductions),
        .coll_barriers_done_out(), .coll_timeouts_out(), .coll_op_hist_out(),
        .coll_nan_events_out(), .coll_ecc_errors_out()
    );

    task automatic cycle;
        #1 clk = 1;
        #1 clk = 0;
        #1;
    endtask

    task automatic check(input logic good, input string label);
        if (!good) $fatal(1, "%s", label);
        ++checks_passed;
    endtask

    task automatic send(input noc_flit_type_e frame, input logic [63:0] word0);
        in_flit = '0;
        in_flit.valid = 1;
        in_flit.hdr.flit_type = frame;
        in_flit.hdr.vn = VN_REQ;
        in_flit.hdr.coh_op = NOC_COH_OP_W'(COH_REQ_TENSOR_RED);
        in_flit.hdr.src = noc_node_id_to_coord(NOC_NODE_ID_W'(1), 2);
        in_flit.hdr.pkt_id = 8'd6;
        in_flit.payload[63:0] = word0;
        in_flit.data_ecc = noc_secded8_parity(word0);
        cycle();
        check(in_ready, "ingress was not ready");
        in_flit = '0;
    endtask

    initial begin
        cycle();
        reset = 0;

        send(FLIT_HEAD, 64'h1234);
        send(FLIT_TAIL, 64'h5678);
        repeat (12) cycle();
        check(reductions == 0 && group_active == '0 && !coll_out_valid,
              "two-flit cache tensor request created a phantom collective");
        check(group_err == '0 && group_timeout == '0,
              "two-flit cache tensor request raised a collective fault");

        cfg_valid = 1;
        cycle();
        cfg_valid = 0;
        check(group_active[6], "configuration did not arm group 6");
        send(FLIT_HEAD, 64'h1234);
        send(FLIT_TAIL, 64'h5678);
        check(group_active[6] && reductions == 0 && !coll_out_valid,
              "cache packet consumed the configured group's child slot");
        send(FLIT_HEAD_TAIL, 64'h89ab_cdef);
        cycle();
        check(coll_out_valid && coll_out_flit.payload[63:0] == 64'h89ab_cdef,
              "one-flit collective contribution did not reach the broadcast");
        check(coll_out_flit.hdr.flit_type == FLIT_HEAD_TAIL && reductions == 1 &&
              completions == 1 && group_timeout == '0 && group_err == '0,
              "legitimate collective failed or counted a cache flit");

        $display("CHECKS_PASSED=%0d CHECKS_FAILED=0 SVA_FAILURES=0", checks_passed);
        $finish;
    end
endmodule
