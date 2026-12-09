// SPDX-License-Identifier: Apache-2.0
module tb_descriptor_ingress_four_state;
    import VX_dxa_v2_b2_descriptor_queue_pkg::*;
    logic clk=0, reset=1, ingest_valid=0, ingest_rsp_ready=0;
    logic [63:0] ticket=64;
    logic [31:0] epoch=32'h412;
    logic [7:0] tag=8'ha3;
    wire ingest_ready, rsp_valid, stage_valid, arvalid, parked, protocol_fault;
    wire [63:0] rsp_ticket, araddr;
    wire [31:0] rsp_epoch;
    wire [7:0] rsp_tag;
    wire [3:0] rsp_status;
    wire [1:0] rsp_beats;
    wire stage_paid;
    VX_dxa_v2_b2_descriptor_host_ingress dut (
        .clk,.reset,.protected_enable(1'b1),.stop_new(1'b0),.queue_parked(1'b0),
        .queue_staged_tail(64'b0),.queue_slot_live(2'b0),.ingest_valid,.ingest_ready,
        .ingest_ticket(ticket),.ingest_epoch(epoch),.ingest_tag(tag),
        .staged_valid(stage_valid),.staged_ready(1'b1),.staged_ticket(),.staged_epoch(),.staged_desc(),
        .ingest_rsp_valid(rsp_valid),.ingest_rsp_ready,.ingest_rsp_ticket(rsp_ticket),
        .ingest_rsp_epoch(rsp_epoch),.ingest_rsp_tag(rsp_tag),.ingest_rsp_status(rsp_status),
        .ingest_rsp_meta_beats(rsp_beats),.ingest_rsp_stage_paid(stage_paid),
        .ingress_parked(parked),.ingress_protocol_fault(protocol_fault),
        .axi_arvalid(arvalid),.axi_arready(1'b0),.axi_araddr(araddr),.axi_arid(),.axi_arlen(),
        .axi_arsize(),.axi_arburst(),.axi_rvalid(1'b0),.axi_rready(),.axi_rdata(512'b0),
        .axi_rid(6'b0),.axi_rresp(2'b0),.axi_rlast(1'b0)
    );
    int checks=0;
    task automatic verify(input bit number, input string subject);
        checks++;
        if (!number) $fatal(1,"%s",subject);
    endtask
    task automatic tick;
        #1;clk=1;#1;clk=0;#1;
    endtask
    task automatic submit(input logic[63:0] t, input logic[31:0] e, input logic[7:0] g);
        reset=1; ingest_valid=0; ingest_rsp_ready=0;
        ticket=t; epoch=e; tag=g;
        tick(); reset=0; ingest_valid=1; #1;
        verify(ingest_ready===1,"wire acceptance was unexpectedly blocked");
        tick(); ingest_valid=0; #1;
    endtask
    task automatic reject(input logic[63:0] t, input logic[31:0] e, input logic[7:0] g);
        submit(t,e,g);
        repeat(3) begin
            verify(rsp_valid===1 && rsp_status===4'd6 && rsp_ticket===t &&
                   rsp_epoch===e && rsp_tag===g &&
                   rsp_beats===0 && stage_paid===0,"bad offer response lost original identity");
            verify(arvalid===0 && stage_valid===0 && parked===0 && protocol_fault===0,
                   "bad offer toggled real backing/stage or fault");
            tick();
        end
        ingest_rsp_ready=1; tick();
        verify(rsp_valid===0 && ingest_ready===1,"reject failed to retire cleanly");
    endtask
    initial begin
        reject(128,32'h412,8'ha3);
        reject(64,0,8'ha3);
        reject(64'h4x,32'h412,8'ha3);
        reject(64'h4z,32'h412,8'ha3);
        reject(64,32'h4x2,8'ha3);
        reject(64,32'h4z2,8'ha3);
        reject(64,32'h412,8'hax);
        reject(64,32'h412,8'haz);
        submit(64,32'h412,8'ha3);
        repeat(4) begin
            verify(rsp_valid===0 && stage_valid===0 && protocol_fault===0,
                   "known legal identity falsely denied");
            tick();
        end
        verify(arvalid===1 && araddr===64'h8000,"known legal identity did not reach real backing AR");
        $display("DESCRIPTOR_INGRESS_FOUR_STATE_PASS checks=%0d cases=9",checks);
        $finish;
    end
endmodule
