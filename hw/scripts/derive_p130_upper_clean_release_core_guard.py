#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the optional P130 upper clean read/release ingress from exact P129."""

import argparse
from hashlib import sha256
import json
from pathlib import Path


OLD = "VX_p2_upper_clean_core_guard"
NEW = "VX_p2_upper_clean_release_core_guard"
PIN = "e863ab00d3572bddd1700880222f6eb9e10c47fae4b11061591d6ce7f275a18e"

EDITS = (
    ("""// Optional die-zero, two-core admission for an upper-only clean GETS subset.
// The mounted real mesh still uses the 128-byte directory identity, while
// the selected paired-sector SRAM row stores one distinct upper 64B sector.
// Do not admit lower or writable operations, or invent a snoop/release path.
""", """// Optional die-zero, two-core upper clean GETS/PUTS admission.
// The mounted real mesh still uses one 128-byte directory identity while
// the paired SRAM can address the individual upper 64B sector. PUTS is
// an exact clean reader release. Only the real directory owns approval;
// this guard cannot infer a sharer, commit an update or generate WB_ACK.
// Do not admit lower, writable, or snoop operations in this profile.
"""),
    ("module " + OLD + " import", "module " + NEW + " import"),
    ("        return op == COH_REQ_GETS;",
     "        return op == COH_REQ_GETS || op == COH_REQ_PUTS;"),
    ("""        wire matching_return = state_q == WAIT_SOC && !fault_q && matching_owner
            && (shared_data || stock_error || stock_nack);""",
     """        // Both ops can receive a clean denial or a genuine canonical
        // ECC failure from their home (including directory UE on PUTS).
        // Release success carries no SRAM data or ECC outcome; DATA_S
        // cannot pay PUTS, and WB_ACK cannot pay GETS.
        wire stock_wb_ack = soc_rsp_in[p].rsp_op == COH_RSP_WB_ACK
            && soc_rsp_in[p].grant_state == MOESI_I && no_data && clean && !soc_rsp_in[p].dirty
            && !soc_rsp_in[p].ecc_ce;
        wire read_owed = accepted_req_q.op == COH_REQ_GETS;
        wire release_owed = accepted_req_q.op == COH_REQ_PUTS;
        wire matching_return = state_q == WAIT_SOC && !fault_q && matching_owner
            && ((read_owed && shared_data) || (release_owed && stock_wb_ack)
                || ((read_owed || release_owed) && (stock_error || stock_nack)));"""),
    ("""                if (stock_pay)
                    assert ($onehot({shared_data,stock_error,stock_nack}));""",
     """                if (stock_pay) begin
                    assert ($onehot({shared_data,stock_error,stock_nack,stock_wb_ack}));
                    if (stock_wb_ack)
                        assert (accepted_req_q.op == COH_REQ_PUTS);
                    if (accepted_req_q.op == COH_REQ_PUTS)
                        assert (stock_wb_ack || stock_error || stock_nack);
                    else
                        assert (accepted_req_q.op == COH_REQ_GETS && !stock_wb_ack);
                end"""),
)


def exact_once(source, old, new):
    if old == new or source.count(old) != 1:
        raise ValueError("missing or ambiguous P130 source-bound edit")
    return source.replace(old, new, 1)


def project(original):
    if sha256(original).hexdigest() != PIN:
        raise ValueError("not the exact retained P129 upper clean guard")
    old = original.decode("ascii")
    new = old
    for before, after in EDITS:
        new = exact_once(new, before, after)
    inverse = new
    for before, after in reversed(EDITS):
        inverse = exact_once(inverse, after, before)
    if inverse != old:
        raise ValueError("P130 overlay did not restore all original P129 bytes")
    return new.encode("ascii")


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.source.name != OLD + ".sv" or args.output.name != NEW + ".sv":
        parser.error("use the exact P129 input and a fresh P130 output filename")
    raw = project(args.source.read_bytes())
    with args.output.open("xb") as sink:
        sink.write(raw)
    print(json.dumps({"input": PIN, "output": sha256(raw).hexdigest(), "edits": len(EDITS),
                      "inverse": True, "file": args.output.name}, sort_keys=True))


if __name__ == "__main__":
    main()
