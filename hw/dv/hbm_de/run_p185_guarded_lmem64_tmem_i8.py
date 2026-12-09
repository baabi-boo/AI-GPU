#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fresh configured P185 modeled CTA0 LMEM64 -> TMEM -> stock INT8 proof."""

import argparse
import ast
from hashlib import file_digest, sha1, sha256
import json
from pathlib import Path
import os
import re
import resource
import runpy
import shlex
import shutil
import subprocess
import sys
import tarfile
import time

DV = "hw/dv/hbm_de/"
DXA = "hw/rtl/dxa/v2/"
SIM = "sim/common/dxa_guarded/"
RT = "sw/runtime/"
TOP = "VX_dxa_guarded_sim_top"
TOP_SOURCE = SIM + TOP + ".sv"
MODEL = "V" + TOP
SELF = DV + "run_p185_guarded_lmem64_tmem_i8.py"
PROJECTION = DV + "project_p185_guarded_tile.py"
FIXTURE = DV + "test_dxa_lmem64_tmem_i8_cli.py"
P141 = "hw/dv/noc_coherence/sim/run_p141_clean_paired_sram_empty_way.py"
P145 = DV + "run_guarded_gzip_tmem_i8_tile.py"
P158 = DV + "run_p158_tmem_i8_kpair.py"
VLT = "hw/unittest/verilator.vlt.in"
PARTS = ("dxa_guarded_sim_runner", "dxa_guarded_sim_main",
         "dxa_hbm_phy_media", "dxa_guarded_completion_store")
PACKS = ("dxa-transport-client", "dxa-guarded-batch", "dxa-le128")
AUTHORED = tuple(DXA + n + ".sv" for n in (
    "VX_dxa_v2_lmem64_compute_permit", "VX_dxa_v2_cta_lmem64_snapshot_owner",
    "VX_dxa_v2_lmem64_lsu_lease", "VX_dxa_v2_lmem64_tmem_store_owner",
    "VX_dxa_v2_lmem64_tmem_i8_backend"))
BRIDGE = (DXA + "VX_dxa_v2_tmem_shared_ports_pkg.sv",
          DXA + "VX_dxa_v2_tmem_i8_tile_consumer.sv")
