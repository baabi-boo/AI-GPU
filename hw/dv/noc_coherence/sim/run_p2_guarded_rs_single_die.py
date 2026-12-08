#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Opt-in single-die P2 on the existing guarded modeled RS memory.

Reconstruct the exact contextual source set. Compile the actual frozen P2
coherent SoC and real memory path, never the legacy runner's simulator, and
build the separately checked optional board with the pinned compiler.
Not the default route, dirty multi-die qualification, FPGA or physical HBM.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import shlex
import subprocess
import sys
import tarfile
import time
from types import ModuleType

RUNNER = Path(__file__).resolve()
ROOT = RUNNER.parents[4]
DV = "hw/dv/noc_coherence/sim"
HBM_DV = "hw/dv/hbm_de"
TOP = "tb_p2_guarded_rs_single_die_top"
MODEL = "V" + TOP
PRODUCT = "hw/rtl/ucie/bridge/VX_p2_guarded_rs_single_die_top.sv"
BOARD = f"{DV}/{TOP}.sv"
DRIVER = f"{DV}/{TOP}.cpp"
CODEWORD_REFERENCE = f"{HBM_DV}/p102_rs_codeword_ref.hpp"
LEGACY = f"{DV}/run_dv.py"
BACKING = f"{HBM_DV}/run_hbm3e_banked_guarded_rs_p2_backing_top.py"
SPAN = f"{HBM_DV}/run_hbm3e_banked_guarded_rs_span_service.py"
OWNER = "hw/rtl/hbm3e/VX_hbm3e_p2_response_owner.sv"
SPAN_ROLE = "generated/p91-span/VX_hbm3e_banked_guarded_rs_span_service.sv"
ADDR_ROLE = "generated/p97-addr26/VX_hbm3e_rs_slice_backing_port_addr26.sv"
CFG_DIR = "configured/hw"

FLOOR = 10 << 30
START_RESERVE = FLOOR + (256 << 20)
ABORT = FLOOR + (128 << 20)
CAP = 416 << 20
TRANSLATION_CAP = 384 << 20
START = max(START_RESERVE, ABORT + CAP)
PARENT = "6c1cc3b14f38ac0ddcb77635df61af6e710e8346"
SHA = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}")
SHELL_PATH = re.compile(r"/[A-Za-z0-9_./+\-]+")
MODELS = re.compile(r"V[A-Za-z0-9_]+")
MODES = {"mounted": (), "read_media_error": ("--read-media-error",), "wrong_first": ("--wrong-first",)}
INCLUDE_ROLES = ("", "libs", "interfaces", "noc", "noc/router", "noc/fabric", "noc/qos_coll", "coherence",
                 "coherence/l2_slc", "coherence/l2_ext", "coherence/dir", "coherence/dir_ext", "ucie", "ucie/link",
                 "ucie/bridge", "ucie/adv")
