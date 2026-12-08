#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project optional, epoch-audited fresh stock admissions onto exact P106.

The new foreground lane shares the same modeled RS1 memory as all seven
existing clients. A clean readback is observed-data equality, not authentication.
Run with --emit top for synthesis/DV input and --emit manifest for provenance.
"""
import argparse
import json
import re
import sys
from hashlib import sha256
from pathlib import Path


PRIOR = "VX_dxa_v2_rv64_guarded_role_pair_rs_resident_buffered_snappy_tile"
TOP = "VX_dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile"
AUDITOR = "VX_dxa_v2_guarded_resident_upload_verify"
P106_SHA256 = "feae90fd449093226375d5e52d947d63f550313fa54f8a95c00174eb1fd5246d"
P111_SHA256 = "a23b567e3d9933a0e4bc7f3a4dfc7488bf648a2c5ed951decbb1163d0e6c0c92"

# These port groups deliberately use an explicit allowlist. No new leaf port
# can silently become public or be connected to a same-named product signal.
DIRECT = {
    "clk", "reset", "media_open", "source_transport_fault", "fill_arm_epoch",
    "fill_lease_active", "fill_lease_epoch", "fill_source_prepared",
    "fill_source_b_paid", "fill_source_write_paid_mask", "fill_quarantined",
    "bulk_aw_active", "bulk_aw_window",
}
TAPS = {
    "common_transport_fault": "common_transport_fault || router_protocol_fault[AUDIT_CLIENT]",
    "fill_arm_fire": "fill_arm_valid & fill_arm_ready",
    "fill_checked_release_fire": "fill_release_fire",
    "c0_write_fire": "req_valid[WRITE_CLIENT] && req_ready[WRITE_CLIENT]",
    "c0_write_op": "req_op[WRITE_CLIENT]",
    "c0_write_beat": "req_beat[WRITE_CLIENT]",
    "c0_write_data": "req_data[WRITE_CLIENT]",
    "c0_write_strobe": "req_strobe[WRITE_CLIENT]",
}
PORTS = {
    "audit_cmd_valid", "audit_cmd_ready", "audit_cmd_slot", "audit_cmd_source_epoch",
    "audit_rsp_valid", "audit_rsp_ready", "audit_rsp_slot", "audit_rsp_source_epoch",
    "audit_rsp_status", "audit_rsp_match_mask", "audit_rsp_issued_mask",
    "audit_rsp_paid_mask", "audit_rsp_prefix_bytes", "audit_rsp_fault_beat_valid",
    "audit_rsp_fault_beat", "qualified_source", "qualified_epoch", "audit_slot_parked",
    "audit_slot_transport_fault", "audit_active", "audit_guard_owed", "audit_common_fault",
}
AUDIT_BUS = {
    "guard_req_valid": "req_valid", "guard_req_ready": "req_ready",
    "guard_req_op": "req_op", "guard_req_beat": "req_beat",
    "guard_req_tag": "req_tag", "guard_req_data": "req_data", "guard_req_strobe": "req_strobe",
    "guard_rsp_valid": "guard_rsp_valid", "guard_rsp_ready": "guard_rsp_ready",
    "guard_rsp_op": "rsp_op", "guard_rsp_tag": "rsp_tag", "guard_rsp_data": "rsp_data",
    "guard_rsp_corrected": "rsp_corrected", "guard_rsp_error": "rsp_error",
}
PORT = re.compile(r"\s*(input|output)\s+wire\s+((?:\[[^\]\n]+\]\s*)*)\s*(\w+),?\s*")


def digest(data):
    return sha256(data).hexdigest()


def exact_bytes(path, pinned):
    data = path.read_bytes()
    if digest(data) != pinned:
        raise ValueError(f"source does not match SHA-256 {pinned}: {path}")
    return data


def leaf_ports(leaf):
    start = leaf.index(") (\n") + 4
    header = leaf[start:leaf.index("\n);", start)]
    declared = {}
    for line in header.splitlines():
        if not line.strip():
            continue
        match = PORT.fullmatch(line)
        if not match:
            raise ValueError("unexpected audited leaf port: " + line)
        direction, width, name = match.groups()
        if name in declared:
            raise ValueError("duplicate port: " + name)
        declared[name] = (direction, width.strip())
    groups = [DIRECT, set(TAPS), PORTS, set(AUDIT_BUS)]
    expected = set.union(*groups)
    if sum(map(len, groups)) != len(expected) or set(declared) != expected or len(declared) != 57:
        raise ValueError("leaf pins do not exactly partition the audited bus and admission contract")
    return declared


def project(source, leaf):
    """Produce one optional top; the old source is exactly recoverable."""
    if digest(source) != P106_SHA256 or digest(leaf) != P111_SHA256:
        raise ValueError("expected immutable P106 product and P111 auditor")
    old = source.decode("ascii")
    new = old
    declarations = leaf_ports(leaf.decode("ascii"))
    edits = []

    def replace(name, before, after):
        nonlocal new
        if not before or before == after or new.count(before) != 1 or after in new:
            raise ValueError(f"{name}: missing or ambiguous forward anchor")
        new = new.replace(before, after, 1)
        edits.append((name, before, after))

    replace("optional module identity", "module " + PRIOR + " import", "module " + TOP + " import")
    replace("private foreground client", "localparam integer FOREGROUND_CLIENTS = 7,",
            "localparam integer FOREGROUND_CLIENTS = 8,")
    fields = []
    for name, (direction, width) in declarations.items():
        if name in PORTS:
            decl = " ".join(x for x in (direction, "wire", width, name) if x)
            fields.append("    " + decl + ",")
    anchor = "    input wire fill_bind_valid,"
    replace("typed audit interface", anchor,
            "    // Independent readback of a still-exclusively held upload.\n"
            + "\n".join(fields) + "\n\n" + anchor)
    anchor = "    localparam integer SCALAR_CLIENT = 3;"
    replace("route index", anchor, anchor + "\n    localparam integer AUDIT_CLIENT = 7;")
    anchor = "    VX_dxa_v2_guarded_resident_source_select #("
    gate = """    wire [1:0] audited_source_prepared;
    for (genvar s = 0; s < 2; ++s) begin : g_audited_stock_admission
        // The existing selector's registered route is zero for all IDLE
        // candidates. Once it reserves this exact slot, preserve its raw
        // lender conditions: a later audit diagnostic cannot revoke or
        // manufacture an already-exposed stock/loan offer.
        assign audited_source_prepared[s] = fill_source_prepared[s]
            && (route_mask[s] || (qualified_source[s]
                && qualified_epoch[s] == fill_lease_epoch[s]));
    end

