#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project only the frozen optional P126 stock top to the P127 route owner."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

OLD = "VX_dxa_stock_failed_source_binder_custody"
NEW = "VX_dxa_stock_failed_source_route_custody"
BASE = "ee6bbab2d7deb93e72a477fce1ee892c7f5078dde2d596c7a7df92f6f44682d1"
SELECTOR = "VX_dxa_v2_guarded_resident_source_select"
NEW_SELECTOR = "VX_dxa_resident_source_select_failed_custody"
SCOPE = {
    "slot": "", "source_epoch": "[31:0]", "group_epoch": "[31:0]",
    "source_base": "[31:0]", "source_end": "[31:0]", "member_seq": "[1:0][31:0]",
    "metadata_base": "[31:0]", "metadata_end": "[31:0]",
}
TAGS = dict.fromkeys(("tag", "prior_tag", "lender_tag", "maintenance_tag"), "[31:0]")
PORTS = [
    ("input", "", "cmd_valid"), ("output", "", "cmd_ready"),
    *[("input", width, f"cmd_{field}") for field, width in (TAGS | SCOPE).items()],
    ("output", "", "result_valid"), ("input", "", "result_ready"),
    *[("output", width, f"result_{field}") for field, width in (TAGS | SCOPE).items()],
    ("output", "[1:0]", "result_status"),
    *[("output", "", n) for n in (
        "result_before_live", "result_after_failed", "selector_failed",
        "taken", "ack_fire", "current_safe", "busy", "stopped", "fault",
    )],
]
def wire(direction, width, name):
    return "    " + direction + " wire " + (width + " " if width else "") + name

def packed(prefix, fields=SCOPE):
    return "{" + ", ".join(prefix + field for field in fields) + "}"

scope_now = {
    "slot": "selected_slot", "source_epoch": "selected_source_epoch",
    "group_epoch": "selected_group_epoch", "source_base": "selected_source_base",
    "source_end": "selected_source_end", "member_seq": "selected_seq",
    "metadata_base": "selected_metadata_base", "metadata_end": "selected_metadata_end",
}
ACK_FLAGS = {
    "ack_valid": "p127_ack_valid", "ack_ready": "p127_ack_ready",
    "ack_before_live": "p127_ack_before_live",
    "ack_after_failed_custody": "p127_ack_after_failed", "ack_status": "p127_ack_status",
}
selector_ports = {
    "binder_failed": "p127_binder_held",
    "binder_epoch": "loan_adapter_epoch",
    "lender_failed_held": "p125_lender_failed_held",
    "current_safe": "p127_current_safe",
    "hard_fault": "p127_predecessor_fault",
    "apply": "p127_apply", "permit": "p127_current_safe", "ready": "p127_lower_ready", "take": "p127_taken",
    **{field: "p127_lower_" + field for field in SCOPE},
    "failed_held": "p127_selector_failed", "integrity_fault": "p127_lower_fault",
    **{f"ack_{field}": "p127_ack_" + field for field in SCOPE}, **ACK_FLAGS,
}
owner_ports = {
    "clk": "clk", "reset": "reset",
    "binder_receipt_paid": "p126_result_valid && p126_result_ready",
    "binder_receipt_status": "p126_result_status",
    "binder_receipt_before_parked": "p126_result_before_parked",
    "binder_receipt_after_failed": "p126_result_after_failed_custody",
    "binder_receipt_tags": "{p126_result_tag, p126_result_prior_tag, p126_result_maintenance_tag}",
    "binder_receipt_identity": packed("p126_result_", list(SCOPE)[:-2]),
    "actual_scope": "{" + ", ".join(scope_now.values()) + "}",
    "actual_lenders": "{fill_lease_active, fill_lease_epoch, fill_source_prepared, p125_lender_loaned, "
                      "p125_lender_failed_held, fill_source_write_paid_mask, fill_source_b_paid}",
    "binder_and_stock_retained": "p127_binder_held",
    "selector_failed": "p127_selector_failed",
    "current_safe": "p127_current_safe",
    "hard_fault": "p127_predecessor_fault || p127_lower_fault",
    "cmd_valid": "p127_cmd_valid", "cmd_ready": "p127_cmd_ready", "cmd_tag": "p127_cmd_tag",
    "cmd_prior_tags": packed("p127_cmd_", list(TAGS)[1:]),
    "cmd_scope": packed("p127_cmd_"),
    "lower_ready": "p127_lower_ready", "lower_apply": "p127_apply", "lower_scope": packed("p127_lower_"),
    "ack_valid": "p127_ack_valid", "ack_ready": "p127_ack_ready", "ack_scope": packed("p127_ack_"),
    "ack_before_live": "p127_ack_before_live", "ack_after_failed": "p127_ack_after_failed",
    "ack_status": "p127_ack_status",
    "result_valid": "p127_result_valid", "result_ready": "p127_result_ready", "result_tag": "p127_result_tag",
    "result_prior_tags": packed("p127_result_", list(TAGS)[1:]), "result_scope": packed("p127_result_"),
    "result_status": "p127_result_status", "result_before_live": "p127_result_before_live",
    "result_after_failed": "p127_result_after_failed",
    "fault": "p127_owner_fault", "busy": "p127_busy", "stopped": "p127_stopped",
}