XLEN_MACROS = ("-DVX_CFG_XLEN=64", "-DVX_CFG_XLEN_64")
ASSERTIONS = ("-DASSERTIONS", "-DSIMULATION", "--assert")
NATIVE_CFLAGS = "-std=c++17 -g0"
WARNING_SITES = [
    [
        "%Warning-REDEFMACRO: hw/rtl/libs/VX_sp_ram.sv:47:28: Redefining existing define: 'RAM_WRITE_ALL', with different value: '`RAM_RESET_BLOCK \\",
        "0e9eca51452e1b6167bcb747cb272638ec957c89e761f35c1d3bb894cb9a4206"
    ],
    [
        "%Warning-REDEFMACRO: hw/rtl/libs/VX_sp_ram.sv:68:32: Redefining existing define: 'RAM_WRITE_WREN', with different value: '`RAM_RESET_BLOCK \\",
        "ed4b335f20932120df1072d00f3c2c8da44bef95a0730a602a384e9122ff829f"
    ],
    [
        "%Warning-DECLFILENAME: hw/rtl/libs/VX_popcount.sv:17:8: Filename 'VX_popcount' does not match MODULE name: 'VX_popcount63'",
        "db0fdd199268c5d8af50866c96edc7af267acafe11f4e5308a5a2234dec443d0"
    ]
]
IMPLICIT = {
    "hw/rtl/VX_platform.vh": "0161f0a9d641fa2c562de7c429ddf4c2bcb518a437b04e5b1ad411bf1067407e",
    "hw/rtl/VX_scope.vh": "14994f4f9bb6591bf03f2e52ded64351e9859c558919a14e83fe2c72d8fd9008",
    "hw/rtl/libs/VX_demux.sv": "49a5e32d4b422d5b44dd9138394a850d9e2da05ae5eeb88b827345ba283cf8fc",
    "hw/rtl/libs/VX_dp_ram.sv": "2708a65f9788390a1d6d52f14f5c80e5c12e24d6c2da0d5024df810b136e7c31",
    "hw/rtl/libs/VX_fifo_queue.sv": "40e572041434d04acefc5a4280d3a120d616d9ff13a6444bf0302807469bb217",
    "hw/rtl/libs/VX_find_first.sv": "148dbbfbc0eba6b9bb53a3a6ef656556a90fb71b5630329b206bfbd132cdee90",
    "hw/rtl/libs/VX_lzc.sv": "a25a05951796e2877886d5ade96304a71d130539fba125376cc14594d1f9eed8",
    "hw/rtl/libs/VX_onehot_encoder.sv": "0a6126e4509848399439ce33e06c04ed9ca3a971b9a941a522e2056d4a7ecada",
    "hw/rtl/libs/VX_onehot_mux.sv": "d770e18f95bc6c87c99eba755ab49750ec439a2fc9d2e047daeb2ab5e91b7a97",
    "hw/rtl/libs/VX_pending_size.sv": "9b39947b0b624bf6cb400ef45f421b50d5d7631aa73acd121c86afc9f164e143",
    "hw/rtl/libs/VX_popcount.sv": "4f9de6af2cfc56820889a5562a9060a5c9373c5b61eddcff375fdf392da8bc1c",
    "hw/rtl/libs/VX_priority_encoder.sv": "f8bd9d4a4cb3b3ffaa39fe058d9ee083c50b80c38d607f64fc842977e53a576a",
    "hw/rtl/libs/VX_rr_arbiter.sv": "f201d241be65f955bc565d28d6a2af588a2542f504031805ad0703b9ccd24c0f",
    "hw/rtl/libs/VX_scan.sv": "1bf0cc6d47c1053b829611be58d3f8eaadcd0622c701e2fae6cd4ae8d2770443",
    "hw/rtl/libs/VX_sp_ram.sv": "2933fcb239d5379d20ab970f601497e27edc92dee375b822346a376d8fd411ad"
}
FROZEN_OPEN_SOURCE_SHA = "754413e7dc727c9a4bad35dfed52b98d2897de5e646b7ba465c4068e264a2249"
PINNED_ANCESTRY = {
    LEGACY: "a17d250f43a7dc519ebcc04c1a09ba6b91aac147a3177215fb736f76ce0b74a3",
    BACKING: "dca5145e04b3da61da809a7914fa80d42a88915a8b16f455efdbbcfc5d3a2997",
    SPAN: "7fba9731d3b351133c268258972c62a8f7ba99fe45d0121ce1370135a9bb3660",
    "ci/gen_config.py": "b710a1b80c89d327adf079e61aec9f5d4f950d89342b633b6b00871e50abe165",
    "VX_config.toml": "a1c49de52a0373b5f74706528d46bea1181c54f7769dd03994e033c7ddd710bf",
    "VX_types.toml": "f8eb0b3343f66ebe0a3c9030c8c9150c13638e7c23744b00b2fcf8ce005d5f23",
    "hw/scripts/derive_hbm3e_banked_guarded_rs_span.py": "a2a7a564eda007a968ac600b0338074466d3f417a21120c9addb3245d38348e3",
    "hw/scripts/derive_hbm3e_rs_slice_backing_port_addr26.py": "90e8eb35a7aba4cdb6b3ca2fbed24e795d35eee3eb22169b5e2ac4419f5b1ad1",
    "hw/rtl/hbm3e/VX_hbm3e_rs_slice_backing_port.sv": "d80d67a91c51ea6b37a0cabafac4c11206fd0069c60da753991ad530af3a99c8",
    "hw/rtl/hbm3e/VX_hbm3e_banked_guarded_secded_span_service.sv": "362191d2a97d78c58ceb44d479bac8ca6a2f93e7d20aa48b7691173f9cfa2566",
    OWNER: "26bafa5331514eb590594d5da18601410c7237d191a9f5ca5f5808d017938f25",
    CODEWORD_REFERENCE: "f2bb9211af02e650515dfd3aba5ae386207161168029f253c98270d37e7fbe51",
}
HEADERS = {
    "VX_config.vh": "ae0d0729b61e6cdb1520cf3eb571329867f73b545f0b5920ae1813ff01a75ca5",
    "VX_types.vh": "1896f4b7c3872b40bd0f953e0f200ffa143da631f49150399ca098cc7f5cb120",
}
# Fresh direct execution used the three exact original byte sequences plus
# the tracked parent. The snapshot records those bytes, not a claim that
# the private absolute build paths were a checkout of that snapshot.
DIRECT = {
    "parent": "6c1cc3b14f38ac0ddcb77635df61af6e710e8346",
    "base_tree": "914996ccb2f1736cf14f8e749b76b1c0cef09a92",
    "source_mode": "exact tracked parent plus three SHA-bound original overlays",
    "wrapper_sha256": "6fb72cd0a26792092bc50e12520c501c88eb9e275776750383c13b6d286b1620",
    "board_sha256": "7ad8b5b8f00e8b1d0c8a3ac8709fb11b0dc72df86665b6068c36dc0523a2721a",
    "driver_sha256": "f1a760d8eaa3df6a6ec9abd5996def8e2faaf2af4ce253c8ceef5de3358dc4d5",
    "overlay_blobs": {
        "hw/rtl/ucie/bridge/VX_p2_guarded_rs_single_die_top.sv": "42d6ca23e4b2ae4c22c7a7ddf99ef97c2db2639d",
        "hw/dv/noc_coherence/sim/tb_p2_guarded_rs_single_die_top.sv": "0282ccd00b30fc66ea14602615fa871c27ab3f4d",
        "hw/dv/noc_coherence/sim/tb_p2_guarded_rs_single_die_top.cpp": "11e5d02c715de63363783d9840a3a83c015b0c02"
    },
    "ordered_hdl_sha256": "5c74f476879ead55cb9a3ccaf71aaafd547a42545cacf38dfb47804895addeb2",
    "opened_ledger_sha256": "a320c8a79d8f859f569816e4a3a5dcb0c78311185cc8dd96fbad3e4240186123",
    "header_sha256": "e33c8fef9abc56aa45c3536955934c561d68b292daea5342670979b98cd32e12",
    "verfiles_sha256": "0bf19b9a35b26a97ef9e0e5fe4fe3ce907c2ec7886a660da6989b198a2f9ecc1",
    "class_ledger_sha256": "fd04c89a73e445de5dd3f93c492fd299c936e77c8c0d71b9fcd6d7e012dc50df",
    "compiler_prerequisite_ledger_sha256": "a96b44fe906ff09c3c85a54778875a945b726ac1e8da97d39c18e7b076944edf",
    "compiler_dependency_count": 167,
    "thin_member_count": 164,
    "binary_sha256": "9cfda0e468e1f110e978227a5cb802020c9b006f7cdcfdf5a947aca15e94d955",
    "thin_sha256": "907fe8c465e033957734c25774a52b90b1518874d13bc38f3a9fdfd6eb2f9afc",
    "bound_summary_sha256": "da779eacb6e28280ab44126bb5c0554fd7fcc5c8725c942f7aa4b446e0b3559d",
    "direct_frontend_sha256": "9dd6eaacd7529fac3be1cb0cb8eafb0227da3c2722ee8af9776dec5dd6526a1e",
    "direct_compiler_sha256": "106b35a71b654a26218c56cd59c895d0c0d740fef0761c0d361c4fdc486ddc86",
    "direct_model_manifest": {
        "model.sha256": {
            "sha256": "dcba3c940638c7ef2b7ad046e3eb5140e1ef40b6727fc40c3940e2e42c0f2e39",
            "entries": 15
        },
        "fresh-explicit-model-members.sha256": {
            "sha256": "2826535d0e33fbafd418f51698e3437fdb8b8726eab9b1a3ffe518c2205de275",
            "entries": 338
        }
    },
    "modes": {
        "mounted": {
            "stdout_sha256": "790bae29cab88fb1225239e9ea062ba1771e7c97614326313d66b1d93b199ded",
            "counts": {
                "checks": 23620,
                "cycles": 1022,
                "core_tx": 10,
                "core_rsp": 10,
                "east_req": 1,
                "west_req": 9,
                "mesh_req": 10,
                "slice_req": 10,
                "slc_hits": 3,
                "slc_fills": 7,
                "slc_writes": 8,
                "victim_reads": 1,
                "wb_enq": 1,
                "wb_pop": 1,
                "owner_captures": 8,
                "backing_issues": 8,
                "foreground": 8,
                "lanes": 8,
                "native": 8,
                "phy_reads": 7,
                "phy_writes": 1,
                "phy_pay": 8,
                "phy_errors": 0,
                "typed_reads": 7,
                "typed_writes": 1,
                "core_errors": 0,
                "peer_under_older_read": 1,
                "older_read_hold": 121,
                "core_rsp_hold": 24,
                "physical_write_hold": 32,
                "write_receipt_hold": 8,
                "refetch_physical_hold": 8,
                "refetch_receipt_hold": 8,
                "fresh_read_after_receipt": 1,
                "cold_fill_hold": 0,
                "refresh_mask": 15
            }
        },
        "read_media_error": {
            "stdout_sha256": "86396762e34350795bb6e183148312ef2b262a2c8cbaf985855eca24366671b6",
            "counts": {
                "checks": 4806,
                "cycles": 211,
                "core_tx": 2,
                "core_rsp": 2,
                "east_req": 1,
                "west_req": 1,
                "mesh_req": 2,
                "slice_req": 2,
                "slc_hits": 0,
                "slc_fills": 1,
                "slc_writes": 1,
                "victim_reads": 0,
                "wb_enq": 0,
                "wb_pop": 0,
                "owner_captures": 2,
                "backing_issues": 2,
                "foreground": 2,
                "lanes": 2,
                "native": 2,
                "phy_reads": 2,
                "phy_writes": 0,
                "phy_pay": 2,
                "phy_errors": 1,
                "typed_reads": 2,
                "typed_writes": 0,
                "core_errors": 1,
                "peer_under_older_read": 0,
                "older_read_hold": 0,
                "core_rsp_hold": 14,
                "physical_write_hold": 0,
                "write_receipt_hold": 0,
                "refetch_physical_hold": 0,
                "refetch_receipt_hold": 0,
                "fresh_read_after_receipt": 0,
                "cold_fill_hold": 0,
                "refresh_mask": 15
            }
        },
        "wrong_first": {
            "stdout_sha256": "a4b51e35c1cf17157e2fb5face8fa29b84f0fcdcbbf6be3ff32669549d186f05",
            "counts": {
                "checks": 1611,
                "cycles": 64,
                "core_tx": 2,
                "core_rsp": 0,
                "east_req": 1,
                "west_req": 1,
                "mesh_req": 2,
                "slice_req": 2,
                "slc_hits": 0,
                "slc_fills": 0,
                "slc_writes": 0,
                "victim_reads": 0,
                "wb_enq": 0,
                "wb_pop": 0,
                "owner_captures": 0,
                "backing_issues": 0,
                "foreground": 0,
                "lanes": 0,
                "native": 0,
                "phy_reads": 0,
                "phy_writes": 0,
                "phy_pay": 0,
                "phy_errors": 0,
                "typed_reads": 0,
                "typed_writes": 0,
                "core_errors": 0,
                "peer_under_older_read": 0,
                "older_read_hold": 0,
                "core_rsp_hold": 0,
                "physical_write_hold": 0,
                "write_receipt_hold": 0,
                "refetch_physical_hold": 0,
                "refetch_receipt_hold": 0,
                "fresh_read_after_receipt": 0,
                "cold_fill_hold": 32,
                "refresh_mask": 15
            }
        }
    },
    "max_sampled_artifacts_bytes": 317792256,
    "min_sampled_available_bytes": 11042541568,
    "canonical_snapshot_source": "bced8c846879abde3d845615c1c3e6e9d85661f3",
    "canonical_snapshot_tree": "a66fe306467e918abd7caa8fb76422008f5356b6",
    "native_archive_sha256": "66a38646b3669fd64ed775c6b64a1a5688b0707c50c9d4ba77449c65c88070bd",
    "archived_files": 529,
    "archive_object_files": 167,
    "archive_dependency_files": 168,
    "storage_samples": 2315,
    "native_checks": 30037
}
HOST_ADDITIONS = {
    "ar": ("/usr/bin/ar", "f8fe09d485b40b1d47c534c96f5cbaaa9148e247aa0494c087104421f48ac5eb"),
    "xargs": ("/usr/bin/xargs", "5f8c5f3f051d73fbeeae248e1d3e819e5feeb1b0265b903385193a2b183ab370"),
}
AUX_RUNTIME = {
    "verilator/share/verilator/include/verilated_imp.h": "3a46a5c6bec8eb788e0d1f1519a7ee1c4589a65099082cfe615620b5e97cc28c",
    "verilator/share/verilator/include/verilated_sym_props.h": "0a18ffd1dd35c31357afd88986d46a3aa0b471f6fd175e3f9da5303013552595",
    "verilator/share/verilator/include/verilated_syms.h": "5d71fa961defff9ff63f495252e9def7b7a20559ceec25d70e6ba1941dc8b710",
    "verilator/share/verilator/include/verilated_threads.h": "3246dad434cb75c92ac5b311cdb52b7d3314fa3f0ab6f1b3be7df0202ede6049",
    "verilator/share/verilator/include/verilated_trace.h": "0763107ae6bce1e673ddb2dced2d0c86d60a5d5c59839187cfa2e15622d9eb0e",
    "verilator/share/verilator/include/verilatedos_c.h": "c837bb28411b7f767e4ab2d9f69ff3cf2a1e0f27bf1bf7d6a03447def77f066a"
}
MAKE_FRAGMENT = "# Preserve generated split compilation, without a binary precompiled header.\n$(VK_OBJS_FAST): private P114_OPT = $(OPT_FAST)\n$(VK_OBJS_SLOW): private P114_OPT = $(OPT_SLOW)\n$(VK_GLOBAL_OBJS): private P114_OPT = $(OPT_GLOBAL)\n$(VK_OBJS_FAST) $(VK_OBJS_SLOW) $(VK_GLOBAL_OBJS): %.o: %.cpp\n\t$(CXX) $(P114_OPT) $(CXXFLAGS) $(CPPFLAGS) -MF $(@:.o=.d) -MT $@ -c -o $@ $<\n"
MAKE_FRAGMENT_SHA256 = "e694b178e0b040bcbe5d8e90a1d717619af90ce2abe2f256c5c384e482fda880"
PLAN = (
    "git-root-before", "git-head-before", "git-status-before", "git-index-before", "verilator-version",
    "configure-config", "configure-types", "derive-p91-span", "derive-p58-addr26", "derive-p58-addr26-manifest",
    "lint", "translate", "compile-split", "list-thin-archive",
    *("simulate-" + name.replace("_", "-") for name in MODES),
    "git-root-after", "git-head-after", "git-status-after", "git-index-after",
)


