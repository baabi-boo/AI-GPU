// SPDX-License-Identifier: Apache-2.0
//
// One pseudo-channel command scheduler. Instantiate per independently timed
// command domain. The command sink is a PHY-facing adapter, not a DRAM model.
module VX_hbm3e_scheduler #(
    parameter integer BANKS = 8,
    parameter integer GROUPS = 4,
    parameter integer ROW_BITS = 15,
    parameter integer COL_BITS = 6,
    parameter integer TAG_BITS = 8,
    parameter integer DEPTH = 8,
    parameter integer T_RCD = 8,
    parameter integer T_RP = 8,
    parameter integer T_RAS = 20,
    parameter integer T_FAW = 24,
    parameter integer T_REFI = 384,
    parameter integer T_RFC_PB = 36,
    parameter integer T_RRD_S = 4,
    parameter integer T_RRD_L = 6,
    parameter integer T_CCD_S = 2,
    parameter integer T_CCD_L = 4,
    parameter integer T_RTP = 6,
    parameter integer T_WR = 10,
    parameter integer T_WTR = 8,
    parameter integer T_RTW = 6,
    parameter integer AGE_LIMIT = 64,
    parameter integer BANK_BITS = (BANKS > 1 ? $clog2(BANKS) : 1)
) (
    input  wire                 clk,
    input  wire                 reset,
    input  wire                 req_valid,
    output wire                 req_ready,
    input  wire                 req_write,
    input  wire [BANK_BITS-1:0] req_bank,
    input  wire [ROW_BITS-1:0]  req_row,
    input  wire [COL_BITS-1:0]  req_col,
    input  wire [TAG_BITS-1:0]  req_tag,
    output reg                  cmd_valid,
    input  wire                 cmd_ready,
    output reg  [2:0]          cmd_op,
    output reg  [BANK_BITS-1:0] cmd_bank,
    output reg  [ROW_BITS-1:0]  cmd_row,
    output reg  [COL_BITS-1:0]  cmd_col,
    output reg  [TAG_BITS-1:0]  cmd_tag,
    output reg                  refresh_overdue
);
    localparam [2:0] ACT = 3'd0, PRE = 3'd1, RD = 3'd2, WR = 3'd3, REF = 3'd4;
    localparam integer GROUP_BITS = (GROUPS > 1 ? $clog2(GROUPS) : 1);
    localparam integer SLOT_BITS = (DEPTH > 1 ? $clog2(DEPTH) : 1);
    localparam integer COUNT_BITS = $clog2(DEPTH + 1);
    localparam integer AGE_BITS = $clog2(AGE_LIMIT + 1);
    localparam integer REF_SPACING = (T_REFI >= BANKS ? T_REFI / BANKS : 1);
    localparam integer REF_REMAINDER = T_REFI % BANKS;
    localparam integer TICK_BITS = $clog2(REF_SPACING + 2);
    localparam integer TIMING_BITS = 16;
    localparam [AGE_BITS-1:0] URGENT = AGE_BITS'(AGE_LIMIT);

    // The array is in arrival order. A candidate cannot overtake another
    // request to its bank, even if it would hit the currently open row.
    reg [COUNT_BITS-1:0] count;
    reg [DEPTH-1:0] writes;
    reg [BANK_BITS-1:0] banks [DEPTH];
    reg [ROW_BITS-1:0] rows [DEPTH];
    reg [COL_BITS-1:0] cols [DEPTH];
    reg [TAG_BITS-1:0] tags [DEPTH];
    reg [AGE_BITS-1:0] ages [DEPTH];

    reg [BANKS-1:0] open_rows, refresh_pending;
    reg [ROW_BITS-1:0] active_row [BANKS];
    reg [TIMING_BITS-1:0] act_wait [BANKS], cas_wait [BANKS], pre_wait [BANKS];
    reg [TIMING_BITS-1:0] group_act [GROUPS], group_cas [GROUPS];
    reg [TIMING_BITS-1:0] global_act, global_cas, read_wait, write_wait;
    reg [TIMING_BITS-1:0] recent_activate [4];
    reg [1:0] activate_slot;
    reg [TICK_BITS-1:0] refresh_tick;
    reg [BANK_BITS-1:0] refresh_bank;
    reg [SLOT_BITS-1:0] cmd_slot;

    wire issue = cmd_valid && cmd_ready;
    wire retire = issue && (cmd_op == RD || cmd_op == WR);
    wire accept = req_valid && req_ready;
    assign req_ready = !reset && count < COUNT_BITS'(DEPTH)
                    && {1'b0, req_bank} < (BANK_BITS+1)'(BANKS);
    wire tick = refresh_tick == (TICK_BITS'(REF_SPACING-1)
                               + TICK_BITS'(int'(refresh_bank) < REF_REMAINDER));
    // Once the arrival-order head is old, stop younger commands from renewing
    // the shared fences blocking its next operation. Keep unrelated commands
    // eligible: younger PRE never changes a shared fence, and same-direction
    // CAS consumes the same shared CAS eligibility without extending the
    // head's turnaround. Once the head is ready it wins even over a row hit.
    wire reserve_oldest = count != 0 && ages[0] == URGENT;
    wire [BANK_BITS-1:0] oldest_bank = banks[0];
    wire reserve_activate = reserve_oldest && !refresh_pending[oldest_bank]
                            && !open_rows[oldest_bank] && act_wait[oldest_bank] == 0;
    wire reserve_turnaround = reserve_oldest && !refresh_pending[oldest_bank]
                              && open_rows[oldest_bank] && active_row[oldest_bank] == rows[0]
                              && cas_wait[oldest_bank] == 0;
    wire [GROUP_BITS-1:0] issued_group = GROUP_BITS'(int'(cmd_bank) % GROUPS);

    function automatic [TIMING_BITS-1:0] ticks(input integer delay_cycles);
        // Commands are recorded on sink handshakes, not when first offered.
        // A freshly loaded wait cannot be observed until the next cycle.
        ticks = TIMING_BITS'(delay_cycles > 0 ? delay_cycles - 1 : 0);
    endfunction

    reg chosen;
    reg [2:0] next_op;
    reg [BANK_BITS-1:0] next_bank;
    reg [ROW_BITS-1:0] next_row;
    reg [COL_BITS-1:0] next_col;
    reg [TAG_BITS-1:0] next_tag;
    reg [SLOT_BITS-1:0] next_slot;
    reg [BANKS-1:0] seen;
    reg [1:0] best_rank;

    always_comb begin
        chosen = 0;
        next_op = ACT;
        next_bank = '0;
        next_row = '0;
        next_col = '0;
        next_tag = '0;
        next_slot = '0;
        seen = '0;
        best_rank = '0;
        // A pending refresh locks its bank immediately. Other banks can
        // proceed if the pending refresh needs to wait for a timing fence.
        for (integer b = 0; b < BANKS; ++b) begin
            if (!chosen && refresh_pending[b]) begin
                if (open_rows[b] && pre_wait[b] == 0) begin
                    chosen = 1;
                    next_op = PRE;
                    next_bank = BANK_BITS'(b);
                end else if (!open_rows[b] && act_wait[b] == 0) begin
                    chosen = 1;
                    next_op = REF;
                    next_bank = BANK_BITS'(b);
                end
            end
        end
        if (!chosen) begin
            for (integer i = 0; i < DEPTH; ++i) begin
                automatic logic ready = 0;
                automatic logic [2:0] op = ACT;
                automatic logic [1:0] rank = 0;
                automatic logic [BANK_BITS-1:0] b = banks[i];
                automatic logic [GROUP_BITS-1:0] g = GROUP_BITS'(int'(b) % GROUPS);
                if (i < int'(count) && !seen[b]) begin
                    seen[b] = 1;
                    if (!refresh_pending[b] && !(tick && refresh_bank == b)) begin
                        if (!open_rows[b]) begin
                            ready = act_wait[b] == 0 && global_act == 0
                                && group_act[g] == 0 && recent_activate[activate_slot] == 0
                                && (i == 0 || !reserve_activate);
                            op = ACT;
                        end else if (active_row[b] != rows[i]) begin
                            ready = pre_wait[b] == 0;
                            op = PRE;
                        end else begin
                            ready = cas_wait[b] == 0 && global_cas == 0 && group_cas[g] == 0
                                 && (writes[i] ? write_wait == 0 : read_wait == 0)
                                 && (i == 0 || !reserve_turnaround || writes[i] == writes[0]);
                            op = writes[i] ? WR : RD;
                            rank = 1;
                        end
                        if (i == 0 && reserve_oldest)
                            rank = 2;
                    end
                end
                if (ready && (!chosen || rank > best_rank)) begin
                    chosen = 1;
                    next_op = op;
                    next_bank = b;
                    next_row = rows[i];
                    next_col = cols[i];
                    next_tag = tags[i];
                    next_slot = SLOT_BITS'(i);
                    best_rank = rank;
                end
            end
        end
    end

    always @(posedge clk) begin
        if (reset) begin
            count <= '0;
            writes <= '0;
            open_rows <= '0;
            refresh_pending <= '0;
            cmd_valid <= 0;
            cmd_op <= ACT;
            cmd_bank <= '0;
            cmd_row <= '0;
            cmd_col <= '0;
            cmd_tag <= '0;
            cmd_slot <= '0;
            refresh_tick <= '0;
            refresh_bank <= '0;
            refresh_overdue <= 0;
            global_act <= '0;
            global_cas <= '0;
            read_wait <= '0;
            write_wait <= '0;
            activate_slot <= '0;
            for (integer i = 0; i < DEPTH; ++i) begin
                banks[i] <= '0;
                rows[i] <= '0;
                cols[i] <= '0;
                tags[i] <= '0;
                ages[i] <= '0;
            end
            for (integer i = 0; i < BANKS; ++i) begin
                active_row[i] <= '0;
                act_wait[i] <= '0;
                cas_wait[i] <= '0;
                pre_wait[i] <= '0;
            end
            for (integer i = 0; i < GROUPS; ++i) begin
                group_act[i] <= '0;
                group_cas[i] <= '0;
            end
            for (integer i = 0; i < 4; ++i)
                recent_activate[i] <= '0;
        end else begin
            for (integer i = 0; i < DEPTH; ++i) begin
                if (i < int'(count) && ages[i] != URGENT)
                    ages[i] <= ages[i] + 1'b1;
                if (retire && i >= int'(cmd_slot) && i < DEPTH-1) begin
                    writes[i] <= writes[i+1];
                    banks[i] <= banks[i+1];
                    rows[i] <= rows[i+1];
                    cols[i] <= cols[i+1];
                    tags[i] <= tags[i+1];
                    ages[i] <= ages[i+1] == URGENT ? URGENT : ages[i+1] + 1'b1;
                end
            end
            if (accept) begin
                automatic logic [SLOT_BITS-1:0] tail = SLOT_BITS'(count - COUNT_BITS'(retire));
                writes[tail] <= req_write;
                banks[tail] <= req_bank;
                rows[tail] <= req_row;
                cols[tail] <= req_col;
                tags[tail] <= req_tag;
                ages[tail] <= '0;
            end
            if (accept != retire)
                count <= accept ? count + 1'b1 : count - 1'b1;

            if (global_act != 0) global_act <= global_act - 1'b1;
            if (global_cas != 0) global_cas <= global_cas - 1'b1;
            if (read_wait != 0) read_wait <= read_wait - 1'b1;
            if (write_wait != 0) write_wait <= write_wait - 1'b1;
            for (integer i = 0; i < BANKS; ++i) begin
                if (act_wait[i] != 0) act_wait[i] <= act_wait[i] - 1'b1;
                if (cas_wait[i] != 0) cas_wait[i] <= cas_wait[i] - 1'b1;
                if (pre_wait[i] != 0) pre_wait[i] <= pre_wait[i] - 1'b1;
            end
            for (integer i = 0; i < GROUPS; ++i) begin
                if (group_act[i] != 0) group_act[i] <= group_act[i] - 1'b1;
                if (group_cas[i] != 0) group_cas[i] <= group_cas[i] - 1'b1;
            end
            for (integer i = 0; i < 4; ++i)
                if (recent_activate[i] != 0) recent_activate[i] <= recent_activate[i] - 1'b1;

            if (issue) begin
                cmd_valid <= 0;
                case (cmd_op)
                    ACT: begin
                        open_rows[cmd_bank] <= 1;
                        active_row[cmd_bank] <= cmd_row;
                        cas_wait[cmd_bank] <= ticks(T_RCD);
                        pre_wait[cmd_bank] <= ticks(T_RAS);
                        global_act <= ticks(T_RRD_S);
                        group_act[issued_group] <= ticks(T_RRD_L);
                        recent_activate[activate_slot] <= ticks(T_FAW);
                        activate_slot <= activate_slot + 1'b1;
                    end
                    PRE: begin
                        open_rows[cmd_bank] <= 0;
                        act_wait[cmd_bank] <= ticks(T_RP);
                    end
                    RD, WR: begin
                        automatic logic [TIMING_BITS-1:0] recovery =
                            cmd_op == RD ? ticks(T_RTP) : ticks(T_WR);
                        if (pre_wait[cmd_bank] <= recovery)
                            pre_wait[cmd_bank] <= recovery;
                        global_cas <= ticks(T_CCD_S);
                        group_cas[issued_group] <= ticks(T_CCD_L);
                        if (cmd_op == WR)
                            read_wait <= ticks(T_WTR);
                        else
                            write_wait <= ticks(T_RTW);
                    end
                    REF: begin
                        refresh_pending[cmd_bank] <= 0;
                        act_wait[cmd_bank] <= ticks(T_RFC_PB);
                    end
                    default: ;
                endcase
            end else if (!cmd_valid && chosen) begin
                cmd_valid <= 1;
                cmd_op <= next_op;
                cmd_bank <= next_bank;
                cmd_row <= next_row;
                cmd_col <= next_col;
                cmd_tag <= next_tag;
                cmd_slot <= next_slot;
            end

            // Each bank is due once per T_REFI, including nondivisible
            // intervals. Serve an old obligation through the next tick
            // inclusively; a simultaneous REF retires only that old due
            // event. Its replacement must remain pending. A missed deadline
            // flags a sticky data-integrity fault; normal data qualification
            // no longer applies after the fault.
            if (tick) begin
                refresh_tick <= '0;
                refresh_bank <= refresh_bank == BANK_BITS'(BANKS-1) ? '0 : refresh_bank + 1'b1;
                if (refresh_pending[refresh_bank] && !(issue && cmd_op == REF && cmd_bank == refresh_bank))
                    refresh_overdue <= 1;
                refresh_pending[refresh_bank] <= 1;
            end else begin
                refresh_tick <= refresh_tick + 1'b1;
            end
        end
    end

`ifndef SYNTHESIS
    initial begin
        assert (BANKS >= 1 && GROUPS >= 1 && BANKS % GROUPS == 0);
        assert (DEPTH >= 1 && AGE_LIMIT >= 1 && T_REFI >= BANKS);
        assert (T_RCD > 0 && T_RP > 0 && T_RAS >= T_RCD && T_FAW > 0);
        assert (T_RFC_PB > 0 && T_RRD_L >= T_RRD_S && T_CCD_L >= T_CCD_S);
        assert (T_RCD <= 65536 && T_RP <= 65536 && T_RAS <= 65536
             && T_FAW <= 65536 && T_RFC_PB <= 65536 && T_RRD_L <= 65536
             && T_CCD_L <= 65536 && T_RTP <= 65536 && T_WR <= 65536
             && T_WTR <= 65536 && T_RTW <= 65536);
    end
    assert property (@(posedge clk) disable iff (reset)
        cmd_valid && !cmd_ready |=> cmd_valid
            && $stable({cmd_op, cmd_bank, cmd_row, cmd_col, cmd_tag}));
    assert property (@(posedge clk) disable iff (reset) count <= COUNT_BITS'(DEPTH));
    assert property (@(posedge clk) disable iff (reset)
        retire |-> open_rows[cmd_bank] && active_row[cmd_bank] == cmd_row
                   && {1'b0, cmd_slot} < (SLOT_BITS+1)'(count));
    assert property (@(posedge clk) disable iff (reset)
        issue && cmd_op == REF |-> !open_rows[cmd_bank] && refresh_pending[cmd_bank]);
`endif
endmodule
