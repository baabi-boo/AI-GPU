#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Qualify bounded AF4S owned scratch reclaim and actual stock successor work."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import shlex
import shutil
import signal
import subprocess
import sys
import time


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DV = Path("hw/dv/hbm_de")
RTL = Path("hw/rtl")
DXA = RTL / "dxa/v2"
P87_TARGET = "dxa_v2_af4s_stock_pair_b_load"
TARGET = "dxa_v2_af4s_stock_pair_b_reclaim"
TOP = "tb_" + TARGET + "_top"
TOP_NAME = TOP + ".sv"
CPP_NAME = "tb_" + TARGET + ".cpp"
PRODUCTION_NAME = "VX_" + TARGET + ".sv"
PRODUCTION_MANIFEST = "af4s-stock-pair-b-reclaim.json"
FIXTURE_ROLE = "generated-cpp"
PROD_ROLE = "generated-prod"
BOARD_ROLE = "generated-board"
RUNNER = DV / ("run_" + TARGET + ".py")
SERVICE = DXA / ("VX_" + P87_TARGET + ".sv")  # Frozen projection input, never elaborated directly.
BENCH = DV / ("tb_" + P87_TARGET + "_top.sv")  # Frozen projection input, never elaborated directly.
WITNESS = DXA / "VX_dxa_v2_af4s_mx_write_fault_witness.sv"
WRITER = DXA / "VX_dxa_v2_af4s_reclaim_writer.sv"
PRODUCT_GENERATOR = Path("hw/scripts/derive_af4s_stock_pair_b_reclaim.py")
BOARD_GENERATOR = DV / "derive_p89_af4s_stock_pair_b_reclaim_sv.py"
DERIVER = Path("hw/scripts/derive_guarded_role_core.py")
CORE_SOURCE = RTL / "core/VX_core.sv"
BASE_DV_GENERATOR = DV / "derive_p66_role_pair_tile_dv.py"
INTERMEDIATE_DV_GENERATOR = DV / "derive_p86_gzip128_stock_pair_im2col_dv.py"
P87_DV_GENERATOR = DV / "derive_p87_af4s_stock_pair_b_load_dv.py"
P88_DV_GENERATOR = DV / "derive_p88_af4s_mx_transport_dv.py"
DV_GENERATOR = DV / "derive_p89_af4s_stock_pair_b_reclaim_cpp.py"
GENERATOR_TEST = DV / "check_guarded_role_core_generator.py"
DERIVED_NAME = "VX_core_guarded_role.sv"
DERIVED_SHA = "9559ab33fc39c0bebd18784a05cc86b4ae32be1207afdc351428315253aafb3a"
DERIVED_MANIFEST_SHA = "210d006629a86a58ae1b755943be62f2e1f10209bfda1faa80273c9b686aecfe"
P64_INPUT_FILES = (DV / "tb_dxa_v2_rv64_guarded_role_pair_service_top.sv",
                   DV / "tb_dxa_v2_rv64_guarded_role_pair_service.cpp")
BASE_FIXTURE_SHA256 = {
    'tb_dxa_v2_rv64_guarded_role_pair_tile.cpp': 'a118fe2989a4ea64c7cf3c8969c0b615d162fc44a70f5bf0e6243052845a720d',
    'tb_dxa_v2_rv64_guarded_role_pair_tile_top.sv': '2ac88bbd805b01aaa70ad4016809df214b52ba6ffdd1c75b7c73af8366de08df',
}
BASE_PROJECTION_STDOUT_SHA256 = '16a7881feb1c0e4dd3d25f470a0d21735582a48cddad7f843ad124f1be02a535'
INTERMEDIATE_FIXTURE_SHA256 = {
    'tb_dxa_v2_gzip128_stock_pair_im2col_service.cpp': 'b3f389441b00f6e7e12d26dcec7ae6f160fc9f3f08376621f0791d18c7a1c0d5',
}
INTERMEDIATE_PROJECTION_STDOUT_SHA256 = '64f7fca01a870fd4f144110adbc82600b1bb0ccbb1f2dcf7c279c8d91a415421'
P87_FIXTURE_SHA256 = {"tb_" + P87_TARGET + ".cpp": "7d8a48f546b572c08fd19e7cbef6fc385edb0121f39964aa6718933197eebe4a"}
P87_PROJECTION_STDOUT_SHA256 = "8fe0444a1b79b7fafb0eace74549c3a83ad3bebb1217b442df2a8488a1e671e0"
P88_CPP_NAME = "tb_" + P87_TARGET + "_mx_transport.cpp"
P88_FIXTURE_SHA256 = {P88_CPP_NAME: "fdc86b34971f905c1bf1cc89e953b3dfcb9c19055006d7e17248ba19847a69cc"}
P88_PROJECTION_STDOUT_SHA256 = "f1aef8cd4701dca282370f8ba63093a9cdf4d43df21128d41a3cd0c838ecec2c"
FIXTURE_SHA256 = {CPP_NAME: 'e27c1f38ac197ed8b813276bf24072adbae9eb6aca377be4c9fa4d68691ea43c'}
PROJECTION_STDOUT_SHA256 = 'c89e1f3a8858d1a7ed8dda4a05668b1a161418bb334390bef7af3b07c6783a50'
PROD_FIXTURE_SHA256 = {
    PRODUCTION_NAME: '0c7e72a4fd1e9e6449e5c3e5b23ded5ae30d86e0ac073a3d69310c40f6d61717',
    PRODUCTION_MANIFEST: 'ba6bd6808490c8280fda31b2969a040adfbe650a6cee9c3547a8cd6c787589e0',
}
BOARD_FIXTURE_SHA256 = {TOP_NAME: 'a67913831c45c30b657727f8d220263fce25a7a274ac90e27f8f55517c48b7c8'}
BOARD_PROJECTION_STDOUT_SHA256 = '5731e2f5cdc8ac3d53b1a8675bfa959b8e20f5e733513cf8347fdd534725c731'