PROJECTED_ROLES = {
    DXA + "VX_dxa_v2_b2_banked_descriptor_queue.sv",
    DXA + "VX_dxa_v2_b2_host_descriptor_queue.sv", TOP_SOURCE,
    *(SIM + n for n in ("dxa_guarded_sim_runner.cpp", "dxa_guarded_sim_main.cpp",
                         "dxa_guarded_sim_runner.h")),
}
FROZEN_MISC = (
    "configure",
    "config.mk.in",
    "VERSION",
    "VX_config.toml",
    "VX_types.toml",
    "vortex_opae.toml",
    "profiles/aigpu-b2-tile.json",
    "ci/gen_config.py",
    "sw/runtime/Makefile",
    "hw/dv/hbm_de/run_guarded_gzip_tmem_i8_tile.py",
    "hw/dv/noc_coherence/sim/run_p141_clean_paired_sram_empty_way.py",
    "hw/dv/hbm_de/run_p158_tmem_i8_kpair.py",
    "sim/common/dxa_guarded/rtl_sources.list",
    "sim/common/dxa_guarded/split_no_pch.mk",
    "sw/runtime/common/dxa_transport_client.cpp",
    "sw/runtime/common/dxa_guarded_batch.cpp",
    "sw/runtime/common/dxa_le128.cpp",
    "sw/runtime/include/experimental/dxa_transport_client.h",
    "sw/runtime/include/experimental/dxa_guarded_batch.h",
    "sw/runtime/include/experimental/dxa_le128.h",
    "sw/runtime/tools/dxa_le128/dxa_le128_tool.cpp",
    "sw/runtime/tools/dxa_le128/dxa_le128_tool.h",
    "sw/runtime/tools/dxa_le128/dxa_le128_tool_main.cpp",
    "sw/runtime/tools/dxa_payload_image/dxa_payload_image.cpp",
    "sw/runtime/tools/dxa_payload_image/dxa_payload_image.h",
    "sw/runtime/tools/dxa_payload_image/dxa_payload_image_main.cpp",
    "sim/common/dxa_guarded/dxa_guarded_sim_runner.h",
    "sim/common/dxa_guarded/dxa_guarded_sim_main.cpp",
    "sim/common/dxa_guarded/dxa_guarded_sim_runner.cpp",
    "sim/common/dxa_guarded/dxa_hbm_phy_media.cpp",
    "sim/common/dxa_guarded/dxa_hbm_phy_media.h",
    "sim/common/dxa_guarded/dxa_guarded_completion_store.cpp",
    "sim/common/dxa_guarded/dxa_guarded_completion_store.h",
)
REPO_IMPLICIT = (
    "hw/rtl/VX_define.vh",
    "hw/rtl/VX_platform.vh",
    "hw/rtl/VX_scope.vh",
    "hw/rtl/libs/VX_1rw1r_ram.sv",
    "hw/rtl/libs/VX_cyclic_arbiter.sv",
    "hw/rtl/libs/VX_demux.sv",
    "hw/rtl/libs/VX_dp_ram.sv",
    "hw/rtl/libs/VX_elastic_buffer.sv",
    "hw/rtl/libs/VX_fifo_queue.sv",
    "hw/rtl/libs/VX_find_first.sv",
    "hw/rtl/libs/VX_generic_arbiter.sv",
    "hw/rtl/libs/VX_gto_arbiter.sv",
    "hw/rtl/libs/VX_lzc.sv",
    "hw/rtl/libs/VX_matrix_arbiter.sv",
    "hw/rtl/libs/VX_onehot_encoder.sv",
    "hw/rtl/libs/VX_onehot_mux.sv",
    "hw/rtl/libs/VX_pending_size.sv",
    "hw/rtl/libs/VX_pipe_buffer.sv",
    "hw/rtl/libs/VX_pipe_register.sv",
    "hw/rtl/libs/VX_popcount.sv",
    "hw/rtl/libs/VX_priority_arbiter.sv",
    "hw/rtl/libs/VX_priority_encoder.sv",
    "hw/rtl/libs/VX_rr_arbiter.sv",
    "hw/rtl/libs/VX_scan.sv",
    "hw/rtl/libs/VX_sp_ram.sv",
    "hw/rtl/libs/VX_stream_buffer.sv",
    "hw/unittest/verilator.vlt.in",
)
STOCK_INPUT_COUNT = 176
STOCK_INPUT_SHA = "369cda2b497d4d20d136cd31b356727516763211e22cf82bed6a50d506e128b0"
STOCK_ORDER_SHA = "f28f3097026f4bf9bced35a481338d61fb6c506c14d25c5d31aae5458af94989"
SESSION_HELPER_SHA = "af2166e1ae28848c91a26a43e5ddea9bb3d80d8d368a55eabfd162f4f39c8c5f"
FRONTEND_WARNING_SHA = frozenset((
    "4d77d7a276b7b35a1f82a55df3d49d0fcc08349d76f08f0ceaa0b6b4605187db",
    "b3a5855bd9c2d7ac8048f5d0f594b827fa0de68cb9cadc83bc6b557da68613ff",
    "f0f56bb3157f39fbb763604e97b53645d1a94d64460c39befc296e0be1c825e3",
    "a1115cb528088c91c2e0dd5699e78c2175bd29c525c30f97af2c341ac9e11773",
    "4e31715fb82e4a9cad39a565c0f77943f7a24425351ea8c24eda7fc0b36f3db8",
))
CFG_HEADERS = {
    "VX_config.vh": "d9a123de82f2fce0a7f5df526be6498c899e379cc0e63613c1534711e5566508",
    "VX_types.vh": "1896f4b7c3872b40bd0f953e0f200ffa143da631f49150399ca098cc7f5cb120",
}
# Receipt from an independently run exact direct composition. Absolute paths,
# generated timestamps, ELF link maps and timing are measured anew in this run.
DIRECT = {
    "actual_opens": 153,
    "cli_counts": [
        290,
        11
    ],
    "cli_files": {
        "actual-changed-a.stderr": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "actual-changed-a.stdout": "fdbd7c35a13d38b4a4901397811de43b00ce949bd33a13b75dcd6eb110f98586",
        "actual.stderr": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "actual.stdout": "57e4357383b10ae50d16f14a65567806f298712890a93c5ac670f8a18142876f",
        "desc-a-rank2.le128": "28bb3c017bdf8dd77dc341b955510567ed5c4c6411334df7624b4190401afd79",
        "desc-a-rank2.stderr": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "desc-a-rank2.stdout": "28bb3c017bdf8dd77dc341b955510567ed5c4c6411334df7624b4190401afd79",
        "desc-a.le128": "5e4ac4996d8692bfced162b68c38d40d26a44dd8d6727f5f64ccc57f675af5c6",
        "desc-a.stderr": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "desc-a.stdout": "5e4ac4996d8692bfced162b68c38d40d26a44dd8d6727f5f64ccc57f675af5c6",
        "desc-b.le128": "289a6b524f9455243fba36740ced72899af5006a174c6ae1e7be1e358ce6c086",
        "desc-b.stderr": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "desc-b.stdout": "289a6b524f9455243fba36740ced72899af5006a174c6ae1e7be1e358ce6c086",
        "failed-real-b.stderr": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "failed-real-b.stdout": "04f02928a7e33b1ed24e346985d888443fffa3874cf4381b90e96d218966fb52",
        "input-a-changed.bin": "c79e14903daa7244b0f00c87cdee97f2c9afe0a05c9789ac3dff226da540c216",
        "input-a-changed.payload": "4c6c47b36caaea109ece4cd6a122150ecb4f54464b776448c08f1cb03f7645f9",
        "input-a-changed.stderr": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "input-a-changed.stdout": "4c6c47b36caaea109ece4cd6a122150ecb4f54464b776448c08f1cb03f7645f9",
        "input-a.bin": "c01c00685b8eb4928b46373fe91e13f7db5e9cbc8f0be9fc8090bf63376b066e",
        "input-a.payload": "2540190c765cf8760f13c18aab59881a27604d4441a5a3c3377bda309b9bb437",
        "input-a.stderr": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "input-a.stdout": "2540190c765cf8760f13c18aab59881a27604d4441a5a3c3377bda309b9bb437",
        "input-b.bin": "ac503483641442e577731c22c38d5a51a6d7692cfc2e257f259046495f0b7962",
        "input-b.payload": "63887838666479d471c16058a593aafe1e41c54184a7dc5c95741e27b9051b80",
        "input-b.stderr": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "input-b.stdout": "63887838666479d471c16058a593aafe1e41c54184a7dc5c95741e27b9051b80",
        "rank-two-stock-only.stderr": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "rank-two-stock-only.stdout": "ca28f385f4fdc38fd5bce864f75c6ac42ec2dc128ae358b82e297b756bf245bc",
        "uncorrectable-source.stderr": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "uncorrectable-source.stdout": "318a35f513af3ca77eacccbd0320256fa75bd6bc6bae835a09a626930aca7922"
    },
    "compiler_command_graph_sha256": "1215f20ab4dc2f8cf2c263e64891a0a08e3f5da826590f961316525c9ea2369d",
    "compiler_graph_sha256": "b9d267deaf935e650164898565ab5b8e37e883e050132658c6c96f05544cdbb3",
    "header_sha256": "41ca8de1321cef32d8641cb6945e90157d19f5770f820c87fdec4814c772519c",
    "members": {
        "VVX_dxa_guarded_sim_top__ALL.a": [
            153,
            "5a0c17b23a7608cd61bd6a740cc5850c74b362279c1e5dbe835fcc36aba57f52"
        ],
        "libverilated.a": [
            2,
            "8a1bb79d6cccdbf8ff3ff94b60e731ebcdd8e914a950014274371d689bef169c"
        ]
    },
    "new_source_sha256": {
        "hw/dv/hbm_de/project_p185_guarded_tile.py": "57228b326b9aa945ee7970f911bd73009d1f8071dd25d72497d04c47f65a80d8",
        "hw/dv/hbm_de/test_dxa_lmem64_tmem_i8_cli.py": "6c77af87f0f682dd4845f37365bc9f7cbe380a7614795103660bfe8ecf1f655f",
        "hw/rtl/dxa/v2/VX_dxa_v2_cta_lmem64_snapshot_owner.sv": "ccff6e3a4981bbc88f06eb8ff70f81b7c6d4be53b96ea2492e624828ca24d951",
        "hw/rtl/dxa/v2/VX_dxa_v2_lmem64_compute_permit.sv": "4cf516368140155a045a93dc043a1b66ebe9e0db124d384b06da85ad2522c16a",
        "hw/rtl/dxa/v2/VX_dxa_v2_lmem64_lsu_lease.sv": "187643594eac059506e0cfd01abb1239b491f415d949a53aca55fa25bd682b5e",
        "hw/rtl/dxa/v2/VX_dxa_v2_lmem64_tmem_i8_backend.sv": "1f9823f7a1ca024bb9e4a8a98f50785c1ac4190246a5646930e09f3d78330307",
        "hw/rtl/dxa/v2/VX_dxa_v2_lmem64_tmem_store_owner.sv": "f49448f1c655cb0969181251dfab57df415ad29b0988f41e2934131c75a42ca7"
    },
    "ordered_hdl": 121,
    "ordered_roles_sha256": "bba166e111d255c0544a8c7d711b34338362bcbeb47ec54f63f602447cbdf666",
    "projected_sha256": {
        "hw/rtl/dxa/v2/VX_dxa_v2_b2_banked_descriptor_queue.sv": "af6d3741e3a86b7992982ff295a8fd6b5df2bc6dea149e6bbd6b72d2e070532a",
        "hw/rtl/dxa/v2/VX_dxa_v2_b2_host_descriptor_queue.sv": "4bdc2a58d7d7ef97b134e106e0426493facdc42ffae8f1a2652b44a98fe3a1db",
        "sim/common/dxa_guarded/VX_dxa_guarded_sim_top.sv": "53fabbc6791dab6283dbf6fa05d04d3f754b744c57d27fa7aead9af42ba3bfab",
        "sim/common/dxa_guarded/dxa_guarded_sim_main.cpp": "48c539585c7a51bae3e0c80a92308e1331dff05fbfd5f5a8a97baae406c713f3",
        "sim/common/dxa_guarded/dxa_guarded_sim_runner.cpp": "ae1a9eaef6fd9ab60875e7bdc0615986fadd45fea10406f9cd3c22215f218e47",
        "sim/common/dxa_guarded/dxa_guarded_sim_runner.h": "ba56c75f17b2c6f504a90f6ebd0b55a58890b2d666d5b10f3938e47874f6b7c5"
    },
    "provenance": {
        "base_head": "6b9d971306db15959ea3aff3834d002900a32e57",
        "base_tree": "dd0df8d0ca5cbeda82301f9e5d20901e142c594a",
        "composition": "R3 strict projected C++ relink against unchanged asserted split R2 stock RTL; staged overlays, not a clean mounted checkout",
        "elf_sha256": "736e524c563c6a21ed68c81cefac31c1559c7d57826d758011804a968850086f",
        "frontend_dat_sha256": "706fe8c0db1b973257b552aceb7ed7ee78e4fdcbe82fc79705ca35cc1820ba8a",
        "raw_marker_sha256": "f3bb12b2cd553bfbfc2c3afbc8c3a2c65aa1ed6142580d38a9efd0572c5eacb8"
    }
}


