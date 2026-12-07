// SPDX-License-Identifier: Apache-2.0

// Stall a real decoded byte across successive active edges. The assertion
// negative control changes only the held-byte update in the DUT, so this
// driver's fixed timing does not itself test stability or hide the SVA fault.
module tb_de_assertion_smoke;
    bit clk, reset = 1, req_valid, in_valid;
    bit [7:0] in_data;
    wire req_ready, in_ready, out_valid;
    wire [7:0] unused_data;
    wire unused_last, unused_rsp;
    wire [2:0] unused_error;

    VX_de_top dut (
        .clk, .reset, .req_valid, .req_ready, .req_codec(2'd0),
        .req_input_bytes(32'd2), .req_output_bytes(32'd1),
        .in_valid, .in_ready, .in_data, .out_valid, .out_ready(1'b0),
        .out_data(unused_data), .out_last(unused_last), .rsp_valid(unused_rsp),
        .rsp_ready(1'b0), .rsp_error(unused_error)
    );

    task automatic cycle;
        #1 clk = 1;
        #1 clk = 0;
        #1;
    endtask

    task automatic put_byte(input bit [7:0] value);
        in_data = value;
        in_valid = 1;
        #1;
        for (integer i = 0; i < 20 && !in_ready; ++i) cycle();
        if (!in_ready) $fatal(1, "DE smoke input never ready");
        cycle();
        in_valid = 0;
    endtask

    initial begin
        cycle();
        reset = 0;
        req_valid = 1;
        #1;
        if (!req_ready) $fatal(1, "DE smoke did not start");
        cycle();
        req_valid = 0;
        put_byte(8'h10);
        put_byte(8'h5a);
        for (integer i = 0; i < 20 && !out_valid; ++i) cycle();
        if (!out_valid) $fatal(1, "DE smoke output never presented");
        repeat (5) cycle();
        $display("DE assertion smoke: reached held output for five clocks");
        $finish;
    end
endmodule
