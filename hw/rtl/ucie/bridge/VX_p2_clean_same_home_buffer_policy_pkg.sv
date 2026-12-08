// SPDX-License-Identifier: Apache-2.0

// Optional ingress policy only. Callers own the captured request, full-line
// conflict check, arbitration, and all transport ready/valid state.
package VX_p2_clean_same_home_buffer_policy_pkg;
    typedef enum logic [1:0] {
        P2_SHBUF_WAIT      = 2'd0,
        P2_SHBUF_IMMEDIATE = 2'd1,
        P2_SHBUF_QUEUE     = 2'd2
    } p2_shbuf_admit_e;

    // A staged peer has the next transport opportunity. A legal request
    // may queue behind an older transport owner, but may not issue then.
    function automatic p2_shbuf_admit_e p2_shbuf_admit(
        input logic base_eligible,
        input logic line_conflict,
        input logic same_home_transport_busy,
        input logic same_home_peer_pending
    );
        // Exact matches deliberately refuse unknown inputs in simulation.
        case ({base_eligible, line_conflict, same_home_transport_busy, same_home_peer_pending})
            4'b1000: return P2_SHBUF_IMMEDIATE;
            4'b1010: return P2_SHBUF_QUEUE;
            default: return P2_SHBUF_WAIT;
        endcase
    endfunction

    // Promotion grants a later ordinary offer, not a transport handshake.
    // Compute busy from the prior registered owner, not its current pay,
    // so the caller cannot launch on that owner's acceptance edge.
    function automatic logic p2_shbuf_promote(
        input logic pending,
        input logic media_open,
        input logic home_parked,
        input logic same_home_transport_busy,
        input logic line_conflict
    );
        case ({pending, media_open, home_parked, same_home_transport_busy, line_conflict})
            5'b11000: return 1'b1;
            default: return 1'b0;
        endcase
    endfunction
endpackage