PYTHON = "/usr/bin/python3"
MAKE = "/usr/bin/make"
CXX = "/usr/bin/g++"
AR = "/usr/bin/ar"
TAR = "/usr/bin/tar"
ZSTD = "/usr/bin/zstd"
GIT = "/usr/bin/git"
READELF = "/usr/bin/readelf"
PROFILE = "aigpu-b2-tile"
CPP = ("-std=c++17", "-O2", "-Wall", "-Wextra", "-Wconversion",
       "-Wsign-conversion", "-Werror", "-pedantic-errors")
CAP = 640 << 20
ABORT = (10 << 30) + (128 << 20)
START = ABORT + CAP
PATH = re.compile(r"/[A-Za-z0-9_./+-]+")
ROLE = re.compile(r"[A-Za-z0-9_./+-]+")
HOST_TOOLS = {
    PYTHON: "889c603f0d17cb54060951bcf4c4f9b8c9ebd9e52b392c70209bbb9755d797d9",
    GIT: "356db14e102d68a1a37d8a1ac577dfd678d45d46e92f468bef8b7154e7bfdc60",
    READELF: "4a387d80a70e6e97ef940a666fab59d5c38e7cf19ff907192fa983cb8505a7de",
    "/usr/bin/ld": "d2766988b6a1b1d1518cdc09242e726d1f24e151e16410ada3092b11ffd9081b",
    "/usr/bin/as": "07dd8551ea0aa065975e4dddb8e1bb7dc308d12d54eca22c3858db79467c7cb9",
    "/usr/bin/install": "daa4c9bda9ae0ebc3c778b7778c2634d85674690673facea20f6984b976f4e91",
    "/usr/bin/mkdir": "bd3d9b36a1cc1c63b8dca7967003f4e5b0bb8556c87cbb7c1916aa358bf3f053",
    "/usr/bin/mv": "7db4661c6397fe5fd5ba6837692aa5adb7dce1efc656369d7b08dfd6ece525a0",
    "/usr/bin/dash": "a6f559e00b69a4aa4d8cb607be18d9386c5aee55c509e2c075549dcf00e00fc7",
    "/usr/bin/perl": "b85210f03baeb859ee20b1324e59497f27f319eda9e2d3d1ecd163a79d884a7d",
    "/usr/libexec/gcc/x86_64-linux-gnu/14/cc1plus": "3064a74d411cc6a72fa3d8d2ce47d72925a42807d89d60618d8467b0eb10c948",
    "/usr/libexec/gcc/x86_64-linux-gnu/14/collect2": "ea31a4cebd9df1b6428c463428d461ccecfe66c897936409d5b2cde0b3af9e27",
}
RUNTIME_SHARED = {
    "libstdc++.so.6": "972bb2a18b71140dab0240f8a1f68ab3fb1d56bcd4c4f824a91b70888faf5a00",
    "libm.so.6": "6d567d53e895273ca14a1f9dc164fc6c8d39aed2f60aa46a733c2784228915f3",
    "libgcc_s.so.1": "30c61ab012a4241bed033725a09b61f5fdd3bb7df95ee852d0b096520524c7af",
    "libc.so.6": "cc7377e8816cefadbb4ee083f5387f67a4a883d90bc273160842a6ac075af662",
}


def need(ok, why):
    if not ok:
        raise ValueError(why)


