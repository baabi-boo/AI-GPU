#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Opt in to strict upper-only clean GETS on the exact P115 owner registers."""

import argparse
import json
from hashlib import sha256
from pathlib import Path


OLD = "VX_p2_single_sector_core_guard"
NEW = "VX_p2_upper_clean_core_guard"
PIN = "450efb1319e3dd9b04d37756df38145931f0656f7f852750aad4d85dd958f73d"

DESCRIPTION = """//
// Optional die-zero, two-core admission for an upper-only clean GETS subset.
// The mounted real mesh still uses the 128-byte directory identity, while
// the selected paired-sector SRAM row stores one distinct upper 64B sector.
// Do not admit lower or writable operations, or invent a snoop/release path.
//
// Each physical core independently retains one complete request and its
// real matching return. The paired port cannot enter the same 128B line
// before the older public result pays. A different line to the same slice
// may enter only after the older transport return is actually accepted;
// this prevents a new debt getting behind a slice's terminal park. Other
// home slices remain independent. Reset is shared with the mounted mesh;
// exact stale replay after numeric ID and address reuse is not covered.
"""

TIE_BASE = """    wire [1:0] idle_available, legal_offer, stock_live, capture;
    wire [1:0][LINE_KEY_W-1:0] stock_line;
    logic tie_next_q;
    wire tie = (&idle_available) && (&legal_offer)
        && core_req_in[0].addr[L2_PA_W-1:7] == core_req_in[1].addr[L2_PA_W-1:7];
"""
TIE_NEW = """    wire [1:0] idle_available, legal_offer, fresh_eligible, stock_live, stock_transport, capture;
    wire [1:0] offered_home, stock_home;
    wire [1:0][LINE_KEY_W-1:0] stock_line;
    logic tie_next_q;
    // Every same-line pair has one home. Different lines to that same
    // home also contend for one actual transport owner.
    wire tie = (&fresh_eligible) && offered_home[0] == offered_home[1];
"""

LAW_OLD = """        wire lawful = qualified_operation(core_req_in[p].op) && !core_req_in[p].poison
            && !core_req_in[p].src_die && core_req_in[p].src_node == NODE
            && core_req_in[p].addr[6:0] == 7'd0 && core_req_in[p].sector_mask == LOWER_SECTOR
            && core_req_in[p].mig_part_id == TRUSTED_PARTITIONS[home]
"""
LAW_NEW = """        wire lawful = qualified_operation(core_req_in[p].op) && !core_req_in[p].poison
            && !core_req_in[p].src_die && core_req_in[p].src_node == NODE
            && core_req_in[p].addr[6:0] == 7'h40 && core_req_in[p].sector_mask == UPPER_SECTOR
            && core_req_in[p].amo_op == L2_AMO_NONE && core_req_in[p].dtype == L2_DTYPE_INT32
            && core_req_in[p].wdata == '0 && core_req_in[p].cmp_data == '0
            && core_req_in[p].mig_part_id == TRUSTED_PARTITIONS[home]
"""

ADMIT_OLD = """        assign stock_live[p] = state_q == OFFER_SOC || state_q == WAIT_SOC || state_q == HOLD_SOC;
        assign stock_line[p] = accepted_req_q.addr[L2_PA_W-1:7];
        assign idle_available[p] = !reset && WINDOWS_OK && state_q == IDLE
            && !fault_q && !soc_rsp_in[p].valid;
        assign legal_offer[p] = core_req_in[p].valid && lawful;
        wire conflicts = stock_live[1-p] && core_req_in[p].addr[L2_PA_W-1:7] == stock_line[1-p];
        assign core_req_ready[p] = idle_available[p]
            && (!legal_offer[p] || (!conflicts && (!tie || tie_next_q == PORT_SELECT)));
        assign capture[p] = core_req_in[p].valid && core_req_ready[p];
"""
ADMIT_NEW = """        assign stock_live[p] = state_q == OFFER_SOC || state_q == WAIT_SOC || state_q == HOLD_SOC;
        assign stock_transport[p] = state_q == OFFER_SOC || state_q == WAIT_SOC;
        assign stock_line[p] = accepted_req_q.addr[L2_PA_W-1:7];
        assign stock_home[p] = accepted_home_q;
        assign offered_home[p] = home;
        assign idle_available[p] = !reset && WINDOWS_OK && state_q == IDLE
            && !fault_q && !soc_rsp_in[p].valid;
        assign legal_offer[p] = core_req_in[p].valid && lawful;
        wire conflicts = stock_live[1-p] && core_req_in[p].addr[L2_PA_W-1:7] == stock_line[1-p];
        wire home_conflicts = stock_transport[1-p] && home == stock_home[1-p];
        // Current access flags only qualify fresh lawful admissions. A
        // local rejection creates no cache/NoC debt, and a prior valid or
        // owed return is never suppressed by either new gate.
        assign fresh_eligible[p] = idle_available[p] && legal_offer[p] && media_open && !slice_parked[home]
            && !conflicts && !home_conflicts;
        assign core_req_ready[p] = (idle_available[p] && !legal_offer[p])
            || (fresh_eligible[p] && (!tie || tie_next_q == PORT_SELECT));
        assign capture[p] = core_req_in[p].valid && core_req_ready[p];
"""

