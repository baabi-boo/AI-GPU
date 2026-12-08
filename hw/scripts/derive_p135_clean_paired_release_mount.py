#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compose the optional atomic clean paired PUTS mount from exact P133 RTL.

No original module, transport ABI, GETS-only storage path or default route
changes. This emits seven alternative module names with their original ports
and instance hierarchy, plus the same per-role byte inverse as the source pins.
"""

import argparse
import hashlib
import json
from pathlib import Path


POLICY = "VX_l2_clean_paired_release_policy_pkg.sv"
POLICY_SHA256 = "b65bd28f82bed7e3cc1330d4faaced9aed2611c1636f8908d7c106e01334a89d"
POLICY_GIT = "826ed92dcadf0cb4a761175ea594a0095440561a"

# Source basename, output basename, source SHA/Git, output SHA/Git.
ROLES = {
    "guard": (
        "VX_p2_clean_paired_sector_core_guard.sv", "VX_p2_clean_paired_release_core_guard.sv",
        "c65043486d9b763eccbaf49608fd6efa3642875858ce747852c70b6fb15ddef9", "d23344d1d8424a72c12a608d18b5f2e33f341916",
        "ee3db96d7c01f61a0518e8f544e30e97ddd9238dbba9ab2327f71c449cf54313", "8afc261f10fbfcdb05570cf1e628166cee914325",
    ),
    "mesh": (
        "VX_p2_clean_paired_sector_mesh_channel.sv", "VX_p2_clean_paired_release_mesh_channel.sv",
        "10b89122ee93dc7d724e4e76b01602617910d3d09ca2d0a5fb7cbb94bb081e8d", "bab0309510e0673749dc5872515d9d7c6ef54bb3",
        "4613c5dd66a02da817eae25e22c1b16554b196384efc40dd34f063678bf3bbbf", "d2dc32009fa2427a8f8ef2edcdcb487e09fb9dfb",
    ),
    "directory": (
        "VX_l2_clean_paired_permission_dir.sv", "VX_l2_clean_paired_release_dir.sv",
        "ed8925e28096293c2c1d9c1e0b746594c2f57d76a61e1c01b5e4445fefc01152", "af3233d10a0d07cc1817ce9a549e696c50c2fd6f",
        "436ad330aed6875dbcc517a1f403191b79f20b79125b19ff60ca622a095687d5", "516d41f03ebce7200e940bed05554d460a961e08",
    ),
    "coordinator": (
        "VX_l2_clean_paired_permission_coordinator.sv", "VX_l2_clean_paired_release_coordinator.sv",
        "cff137756d3e50e95e63afc29f7db613b70bc1356e6a2a957e474a231c4711b3", "1cd930c5f6c760601d72f154ad95f01acbb64e04",
        "a7ed0dbece11dcc789d6c8349a70dd745cd09be6782f5b5609d963be3cce3b4a", "a19d49488e4d3f2f04579b5a2cae21255904593f",
    ),
    "slice": (
        "VX_l2_clean_paired_permission_slice.sv", "VX_l2_clean_paired_release_slice.sv",
        "a94899981c90088bc883c2c4302eb3cdbf4745e87d4c68e1e892e739d3feb2ef", "6c637f5bc828e9f860259caf6f235a15d72b0d4a",
        "bb69d7d580dde0709dc76d89f301f619be334278e67f4ae6ad84849dc14a7ff1", "c53681d57f8905542a966581d67d7dc82f8451e9",
    ),
    "slices": (
        "VX_p2_clean_paired_permission_rs_slices_top.sv", "VX_p2_clean_paired_release_rs_slices_top.sv",
        "2b9f897b4c5c4abc9738a80d5a36c2faab87283655c425726123c0d3db9322d0", "a4534a653d9574dccfe05cb727d16411a29b5f82",
        "1ab34b273f3a045481da53b78d49330156e88dfaf5dd820b19d8755bea8090b5", "25c26981d2edee31dc2776e4ad6cb07ab12db94f",
    ),
    "top": (
        "VX_p2_clean_paired_permission_guarded_rs_soc_top.sv", "VX_p2_clean_paired_release_guarded_rs_soc_top.sv",
        "c949a5980b298ac138edcdbcd5e8e9ea33058364cb041bb7aeb6f76b8fd6e9e5", "1547765d704e401906a6bc18b1c1a1f09c266bcf",
        "15a3291172fab1143734125b33ca968804d395dee2fe2e9956fb52ca0bbe26ed", "a30dec9e6f29cce30219c7c7b5802d1338e10d7d",
    ),
}

# Anchors include the actual phase and shape checks; existing control and
# full-record handshakes stay byte-identical outside the specified sites.
EDITS = {
    "guard": (
        (
            "module VX_p2_clean_paired_sector_core_guard ",
            "module VX_p2_clean_paired_release_core_guard ",
        ),
        (
            """    // Check the original full physical address before any projection.
    // The trusted home selects window and partition, not the sector.
    function automatic bit paired_sector_request_ok(
        input logic home, input p2_clean_pa_t addr,
        input logic [1:0] mask, input logic [2:0] partition,
        input logic [2:0] trusted_partition,
        input p2_clean_pa_t base, input p2_clean_pa_t limit
    );
        logic [48:0] beat_limit;
        beat_limit = {1'b0, addr} + 49'd64;
        return p2_clean_window_valid(base, limit) && addr[5:0] == 6'd0
            && p2_clean_home_for_addr(addr) == home && partition == trusted_partition
            && p2_clean_mask_matches(addr[6], mask)
            && {1'b0, addr} >= {1'b0, base}
            && beat_limit <= {1'b0, limit} && beat_limit <= P2_CLEAN_PHYSICAL_LIMIT;
    endfunction""",
            """    // The original address determines both the home and the sector span.
    // Only a clean PUTS may name both sectors of the original line.
    function automatic bit paired_sector_request_ok(
        input coh_req_op_e op, input logic home, input p2_clean_pa_t addr,
        input logic [1:0] mask, input logic [2:0] partition,
        input logic [2:0] trusted_partition,
        input p2_clean_pa_t base, input p2_clean_pa_t limit
    );
        return p2_clean_home_for_addr(addr) == home && partition == trusted_partition
            && VX_l2_clean_paired_release_policy_pkg::l2_clean_paired_release_span_ok(
                op == COH_REQ_PUTS, addr, mask, base, limit);
    endfunction""",
        ),
        (
            """            && paired_sector_request_ok(home, core_req_in[p].addr, core_req_in[p].sector_mask,
""",
            """            && paired_sector_request_ok(core_req_in[p].op, home,
                core_req_in[p].addr, core_req_in[p].sector_mask,
""",
        ),
        (
            """                    assert (WINDOWS_OK && core_req_in[p].addr[5:0] == 6'd0
                        && core_req_in[p].sector_mask == (core_req_in[p].addr[6] ? 2'b10 : 2'b01)
                        && core_req_in[p].mig_part_id == TRUSTED_PARTITIONS[home]
                        && {1'b0, core_req_in[p].addr} >= {1'b0, WINDOW_BASE[home]}
                        && ({1'b0, core_req_in[p].addr} + 49'd64) <= {1'b0, WINDOW_END[home]}
                        && ({1'b0, core_req_in[p].addr} + 49'd64) <= P2_CLEAN_PHYSICAL_LIMIT);""",
            """                    assert (WINDOWS_OK && core_req_in[p].mig_part_id == TRUSTED_PARTITIONS[home]
                        && {1'b0, core_req_in[p].addr} >= {1'b0, WINDOW_BASE[home]});
                    if (core_req_in[p].sector_mask == 2'b11) begin
                        assert (core_req_in[p].op == COH_REQ_PUTS && core_req_in[p].addr[6:0] == 7'd0
                            && ({1'b0, core_req_in[p].addr} + 49'd128) <= {1'b0, WINDOW_END[home]}
                            && ({1'b0, core_req_in[p].addr} + 49'd128) <= P2_CLEAN_PHYSICAL_LIMIT);
                    end else begin
                        assert (core_req_in[p].addr[5:0] == 6'd0
                            && core_req_in[p].sector_mask == (core_req_in[p].addr[6] ? 2'b10 : 2'b01)
                            && ({1'b0, core_req_in[p].addr} + 49'd64) <= {1'b0, WINDOW_END[home]}
                            && ({1'b0, core_req_in[p].addr} + 49'd64) <= P2_CLEAN_PHYSICAL_LIMIT);
                    end""",
        ),
        (
            """// Optional die-zero, two-core clean GETS/PUTS in disjoint home regions.
// Either original 64B half may be routed to its actual home, with the
// exact corresponding mask. Both halves still share a 128B transport
// fence. A typed directory above storage owns permission, not this guard.
// No dirty/snoop support.""",
            """// Optional die-zero, two-core clean GETS/PUTS in disjoint home regions.
// Single sectors retain their exact mask. Clean PUTS may also release both
// sectors by the aligned line address. Both halves still share one 128B
// transport fence; the directory owns permission, not this guard.
// No dirty/snoop support.""",
        ),
    ),
    "mesh": (
        (
            "module VX_p2_clean_paired_sector_mesh_channel ",
            "module VX_p2_clean_paired_release_mesh_channel ",
        ),
        (
            "VX_p2_clean_paired_sector_core_guard #(",
            "VX_p2_clean_paired_release_core_guard #(",
        ),
        (
            """    function automatic bit paired_address_ok(
        input logic home, input logic [L2_PA_W-1:0] addr, input logic [1:0] mask
    );
        logic [48:0] beat_end;
        beat_end = {1'b0, addr} + 49'd64;
        return addr[5:0] == '0
            && VX_p2_disjoint_clean_home_policy_pkg::p2_clean_mask_matches(addr[6], mask)
            && VX_p2_disjoint_clean_home_policy_pkg::p2_clean_home_for_addr(addr) == home
            && {1'b0, addr} >= {1'b0, WINDOW_BASE[home]}
            && beat_end <= {1'b0, WINDOW_END[home]}
            && beat_end <= VX_p2_disjoint_clean_home_policy_pkg::P2_CLEAN_PHYSICAL_LIMIT;
    endfunction""",
            """    function automatic bit paired_address_ok(
        input logic allow_paired, input logic home, input logic [L2_PA_W-1:0] addr,
        input logic [1:0] mask
    );
        return VX_p2_disjoint_clean_home_policy_pkg::p2_clean_home_for_addr(addr) == home
            && VX_l2_clean_paired_release_policy_pkg::l2_clean_paired_release_span_ok(
                allow_paired, addr, mask, WINDOW_BASE[home], WINDOW_END[home]);
    endfunction""",
        ),
        (
            "              && paired_address_ok(PHYSICAL_HOME, slice_req[s].addr, slice_req[s].sector_mask));",
            """              && paired_address_ok(slice_req[s].op == COH_REQ_PUTS,
                   PHYSICAL_HOME, slice_req[s].addr, slice_req[s].sector_mask));""",
        ),
        (
            "              && paired_address_ok(PHYSICAL_HOME, slice_rsp[s].addr, slice_rsp[s].sector_mask));",
            """              && paired_address_ok(slice_rsp[s].rsp_op inside {COH_RSP_WB_ACK, COH_RSP_NACK, COH_RSP_ERR},
                   PHYSICAL_HOME, slice_rsp[s].addr, slice_rsp[s].sector_mask));""",
        ),
    ),
    "directory": (
        (
            "module VX_l2_clean_paired_permission_dir ",
            "module VX_l2_clean_paired_release_dir ",
        ),
        (
            """    import VX_l2_moesi_pkg::*;
""",
            """    import VX_l2_moesi_pkg::*;
    import VX_l2_clean_paired_release_policy_pkg::*;
""",
        ),
        (
            """    wire [48:0] cmd_end = {1'b0, cmd_addr} + 49'd64;
    wire cmd_shape = cmd_op inside {CMD_GETS, CMD_PUTS, CMD_INSPECT}
        && cmd_requester < 5'd2 && cmd_addr[5:0] == '0
        && l2_clean_pair_known_bit(^cmd_partition)
        && cmd_sector_mask == (cmd_addr[6] ? 2'b10 : 2'b01)
        && {1'b0, cmd_addr} >= {1'b0, WINDOW_BASE}
        && cmd_end <= {1'b0, WINDOW_END} && cmd_end <= PHYSICAL_END;""",
            """    wire req_paired_release = req_q.op == CMD_PUTS && req_q.sector_mask == 2'b11;
    wire cmd_shape = cmd_op inside {CMD_GETS, CMD_PUTS, CMD_INSPECT}
        && cmd_requester < 5'd2 && l2_clean_pair_known_bit(^cmd_partition)
        && l2_clean_paired_release_span_ok(
            cmd_op == CMD_PUTS, cmd_addr, cmd_sector_mask, WINDOW_BASE, WINDOW_END);""",
        ),
        (
            """    wire l2_clean_pair_edit_t edit = l2_clean_pair_edit(candidate_row, way_ue[candidate_way],
        req_tag, req_q.partition, req_half, req_q.requester, req_q.op == CMD_GETS);""",
            """    wire l2_clean_pair_edit_t edit = req_paired_release
        ? l2_clean_pair_release_both(candidate_row, way_ue[candidate_way], req_tag,
            req_q.partition, req_q.requester)
        : l2_clean_pair_edit(candidate_row, way_ue[candidate_way], req_tag,
            req_q.partition, req_half, req_q.requester, req_q.op == CMD_GETS);""",
        ),
        (
            """                assert (commit_after_q.readers[!req_half] == commit_before_q.readers[!req_half]
                    && commit_after_q.half_live[!req_half] == commit_before_q.half_live[!req_half]);""",
            """                if (req_paired_release) begin
                    assert (l2_clean_pair_release_both_delta_ok(
                        commit_before_q, commit_after_q, req_q.requester));
                end else begin
                    assert (commit_after_q.readers[!req_half] == commit_before_q.readers[!req_half]
                        && commit_after_q.half_live[!req_half] == commit_before_q.half_live[!req_half]);
                end""",
        ),
        (
            """                if (rsp_commit_verified)
""",
            """                if (req_paired_release && rsp_status == RSP_NOT_READER) begin
                    assert (!proof_written_q && !rsp_way_valid && !rsp_commit_verified);
                end
                if (rsp_commit_verified)
""",
        ),
    ),
    "coordinator": (
        (
            "module VX_l2_clean_paired_permission_coordinator ",
            "module VX_l2_clean_paired_release_coordinator ",
        ),
        (
            """    import VX_l2_clean_paired_dir_row_pkg::*;
""",
            """    import VX_l2_clean_paired_dir_row_pkg::*;
    import VX_l2_clean_paired_release_policy_pkg::*;
""",
        ),
        (
            """    function automatic bit request_allowed(input l2_coh_req_t req);
        logic [48:0] beat_end;
        beat_end = {1'b0, req.addr} + 49'd64;
        return l2_clean_pair_known_bit(^req) && req.valid && local_requester(req.src_node, req.src_die)
            && p2_clean_core_op_allowed(req.op) && !req.poison && req.amo_op == L2_AMO_NONE
            && req.dtype == L2_DTYPE_INT32 && req.cmp_data == '0 && req.wdata == '0
            && req.mig_part_id == TRUSTED_PARTITION && req.addr[5:0] == '0
            && req.sector_mask == (req.addr[6] ? 2'b10 : 2'b01)
            && p2_clean_home_for_addr(req.addr) == PHYSICAL_HOME
            && {1'b0, req.addr} >= {1'b0, WINDOW_BASE}
            && beat_end <= {1'b0, WINDOW_END} && beat_end <= P2_CLEAN_PHYSICAL_LIMIT;
    endfunction""",
            """    function automatic bit request_allowed(input l2_coh_req_t req);
        return l2_clean_pair_known_bit(^req) && req.valid && local_requester(req.src_node, req.src_die)
            && p2_clean_core_op_allowed(req.op) && !req.poison && req.amo_op == L2_AMO_NONE
            && req.dtype == L2_DTYPE_INT32 && req.cmp_data == '0 && req.wdata == '0
            && req.mig_part_id == TRUSTED_PARTITION && p2_clean_home_for_addr(req.addr) == PHYSICAL_HOME
            && l2_clean_paired_release_span_ok(
                req.op == COH_REQ_PUTS, req.addr, req.sector_mask, WINDOW_BASE, WINDOW_END);
    endfunction""",
        ),
        (
            """    wire l2_clean_pair_edit_t dir_edit = l2_clean_pair_edit(dir_rsp_before_row, 1'b0,
        req_q.addr[47:7], req_q.mig_part_id, req_q.addr[6], req_q.src_node, wants_read);""",
            """    wire paired_release = req_q.op == COH_REQ_PUTS && req_q.sector_mask == 2'b11;
    wire l2_clean_pair_edit_t dir_edit = paired_release
        ? l2_clean_pair_release_both(dir_rsp_before_row, 1'b0, req_q.addr[47:7],
            req_q.mig_part_id, req_q.src_node)
        : l2_clean_pair_edit(dir_rsp_before_row, 1'b0, req_q.addr[47:7],
            req_q.mig_part_id, req_q.addr[6], req_q.src_node, wants_read);""",
        ),
        (
            "        && dir_edit.status == L2_CLEAN_PAIR_EDIT_WRITE && dir_rsp_after_row == dir_edit.next_row) === 1'b1;",
            """        && dir_edit.status == L2_CLEAN_PAIR_EDIT_WRITE && dir_rsp_after_row == dir_edit.next_row
        && (!paired_release || l2_clean_pair_release_both_delta_ok(
            dir_rsp_before_row, dir_rsp_after_row, req_q.src_node))) === 1'b1;""",
        ),
        (
            """                if (dir_applied) begin
                    assert (dir_rsp_after_row.readers[!half] == dir_rsp_before_row.readers[!half]
                        && dir_rsp_after_row.half_live[!half] == dir_rsp_before_row.half_live[!half]);
                    assert ((dir_rsp_before_row.readers[half] ^ dir_rsp_after_row.readers[half]) == reader_bit
                        && ((dir_rsp_after_row.readers[half] & reader_bit) != '0) == wants_read);
                end""",
            """                if (dir_applied && paired_release) begin
                    assert (!wants_read && !storage_paid_q
                        && l2_clean_pair_release_both_delta_ok(
                            dir_rsp_before_row, dir_rsp_after_row, req_q.src_node));
                end
                if (dir_applied && !paired_release) begin
                    assert (dir_rsp_after_row.readers[!half] == dir_rsp_before_row.readers[!half]
                        && dir_rsp_after_row.half_live[!half] == dir_rsp_before_row.half_live[!half]);
                    assert ((dir_rsp_before_row.readers[half] ^ dir_rsp_after_row.readers[half]) == reader_bit
                        && ((dir_rsp_after_row.readers[half] & reader_bit) != '0) == wants_read);
                end""",
        ),
    ),
    "slice": (
        (
            "module VX_l2_clean_paired_permission_slice ",
            "module VX_l2_clean_paired_release_slice ",
        ),
        (
            "VX_l2_clean_paired_permission_dir #(",
            "VX_l2_clean_paired_release_dir #(",
        ),
        (
            "VX_l2_clean_paired_permission_coordinator #(",
            "VX_l2_clean_paired_release_coordinator #(",
        ),
    ),
    "slices": (
        (
            "module VX_p2_clean_paired_permission_rs_slices_top ",
            "module VX_p2_clean_paired_release_rs_slices_top ",
        ),
        (
            "VX_l2_clean_paired_permission_slice #(",
            "VX_l2_clean_paired_release_slice #(",
        ),
    ),
    "top": (
        (
            "module VX_p2_clean_paired_permission_guarded_rs_soc_top ",
            "module VX_p2_clean_paired_release_guarded_rs_soc_top ",
        ),
        (
            "VX_p2_clean_paired_permission_rs_slices_top #(",
            "VX_p2_clean_paired_release_rs_slices_top #(",
        ),
        (
            "VX_p2_clean_paired_sector_mesh_channel #(",
            "VX_p2_clean_paired_release_mesh_channel #(",
        ),
        (
            """// Optional independent paired clean permissions from either physical core, through
// the single-die 2x1 mesh and actual paired SRAM, into modeled banked RS.""",
            """// Optional independent paired clean permissions and atomic clean release
// of both reader bits, through the real single-die 2x1 mesh and paired
// SRAM. The unchanged modeled RS backing serves single-sector GETS.""",
        ),
    ),
}


def fingerprints(raw: bytes) -> tuple[str, str]:
    header = f"blob {len(raw)}\0".encode("ascii")
    return hashlib.sha256(raw).hexdigest(), hashlib.sha1(header + raw).hexdigest()


def replace_once(text: str, before: str, after: str) -> str:
    if before == after or text.count(before) != 1:
        raise ValueError("missing or ambiguous anchored paired release edit")
    return text.replace(before, after, 1)


def module_interface(text: str, filename: str) -> str:
    name = f"module {filename.removesuffix('.sv')} "
    if text.count(name) != 1:
        raise ValueError("wrong module declaration")
    start = text.index(name) + len(name)
    end = text.index("\n);", start)
    return text[start:end]


def invert(role: str, generated: bytes) -> bytes:
    text = generated.decode("ascii")
    for before, after in reversed(EDITS[role]):
        text = replace_once(text, after, before)
    return text.encode("ascii")


def project(role: str, raw: bytes) -> tuple[str, bytes, dict]:
    old, new, src_sha, src_git, dst_sha, dst_git = ROLES[role]
    if fingerprints(raw) != (src_sha, src_git):
        raise ValueError(f"{role}: input differs from the exact P133 source")
    original = raw.decode("ascii")
    modified = original
    for before, after in EDITS[role]:
        if after in modified:
            raise ValueError(f"{role}: edit already present")
        modified = replace_once(modified, before, after)
    emitted = modified.encode("ascii")
    if invert(role, emitted) != raw:
        raise ValueError(f"{role}: one-to-one inverse did not restore complete input bytes")
    if module_interface(original, old) != module_interface(modified, new):
        raise ValueError(f"{role}: public interface or default geometry changed")
    if fingerprints(emitted) != (dst_sha, dst_git):
        raise ValueError(f"{role}: output differs from sealed paired release source")
    return new, emitted, {
        "source": old,
        "source_sha256": src_sha,
        "source_git_blob": src_git,
        "output": new,
        "output_sha256": dst_sha,
        "output_git_blob": dst_git,
        "bytes": len(emitted),
        "inverse": True,
        "sites": len(EDITS[role]),
    }


def project_all(originals: dict, policy: bytes) -> tuple[dict, dict]:
    if set(originals) != set(ROLES):
        raise ValueError("the seven exact P133 roles are required")
    if fingerprints(policy) != (POLICY_SHA256, POLICY_GIT):
        raise ValueError("wrong standalone paired release policy")
    generated = {}
    receipt = {"policy": {"name": POLICY, "sha256": POLICY_SHA256, "git_blob": POLICY_GIT,
                          "bytes": len(policy)}, "roles": {}}
    for role in ROLES:
        name, output, detail = project(role, originals[role])
        if name in generated:
            raise ValueError("aliased generated filenames")
        generated[name] = output
        receipt["roles"][role] = detail
    return generated, receipt


def main() -> None:
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    for role in (*ROLES, "policy", "out-dir"):
        parser.add_argument("--" + role, type=Path, required=True)
    parser.add_argument("--check", action="store_true", help="compare the seven existing outputs, without writing")
    args = parser.parse_args()

    try:
        if args.policy.name != POLICY:
            raise ValueError("incorrect policy basename")
        originals = {}
        for role, (name, *_) in ROLES.items():
            path = getattr(args, role)
            if path.name != name:
                raise ValueError(f"{role}: incorrect P133 basename")
            originals[role] = path.read_bytes()

        generated, receipt = project_all(originals, args.policy.read_bytes())
        if args.check:
            if {p.name for p in args.out_dir.iterdir()} != set(generated):
                raise ValueError("existing directory does not contain exactly the seven project roles")
        else:
            args.out_dir.mkdir()
        for name, output in generated.items():
            path = args.out_dir / name
            if not args.check:
                with path.open("xb") as stream:
                    stream.write(output)
            if path.read_bytes() != output:
                raise ValueError(f"wrong generated source bytes: {name}")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")

    print(json.dumps(receipt, sort_keys=True))


if __name__ == "__main__":
    main()