# A Path is a checkout input; a role string is a generated HDL artifact.
CORE_PART = "production-veneer/" + DERIVED_NAME
PROD_PART = PROD_ROLE + "/" + PRODUCTION_NAME
BOARD_PART = BOARD_ROLE + "/" + TOP_NAME
GENERATED_PART_SHA256 = {
    CORE_PART: DERIVED_SHA, PROD_PART: PROD_FIXTURE_SHA256[PRODUCTION_NAME],
    BOARD_PART: BOARD_FIXTURE_SHA256[TOP_NAME],
}
PARTS = (
    RTL / "VX_gpu_pkg.sv", RTL / "dxa/VX_dxa_pkg.sv", RTL / "VX_trace_pkg.sv",
    *(DXA / ("VX_dxa_v2_" + n + ".sv") for n in ("tensor_map", "de_feed", "engine", "lmem_store", "top", "hbm_read",
        "hbm", "cta_lmem_bridge", "completion_receiver", "cta_completion_dispatch", "guarded_cta_service",
        "guarded_descriptor_fetch", "guarded_descriptor_publish", "guarded_descriptor_service", "rv64_cta_mailbox")),
    *(RTL / "de" / ("VX_de_" + n + ".sv") for n in ("lz_parser", "deflate_parser", "top")),
    *(RTL / "hbm3e" / ("VX_hbm3e_" + n + ".sv") for n in ("scheduler", "secded", "controller", "beat_guard", "guarded_top")),
    *(RTL / "de" / ("VX_de_" + n + ".sv") for n in ("fp4_sparse", "fp4_plane_store", "fp4_native_stage", "fp4_b_publish")),
    DXA / "VX_dxa_v2_guarded_cta_role_projector.sv",
    DXA / "VX_dxa_v2_rv64_guarded_role_pair_service.sv",
    DXA / "VX_dxa_v2_rv64_mailbox_aperture.sv",
    DXA / "VX_dxa_v2_guarded_role_island.sv",
    DXA / "VX_dxa_v2_rv64_guarded_role_pair_tile.sv",
    CORE_PART, PROD_PART, BOARD_PART, WITNESS, WRITER,
)
INCLUDES = (RTL, *(RTL / n for n in ("libs", "interfaces", "mem", "vm", "cache", "fpu", "core", "dxa", "dxa/v2")))
CONFIG_FLAGS = ("-DVX_CFG_XLEN=64", "-DVX_CFG_XLEN_64", "-DVX_CFG_EXT_F_DISABLE", "-DVX_CFG_EXT_D_DISABLE", "-DVX_CFG_EXT_DXA_ENABLE")
ASSERTION_ARGS = ("--assert", "-DASSERTIONS")
VERSION = "Verilator 5.050 2026-07-01 rev v5.050"
FLOOR = 10 << 30
START = FLOOR + (256 << 20)
ABORT = FLOOR + (128 << 20)
CAP = 128 << 20
POLL_SECONDS = 0.2
STEP_SECONDS = 200
SIM_SECONDS = 60
MAX_CYCLES = 30000
FROZEN_PINS = {
    'VX_config.toml': 'a1c49de52a0373b5f74706528d46bea1181c54f7769dd03994e033c7ddd710bf',
    'VX_types.toml': 'f8eb0b3343f66ebe0a3c9030c8c9150c13638e7c23744b00b2fcf8ce005d5f23',
    'ci/gen_config.py': 'b710a1b80c89d327adf079e61aec9f5d4f950d89342b633b6b00871e50abe165',
    'hw/dv/hbm_de/check_guarded_role_core_generator.py': '6983d44f84a9031b9a1a0ee0d7468f97b0feea0f770116a78d0174436a5c5524',
    'hw/dv/hbm_de/derive_p66_role_pair_tile_dv.py': 'ec6c5ef01011e3fa65a69c3f10532ac062b4b84b6293183497a45d04cc7c768c',
    'hw/dv/hbm_de/derive_p86_gzip128_stock_pair_im2col_dv.py': 'd8c7a210c5bd903c33500e579d72e47613667fbbc5f1b0ab01a918297228ceb2',
    'hw/dv/hbm_de/derive_p87_af4s_stock_pair_b_load_dv.py': '4bbd439190034cdb9e1a27fa7fad990225c7b070efbbb1062eda49edf36b2f7b',
    'hw/dv/hbm_de/derive_p88_af4s_mx_transport_dv.py': 'db543140f6e6e9bb223f0936bfb787ff435dcd6eef3ff97332ae42ee2d61a431',
    'hw/dv/hbm_de/tb_dxa_v2_af4s_stock_pair_b_load_top.sv': '945a8bc8b0e82b9685c0bdd6677a3940dcff4481ea3fb6f50a7a469c58026179',
    'hw/dv/hbm_de/tb_dxa_v2_rv64_guarded_role_pair_service.cpp': '0d2477b9d79bdf12603ef9f961918a9252b03c632b2579f217f190b49b500de3',
    'hw/dv/hbm_de/tb_dxa_v2_rv64_guarded_role_pair_service_top.sv': '95163db7ee33bf0a1bef4e6348acdfbeb8d00e0c3dbd8799159dad83e530da88',
    'hw/rtl/VX_define.vh': '15b07896d0efee1253a969efa4444cd9d2159b107cc4149258ce37a08c39e0bd',
    'hw/rtl/VX_gpu_pkg.sv': 'b6e26da12236279ca4c3a3b158df149045ad3b4cb93ea5facb21f1a4e019d202',
    'hw/rtl/VX_kmu.sv': 'f2230e6189e75568207adf4dd12e1328f2cd65b7bb6ee38871cdcf764df5ad6b',
    'hw/rtl/VX_platform.vh': '0161f0a9d641fa2c562de7c429ddf4c2bcb518a437b04e5b1ad411bf1067407e',
    'hw/rtl/VX_scope.vh': '14994f4f9bb6591bf03f2e52ded64351e9859c558919a14e83fe2c72d8fd9008',
    'hw/rtl/VX_trace_pkg.sv': '6db81aed749c9c65ddbc0fd3a50affa99dfabb53d6f23c955c88b34a2b64bab0',
    'hw/rtl/cache/VX_amo_alu.sv': '2da3e7b5ad77655f15c9a69f92888016e77cf0812a26c07285975e8d47e3097a',
    'hw/rtl/cache/VX_amo_unit.sv': '8f83bd1e76b2e5197a14eb745133368690e10fe87d005a401e5298a15baae3a4',
    'hw/rtl/cache/VX_cache_define.vh': '4caa71582e5b176c1c814d7392916e3cc9e0f4cc2dadaf553802853614436bc5',
    'hw/rtl/core/VX_alu_block.sv': '4b9fc75be1b76bb5ec9918cfd9de4f03f82761179f921f8e13c75f9e4ffed037',
    'hw/rtl/core/VX_alu_int.sv': '64b247626d043be20075348f60329fbfda2f83e744f1b596dac748aed9b2e276',
    'hw/rtl/core/VX_alu_muldiv.sv': '4328631d27a683001d21bee270692ebca98e59f637bfef3d08a8536815a0b6de',
    'hw/rtl/core/VX_alu_unit.sv': 'a5edc04b0d1a8bcc253dffe68df635b6f112221224b448b014df45ca958b76e6',
    'hw/rtl/core/VX_backend_slice.sv': 'c16a8909a58d6e05c32078997e6ed8ddb5df37bef98b2f15b3ff59255fd96fd0',
    'hw/rtl/core/VX_bar_unit.sv': '1bdf82a33ed9703c03cf0da331f998f4f8b3bbc1ff8372b013f2d5f5fdb3ae96',
    'hw/rtl/core/VX_commit.sv': '04627fdb16f266033a71b1f21a13508c6437b01ff6686a569d7dfaea024b9b12',
    'hw/rtl/core/VX_commit_slice.sv': '056fe729416226aa207c9cb67d33e50dec3bed50d1d8479def4cc55af06f52b6',
    'hw/rtl/core/VX_compute_slice.sv': '9e3dd62964b8af3eab4ee37759ef06244ed1b26ffbf426d5a244d583d82a11d6',
    'hw/rtl/core/VX_core.sv': '7fb6d4b1752a8b20875691e146fd6351609b35f119b16f5c724d1ed5ceda103f',
    'hw/rtl/core/VX_csr_cta.sv': '4b898d47c62497055e461d8debb63dd6a4b3fc18b8eda2d58c2858f68130242a',
    'hw/rtl/core/VX_csr_data.sv': '69c6642dc667af8d292a84d5e8bd21f03a7166cc7588ee95bfb004ac27e09a63',
    'hw/rtl/core/VX_csr_mpm.sv': 'ec1f19380d0d1f08de92f33475b7436bdbd89ffcc13d3a5d5f5717006c1e3987',
    'hw/rtl/core/VX_csr_unit.sv': 'c109c43acab5283dd5ec499694451b7a837412c50f854ee7ac255eb328f42390',
    'hw/rtl/core/VX_cta_dispatch.sv': '96f8cc32ec0bb6433dc70f23f6e87a94e8e5a7ed21ebaa07e0ae57ef07337903',
    'hw/rtl/core/VX_dcr_data.sv': '847cc21ba0d1f32336cdbedd8623f1a8da70435981e6b245b0c1cbc5f1a87794',
    'hw/rtl/core/VX_dcr_flush.sv': 'aefde95834a69cf88cf4ce6eabc5dab848bb9bf58b70bf35e029a0b20e53a2ee',
    'hw/rtl/core/VX_decode.sv': 'aef819f400283223b0f623bf3fad0a0b8b84f214cc2e3aae5c50dfc3b5b741ff',
    'hw/rtl/core/VX_dispatcher.sv': 'afff5965c092b16941d166f2f6a4235885b0fecbe26d9f8815cb98918b93b783',
    'hw/rtl/core/VX_execute.sv': '20c57998f2e5118802c67d694daa2a1e559f332d4757b9f4ec97d5558804863e',
    'hw/rtl/core/VX_execute_slice.sv': '3d30d4a0c6a519fd6cdbd4da54aaa87d403d2c63db8ce47aafe14afd43ba1f6b',
    'hw/rtl/core/VX_fetch.sv': 'd9e08efbce8968a71646731d4221d16dbba9c3d44556e77fd3cb6a3f36adff37',
    'hw/rtl/core/VX_frontend_slice.sv': 'a3cf5c201307c09ce1d578e4afc870e6f191ff72eba3fb3ad543f67bc1490d9a',
    'hw/rtl/core/VX_frontend_xbar.sv': '2d8065591e133c0c7af7602154d0781da2e52a93348d9964627da1b33b43ca16',
    'hw/rtl/core/VX_ibuffer.sv': 'db31d82857f634bca317683de7c4b7b759884148bea3e443d2e7907aa9577e2d',
    'hw/rtl/core/VX_ipdom_stack.sv': '68db2e43bda2b36d344952fcf8beb1b309ead742a92c0cf535b2c82128f5659e',
    'hw/rtl/core/VX_issue.sv': 'f6b8f93bfe9f70ced4532331ced07eb2fcfd7fafcc792db3e96281bb4b25f92e',
    'hw/rtl/core/VX_issue_slice.sv': 'e6cb858e1d6ad01d8aad531d850149629f9c5064058b3c9a7816b7451042a9d6',
    'hw/rtl/core/VX_lane_dispatch.sv': 'a2739469a75a8eeec704e2cb713dbc6063faa1f03d2b35997994f8bf8ae6bd22',
    'hw/rtl/core/VX_lane_gather.sv': '5f0bf7cc350f7092cdeeb7d989f2fef71807e003e1392099137321dbab797246',
    'hw/rtl/core/VX_lsu_agu.sv': '3f4689550b3777b2d0a70e33b7e31a2730b5ad96e4f2ba685568cf05c2e868e4',
    'hw/rtl/core/VX_lsu_block.sv': '3a0354782956209133afa4783b5996d5f55671b97d13758b6bcb009cf7c97970',
    'hw/rtl/core/VX_lsu_mem_path.sv': 'be73365596801c4d16a31f7041f53755c4ce787e1d238c32013c77eb40c3e50e',
    'hw/rtl/core/VX_lsu_scheduler.sv': '42e8e2d2ed753192eb990ab7811d1d4b3069603b1e7c1ab403e9411af0c4fd30',
    'hw/rtl/core/VX_lsu_unit.sv': '0a358e61dd3ec9a847279182c0c4d2223722b866bbc25d290db2bb549079df3a',
    'hw/rtl/core/VX_mem_unit.sv': '2de7f77ebd35c60c70772b40e538a4403066b4e97f7f0c85c4be55745654fb90',
    'hw/rtl/core/VX_opc_unit.sv': 'ed1cecdfa6ded1ce5f2de69750040850ff6c165d21634363a4c49893556a6b91',
    'hw/rtl/core/VX_operands.sv': '66def7a1941247ec210744cec85eb29b1f780825fe7ec1b9e1e4ad04e91dfc35',
    'hw/rtl/core/VX_pe_switch.sv': '8904f358a68190463ad6e7613397354ca8379077b0cda44bfa764a8546a53828',
    'hw/rtl/core/VX_scheduler.sv': '2159b76059f0f6c124540df8fc712255b55e79eb7e29ea64462aee04660c5875',
    'hw/rtl/core/VX_scoreboard.sv': 'b73052daefad197be5bb4c984be2899ec4d576f0f877eaba008e11a49a19bc1f',
    'hw/rtl/core/VX_sfu_block.sv': '5100b8a7055d37656eed636135a63d9ee63ad8af119c9c2c248a212e7b576307',
    'hw/rtl/core/VX_sfu_shared.sv': '19aad483360f53ba159622d563938236fbad86c113d6dcb60e348a598d7f26ea',
    'hw/rtl/core/VX_sfu_unit.sv': '225aa7886e912016dc3f9b05686bc0119e718339733bbfcdc33746fce098cb86',
    'hw/rtl/core/VX_split_join.sv': '28bdf9ec2560108bde923ccb5fd30f7c1dc46ddf49035ea2ca0bf06d5966fa2c',
    'hw/rtl/core/VX_uop_packld.sv': '79c942a330816e1f5bd1d2d780ddec319726a48effd4a7bf579a43710411dde8',
    'hw/rtl/core/VX_uop_sequencer.sv': 'b685e8701dc1b84b49fbda2bfef11d743527d341cf3b01a4ef9fa958f638d187',
    'hw/rtl/core/VX_warp_sched.sv': '4f66be6583f656460e4d7a47a31cb5ec6d18dac0a09b519356d998baecd5fcf2',
    'hw/rtl/core/VX_warp_shared_unit.sv': 'f3f4ed256fb4eff50f423c4df8f4e15e8312dd93d6bb5bf2ee182bba6d44d5dd',
    'hw/rtl/core/VX_wctl_unit.sv': 'da004ac2dc1f89c09c2651634f2a51da414a73e92ccbafced409d970b94712b4',
    'hw/rtl/de/VX_de_deflate_parser.sv': 'fb25c85c5e7c1f9c50a919cf47d001ffa728a61314389efb936d07a555b95803',
    'hw/rtl/de/VX_de_fp4_b_publish.sv': '14facadce105296d577e1269371fd9f3fa35a9e3639af753fd7c8cab56c3fcc4',
    'hw/rtl/de/VX_de_fp4_native_stage.sv': '3a952b861a3925377e637548c29672136a9429bb29a5ff7f75d2c53c25458b50',
    'hw/rtl/de/VX_de_fp4_plane_store.sv': '6ac02a8e3a2f578a53c10390c474e7893541cd3b8e5aad8d7c03c852e11681dc',
    'hw/rtl/de/VX_de_fp4_sparse.sv': '11a4fc90b000bdf95d4381b618a48d5cbf90cf6ca987a0cbe239bfddd936feab',
    'hw/rtl/de/VX_de_lz_parser.sv': 'a4fa637435542e1b1516b28432d6a723c100d95d6d24fc9c4d16b12470285066',
    'hw/rtl/de/VX_de_top.sv': 'bb3efb060dd2549f401b7fb19e3fe155b5a8109cc15e2765e39fa6f117cca2f3',
    'hw/rtl/dxa/VX_dxa_completion.sv': 'db3edf78b6851fda2dd0d58d34792ce8c36bfebca69b1506619c9746abded634',
    'hw/rtl/dxa/VX_dxa_pkg.sv': '65b5cedf8779ce936ae9436e67f98a71bf441e26c9b5be5cd1e885ecab479134',
    'hw/rtl/dxa/VX_dxa_req_arb.sv': 'a6e15bd77cfdaf45b087aa10036c2a5e042596dcbe6f8f6405563a71714aaa34',
    'hw/rtl/dxa/VX_dxa_req_bus_if.sv': 'bb0d3ff3a94c4d83826b3af7fd8c5686d2f991c73680aab02744594acfb15e56',
    'hw/rtl/dxa/VX_dxa_unit.sv': '7d2fb0098a883644827a0357fc26805ca3c342dbb70bb8bde6a55c17ed64e843',
    'hw/rtl/dxa/v2/VX_dxa_v2_af4s_stock_pair_b_load.sv': '1294c745c9d5a7b280d303d9e3b58189c55f73095988962b5adec9ce2d93c760',
    'hw/rtl/dxa/v2/VX_dxa_v2_completion_receiver.sv': '3ecccad7d72e4629605348a79affdfddc56bf0221ec1e3f9767c243ecf5c119b',
    'hw/rtl/dxa/v2/VX_dxa_v2_cta_completion_dispatch.sv': '0a4cfa7f03313af8c7e8c2ac63859a02c83112ac4ea821f2eb06a7df0a6aa0a1',
    'hw/rtl/dxa/v2/VX_dxa_v2_cta_lmem_bridge.sv': '5b1fee0925cae4408016b1a0fda795a1856d3642a2291d113c8c2f72ed77cf62',
    'hw/rtl/dxa/v2/VX_dxa_v2_de_feed.sv': '6e0064684163ac0db96db365c7dd56f3bc03a8dd7bd21e8b9db10f6699ca178a',
    'hw/rtl/dxa/v2/VX_dxa_v2_engine.sv': '27c7efb6fd9bbe9d25b6b6dd95ec72fdb62fa02ad25e369918f1157bc69f9c59',
    'hw/rtl/dxa/v2/VX_dxa_v2_guarded_cta_role_projector.sv': '47ef24432014c667f35415c2ab19dc6f07510f341b39f9f5d8ada8f87198de49',
    'hw/rtl/dxa/v2/VX_dxa_v2_guarded_cta_service.sv': '89fb1b5fea4a79da728e137db7210f72162e27a507224b62076d889e49e8cb5a',
    'hw/rtl/dxa/v2/VX_dxa_v2_guarded_descriptor_fetch.sv': '307da177338e72a2e75bf2a88fcad8731379538c7ee56b2221cd1cd42e3e7bd3',
    'hw/rtl/dxa/v2/VX_dxa_v2_guarded_descriptor_publish.sv': '8e855bd87c98fe1d05628635ccce4c7be417196e4a37f3a0809c43ddb13f6020',
    'hw/rtl/dxa/v2/VX_dxa_v2_guarded_descriptor_service.sv': '38e33aa92f18be6cade6dd4cd452f86a217f6153abd4ca98203672807746275e',
    'hw/rtl/dxa/v2/VX_dxa_v2_guarded_role_island.sv': 'f561542253ed1dc9b9e303164f6c8de9d7d02bd60a13a34fc5aa0c04366bf170',
    'hw/rtl/dxa/v2/VX_dxa_v2_hbm.sv': 'cc21e157c0c99894977e0e04f958e1c66e1492e68bc84eaf67524167c31ca457',
    'hw/rtl/dxa/v2/VX_dxa_v2_hbm_read.sv': 'f8c2e83212fbce1f26ef3c9825afe9ce5dd5d94177405e5a56a5444286d77b56',
    'hw/rtl/dxa/v2/VX_dxa_v2_lmem_store.sv': 'b50fa7afce2d1d033f7cb0e86efd390fc011272158467e20e715733ecb96afb8',
    'hw/rtl/dxa/v2/VX_dxa_v2_rv64_cta_mailbox.sv': 'f2b25c5fcbfbaac8a4a9d75dc73b452890f0910a54f62814cbde7395baebcd8f',
    'hw/rtl/dxa/v2/VX_dxa_v2_rv64_guarded_role_pair_service.sv': '3acc071a940e7bad36867882b358870dccbd44510dbe17af71c7d0dac5acbaef',
    'hw/rtl/dxa/v2/VX_dxa_v2_rv64_guarded_role_pair_tile.sv': '570e426f347a65f425d1554c875a786254a523ee40e69e21a8529f9c1616ed2c',
    'hw/rtl/dxa/v2/VX_dxa_v2_rv64_guarded_role_txbar_endpoint.sv': '59101d7b0acbaf913480d657ed7aac7f554d1834a5d440052ec92aedb7d8b71b',
    'hw/rtl/dxa/v2/VX_dxa_v2_rv64_mailbox_aperture.sv': '0e2516d693941ca5fc85f68640422329850a756ceb4c9234d62a71dfd92e522b',
    'hw/rtl/dxa/v2/VX_dxa_v2_tensor_map.sv': 'ca3f2ec0936c87f0fdee83e84446b1777fa1e3cf0704eb5a1a7e1dff43cf4b5a',
    'hw/rtl/dxa/v2/VX_dxa_v2_top.sv': 'f2a2929b79a3c500653e96c25841783cbfa39201690ea9e601b64a0bd0333f05',
    'hw/rtl/hbm3e/VX_hbm3e_beat_guard.sv': '696abdf3ae060cb191436113caee32e16444b8f790daf19e332d9c1115ead65e',
    'hw/rtl/hbm3e/VX_hbm3e_controller.sv': '3362bed3e9e1364df63906ff096e109022154f2568e9af580cbcb8255575409b',
    'hw/rtl/hbm3e/VX_hbm3e_guarded_top.sv': 'e32ab05d3e89b1b08c6190ca743fdc8f64ff43b4384ed2bc73801299f5af4226',
    'hw/rtl/hbm3e/VX_hbm3e_scheduler.sv': '3c7bb748ceeaf761f43b5a192919584c612ab33e00c7825cadb9f80b14dcfa68',
    'hw/rtl/hbm3e/VX_hbm3e_secded.sv': 'fd4b2a4bab1b1f502f660f3c263441c9f108ec12cb8f1c61845ec428d5bb9024',
    'hw/rtl/interfaces/VX_branch_ctl_if.sv': '00d5ad6e7f35829b1d099d00e31a74ec6dfd6e8a2ec63d4abc24f34c8fe06f1c',
    'hw/rtl/interfaces/VX_commit_if.sv': 'cd776836bf07b8e92468ddda045e6d446996f4efc499810b8ce932d874639d72',
    'hw/rtl/interfaces/VX_commit_sched_if.sv': '018554bb9167a800ed2f1433c5de1f975e44a567e64b453a3d1445c365d31ed0',
    'hw/rtl/interfaces/VX_dcr_bus_if.sv': '63fe2188f74a60764972953779ad1a4697a2239bf571acb558f7dbf3ec4567f0',
    'hw/rtl/interfaces/VX_dcr_csr_if.sv': '9f239044597e870bb4de787709b7926687b516e8c757d586708f4dc5ae8f06d8',
    'hw/rtl/interfaces/VX_dcr_flush_if.sv': '369004c8e7a1121c7ed4cef2889a91827cf3a43fe342a16c561fb6ff6f1091dc',
    'hw/rtl/interfaces/VX_decode_if.sv': 'd3245856c152e77e571c39667a55e164e876a608890cf5bbc38e3f5173e5173a',
    'hw/rtl/interfaces/VX_decode_sched_if.sv': '27c60e88750ea84d5b3aabf6db5f442c82f803db617cf70fb66cbef80c9718d1',
    'hw/rtl/interfaces/VX_dispatch_if.sv': 'bec967c406bd54132de7d70d5eeeb1086a2e651fa2fc43a5c2e36876c0f19125',
    'hw/rtl/interfaces/VX_execute_if.sv': '5902b04e31dd787cebb400f6dbba4ac5dfbdfeeb25b6d493155d8fbfdade2084',
    'hw/rtl/interfaces/VX_fetch_if.sv': '778c71a76761a437756745b122346d899e50f47bc56b4ce9f570c2a9679450ba',
    'hw/rtl/interfaces/VX_ibuffer_if.sv': 'b445d44448d58513902a54a84ea72eb814ad203d85fab8938b5b2431f9fccae3',
    'hw/rtl/interfaces/VX_issue_sched_if.sv': '7e6ac9ea8e13c0f22f24d8def2d5d53c39cfdf2835935699d87877b7736effa3',
    'hw/rtl/interfaces/VX_kmu_bus_if.sv': 'c63facfdfd9d62b9086c1a55ebd266f053cadc320233a63898ff5980e759408d',
    'hw/rtl/interfaces/VX_lsu_sched_if.sv': 'b7f31520bba69b34faec5fdf1bdd733dba95395c2b0515f99b8c7772aa9caada',
    'hw/rtl/interfaces/VX_operands_if.sv': 'd71828190583a6672fb6a8d935df21b5d247bfcafc1c4df1767a31c8e8c902bc',
    'hw/rtl/interfaces/VX_result_if.sv': 'c0250e2df689dd8e1998c9bd2ebe6791ceeffa099e4bf46abc78937939a2e275',
    'hw/rtl/interfaces/VX_sched_csr_if.sv': '0ddb6daefecfa697ca3ab919a4009b0ab52226c2b46af33b6b66407eaac537e3',
    'hw/rtl/interfaces/VX_schedule_if.sv': 'dd30795aacff92e11b42be0951bf1b66df138c68014f9f78e87791aa0ab1e09b',
    'hw/rtl/interfaces/VX_scoreboard_if.sv': '9863086baf5cf859a3ef42f17f9f53600c93b6efb32c6f6f9e9bf985892e2df9',
    'hw/rtl/interfaces/VX_slice_sched_if.sv': '08f82a2e817fc26a8a977be8729b66a34bf66abbfc33556c54ac3c3fc079ee54',
    'hw/rtl/interfaces/VX_txbar_bus_if.sv': 'e98de56d5e3967b6c8fcd3ff73a733dbc04b639333b3d0294b384f1be3120730',
    'hw/rtl/interfaces/VX_warp_ctl_if.sv': 'd230776fea8f61f6230aba44a76e070164c2be459e7ad32e1e8d698c6a7e8f4e',
    'hw/rtl/interfaces/VX_warp_shared_if.sv': 'd97ae70015a73258032ea9c3e0221a1bf273dcd794218052aff8908a3154536d',
    'hw/rtl/interfaces/VX_writeback_if.sv': '475843f39c82afd5405c4683137bc502346803dbd15365d33763947f11e31919',
    'hw/rtl/libs/VX_1rw1r_ram.sv': '304cae4d615e6c736cad6f55628271d2a9ab199493022b621d8e1951d4ad8165',
    'hw/rtl/libs/VX_allocator.sv': '04e71647aa247794381cd052ca24f3edacf633b4a99c3c66fcd141108813666b',
    'hw/rtl/libs/VX_bits_insert.sv': 'afc80724224bc5f785b4a5e0da8c509fcffa4ba42993dcdd5718fe05a5f2e005',
    'hw/rtl/libs/VX_bits_remove.sv': '88194ff78bb99a4531021e6df3395b15ae2ed47295ab39e84abc066cc158ac3b',
    'hw/rtl/libs/VX_csa_32.sv': 'f33bdb27a3c03297ce28b5bb74f3e6fca5a8f4700ce53f169b3425af3108ac13',
    'hw/rtl/libs/VX_cyclic_arbiter.sv': '65f73270fe159b03cf9b2b55f2726f56d604347bf390788c189b4ce58f8ca447',
    'hw/rtl/libs/VX_demux.sv': '49a5e32d4b422d5b44dd9138394a850d9e2da05ae5eeb88b827345ba283cf8fc',
    'hw/rtl/libs/VX_dp_ram.sv': '2708a65f9788390a1d6d52f14f5c80e5c12e24d6c2da0d5024df810b136e7c31',
    'hw/rtl/libs/VX_elastic_adapter.sv': '53a24a8490ebedd12883d08450d0dbbb3568b21b6b83ace20e257b6aa82662ed',
    'hw/rtl/libs/VX_elastic_buffer.sv': '2ad0357a2a819f99b17aad1fbd824f6007bf23dc97590d3920b150c8d392a96f',
    'hw/rtl/libs/VX_fifo_queue.sv': '40e572041434d04acefc5a4280d3a120d616d9ff13a6444bf0302807469bb217',
    'hw/rtl/libs/VX_find_first.sv': '148dbbfbc0eba6b9bb53a3a6ef656556a90fb71b5630329b206bfbd132cdee90',
    'hw/rtl/libs/VX_generic_arbiter.sv': '4b748f23f05b10a3393ae209d4218575f9835c01195bf9e396e01444c2661d0b',
    'hw/rtl/libs/VX_gto_arbiter.sv': '0644a5198aa89edbbea18775b821fb0531d2e4f18ccbf2992d5ac653a061cedd',
    'hw/rtl/libs/VX_index_buffer.sv': '5dda8752419573bd058a21afd74b16701db2fc552081948ae447986590566aaa',
    'hw/rtl/libs/VX_lzc.sv': 'a25a05951796e2877886d5ade96304a71d130539fba125376cc14594d1f9eed8',
    'hw/rtl/libs/VX_matrix_arbiter.sv': 'd843cc7a45de3799f318f51a4e2aba0b10de8807242e68797b5fb490cd8f7966',
    'hw/rtl/libs/VX_mem_coalescer.sv': '71736318b7a26d0d87ac8e980b5aa96ef5984e0cb0f2b2e3315dc3b722d4677b',
    'hw/rtl/libs/VX_mem_scheduler.sv': '365798edf862a5cc58b70e7727a338534dd69ddbfb9e4dcfc274d76c7bcac09f',
    'hw/rtl/libs/VX_nz_iterator.sv': '7fa767643544af5bf1e72988a89ab1a101a0283aef535641aeda2be0c36069f6',
    'hw/rtl/libs/VX_onehot_encoder.sv': '0a6126e4509848399439ce33e06c04ed9ca3a971b9a941a522e2056d4a7ecada',
    'hw/rtl/libs/VX_onehot_mux.sv': 'd770e18f95bc6c87c99eba755ab49750ec439a2fc9d2e047daeb2ab5e91b7a97',
    'hw/rtl/libs/VX_pending_size.sv': '9b39947b0b624bf6cb400ef45f421b50d5d7631aa73acd121c86afc9f164e143',
    'hw/rtl/libs/VX_pipe_buffer.sv': '177aea5199922fd0d8254ab61bdbbfc0e88306055d3194b19af2aaee71194fe6',
    'hw/rtl/libs/VX_pipe_register.sv': '5fbb98c7dec6f3a9907cf83cc31e510380286fc34591a052786a0a103bd65cd3',
    'hw/rtl/libs/VX_popcount.sv': '4f9de6af2cfc56820889a5562a9060a5c9373c5b61eddcff375fdf392da8bc1c',
    'hw/rtl/libs/VX_priority_arbiter.sv': 'b6355a7d82606380f61bcb95c29b6eb72c700cfff24f15e1c0efc2a2cbd23c54',
    'hw/rtl/libs/VX_priority_encoder.sv': 'f8bd9d4a4cb3b3ffaa39fe058d9ee083c50b80c38d607f64fc842977e53a576a',
    'hw/rtl/libs/VX_rr_arbiter.sv': 'f201d241be65f955bc565d28d6a2af588a2542f504031805ad0703b9ccd24c0f',
    'hw/rtl/libs/VX_scan.sv': '1bf0cc6d47c1053b829611be58d3f8eaadcd0622c701e2fae6cd4ae8d2770443',
    'hw/rtl/libs/VX_serial_div.sv': '83496a3ba70034f4db3d405ca04b850f4db42e65cc030e7c7b49fef1cae31e49',
    'hw/rtl/libs/VX_serial_mul.sv': '7fe6fe0aee0dbcc62fba69c2da6bd1f9c444f0411b5d2e931a11637fecede30c',
    'hw/rtl/libs/VX_sp_ram.sv': '2933fcb239d5379d20ab970f601497e27edc92dee375b822346a376d8fd411ad',
    'hw/rtl/libs/VX_stream_arb.sv': 'd3d2b68987de56185c40f691ed6d2ac6b5683684a229016016668750ca37abd4',
    'hw/rtl/libs/VX_stream_buffer.sv': 'b95c8552d2e712edf377daf63d59ea4838486cc7f655b7b765aa04c43b437203',
    'hw/rtl/libs/VX_stream_pack.sv': 'eeabfd71df1b575b3cbd73c81da11187772da57ba12f7ac304b08c482d086a19',
    'hw/rtl/libs/VX_stream_switch.sv': '3267f2567a40b31eca97c5dbf08096d051e15010cafaf6c6a433d7ec4b7682d1',
    'hw/rtl/libs/VX_stream_unpack.sv': '84df17c9d13fa875ea51bed7603a723b34501dfaca6748f99b47f430428a21fb',
    'hw/rtl/libs/VX_stream_xbar.sv': '4b9fb5d955d759272d3ed361378bd643491072cb78dc9781e479f66e950bc915',
    'hw/rtl/libs/VX_transpose.sv': 'ab990cf038d7ffaf43018cb8e22a1de7942e9000497a69ed5ac1d2a8ef18ae65',
    'hw/rtl/mem/VX_gbar_bus_if.sv': 'd0959ddd955bf28103d6b2d9cd0da3164a19b99ace4d41416dbca68cb6020dd8',
    'hw/rtl/mem/VX_lmem_engine.sv': '1e9e052b87b67e851be5c23723b6c129dcd63bcae8686ae929b791705dacf8a5',
    'hw/rtl/mem/VX_lmem_switch.sv': '8e098dbf023b2d97cb06017d2776d2df1566d0bac56d8cff968339b82f0f6cfc',
    'hw/rtl/mem/VX_lmem_unit.sv': '82dcc9004f3633502e376bd5878edaf3d8672a46eb9878f5426dfd15b99f08b8',
    'hw/rtl/mem/VX_lsu_adapter.sv': '0624791734950f0f0b8614f186f7c107bb7b4db0e96a6bd390dc8fed9954cd5a',
    'hw/rtl/mem/VX_lsu_mem_if.sv': '01eaa6e81585645921ba88317e905abe3a79bd2b8028ef577fecfe8f66c5b8c8',
    'hw/rtl/mem/VX_mem_bus_arb.sv': '1df19ba9606077b8aa3dd172fd1bc4f256006275990ffdd89bf2e88a8e7ebb58',
    'hw/rtl/mem/VX_mem_bus_if.sv': '5e35f819dc4aa57a4d5ed706527a3b6b0f3380bf6e2ee14e438f88a5786bbd89',
    'hw/rtl/vm/VX_tlb_pkg.sv': '30b85edfd256c83c8af9ac3776d8542f6a299e1dcee7f34a2fa9b229703ece9e',
    'hw/scripts/derive_guarded_role_core.py': '7b78a9c9a8f178b24df51d4f6110214d0703b5cbe88c4895f324bd95ed5146ce',
}
NEW_PINS = {
    'hw/dv/hbm_de/derive_p89_af4s_stock_pair_b_reclaim_cpp.py': '167345226b7f41819320b48a79dcca5aa63d6a0c8fabe8d64e6ab0f1f5135d00',
    'hw/dv/hbm_de/derive_p89_af4s_stock_pair_b_reclaim_sv.py': '0bf455961157e84b10b67c1aca7d30271d936697ce17a4ad75aa8708e9873398',
    'hw/rtl/dxa/v2/VX_dxa_v2_af4s_mx_write_fault_witness.sv': 'a3a3f3018df53deb7613fbafbb9edbfb2c4686e2a77ff27c8394afe8d5242831',
    'hw/rtl/dxa/v2/VX_dxa_v2_af4s_reclaim_writer.sv': '3c0cbcf0fbe1e2c29977b1d5ce0969de8efa8f36a7058c009f8fe6c87a22313d',
    'hw/scripts/derive_af4s_stock_pair_b_reclaim.py': 'b9dbcafeff57161f78590b158c001e3f94abff0c18e32741af498cb3a684ef75',
}
FROZEN_SHA256 = '7e293fd7c8bf5cc518c374330a9b1dd0ecfc6b13cad5a2cf753042e7564dfa65'
RTL_SHA256 = '3812a12c7d074cbc44490bda05cab364f4a8a0eda194cf1b96f1b19f5951e6d9'
SOURCE_LEDGER_SHA256 = '17a64e2eb32c8a5840a6655fd1346156d7bcf5f8c402d30f1b3fb92473470ccf'
MEASURED_OPENED_INPUT_SHA256 = '79ff5fdb5e6c582958058c2daa9e808e9d353bc165dcc9d6f7f3fae24ca94763'
CONFIGURED_HEADER_SHA256 = {
    'VX_config.vh': 'ae0d0729b61e6cdb1520cf3eb571329867f73b545f0b5920ae1813ff01a75ca5',
    'VX_types.vh': '1896f4b7c3872b40bd0f953e0f200ffa143da631f49150399ca098cc7f5cb120',
}
TOOL_MANIFEST_SHA256 = {
    'tool/verilator/bin/verilator_bin': '40a25f2221a514b53ccf4f1ca459f3b9f3060cb0bafd1d8b8f41016664c90586',
    'tool/verilator/share/verilator/include/verilated_std.sv': '1872ad8e8a22c658b652850ef2557669a1b7909684089691d5447cbf4bbacf94',
    'tool/verilator/share/verilator/include/verilated_std_waiver.vlt': '1f277392ff57efb247d3727265e162eed0459d068757bca49d743105916b7ce8',
}
# Standard libraries used by the front end and the measured native driver.
VERILATOR_DRIVER_HEADERS = tuple(
    "tool/verilator/share/verilator/include/" + name for name in (
        "verilated.h", "verilated_config.h", "verilatedos.h", "verilated_types.h", "verilated_funcs.h"))
