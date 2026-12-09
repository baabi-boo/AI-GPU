#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Replace the wrapper's retired-scope shelf with the reusable drain fence."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN="d78dc194876e8eb57fa6d0a840c5232e8ff46ee16a40d8eb522f609d28cbe37a"

def project(s):
    def one(a,b):
        nonlocal s
        if s.count(a)!=1:raise ValueError(f"unbound P196 prior-witness role {a!r}")
        z=s.replace(a,b,1)
        if z.count(b)!=1 or z.replace(b,a,1)!=s:raise ValueError("non-reversible board edit")
        s=z
    start="    // Samples the settled P189 drain independently of the lower rotate.\n"
    end="    // Keep old fixture telemetry scoped to the actual fourth-independent\n"
    assert s.count(start)==s.count(end)==1
    _,old=s.split(start);body,_=old.split(end)
    one(start+body,"""    // Retain the age of the exact original booked tuple while its
    // already accepted lower owner closes/reopens the physical aperture.
    wire allocation_identity,generation_drain_fence;
    VX_dxa_v2_b2_generation_drain_fence prior_generation_fence (
        .clk,.reset,.old_routes_quiet,
        .independent_fault(ledger_protocol_fault || ledger_transport_fault || ledger_terminal_failed),
        .scope_valid(alloc_current_valid),.scope_epoch(alloc_current_epoch),.scope_base(alloc_current_base),
        .scope_first(alloc_current_first),.scope_last(alloc_current_last),
        .ledger_booked,.ledger_epoch(ledger_booked_epoch),.ledger_base(ledger_booked_base),
        .ledger_first(ledger_first_ticket),.ledger_last(ledger_last_ticket),.ledger_settled(ledger_drained),
        .ledger_sealed(ledger_sealed),.ledger_sealed_epoch,.ledger_sealed_end(ledger_sealed_end_ticket),
        .ledger_host_paid,.ledger_retire_seen,.staged_tail,.qualified_tail,.retired_tail,.slot_live,
        .dispatch_owed,.queue_busy,.scope_identity(allocation_identity),.drain_proven(generation_drain_fence)
    );

""")
    one("        && !warm_post_busy && !third_busy && !fourth_busy && !fourth_post_stock_b_visible && writer_idle;",
        """        && !warm_post_busy && !third_busy && !fourth_busy && !fourth_post_stock_b_visible && writer_idle
        && ((alloc_generation_count != 8'd4) ||
            (fourth_route && fourth_post_host_allowed && !fourth_post_fault));""")
    one("    VX_dxa_v2_b2_generation_window_allocator #(.MAX_GENERATIONS(4)) allocator (",
        "    VX_dxa_v2_b2_generation_window_allocator #(.MAX_GENERATIONS(5)) allocator (")
    return s

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for n in ("source","out"):p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args();raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=PIN:raise ValueError("changed exact P196 scoped client board")
    with a.out.open("x") as f:f.write(project(raw.decode()))

if __name__=="__main__":
    main()