def h(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")


def j(value):
    return sha256(encoded(value)).hexdigest()


def doc(path, value):
    with path.open("x", encoding="ascii") as stream:
        json.dump(value, stream, indent=2, sort_keys=True)
        stream.write("\n")


def canonical(value, directory=False):
    p = Path(value)
    need(PATH.fullmatch(str(p)) and p.resolve(strict=True) == p
         and (p.is_dir() if directory else p.is_file()), f"unbound path: {p}")
    return p


def role_name(name):
    p = Path(name)
    need(ROLE.fullmatch(name) and not p.is_absolute() and name == p.as_posix()
         and all(x not in (".", "..") for x in p.parts), f"invalid proof role: {name}")
    return name


def checked(files):
    for p, expected in files.items():
        need(h(canonical(p)) == expected, f"byte identity changed: {p}")


def check_aliases(aliases):
    for path, target in aliases.items():
        need(Path(path).resolve(strict=True) == Path(target), f"bound tool alias changed: {path}")


def literals(path, keys):
    result = {}
    for row in ast.parse(path.read_bytes(), filename=str(path)).body:
        if (isinstance(row, ast.Assign) and len(row.targets) == 1
                and isinstance(row.targets[0], ast.Name) and row.targets[0].id in keys):
            name = row.targets[0].id
            need(name not in result, f"ambiguous fixed source manifest role: {name}")
            result[name] = ast.literal_eval(row.value)
    need(set(result) == set(keys), "missing fixed source manifest role")
    return result


def source_closure(src):
    # ORDERED, not a filesystem glob or a new interpretation of P145's simulator.
    base = (src / (SIM + "rtl_sources.list")).read_text(encoding="ascii").splitlines()
    stock = literals(src / P145, {"ORDERED", "INPUT_SHA"})
    tile = [n for n in stock["ORDERED"] if n.startswith(("hw/rtl/tmem/", "hw/rtl/tcu/v2/"))]
    need(len(base) == 53 and base[-1] == TOP_SOURCE and len(tile) == 61
         and len(set(base + tile)) == 114 and j(base + tile) == STOCK_ORDER_SHA,
         "stock ordered source selection changed")
    names = {*FROZEN_MISC, *REPO_IMPLICIT, *base, *tile, *BRIDGE}
    frozen = {n: h(canonical(src / role_name(n))) for n in sorted(names)}
    need(len(frozen) == STOCK_INPUT_COUNT and j(frozen) == STOCK_INPUT_SHA
         and all(frozen[n] == stock["INPUT_SHA"][n] for n in tile), "frozen stock bytes changed")
    new = DIRECT["new_source_sha256"]
    need(set(new) == {*AUTHORED, PROJECTION, FIXTURE}, "authored source seal is incomplete")
    checked({src / n: v for n, v in new.items()})
    own = canonical(src / SELF)
    need(own == Path(__file__).resolve(strict=True), "invoke the checked-in P185 verifier")
    # The configured trigger evolves with later docs/optional targets; byte-bind
    # the actually selected HEAD here instead of requiring its own future hash.
    files = {**frozen, **new, SELF: h(own), "Makefile.in": h(canonical(src / "Makefile.in"))}
    ordered = [*base[:-1], *tile, *BRIDGE, *AUTHORED, TOP_SOURCE]
    need(len(ordered) == len(set(ordered)) == DIRECT["ordered_hdl"]
         and j(ordered) == DIRECT["ordered_roles_sha256"], "mounted role order changed")
    return files, ordered


def configured(src, build):
    # Exactly the generated config, with supported configure substitutions only.
    # Never load a configurable Make expression from an unverified config.mk.
    stamp = canonical(build / ".config.stamp")
    parts = [x.split("=", 1) for x in stamp.read_text(encoding="ascii").split()]
    need(all(len(x) == 2 for x in parts), "malformed configure stamp")
    state = dict(parts)
    version = dict(x.split("=", 1) for x in (src / "VERSION").read_text(encoding="ascii").splitlines())
    need(len(parts) == len(state) and set(state) ==
         {"XLEN", "TOOLDIR", "OSVERSION", "PREFIX", "PROFILE", "SOURCE_DIR", "BUILDDIR", *version},
         "wrong configure stamp roles")
    need(state["PROFILE"] == PROFILE and state["XLEN"] == "64"
         and state["SOURCE_DIR"] == str(src) and state["BUILDDIR"] == str(build)
         and all(state[k] == v for k, v in version.items()), "requires configured RV64 B2 tile")
    need(PATH.fullmatch(state["TOOLDIR"]) and PATH.fullmatch(state["PREFIX"])
         and re.fullmatch(r"[A-Za-z0-9_.+-]+/[A-Za-z0-9_.+-]+", state["OSVERSION"]),
         "unbound configure parameters")
    keys = ("XLEN", "TOOLDIR", "OSVERSION", "BUILDDIR", "PROFILE",
            "TOOLCHAIN_REV", "VORTEX_VERSION", "GEM5_REV", "FIRESIM_REV")
    replacements = {**{k: state[k] for k in keys},
                    "VORTEX_HOME": str(src), "INSTALLDIR": state["PREFIX"]}
    bindings = {build / "config.mk": src / "config.mk.in", build / "Makefile": src / "Makefile.in"}
    for p, template in bindings.items():
        raw = canonical(template).read_text(encoding="utf-8")
        expect = re.sub(r"@([A-Z0-9_]+)@", lambda m: replacements.get(m[1], m[0]), raw)
        need(canonical(p).read_bytes() == expect.encode("utf-8"), f"unbound configured {p.name}")
    cfg = {build / "hw" / n: v for n, v in CFG_HEADERS.items()}
    checked(cfg)
    rt = canonical(build / RT / "Makefile")
    need(h(rt) == h(src / RT / "Makefile"), "unbound configured runtime makefile")
    return cfg | {p: h(p) for p in (*bindings, stamp, rt)}


def tools(src, ver):
    kit = ver.parents[1]
    need(ver == kit / "bin/verilator", "requires pinned bin/verilator layout")
    root = kit / "share/verilator"
    inc = root / "include"
    cfg = literals(src / P141, {"TOOL_FILES", "NATIVE_EXECUTABLES"})
    deps = literals(src / P158, {"SUPPORT", "SUPPORT_SHA", "MAKE_RULES_SHA", "AR_SHA"})
    support = {canonical(inc / n): h(inc / n) for n in deps["SUPPORT"]}
    joined = "".join(f"{v}  {p.name}\n" for p, v in support.items())
    need(sha256(joined.encode("ascii")).hexdigest() == deps["SUPPORT_SHA"],
         "Verilator compile-support input bytes changed")
    sources = {kit / n: v for n, v in cfg["TOOL_FILES"].items()}
    runtime = {Path("/usr/lib/x86_64-linux-gnu") / n: v for n, v in RUNTIME_SHARED.items()}
    native = {**cfg["NATIVE_EXECUTABLES"], **HOST_TOOLS, AR: deps["AR_SHA"],
              TAR: "38adf50825f773d353d6bda1a7cd70c22f8877823e44821c1d2bd0a52ddc3871",
              ZSTD: "3db77c98f0ff3f06c6216116c57af09f3e668e0655172f9be983ee0737d2d9b0"}
    aliases = {str(Path(p)): str(Path(p).resolve(strict=True)) for p in (*native, *runtime)}
    paths = {Path(aliases[str(p)]): v for p, v in (native | runtime).items()}
    bound = sources | support | paths | {inc / "verilated.mk": deps["MAKE_RULES_SHA"]}
    checked(bound)
    check_aliases(aliases)
    return root, bound, aliases, set(support)


def checkout(scope, src, roles, phase):
    git = (GIT, "--no-optional-locks", "-C", src, "-c", "core.fsmonitor=false",
           "-c", "core.untrackedCache=false")
    kw = {"cwd": scope.path}
    need(not scope.exec("tracked-status-" + phase,
                        (*git, "status", "--porcelain=v1", "--untracked-files=no"), **kw),
         "tracked checkout is not clean")
    top = scope.exec("checkout-root-" + phase, (*git, "rev-parse", "--show-toplevel"), **kw)
    need(top.decode().splitlines() == [str(src)], "not the selected source checkout")
    identity = scope.exec("checkout-identities-" + phase, (
        *git, "rev-parse", "HEAD^{commit}", "HEAD^{tree}"), **kw).decode().splitlines()
    need(len(identity) == 2 and all(re.fullmatch("[0-9a-f]{40}", n) for n in identity),
         "expected SHA-1 HEAD/tree")
    listing = scope.exec("checkout-inputs-" + phase, (
        *git, "ls-tree", "-r", "-z", identity[1], "--", *sorted(roles)), **kw)
    found = {}
    for row in listing.split(b"\0")[:-1]:
        match = re.fullmatch(rb"100(?:644|755) blob ([0-9a-f]{40})\t([A-Za-z0-9_./+-]+)", row)
        need(match is not None, "ambiguous Git source record")
        oid, name = (x.decode("ascii") for x in match.groups())
        need(name in roles and name not in found, "unbound Git source record")
        data = (src / name).read_bytes()
        need(sha1(f"blob {len(data)}\0".encode() + data).hexdigest() == oid
             and sha256(data).hexdigest() == roles[name], f"HEAD/content drift: {name}")
        found[name] = oid
    need(set(found) == set(roles), "input not in the exact HEAD tree")
    return identity, found


def warnings(raw, src):
    before, report, after = raw.decode("utf-8").replace(str(src), "{SOURCE}").partition(
        "- V e r i l a t i o n   R e p o r t: ")
    chunks = re.findall(r"(?ms)^%Warning-[^\n]*\n.*?(?=^%Warning-|\Z)", before)
    actual = {sha256(chunk.encode()).hexdigest() for chunk in chunks}
    need(report and after.startswith("Verilator 5.050 ") and "".join(chunks) == before
         and "%" not in after and len(chunks) == 5 and actual == FRONTEND_WARNING_SHA,
         "unrecognized frontend diagnostic (no warning waiver)")
    return sorted(actual)


def recorded_frontend(dat, argv, expected):
    rows = dat.read_text(encoding="utf-8").splitlines()
    command = [shlex.split(row) for row in rows if row.startswith("C ")]
    # Verilator's C row is a quoted outer record; its inner string is the
    # literal join, not a shell command. The 1'b1 apostrophe must stay intact.
    need(command == [["C", " ".join(map(str, argv[1:]))]], "actual translator argument order changed")
    roles = {}
    for row in rows:
        if not row.startswith("S "):
            continue
        f = shlex.split(row)
        need(len(f) == 9 and f[1].isdigit(), "malformed translator open")
        p = canonical(f[-1])
        need(p in expected and p not in roles and int(f[1]) == p.stat().st_size,
             f"unexpected translator open: {p}")
        roles[p] = h(p)
    need(roles == expected and len(roles) == DIRECT["actual_opens"], "translator input closure changed")
    return {str(p): v for p, v in roles.items()}


def depfiles(p, target):
    rows = p.read_text(encoding="utf-8").replace("\\\n", " ").splitlines()
    dest, sep, prereq = rows[0].partition(":")
    need(sep and dest == str(target), f"incorrect object target in {p}")
    parts = shlex.split(prereq)
    need(parts and len(parts) == len(set(parts)), f"ambiguous dependencies in {p}")
    need(all(row.strip().endswith(":") and row.strip()[:-1] in parts for row in rows[1:]),
         f"unbound extra dependency rule: {p}")
    return parts


def cpp_commands(log):
    return [shlex.split(row) for row in log.decode("utf-8").splitlines() if row.startswith(CXX + " ")]


def obj_graph(scope, obj, inc, support, log):
    need(not any(p.name.endswith((".gch", ".pch", "__ALL.cpp")) for p in obj.iterdir()),
         "expected actual split compilation without PCH or unity")
    parts = {}
    for arch in (MODEL + "__ALL.a", "libverilated.a"):
        path = canonical(obj / arch)
        with path.open("rb") as fd:
            need(fd.read(8) == b"!<thin>\n", f"expected genuine thin archive: {arch}")
        raw = scope.exec(arch + "-members", (AR, "t", arch), obj)
        members = raw.decode("ascii").splitlines()
        need([len(members), sha256(raw).hexdigest()] == DIRECT["members"][arch]
             and len(members) == len(set(members)) and not set(members) & set(parts),
             f"wrong actual archive membership: {arch}")
        for name in members:
            need(role_name(name) and Path(name).name == name and name.endswith(".o"),
                 "unexpected thin member location")
            file = canonical(obj / name)
            parts[name] = {"archive": arch, "object_sha256": h(file),
                           "dependency_sha256": h(canonical(file.with_suffix(".d")))}
    need(set(parts) == {f.name for f in obj.glob("*.o")}, "unlinked generated object")
    graph = {}
    actual_support = set()
    for name in parts:
        graph[name] = []
        for p in map(Path, depfiles(obj / Path(name).with_suffix(".d"), name)):
            if p.is_absolute():
                p = canonical(p)
                need(p in support, f"unexpected generated compiler support: {p}")
                actual_support.add(p)
                role = "kit/" + p.relative_to(inc).as_posix()
            else:
                canonical(obj / role_name(p.as_posix()))
                role = "obj/" + p.as_posix()
            graph[name].append(role)
    need(actual_support == support and j(graph) == DIRECT["compiler_graph_sha256"],
         "actual split C++ prerequisite graph differs")
    commands = {}
    for argv in cpp_commands(log):
        need(len(argv) > 4 and argv[-4:-2] == ["-c", "-o"]
             and argv[-2] in parts and argv[-2] not in commands, "unexpected generated C++ phase")
        commands[argv[-2]] = [a.replace(str(inc), "{INC}") for a in argv]
    need(set(commands) == set(parts) and j(commands) == DIRECT["compiler_command_graph_sha256"],
         "unbound split compiler command graph")
    return parts, graph, commands


def build_host(scope, src, build, work):
    host = work / "host"
    runtime = host / RT
    runtime.mkdir(parents=True)
    shutil.copyfile(build / "config.mk", host / "config.mk")
    shutil.copyfile(build / RT / "Makefile", runtime / "Makefile")
    installdir = work / "runtime"
    stdflags = " ".join((*CPP, "-MMD"))
    raw = scope.exec("host-packages", (
        MAKE, "-C", runtime, "-j1", "dxa-transport-client-install", "dxa-le128-tool",
        "dxa-payload-image-tool", "DXA_TRANSPORT_INSTALLDIR=" + str(installdir),
        "CXX=" + CXX, "AR=" + AR, "DXA_TRANSPORT_CXXFLAGS=" + stdflags,
        "DXA_BATCH_CXXFLAGS=" + stdflags, "DXA_LE128_CXXFLAGS=" + stdflags), work, maximum=180)
    observed = cpp_commands(raw)
    want = []
    details = {}
    includes = src / RT / "include/experimental"
    archives = []
    for index, pkg in enumerate(PACKS):
        name = pkg.replace("-", "_")
        entry = name + ".o"
        original = src / RT / "common" / (name + ".cpp")
        obj = runtime / ("." + pkg) / entry
        header = installdir / "include" / (name + ".h")
        libname = "libvortex-" + pkg + ".a"
        lib = installdir / "lib" / libname
        archives.append(lib)
        want.append([CXX, *CPP, "-MMD", "-I" + str(includes),
                     "-c", str(original), "-o", str(obj)])
        want_deps = [str(original), *(str(includes / (p.replace("-", "_") + ".h"))
                                      for p in PACKS[index:])]
        dp = canonical(obj.with_suffix(".d"))
        need(depfiles(dp, obj) == want_deps, f"wrong {pkg} compile/include scope")
        need(scope.exec(pkg + "-members", (AR, "t", lib), work) == (entry + "\n").encode()
             and scope.exec(pkg + "-object", (AR, "p", lib, entry), work) == obj.read_bytes()
             and h(lib) == h(runtime / libname) and h(header) == h(includes / header.name),
             f"wrong configured installed {pkg} object or header")
        details[pkg] = {"archive_sha256": h(lib), "object_sha256": h(obj),
                        "header_sha256": h(header), "deps_sha256": h(dp)}
    fixtures = {}
    for label, stem, has_codec in (("dxa-le128", "dxa_le128_tool", True),
                                   ("dxa-payload-image", "dxa_payload_image", False)):
        tool = runtime / label
        fixtures[label] = canonical(tool)
        roots = src / RT / "tools" / ("dxa_le128" if has_codec else stem)
        objects = []
        for n in (stem + "_main", stem):
            c = roots / (n + ".cpp")
            obj = runtime / ("." + ("dxa-le128-tool" if has_codec else label)) / (n + ".o")
            objects.append(str(obj))
            dp = canonical(obj.with_suffix(".d"))
            args = ["-I" + str(includes)] if has_codec else []
            want.append([CXX, *CPP, *args, "-MMD", "-MP", "-MF", str(dp),
                         "-c", str(c), "-o", str(obj)])
            deps = [str(c), str(roots / (stem + ".h"))]
            if has_codec and n == stem:
                deps.append(str(includes / "dxa_le128.h"))
            need(depfiles(dp, obj) == deps, f"wrong authoring tool dependency roles: {n}")
        want.append([CXX, *objects, *([str(runtime / "libvortex-dxa-le128.a")] if has_codec else []),
                     "-o", str(tool) + ".tmp"])
    need(sorted(observed) == sorted(want), "actual host objects/commands do not match configured recipe")
    return installdir, archives, fixtures, details


def build_consumer(scope, src, work, derived, obj, inc, install, archives):
    base = src / SIM
    proj = derived / SIM
    names = [*PARTS]
    flags = (*CPP, "-DVX_DXA_WIDE_LMEM_WINDOW", "-I" + str(obj),
             "-I" + str(install / "include"), "-I" + str(base),
             "-isystem", inc, "-isystem", inc / "vltstd", "-MMD")
    objects, evidence = [], {}
    for n in names:
        is_projection = n in names[:2]
        cpp = (proj if is_projection else base) / (n + ".cpp")
        o = work / (n + ".o")
        objects.append(o)
        dep = o.with_suffix(".d")
        scope.exec("compile-" + n, (CXX, *flags, "-MF", dep, "-MT", o, "-c", cpp, "-o", o), work)
        expected = {str(cpp)}
        if is_projection:
            expected.update((str(proj / "dxa_guarded_sim_runner.h"), str(base / "dxa_hbm_phy_media.h")))
            expected.update(str(install / "include" / (p.replace("-", "_") + ".h")) for p in PACKS)
            if n == names[0]:
                expected.update((str(base / "dxa_guarded_completion_store.h"), str(obj / (MODEL + ".h"))))
        else:
            expected.add(str(base / (n + ".h")))
        actual = depfiles(canonical(dep), o)
        need(set(actual) == expected and actual[0] == str(cpp), f"wrong mounted C++ dependency roles: {n}")
        evidence[n] = {"object_sha256": h(canonical(o)), "deps_sha256": h(dep),
                       "actual_inputs": {p: h(canonical(p)) for p in actual}}
    elf = work / "dxa-guarded-tmem-sim"
    linkmap = work / "simulator.link-map"
    link_inputs = (*objects, *archives, obj / (MODEL + "__ALL.a"), obj / "libverilated.a")
    digests = {p: h(canonical(p)) for p in link_inputs}
    scope.exec("link-simulator", (CXX, *link_inputs, "-pthread", "-lpthread", "-latomic",
                                  "-Wl,-Map," + str(linkmap), "-o", elf), work)
    need({p: h(p) for p in link_inputs} == digests, "linked artifact changed during actual link")
    lines = canonical(linkmap).read_text(encoding="utf-8").splitlines()
    need(all(lines.count("LOAD " + str(p)) == 1 for p in link_inputs),
         "link map did not load the exact fresh objects and archives")
    with elf.open("rb") as fd:
        need(fd.read(4) == b"\x7fELF" and os.access(elf, os.X_OK), "no fresh simulator ELF")
    dynamic = scope.exec("simulator-dynamic", (READELF, "-dW", elf), work)
    shared = re.findall(rb"Shared library: \[([A-Za-z0-9.+_-]+)\]", dynamic)
    need(len(shared) == len(RUNTIME_SHARED) and {x.decode() for x in shared} == set(RUNTIME_SHARED)
         and b"RPATH" not in dynamic and b"RUNPATH" not in dynamic, "unexpected simulator runtime libs")
    return elf, evidence, {str(p): v for p, v in digests.items()}


def archive(scope, root):
    payload = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())
    need(payload and not any(p.is_symlink() for p in root.rglob("*")), "invalid scoped payload")
    all_hashes = {n: h(canonical(root / role_name(n))) for n in payload}
    names = scope.path / "proof.members"
    with names.open("x", encoding="ascii") as fd:
        fd.write("\n".join(payload) + "\n")
    path = scope.path / "proof.tar.zst"
    scope.exec("archive", (TAR, "-I", ZSTD + " -q -3 -T1", "-cf", path,
                          "--no-recursion", "--verbatim-files-from", "-T", names), root, maximum=90)
    end = time.monotonic() + 90
    with subprocess.Popen((ZSTD, "-q", "-dc", path), env=scope.environment,
                          stdout=subprocess.PIPE, start_new_session=True) as decoder:
        try:
            with tarfile.open(fileobj=decoder.stdout, mode="r|") as stream:
                for member, n in zip(stream, payload, strict=True):
                    need(member.isfile() and member.name == n, "unbound archive member or order")
                    with stream.extractfile(member) as data:
                        need(file_digest(data, "sha256").hexdigest() == all_hashes[n],
                             f"archive byte mismatch: {n}")
                    scope.sample(end)
            need(decoder.wait(timeout=5) == 0, "archive decompression failed")
        finally:
            if decoder.returncode is None:
                decoder.kill()
                decoder.wait()
    ledger = scope.path / "proof.archive-sha256.json"
    doc(ledger, all_hashes)
    return {"archive_sha256": h(path), "members": len(payload), "member_ledger_sha256": h(ledger)}


