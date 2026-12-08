// SPDX-License-Identifier: Apache-2.0
//
// Optional one-entry owner for an explicitly posted P2 WRITE source.
// Acceptance transfers the full write to this endpoint, not to memory.
// A dedicated mounted backing slot returns the one ordered WRITE terminal;
// this endpoint never accepts READ and never sends a terminal to a fill FSM.
// Not a snoop forwarder, coherent dirty-victim route, or reset recovery path.
module VX_l2_p2_guarded_posted_write_owner #(
    parameter logic [2:0] TRUSTED_PARTITION = '0,
    parameter logic [47:0] WINDOW_BASE = '0,
    parameter logic [47:0] WINDOW_END = '0
) (
    input  wire clk,
    input  wire reset,
    input  wire media_open,
    input  wire windows_ok,
    input  wire slot_parked,
    output wire profile_ok,
    output wire owner_busy,
    output logic parked,
    output logic protocol_fault,

    input       VX_p2_coh_bridge_pkg::p2_backing_mem_req_t posted_req_in,
    output wire                                          posted_req_ready,

    output wire VX_p2_coh_bridge_pkg::p2_backing_mem_req_t mem_req_out,
    input  wire                                          mem_req_ready,
    input       VX_p2_coh_bridge_pkg::p2_backing_mem_rsp_t mem_rsp_in,
    output wire                                          mem_rsp_ready,

    output wire        audit_valid,
    input  wire        audit_ready,
    output wire [7:0]  audit_txn_id,
    output wire [47:0] audit_addr,
    output wire [2:0]  audit_partition,
    output wire [63:0] audit_strobe,
    output wire [2:0]  audit_status
);
    import VX_p2_coh_bridge_pkg::*;

    localparam logic [48:0] PHYSICAL_END = 49'h1_0000_0000;
    localparam bit PROFILE_OK = $bits(p2_backing_mem_req_t) == 638
        && $bits(p2_backing_mem_rsp_t) == 571 && P2_MEM_DATA_W == 512
        && WINDOW_BASE[5:0] == 0 && WINDOW_END[5:0] == 0
        && WINDOW_BASE < WINDOW_END && {1'b0, WINDOW_END} <= PHYSICAL_END;

    localparam logic [2:0] CLEAN_ACK     = 3'd0;
    localparam logic [2:0] LOGICAL_NOOP  = 3'd1;
    localparam logic [2:0] BACKING_ERROR = 3'd2;
    localparam logic [2:0] LOCAL_REJECT  = 3'd3;
    typedef enum logic [1:0] { S_IDLE, S_OFFER, S_WAIT, S_HELD } state_t;
    state_t state_q;
    p2_backing_mem_req_t owner_record_q;
    logic [2:0] status_q;

    assign profile_ok = PROFILE_OK;
    assign owner_busy = !reset && state_q != S_IDLE;

    // Any admitted malformed WRITE receives an explicit local audit instead
    // of being sent to backing memory. A READ on this write-only port is a
    // protocol violation, not an admitted command and not a local result.
    wire [48:0] request_end = {1'b0, posted_req_in.addr} + 49'd64;
    wire request_legal = !posted_req_in.poison && posted_req_in.mig_part_id == TRUSTED_PARTITION
        && posted_req_in.addr[5:0] == 0 && posted_req_in.addr >= WINDOW_BASE
        && request_end <= {1'b0, WINDOW_END} && request_end <= PHYSICAL_END;
    wire posted_req_fire = posted_req_in.valid && posted_req_ready;

    // The accepted source may move on: the complete saved record is the
    // only producer until the actual backing request handshake. Neither
    // a later fault nor a park can revoke an older stalled offer.
    assign mem_req_out = (!reset && state_q == S_OFFER) ? owner_record_q : '0;
    wire mem_req_fire = mem_req_out.valid && mem_req_ready;

    // P2 terminal records do not contain direction. An exclusively wired
    // WRITE slot, with no new request until its previous audit is paid,
    // supplies direction/ownership. The actual P97 return is registered.
    // A foreign/malformed return remains unaccepted and cannot pay debt.
    wire match_rsp = state_q == S_WAIT
        && mem_rsp_in.txn_id == owner_record_q.txn_id
        && mem_rsp_in.addr == owner_record_q.addr
        && mem_rsp_in.err == mem_rsp_in.poison && mem_rsp_in.rdata == '0;
    assign mem_rsp_ready = !reset && mem_rsp_in.valid && match_rsp;
    wire mem_rsp_fire = mem_rsp_in.valid && mem_rsp_ready;

    // Current wrong-direction or unowned return blocks a fresh command
    // immediately, while the registered diagnostics survive that edge.
    wire fault_now = (posted_req_in.valid && !posted_req_in.is_write)
        || (mem_rsp_in.valid && !match_rsp);
    assign posted_req_ready = !reset && media_open && windows_ok && !slot_parked
        && PROFILE_OK && state_q == S_IDLE && !parked && !protocol_fault && !fault_now;

    assign audit_valid     = !reset && state_q == S_HELD;
    assign audit_txn_id    = audit_valid ? owner_record_q.txn_id : '0;
    assign audit_addr      = audit_valid ? owner_record_q.addr : '0;
    assign audit_partition = audit_valid ? owner_record_q.mig_part_id : '0;
    assign audit_strobe    = audit_valid ? owner_record_q.wstrb : '0;
    assign audit_status    = audit_valid ? status_q : '0;
    wire audit_fire = audit_valid && audit_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q        <= S_IDLE;
            owner_record_q <= '0;
            status_q       <= '0;
            protocol_fault <= 1'b0;
            parked         <= 1'b0;
        end else begin
            if (fault_now) begin
                protocol_fault <= 1'b1;
                parked         <= 1'b1;
            end
            case (state_q)
                S_IDLE: if (posted_req_fire) begin
                    owner_record_q <= posted_req_in;
                    if (request_legal) begin
                        state_q <= S_OFFER;
                    end else begin
                        state_q  <= S_HELD;
                        status_q <= LOCAL_REJECT;
                        parked   <= 1'b1;
                    end
                end
                S_OFFER: if (mem_req_fire)
                    state_q <= S_WAIT;
                S_WAIT: if (mem_rsp_fire) begin
                    state_q <= S_HELD;
                    if (mem_rsp_in.err) begin
                        status_q <= BACKING_ERROR;
                        parked   <= 1'b1;
                    end else begin
                        // Both clean cases require the actual backing
                        // terminal; a zero mask is not a media write.
                        status_q <= (owner_record_q.wstrb == '0) ? LOGICAL_NOOP : CLEAN_ACK;
                    end
                end
                S_HELD: if (audit_fire)
                    state_q <= S_IDLE;
                default: begin
                    protocol_fault <= 1'b1;
                    parked         <= 1'b1;
                end
            endcase
        end
    end

    // Faults can leave an older debt parked indefinitely. A genuine
    // independent terminal, if still delivered, keeps its own status.
    // Only coordinated reset clears the local park. Values report modeled
    // acknowledgments, not media rollback or exact-tag replay protection.
`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        posted_req_in.valid && !posted_req_in.is_write |-> !posted_req_ready);
    assert property (@(posedge clk) disable iff (reset)
        posted_req_fire |=> owner_busy && owner_record_q == $past(posted_req_in));
    assert property (@(posedge clk) disable iff (reset)
        posted_req_fire && !request_legal |=> audit_valid && audit_status == LOCAL_REJECT
            && parked && !mem_req_out.valid);
    assert property (@(posedge clk) disable iff (reset)
        mem_req_out.valid && !mem_req_ready |=> mem_req_out.valid && $stable(mem_req_out));
    assert property (@(posedge clk) disable iff (reset)
        mem_req_out.valid |-> mem_req_out.is_write && !mem_req_out.poison
            && mem_req_out.addr[5:0] == 0 && mem_req_out.mig_part_id == TRUSTED_PARTITION);
    assert property (@(posedge clk) disable iff (reset)
        mem_rsp_in.valid && !match_rsp |-> !mem_rsp_ready);
    assert property (@(posedge clk) disable iff (reset)
        state_q == S_WAIT && !mem_rsp_fire |=> state_q == S_WAIT);
    assert property (@(posedge clk) disable iff (reset)
        mem_rsp_fire && mem_rsp_in.err |=> audit_valid && audit_status == BACKING_ERROR && parked);
    assert property (@(posedge clk) disable iff (reset)
        mem_rsp_fire && !mem_rsp_in.err && owner_record_q.wstrb == '0
            |=> audit_valid && audit_status == LOGICAL_NOOP);
    assert property (@(posedge clk) disable iff (reset)
        mem_rsp_fire && !mem_rsp_in.err && owner_record_q.wstrb != '0
            |=> audit_valid && audit_status == CLEAN_ACK);
    assert property (@(posedge clk) disable iff (reset)
        audit_valid && !audit_ready |=> audit_valid
            && $stable({audit_txn_id, audit_addr, audit_partition, audit_strobe, audit_status}));
    assert property (@(posedge clk) disable iff (reset)
        audit_valid |-> owner_busy && !posted_req_ready && !mem_req_out.valid);
`endif
endmodule
