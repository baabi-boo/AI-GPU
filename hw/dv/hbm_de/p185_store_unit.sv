// SPDX-License-Identifier: Apache-2.0
// Isolated typed boundary test. Observer pulses here are fixture inputs, not
// evidence of a physical TMEM or a mounted stock memory run.
module p185_store_unit;
    import VX_tmem_pkg::*;
    import VX_dxa_v2_tmem_shared_ports_pkg::*;

    logic clk, reset, allocation_ready, snapshot_valid, snapshot_ready;
    logic [63:0] snapshot_ticket;
    logic [31:0] snapshot_epoch;
    logic [7:0] snapshot_tag;
    logic snapshot_success;
    logic [511:0] snapshot_data;
    logic st_valid, st_ready, ack_valid, ack_ready, result_valid, result_ready, protocol_fault;
    tile_store_t st;
    tile_store_ack_t ack;
    tile_full_commit_t full_commit;
    logic [63:0] result_ticket;
    logic [31:0] result_epoch;
    logic [7:0] result_tag;
    logic [1:0] result_status;
    logic result_ack_paid;
    tmem_status_e result_ack_status;
    logic [7:0] result_write_mask;
    VX_dxa_v2_lmem64_tmem_store_owner dut (.*);

    int checks = 0;
    int scenarios = 0;
    logic [63:0] ticket;
    logic [31:0] epoch;
    logic [7:0] tag;
    logic [7:0][63:0] expected;

    task automatic check(input logic condition, input string name);
        checks++;
        if (condition !== 1'b1)
            $fatal(1, "P185 STORE UNIT scenario %0d check %0d: %s", scenarios, checks, name);
    endtask
    task automatic clock_step;
        #1; clk = 1'b1; #1; clk = 1'b0; #1;
    endtask
    task automatic quiet;
        ack_valid = 1'b0;
        full_commit = '0;
    endtask
    task automatic restart;
        scenarios++;
        clk = 1'b0;
        reset = 1'b1;
        allocation_ready = 1'b0;
        snapshot_valid = 1'b0;
        snapshot_ticket = 0;
        snapshot_epoch = 0;
        snapshot_tag = 0;
        snapshot_data = 0;
        snapshot_success = 1'b0;
        st_ready = 1'b0;
        result_ready = 1'b0;
        ack = '0;
        quiet();
        clock_step();
        reset = 1'b0; #1;
        ticket = 64'h8af2_dead_83c4_c7fb ^ (64'(scenarios) * 64'h9e37_79b9_7f4a_7c15);
        epoch  = 32'hc2a7_b6f0 ^ (32'(scenarios) * 32'hf914_329b);
        tag    = 8'(scenarios ^ (scenarios >> 2));
        for (int i = 0; i < 8; i++)
            expected[i] = (ticket + (64'(i) * 64'h812d_781b_4421_2173))
                ^ {epoch, epoch ^ 32'h1871_3385};
        check(!snapshot_ready && !st_valid && !result_valid && !protocol_fault, "reset idle");
    endtask
    task automatic take_snapshot(input logic ok);
        snapshot_ticket = ticket;
        snapshot_epoch = epoch;
        snapshot_tag = tag;
        snapshot_data = expected;
        snapshot_success = ok;
        snapshot_valid = 1'b1;
        #1;
        check(!snapshot_ready && !st_valid, "snapshot waits for actual allocation");
        clock_step();
        allocation_ready = 1'b1; #1;
        check(snapshot_ready, "snapshot payable with allocation");
        clock_step();
        snapshot_valid = 1'b0;
        snapshot_ticket = ~ticket;
        snapshot_epoch = ~epoch;
        snapshot_tag = ~tag;
        snapshot_data = ~expected;
        snapshot_success = !ok;
        #1;
        check(!snapshot_ready, "one-shot admission");
    endtask
    task automatic check_offer;
        check(st_valid && !ack_ready && !result_valid, "offer with no paid response");
        check(st.tag == tag && st.region_id == 4'd1 && st.warp_id == 5'd2
            && st.row_base == 7'd3 && st.col_base == 9'd0 && st.num_rows == 8'd1
            && st.num_cols == 10'd8 && st.last && !st.col_major && !st.cell32_mode,
            "exact fixed stock descriptor");
        check(st.data == expected && st.byte_en == 64'hffff_ffff_ffff_ffff,
            "all 512 held bits and byte enables");
    endtask
    task automatic take_store;
        check_offer();
        clock_step();
        check_offer();
        st_ready = 1'b1; #1; check(st_valid, "stock ST handshakes");
        clock_step();
        st_ready = 1'b0; #1;
        check(!st_valid && !result_valid && !snapshot_ready, "now waiting on accepted ST only");
    endtask
    task automatic open_store;
        restart();
        take_snapshot(1'b1);
        take_store();
    endtask
    task automatic writes(input logic [7:0] banks);
        full_commit = '0;
        full_commit.valid = {24'b0,banks};
        for (int i = 0; i < 8; i++) begin
            full_commit.addr[i] = 10'd24;
            full_commit.data[i] = expected[i];
        end
    endtask
    task automatic response(input tmem_status_e s);
        ack_valid = 1'b1;
        ack = '{tag:tag, warp_id:5'd2, status:s};
    endtask
    task automatic receipt(input logic [1:0] code, input logic paid,
                           input tmem_status_e native_status, input logic [7:0] mask);
        check(result_valid && !st_valid && !snapshot_ready, "one held terminal receipt");
        check(result_ticket == ticket && result_epoch == epoch && result_tag == tag,
              "full saved snapshot identity, not live input");
        check(result_status == code, "typed terminal classification");
        check(result_ack_paid == paid && result_ack_status == native_status,
              "genuine ACK paid/status accounting");
        check(result_write_mask == mask, "exact physical write evidence mask");
    endtask
    task automatic retire(input logic [1:0] code, input logic paid,
                          input tmem_status_e native_status, input logic [7:0] mask);
        quiet(); #1;
        receipt(code, paid, native_status, mask);
        snapshot_valid = 1'b1;
        st_ready = 1'b1;
        repeat (3) begin
            snapshot_ticket++;
            snapshot_data = ~snapshot_data;
            clock_step();
            receipt(code, paid, native_status, mask);
        end
        result_ready = 1'b1;
        clock_step();
        repeat (3) begin
            check(!result_valid && !snapshot_ready && !st_valid && !ack_ready, "spent until reset");
            clock_step();
        end
    endtask
    task automatic complement_partition(input logic [7:0] first, input logic earlier_ack);
        open_store();
        writes(first);
        if (earlier_ack) response(TMEM_STATUS_OK);
        #1; check(ack_ready == earlier_ack && !protocol_fault, "pay legitimate ACK only");
        clock_step(); quiet(); #1;
        if (first != 8'hff || !earlier_ack)
            check(!result_valid, "first subset or unpaid full set insufficient");
        if (first != 8'hff) begin
            writes(~first);
            clock_step(); quiet(); #1;
        end
        if (!earlier_ack) begin
            check(!result_valid, "no ACK even though all writes occurred");
            response(TMEM_STATUS_OK); #1; check(ack_ready, "late ACK");
            clock_step(); quiet(); #1;
        end
        check(!protocol_fault, "complete unique write sets do not fault");
        retire(2'd0, 1'b1, TMEM_STATUS_OK, 8'hff);
    endtask
    task automatic mismatch(input int kind);
        open_store();
        writes(8'h20);
        if (kind == 0)
            full_commit.data[5] ^= 64'h0000_8000_0000_0000;
        else
            full_commit.addr[5] = 10'd25;
        #1; check(protocol_fault && !result_valid, "reject wrong upper data or bank-word address");
        clock_step();
        writes(8'h20); // Correcting the still-asserted rejected pulse is not new evidence.
        clock_step();
        quiet();
        repeat (2) begin clock_step(); check(!result_valid && !ack_ready, "wait for actual older ACK"); end
        writes(8'hdf);
        response(TMEM_STATUS_OK); #1; check(ack_ready, "genuine ACK after observer fault");
        clock_step(); retire(2'd3, 1'b1, TMEM_STATUS_OK, 8'hdf);
    endtask

    initial begin
        for (int subset = 0; subset < 256; subset++) begin
            complement_partition(8'(subset), 1'b0);
            complement_partition(8'(subset), 1'b1);
        end

        restart();
        // A failed snapshot need not define payload bytes; they are never stored.
        take_snapshot(1'b0); retire(2'd1, 1'b0, TMEM_STATUS_OK, 8'h00);

        // No snapshot may book alongside an already asserted, ownerless ACK.
        restart();
        allocation_ready = 1'b1; snapshot_valid = 1'b1;
        response(TMEM_STATUS_OK); #1;
        check(!snapshot_ready && !ack_ready && protocol_fault, "idle stale ACK blocks admission");
        clock_step(); quiet(); clock_step();
        check(!snapshot_ready && !result_valid && !st_valid, "stale idle ACK parks until reset");

        restart();
        allocation_ready = 1'b1; full_commit.valid[31] = 1'b1; #1;
        check(!snapshot_ready && protocol_fault, "idle upper-bank pulse blocks admission");
        clock_step(); quiet(); clock_step();
        check(!snapshot_ready && !result_valid, "ownerless bank observation cannot be booked later");

        // Grant and snapshot are real. A premature held ACK across ST handshake
        // must not be silently reinterpreted as a response to that operation.
        restart(); take_snapshot(1'b1);
        response(TMEM_STATUS_OK); #1;
        check(st_valid && !ack_ready && protocol_fault, "unowned early ACK rejected under ST stall");
        clock_step(); check_offer();
        st_ready = 1'b1; clock_step(); st_ready = 1'b0; #1;
        check(!st_valid && !ack_ready && !result_valid, "stale ACK still rejected after ST is paid");
        writes(8'hff); clock_step(); quiet(); clock_step();
        response(TMEM_STATUS_OK); #1; check(ack_ready, "fresh ACK can retire the real older ST");
        clock_step(); retire(2'd3, 1'b1, TMEM_STATUS_OK, 8'hff);

        for (int field_num = 0; field_num < 2; field_num++) begin
            open_store();
            response(TMEM_STATUS_OK);
            if (field_num == 0) ack.tag ^= 8'h80; else ack.warp_id ^= 5'h10;
            #1; check(!ack_ready && protocol_fault, "foreign tag/warp not consumed");
            clock_step(); response(TMEM_STATUS_OK); #1;
            check(!ack_ready, "held foreign ACK is never retagged into a receipt");
            clock_step(); quiet(); clock_step();
            check(!result_valid, "unpaid older debt after refused ACK withdrawal");
            response(TMEM_STATUS_OK); #1; check(ack_ready, "only fresh matching ACK pays older debt");
            clock_step(); retire(2'd3, 1'b1, TMEM_STATUS_OK, 8'h00);
        end

        mismatch(0); mismatch(1);

        open_store();
        writes(8'h88); clock_step(); quiet(); clock_step();
        writes(8'h81); #1; check(protocol_fault && !result_valid, "duplicate is not another bank");
        clock_step(); quiet(); clock_step();
        response(TMEM_STATUS_OK); clock_step(); retire(2'd3, 1'b1, TMEM_STATUS_OK, 8'h89);

        open_store();
        writes(8'h07); full_commit.valid[18] = 1'b1; response(TMEM_STATUS_OK);
        #1; check(protocol_fault && ack_ready, "extra high-bank pulse faults; real ACK stays payable");
        clock_step(); retire(2'd3, 1'b1, TMEM_STATUS_OK, 8'h07);

        for (int k = 1; k <= 7; k++) begin
            open_store();
            response(tmem_status_e'(k)); #1; check(ack_ready && !protocol_fault, "known failure ACK");
            clock_step(); retire(2'd2, 1'b1, tmem_status_e'(k), 8'h00);
            open_store();
            writes(8'h43); clock_step(); quiet(); clock_step();
            response(tmem_status_e'(k)); #1;
            check(ack_ready && protocol_fault, "failed ACK cannot undo earlier writes");
            clock_step(); retire(2'd3, 1'b1, tmem_status_e'(k), 8'h43);
        end

        // Once paid, a second ACK is not spendable. Keep the already-earned ACK
        // status and partial mask; don't let a differently failed replay replace it.
        open_store(); writes(8'hc0); response(TMEM_STATUS_OK); clock_step(); quiet(); clock_step();
        response(TMEM_STATUS_FULL); #1; check(!ack_ready && protocol_fault, "second ACK rejected");
        clock_step(); retire(2'd3, 1'b1, TMEM_STATUS_OK, 8'hc0);

        open_store(); writes(8'h7f); response(TMEM_STATUS_OK); clock_step(); quiet();
        repeat (16) begin
            clock_step();
            check(!protocol_fault && !result_valid && !st_valid && !ack_ready, "seven writes never time out to success");
        end
        writes(8'h80); clock_step(); quiet(); #1; receipt(2'd0,1'b1,TMEM_STATUS_OK,8'hff);
        // Late channel contamination cannot rewrite an already-offered receipt.
        full_commit.valid[17] = 1'b1; #1; check(protocol_fault, "late contamination signaled");
        clock_step(); retire(2'd0, 1'b1, TMEM_STATUS_OK, 8'hff);

        $display("PASS P185 isolated typed store: %0d checks across %0d scenarios", checks, scenarios);
        $finish;
    end
endmodule