def run(args):
    need(DIRECT is not None, "P185 is not sealed against an independently measured native run")
    src, build, out = (canonical(x, directory=True) for x in
                       (args.source_root, args.build_root, args.out_dir))
    ver = canonical(args.verilator)
    need(not build.is_relative_to(src) and out.is_relative_to(build) and out != build
         and not any(out.iterdir()), "requires a fresh out-of-tree configured evidence directory")
    cfg = configured(src, build)
    source, order = source_closure(src)
    need(source[P141] == SESSION_HELPER_SHA, "scoped subprocess helper drift")
    kit, toolpins, aliases, support = tools(src, ver)
    inc = kit / "include"
    shared = runpy.run_path(str(src / P141))
    work = out / "proof"
    tmp = out / "tmp"
    for path in (work, tmp):
        path.mkdir()
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "HOME": str(tmp), "TMPDIR": str(tmp),
           "VERILATOR_ROOT": str(kit), "CCACHE_DISABLE": "1", "PYTHONDONTWRITEBYTECODE": "1",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}

    class Scope(shared["ScopedRun"]):
        def sample(self, deadline):
            self.min_free = min(self.min_free, shutil.disk_usage(self.path).free)
            size = 0
            for p in self.path.rglob("*"):
                try:
                    if p.is_file():
                        size += p.stat().st_size
                except FileNotFoundError:
                    continue
            self.peak = max(size, self.peak)
            need(self.min_free >= ABORT and size <= CAP and time.monotonic() < deadline,
                 f"P185 resource guard: {self.min_free=} {size=}")

    scope = Scope(out, env)
    need(scope.start >= START, "need 10 GiB free plus 128 MiB abort reserve and 640 MiB artifact budget")
    (head, tree), git_roles = checkout(scope, src, source, "before")
    source_files = {src / n: v for n, v in source.items()}
    need(re.match(rb"Verilator 5\.050(?:\s|$)", scope.exec("verilator-version", (ver, "--version"), work))
         and scope.exec("gcc-version", (CXX, "-dumpfullversion"), work) == b"14.2.0\n",
         "not the pinned actual translator or C++ compiler")
    doc(work / "source-roles.json", {n: {"sha256": v, "git_blob": git_roles[n]} for n, v in source.items()})
    doc(work / "configured-and-tool-roles.json", {
        "configured": {str(p): v for p, v in cfg.items()},
        "tool_or_runtime": {str(p): v for p, v in toolpins.items()}, "tool_aliases": aliases})
    doc(work / "source-identity.json", {"head": head, "tree": tree})
    derived = work / "projected"
    scope.exec("projection", (PYTHON, "-I", "-S", "-B", src / PROJECTION,
                              "--source-root", src, "--out", derived), work)
    expect_projection = DIRECT["projected_sha256"]
    need(set(expect_projection) == PROJECTED_ROLES, "unbound sealed projected source closure")
    roles = {n: {"original_sha256": source[n], "projected_sha256": v}
             for n, v in expect_projection.items()}
    receipt = canonical(derived / "roles.json")
    need(json.loads(receipt.read_bytes()) == roles and
         {p.relative_to(derived).as_posix() for p in derived.rglob("*") if p.is_file()} ==
         {*roles, "roles.json"}, "missing exact reversible projection receipt")
    projected = {derived / n: v for n, v in expect_projection.items()}
    checked(projected)
    projected[receipt] = h(receipt)

    install, packages, cli, packages_receipt = build_host(scope, src, build, work)
    obj = work / "obj"
    rtl = src / "hw/rtl"
    actual_paths = [derived / n if n in roles else src / n for n in order]
    open_files = {p: projected[p] if p in projected else source[p.relative_to(src).as_posix()]
                  for p in actual_paths}
    open_files.update({src / n: source[n] for n in REPO_IMPLICIT})
    open_files.update({build / "hw" / n: v for n, v in CFG_HEADERS.items()})
    stock_support = (ver.with_name("verilator_bin"), inc / "verilated_std.sv",
                     inc / "verilated_std_waiver.vlt")
    open_files.update({p: toolpins[p] for p in stock_support})
    includes = (build / "hw", rtl, rtl / "mem", rtl / "libs", rtl / "cp", rtl / "tcu/v2", rtl / "tmem")
    argv = (ver, "--cc", "--assert", "-Wall", "-Wno-fatal", "--output-split", "20000", "--Mdir", obj,
            "--language", "1800-2012", "-DASSERTIONS", "-DSIMULATION", "-DNDEBUG",
            "-DVX_CFG_XLEN=64", "-DVX_CFG_XLEN_64", *("-I" + str(p) for p in includes),
            src / VLT, "--top-module", TOP, "-GWIDE_LMEM_WINDOW=1'b1", *actual_paths)
    raw = scope.exec("translate", argv, work, maximum=180)
    diagnostic_sha = warnings(raw, src)
    dat = canonical(obj / (MODEL + "__verFiles.dat"))
    opened = recorded_frontend(dat, argv, open_files)
    dat_sha = h(dat)
    abi_sha = h(canonical(obj / (MODEL + ".h")))
    need(abi_sha == DIRECT["header_sha256"], "mounted ABI changed from independent direct")
    doc(work / "frontend-roles.json", {"ordered": order, "opened": opened, "dat_sha256": dat_sha,
                                      "diagnostic_sha256": diagnostic_sha, "header_sha256": abi_sha})
    raw = scope.exec("compile-rtl", (MAKE, "-C", obj, "-j2", "--output-sync=target",
                     "-f", MODEL + ".mk", "-f", src / (SIM + "split_no_pch.mk"),
                     "VM_DEFAULT_RULES=0", "VM_PARALLEL_BUILDS=1", "OBJCACHE=",
                     "CXX=" + CXX, "LINK=" + CXX, "AR=" + AR + " --thin",
                     "OPT_FAST=-O0", "OPT_SLOW=-O0", MODEL + "__ALL.a", "libverilated.a"), work, maximum=900)
    objects, graph, commands = obj_graph(scope, obj, inc, support, raw)
    doc(work / "compiler-roles.json", {"objects": objects, "prerequisites": graph, "commands": commands})
    elf, consumers, link = build_consumer(scope, src, work, derived, obj, inc, install, packages)
    elf_sha = h(elf)
    cli_sha = {n: h(p) for n, p in cli.items()}
    cases = work / "cli"
    result = scope.exec("run-mounted-cli", (PYTHON, "-I", "-S", "-B", src / FIXTURE,
                        "--author", cli["dxa-le128"], "--builder", cli["dxa-payload-image"],
                        "--simulator", elf, "--out", cases), work, maximum=300)
    match = re.fullmatch(rb"PASS p185_dxa_lmem64_tmem_i8 checks=(\d+) runs=(\d+)\n", result)
    need(match is not None and [int(x) for x in match.groups()] == DIRECT["cli_counts"],
         "unexpected fresh actual CLI result")
    cli_files = {role_name(p.name): h(canonical(p)) for p in cases.iterdir()}
    need(cli_files == DIRECT["cli_files"], "fresh CLI input or raw stdout/stderr differs from actual direct")
    need(h(elf) == elf_sha and {n: h(p) for n, p in cli.items()} == cli_sha, "executed ELF identity changed")
    need(h(dat) == dat_sha and h(obj / (MODEL + ".h")) == abi_sha, "actual model translation bytes changed")
    checked(source_files | cfg | toolpins | projected | open_files | {Path(p): v for p, v in link.items()})
    doc(work / "mounted-roles.json", {"packages": packages_receipt, "consumer_objects": consumers,
                                      "linked_inputs": link, "executed_binary_sha256": {"simulator": elf_sha, **cli_sha},
                                      "raw_cli_case_sha256": cli_files})
    custody = archive(scope, work)
    check_aliases(aliases)
    need(checkout(scope, src, source, "after") == ([head, tree], git_roles),
         "configured checkout identity changed")
    checked(source_files | cfg | toolpins | projected | open_files)
    # The extracted portable archive includes the native split objects, thin
    # archives and all prerequisites. Keep the linked ELF/cases separately too.
    shutil.rmtree(obj)
    scope.sample(time.monotonic() + 60)
    count, runs = DIRECT["cli_counts"]
    doc(out / "summary.json", {
        "outcome": "pass", "scope": "optional, modeled stock CTA0 LMEM64 to TMEM to signed INT8 K8; no physical or default qualification",
        "checkout_head": head, "checkout_tree": tree, "source_roles": len(source),
        "ordered_hdl": len(order), "actual_opens": len(opened), "strict_stock_diagnostics": diagnostic_sha,
        "frontend_dat_sha256": dat_sha, "model_header_sha256": abi_sha,
        "compiled_model_objects": len(objects), "compiler_graph_sha256": j(graph),
        "simulator_elf_sha256": elf_sha, "mounted_checks": count, "runs": runs,
        "case_files": len(cli_files), "mounted_stdout_sha256": sha256(result).hexdigest(),
        "independently_measured_direct": DIRECT["provenance"],
        "separate_isolated_units_credited": 0, "custody": custody, "steps": scope.steps,
        "storage": {"initial_available_bytes": scope.start, "minimum_sampled_available_bytes": scope.min_free,
                    "maximum_sampled_artifact_bytes": scope.peak,
                    "artifact_cap_bytes": CAP, "abort_floor_bytes": ABORT}})
    print(f"P185 configured evidence: {out / 'summary.json'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("source-root", "build-root", "out-dir", "verilator"):
        parser.add_argument("--" + name, required=True)
    try:
        run(parser.parse_args())
    except (OSError, RuntimeError, ValueError, KeyError, IndexError,
            subprocess.SubprocessError, tarfile.TarError) as error:
        sys.exit(f"P185 guarded LMEM64/TMEM INT8 gate: {error}")


if __name__ == "__main__":
    main()
