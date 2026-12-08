// SPDX-License-Identifier: Apache-2.0
//
// Isolated sequencing check with explicit modeled stock handshake pins.
// The mounted gate separately proves real downstream issue and ejection.
module tb_p137_pending_guard;
    import VX_l2_moesi_pkg::*;
    logic clk = 0, reset = 1;
    logic media_open = 0;
    logic [1:0] slice_parked = '0;
    l2_coh_req_t [1:0] core_req_in, soc_req_out;
    l2_coh_rsp_t [1:0] soc_rsp_in, core_rsp_out;
    logic [1:0] soc_req_ready, soc_rsp_ready, core_req_ready, core_rsp_ready;
    logic configuration_ok;
    logic [1:0] core_busy, core_protocol_fault;
    int unsigned checks = 0;

    VX_p2_clean_paired_buffer_core_guard dut (
        .clk, .reset, .configuration_ok,
        .core_req_in, .core_req_ready, .soc_req_out, .soc_req_ready,
        .soc_rsp_in, .soc_rsp_ready, .core_rsp_out, .core_rsp_ready,
        .core_busy, .core_protocol_fault, .media_open, .slice_parked
    );

    function automatic l2_coh_req_t rd(input logic [4:0] node, input logic [47:0] addr);
        l2_coh_req_t req;
        req = '0;
        req.valid = 1'b1;
        req.op = COH_REQ_GETS;
        req.src_node = node;
        req.addr = addr;
        req.txn_id = 8'ha4;
        req.mig_part_id = 3'd1;
        req.sector_mask = 2'b01;
        req.dtype = L2_DTYPE_INT32;
        req.amo_op = L2_AMO_NONE;
        return req;
    endfunction

    function automatic l2_coh_rsp_t paid(input logic [4:0] node, input logic [47:0] addr, input logic [7:0] id,
        input logic [1:0] mask, input logic [511:0] data);
        l2_coh_rsp_t rsp;
        rsp = '0;
        rsp.valid = 1'b1;
        rsp.rsp_op = COH_RSP_DATA_S;
        rsp.grant_state = MOESI_S;
        rsp.dst_node = node;
        rsp.addr = addr;
        rsp.txn_id = id;
        rsp.sector_mask = mask;
        rsp.data = data;
        return rsp;
    endfunction

    task automatic chk(input bit ok, input string message);
        if (!ok)
            $fatal(1, "%s", message);
        checks++;
    endtask

    task automatic tick;
        #1 clk = 1;
        #1 clk = 0;
        #1;
    endtask

    initial begin
        l2_coh_req_t a, b, c;
        l2_coh_rsp_t ar, br, cr;
        a = rd(5'd1, 48'h2000);
        b = rd(5'd0, 48'h2080);
        c = rd(5'd1, 48'h2000);
        ar = paid(a.src_node,a.addr,a.txn_id,a.sector_mask,512'h01234567);
        br = paid(b.src_node,b.addr,b.txn_id,b.sector_mask,512'h89abcdef);
        cr = paid(c.src_node,c.addr,c.txn_id,c.sector_mask,512'h76543210);
        core_req_in = '0;
        soc_rsp_in = '0;
        soc_req_ready = '0;
        core_rsp_ready = '0;
        tick();
        chk(configuration_ok && core_req_ready == '0 && core_busy == '0 && core_protocol_fault == '0,
            "initial geometry/state");
        reset = 0;
        media_open = 1;
        core_req_in[1] = a;
        #1;
        chk(core_req_ready[1] && dut.buffer_capture == '0, "first legal request was not direct");
        tick();
        chk(soc_req_out[1] == a && dut.stock_transport == 2'b10, "first direct exact offer");
        core_req_in[1] = '0;
        soc_req_ready[1] = 1;
        tick();
        soc_req_ready[1] = 0;
        core_req_in[0] = b;
        #1;
        chk(core_req_ready[0] && dut.buffer_capture == 2'b01 && !soc_req_out[0].valid,
            "same-home distinct line did not capture without offer");
        tick();
        core_req_in[0] = '0;
        #1;
        chk(dut.buffer_pending == 2'b01 && dut.stock_transport == 2'b10
            && !soc_req_out[0].valid && dut.g_core[0].accepted_req_q == b,
            "queued core did not retain exact request without transport");

        media_open = 0;
        slice_parked[0] = 1;
        soc_rsp_in[1] = ar;
        #1;
        chk(soc_rsp_ready[1] && dut.buffer_promote == '0 && !soc_req_out[0].valid,
            "old stock receipt must pay without granting same-edge reuse");
        tick();
        soc_rsp_in[1] = '0;
        chk(core_rsp_out[1] == ar && dut.buffer_pending == 2'b01 && dut.stock_transport == '0,
            "old public receipt lost or blocked slot admitted");
        repeat (3) begin
            tick();
            chk(core_rsp_out[1] == ar && dut.g_core[0].accepted_req_q == b
                && dut.buffer_pending[0] && !soc_req_out[0].valid && !core_rsp_out[0].valid,
                "late close/park altered retained debt or invented a response");
        end
        media_open = 1;
        #1;
        chk(!dut.buffer_promote[0], "parking failed to veto promotion independently of media");
        tick();
        media_open = 0;
        slice_parked = '0;
        #1;
        chk(!dut.buffer_promote[0], "closed media failed to veto promotion independently of park");
        tick();
        core_rsp_ready[1] = 1;
        tick();
        core_rsp_ready = '0;
        core_req_in[1] = c;
        media_open = 1;
        #1;
        chk(dut.buffer_promote == 2'b01 && !core_req_ready[1] && !soc_req_out[0].valid,
            "fresh same-home requester stole pending promotion");
        tick();
        chk(soc_req_out[0] == b && dut.stock_transport == 2'b01 && dut.buffer_pending == '0,
            "queued request did not enter later exact ordinary offer");
        chk(dut.buffer_capture == 2'b10 && core_req_ready[1],
            "later producer not eligible to queue once the promoted transport is owned");
        tick();
        core_req_in[1] = '0;
        chk(dut.buffer_pending == 2'b10 && dut.g_core[1].accepted_req_q == c,
            "later producer did not remain stable through its real capture");
        repeat (3) begin
            tick();
            chk(soc_req_out[0] == b, "promoted request changed under downstream backpressure");
        end
        soc_req_ready[0] = 1;
        tick();
        soc_req_ready = '0;
        soc_rsp_in[0] = br;
        #1;
        chk(soc_rsp_ready[0], "matching buffered response not accepted");
        tick();
        soc_rsp_in[0] = '0;
        chk(core_rsp_out[0] == br && core_busy == 2'b11 && core_protocol_fault == '0
            && dut.buffer_promote == 2'b10 && !soc_req_out[1].valid,
            "buffered result or younger promotion ownership did not match");
        core_rsp_ready[0] = 1;
        tick();
        core_rsp_ready[0] = 0;
        chk(!core_rsp_out[0].valid && soc_req_out[1] == c && dut.stock_transport == 2'b10,
            "younger staged operation did not promote after buffered public ownership");
        soc_req_ready[1] = 1;
        tick();
        soc_req_ready[1] = 0;
        soc_rsp_in[1] = cr;
        #1;
        chk(soc_rsp_ready[1], "final queued request lacks matching repayment");
        tick();
        soc_rsp_in[1] = '0;
        chk(core_rsp_out[1] == cr, "final queued response identity changed");
        core_rsp_ready[1] = 1;
        tick();
        chk(core_rsp_out == '0 && core_busy == '0 && dut.buffer_pending == '0 && dut.stock_live == '0,
            "buffered ordinary receipts did not retire exactly");
        $display("PASS p137_pending_guard checks=%0d",checks);
        $finish;
    end
endmodule