VERILATOR_TOOLS_SHA256 = {
    **TOOL_MANIFEST_SHA256,
    "tool/verilator/bin/verilator": "fb2cc573b1055cf096c90e1efc9966fe56bdb4b265c83590cf2a49f7a0defcdf",
    "tool/verilator/share/verilator/bin/verilator_includer": "c563ccfa0a90a76d48a05551aaad8ff81875446c41b44bf4f288515accb2ed40",
    "tool/verilator/share/verilator/include/verilated.cpp": "689d3f48fe0da03ec085c26b197e8a3f11cc88baa55c6d836845570511e7ab0f",
    "tool/verilator/share/verilator/include/verilated_threads.cpp": "fa179d4c223c110f6566837a55a522e7842b4ed68a33fd0bb910fc5be1df2ce3",
    "tool/verilator/share/verilator/include/verilated.h": "c0432fe7bbb2d4100583048a2ec52ec346441ca2cba5dde41f28d952d2b6d7c5",
    "tool/verilator/share/verilator/include/verilated_config.h": "70022b780e3a096bb00de054014abce44651bf4d588c60b6994c82451c3742f6",
    "tool/verilator/share/verilator/include/verilatedos.h": "c84ffea20b12f0dab05260d4e64e1e7e8f99ba9eae4152ceb329c56e3590d1e7",
    "tool/verilator/share/verilator/include/verilated_types.h": "fa362d371573a489e199eb2ba90775c2e6a03e08e92f9f484ca48ccd55d3299e",
    "tool/verilator/share/verilator/include/verilated_funcs.h": "d5ded32979d550ffcd00dc12131a805999d8529ad6c45f2ae8b16b343d017f89",
    "tool/verilator/share/verilator/include/verilated.mk": "cb5f4e411dccaea1123e96fd7994c6879c38c1b3b1fdc1346bb7ef527d8aef0f",
}
HOST_TOOLS_SHA256 = {
    "make": "8a229baf64671988cfb5af43ba3070c6ce7214cf32bcf96155115559d1466fa7",
    "cxx": "6b3696e4dcb85e1c949c732a02befa50e3983ecf94ce7e8e58d9d503b954b79d",
    "git": "bdb8478c6eee234a588a583721a9aa99f0731e450fb458a1fd67b57c38bf2711",
    "python": "23bc148d2b48964b621c5561ff2b81c1d9c7b717967a7491efbf12f4304882b5",
}
GENERATOR_CONTRACT = "PASS guarded_role_core_generator checks=9 deterministic_outputs=2 stock_source_unchanged=1\n"

