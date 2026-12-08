#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Mount disjoint lower/upper clean homes on the exact P130 local mesh.

Only the optional shell is projected. Keeping one parameter tuple from
the public shell to admission, both directory slices and the paired
storage backend does not change the original protocol or physical links.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path

PREFIX = "VX_p2_upper_clean_release_"
P131 = "VX_p2_disjoint_clean_"
SOC = PREFIX + "guarded_rs_soc_top"
MESH = PREFIX + "mesh_channel"
SLICES = PREFIX + "rs_slices_top"
SOC_OUT = P131 + "guarded_rs_soc_top"
MESH_OUT = P131 + "mesh_channel"
SLICES_OUT = P131 + "rs_slices_top"
PINS = {
    SOC: "66cda47404343be61f0654b00f558e5563bf74ca8972c5c12da92a690e786a78",
    MESH: "1ac260a5196f01b7a8013117d2f5904e42a397d689fc12cdce4e14480b9b19f5",
    SLICES: "b2760f30d65ed13aa1fb812077ef702233b2d3a40a7c328c3d727b1a12914e9f",
}

POLICY = "VX_p2_disjoint_clean_home_policy_pkg"
PARAMETERS = f"""#(
    parameter {POLICY}::p2_clean_partitions_t TRUSTED_PARTITIONS = {{3'd6, 3'd1}},
    parameter {POLICY}::p2_clean_windows_t WINDOW_BASE = {{48'h0000_ffff_ff00, 48'h0000_0000_2000}},
    parameter {POLICY}::p2_clean_windows_t WINDOW_END = {{48'h0001_0000_0000, 48'h0000_0000_2100}}
) ("""
OLD_SLICES_LOCAL = """    localparam integer NUM_SLICES = 2;
    localparam logic [NUM_SLICES-1:0][2:0] TRUSTED_PARTITIONS = {3'd6, 3'd1};
    localparam logic [NUM_SLICES-1:0][47:0] WINDOW_BASE =
        {48'h0000_ffff_ff00, 48'h0000_0000_2000};
    localparam logic [NUM_SLICES-1:0][47:0] WINDOW_END =
        {48'h0001_0000_0000, 48'h0000_0000_2840};

    wire [1:0] coherent_configuration_ok, coherent_busy, backend_busy, backend_parked;"""
NEW_SLICES_LOCAL = """    localparam integer NUM_SLICES = 2;

    wire [1:0] coherent_configuration_ok, coherent_busy, backend_busy, backend_parked;"""


def declaration(old, new, imported):
    return (f"module {old} import {imported}; (",
            f"module {new} import {imported}; {PARAMETERS}")


def child(old, new, instance):
    return (
        f"    {old} {instance} (\n",
        f"""    {new} #(
        .TRUSTED_PARTITIONS(TRUSTED_PARTITIONS), .WINDOW_BASE(WINDOW_BASE), .WINDOW_END(WINDOW_END)
    ) {instance} (
""",
    )


