#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Reuse the exact P131 passive transport board around the P133 real slice.

There is no new stimulus or model here. Old SF/legacy observations are
removed; new observations bind the real typed coordinator, stock order queue,
registered ECC, and physical paired-permission SRAM pins/raw rows.
"""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path

ORIGINAL = "tb_p2_disjoint_clean_guarded_rs_soc_top"
TARGET = "tb_p2_clean_paired_permission_guarded_rs_soc_top"
LEAF = "VX_l2_clean_paired_permission_slice"
SOURCE_SHA256 = "81b905ac7f2a9fdf6ed53821eb0f233cf25e8dbfec1c1402f5b17ba08b130e2c"
LEAF_SHA256 = "a94899981c90088bc883c2c4302eb3cdbf4745e87d4c68e1e892e739d3feb2ef"

SLICE = "u_dut.u_coherent_slices.g_slice[s].u_slice"
Q = SLICE + ".u_coh_order_q"
COORD = SLICE + ".u_coordinator"
DIR = SLICE + ".u_directory"
WAY = DIR + ".g_way[way]"

# Each tuple names a real producing pin (or a passive conjunction of real pins).
ORDER = (
    ("ord_req_take", 1, f"{SLICE}.ord_req_take"),
    ("ord_issue_valid", 1, f"{Q}.issue_valid"),
    ("ord_issue_ready", 1, f"{Q}.issue_ready"),
    ("ord_issue_take", 1, f"{Q}.issue_valid && {Q}.issue_ready"),
    ("ord_alloc_valid", 1, f"{Q}.active_alloc_valid"),
    ("ord_retire_valid", 1, f"{Q}.active_retire_valid"),
    ("ord_issue_req", 659, f"{Q}.issue_req"),
    ("ord_alloc_addr", 48, f"{Q}.active_alloc_addr"),
    ("ord_alloc_id", 8, f"{Q}.active_alloc_txn_id"),
    ("ord_alloc_state", 5, f"{Q}.active_alloc_state"),
    ("ord_retire_addr", 48, f"{Q}.active_retire_addr"),
    ("ord_retire_id", 8, f"{Q}.active_retire_txn_id"),
    ("ord_race_bypass_valid", 1, f"{Q}.race_bypass_valid"),
    ("ord_q_occ_count", 5, f"{Q}.q_occ_count"),
    ("ord_retired_count", 32, f"{Q}.retired_txns_out"),
)
COORD_EDGES = tuple(
    ("coordinator_" + name, 1, f"{COORD}.{name}")
    for name in ("req_take", "storage_take", "storage_pay", "dir_take", "dir_pay", "rsp_pay")
)
DIR_FIELDS = (
    ("cmd_valid", 1), ("cmd_ready", 1), ("cmd_op", 2), ("cmd_id", 8),
    ("cmd_addr", 48), ("cmd_partition", 3), ("cmd_requester", 5), ("cmd_sector_mask", 2),
    ("rsp_valid", 1), ("rsp_ready", 1), ("rsp_op", 2), ("rsp_id", 8),
    ("rsp_addr", 48), ("rsp_partition", 3), ("rsp_requester", 5), ("rsp_sector_mask", 2),
    ("rsp_status", 4), ("rsp_way_valid", 1), ("rsp_way", 2),
    ("rsp_before_row", 64), ("rsp_after_row", 64), ("rsp_commit_verified", 1),
    ("rsp_fault_valid", 1), ("rsp_fault_way", 2), ("rsp_ecc_ce", 1),
    ("rsp_ecc_ue", 1), ("rsp_ecc_syndrome", 8),
)
DIR_EDGES = tuple(("dir_" + name, width, f"{DIR}.{name}") for name, width in DIR_FIELDS) + (
    ("dir_cmd_take", 1, f"{DIR}.cmd_take"),
    ("dir_rsp_pay", 1, f"{DIR}.rsp_take"),
    ("dir_parked", 1, f"{DIR}.parked"),
    ("dir_init_scrub", 1, f"{DIR}.init_scrub"),
    ("dir_lookup_read", 1, f"{DIR}.lookup_read"),
    ("dir_verify_read", 1, f"{DIR}.verify_read"),
    ("dir_verify_exact", 1, f"{DIR}.verify_exact"),
    ("dir_commit_write", 1, f"{DIR}.commit_write"),
    ("dir_selected_way", 2, f"{DIR}.commit_way_q"),
)
ENCODER = (
    ("dir_encoder_input_valid", 1, f"{DIR}.u_write_encoder.valid_in"),
    ("dir_encoder_input_row", 64, f"{DIR}.u_write_encoder.data_in"),
    ("dir_encoder_output_valid", 1, f"{DIR}.u_write_encoder.valid_out"),
    ("dir_encoder_output_code", 72, f"{DIR}.u_write_encoder.codeword_out"),
)
RAM = f"{WAY}.u_dir_way_ram"
DEC = f"{WAY}.u_way_decoder"
BY_WAY = (
    ("dir_ram_read", 1, f"{RAM}.read"),
    ("dir_ram_write", 1, f"{RAM}.write && {RAM}.wren"),
    ("dir_ram_raddr", 3, f"{RAM}.raddr"),
    ("dir_ram_waddr", 3, f"{RAM}.waddr"),
    ("dir_ram_wcode", 72, f"{RAM}.wdata"),
    ("dir_ram_rcode", 72, f"{RAM}.rdata"),
    ("dir_decoder_input_valid", 1, f"{DEC}.valid_in"),
    ("dir_decoder_input_code", 72, f"{DEC}.codeword_in"),
    ("dir_decoder_output_valid", 1, f"{DEC}.valid_out"),
    ("dir_decoder_output_row", 64, f"{DEC}.data_out"),
    ("dir_decoder_ce", 1, f"{DEC}.ce_vec_out"),
    ("dir_decoder_ue", 1, f"{DEC}.ue_vec_out"),
    ("dir_decoder_syndrome", 8, f"{DEC}.first_syndrome_out"),
    ("dir_decoder_row_canonical", 1, f"{DIR}.way_canonical[way]"),
)


def between(text: str, first: str, stop: str) -> str:
    if text.count(first) != 1 or text.count(stop) != 1:
        raise ValueError("non-unique P131 board observer boundary")
    a, b = text.index(first), text.index(stop)
    if b <= a:
        raise ValueError("reversed P131 board observer boundary")
    return text[a:b]


def edit_at(text: str, before: str, after: str) -> str:
    if text.count(before) != 1 or after in text:
        raise ValueError("expected one reversible P133 board projection site")
    return text.replace(before, after, 1)


def declare(probes, by_way=False):
    def one(name, width):
        if width == 1:
            return f"    output wire [3:0] {name} [2],\n" if by_way else f"    output wire [1:0] {name},\n"
        return f"    output wire [{width-1}:0] {name} [2]" + ("[4],\n" if by_way else ",\n")
    return "".join(one(name, width) for name, width, _ in probes)


def observations(probes, by_way=False):
    indent, index = ("            ", "[s][way]") if by_way else ("        ", "[s]")
    return "".join(f"{indent}assign {name}{index} = {source};\n" for name, _, source in probes)


def project(original: bytes, leaf: bytes) -> bytes:
    if sha256(original).hexdigest() != SOURCE_SHA256:
        raise ValueError("not the exact P131 R2 passive board")
    if sha256(leaf).hexdigest() != LEAF_SHA256:
        raise ValueError("not the exact P133 paired permission slice")
    text = original.decode("ascii")
    ports = declare(ORDER) + "    output wire [54:0] ord_active [2][2],\n"
    ports += declare(COORD_EDGES + DIR_EDGES + ENCODER) + declare(BY_WAY, by_way=True)
    ports += "    output wire [71:0] dir_ram_rows [2][4][8],\n"
    dir_ways = (
        "        for (genvar way = 0; way < 4; ++way) begin : g_dir_way\n"
        + observations(BY_WAY, by_way=True)
        + "            for (genvar set_index = 0; set_index < 8; ++set_index) begin : g_dir_set\n"
        + f"                assign dir_ram_rows[s][way][set_index] = {RAM}.ram[set_index];\n"
        + "            end\n"
        + "        end\n"
    )
    obsolete_rsp = between(text, "    output wire [2:0] rsp_reason [2],\n",
                           "    output wire [1:0] coherent_protocol_fault,\n")
    obsolete_order_and_sf = between(text, "    output wire [1:0] ord_issue_valid,\n",
                                   "    output wire [637:0] p2_req [2],\n")
    obsolete_legacy = between(text, "    output wire [1:0] meta_parity [2],\n",
                              ");\n\n    wire VX_l2_moesi_pkg::l2_coh_req_t")
    obsolete_dut_pins = between(text, "        .accepted_local_hits, .forwarded_remote, .unsupported_traffic, .rsp_reason",
                                "        .media_format_ready, .media_format, .storage_format, .media_open,\n")
    obsolete_legacy_assign = between(text, "    for (genvar s = 0; s < 2; ++s) begin : g_observe\n",
                                     "        localparam integer OBS_SET")
    obsolete_sf_aliases = between(text, "        assign rsp_reason[s] = packed_rsp_reason[s];\n",
                                  "        assign p2_req[s] = u_dut.u_coherent_slices.u_storage.p2_req[s];\n")
    order_raw = (
        "        for (genvar a = 0; a < 2; ++a) begin : g_ord\n"
        + f"            assign ord_active[s][a] = {Q}.active_r[a];\n"
        + "        end\n"
    )
    obsolete_site_ways = between(text, order_raw,
                                 "        for (genvar bank = 0; bank < 2; ++bank) begin : g_bank\n")
    obsolete_raw_sf = between(text, "    // Passive stock directory rows, independent of the paired data bank:\n",
                              "    for (genvar n=0; n<2; ++n) begin : g_mesh_observer\n")
    edits = (
        ("// Passive observations of actual stock directory/order rows and typed\n"
         "// storage/PHY. The only drives are the original public records and PHY.\n",
         "// Passive observations of actual transport, typed clean permission and\n"
         "// physical SRAM/PHY. Only the original public records and PHY are driven.\n"),
        ("module " + ORIGINAL + " #(", "module " + TARGET + " #("),
        ("    VX_p2_disjoint_clean_guarded_rs_soc_top #(\n",
         "    VX_p2_clean_paired_permission_guarded_rs_soc_top #(\n"),
        (obsolete_rsp,
         "    output wire [1:0] rsp_storage_paid,\n"
         "    output wire [3:0] rsp_storage_status [2],\n"
         "    output wire [1:0] rsp_dir_paid,\n"
         "    output wire [3:0] rsp_dir_status [2],\n"
         "    output wire [1:0] directory_init_done,\n"),
        (obsolete_order_and_sf, ports),
        (obsolete_legacy, "    output wire [1:0] meta_parity [2]\n"),
        ("    wire [1:0][2:0] packed_rsp_reason;\n    wire [1:0][3:0] packed_rsp_storage_status;\n",
         "    wire [1:0][3:0] packed_rsp_storage_status, packed_rsp_dir_status;\n"),
        (obsolete_dut_pins,
         "        .accepted_local_hits, .forwarded_remote, .unsupported_traffic, .coherent_protocol_fault,\n"
         "        .rsp_storage_paid, .rsp_storage_status(packed_rsp_storage_status),\n"
         "        .rsp_dir_paid, .rsp_dir_status(packed_rsp_dir_status), .directory_init_done, .media_format_valid,\n"),
        (obsolete_legacy_assign,
         "    for (genvar s = 0; s < 2; ++s) begin : g_observe\n"
         "        // Raw paired data rows: H0 A/set0 and H1 B/set3, fixed way2.\n"),
        (obsolete_sf_aliases,
         "        assign rsp_storage_status[s] = packed_rsp_storage_status[s];\n"
         "        assign rsp_dir_status[s] = packed_rsp_dir_status[s];\n\n"
         + observations(ORDER + COORD_EDGES + DIR_EDGES + ENCODER) + "\n"),
        (obsolete_site_ways, order_raw + dir_ways),
        (obsolete_raw_sf,
         "    // Mesh ejection and public payment are distinct physical edges.\n"),
    )
    projected = text
    for before, after in edits:
        projected = edit_at(projected, before, after)
    restored = projected
    for before, after in reversed(edits):
        restored = edit_at(restored, after, before)
    if restored.encode("ascii") != original:
        raise ValueError("P133 board inverse differs from exact P131 bytes")
    if any(token in projected for token in (
        "u_snoop_filter", "sf_eval_", "rsp_reason", "rsp_storage_valid", "dir_site_",
        "legacy_slc_", "legacy_mshr_", "legacy_mem_", "race_rsp_valid",
    )):
        raise ValueError("a frozen old observer escaped the P133 role replacement")
    return projected.encode("ascii"), len(edits)


def main():
    p = ArgumentParser(allow_abbrev=False, description=__doc__)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--slice", type=Path, required=True)
    p.add_argument("--out-dir", type=Path, required=True)
    p.add_argument("--check", action="store_true", help="compare an existing projection without writing")
    a = p.parse_args()
    try:
        if a.source.stem != ORIGINAL or a.slice.stem != LEAF:
            raise ValueError("incorrect P131 board or P133 slice source role")
        generated, sites = project(a.source.read_bytes(), a.slice.read_bytes())
        output = a.out_dir / (TARGET + ".sv")
        if not a.check:
            a.out_dir.mkdir()
            with output.open("xb") as stream:
                stream.write(generated)
        if output.read_bytes() != generated:
            raise ValueError("existing board differs from the exact P133 projection")
    except (OSError, ValueError) as exc:
        p.exit(1, f"{p.prog}: {exc}\n")
    print(json.dumps({
        "input": SOURCE_SHA256, "slice": LEAF_SHA256, "name": output.name,
        "output": sha256(generated).hexdigest(), "sites": sites, "inverse": True,
    }, sort_keys=True))


if __name__ == "__main__":
    main()