STOCK_RECORDS = [{'path': 'hw/rtl/libs/VX_popcount.sv', 'code': 'DECLFILENAME', 'line': 17, 'column': 8, 'message': "Filename 'VX_popcount' does not match MODULE name: 'VX_popcount63'", 'source_sha256': '4f9de6af2cfc56820889a5562a9060a5c9373c5b61eddcff375fdf392da8bc1c'}, {'path': 'hw/rtl/libs/VX_csa_32.sv', 'code': 'DECLFILENAME', 'line': 19, 'column': 8, 'message': "Filename 'VX_csa_32' does not match MODULE name: 'FullAdder'", 'source_sha256': 'f33bdb27a3c03297ce28b5bb74f3e6fca5a8f4700ce53f169b3425af3108ac13'}, {'path': 'hw/rtl/libs/VX_1rw1r_ram.sv', 'code': 'REDEFMACRO', 'line': 47, 'column': 28, 'message': "Redefining existing define: 'RAM_WRITE_ALL', with different value: '`RAM_RESET_BLOCK \\", 'source_sha256': '304cae4d615e6c736cad6f55628271d2a9ab199493022b621d8e1951d4ad8165'}, {'path': 'hw/rtl/libs/VX_sp_ram.sv', 'code': 'REDEFMACRO', 'line': 47, 'column': 28, 'message': "Redefining existing define: 'RAM_WRITE_ALL', with different value: '`RAM_RESET_BLOCK \\", 'source_sha256': '2933fcb239d5379d20ab970f601497e27edc92dee375b822346a376d8fd411ad'}, {'path': 'hw/rtl/libs/VX_1rw1r_ram.sv', 'code': 'REDEFMACRO', 'line': 68, 'column': 32, 'message': "Redefining existing define: 'RAM_WRITE_WREN', with different value: '`RAM_RESET_BLOCK \\", 'source_sha256': '304cae4d615e6c736cad6f55628271d2a9ab199493022b621d8e1951d4ad8165'}, {'path': 'hw/rtl/libs/VX_sp_ram.sv', 'code': 'REDEFMACRO', 'line': 68, 'column': 32, 'message': "Redefining existing define: 'RAM_WRITE_WREN', with different value: '`RAM_RESET_BLOCK \\", 'source_sha256': '2933fcb239d5379d20ab970f601497e27edc92dee375b822346a376d8fd411ad'}, {'path': 'hw/rtl/dxa/VX_dxa_pkg.sv', 'code': 'UNUSEDPARAM', 'line': 32, 'column': 16, 'message': "Parameter is not used: 'DXA_DESC_SLOT_W'", 'source_sha256': '65b5cedf8779ce936ae9436e67f98a71bf441e26c9b5be5cd1e885ecab479134'}, {'path': 'hw/rtl/dxa/VX_dxa_pkg.sv', 'code': 'UNUSEDPARAM', 'line': 50, 'column': 16, 'message': "Parameter is not used: 'DXA_DESC_META_TOTAL_BITS'", 'source_sha256': '65b5cedf8779ce936ae9436e67f98a71bf441e26c9b5be5cd1e885ecab479134'}, {'path': 'hw/rtl/dxa/VX_dxa_pkg.sv', 'code': 'UNUSEDPARAM', 'line': 86, 'column': 16, 'message': "Parameter is not used: 'DXA_DEST_ROWMAJOR'", 'source_sha256': '65b5cedf8779ce936ae9436e67f98a71bf441e26c9b5be5cd1e885ecab479134'}, {'path': 'hw/rtl/dxa/VX_dxa_pkg.sv', 'code': 'UNUSEDPARAM', 'line': 87, 'column': 16, 'message': "Parameter is not used: 'DXA_DEST_KMAJOR'", 'source_sha256': '65b5cedf8779ce936ae9436e67f98a71bf441e26c9b5be5cd1e885ecab479134'}, {'path': 'hw/rtl/dxa/VX_dxa_pkg.sv', 'code': 'UNUSEDPARAM', 'line': 89, 'column': 16, 'message': "Parameter is not used: 'DXA_DEST_BLOCKMAJOR'", 'source_sha256': '65b5cedf8779ce936ae9436e67f98a71bf441e26c9b5be5cd1e885ecab479134'}]
MODE_ORDER = ("baseline", "recover_successor", "recover_stale_held", "mx_rmw_read_denied", "reclaim_b1_write_error")
MODE_ARGS = {mode: ("--" + mode.replace("_", "-"),) for mode in MODE_ORDER}
MODE_LOG = {mode: "simulate-" + mode.replace("_", "-") for mode in MODE_ORDER}
MODE_PREFIX = {
    mode: "PASS " + TARGET + "_" + ("rmw_read_denied" if mode == "mx_rmw_read_denied" else mode)
    for mode in MODE_ORDER
}
RESULTS = {
    'baseline': {
        'checks': 58998,
        'cycles': 2008,
        'guard_terminals': 56,
        'phy_reads': 54,
        'phy_writes': 19,
        'native_terminals': 73,
        'old_prep_failures': 0,
        'old_phy_errors': 0,
        'old_native_errors': 0,
        'old_guard_errors': 0,
        'old_error_was_write': 0,
        'old_error_phy_token': 0,
        'old_error_native_tag': 0,
        'mx_write_witnesses': 0,
        'old_cmd_hold': 0,
        'old_completion_hold': 0,
        'old_host_hold': 0,
        'reclaim_commands': 0,
        'reclaim_receipts': 0,
        'reclaim_status': 0,
        'reclaim_attempted': 0,
        'reclaim_paid': 0,
        'reclaim_corrected': 0,
        'reclaim_rmw_mask': 0,
        'reclaim_phy_errors': 0,
        'reclaim_native_errors': 0,
        'reclaim_guard_errors': 0,
        'reclaim_last_write_hold': 0,
        'reclaim_response_hold': 0,
        'reclaim_releases': 0,
        'denied_tail_hold': 0,
        'successor_commands': 0,
        'successor_phy_readback_mask': 0,
        'successor_native_readback_mask': 0,
        'stock_binds': 1,
        'bank_commits': 40,
        'slot0_bytes': 160,
        'slot2_bytes': 160,
        'role0_stock_ld': 36028797018963971,
        'role1_stock_ld': 18410844286829559678,
        'stock_wakes': 2,
        'group_retires': 1,
        'normal_scratch_releases': 1,
    },
    'recover_successor': {
        'checks': 82771,
        'cycles': 2758,
        'guard_terminals': 92,
        'phy_reads': 88,
        'phy_writes': 40,
        'native_terminals': 128,
        'old_prep_failures': 1,
        'old_phy_errors': 1,
        'old_native_errors': 1,
        'old_guard_errors': 1,
        'old_error_was_write': 1,
        'old_error_phy_token': 56,
        'old_error_native_tag': 40,
        'mx_write_witnesses': 1,
        'old_cmd_hold': 8,
        'old_completion_hold': 8,
        'old_host_hold': 8,
        'reclaim_commands': 1,
        'reclaim_receipts': 1,
        'reclaim_status': 0,
        'reclaim_attempted': 15,
        'reclaim_paid': 15,
        'reclaim_corrected': 0,
        'reclaim_rmw_mask': 12,
        'reclaim_phy_errors': 0,
        'reclaim_native_errors': 0,
        'reclaim_guard_errors': 0,
        'reclaim_last_write_hold': 8,
        'reclaim_response_hold': 8,
        'reclaim_releases': 1,
        'denied_tail_hold': 0,
        'successor_commands': 1,
        'successor_phy_readback_mask': 15,
        'successor_native_readback_mask': 15,
        'stock_binds': 1,
        'bank_commits': 40,
        'slot0_bytes': 160,
        'slot2_bytes': 160,
        'role0_stock_ld': 36028797018963971,
        'role1_stock_ld': 18410844286829559678,
        'stock_wakes': 2,
        'group_retires': 1,
        'normal_scratch_releases': 1,
    },
    'recover_stale_held': {
        'checks': 24743,
        'cycles': 786,
        'guard_terminals': 36,
        'phy_reads': 34,
        'phy_writes': 21,
        'native_terminals': 55,
        'old_prep_failures': 1,
        'old_phy_errors': 1,
        'old_native_errors': 1,
        'old_guard_errors': 1,
        'old_error_was_write': 1,
        'old_error_phy_token': 56,
        'old_error_native_tag': 40,
        'mx_write_witnesses': 1,
        'old_cmd_hold': 8,
        'old_completion_hold': 8,
        'old_host_hold': 8,
        'reclaim_commands': 1,
        'reclaim_receipts': 1,
        'reclaim_status': 0,
        'reclaim_attempted': 15,
        'reclaim_paid': 15,
        'reclaim_corrected': 0,
        'reclaim_rmw_mask': 12,
        'reclaim_phy_errors': 0,
        'reclaim_native_errors': 0,
        'reclaim_guard_errors': 0,
        'reclaim_last_write_hold': 8,
        'reclaim_response_hold': 8,
        'reclaim_releases': 1,
        'denied_tail_hold': 8,
        'successor_commands': 0,
        'successor_phy_readback_mask': 0,
        'successor_native_readback_mask': 0,
        'stock_binds': 0,
        'bank_commits': 0,
        'slot0_bytes': 0,
        'slot2_bytes': 0,
        'role0_stock_ld': 0,
        'role1_stock_ld': 0,
        'stock_wakes': 0,
        'group_retires': 0,
        'normal_scratch_releases': 0,
    },
    'mx_rmw_read_denied': {
        'checks': 21776,
        'cycles': 690,
        'guard_terminals': 32,
        'phy_reads': 32,
        'phy_writes': 16,
        'native_terminals': 48,
        'old_prep_failures': 1,
        'old_phy_errors': 1,
        'old_native_errors': 1,
        'old_guard_errors': 1,
        'old_error_was_write': 0,
        'old_error_phy_token': 48,
        'old_error_native_tag': 32,
        'mx_write_witnesses': 0,
        'old_cmd_hold': 8,
        'old_completion_hold': 8,
        'old_host_hold': 8,
        'reclaim_commands': 0,
        'reclaim_receipts': 0,
        'reclaim_status': 0,
        'reclaim_attempted': 0,
        'reclaim_paid': 0,
        'reclaim_corrected': 0,
        'reclaim_rmw_mask': 0,
        'reclaim_phy_errors': 0,
        'reclaim_native_errors': 0,
        'reclaim_guard_errors': 0,
        'reclaim_last_write_hold': 0,
        'reclaim_response_hold': 0,
        'reclaim_releases': 0,
        'denied_tail_hold': 8,
        'successor_commands': 0,
        'successor_phy_readback_mask': 0,
        'successor_native_readback_mask': 0,
        'stock_binds': 0,
        'bank_commits': 0,
        'slot0_bytes': 0,
        'slot2_bytes': 0,
        'role0_stock_ld': 0,
        'role1_stock_ld': 0,
        'stock_wakes': 0,
        'group_retires': 0,
        'normal_scratch_releases': 0,
    },
    'reclaim_b1_write_error': {
        'checks': 23363,
        'cycles': 741,
        'guard_terminals': 34,
        'phy_reads': 32,
        'phy_writes': 19,
        'native_terminals': 51,
        'old_prep_failures': 1,
        'old_phy_errors': 1,
        'old_native_errors': 1,
        'old_guard_errors': 1,
        'old_error_was_write': 1,
        'old_error_phy_token': 56,
        'old_error_native_tag': 40,
        'mx_write_witnesses': 1,
        'old_cmd_hold': 8,
        'old_completion_hold': 8,
        'old_host_hold': 8,
        'reclaim_commands': 1,
        'reclaim_receipts': 1,
        'reclaim_status': 1,
        'reclaim_attempted': 3,
        'reclaim_paid': 1,
        'reclaim_corrected': 0,
        'reclaim_rmw_mask': 0,
        'reclaim_phy_errors': 1,
        'reclaim_native_errors': 1,
        'reclaim_guard_errors': 1,
        'reclaim_last_write_hold': 8,
        'reclaim_response_hold': 8,
        'reclaim_releases': 0,
        'denied_tail_hold': 8,
        'successor_commands': 0,
        'successor_phy_readback_mask': 0,
        'successor_native_readback_mask': 0,
        'stock_binds': 0,
        'bank_commits': 0,
        'slot0_bytes': 0,
        'slot2_bytes': 0,
        'role0_stock_ld': 0,
        'role1_stock_ld': 0,
        'stock_wakes': 0,
        'group_retires': 0,
        'normal_scratch_releases': 0,
    },
}
SEALED_STDOUT_SHA256 = {
    'baseline': '1454facbb469ae9a6a6d7c0e95aab0285255ab50563223d5bf29731e2b0dddb5',
    'recover_successor': '7ef0f94a497993ed138f509b3925054c8627d27254e054f13d326379516ceb67',
    'recover_stale_held': '4baf92968669e91d3e465e38acd65c944662d5195c86fe9d9ce6154365443ef8',
    'mx_rmw_read_denied': '233239a956d0e104f9e96eaf376eccea3246e0fc480ad07bc5acf784592fc38e',
    'reclaim_b1_write_error': '96a24cf304d686f6be4780244afa5c415ac972963947eeb4f4220e7a78ee2e72',
}
SEALED_DIRECT_SOURCE = '0926763ca98f99b04e44939af9efb04cdee36057'
SEALED_DIRECT_TREE = '3998dd4f944b7407e9a16b7b8cd824172d00c4cb'
SEALED_DIRECT_MODEL_SHA256 = 'ef32fe7300023747165966f8d34b6e22102bcfdbb85ce9871191bff2592b5aea'
SEALED_DIRECT_VERFILES_SHA256 = '732aa3b7866f763d450296d1dfd6a045f7c51b2c8d1166b908367163d91ef6df'
SEALED_DIRECT_CPP_DEPENDENCY_SHA256 = 'f0ab15c2d0fca7714a10f9b2108d895e6ebee54fe875e03425ffa18164c76533'
DIAGNOSTIC = re.compile(r"(?im)^[ \t]*%|\b(?:warnings?|error|fatal(?: error)?)\s*:")


