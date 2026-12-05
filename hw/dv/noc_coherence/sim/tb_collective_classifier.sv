// SPDX-License-Identifier: Apache-2.0
// Exercise only public ports. Both the split transaction and the positive
// single-flit control come from real RTL encoders, not a copy of the classifier.
module tb_collective_classifier;
    import VX_noc_pkg::*;
    import VX_l2_moesi_pkg::*;

    localparam logic [2:0] GROUP = 3'd6;
    localparam logic [7:0] GBIT = 8'h40;
    localparam logic [NOC_FLIT_DATA_W-1:0] TREE_DATA =
        {8{64'hc01a_6117_5eed_ba5e}};

    logic clk, reset, use_bridge, ready, gen_local;
    logic cfg_valid, cfg_root;
    logic [1:0] cfg_op;
    logic [2:0] cfg_group;
    logic [15:0] children, limit;
    l2_coh_req_t request;
    logic request_ready;
    noc_flit_t encoded, direct, incoming, egress, native_up;
    logic vout;
    logic [7:0] active, done_pulse, faulty, timed_out;
    logic [7:0][15:0] age;
    logic [31:0] counted, completed, expirations;
    assign incoming = use_bridge ? encoded : direct;

    VX_noc_coh_bridge #(.MESH_X(2), .MESH_Y(2), .NODE_ID(1)) encoder (
        .clk, .reset, .die_id(1'b1), .dual_die_en(1'b1),
        .tx_req_in(request), .tx_req_ready(request_ready),
        .tx_req_flit_out(encoded), .tx_req_flit_ready(ready && use_bridge),
        .tx_snp_in('0), .tx_snp_ready(), .tx_snp_flit_out(), .tx_snp_flit_ready(1'b1),
        .tx_rsp_in('0), .tx_rsp_ready(), .tx_rsp_flit_out(), .tx_rsp_flit_ready(1'b1),
        .tx_dat_flit_out(), .tx_dat_flit_ready(1'b1),
        .rx_req_flit_in('0), .rx_req_flit_ready(), .rx_req_out(), .rx_req_out_ready(1'b1),
        .rx_snp_flit_in('0), .rx_snp_flit_ready(), .rx_snp_out(), .rx_snp_out_ready(1'b1),
        .rx_rsp_flit_in('0), .rx_rsp_flit_ready(), .rx_rsp_out(), .rx_rsp_out_ready(1'b1),
        .rx_dat_flit_in('0), .rx_dat_flit_ready(), .tx_pkt_cnt_out(), .rx_pkt_cnt_out(),
        .proto_err_out()
    );

    VX_noc_coll_tree_engine #(.MESH_X(2), .MESH_Y(2), .MAX_GROUPS(8), .NODE_ID(1)) dut (
        .clk, .reset, .die_id(1'b1),
        .cfg_valid, .cfg_group_id(cfg_group), .cfg_coll_op(cfg_op), .cfg_red_op(2'd0),
        .cfg_dtype(L2_DTYPE_INT32), .cfg_child_mask(children), .cfg_member_mask('0),
        .cfg_parent_coord('0), .cfg_is_root(cfg_root), .cfg_scatter_slice('0),
        .cfg_tree_depth('0), .cfg_timeout_cycles(limit),
        .local_contrib_valid(gen_local), .local_contrib_group_id(GROUP),
        .local_contrib_payload(TREE_DATA), .in_flit(incoming), .in_ready(ready),
        .coll_out_valid(vout), .coll_out_flit(egress), .coll_out_ready(1'b1),
        .group_active_out(active), .group_done_pulse_out(done_pulse),
        .group_err_out(faulty), .group_timeout_out(timed_out), .group_age_out(age),
        .coll_ops_done_out(completed), .coll_flits_reduced_out(counted),
        .coll_timeouts_out(expirations), .coll_barriers_done_out(), .coll_op_hist_out(),
        .coll_nan_events_out(), .coll_ecc_errors_out()
    );

    int checks, failures;

    task automatic check(input logic pred, input string label_text);
        checks++;
        if (pred !== 1'b1) begin
            failures++;
            $display("FAIL: %s", label_text);
        end else begin
            $display("PASS: %s", label_text);
        end
    endtask

    // Drive on low clock, sample only after the DUT's nonblocking updates.
    task automatic tick;
        #1; clk = 1; #1; clk = 0; #1;
    endtask

    task automatic fresh;
        reset = 1; cfg_valid = 0; cfg_group = 0; cfg_op = 0; cfg_root = 0;
        children = 0; limit = 0; gen_local = 0; request = '0; direct = '0;
        use_bridge = 0;
        tick(); reset = 0;
    endtask

    task automatic arm(input logic [2:0] g, input logic [1:0] op, input logic root,
                       input logic [15:0] expected, input logic [15:0] timeout_cycles);
        cfg_group = g; cfg_op = op; cfg_root = root; children = expected;
        limit = timeout_cycles; cfg_valid = 1;
        tick(); cfg_valid = 0;
    endtask

    // Two consecutive handshakes, no idle cycle inserted between the beats.
    task automatic split_request(input logic [7:0] expected_active);
        use_bridge = 1;
        request = '0; request.valid = 1; request.src_node = 1; request.src_die = 1;
        request.op = COH_REQ_TENSOR_RED; request.txn_id = {5'b0, GROUP};
        request.addr = 48'h4400; request.sector_mask = 2'b01;
        request.wdata = {8{64'hfa11_ba11_deda_cafe}}; #1;
        check(request_ready && encoded.valid && encoded.hdr.vn == VN_REQ &&
              encoded.hdr.flit_type == FLIT_HEAD && encoded.hdr.pkt_id == 8'd6 &&
              encoded.hdr.coh_op == COH_REQ_TENSOR_RED && !encoded.hdr.mcast_en,
              "bridge issued coherent tensor metadata HEAD");
        tick(); request.valid = 0; #1;
        check(active == expected_active && counted == 0 && !vout && done_pulse == 0,
              "HEAD alone did not allocate, count, emit, or complete");
        check(ready && encoded.valid && encoded.hdr.vn == VN_REQ &&
              encoded.hdr.flit_type == FLIT_TAIL && encoded.hdr.pkt_id == 8'd6 &&
              encoded.hdr.coh_op == COH_REQ_TENSOR_RED && !encoded.hdr.mcast_en &&
              encoded.payload == request.wdata, "bridge issued matching coherent data TAIL");
        tick(); use_bridge = 0; #1;
        check(active == expected_active && counted == 0 && !vout && done_pulse == 0 &&
              faulty == 0, "TAIL did not allocate, count, emit, fault, or complete");
    endtask

    initial begin
        clk = 0; checks = 0; failures = 0;

        // Generate a real, non-multicast single-flit upward tree contribution.
        fresh(); arm(GROUP, 2'd0, 0, 0, 0);
        gen_local = 1; tick(); gen_local = 0; tick();
        native_up = egress;
        check(vout && native_up.valid && native_up.hdr.vn == VN_REQ &&
              native_up.hdr.flit_type == FLIT_HEAD_TAIL && native_up.hdr.pkt_id == 8'd6 &&
              native_up.hdr.coh_op == COH_REQ_TENSOR_RED && !native_up.hdr.mcast_en &&
              native_up.payload == TREE_DATA, "tree encoder produced genuine upward HEAD_TAIL");

        // Same ID as the group in the failing dual-die trace; no context exists.
        fresh(); split_request('0); repeat (520) tick();
        check(active == 0 && counted == 0 && completed == 0 && timed_out == 0 &&
              faulty == 0 && expirations == 0,
              "idle group has no phantom work or timeout beyond default 512 cycles");

        // A configured root expects the very same source/ID. Split traffic must
        // neither satisfy the child mask nor contaminate the legitimate payload.
        fresh(); arm(GROUP, 2'd0, 1, 16'h0002, 16'd32);
        split_request(GBIT); tick();
        check(active == GBIT && counted == 0 && completed == 0 && !vout,
              "armed root still waits for its actual child");
        direct = native_up; tick(); direct = '0; tick();
        check(vout && egress.valid && egress.hdr.flit_type == FLIT_HEAD_TAIL &&
              egress.hdr.mcast_en && egress.hdr.pkt_id[7] &&
              egress.hdr.pkt_id[2:0] == GROUP && egress.hdr.mcast_mask == 16'h0002 &&
              egress.payload == TREE_DATA && done_pulse == GBIT && counted == 1 &&
              completed == 1 && timed_out == 0 && faulty == 0,
              "real child alone completes root and broadcasts exact payload");
        tick(); check(!vout && active == 0 && done_pulse == 0,
                      "completed root recycles without duplicate emission");

        // Native opcode recognition must not be changed to 'configured only'.
        fresh(); direct = native_up; tick(); direct = '0;
        check(active == GBIT && counted == 1 && !vout && faulty == 0,
              "native non-multicast HEAD_TAIL implicitly opens an idle group");
        tick(); check(vout && egress.valid && egress.payload == TREE_DATA &&
                      egress.hdr.flit_type == FLIT_HEAD_TAIL && !egress.hdr.mcast_en &&
                      egress.hdr.pkt_id == 8'd6, "implicit group forwards valid upstream frame");

        // The independently configured multicast arm is not the opcode arm.
        fresh(); direct = native_up; direct.hdr.mcast_en = 1; direct.hdr.pkt_id = 8'h83;
        direct.hdr.route_mode = ROUTE_MCAST_XY; direct.hdr.mcast_mask = 16'h0002;
        direct.hdr.coh_op = COH_REQ_GETS; direct.hdr.hdr_ecc = noc_hdr_ecc_calc(direct.hdr);
        tick(); check(counted == 0 && active == 0, "unarmed non-tensor multicast ignored");
        direct.valid = 0; arm(3'd3, 2'd1, 0, 0, 16'd16);
        direct.valid = 1; tick(); direct = '0;
        check(counted == 1 && completed == 1 && done_pulse == 8'h08 && !vout &&
              faulty == 0 && timed_out == 0, "armed broadcast leaf accepts multicast completion");

        // An actual, incomplete collective still raises its watchdog exactly once.
        fresh(); arm(3'd5, 2'd0, 1, 16'h0002, 16'd6);
        repeat (6) tick();
        check(active == 8'h20 && age[5] == 6 && timed_out == 0 && expirations == 0,
              "legitimate missing child: no premature timeout at configured limit");
        tick(); check(age[5] == 7 && timed_out == 8'h20 && expirations == 1 &&
                      completed == 0 && counted == 0, "legitimate missing child trips watchdog");
        repeat (16) tick();
        check(timed_out == 8'h20 && expirations == 1 && done_pulse == 0 && !vout,
              "watchdog remains sticky and is counted once");
        $display("collective_classifier: %0d checks, %0d failures", checks, failures);
        if (failures != 0) $fatal(1, "collective classifier regression");
        $finish;
    end
endmodule
