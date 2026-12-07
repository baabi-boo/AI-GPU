// SPDX-License-Identifier: Apache-2.0

module tb_dxa_v2_assertion_smoke;
    logic clk, reset, dxa_req_valid, dxa_req_ready, dxa_rsp_valid, dxa_rsp_ready;
    logic [63:0] dxa_rsp_data;
    logic dxa_rsp_corrected, dxa_rsp_error;
    logic hbm_req_valid, hbm_rsp_valid, hbm_rsp_ready;
    logic [24:0] hbm_req_addr;
    logic [7:0] hbm_req_tag;

    VX_dxa_v2_hbm_read u_dut (
        .clk, .reset,
        .dxa_req_valid, .dxa_req_ready, .dxa_req_addr (48'd5), .dxa_req_size (2'd0),
        .dxa_rsp_valid, .dxa_rsp_ready, .dxa_rsp_data, .dxa_rsp_corrected, .dxa_rsp_error,
        .hbm_req_valid, .hbm_req_ready (1'b1), .hbm_req_addr, .hbm_req_tag,
        .hbm_rsp_valid, .hbm_rsp_ready, .hbm_rsp_write (1'b0),
        .hbm_rsp_tag (8'hd0), .hbm_rsp_data ({64{8'h6d}}),
        .hbm_rsp_corrected (1'b0), .hbm_rsp_error (1'b0)
    );

    task automatic clock_pulse();
        #1 clk = 1'b1;
        #1 clk = 1'b0;
    endtask

    initial begin
        clk = 1'b0;
        reset = 1'b1;
        dxa_req_valid = 1'b0;
        dxa_rsp_ready = 1'b0;
        hbm_rsp_valid = 1'b0;
        clock_pulse();
        reset = 1'b0;
        dxa_req_valid = 1'b1;
        clock_pulse();
        dxa_req_valid = 1'b0;
        if (dxa_req_ready || !hbm_req_valid || hbm_req_addr != 0 || hbm_req_tag != 8'hd0) begin
            $fatal(1, "DXA HBM smoke did not start exactly one native read");
        end
        clock_pulse();
        hbm_rsp_valid = 1'b1;
        if (!hbm_rsp_ready) begin
            $fatal(1, "DXA HBM smoke did not reach the native response handshake");
        end
        clock_pulse();
        hbm_rsp_valid = 1'b0;
        repeat (6) begin
            clock_pulse();
        end
        if (!dxa_rsp_valid || dxa_rsp_data != 64'h6d || dxa_rsp_error || dxa_rsp_corrected) begin
            $fatal(1, "DXA HBM smoke did not observe the held response");
        end
        dxa_rsp_ready = 1'b1;
        clock_pulse();
        if (!dxa_req_ready || dxa_rsp_valid) begin
            $fatal(1, "DXA HBM smoke did not retire the response");
        end
        $display("PASS dxa_v2_held_hbm_response cycles=6");
        $finish;
    end
endmodule