class GateError(RuntimeError):
    """A pinned input, process or evidence contract was not satisfied."""


def require(condition, message):
    if not condition:
        raise GateError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def stamp(paths):
    return {key: digest(path) for key, path in paths.items()}


def ledger(pins, *, ordered=False):
    rows = pins.items() if ordered else sorted(pins.items())
    return sha("".join(f"{key}\t{value}\n" for key, value in rows).encode("ascii"))


def write(path, data):
    with path.open("xb") as stream:
        stream.write(data)


def regular(path):
    require(path.is_file() and path.resolve(strict=True) == path, f"noncanonical file: {path}")
    return path


def path_ok(path):
    return SHELL_PATH.fullmatch(str(path)) is not None


def canonical_json_sha(value):
    return sha((json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii"))


def git_blob_digest(path):
    data = path.read_bytes()
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def rejected(check, controls, span):
    for label, modified in controls.items():
        try:
            check(modified)
        except (GateError, span.GateError, ValueError):
            continue
        raise GateError(f"accepted corrupted evidence: {label}")
    return list(controls)


def read_policy(role):
    path = regular(ROOT / role)
    raw = path.read_bytes()
    require(sha(raw) == PINNED_ANCESTRY[role], f"frozen policy changed: {role}")
    module = ModuleType("_p114_" + path.stem)
    module.__file__ = str(path)
    sys.modules[module.__name__] = module
    exec(compile(raw, str(path), "exec", dont_inherit=True), vars(module))
    require(module.ROOT == ROOT, f"foreign root in frozen policy: {role}")
    return module


def legacy_roles():
    # The frozen legacy runner itself is never imported or executed.
    raw = regular(ROOT / LEGACY).read_bytes()
    require(sha(raw) == PINNED_ANCESTRY[LEGACY], "changed frozen P2 source recipe")
    assigns = {row.targets[0].id: row.value for row in ast.parse(raw).body if isinstance(row, ast.Assign)
               and len(row.targets) == 1 and isinstance(row.targets[0], ast.Name)}

    def expand(node, active=()):
        if isinstance(node, ast.Name):
            require(node.id in assigns and node.id not in active, "unbound or recursive P2 source role")
            return expand(assigns[node.id], (*active, node.id))
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return expand(node.left, active) + expand(node.right, active)
        require(isinstance(node, (ast.List, ast.Tuple)), "foreign expression in P2 recipe")
        result = []
        for element in node.elts:
            require(isinstance(element, ast.Call) and isinstance(element.func, ast.Name)
                    and element.func.id == "str" and len(element.args) == 1 and not element.keywords,
                    "foreign source call in P2 recipe")
            path = element.args[0]
            require(isinstance(path, ast.BinOp) and isinstance(path.op, ast.Div)
                    and isinstance(path.left, ast.Name) and path.left.id == "RTL_ROOT"
                    and isinstance(path.right, ast.Constant) and isinstance(path.right.value, str),
                    "foreign path expression in P2 recipe")
            leaf = Path(path.right.value)
            require(not leaf.is_absolute() and ".." not in leaf.parts and leaf.suffix == ".sv",
                    "P2 source escaped tracked RTL")
            result.append("hw/rtl/" + leaf.as_posix())
        return result

    old = tuple(expand(assigns["COMMON_PKGS"]) + expand(assigns["FULL_SOC_RTL"]))
    require(len(old) == len(set(old)) == 100, "frozen recipe source count changed")
    return old


def inventory(backing, span, direct):
    # Only compile the production provider from P97, not its older fixture.
    old_explicit = (*legacy_roles(), *(path.as_posix() for path in span.RTL),
                    backing.PRODUCT.as_posix(), OWNER)
    old = {role: regular(ROOT / role) for role in (*old_explicit, *IMPLICIT)}
    old_pins = stamp(old)
    require(len(old_explicit) == 113 and len(old) == 128 and ledger(old_pins) == FROZEN_OPEN_SOURCE_SHA
            and {role: old_pins[role] for role in IMPLICIT} == IMPLICIT,
            "changed inherited explicit/implicit tracked source closure")
    extra = {PRODUCT: direct["wrapper_sha256"], BOARD: direct["board_sha256"], DRIVER: direct["driver_sha256"]}
    require(not extra.keys() & (old.keys() | PINNED_ANCESTRY.keys()), "new source alias")
    paths = {**old, **{k: regular(ROOT / k) for k in (*PINNED_ANCESTRY, *extra)},
             RUNNER.relative_to(ROOT).as_posix(): regular(RUNNER)}
    pins = stamp(paths)
    require(all(pins[k] == value for k, value in (PINNED_ANCESTRY | extra).items())
            and {k: git_blob_digest(paths[k]) for k in extra} == direct["overlay_blobs"]
            and all(path_ok(path) for path in paths.values()), "changed pinned loader input")
    roles = (*old_explicit[:-2], SPAN_ROLE, ADDR_ROLE, *old_explicit[-2:], PRODUCT, BOARD)
    require(len(roles) == len(set(roles)) == 117, "wrong explicit translation order")
    return roles, paths, pins


def frontend_warnings(raw, old_paths, old_pins, strict):
    # Canonicalize only bound production source references; hash full bodies.
    bases = ("hw/rtl/libs/VX_sp_ram.sv", "hw/rtl/libs/VX_dp_ram.sv",
             "hw/rtl/libs/VX_popcount.sv", "hw/rtl/coherence/dir/VX_l2_sharer_tracker.sv")
    allowed = {str(old_paths[key]): key for key in bases}
    collected, block = [], []
    for line in raw.splitlines():
        clean = line.strip()
        if not clean:
            continue
        if clean.startswith("%Warning-"):
            require(line == clean, "noncanonical contextual warning")
            if block:
                collected.append(block)
            match = re.fullmatch(r"%Warning-([A-Z0-9_]+): (/.+?):(\d+):(\d+): (.*)", clean)
            require(match is not None and match[2] in allowed, "unbound frontend diagnostic header")
            key = allowed[match[2]]
            require(digest(old_paths[key]) == old_pins[key], "changed warning source")
            block = [clean.replace(match[2], key, 1)]
        elif clean.startswith("- V e r i l a t i o n") or clean.startswith("- Verilator:"):
            strict(line)
            if block:
                collected.append(block)
                block = []
        else:
            strict(line)
            require(block, "non-Verilator frontend chatter")
            if clean.startswith("/"):
                related = re.fullmatch(r"(/.+?):(\d+):(\d+): (.*)", clean)
                require(related is not None and related[1] in allowed, "unbound secondary warning source")
                key = allowed[related[1]]
                require(digest(old_paths[key]) == old_pins[key], "changed secondary warning source")
                clean = clean.replace(related[1], key, 1)
            block.append(clean)
    if block:
        collected.append(block)
    observed = [[b[0], sha(("\n".join(b) + "\n").encode())] for b in collected]
    require(observed == WARNING_SITES, "contextual warning added, hidden, reordered or changed")
    return observed


class Gate:
    def __init__(self, out, report, span):
        self.out, self.report, self.span = out, report, span
        self.steps = report["steps"]
        self.phase = "startup"
        self.tmp = out / "tmp"
        self.environment = dict(os.environ, LC_ALL="C", LANG="C", XLEN="64", TMPDIR=str(self.tmp),
                                PYTHONDONTWRITEBYTECODE="1", CCACHE_DISABLE="1")
        denied = {"MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEFILES", "OBJCACHE", "AR", "CC", "CXX",
                  "CFLAGS", "CPPFLAGS", "CXXFLAGS", "LDFLAGS", "LDLIBS", "CPATH", "CPLUS_INCLUDE_PATH",
                  "C_INCLUDE_PATH", "COMPILER_PATH", "LD_PRELOAD", "LD_LIBRARY_PATH", "LIBRARY_PATH", "BASH_ENV",
                  "ENV", "PYTHONPATH", "PYTHONHOME"}
        for key in tuple(self.environment):
            if key in denied or key.startswith(("VERILATOR_", "BASH_FUNC_", "GIT_")):
                self.environment.pop(key)
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        self.sample(start=True)
        self.tmp.mkdir()

    def sample(self, *, start=False, limit=CAP):
        available, size = self.span.disk_sample(self.out)
        row = self.report["storage"]
        row.setdefault("initial_available_bytes", available)
        row["minimum_sampled_available_bytes"] = min(row.get("minimum_sampled_available_bytes", available), available)
        row["maximum_sampled_artifact_bytes"] = max(row.get("maximum_sampled_artifact_bytes", size), size)
        row["last_sampled_available_bytes"] = available
        require(available >= (START if start else ABORT) and size <= limit,
                f"artifact/free space envelope: {size} allocated, {available} available")

    def step(self, name, argv, *, cwd=None, timeout=60, exact_stdout=None, parser=None, limit=CAP):
        self.phase = name
        require(name not in self.steps and tuple(self.steps) + (name,) == PLAN[:len(self.steps) + 1],
                f"unplanned process {name}")
        log, start, child = self.out / (name + ".log"), time.monotonic(), None
        self.sample(limit=limit)
        try:
            with log.open("xb") as stream:
                child = subprocess.Popen(list(map(str, argv)), cwd=cwd or self.out, env=self.environment,
                                         stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                                         start_new_session=True)
                try:
                    while child.poll() is None:
                        self.sample(limit=limit)
                        left = timeout - (time.monotonic() - start)
                        require(left > 0, f"{name}: timed out")
                        try:
                            child.wait(timeout=min(left, self.span.POLL_SECONDS))
                        except subprocess.TimeoutExpired:
                            pass
                    require(not self.span.group_exists(child.pid), f"{name}: unsettled process group")
                finally:
                    if child.poll() is None or self.span.group_exists(child.pid):
                        self.span.stop_group(child)
            self.sample(limit=limit)
            require(child.returncode == 0 and time.monotonic() - start <= timeout,
                    f"{name}: timeout or exit {child.returncode}; see {log.name}")
        finally:
            if log.is_file():
                self.steps[name] = {"exit_code": None if child is None else child.returncode, "log": log.name,
                                    "log_sha256": digest(log), "seconds": round(time.monotonic() - start, 3),
                                    "timeout_seconds": timeout}
        raw = log.read_bytes()
        text = raw.decode("utf-8", "strict")
        if exact_stdout is not None:
            require(sha(raw) == exact_stdout, f"{name}: closed stdout changed")
        if parser is None:
            self.span.no_diagnostics(text)
        else:
            parser(text)
        return text


def checkout(gate, git, files, suffix):
    argv = (git, "--no-optional-locks", "-C", ROOT, "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false")
    top = gate.step("git-root-" + suffix, (*argv, "rev-parse", "--show-toplevel"), timeout=15)
    head = gate.step("git-head-" + suffix, (*argv, "rev-parse", "--verify", "HEAD^{commit}"), timeout=15)
    state = gate.step("git-status-" + suffix, (*argv, "status", "--porcelain=v1", "--untracked-files=no"), timeout=15)
    index = gate.step("git-index-" + suffix, (*argv, "ls-files", "--stage", "--", *files), timeout=15)
    require(top == str(ROOT) + "\n" and OID.fullmatch(head.rstrip("\n")) and not state, "unsealed checkout")
    found = {}
    for line in index.splitlines():
        row = re.fullmatch(r"100(?:644|755) ([0-9a-f]{40}) 0\t(.+)", line)
        require(row is not None and row[2] in files and row[2] not in found, "ambiguous Git input role")
        found[row[2]] = row[1]
    require(found.keys() == files.keys(), "uncommitted source role")
    for role, path in files.items():
        require(git_blob_digest(path) == found[role], f"unbound Git role {role}")
    return head.strip()


def prepare_sources(gate, python, files, pins, backing, span):
    project = backing.Project(gate, python)
    config = gate.out / CFG_DIR
    config.mkdir(parents=True)
    for name, options in (("config", ()), ("types", ("--resolved",))):
        symbol = "VX_" + name
        gate.step("configure-" + name,
                  (python, "-B", files["ci/gen_config.py"], "--config", files[symbol + ".toml"],
                   "--xlen", "64", "--format", "verilog", *options, "--output", config / (symbol + ".vh")),
                  exact_stdout=sha(b""))
    project.remember(config, HEADERS)
    directory = gate.out / "generated/p91-span"
    directory.parent.mkdir()
    role_flags = (("--source", span.P80_PRODUCT), ("--rs-patrol", span.RS_PATROL),
                  ("--rs-codeword", span.RS_CODEWORD), ("--scrub-patrol", span.SCRUB_PATROL))
    stdout = gate.step("derive-p91-span",
                       (python, "-B", files[span.PRODUCT_GENERATOR.as_posix()],
                        *(item for flag, key in role_flags for item in (flag, files[key.as_posix()])),
                        "--out-dir", directory), exact_stdout=span.PRODUCT_INVERSE_SHA256)
    output = project.remember(directory, {span.PRODUCT_NAME: span.PRODUCT_SHA256,
                                          span.PRODUCT_MANIFEST: span.PRODUCT_INVERSE_SHA256})
    expected = {"artifact": {"filename": span.PRODUCT_NAME, "sha256": span.PRODUCT_SHA256}, "format_version": 1,
                "inverse_verified": True, "recipe": "banked-rs-span-v1",
                "sources": {source.name: pins[source.as_posix()] for _, source in role_flags}}
    require(json.loads(stdout) == expected and stdout.encode() == output[span.PRODUCT_MANIFEST].read_bytes(),
            "P91 bound inverse receipt differs")
    leaf = project.manifest_pair("derive-p58-addr26", backing.ENDPOINT_GENERATOR, backing.ORIGINAL_ENDPOINT,
                                 "generated/p97-addr26", backing.ENDPOINT_NAME, backing.ENDPOINT_SHA256,
                                 backing.ENDPOINT_MANIFEST, backing.ENDPOINT_INVERSE_SHA256)
    return project, config, {SPAN_ROLE: output[span.PRODUCT_NAME], ADDR_ROLE: leaf}


def arguments(roles, files, config):
    h = ROOT / "hw/rtl"
    inc_paths = (config, *(h / role for role in INCLUDE_ROLES))
    require(len(inc_paths) == len(set(inc_paths)) == 17 and all(
        path.is_dir() and path.resolve(strict=True) == path and path_ok(path) for path in inc_paths),
        "unbound include roots")
    common = ("--language", "1800-2012", *ASSERTIONS, "-Wall", "-Wno-fatal", *XLEN_MACROS,
              "-y", h / "libs", "+libext+.sv", *("-I" + str(path) for path in inc_paths), "--top-module", TOP)
    hdl = tuple(files[role] for role in roles)
    cpp_flags = NATIVE_CFLAGS + " -I" + str(ROOT / HBM_DV)
    return (("--lint-only", *common, "--Mdir", "lint.obj", *hdl),
            ("--cc", "--exe", "--output-split", "20000", *common, "--Mdir", "obj",
             "-CFLAGS", cpp_flags, *hdl, files[DRIVER]), inc_paths)


def opened(raw, command, paths, pins, signature):
    rows = raw.splitlines()
    require([line for line in rows if re.match(r"^C\b", line)] == ['C "' + " ".join(map(str, command)) + '"'],
            "actual Verilator options/top/ordered sources are not pinned")
    inverse = {str(p): role for role, p in paths.items()}
    require(len(inverse) == len(paths) == 135, "opened roles alias")
    actual = {}
    for line in rows:
        if not re.match(r"^S\b", line):
            continue
        row = shlex.split(line)
        require(len(row) == 9 and row[0] == "S" and all(c.isdecimal() for c in row[1:7])
                and row[-1] in inverse, "unexpected or malformed Verilator open record")
        role, path = inverse[row[-1]], regular(Path(row[-1]))
        require(role not in actual and path.stat().st_size == int(row[1]) and digest(path) == pins[role],
                f"duplicate/changed open {role}")
        actual[role] = path
    require(actual.keys() == paths.keys() and ledger(stamp(actual)) == signature, "actual frontend closure differs")
    return actual


def class_sources(raw):
    require(re.findall(r"(?m)^VM_PARALLEL_BUILDS = (.+)$", raw) == ["1"], "translation collapsed to unity")
    text = raw.replace("\\\n", " ")
    groups = {}
    for key in ("VM_CLASSES_FAST", "VM_CLASSES_SLOW", "VM_SUPPORT_FAST", "VM_SUPPORT_SLOW",
                "VM_GLOBAL_FAST", "VM_GLOBAL_SLOW"):
        rows = re.findall(rf"(?m)^{key} \+=([^\n]*)$", text)
        require(len(rows) == 1, f"missing/duplicate generated class group {key}")
        groups[key] = rows[0].split()
    fast = groups["VM_CLASSES_FAST"] + groups["VM_SUPPORT_FAST"]
    slow = groups["VM_CLASSES_SLOW"] + groups["VM_SUPPORT_SLOW"]
    global_ = groups["VM_GLOBAL_FAST"] + groups["VM_GLOBAL_SLOW"]
    require(fast and slow and len(set(fast + slow)) == len(fast + slow)
            and all(MODELS.fullmatch(name) and name.startswith(MODEL) for name in fast + slow)
            and global_ == ["verilated", "verilated_threads"], "changed split model group identities")
    return {"fast": fast, "slow": slow, "global": global_}


def model_files(obj, groups):
    cxx = groups["fast"] + groups["slow"]
    path_names = {p.name for p in obj.iterdir() if p.is_file()}
    require({n for n in path_names if n.endswith(".cpp")} == {n + ".cpp" for n in cxx},
            "split C++ files are not exactly accounted for by generated class groups")
    return {name: regular(obj / name) for name in path_names}


def parse_dependency(raw, name, words_to_roles, primary):
    words = shlex.split(raw.replace("\\\n", " "))
    require(words[:1] == [name + ".o:"] and len(words) >= 3 and len(set(words[1:])) == len(words) - 1
            and all(word in words_to_roles for word in words[1:]), f"unbound C++ prerequisite: {name}")
    roles = [words_to_roles[word][0] for word in words[1:]]
    require(roles[0] == primary and (CODEWORD_REFERENCE in roles) == (name == TOP),
            f"wrong C++ first source or reference ownership: {name}")
    return roles


def dependency_rows(obj, groups, paths, tools):
    names = [*groups["fast"], *groups["slow"], *groups["global"], TOP]
    result, watched = {}, {}
    allowed = {str(paths[key]): (key, paths[key]) for key in (DRIVER, CODEWORD_REFERENCE)}
    allowed.update({str(p): (key, p) for key, p in tools.items() if key.startswith("verilator/")
                    and p.suffix in (".h", ".cpp")})
    for name, path in model_files(obj, groups).items():
        if path.suffix in (".cpp", ".h"):
            allowed[name] = ("obj/" + name, path)
    require({p.stem for p in obj.glob("*.o")} == set(names) and
            {p.stem for p in obj.glob("*.d")} == {*names, MODEL + "__ver"},
            "missing or extra split object/dependency")
    for name in names:
        dep, object_ = regular(obj / (name + ".d")), regular(obj / (name + ".o"))
        primary = (DRIVER if name == TOP else
                   "verilator/share/verilator/include/" + name + ".cpp" if name in groups["global"]
                   else "obj/" + name + ".cpp")
        result[name] = parse_dependency(dep.read_bytes().decode(), name, allowed, primary)
        watched.update({f"obj/{dep.name}": dep, f"obj/{object_.name}": object_})
    graph = canonical_json_sha(result)
    return result, graph, watched


def compile_graph(gate, obj, commands, paths, tools, groups, direct):
    model = model_files(obj, groups)
    before = stamp(model)
    require(digest(model[MODEL + ".h"]) == direct["header_sha256"], "wrong generated ABI")
    require(sha(MAKE_FRAGMENT.encode()) == MAKE_FRAGMENT_SHA256, "no-PCH Make recipe changed")
    fragment = gate.out / "split-no-pch.mk"
    write(fragment, MAKE_FRAGMENT.encode())
    # GNU Make -n is NOT read-only for the pinned allocator of archive
    # members ($(shell ...) expansions). Derive the plan from fresh classes.
    require(not list(obj.glob("*.verilator_deplist.tmp")), "preexisting archive member accumulator")
    _, make, cxx, _, _ = commands
    ar = tools["ar"]
    argv = (make, "-j1", "-f", MODEL + ".mk", "-f", fragment,
            "VM_DEFAULT_RULES=0", "VM_PARALLEL_BUILDS=1", "OBJCACHE=", "CXX=" + str(cxx),
            "LINK=" + str(cxx), "AR=" + str(ar) + " --thin", MODEL + "__ALL.a", MODEL)
    raw = gate.step("compile-split", argv, cwd=obj, timeout=1200)
    require(not any(path.suffix in (".gch", ".pch") or path.name.endswith("__ALL.cpp") for path in obj.iterdir())
            and stamp(model) == before and not list(obj.glob("*.verilator_deplist.tmp")),
            "unity/PCH, leftover archive list, or altered generated sources")
    all_names = [*groups["fast"], *groups["slow"], *groups["global"], TOP]
    live = []
    for line in raw.splitlines():
        if not line.startswith(str(cxx) + " "):
            continue
        words = shlex.split(line)
        if "-c" in words:
            require("-MMD" in words and "-std=c++17" in words and words.count("-o") == 1,
                    "unbound driver/runtime/generated compile flags")
            pos = words.index("-o")
            require(pos + 1 < len(words), "missing compile output")
            live.append(words[pos + 1])
    require(len(live) == len(set(live)) == len(all_names) and set(live) == {name + ".o" for name in all_names},
            "not every separate model/runtime/driver object was actually compiled")
    seen = gate.step("list-thin-archive", (ar, "t", MODEL + "__ALL.a"), cwd=obj, timeout=30).splitlines()
    expected = [name + ".o" for name in (*groups["fast"], *groups["slow"])]
    archive, binary = (regular(obj / name) for name in (MODEL + "__ALL.a", MODEL))
    with archive.open("rb") as stream:
        require(stream.read(8) == b"!<thin>\n" and seen == expected and len(set(seen)) == len(seen),
                "actual thin index duplicated, reordered or dropped a split object")
    with binary.open("rb") as stream:
        require(stream.read(4) == b"\x7fELF" and os.access(binary, os.X_OK), "not a fresh native executable")
    rows, dep_hash, used = dependency_rows(obj, groups, paths, tools)
    require(dep_hash == direct["compiler_prerequisite_ledger_sha256"] and len(rows) == direct["compiler_dependency_count"]
            and len(seen) == direct["thin_member_count"], "actual C++ prerequisite/split member graph changed")
    watched = {**{f"obj/{key}": path for key, path in model.items()}, **used,
               "split-no-pch.mk": fragment, f"obj/{MODEL}": binary, f"obj/{archive.name}": archive}
    gate.report.update(binary_sha256=digest(binary), split_class_groups=groups,
                       compiler_prerequisite_ledger_sha256=dep_hash, compiler_prerequisite_roles=rows,
                       thin_archive_sha256=digest(archive), thin_member_count=len(seen),
                       generated_model_sha256=before, compiler_object_count=len(live))
    return binary, watched


def receipt_result(mode, raw, direct):
    prefix = "PASS p2_guarded_rs_single_die_" + mode + " "
    expected = direct["modes"][mode]
    require(raw.startswith(prefix) and raw.endswith("\n"), f"{mode}: wrong native result")
    entries = raw[len(prefix):-1].split(" ")
    require(all(re.fullmatch(r"[a-z0-9_]+=(?:0|[1-9][0-9]*)", word) for word in entries),
            f"{mode}: malformed simulator result")
    fields = [word.split("=", 1) for word in entries]
    counts = {key: int(value) for key, value in fields}
    require(len(counts) == len(fields) and counts.get("checks", 0) > 0 and counts == expected["counts"]
            and sha(raw.encode()) == expected["stdout_sha256"], f"{mode}: native output differs from direct R2")
    return counts


def portable_archive(gate, paths):
    obj = gate.out / "obj"
    files = {p.relative_to(gate.out).as_posix(): regular(p) for p in obj.iterdir() if p.is_file()}
    require(paths.keys() <= files.keys() and len(files) >= 165 * 3, "incomplete archive closure")
    frozen = stamp(files)
    out = gate.out / "native-split-objects.tar.gz"
    # Preserve the complete thin archive's referenced objects; gzip stream,
    # no uncompressed duplicate and no unpacked read-back copy.
    with tarfile.open(out, "x:gz", compresslevel=1) as stream:
        for role, path in sorted(files.items()):
            stream.add(path, arcname=role, recursive=False)
            gate.sample()
    checked = {}
    with tarfile.open(out, "r:gz") as stream:
        for item in stream:
            require(item.isfile() and item.name in frozen and item.name not in checked, "wrong archived artifact role")
            with stream.extractfile(item) as payload:
                checked[item.name] = hashlib.file_digest(payload, "sha256").hexdigest()
            gate.sample()
    require(checked == frozen and stamp(files) == frozen, "portable archive byte roundtrip changed a referenced object")
    return out, frozen


def execute(args, out, d, report):
    span, backing = read_policy(SPAN), read_policy(BACKING)
    gate = Gate(out, report, span)
    roles, files, source_pins = inventory(backing, span, d)
    commands, tools, tool_pins = span.configure_tools(args)
    verilator, make, cxx, git, python = commands
    vr = verilator.parent.parent
    for role, (absolute, expected) in HOST_ADDITIONS.items():
        path = Path(absolute)
        require(span.executable(role) == path and path.is_file() and os.access(path, os.X_OK),
                f"selected {role} is not the pinned host program")
        tools[role], tool_pins[role] = path, expected
    for role, expected in AUX_RUNTIME.items():
        tools[role], tool_pins[role] = regular(vr / role.removeprefix("verilator/")), expected
    require(span.fingerprints(tools) == tool_pins, "changed measured tool or compiler support")
    head = checkout(gate, git, files, "before")
    report.update(checkout_head=head, source_sha256=source_pins, tool_sha256=tool_pins)
    require(gate.step("verilator-version", (verilator, "--version"), timeout=10) == span.VERILATOR_VERSION + "\n",
            "wrong actual Verilator release")
    project, config, generated = prepare_sources(gate, python, files, source_pins, backing, span)
    compiled = {**files, **generated}
    hdl_pins = stamp({role: compiled[role] for role in roles})
    require(ledger(hdl_pins, ordered=True) == d["ordered_hdl_sha256"], "ordered source byte closure changed")
    lint, trans, includes = arguments(roles, compiled, config)
    warning = lambda raw: frontend_warnings(raw, files, source_pins, span.no_diagnostics)
    lint_log = gate.step("lint", (verilator, *lint), timeout=120, parser=warning, limit=TRANSLATION_CAP)
    raw = gate.step("translate", (verilator, *trans), timeout=120, parser=warning, limit=TRANSLATION_CAP)
    obj = out / "obj"
    verfiles = regular(obj / (MODEL + "__verFiles.dat"))
    opened_paths = {**{role: compiled[role] for role in (*roles, *IMPLICIT)},
                    **{"verilator/" + role: tools["verilator/" + role] for role in span.VERILATOR_OPENED}}
    opened_pins = {**hdl_pins, **IMPLICIT,
                   **{"verilator/" + role: value for role, value in span.VERILATOR_OPENED.items()}}
    active = opened(verfiles.read_bytes().decode(), trans, opened_paths, opened_pins, d["opened_ledger_sha256"])
    manifest = verfiles.read_bytes().decode()
    source_row = next(line for line in manifest.splitlines(keepends=True) if line.startswith("S "))
    warning_controls = rejected(warning, {
        "foreign_include_note": raw.replace("VX_l2_sharer_tracker.sv", "unbound_sharer.sv", 1),
        "altered_macro_diagnostic": raw.replace("with different value", "with duplicate new value", 1),
        "extra_warning": raw + "%Warning-OTHER: not in the observed boundary\n",
    }, span)
    open_controls = rejected(lambda text: opened(text, trans, opened_paths, opened_pins, d["opened_ledger_sha256"]), {
        "no_assertions": manifest.replace(" --assert ", " ", 1),
        "duplicate_open": manifest + source_row,
        "missing_open": manifest.replace(source_row, "", 1),
    }, span)
    groups = class_sources(regular(obj / (MODEL + "_classes.mk")).read_bytes().decode())
    require(canonical_json_sha(groups) == d["class_ledger_sha256"], "fresh split class roles differ")
    report.update(ordered_hdl=list(roles), ordered_hdl_sha256=d["ordered_hdl_sha256"], actual_opened_sources=stamp(active),
                  split_class_ledger_sha256=d["class_ledger_sha256"],
                  rejected_warning_controls=warning_controls, rejected_open_controls=open_controls,
                  opened_ledger_sha256=d["opened_ledger_sha256"], verfiles_sha256=digest(verfiles),
                  contextual_warning_records={"lint": warning(lint_log), "translate": warning(raw)},
                  configured_headers=HEADERS, generated_source_sha256=project.generated_ledger(),
                  explicit_include_roles=[CFG_DIR, *("hw/rtl" + ("/" + role if role else "") for role in INCLUDE_ROLES)])
    binary, native = compile_graph(gate, obj, commands, files, tools, groups, d)
    watched = stamp(native)
    for mode, extra in MODES.items():
        require(digest(binary) == report["binary_sha256"], "native binary changed")
        name = "simulate-" + mode.replace("_", "-")
        actual = gate.step(name, (binary, *extra), timeout=90)
        result = receipt_result(mode, actual, d)
        negatives = rejected(lambda text: receipt_result(mode, text, d), {
            "repeated_pass": actual + actual,
            "altered_checks": actual.replace(f" checks={result['checks']}", f" checks={result['checks'] + 1}", 1),
        }, span)
        report["modes"][mode] = {"counts": result, "argv": list(extra), "binary_sha256": digest(binary),
                                 "stdout_sha256": gate.steps[name]["log_sha256"], "rejected_controls": negatives}
    require(checkout(gate, git, files, "after") == head and tuple(gate.steps) == PLAN, "checkout/process order changed")
    project.postflight()
    archives, archive_members = portable_archive(gate, {k: p for k, p in native.items() if k.startswith("obj/")})
    report.update(assertions_enabled=True, native_checks=sum(row["counts"]["checks"] for row in report["modes"].values()),
                  native_archive=archives.name, native_archive_sha256=digest(archives),
                  archived_file_count=len(archive_members), archived_file_ledger_sha256=ledger(archive_members))
    require(report["native_checks"] == d["native_checks"] and stamp(files) == source_pins
            and span.fingerprints(tools) == tool_pins and stamp(native) == watched
            and stamp(active) == opened_pins and all(digest(out / record["log"]) == record["log_sha256"]
                                                   for record in gate.steps.values()),
            "source, tool or measured artifacts changed")
    gate.sample()


def release_seal():
    require(isinstance(DIRECT, dict), "P114 direct receipts have not been sealed")
    required = ("wrapper_sha256", "board_sha256", "driver_sha256", "ordered_hdl_sha256",
                "opened_ledger_sha256", "header_sha256", "verfiles_sha256", "class_ledger_sha256",
                "compiler_prerequisite_ledger_sha256", "binary_sha256", "thin_sha256",
                "native_archive_sha256", "bound_summary_sha256")
    require(all(SHA.fullmatch(DIRECT.get(k, "")) for k in required)
            and all(OID.fullmatch(DIRECT.get(key, "")) for key in
                    ("base_tree", "canonical_snapshot_source", "canonical_snapshot_tree"))
            and set(DIRECT.get("overlay_blobs", {})) == {PRODUCT, BOARD, DRIVER}
            and all(OID.fullmatch(oid) for oid in DIRECT["overlay_blobs"].values())
            and DIRECT.get("parent") == PARENT and tuple(DIRECT.get("modes", {})) == tuple(MODES)
            and all(SHA.fullmatch(value.get("stdout_sha256", "")) and value.get("counts", {}).get("checks", 0) > 0
                    for value in DIRECT["modes"].values())
            and DIRECT["native_checks"] == sum(value["counts"]["checks"] for value in DIRECT["modes"].values())
            and DIRECT["thin_member_count"] + 3 == DIRECT["compiler_dependency_count"]
            and DIRECT["archived_files"] > DIRECT["compiler_dependency_count"] * 3
            and 0 < DIRECT["max_sampled_artifacts_bytes"] <= CAP and DIRECT["min_sampled_available_bytes"] >= ABORT,
            "incomplete independently executed direct reference")
    return DIRECT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--make", default="make")
    args = parser.parse_args()
    report = {"schema_version": 1, "outcome": "fail", "steps": {}, "modes": {},
              "scope": "Optional two-node single die; authentic existing P2 cache/NoC and modeled guarded RS memory.",
              "storage": {"free_floor_bytes": FLOOR, "required_initial_free_bytes": START, "sampled_abort_bytes": ABORT,
                          "artifact_cap_bytes": CAP, "translation_artifact_cap_bytes": TRANSLATION_CAP}}
    out = None
    try:
        d = release_seal()
        require(not args.out_dir.is_symlink(), "symbolic output alias")
        candidate = args.out_dir.resolve()
        require(path_ok(candidate) and not candidate.is_relative_to(ROOT), "out-dir must be safely external")
        candidate.mkdir(parents=True, exist_ok=True)
        require(not any(candidate.iterdir()), "fresh empty evidence output required")
        out = candidate
        report["bound_direct"] = d
        execute(args, out, d, report)
        report["outcome"] = "pass"
        data = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
        result_files = {f.name: regular(f) for f in out.iterdir() if f.is_file()}
        pins = stamp(result_files)
        pins["summary.json"] = sha(data)
        write(out / "verification.sha256", "".join(f"{value}  {role}\n" for role, value in sorted(pins.items())).encode())
        require(stamp(result_files) == {k: v for k, v in pins.items() if k != "summary.json"}, "receipt readback failed")
        write(out / "summary.json", data)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError,
            subprocess.SubprocessError, tarfile.TarError) as exc:
        report.update(outcome="fail", error=str(exc))
        if out is not None:
            try:
                write(out / "summary.failed.json", (json.dumps(report, sort_keys=True, indent=2) + "\n").encode())
            except OSError as write_error:
                print(f"P114 failure receipt: {write_error}", file=sys.stderr)
        print(f"P114 single-die guarded RS: {exc}", file=sys.stderr)
        return 1
    print("P114 single-die guarded RS PASS: all exact named native modes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