LOWER_TAIL = "        .scope_reserve_fire, .route_joint_fire, .scope_clear_fire, .protocol_fault(selector_protocol_fault)\n"
LOWER_DECL = "    wire [1:0] audited_source_prepared;\n"
INSERT_OWNER = "    VX_hbm3e_banked_guarded_rs_span_service #(\n"
ROUTE_BLOCK = """
    // Selected stock stays in the failure scope. The lower selector's
    // original live ownership and transport contribution remain visible.
    wire p127_predecessor_fault = p126_hard_fault || p126_fault || selector_protocol_fault;
    wire p127_binder_held = p126_bound && loan_adapter_active && loan_adapter_epoch == selected_group_epoch
                        && p126_binder_owned_failed && !p126_binder_parked && p126_binder_failed_custody;
    assign p127_current_safe = p127_binder_held && p126_current_safe && !p127_predecessor_fault
                            && !p127_lower_fault && !p126_busy && !p126_result_valid
                            && !p126_apply && !p126_ack_valid;
    assign p127_ack_fire = p127_ack_valid && p127_ack_ready;
    assign p127_fault = p127_owner_fault || p127_lower_fault;

    VX_dxa_failed_source_route_custody_owner u_route_custody (
""" + ",\n".join(f"        .{k}({v})" for k, v in owner_ports.items()) + """
    );
`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset) p127_apply == p127_taken);
    assert property (@(posedge clk) disable iff (reset)
        p127_taken |-> p127_current_safe && scope_valid && scope_live && !p127_selector_failed
        && !scope_clear_fire && !route_joint_fire && !scope_reserve_fire && !loan_release_valid
        && !group_retire_fire && fill_release_fire == 0);
    assert property (@(posedge clk) disable iff (reset)
        p127_taken |=> p127_selector_failed && scope_valid && scope_live && p127_binder_held
        && $stable({selected_slot, selected_source_epoch, selected_group_epoch, selected_seq,
                    selected_source_base, selected_source_end, selected_metadata_base, selected_metadata_end,
                    route_mask, fill_lease_active, fill_lease_epoch, fill_source_write_paid_mask, fill_source_b_paid}));
`endif

"""
NEW_WIRES = """    wire p127_apply, p127_lower_ready, p127_ack_valid, p127_ack_ready, p127_lower_fault, p127_owner_fault;
    wire p127_ack_before_live, p127_ack_after_failed;
    wire [1:0] p127_ack_status;
""" + "".join(wire("", width, "p127_" + channel + "_" + field).replace("     wire", "    wire", 1) + ";\n"
              for channel in ("lower", "ack") for field, width in SCOPE.items())

def once(s, old, new):
    if s.count(old) != 1:
        raise ValueError(f"nonunique anchor: {old!r}")
    return s.replace(old, new, 1)

def project(raw):
    if sha256(raw).hexdigest() != BASE:
        raise ValueError("not the exact verified optional P126 stock top")
    marker = "    input wire p126_cmd_valid,\n"
    plan = [
        (f"module {OLD} ", f"module {NEW} "),
        (marker, "\n".join(wire(direction, width, "p127_" + name)+"," for direction, width, name in PORTS)
                 + "\n" + marker),
        (LOWER_DECL, NEW_WIRES + LOWER_DECL),
        (f"    {SELECTOR} #(", f"    {NEW_SELECTOR} #("),
        (LOWER_TAIL, LOWER_TAIL.rstrip("\n") + ",\n" +
            ",\n".join(f"        .route_custody_{k}({v})" for k, v in selector_ports.items()) + "\n"),
        (INSERT_OWNER, ROUTE_BLOCK + INSERT_OWNER),
    ]
    origin = raw.decode("utf-8")
    out = origin
    for before, after in plan:
        out = once(out, before, after)
    rewind = out
    for before, after in reversed(plan):
        rewind = once(rewind, after, before)
    if rewind != origin:
        raise ValueError("P127 top cannot reconstruct its exact optional P126 ancestor")
    return out.encode("utf-8"), len(plan)

def main():
    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("source", type=Path)
    p.add_argument("output", type=Path)
    a = p.parse_args()
    if a.source.name != OLD + ".sv" or a.output.name != NEW + ".sv":
        raise ValueError("wrong frozen top role")
    generated, sites = project(a.source.read_bytes())
    with a.output.open("xb") as target:
        target.write(generated)
    print(json.dumps({"input_sha256": BASE, "output_sha256": sha256(generated).hexdigest(),
                      "inverse_sites": sites, "added_pins": len(PORTS)}))

if __name__ == "__main__":
    main()
