// SPDX-License-Identifier: Apache-2.0
//
// Optional lower-sector read endpoint for a dedicated P2 packed backing
// port. One fixed local requester, an immutable clean image, and a
// conflict-free window let an unchanged slice do real GETS lookup/fill
// without enabling any externally owned snoop or posted writeback route.
// Stock grant bits are reported as observations, not as a coherence grant
// to any upstream cache. The fixed P2 slot must be dedicated to this endpoint
// and return one canonical terminal per accepted READ. Reset is coordinated.
module VX_l2_p2_guarded_clean_fill_endpoint #(
    parameter integer NUM_SETS = 8,
    parameter logic [4:0] LOCAL_SRC_NODE = 5'd0,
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
    output logic protocol_fault,

    input  wire        get_valid,
    output wire        get_ready,
    input  wire [7:0]  get_txn_id,
    input  wire [47:0] get_addr,
    output wire VX_l2_moesi_pkg::l2_coh_rsp_t  rsp_out,
    input  wire                            rsp_ready,
    output wire                            rsp_local_reject,
    output wire VX_l2_moesi_pkg::l2_perf_cnt_t perf_cnt_out,

    output wire VX_p2_coh_bridge_pkg::p2_backing_mem_req_t mem_req_out,
    input  wire                                          mem_req_ready,
    input       VX_p2_coh_bridge_pkg::p2_backing_mem_rsp_t mem_rsp_in,
    output wire                                          mem_rsp_ready
);
    import VX_l2_moesi_pkg::*;
    import VX_p2_coh_bridge_pkg::*;

    // The stock SLC indexes 128B lines but stores only one 64B sector at
    // each tag. Never alias an upper sector onto its resident lower sector.
    // A contiguous interval of at most NUM_SETS complete 128B lines has at
    // most one address per set in both unchanged set-indexed structures.
    localparam logic [48:0] PHYSICAL_END = 49'h1_0000_0000;
    localparam bit SETS_OK = NUM_SETS >= 2 && NUM_SETS <= 64
        && (NUM_SETS & (NUM_SETS - 1)) == 0;
    localparam integer SLICE_SETS = SETS_OK ? NUM_SETS : 8;
    localparam logic [48:0] WINDOW_BYTES = {1'b0, WINDOW_END} - {1'b0, WINDOW_BASE};
    localparam logic [48:0] MAX_WINDOW_BYTES = 49'(SLICE_SETS) * 49'd128;
    localparam bit PROFILE_OK = SETS_OK && LOCAL_SRC_NODE < 5'd8
        && L2_PA_W == 48 && L2_TXN_ID_W == 8
        && L2_LINE_BYTES == 128 && L2_SECTOR_BYTES == 64
        && WINDOW_BASE[6:0] == 0 && WINDOW_END[6:0] == 0
        && WINDOW_BASE < WINDOW_END && {1'b0, WINDOW_END} <= PHYSICAL_END
        && WINDOW_BYTES <= MAX_WINDOW_BYTES;
    assign profile_ok = PROFILE_OK;

    typedef enum logic [1:0] { S_IDLE, S_SLICE_OFFER, S_ACTIVE, S_REJECT } state_t;
    state_t state_q;
    logic [7:0] txn_id_q;
    logic [47:0] addr_q;
    logic fill_seen_q, fill_debt_q, fill_failed_q;

    l2_coh_req_t slice_req;
    wire slice_req_ready;
    wire l2_coh_rsp_t slice_rsp;
    wire slice_rsp_ready;
    wire l2_coh_snp_t unused_slice_snoop;
    wire unused_snp_rsp_ready;
    wire l2_ecc_status_t unused_ecc_status;
    wire unused_dir_update;
    wire [L2_PA_W-1:0] unused_dir_addr;
    wire moesi_dir_state_e unused_dir_prev, unused_dir_current;
    wire l2_dir_entry_t unused_dir_entry;
    wire coh_req_op_e unused_dir_cause;
    wire [L2_MAX_SHARERS-1:0] unused_dir_sharers;

    wire p2_backing_mem_req_t slice_mem_req;
    wire slice_mem_req_ready;
    wire p2_backing_mem_rsp_t slice_mem_rsp;
    wire slice_mem_rsp_ready;

    // Host capture and stock request acceptance are separate. Only the
    // address and identity live in our offer register;
    // all other stock request fields are canonical constants.
    wire [48:0] get_end = {1'b0, get_addr} + 49'd64;
    wire get_legal = get_addr[6:0] == 0 && get_addr >= WINDOW_BASE
        && get_end <= {1'b0, WINDOW_END} && get_end <= PHYSICAL_END;
    wire get_fire = get_valid && get_ready;
    always_comb begin
        slice_req = '0;
        slice_req.valid       = !reset && state_q == S_SLICE_OFFER;
        slice_req.txn_id      = txn_id_q;
        slice_req.src_node    = LOCAL_SRC_NODE;
        slice_req.op          = COH_REQ_GETS;
        slice_req.amo_op      = L2_AMO_NONE;
        slice_req.dtype       = L2_DTYPE_INT32;
        slice_req.addr        = addr_q;
        slice_req.sector_mask = 2'b01;
        slice_req.mig_part_id = TRUSTED_PARTITION;
    end
    wire slice_req_fire = slice_req.valid && slice_req_ready;

    // This dedicated cut accepts only a genuine frozen READ for our current
    // owner. The stock request is already registered; with no legitimate WB
    // there is no competing producer and the old offer remains stable under
    // backpressure. Do not add a late media/fault qualifier to that offer.
    wire fill_req_match = state_q == S_ACTIVE && !fill_seen_q && !fill_debt_q
        && !slice_mem_req.is_write && slice_mem_req.txn_id == txn_id_q
        && slice_mem_req.addr == addr_q && slice_mem_req.mig_part_id == TRUSTED_PARTITION
        && !slice_mem_req.poison && slice_mem_req.wdata == '0 && slice_mem_req.wstrb == '0;
    assign mem_req_out = (!reset && slice_mem_req.valid && fill_req_match) ? slice_mem_req : '0;
    assign slice_mem_req_ready = !reset && fill_req_match && mem_req_ready;
    wire fill_req_fire = mem_req_out.valid && mem_req_ready;

    // The older FSM can assert its response READY before its registered
    // request is accepted and does not check the returned identity itself.
    // Only an already accepted READ owns a slot here. There is no operation
    // in the P2 return record; never put a WRITE on this dedicated slot.
    wire fill_rsp_match = state_q == S_ACTIVE && fill_debt_q
        && mem_rsp_in.txn_id == txn_id_q && mem_rsp_in.addr == addr_q
        && mem_rsp_in.err == mem_rsp_in.poison && (!mem_rsp_in.err || mem_rsp_in.rdata == '0);
    assign slice_mem_rsp = (!reset && mem_rsp_in.valid && fill_rsp_match) ? mem_rsp_in : '0;
    assign mem_rsp_ready = !reset && fill_rsp_match && slice_mem_rsp_ready;
    wire fill_rsp_fire = mem_rsp_in.valid && mem_rsp_ready;

    wire slice_rsp_success = (!slice_rsp.poison && !slice_rsp.dirty && !slice_rsp.ecc_ue)
        && ((slice_rsp.rsp_op == COH_RSP_DATA_E && slice_rsp.grant_state == MOESI_E)
            || (slice_rsp.rsp_op == COH_RSP_DATA_S && slice_rsp.grant_state == MOESI_S));
    wire slice_rsp_error = slice_rsp.rsp_op == COH_RSP_ERR && slice_rsp.grant_state == MOESI_I
        && slice_rsp.poison && !slice_rsp.dirty;
    wire slice_rsp_match = state_q == S_ACTIVE && !fill_debt_q
        && slice_rsp.txn_id == txn_id_q && slice_rsp.addr == addr_q
        && slice_rsp.src_node == 5'd0 && slice_rsp.dst_node == LOCAL_SRC_NODE
        && slice_rsp.sector_mask == 2'b01
        && (slice_rsp_error || (slice_rsp_success && !fill_failed_q));

    l2_coh_rsp_t local_rsp;
    always_comb begin
        local_rsp = '0;
        local_rsp.valid       = 1'b1;
        local_rsp.txn_id      = txn_id_q;
        local_rsp.dst_node    = LOCAL_SRC_NODE;
        local_rsp.rsp_op      = COH_RSP_ERR;
        local_rsp.grant_state = MOESI_I;
        local_rsp.addr        = addr_q;
    end
    assign rsp_local_reject = !reset && state_q == S_REJECT;
    assign rsp_out = rsp_local_reject ? local_rsp
        : (!reset && slice_rsp.valid && slice_rsp_match) ? slice_rsp : '0;
    assign slice_rsp_ready = !reset && slice_rsp_match && rsp_ready;
    wire rsp_fire = rsp_out.valid && rsp_ready;

    // Closed media or a protocol fault stops only new owners. An unexpected
    // WB, snoop, or foreign return never pays old debt. Such a boundary
    // violation may remain held until a coordinated reset; no retry, drain
    // impersonation, or recovery protocol is implied.
    wire fault_now = unused_slice_snoop.valid
        || (slice_mem_req.valid && !fill_req_match)
        || (mem_rsp_in.valid && !fill_rsp_match)
        || (slice_rsp.valid && !slice_rsp_match);
    assign get_ready = !reset && media_open && windows_ok && !slot_parked && PROFILE_OK
        && !protocol_fault && !fault_now && state_q == S_IDLE;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q        <= S_IDLE;
            txn_id_q       <= '0;
            addr_q         <= '0;
            fill_seen_q    <= 1'b0;
            fill_debt_q    <= 1'b0;
            fill_failed_q  <= 1'b0;
            protocol_fault <= 1'b0;
        end else begin
            if (fault_now)
                protocol_fault <= 1'b1;
            if (fill_req_fire) begin
                fill_seen_q <= 1'b1;
                fill_debt_q <= 1'b1;
            end
            if (fill_rsp_fire) begin
                fill_debt_q   <= 1'b0;
                fill_failed_q <= mem_rsp_in.err;
            end

            case (state_q)
                S_IDLE: if (get_fire) begin
                    txn_id_q      <= get_txn_id;
                    addr_q        <= get_addr;
                    fill_seen_q   <= 1'b0;
                    fill_debt_q   <= 1'b0;
                    fill_failed_q <= 1'b0;
                    state_q       <= get_legal ? S_SLICE_OFFER : S_REJECT;
                end
                S_SLICE_OFFER: if (slice_req_fire)
                    state_q <= S_ACTIVE;
                S_ACTIVE, S_REJECT: if (rsp_fire)
                    state_q <= S_IDLE;
                default: protocol_fault <= 1'b1;
            endcase
        end
    end

    VX_l2_coh_slice_top #(
        .SLICE_ID(0), .NUM_SETS(SLICE_SETS), .NUM_WAYS(2), .NUM_BANKS(2),
        .MSHR_DEPTH(2), .WB_DEPTH(2), .SF_SETS(SLICE_SETS), .SF_WAYS(2)
    ) u_slice (
        .clk(clk), .reset(reset), .local_die_id(1'b0),
        .repl_policy(L2_REPL_SRRIP), .scrub_en(1'b0),
        .req_in(slice_req), .req_ready(slice_req_ready),
        .snp_rsp_in('0), .snp_rsp_ready(unused_snp_rsp_ready),
        .snp_out(unused_slice_snoop), .snp_out_ready(1'b0),
        .rsp_out(slice_rsp), .rsp_out_ready(slice_rsp_ready),
        .mem_req_out(slice_mem_req), .mem_req_ready(slice_mem_req_ready),
        .mem_rsp_in(slice_mem_rsp), .mem_rsp_ready(slice_mem_rsp_ready),
        .ecc_inj_en(1'b0), .ecc_inj_mask('0), .ecc_status_out(unused_ecc_status), .perf_cnt_out(perf_cnt_out),
        .dir_obs_upd_valid_out(unused_dir_update), .dir_obs_upd_addr_out(unused_dir_addr),
        .dir_obs_prev_state_out(unused_dir_prev), .dir_obs_new_entry_out(unused_dir_entry),
        .dir_obs_cause_op_out(unused_dir_cause), .dir_obs_cur_sharer_vec_out(unused_dir_sharers),
        .dir_obs_cur_dir_state_out(unused_dir_current)
    );

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        slice_req.valid && !slice_req_ready |=> slice_req.valid && $stable(slice_req));
    assert property (@(posedge clk) disable iff (reset)
        mem_req_out.valid && !mem_req_ready |=> mem_req_out.valid && $stable(mem_req_out));
    assert property (@(posedge clk) disable iff (reset)
        rsp_out.valid && !rsp_ready |=> rsp_out.valid && $stable({rsp_out, rsp_local_reject}));
    assert property (@(posedge clk) disable iff (reset)
        fill_req_fire |-> slice_mem_req.valid && slice_mem_req_ready && !fill_debt_q
            && !mem_req_out.is_write && mem_req_out.addr[6:0] == 0);
    assert property (@(posedge clk) disable iff (reset)
        fill_rsp_fire |-> fill_debt_q && slice_mem_rsp.valid && slice_mem_rsp_ready
            && mem_rsp_in == slice_mem_rsp);
    assert property (@(posedge clk) disable iff (reset)
        fill_debt_q && !fill_rsp_fire |=> fill_debt_q);
    assert property (@(posedge clk) disable iff (reset)
        (!media_open || !windows_ok || slot_parked || !profile_ok || protocol_fault || fault_now) |-> !get_ready);
    assert property (@(posedge clk) disable iff (reset)
        rsp_local_reject |-> rsp_out.valid && !slice_req.valid && !mem_req_out.valid);
    assert property (@(posedge clk) disable iff (reset)
        rsp_fire && !rsp_local_reject |-> slice_rsp.valid && slice_rsp_ready && rsp_out == slice_rsp);
`endif
endmodule