"""
    replace("fresh candidate predicate", anchor, gate + anchor)
    replace("selector input only",
            ".source_prepared(fill_source_prepared), .source_lease_active(fill_lease_active),",
            ".source_prepared(audited_source_prepared), .source_lease_active(fill_lease_active),")
    anchor = "    assign rsp_op[WRITE_CLIENT] = {1'b0, fg_rsp_write[WRITE_CLIENT]};"
    replace("typed c7 response", anchor,
            anchor + "\n    assign rsp_op[AUDIT_CLIENT] = {1'b0, fg_rsp_write[AUDIT_CLIENT]};")

    connections = []
    for name in declarations:
        if name in AUDIT_BUS:
            connections.append(f".{name}({AUDIT_BUS[name]}[AUDIT_CLIENT])")
        elif name in TAPS:
            connections.append(f".{name}({TAPS[name]})")
        else:
            connections.append("." + name)
    anchor = "    VX_hbm3e_banked_guarded_rs_span_service #("
    instance = ("    // Observe the actual guarded writer, not AXI data before its final acceptance.\n"
                "    // c7 is a separate debt in the SAME memory as metadata c4/5 and payload c6.\n"
                "    " + AUDITOR + " #(\n"
                "        .GUARD_TAG_WIDTH(GUARD_TAG_BITS), .SOURCE_BASE(SOURCE_BASE)\n"
                "    ) u_audit (\n        " + ",\n        ".join(connections) + "\n    );\n\n")
    replace("audit integration", anchor, instance + anchor)
    anchor = ".fg_req_write({dxa_req_write, req_op[SCALAR_CLIENT] == 2'd1, 3'b001}),"
    replace("c7 is physically read-only", anchor,
            ".fg_req_write({1'b0, dxa_req_write, req_op[SCALAR_CLIENT] == 2'd1, 3'b001}),")
    anchor = "    // Descriptor fields are not duplicated in the selector."
    checks = """    assert property (@(posedge clk) disable iff (reset)
        req_valid[AUDIT_CLIENT] |-> req_op[AUDIT_CLIENT] == 2'd0
                               && req_data[AUDIT_CLIENT] == '0 && req_strobe[AUDIT_CLIENT] == '0);
    assert property (@(posedge clk) disable iff (reset)
        scope_reserve_fire |-> !scope_valid && (route_mask == '0)
             && fill_source_prepared[bind_slot] && qualified_source[bind_slot]
             && qualified_epoch[bind_slot] == bind_source_epoch);
"""
    replace("admission and client invariants", anchor, checks + anchor)
    recovered = new
    for name, before, after in reversed(edits):
        if recovered.count(after) != 1:
            raise ValueError(f"{name}: missing or ambiguous inverse anchor")
        recovered = recovered.replace(after, before, 1)
    if recovered.encode("ascii") != source:
        raise ValueError("inverse did not reproduce the full original P106 source")
    result = new.encode("ascii")
    manifest = dict(
        artifact=TOP + ".sv", source_sha256=P106_SHA256, audit_leaf_sha256=P111_SHA256,
        projected_sha256=digest(result), inverse_verified=True, edit_count=len(edits),
        edits=[name for name, _, _ in edits], external_audit_ports=sorted(PORTS),
        auditor_connections=len(connections), audit_client=7, foreground_clients=8,
        prior_p66_and_c6_path_retained=True,
    )
    return result, manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--p106", type=Path, required=True)
    parser.add_argument("--auditor", type=Path, required=True)
    parser.add_argument("--emit", choices=("top", "manifest"), required=True)
    args = parser.parse_args()
    source = exact_bytes(args.p106, P106_SHA256)
    leaf = exact_bytes(args.auditor, P111_SHA256)
    top, manifest = project(source, leaf)
    if args.emit == "top":
        sys.stdout.buffer.write(top)
    else:
        print(json.dumps(manifest, sort_keys=True))


if __name__ == "__main__":
    main()