PRIMITIVE_IMPORT = "VX_l2_moesi_pkg::*, VX_noc_pkg::*"
EDITS = {
    SOC: (SOC_OUT, (
        ("// Optional real upper clean reads/releases from either physical core, through\n",
         "// Optional disjoint lower/upper clean homes from either physical core, through\n"),
        declaration(SOC, SOC_OUT, PRIMITIVE_IMPORT),
        ("""    wire guard_configuration_ok, typed_configuration_ok;

    assign configuration_ok = guard_configuration_ok && typed_configuration_ok;
""",
         f"""    wire guard_configuration_ok, typed_configuration_ok;
    wire profile_windows_ok = {POLICY}::p2_clean_pair_valid(WINDOW_BASE, WINDOW_END);

    // Static geometry qualifies both halves of the format handshake only.
    // The unchanged backend PHY keeps its command, refresh and return paths.
    wire mounted_media_format_valid = profile_windows_ok && media_format_valid;
    wire mounted_media_format_ready;
    assign media_format_ready = profile_windows_ok && mounted_media_format_ready;
    assign configuration_ok = profile_windows_ok && guard_configuration_ok && typed_configuration_ok;
"""),
        child(MESH, MESH_OUT, "u_transport"),
        child(SLICES, SLICES_OUT, "u_coherent_slices"),
        ("        .media_format_valid, .media_format_ready, .media_format, .storage_format,\n",
         """        .media_format_valid(mounted_media_format_valid),
        .media_format_ready(mounted_media_format_ready), .media_format, .storage_format,
"""),
    )),
    MESH: (MESH_OUT, (
        ("// The optional host side permits only clean upper GETS and PUTS in a mounted\n",
         "// The optional host side permits clean GETS and PUTS in disjoint homes of a mounted\n"),
        declaration(MESH, MESH_OUT, PRIMITIVE_IMPORT),
        child(PREFIX + "core_guard", P131 + "core_guard", "u_admission"),
        ("""        wire request_paid = slice_req[s].valid && slice_req_ready[s];
        assert property (@(posedge clk) disable iff (reset)
            request_paid |-> slice_req[s].op inside {COH_REQ_GETS, COH_REQ_PUTS} && !slice_req[s].src_die
              && slice_req[s].addr[6:0] == 7'h40 && slice_req[s].sector_mask == 2'b10
              && 1'(l2_hash_slice_id(slice_req[s].addr, 1'b0)) == 1'(s));
        assert property (@(posedge clk) disable iff (reset)
            slice_rsp[s].valid && slice_rsp_ready[s] |-> slice_rsp[s].src_node == L2_NODE_ID_W'(s)
              && slice_rsp[s].addr[6:0] == 7'h40 && slice_rsp[s].sector_mask == 2'b10);
""",
         f"""        localparam logic PHYSICAL_HOME = 1'(s);
        wire request_paid = slice_req[s].valid && slice_req_ready[s];
        assert property (@(posedge clk) disable iff (reset)
            request_paid |-> slice_req[s].op inside {{COH_REQ_GETS, COH_REQ_PUTS}} && !slice_req[s].src_die
              && slice_req[s].mig_part_id == TRUSTED_PARTITIONS[s]
              && {POLICY}::p2_clean_mask_matches(PHYSICAL_HOME, slice_req[s].sector_mask)
              && {POLICY}::p2_clean_home_address_ok(
                   PHYSICAL_HOME, slice_req[s].addr, WINDOW_BASE[s], WINDOW_END[s]));
        assert property (@(posedge clk) disable iff (reset)
            slice_rsp[s].valid && slice_rsp_ready[s] |-> slice_rsp[s].src_node == L2_NODE_ID_W'(s)
              && {POLICY}::p2_clean_mask_matches(PHYSICAL_HOME, slice_rsp[s].sector_mask)
              && {POLICY}::p2_clean_home_address_ok(
                   PHYSICAL_HOME, slice_rsp[s].addr, WINDOW_BASE[s], WINDOW_END[s]));
"""),
    )),
    SLICES: (SLICES_OUT, (
        ("""// Opt-in upper clean typed slice mount behind the real P2 mesh.
// These two local slices have no dirty/coherent lower-sector or snoop
// service. Their original directory/order and modeled RS storage paths
// are unchanged except exact upper GETS and genuine UE response coding.
""",
         """// Opt-in disjoint clean typed slice mount behind the real P2 mesh.
// Home 0 accepts the lower half only and home 1 accepts the upper half
// only. Clean GETS and directory-only PUTS never alias the other half.
// There is no dirty or snoop service in this mount.
"""),
        declaration(SLICES, SLICES_OUT, "VX_l2_moesi_pkg::*"),
        (OLD_SLICES_LOCAL, NEW_SLICES_LOCAL),
        ("        VX_l2_coh_upper_clean_release_typed_slice_top #(",
         "        VX_l2_coh_disjoint_clean_release_typed_slice_top #("),
        ("""    // Parameter/ownership/window policy in this backend is unchanged from
    // the mounted typed-storage profile. Directory proof supplies PUTM
    // authority, and only that per-slice wire feeds the backend command.
""",
         """    // One existing paired-storage owner, with the same physical home tuple
    // as both directory slices. Retain the typed ABI; this clean profile
    // offers GETS only to storage and cannot authorize PUTM.
"""),
        child("VX_p2_upper_clean_rs_storage_backend", P131 + "rs_storage_backend", "u_storage"),
    )),
}


def replace_unique(contents, old, new):
    if contents.count(old) != 1:
        raise ValueError(f"nonunique disjoint mount anchor: {old!r}")
    return contents.replace(old, new, 1)


def invert(role, derived):
    contents = derived.decode("utf-8")
    for old, new in reversed(EDITS[role][1]):
        contents = replace_unique(contents, new, old)
    return contents.encode("utf-8")


def project(role, original):
    if sha256(original).hexdigest() != PINS[role]:
        raise ValueError(f"not the exact P130 mounted source for {role}")
    target, edits = EDITS[role]
    contents = original.decode("utf-8")
    for old, new in edits:
        contents = replace_unique(contents, old, new)
    result = contents.encode("utf-8")
    if invert(role, result) != original:
        raise ValueError(f"failed byte-exact P130 inverse for {role}")
    return target, result, len(edits)


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    for arg in ("soc", "mesh", "slices", "out-dir"):
        parser.add_argument("--" + arg, type=Path, required=True)
    parser.add_argument("--check", action="store_true", help="compare existing outputs without writing")
    args = parser.parse_args()

    results = {}
    receipts = {}
    for role, path in ((SOC, args.soc), (MESH, args.mesh), (SLICES, args.slices)):
        if path.name != role + ".sv":
            raise ValueError(f"wrong input basename for {role}")
        name, data, sites = project(role, path.read_bytes())
        results[name] = data
        receipts[role] = {
            "input": PINS[role], "output": sha256(data).hexdigest(), "sites": sites, "name": name,
        }
    if args.check:
        for name, data in results.items():
            if (args.out_dir / (name + ".sv")).read_bytes() != data:
                raise ValueError(f"existing derived {name} does not match the exact projection")
    else:
        args.out_dir.mkdir()
        for name, data in results.items():
            with (args.out_dir / (name + ".sv")).open("xb") as f:
                f.write(data)
    print(json.dumps(receipts, sort_keys=True))


if __name__ == "__main__":
    main()
