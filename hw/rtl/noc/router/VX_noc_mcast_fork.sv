// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Multicast and collective fork engine: tracks remaining target output ports per
// active multicast input VC, forks branches in parallel across all free/credited
// output ports, computes per-branch child mcast_mask, enforces wormhole body/tail
// coherence across branches, and retires the input flit only once all branches complete.
module VX_noc_mcast_fork #(
    parameter int MESH_X    = VX_noc_pkg::NOC_ARCH_MESH_X,
    parameter int MESH_Y    = VX_noc_pkg::NOC_ARCH_MESH_Y,
    parameter int ROUTER_X  = 0,
    parameter int ROUTER_Y  = 0,
    parameter int NUM_VCS   = VX_noc_pkg::NOC_NUM_VCS,
    parameter int NUM_PORTS = VX_noc_pkg::NOC_NUM_PORTS,
    parameter int CREDIT_W  = VX_noc_pkg::NOC_CREDIT_CNT_W
) (
    input  logic                                                  clk,
    input  logic                                                  reset,

    // Per-port, per-VC head flits and multicast state
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]                     vc_valid,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]                     vc_is_mcast,
    input  VX_noc_pkg::noc_flit_t [NUM_PORTS-1:0][NUM_VCS-1:0]    head_flit,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0][NUM_PORTS-1:0]      assigned_mcast_pmask,
    input  VX_noc_pkg::noc_vn_e [NUM_PORTS-1:0][NUM_VCS-1:0]      assigned_out_vc,

    // Downstream credits per output port and VC
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0][CREDIT_W-1:0]       downstream_credits,

    // Switch allocator output-port availability & VC reservation status
    input  logic [NUM_PORTS-1:0]                                  swa_out_port_busy,
    input  logic [NUM_PORTS-1:0]                                  out_port_stalled,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]                     out_vc_reserved,

    // Fork requests to crossbar & retire strobes back to input VC buffer / VC state
    output logic [NUM_PORTS-1:0]                                  mcast_xbar_valid,
    output logic [NUM_PORTS-1:0][NUM_PORTS-1:0]                   mcast_xbar_in_port_oh,
    output logic [NUM_PORTS-1:0][NUM_VCS-1:0]                     mcast_xbar_in_vc_oh,
    output VX_noc_pkg::noc_vn_e [NUM_PORTS-1:0]                   mcast_xbar_out_vc,
    output logic [NUM_PORTS-1:0][VX_noc_pkg::NOC_MAX_NODES-1:0]   mcast_xbar_child_mask,
    output logic [NUM_PORTS-1:0][NUM_VCS-1:0]                     mcast_fork_done,
    output logic [NUM_PORTS-1:0][NUM_VCS-1:0]                     mcast_out_vc_reserved,
    output logic [NUM_PORTS-1:0][NUM_VCS-1:0][NUM_PORTS-1:0]      mcast_rem_pmask_dbg,
    output logic                                                  mcast_active,
    output logic [31:0]                                           mcast_fork_events_out,
    output logic [31:0]                                           mcast_pkts_retired_out,
    output logic [31:0]                                           mcast_credit_stall_out
);
    import VX_noc_pkg::*;

    localparam int TOTAL_IVCS = NUM_PORTS * NUM_VCS;
    localparam int IVC_IDX_W  = (TOTAL_IVCS > 1) ? $clog2(TOTAL_IVCS) : 1;
    localparam int PORT_W     = (NUM_PORTS > 1) ? $clog2(NUM_PORTS) : 1;
    localparam int VC_W       = (NUM_VCS > 1) ? $clog2(NUM_VCS) : 1;
    localparam noc_coord_t CUR_COORD = '{
        x: NOC_COORD_W'(ROUTER_X),
        y: NOC_COORD_W'(ROUTER_Y)
    };

    `STATIC_ASSERT(NUM_PORTS == NOC_NUM_PORTS, ("NUM_PORTS must equal NOC_NUM_PORTS"))
    `STATIC_ASSERT(NUM_VCS >= 1, ("NUM_VCS must be >= 1"))

    // Per-input-VC remaining branch state and packet locking for multi-flit multicast
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][NUM_PORTS-1:0] rem_pmask_r;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                mask_init_r;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                pkt_lock_r;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][IVC_IDX_W-1:0] lock_age_r;
    logic [IVC_IDX_W-1:0]                             rr_ptr_r;
    logic [IVC_IDX_W-1:0]                             locked_ivc_r;
    logic                                             has_locked_ivc_r;

    logic [31:0]                                      fork_cnt_r;
    logic [31:0]                                      retire_cnt_r;
    logic [31:0]                                      stall_cnt_r;

    logic [TOTAL_IVCS-1:0]                            ivc_req;
    logic [IVC_IDX_W-1:0]                             sel_ivc_idx;
    logic [PORT_W-1:0]                                sel_port_idx;
    logic [VC_W-1:0]                                  sel_vc_idx;
    logic                                             sel_ivc_valid;
    logic [NUM_PORTS-1:0]                             sel_in_port_oh;
    logic [NUM_VCS-1:0]                               sel_in_vc_oh;
    logic [NUM_PORTS-1:0]                             sel_eff_pmask;
    noc_vn_e                                          sel_out_vc;
    logic [NOC_MAX_NODES-1:0]                         sel_mcast_mask;
    logic                                             sel_is_tail;
    logic [NUM_PORTS-1:0]                             sel_branch_fire;
    logic                                             sel_all_branches_done;
    logic                                             sel_credit_blocked;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][NUM_PORTS-1:0] eff_pmask;
    logic [NUM_PORTS-1:0][NOC_MAX_NODES-1:0]          precomp_child_masks;

    logic [PORT_W-1:0]                                lock_p;
    logic [VC_W-1:0]                                  lock_v;
    logic [IVC_IDX_W-1:0]                             rr_cand_idx;

    // Compute per-input-VC effective remaining port mask and request bitmap
    always_comb begin
        for (int p = 0; p < NUM_PORTS; ++p) begin
            for (int v = 0; v < NUM_VCS; ++v) begin
                if (mask_init_r[p][v]) begin
                    eff_pmask[p][v] = rem_pmask_r[p][v];
                end else begin
                    eff_pmask[p][v] = assigned_mcast_pmask[p][v];
                end
                ivc_req[p * NUM_VCS + v]  = vc_valid[p][v] && vc_is_mcast[p][v] && (|eff_pmask[p][v]);
                mcast_rem_pmask_dbg[p][v] = eff_pmask[p][v];
            end
        end
    end

    // Select active multicast input VC (respecting multi-flit stream lock or rotating RR)
    always_comb begin
        lock_p        = PORT_W'(int'(locked_ivc_r) / NUM_VCS);
        lock_v        = VC_W'(int'(locked_ivc_r) % NUM_VCS);
        rr_cand_idx   = '0;
        sel_ivc_valid = 1'b0;
        sel_ivc_idx   = '0;

        if (has_locked_ivc_r && (int'(locked_ivc_r) < TOTAL_IVCS) && ivc_req[locked_ivc_r] && pkt_lock_r[lock_p][lock_v]) begin
            sel_ivc_valid = 1'b1;
            sel_ivc_idx   = locked_ivc_r;
        end else begin
            for (int offset = 0; offset < TOTAL_IVCS; ++offset) begin
                rr_cand_idx = ((int'(rr_ptr_r) + offset) >= TOTAL_IVCS)
                              ? IVC_IDX_W'((int'(rr_ptr_r) + offset) - TOTAL_IVCS)
                              : IVC_IDX_W'(int'(rr_ptr_r) + offset);
                if (!sel_ivc_valid && ivc_req[rr_cand_idx]) begin
                    sel_ivc_valid = 1'b1;
                    sel_ivc_idx   = rr_cand_idx;
                end
            end
        end

        sel_port_idx   = PORT_W'(int'(sel_ivc_idx) / NUM_VCS);
        sel_vc_idx     = VC_W'(int'(sel_ivc_idx) % NUM_VCS);
        sel_in_port_oh = '0;
        sel_in_vc_oh   = '0;
        sel_eff_pmask  = '0;
        sel_out_vc     = VN_REQ;
        sel_mcast_mask = '0;
        sel_is_tail    = 1'b0;

        if (sel_ivc_valid) begin
            sel_in_port_oh[sel_port_idx] = 1'b1;
            sel_in_vc_oh[sel_vc_idx]     = 1'b1;
            sel_eff_pmask                = eff_pmask[sel_port_idx][sel_vc_idx];
            sel_out_vc                   = assigned_out_vc[sel_port_idx][sel_vc_idx];
            sel_mcast_mask               = head_flit[sel_port_idx][sel_vc_idx].hdr.mcast_mask;
            sel_is_tail                  = noc_flit_is_tail(head_flit[sel_port_idx][sel_vc_idx].hdr.flit_type);
        end
    end

    // Evaluate per-branch credit/port/VC availability and drive crossbar fork requests
    always_comb begin
        sel_credit_blocked    = 1'b0;
        mcast_out_vc_reserved = '0;
        for (int op = 0; op < NUM_PORTS; ++op) begin
            logic            has_credit;
            logic            port_free;
            logic            ovc_free;
            logic [VC_W-1:0] ov_idx;
            ov_idx = (int'(sel_out_vc) < NUM_VCS) ? VC_W'(int'(sel_out_vc)) : '0;
            has_credit = (int'(sel_out_vc) < NUM_VCS) &&
                         (downstream_credits[op][ov_idx] != '0);
            ovc_free   = (int'(sel_out_vc) < NUM_VCS) && !out_vc_reserved[op][ov_idx];
            port_free  = !swa_out_port_busy[op] && !out_port_stalled[op] && ovc_free;

            sel_branch_fire[op] = sel_ivc_valid && sel_eff_pmask[op] && port_free && has_credit;
            if (sel_ivc_valid && sel_eff_pmask[op] && !has_credit) begin
                sel_credit_blocked = 1'b1;
            end
            if (sel_ivc_valid && sel_eff_pmask[op] && ovc_free) begin
                mcast_out_vc_reserved[op][ov_idx] = 1'b1;
            end

            precomp_child_masks[op] = noc_mcast_child_mask(
                CUR_COORD,
                sel_mcast_mask,
                noc_port_e'(op),
                MESH_X,
                MESH_Y
            );

            mcast_xbar_valid[op]      = sel_branch_fire[op];
            mcast_xbar_in_port_oh[op] = sel_branch_fire[op] ? sel_in_port_oh : '0;
            mcast_xbar_in_vc_oh[op]   = sel_branch_fire[op] ? sel_in_vc_oh   : '0;
            mcast_xbar_out_vc[op]     = sel_out_vc;
            mcast_xbar_child_mask[op] = sel_branch_fire[op] ? precomp_child_masks[op] : '0;
        end

        for (int p = 0; p < NUM_PORTS; ++p) begin
            for (int v = 0; v < NUM_VCS; ++v) begin
                logic [VC_W-1:0] locked_ov_idx;
                locked_ov_idx = (int'(assigned_out_vc[p][v]) < NUM_VCS)
                                ? VC_W'(int'(assigned_out_vc[p][v])) : '0;
                if (vc_valid[p][v] && vc_is_mcast[p][v] && pkt_lock_r[p][v]) begin
                    for (int op = 0; op < NUM_PORTS; ++op) begin
                        if (assigned_mcast_pmask[p][v][op]) begin
                            mcast_out_vc_reserved[op][locked_ov_idx] = 1'b1;
                        end
                    end
                end
            end
        end

        sel_all_branches_done = sel_ivc_valid && ((sel_eff_pmask & ~sel_branch_fire) == '0);

        mcast_fork_done = '0;
        if (sel_all_branches_done) begin
            mcast_fork_done[sel_port_idx][sel_vc_idx] = 1'b1;
        end
        mcast_active = sel_ivc_valid;
    end

    `UNUSED_VAR(head_flit)
    `UNUSED_VAR(lock_age_r)

    always_ff @(posedge clk) begin
        if (reset) begin
            rem_pmask_r      <= '0;
            mask_init_r      <= '0;
            pkt_lock_r       <= '0;
            lock_age_r       <= '0;
            rr_ptr_r         <= '0;
            locked_ivc_r     <= '0;
            has_locked_ivc_r <= 1'b0;
            fork_cnt_r       <= 32'd0;
            retire_cnt_r     <= 32'd0;
            stall_cnt_r      <= 32'd0;
        end else begin
            for (int p = 0; p < NUM_PORTS; ++p) begin
                for (int v = 0; v < NUM_VCS; ++v) begin
                    if (!vc_valid[p][v] || !vc_is_mcast[p][v]) begin
                        mask_init_r[p][v] <= 1'b0;
                        rem_pmask_r[p][v] <= '0;
                        pkt_lock_r[p][v]  <= 1'b0;
                        lock_age_r[p][v]  <= '0;
                    end
                end
            end

            if (has_locked_ivc_r && !ivc_req[locked_ivc_r]) begin
                has_locked_ivc_r <= 1'b0;
            end

            if (sel_ivc_valid) begin
                if (sel_credit_blocked && !(|sel_branch_fire)) begin
                    stall_cnt_r <= stall_cnt_r + 32'd1;
                end

                if (|sel_branch_fire) begin
                    fork_cnt_r <= fork_cnt_r + 32'($countones(sel_branch_fire));

                    if (sel_all_branches_done) begin
                        mask_init_r[sel_port_idx][sel_vc_idx] <= 1'b0;
                        rem_pmask_r[sel_port_idx][sel_vc_idx] <= '0;
                        retire_cnt_r <= retire_cnt_r + 32'd1;

                        if (sel_is_tail) begin
                            pkt_lock_r[sel_port_idx][sel_vc_idx] <= 1'b0;
                            lock_age_r[sel_port_idx][sel_vc_idx] <= '0;
                            has_locked_ivc_r <= 1'b0;
                            rr_ptr_r         <= (int'(sel_ivc_idx) + 1 >= TOTAL_IVCS)
                                                ? '0
                                                : IVC_IDX_W'(int'(sel_ivc_idx) + 1);
                        end else begin
                            pkt_lock_r[sel_port_idx][sel_vc_idx] <= 1'b1;
                            locked_ivc_r     <= sel_ivc_idx;
                            has_locked_ivc_r <= 1'b1;
                        end
                    end else begin
                        mask_init_r[sel_port_idx][sel_vc_idx] <= 1'b1;
                        rem_pmask_r[sel_port_idx][sel_vc_idx] <= sel_eff_pmask & ~sel_branch_fire;
                        pkt_lock_r[sel_port_idx][sel_vc_idx]  <= 1'b1;
                        locked_ivc_r                          <= sel_ivc_idx;
                        has_locked_ivc_r                      <= 1'b1;
                        if (lock_age_r[sel_port_idx][sel_vc_idx] != {IVC_IDX_W{1'b1}}) begin
                            lock_age_r[sel_port_idx][sel_vc_idx] <= lock_age_r[sel_port_idx][sel_vc_idx] + IVC_IDX_W'(1);
                        end
                    end
                end
            end
        end
    end

    assign mcast_fork_events_out  = fork_cnt_r;
    assign mcast_pkts_retired_out = retire_cnt_r;
    assign mcast_credit_stall_out = stall_cnt_r;

`ifdef SIMULATION
    for (genvar gop = 0; gop < NUM_PORTS; ++gop) begin : g_mcast_chk
        `RUNTIME_ASSERT(!mcast_xbar_valid[gop] || !swa_out_port_busy[gop],
                        ("VX_noc_mcast_fork: collided with unicast SWA on out_port %0d", gop))
    end
`endif

endmodule