RETURN_NEW = """        wire no_data = soc_rsp_in[p].data == '0;
        wire clean = !soc_rsp_in[p].poison && !soc_rsp_in[p].ecc_ue;
        wire shared_data = soc_rsp_in[p].rsp_op == COH_RSP_DATA_S
            && soc_rsp_in[p].grant_state == MOESI_S && clean && !soc_rsp_in[p].dirty;

        // The optional die-zero producer reports its *actual* mounted
        // home-slice index, not the requestor or a constant-zero source.
        // The mesh decoding ORs header poison into UE, so ERR requires
        // both pin flags. Keep authentic CE on data or UE; a corrected
        // word may coexist with a different uncorrectable word in a row.
        wire stock_error = soc_rsp_in[p].rsp_op == COH_RSP_ERR
            && soc_rsp_in[p].grant_state == MOESI_I && no_data && !soc_rsp_in[p].dirty
            && soc_rsp_in[p].poison && soc_rsp_in[p].ecc_ue;
        wire stock_nack = soc_rsp_in[p].rsp_op == COH_RSP_NACK
            && soc_rsp_in[p].grant_state == MOESI_I && no_data && clean && !soc_rsp_in[p].dirty
            && !soc_rsp_in[p].ecc_ce;
        wire matching_owner = soc_rsp_in[p].src_node == L2_NODE_ID_W'(accepted_home_q)
            && soc_rsp_in[p].dst_node == NODE && soc_rsp_in[p].txn_id == accepted_req_q.txn_id
            && soc_rsp_in[p].addr == accepted_req_q.addr && soc_rsp_in[p].sector_mask == accepted_req_q.sector_mask;
        wire matching_return = state_q == WAIT_SOC && !fault_q && matching_owner
            && (shared_data || stock_error || stock_nack);

"""

ASSERT_OLD = """                if (idle_available[p] && legal_offer[p] && !conflicts && !tie)
                    assert (capture[p]);
                if (legal_offer[p] && conflicts)
                    assert (!capture[p]);
"""
ASSERT_NEW = """                if (fresh_eligible[p] && !tie)
                    assert (capture[p]);
                if (legal_offer[p] && (!media_open || slice_parked[home] || conflicts || home_conflicts))
                    assert (!capture[p]);
                if (capture[p] && lawful)
                    assert (media_open && !slice_parked[home] && !conflicts && !home_conflicts);
                if (stock_pay)
                    assert ($onehot({shared_data,stock_error,stock_nack}));
"""


def project(raw):
    if sha256(raw).hexdigest() != PIN:
        raise ValueError("expected exact tracked P115 lower-only core guard")
    s = raw.decode("ascii")
    module = "module " + OLD + " import VX_l2_moesi_pkg::*;"
    port = "    output wire [1:0] core_protocol_fault\n"
    comments = s[s.index("//\n"):s.index(module)]
    begin = s.index("        logic success_kind;\n")
    end = s.index("        // Refuse a wrong or early head", begin)
    old_return = s[begin:end]
    reset = "                accepted_req_q <= '0;\n"
    take = "                            accepted_req_q <= core_req_in[p];\n"
    capture_check = "                    assert (state_q == OFFER_SOC && soc_req_out[p] == check_captured_req_q);\n"
    global_line = "            assert (!(stock_live[0] && stock_live[1] && stock_line[0] == stock_line[1]));\n"
    edits = (
        (comments, DESCRIPTION),
        (module, "module " + NEW + " import VX_l2_moesi_pkg::*;"),
        (port, port.rstrip("\n") + ",\n\n    input wire media_open,\n    input wire [1:0] slice_parked\n"),
        ("    localparam logic [1:0] LOWER_SECTOR = 2'b01;\n",
         "    localparam logic [1:0] UPPER_SECTOR = 2'b10;\n"),
        ("        return op == COH_REQ_GETS || op == COH_REQ_GETM || op == COH_REQ_PUTM;\n",
         "        return op == COH_REQ_GETS;\n"),
        (TIE_BASE, TIE_NEW),
        ("        l2_coh_req_t accepted_req_q;\n",
         "        l2_coh_req_t accepted_req_q;\n        logic accepted_home_q;\n"),
        (LAW_OLD, LAW_NEW),
        (ADMIT_OLD, ADMIT_NEW),
        (old_return, RETURN_NEW),
        (reset, reset + "                accepted_home_q <= 1'b0;\n"),
        (take, take + "                            accepted_home_q <= home;\n"),
        (capture_check, """                    assert (state_q == OFFER_SOC && soc_req_out[p] == check_captured_req_q
                        && accepted_home_q == 1'(l2_hash_slice_id(check_captured_req_q.addr, 1'b0)));
"""),
        (ASSERT_OLD, ASSERT_NEW),
        (global_line, global_line + "            assert (!(stock_transport[0] && stock_transport[1] && stock_home[0] == stock_home[1]));\n"),
    )
    for before, after in edits:
        if s.count(before) != 1 or after in s:
            raise ValueError("missing or aliased P115 projection site")
        s = s.replace(before, after, 1)
    inverse = s
    for before, after in reversed(edits):
        if inverse.count(after) != 1:
            raise ValueError("missing or aliased P129 inverse site")
        inverse = inverse.replace(after, before, 1)
    if inverse.encode("ascii") != raw:
        raise ValueError("upper-only projection did not restore exact tracked P115")
    return s.encode("ascii"), len(edits)


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("source", type=Path)
    cli.add_argument("out", type=Path)
    args = cli.parse_args()
    if args.out.name != NEW + ".sv":
        cli.error(f"exact projected filename is {NEW}.sv")
    body, edits = project(args.source.read_bytes())
    with args.out.open("xb") as target:
        target.write(body)
    print(json.dumps({"input": PIN, "output": sha256(body).hexdigest(), "edits": edits,
                      "inverse": True, "file": args.out.name}, sort_keys=True))


if __name__ == "__main__":
    main()