class GateError(RuntimeError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fingerprints(paths):
    return {label: digest(path) for label, path in paths.items()}


def manifest_sha(values):
    return hashlib.sha256("".join(f"{path}\t{sha}\n" for path, sha
                                  in sorted(values.items())).encode("ascii")).hexdigest()


def check_stock_diagnostics(transcript):
    pattern = re.compile(r"^%Warning-([A-Z0-9_]+): (.+?):([1-9][0-9]*):([1-9][0-9]*): (.*)$")
    actual = []
    for line in transcript.splitlines():
        m = pattern.fullmatch(line)
        if m is None:
            if DIAGNOSTIC.search(line):
                raise GateError("unlisted_diagnostic", "unlisted Verilator diagnostic")
            continue
        code, name, row, col, message = m.groups()
        path = Path(name).resolve()
        if not path.is_file() or not path.is_relative_to(ROOT):
            raise GateError("unfrozen_warning_source", "warning outside frozen stock files")
        actual.append({"path": path.relative_to(ROOT).as_posix(), "code": code, "line": int(row),
                       "column": int(col), "message": message, "source_sha256": digest(path)})
    key = lambda record: json.dumps(record, sort_keys=True, separators=(",", ":"))
    if sorted(actual, key=key) != STOCK_RECORDS:
        raise GateError("changed_stock_policy", "exact measured inherited diagnostics differ")
    return STOCK_RECORDS


def reject_stock_controls(check, transcript):
    lines = transcript.splitlines(keepends=True)
    first = next(index for index, line in enumerate(lines) if line.startswith("%Warning-"))
    original = lines[first]
    text_changed = original.rstrip("\n") + " changed diagnostic text\n"
    negatives = {
        "extra_stock_record": transcript + original,
        "missing_stock_record": "".join(lines[:first] + lines[first + 1:]),
        "changed_stock_record": "".join(lines[:first] + [text_changed] + lines[first + 1:]),
        "unlisted_diagnostic": transcript + "%Warning-WIDTH: foreign.sv:9:1: not an inherited diagnostic\n",
        "compiler_warning": transcript + "unmatched.cpp:1:1: warning: additional diagnostic\n",
        "verilator_error": transcript + "%Error: additional diagnostic\n",
        "verilator_fatal": transcript + "%Fatal: additional diagnostic\n",
    }
    for title, candidate in negatives.items():
        try:
            check(candidate)
        except RuntimeError:
            continue
        raise GateError("stock_control_failed", f"stock diagnostic policy accepted {title}")
    return list(negatives)


def digest_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def counters(mode, transcript):
    baseline = RESULTS[mode]
    grammar = re.escape(MODE_PREFIX[mode]) + "".join(f" {k}=(0|[1-9][0-9]*)" for k in baseline) + r"\n"
    match = re.fullmatch(grammar, transcript)
    if not match:
        raise GateError("invalid_result_record", f"{mode}: expected one ordered typed AF4S native result")
    v = dict(zip(baseline, map(int, match.groups())))
    if (v != baseline or digest_text(transcript) != SEALED_STDOUT_SHA256[mode]
            or not (v["checks"] > 0 and 0 < v["cycles"] < MAX_CYCLES)):
        raise GateError("trajectory_changed", f"{mode}: exact native payload, transport or lifecycle changed")

    old_failure = mode != "baseline"
    old_write = old_failure and mode != "mx_rmw_read_denied"
    cleanup_error = mode == "reclaim_b1_write_error"
    cleanup_ok = mode in ("recover_successor", "recover_stale_held")
    cleanup = cleanup_ok or cleanup_error
    successor = mode == "recover_successor"
    stock = mode == "baseline" or successor
    denied = mode in ("recover_stale_held", "mx_rmw_read_denied", "reclaim_b1_write_error")
    stock_counts = (1, 40, 160, 160, 0x0080000000000003, 0xff80755583817f7e, 2, 1, 1) if stock else (0,) * 9
    transport = {
        "baseline": (56, 54, 19, 73),
        "recover_successor": (92, 88, 40, 128),
        "recover_stale_held": (36, 34, 21, 55),
        "mx_rmw_read_denied": (32, 32, 16, 48),
        "reclaim_b1_write_error": (34, 32, 19, 51),
    }
    valid = (
        len(v) == 43
        and (v["guard_terminals"], v["phy_reads"], v["phy_writes"], v["native_terminals"]) == transport[mode]
        and v["native_terminals"] == v["phy_reads"] + v["phy_writes"]
        and v["old_prep_failures"] == v["old_phy_errors"] == v["old_native_errors"] == v["old_guard_errors"] == int(old_failure)
        and v["old_error_was_write"] == v["mx_write_witnesses"] == int(old_write)
        and 0 <= v["old_error_phy_token"] < 64 and 0 <= v["old_error_native_tag"] < 256
        and (v["old_error_native_tag"] & 8) == 8 * int(old_write)
        and v["old_cmd_hold"] == v["old_completion_hold"] == v["old_host_hold"] == 8 * int(old_failure)
        and v["reclaim_commands"] == v["reclaim_receipts"] == int(cleanup)
        and v["reclaim_status"] == int(cleanup_error) and v["reclaim_corrected"] == 0
        and v["reclaim_attempted"] == (15 if cleanup_ok else 3 if cleanup_error else 0)
        and v["reclaim_paid"] == (15 if cleanup_ok else 1 if cleanup_error else 0)
        and v["reclaim_rmw_mask"] == 12 * int(cleanup_ok)
        and v["reclaim_phy_errors"] == v["reclaim_native_errors"] == v["reclaim_guard_errors"] == int(cleanup_error)
        and v["reclaim_last_write_hold"] == v["reclaim_response_hold"] == 8 * int(cleanup)
        and v["reclaim_releases"] == int(cleanup_ok) and v["denied_tail_hold"] == 8 * int(denied)
        and v["successor_commands"] == int(successor)
        and v["successor_phy_readback_mask"] == v["successor_native_readback_mask"] == 15 * int(successor)
        and tuple(v[k] for k in (
            "stock_binds", "bank_commits", "slot0_bytes", "slot2_bytes", "role0_stock_ld", "role1_stock_ld",
            "stock_wakes", "group_retires", "normal_scratch_releases",
        )) == stock_counts
    )
    if not valid:
        raise GateError("incomplete_evidence", f"{mode}: physical ownership, cleanup phases or stock evidence did not reconcile")
    return v


def rejects(check, cases):
    for name, candidate in cases.items():
        try:
            check(candidate)
        except GateError:
            continue
        raise GateError("negative_control_failed", f"checker accepted {name}")
    return list(cases)


def no_diagnostics(text):
    if DIAGNOSTIC.search(text):
        raise GateError("unexpected_tool_diagnostic", "tool reported an unlisted diagnostic")


def expected_stdout(mode):
    return MODE_PREFIX[mode] + " " + " ".join(f"{k}={v}" for k, v in RESULTS[mode].items()) + "\n"


def reject_counter_controls(mode):
    good = expected_stdout(mode)
    counters(mode, good)
    pairs = [f"{k}={v}" for k, v in RESULTS[mode].items()]
    cases = {
        "empty": "", "duplicate": good + good, "missing_line_end": good.rstrip("\n"),
        "crlf": good.replace("\n", "\r\n"), "extra_failure": good + "FAIL after baseline\n",
        "extra_assertion_failure": good + "SVA_FAILURES=1\n",
        "wrong_model": good.replace(MODE_PREFIX[mode], MODE_PREFIX[mode] + "_other", 1),
        "unknown_field": good.replace("guard_terminals=", "unknown_guard_count=", 1),
        "duplicate_field": good.replace("guard_terminals=", "cycles=", 1),
        "reordered_fields": MODE_PREFIX[mode] + " " + " ".join([pairs[1], pairs[0], *pairs[2:]]) + "\n",
        "noncanonical_number": good.replace("old_prep_failures=", "old_prep_failures=0", 1),
        "signed_number": good.replace("old_prep_failures=", "old_prep_failures=+", 1),
        **{f"other_mode_{other}": expected_stdout(other) for other in MODE_ORDER if other != mode},
        **{f"alter_{k}": good.replace(f" {k}={v}", f" {k}={v + 1}", 1) for k, v in RESULTS[mode].items()},
    }
    if mode in ("baseline", "recover_successor"):
        witness = RESULTS[mode]["role1_stock_ld"]
        cases["uint64_low_bits_lost"] = good.replace(f"role1_stock_ld={witness}", f"role1_stock_ld={witness & ~0xfff}", 1)
    return rejects(lambda text: counters(mode, text), cases)


def executable(name):
    tool = shutil.which(name)
    if not tool:
        raise GateError("tool_missing", f"cannot resolve {name}")
    return Path(tool).absolute()


def configure_tools(args, out):
    verilator = executable(args.verilator).resolve(strict=True)
    tool_root = verilator.parent.parent
    if verilator != tool_root / "bin/verilator":
        raise GateError("tool_layout", "expected the measured Verilator launcher")
    host = {"make": executable(args.make), "cxx": executable("c++"), "git": executable("git"),
            "python": Path(sys.executable).resolve(strict=True)}
    vfiles = {label: tool_root / label.removeprefix("tool/verilator/") for label in VERILATOR_TOOLS_SHA256}
    paths = {**host, **vfiles}
    expected = {**HOST_TOOLS_SHA256, **VERILATOR_TOOLS_SHA256}
    if any(not path.is_file() or path.resolve(strict=True).is_relative_to(ROOT)
           or path.resolve(strict=True).is_relative_to(out) for path in paths.values()):
        raise GateError("tool_scope", "a pinned tool is not an external regular file")
    if any(path.resolve(strict=True) != path for path in vfiles.values()) or fingerprints(paths) != expected:
        raise GateError("tool_bytes_changed", "selected launchers, compiler, or measured support files differ")
    return (verilator, host["make"], host["cxx"], host["git"], host["python"]), paths, expected


def group_exists(pid, sig=0):
    try:
        os.killpg(pid, sig)
        return True
    except ProcessLookupError:
        return False


def stop_group(process):
    if group_exists(process.pid, signal.SIGTERM):
        until = time.monotonic() + 1
        while time.monotonic() < until:
            process.poll()
            if not group_exists(process.pid):
                break
            time.sleep(0.02)
        else:
            group_exists(process.pid, signal.SIGKILL)
    process.wait(timeout=2)


def disk_sample(path):
    fs = os.statvfs(path)
    size = 0
    for child in path.rglob("*"):
        try:
            size += child.lstat().st_blocks * 512
        except FileNotFoundError:
            pass  # A tool can discard one of its own transient files.
    return fs.f_bavail * fs.f_frsize, size


def discover(transcript, expected_command, headers, checkout_rtl, generated, tool_paths):
    command = 'C "' + " ".join(map(str, expected_command)) + '"'
    if [row for row in transcript.splitlines() if re.match(r"^C\b", row)] != [command]:
        raise GateError("unbound_verilator_command", "front-end flags, top, generated driver or ordered HDL inputs differ")
    if set(generated) != set(GENERATED_PART_SHA256) or len(set(generated.values())) != 3:
        raise GateError("invalid_generated_roles", "exact separate veneer, production and board roles are required")

    paths = {path: "repository/" + path.relative_to(ROOT).as_posix() for path in checkout_rtl}
    paths.update({headers / name: "configured/hw/" + name for name in CONFIGURED_HEADER_SHA256})
    paths.update({tool_paths[label]: label for label in TOOL_MANIFEST_SHA256})
    paths.update({path: label for label, path in generated.items()})
    opened = {}
    for row in transcript.splitlines():
        if not re.match(r"^S\b", row):
            continue
        words = shlex.split(row)
        if len(words) != 9 or words[0] != "S" or any(not word.isdecimal() for word in words[1:7]):
            raise GateError("invalid_verilator_manifest", "malformed actual Verilator opened-source record")
        path = Path(words[-1])
        label = paths.get(path)
        if (label is None or label in opened or not path.is_file()
                or path.resolve(strict=True) != path or int(words[1]) != path.stat().st_size):
            raise GateError("unlisted_elaboration_input", "extra, duplicated, non-canonical or resized actual opened input")
        opened[label] = path
    expected = {("repository/" + path.relative_to(ROOT).as_posix()): sha for path, sha in checkout_rtl.items()}
    expected.update({"configured/hw/" + key: value for key, value in CONFIGURED_HEADER_SHA256.items()})
    expected.update(TOOL_MANIFEST_SHA256)
    expected.update(GENERATED_PART_SHA256)
    if (len(expected) != 180 or len(paths) != 180
            or manifest_sha(expected) != MEASURED_OPENED_INPUT_SHA256 or fingerprints(opened) != expected):
        raise GateError("verilator_input_drift", "not exactly the measured checkout HDL, distinct generated HDL, headers and tools")
    return opened, expected


def manifest_controls(check, text):
    command = next(line for line in text.splitlines() if line.startswith("C "))
    opened = next(line for line in text.splitlines() if line.startswith("S "))
    hdl0, hdl1 = (str(ROOT / role) for role in PARTS[:2])
    reordered = command.replace(hdl0, "_first_hdl_").replace(hdl1, hdl0).replace("_first_hdl_", hdl1)
    words = shlex.split(opened)
    resized = opened.replace(words[1], str(int(words[1]) + 1), 1)
    return rejects(check, {
        "wrong_actual_top": text.replace(command, command.replace(TOP + " ", TOP + "_other ", 1), 1),
        "wrong_actual_cpp": text.replace(command, command.replace(CPP_NAME, "other.cpp", 1), 1),
        "wrong_frontend_mode": text.replace(command, command.replace(" -DSIMULATION", "", 1), 1),
        "assertions_disabled": text.replace(command, command.replace(" --assert", "", 1), 1),
        "reordered_actual_hdl": text.replace(command, reordered, 1),
        "wrong_generated_product": text.replace(command, command.replace(PRODUCTION_NAME, "other_product.sv", 1), 1),
        "wrong_generated_board": text.replace(command, command.replace(TOP_NAME, "other_board.sv", 1), 1),
        "wrong_generated_veneer": text.replace(command, command.replace(DERIVED_NAME, "other_veneer.sv", 1), 1),
        "extra_actual_command": text + command + "\n",
        "extra_actual_open": text + opened + "\n",
        "missing_actual_open": text.replace(opened + "\n", "", 1),
        "resized_actual_open": text.replace(opened, resized, 1),
    })


def compiled_driver(text, cpp, tool_paths):
    words = shlex.split(text.replace("\\\n", " "))
    expected = [f"{cpp.stem}.o:", str(cpp), f"V{TOP}.h",
                *(str(tool_paths[label]) for label in VERILATOR_DRIVER_HEADERS)]
    if words != expected:
        raise GateError("unbound_driver", "C++ compiler did not record the exact derived fixture, model header and runtime inputs")


def checked_fixture(directory, expected, failure):
    paths = {name: directory / name for name in expected}
    if (sorted(p.name for p in directory.iterdir()) != sorted(paths)
            or any(p.resolve(strict=True) != p or not p.is_file() for p in paths.values())
            or fingerprints(paths) != expected):
        raise GateError("generated_fixture_drift", failure)
    return paths


def verify(args, out, receipt, phase):
    storage = receipt["storage"]

    def sample(first=False):
        free, size = disk_sample(out)
        if first:
            storage["initial_available_bytes"] = free
        storage["minimum_sampled_available_bytes"] = min(storage.get("minimum_sampled_available_bytes", free), free)
        storage["peak_sampled_artifact_bytes"] = max(storage.get("peak_sampled_artifact_bytes", size), size)
        storage["last_sampled_available_bytes"] = free
        if free < (START if first else ABORT) or size > CAP:
            raise GateError("storage_envelope", f"{free} available raw bytes, {size} allocated bytes")

    sample(first=True)
    temporary, configured = out / "tmp", out / "configured"
    temporary.mkdir()
    configured.mkdir()
    env = dict(os.environ, TMPDIR=str(temporary), PYTHONDONTWRITEBYTECODE="1", LC_ALL="C", CCACHE_DISABLE="1", XLEN="64")
    deny_names = {"MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEFILES", "OBJCACHE", "CC", "CXX",
                  "CFLAGS", "CPPFLAGS", "CXXFLAGS", "LDFLAGS", "LDLIBS", "CPATH", "CPLUS_INCLUDE_PATH",
                  "C_INCLUDE_PATH", "COMPILER_PATH", "LD_PRELOAD", "LD_LIBRARY_PATH", "LIBRARY_PATH",
                  "BASH_ENV", "ENV", "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONUSERBASE"}
    for name in tuple(env):
        if name in deny_names or name.startswith(("GIT_", "VERILATOR_", "BASH_FUNC_")):
            env.pop(name)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    check_stock = None

    def step(label, argv, cwd=out, timeout=STEP_SECONDS, accept_stock=False):
        phase[0] = label
        sample()
        log = out / f"{label}.log"
        began = time.monotonic()
        child = None
        try:
            with log.open("xb") as stream:
                child = subprocess.Popen([str(word) for word in argv], cwd=cwd, env=env,
                                         stdout=stream, stderr=subprocess.STDOUT, start_new_session=True)
                try:
                    while child.poll() is None:
                        sample()
                        remaining = timeout - (time.monotonic() - began)
                        if remaining <= 0:
                            raise GateError("step_timeout", f"{label} exceeded its {timeout}s bound")
                        try:
                            child.wait(timeout=min(remaining, POLL_SECONDS))
                        except subprocess.TimeoutExpired:
                            pass
                    if group_exists(child.pid):
                        raise GateError("live_process_group", "tool subprocesses outlived the leader")
                finally:
                    if child.poll() is None or group_exists(child.pid):
                        stop_group(child)
            sample()
            if time.monotonic() - began > timeout:
                raise GateError("step_timeout", f"{label} exceeded its {timeout}s bound")
            if child.returncode != 0:
                raise GateError("unexpected_exit", f"{label} returned {child.returncode}; see {log.name}")
        finally:
            if log.is_file():
                receipt["steps"][label] = {
                    "exit_code": child.returncode if child is not None else None,
                    "log": log.relative_to(out).as_posix(), "log_sha256": digest(log), "limit_seconds": timeout,
                    "seconds": round(time.monotonic() - began, 3),
                }
        transcript = log.read_bytes().decode("utf-8", errors="strict")
        if accept_stock:
            try:
                receipt["steps"][label]["stock_diagnostics"] = check_stock(transcript)
            except RuntimeError as error:
                raise GateError("unexpected_stock_diagnostics", str(error)) from error
        else:
            no_diagnostics(transcript)
        return transcript

    phase[0] = "inputs"
    all_pins = {**FROZEN_PINS, **NEW_PINS}
    frozen_contracts = (SERVICE, BENCH, BASE_DV_GENERATOR, INTERMEDIATE_DV_GENERATOR,
                        P87_DV_GENERATOR, P88_DV_GENERATOR, *P64_INPUT_FILES)
    new_contracts = (DV_GENERATOR, BOARD_GENERATOR, PRODUCT_GENERATOR, WITNESS, WRITER)
    generated_parts = tuple(role for role in PARTS if isinstance(role, str))
    if (len(FROZEN_PINS) != 184 or len(NEW_PINS) != 5 or len(all_pins) != 189
            or len(PARTS) != 40 or len(set(PARTS)) != len(PARTS)
            or generated_parts != (CORE_PART, PROD_PART, BOARD_PART) or set(FROZEN_PINS) & set(NEW_PINS)
            or set(NEW_PINS) != {p.as_posix() for p in new_contracts}
            or not {p.as_posix() for p in frozen_contracts}.issubset(FROZEN_PINS)
            or not {p.as_posix() for p in PARTS if isinstance(p, Path)}.issubset(all_pins)
            or manifest_sha(FROZEN_PINS) != FROZEN_SHA256 or manifest_sha(all_pins) != SOURCE_LEDGER_SHA256
            or tuple(RESULTS) != MODE_ORDER or tuple(SEALED_STDOUT_SHA256) != MODE_ORDER or len(STOCK_RECORDS) != 11):
        raise GateError("invalid_source_scope", "source, selected modes or stock diagnostics differ from measured P89")
    source_paths = {p: ROOT / p for p in (*all_pins, RUNNER.as_posix())}
    if any(p.resolve(strict=True) != p or not p.is_file() for p in source_paths.values()):
        raise GateError("unsealed_source_path", "inputs must be direct checkout files")
    sources = fingerprints(source_paths)
    if len(sources) != 190 or any(sources[p] != sha for p, sha in all_pins.items()):
        raise GateError("source_drift", "a published or released bench input differs from its sealed bytes")
    not_compiled = {p.as_posix() for p in (CORE_SOURCE, P64_INPUT_FILES[0], SERVICE, BENCH)}
    rtl_ledger = {name: sha for name, sha in all_pins.items()
                  if Path(name).suffix in (".sv", ".vh") and name not in not_compiled}
    if len(rtl_ledger) != 172 or manifest_sha(rtl_ledger) != RTL_SHA256:
        raise GateError("invalid_rtl_scope", "checkout Verilator input projection differs")
    checkout_rtl = {ROOT / name: sha for name, sha in rtl_ledger.items()}
    if any(FROZEN_PINS.get(rec["path"]) != rec["source_sha256"] for rec in STOCK_RECORDS):
        raise GateError("unbound_stock_warning_source", "diagnostic from an unpinned source")
    check_stock = check_stock_diagnostics
    (verilator, make, cxx, git, python), tool_paths, tools = configure_tools(args, out)
    if any(re.fullmatch(r"/[A-Za-z0-9_./\-]+", str(path)) is None for path in (ROOT, out, verilator)):
        raise GateError("ambiguous_tool_path", "checkout, output or launcher path cannot be represented in the exact command ledger")
    controls = {mode: reject_counter_controls(mode) for mode in MODE_ORDER}
    receipt.update(
        source_sha256=sources, frozen_dependency_sha256=FROZEN_SHA256, checkout_hdl_sha256=RTL_SHA256,
        source_ledger_sha256=SOURCE_LEDGER_SHA256, tool_sha256=tools,
        tool_launcher_sha256={key: tools[key] for key in (
            "tool/verilator/bin/verilator", "make", "cxx", "git", "python")},
        rejected_parser_controls={mode: len(x) for mode, x in controls.items()}, rejected_result_controls=controls,
        rejected_strict_diagnostic_controls=rejects(no_diagnostics, {
            "verilator_warning": "%Warning-WIDTH: unlisted diagnostic\n",
            "verilator_error": "%Error: unlisted diagnostic\n",
            "verilator_fatal": "%Fatal: unlisted diagnostic\n",
            "host_warning": "file.cpp:1:1: warning: unlisted diagnostic\n",
        }),
        inherited_warning_baseline={"count": len(STOCK_RECORDS), "records": STOCK_RECORDS, "steps": ["lint", "translate"]},
    )

    git_cmd = [git, "--no-optional-locks", "-C", ROOT, "-c", "core.fsmonitor=false",
               "-c", "core.untrackedCache=false"]

    def clean_checkout(stage):
        subdir = step(f"git-root-{stage}", [*git_cmd, "rev-parse", "--show-toplevel"], timeout=15)
        head = step(f"git-head-{stage}", [*git_cmd, "rev-parse", "--verify", "HEAD"], timeout=15)
        dirty = step(f"git-status-{stage}", [*git_cmd, "status", "--porcelain=v1", "--untracked-files=all"], timeout=15)
        if subdir != str(ROOT) + "\n" or re.fullmatch(r"[a-f0-9]{40}\n", head) is None or dirty:
            raise GateError("dirty_checkout", "a clean exact Git checkout is required")
        return head.rstrip("\n")

    checkout_head = clean_checkout("before")
    receipt["checkout_head"] = checkout_head
    if step("verilator.version", [verilator, "--version"], timeout=10) != VERSION + "\n":
        raise GateError("verilator_version", "the configured gate requires the measured Verilator version")
    receipt["verilator_version"] = VERSION
    (configured / "hw").mkdir()
    gen = ROOT / "ci/gen_config.py"
    common_config = ("--xlen", "64", "--format", "verilog")
    step("configure_config", [python, gen, "--config", ROOT / "VX_config.toml", *common_config,
         "--output", configured / "hw/VX_config.vh"], cwd=configured, timeout=30)
    step("configure_types", [python, gen, "--config", ROOT / "VX_types.toml", *common_config,
         "--resolved", "--output", configured / "hw/VX_types.vh"], cwd=configured, timeout=30)
    config_paths = {name: configured / "hw" / name for name in CONFIGURED_HEADER_SHA256}
    if any(p.resolve(strict=True) != p for p in config_paths.values()) or fingerprints(config_paths) != CONFIGURED_HEADER_SHA256:
        raise GateError("configured_headers_changed", "isolated B2 XLEN64 generated headers do not match")
    receipt["configured_header_sha256"] = CONFIGURED_HEADER_SHA256
    # -Wno-fatal transports the frozen 11 warnings into the exact lint/translation policy.
    base = [verilator, "--language", "1800-2012", "-DSIMULATION", "-DNDEBUG", "-DASSERTIONS",
            "--assert", "-Wall", "-Wno-fatal", *CONFIG_FLAGS,
            *(f"-I{p}" for p in [configured / "hw", *(ROOT / p for p in INCLUDES)]),
            "--top-module", TOP]
    derived = out / "production-veneer"
    fixture = out / FIXTURE_ROLE
    production = out / PROD_ROLE
    board = out / BOARD_ROLE
    if step("generator_contract", [python, ROOT / GENERATOR_TEST, "--generator", ROOT / DERIVER,
                                  "--source", ROOT / CORE_SOURCE, "--scratch", out], timeout=30) != GENERATOR_CONTRACT:
        raise GateError("generator_contract_drift", "measured production veneer inverse/determinism receipt changed")
    manifest_text = step("derive_core", [python, ROOT / DERIVER, "--source", ROOT / CORE_SOURCE,
                                          "--out-dir", derived], timeout=20)
    derived_file = derived / DERIVED_NAME
    derived_manifest = derived / "guarded-role-core.json"
    if (sorted(x.name for x in derived.iterdir()) != sorted([DERIVED_NAME, "guarded-role-core.json"])
            or digest(derived_file) != DERIVED_SHA or digest(derived_manifest) != DERIVED_MANIFEST_SHA
            or manifest_text.encode() != derived_manifest.read_bytes()):
        raise GateError("derived_core_drift", "the exact production core artifact changed")
    p66_fixture = out / "frozen-p66-dv"
    p66_projection = step("derive_frozen_p66", [python, ROOT / BASE_DV_GENERATOR, ROOT, p66_fixture], timeout=20)
    if digest_text(p66_projection) != BASE_PROJECTION_STDOUT_SHA256:
        raise GateError("frozen_p66_projection_receipt_drift", "published P66 board projection receipt changed")
    checked_fixture(p66_fixture, BASE_FIXTURE_SHA256, "published P66 board projection changed")
    p86_fixture = out / "frozen-p86-dv"
    p86_projection = step("derive_frozen_p86", [python, ROOT / INTERMEDIATE_DV_GENERATOR, p66_fixture, p86_fixture], timeout=20)
    if digest_text(p86_projection) != INTERMEDIATE_PROJECTION_STDOUT_SHA256:
        raise GateError("frozen_p86_projection_receipt_drift", "frozen P86 board C++ projection receipt changed")
    checked_fixture(p86_fixture, INTERMEDIATE_FIXTURE_SHA256, "frozen P86 board C++ projection changed")
    p87_fixture = out / "frozen-p87-dv"
    p87_projection = step("derive_frozen_p87", [python, ROOT / P87_DV_GENERATOR, p86_fixture, p87_fixture], timeout=20)
    if digest_text(p87_projection) != P87_PROJECTION_STDOUT_SHA256:
        raise GateError("frozen_p87_projection_receipt_drift", "frozen corrected P87 AF4S board projection receipt changed")
    checked_fixture(p87_fixture, P87_FIXTURE_SHA256, "frozen corrected P87 AF4S board C++ changed")
    p88_fixture = out / "frozen-p88-dv"
    p88_projection = step("derive_frozen_p88", [python, ROOT / P88_DV_GENERATOR, p87_fixture, p88_fixture], timeout=20)
    if digest_text(p88_projection) != P88_PROJECTION_STDOUT_SHA256:
        raise GateError("frozen_p88_projection_receipt_drift", "frozen corrected P88 board projection receipt changed")
    p88_driver = checked_fixture(p88_fixture, P88_FIXTURE_SHA256, "frozen corrected P88 MX C++ changed")[P88_CPP_NAME]
    projection = step("derive_fixture", [python, ROOT / DV_GENERATOR, p88_driver, fixture], timeout=20)
    if digest_text(projection) != PROJECTION_STDOUT_SHA256:
        raise GateError("fixture_projection_receipt_drift", "measured P89 C++ derivation receipt changed")
    fixture_files = checked_fixture(fixture, FIXTURE_SHA256, "exact generated P89 C++ changed")

    production_receipt = step("derive_product", [python, ROOT / PRODUCT_GENERATOR, "--source", ROOT / SERVICE,
                              "--witness", ROOT / WITNESS, "--writer", ROOT / WRITER, "--out-dir", production], timeout=20)
    product_files = checked_fixture(production, PROD_FIXTURE_SHA256, "derived nine-client product or inverse report changed")
    expected_product_receipt = {
        "artifact": {"filename": PRODUCTION_NAME, "sha256": PROD_FIXTURE_SHA256[PRODUCTION_NAME]},
        "format_version": 1, "inverse_verified": True, "recipe": "af4s-n8-k32-reclaim-v1",
        "sources": {p.name: sources[p.as_posix()] for p in (SERVICE, WITNESS, WRITER)},
    }
    if (production_receipt.encode() != product_files[PRODUCTION_MANIFEST].read_bytes()
            or json.loads(production_receipt) != expected_product_receipt):
        raise GateError("product_inverse_drift", "production projector did not report the exact source-bound inverse")
    board_projection = step("derive_board", [python, ROOT / BOARD_GENERATOR, ROOT / BENCH, board], timeout=20)
    if digest_text(board_projection) != BOARD_PROJECTION_STDOUT_SHA256:
        raise GateError("board_projection_receipt_drift", "measured P89 passive board derivation receipt changed")
    board_files = checked_fixture(board, BOARD_FIXTURE_SHA256, "derived passive P89 board changed")
    generated = {CORE_PART: derived_file, PROD_PART: product_files[PRODUCTION_NAME], BOARD_PART: board_files[TOP_NAME]}
    receipt["derived_core"] = {"stock_source": CORE_SOURCE.as_posix(), "stock_sha256": digest(ROOT / CORE_SOURCE),
        "transformer": DERIVER.as_posix(), "transformer_sha256": digest(ROOT / DERIVER),
        "derived_sha256": DERIVED_SHA, "inverse_receipt_sha256": DERIVED_MANIFEST_SHA}
    receipt["generated_fixture_sha256"] = FIXTURE_SHA256
    receipt["frozen_p64_fixture_sha256"] = {p.name: sources[p.as_posix()] for p in P64_INPUT_FILES}
    receipt["frozen_p66_fixture_sha256"] = BASE_FIXTURE_SHA256
    receipt["frozen_p86_fixture_sha256"] = INTERMEDIATE_FIXTURE_SHA256
    receipt["frozen_p87_fixture_sha256"] = P87_FIXTURE_SHA256
    receipt["frozen_p88_fixture_sha256"] = P88_FIXTURE_SHA256
    receipt["fixture_derivation_sha256"] = {
        "p66": BASE_PROJECTION_STDOUT_SHA256, "p86": INTERMEDIATE_PROJECTION_STDOUT_SHA256,
        "p87": P87_PROJECTION_STDOUT_SHA256, "p88": P88_PROJECTION_STDOUT_SHA256,
        "p89": PROJECTION_STDOUT_SHA256,
    }
    receipt["generated_hdl_sha256"] = GENERATED_PART_SHA256
    receipt["product_inverse_sha256"] = PROD_FIXTURE_SHA256[PRODUCTION_MANIFEST]
    receipt["board_derivation_sha256"] = BOARD_PROJECTION_STDOUT_SHA256
    sources_argv = [ROOT / p if isinstance(p, Path) else generated[p] for p in PARTS]
    cpp = fixture_files[CPP_NAME]
    # Compilation and simulation do not inherit any warning allowance.
    lint = step("lint", [*base, *sources_argv, "--lint-only", "--Mdir", out / "lint"], accept_stock=True)
    receipt["rejected_warning_controls"] = reject_stock_controls(check_stock, lint)
    obj = out / "obj"
    translate = [*base, *sources_argv, "--cc", "--exe", "--output-split", "0", "--Mdir", obj,
                 "-CFLAGS", "-std=c++17", cpp]
    step("translate", translate, accept_stock=True)
    phase[0] = "elaboration_manifest"
    model_files = {"classes": obj / f"V{TOP}_classes.mk", "makefile": obj / f"V{TOP}.mk",
                   "verfiles": obj / f"V{TOP}__verFiles.dat"}
    if re.findall(rb"(?m)^VM_PARALLEL_BUILDS = (.+)$", model_files["classes"].read_bytes()) != [b"0"]:
        raise GateError("parallel_or_pch_build", "generated build did not disable split/PCH compilation")
    model_hashes = fingerprints(model_files)
    model_text = model_files["verfiles"].read_bytes().decode("utf-8", errors="strict")
    bind_model = lambda text: discover(text, translate[1:], configured / "hw", checkout_rtl, generated, tool_paths)
    opened, opened_hashes = bind_model(model_text)
    receipt["verilator_command_binding"] = {
        "hdl_top": TOP, "cpp_fixture": FIXTURE_ROLE + "/" + CPP_NAME, "cpp_sha256": FIXTURE_SHA256[CPP_NAME],
        "explicit_prefix": False, "explicit_hdl_paths": len(sources_argv), "actual_opened_source_paths": len(opened),
        "ordered_hdl": [p.as_posix() if isinstance(p, Path) else p for p in PARTS],
    }
    receipt.update(verilator_input_sha256=opened_hashes, opened_input_ledger_sha256=MEASURED_OPENED_INPUT_SHA256,
                   manifest_sha256=model_hashes["verfiles"], classes_sha256=model_hashes["classes"],
                   model_makefile_sha256=model_hashes["makefile"],
                   rejected_manifest_controls=manifest_controls(bind_model, model_text))

    phase[0] = "compile_preflight"
    sample()
    cxx_cmd = shlex.quote(str(cxx))
    step("compile", [make, "-j1", "-f", f"V{TOP}.mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                     f"CXX={cxx_cmd}", f"LINK={cxx_cmd}"], cwd=obj)
    phase[0] = "compiled_model"
    if any(p.suffix in (".gch", ".pch") for p in out.rglob("*")):
        raise GateError("unexpected_pch", "focused run generated a precompiled header")
    if fingerprints(model_files) != model_hashes:
        raise GateError("changed_model", "serial build changed bound translation output")
    driver = obj / f"{cpp.stem}.d"
    driver_text = driver.read_bytes().decode("utf-8", errors="strict")
    validate_driver = lambda text: compiled_driver(text, cpp, tool_paths)
    validate_driver(driver_text)
    receipt["rejected_cpp_dependency_controls"] = rejects(validate_driver, {
        "other_cpp": driver_text.replace(str(cpp), str(cpp.parent / "different.cpp"), 1),
        "other_model_header": driver_text.replace(f"V{TOP}.h", "other_model.h", 1),
        "extra_runtime_input": driver_text + "extra.h\n",
    })
    binary = obj / f"V{TOP}"
    binary_sha, driver_sha = digest(binary), digest(driver)
    # Five separately reset simulator processes use the same compiled model.
    mode_rows = receipt["modes"]
    for mode in MODE_ORDER:
        label, argv = MODE_LOG[mode], MODE_ARGS[mode]
        if digest(binary) != binary_sha:
            raise GateError("changed_binary_between_modes", f"{mode}: exact shared simulator binary changed")
        result = counters(mode, step(label, [binary, *argv], timeout=SIM_SECONDS))
        if digest(binary) != binary_sha:
            raise GateError("changed_binary_between_modes", f"{mode}: exact shared simulator binary changed")
        log = receipt["steps"][label]
        mode_rows[mode] = {"argv": list(argv), "counts": result, "stdout_sha256": log["log_sha256"],
                           "binary_sha256": binary_sha, "steps": {"simulate": log}}
    if tuple(mode_rows) != MODE_ORDER:
        raise GateError("changed_mode_order", "all five same-binary AF4S reclaim receipts are required")
    if clean_checkout("after") != checkout_head:
        raise GateError("changed_checkout", "checkout HEAD changed while running")
    phase[0] = "postflight"
    sample()
    checked_fixture(p66_fixture, BASE_FIXTURE_SHA256, "postflight P66 board projection changed")
    checked_fixture(p86_fixture, INTERMEDIATE_FIXTURE_SHA256, "postflight P86 board C++ projection changed")
    checked_fixture(p87_fixture, P87_FIXTURE_SHA256, "postflight P87 AF4S C++ projection changed")
    checked_fixture(p88_fixture, P88_FIXTURE_SHA256, "postflight P88 MX transport C++ projection changed")
    checked_fixture(fixture, FIXTURE_SHA256, "postflight P89 reclaim C++ projection changed")
    checked_fixture(production, PROD_FIXTURE_SHA256, "postflight production HDL or inverse report changed")
    checked_fixture(board, BOARD_FIXTURE_SHA256, "postflight passive board HDL changed")
    if (fingerprints(source_paths) != sources or fingerprints(tool_paths) != tools
            or fingerprints(opened) != opened_hashes or fingerprints(config_paths) != CONFIGURED_HEADER_SHA256
            or digest(derived_manifest) != DERIVED_MANIFEST_SHA or digest(derived_file) != DERIVED_SHA
            or fingerprints(model_files) != model_hashes or digest(binary) != binary_sha or digest(driver) != driver_sha
            or any(digest(out / step_record["log"]) != step_record["log_sha256"]
                   for step_record in receipt["steps"].values())):
        raise GateError("verification_inputs_changed", "a bound source, tool, generated header, model or log changed")
    receipt.update(counts={mode: mode_rows[mode]["counts"] for mode in MODE_ORDER}, binary_sha256=binary_sha,
                   cpp_dependency_manifest_sha256=driver_sha, assertions_enabled=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path, help="New or empty evidence directory outside the checkout")
    parser.add_argument("--verilator", default="verilator", help="Project-pinned Verilator 5.050")
    parser.add_argument("--make", default="make")
    args = parser.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT):
        parser.error("--out-dir must be outside the checkout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("--out-dir must be empty")
    receipt = {
        "schema_version": 1,
        "scope": "one opt-in generated nine-client AF4S/stock RV64 pair service with modeled SECDED HBM, "
                 "qualified in five separate simulator processes using one binary. One clean stock baseline; one "
                 "matched MX WRITE failure, trusted four-write reclaim, and held newer stock successor without "
                 "reset, with actual guarded preimage reads plus the two stock LMEM witnesses; one independently "
                 "held stale tuple refused after cleanup despite stock READY; a matched initial RMW READ error "
                 "that cannot authorize cleanup; and a real cleanup B1 WRITE error with attempted mask 3 and paid "
                 "mask 1, no later writes, release or successor. Owned ranges only, preserved unrelated modeled "
                 "bytes; not default wiring, physical hardware, arbitrary format support, global isolation or rollback.",
        "mode_order": list(MODE_ORDER),
        "modes": {},
        "bound_direct_source": SEALED_DIRECT_SOURCE,
        "bound_direct_tree": SEALED_DIRECT_TREE,
        "bound_direct_stdout_sha256": SEALED_STDOUT_SHA256,
        "bound_direct_model_sha256": SEALED_DIRECT_MODEL_SHA256,
        "bound_direct_verfiles_sha256": SEALED_DIRECT_VERFILES_SHA256,
        "bound_direct_cpp_dependency_sha256": SEALED_DIRECT_CPP_DEPENDENCY_SHA256,
        "private_core_configuration": "same clock RV64, no VM, separate board I/D/DCR, independent stock LMEM/barrier worlds, one local SFU each, default L1 link latency",
        "xlen": 64,
        "assertion_flags": list(ASSERTION_ARGS),
        "storage": {
            "free_floor_bytes": FLOOR, "required_initial_free_bytes": START, "sampled_abort_bytes": ABORT,
            "artifact_cap_bytes": CAP, "sample_interval_seconds": POLL_SECONDS,
        },
        "steps": {},
    }
    phase = ["preflight"]
    try:
        verify(args, out, receipt, phase)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        code = error.code if isinstance(error, GateError) else "io_or_tool_setup_failure"
        receipt.update(outcome="fail", failure={"phase": phase[0], "code": code})
        print(f"{phase[0]}: {error}", file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    (out / "summary.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"DXA AF4S stock pair reclaim {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
