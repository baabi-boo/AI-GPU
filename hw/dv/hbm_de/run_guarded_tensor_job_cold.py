#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Source-bound configured gate for protected modeled HBM result egress and stock AXI refetch."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import runpy
import shlex
import sys

DV = Path("hw/dv/hbm_de")
TARGET = "wave16-guarded-tensor-job-cold"
EGRESS_FIXTURE = DV / "derive_p147_guarded_gzip_tmem_i32_result_export_dv.py"
JOB_FIXTURE = DV / "derive_p148_guarded_tensor_job_dv.py"
FIXTURE = DV / "derive_p149_guarded_tensor_job_cold_dv.py"
PRODUCT_PROJECTION = DV / "derive_p149_guarded_cold_source_mount.py"
WRITEBACK_FIXTURE = DV / "derive_p146_guarded_gzip_tmem_i32_writeback_dv.py"
TILE_FIXTURE = DV / "derive_p145_guarded_gzip_tmem_i8_tile_dv.py"
OLD_BOARD = DV / "tb_guarded_gzip_tmem_top.sv"
OLD_CHECKER = DV / "tb_guarded_gzip_tmem.cpp"
TILE_BOARD = "tb_guarded_gzip_tmem_i8_tile_top.sv"
TILE_CHECKER = "tb_guarded_gzip_tmem_i8_tile.cpp"
WRITEBACK_BOARD = "tb_guarded_gzip_tmem_i32_writeback_top.sv"
WRITEBACK_CHECKER = "tb_guarded_gzip_tmem_i32_writeback.cpp"
EGRESS_BOARD = "tb_guarded_gzip_tmem_i32_result_export_top.sv"
EGRESS_CHECKER = "tb_guarded_gzip_tmem_i32_result_export.cpp"
JOB_BOARD = "tb_guarded_tensor_job_top.sv"
JOB_CHECKER = "tb_guarded_tensor_job.cpp"
BOARD = "tb_guarded_tensor_job_cold_top.sv"
CHECKER = "tb_guarded_tensor_job_cold.cpp"
TOP = "tb_guarded_tensor_job_cold_top"
RTL = Path("hw/rtl")
SCOPE = Path("hw/dv/noc_coherence/sim/run_p141_clean_paired_sram_empty_way.py")
INPUT_SHA = {
    'hw/rtl/hbm3e/VX_hbm3e_guarded_boot_provisioner.sv': 'f005fd772f19b17aeb33ccb9c01a874214d3aa255c21cb0e67ab03d4146f6ba8',
    'hw/rtl/dxa/v2/VX_dxa_v2_guarded_tensor_cold_source_service.sv': 'd33048c161b60dfb2828fd6627b6397f254f5541f67fa2443659d6f553bdce14',
    'hw/rtl/dxa/v2/VX_dxa_v2_guarded_cold_source_fence.sv': '9a48d22e4db5f572502b7df877cd7bf9553517ed01a076ebab56dcb6062f69f6',
    'hw/dv/hbm_de/derive_p149_guarded_cold_source_mount.py': 'de7a35b3c0412d2df0de68a7725d19f31c48d6e175d2349db176119f19d68e87',
    'hw/dv/hbm_de/derive_p149_guarded_tensor_job_cold_dv.py': '99b508daf3aa8bc1df65fd32705a88772f6d2f10aa237cf8b398a5ec84568668',
    'hw/dv/hbm_de/derive_p148_guarded_tensor_job_dv.py': '15abf5ab6185324e6b9b859725bfdbc4d3af46bc561ee11e8500f6ac7d30673a',
    'hw/rtl/dxa/v2/VX_dxa_v2_guarded_tensor_job_top.sv': '20b409048fe326b7b525dc3d3fdc3336f2fe4f20c5ed00128d50ef0ce6150e8a',
    'hw/rtl/dxa/v2/VX_dxa_v2_guarded_tensor_job_owner.sv': 'f9d146d552e67c435d6e9d43bd5970c505c45fce34deafbb766a07364679c9ea',
    "hw/dv/hbm_de/derive_p145_guarded_gzip_tmem_i8_tile_dv.py": "6148bbb7071f0502efb46ae7d1b3d026aea8119062f922abe5ead070be8558f3",
    "hw/dv/hbm_de/derive_p146_guarded_gzip_tmem_i32_writeback_dv.py": "9f5d8d4401cfc76a5ad66f648c7ad2cd95a8aab7c1f1bf46635323e7f943e1f9",
    "hw/dv/hbm_de/derive_p147_guarded_gzip_tmem_i32_result_export_dv.py": "96413aee9b52958e77ba243f662ae98aba6e334c3ece59dc2bd16ad60bba60a5",
    "hw/dv/hbm_de/tb_guarded_gzip_tmem.cpp": "ed4e185ddfceaa80238f1c3a4da4f195c1c5fadf40fef4b77158bde4904957f9",
    "hw/dv/hbm_de/tb_guarded_gzip_tmem_top.sv": "ab8f6161e98e069ed7ef3e161e9e4acbd397eb14f8e582bfe20779a0517e9a14",
    "hw/dv/noc_coherence/sim/run_p141_clean_paired_sram_empty_way.py": "af2166e1ae28848c91a26a43e5ddea9bb3d80d8d368a55eabfd162f4f39c8c5f",
    "hw/rtl/VX_platform.vh": "0161f0a9d641fa2c562de7c429ddf4c2bcb518a437b04e5b1ad411bf1067407e",
    "hw/rtl/VX_scope.vh": "14994f4f9bb6591bf03f2e52ded64351e9859c558919a14e83fe2c72d8fd9008",
    "hw/rtl/de/VX_de_deflate_parser.sv": "fb25c85c5e7c1f9c50a919cf47d001ffa728a61314389efb936d07a555b95803",
    "hw/rtl/de/VX_de_gzip.sv": "9fef3505990934a0e34f661be1f5b92356eaa47e5b226e928925a564e0c1cffe",
    "hw/rtl/de/VX_de_gzip64_tmem_import_owner.sv": "bbc1d792af4ac30276b04c5da495f4d113a1f2bc78b43f425c301c9205387155",
    "hw/rtl/de/VX_de_gzip_readahead_record.sv": "903b7365ae2c1fce8cf909de29519e157f3a7099acac33e6911c28b3194356f3",
    "hw/rtl/de/VX_de_lz_parser.sv": "a4fa637435542e1b1516b28432d6a723c100d95d6d24fc9c4d16b12470285066",
    "hw/rtl/de/VX_de_top.sv": "bb3efb060dd2549f401b7fb19e3fe155b5a8109cc15e2765e39fa6f117cca2f3",
    "hw/rtl/dxa/v2/VX_dxa_v2_guarded_gzip_tmem_i32_result_export_top.sv": "af20d7ba35487009895443f6f3ad1269943c0c4ee13739e9aa1fbada8ace7bcd",
    "hw/rtl/dxa/v2/VX_dxa_v2_guarded_gzip_tmem_i32_writeback_top.sv": "cb7e8d69f506ab4cbf57763fea2f0c723ca9e41d3e1e1b062285c179d28cebdb",
    "hw/rtl/dxa/v2/VX_dxa_v2_guarded_gzip_tmem_top.sv": "8ce1e289cee5de720094d5e45b51179135bd888e5792ae430f47d9ade60426d2",
    "hw/rtl/dxa/v2/VX_dxa_v2_hbm_read.sv": "f8c2e83212fbce1f26ef3c9825afe9ce5dd5d94177405e5a56a5444286d77b56",
    "hw/rtl/dxa/v2/VX_dxa_v2_hbm_two_slot_frame_feed.sv": "d6031f333edf2fbc848644d81ec8b86e97144cb7945064b9bdbe8777d73bb372",
    "hw/rtl/dxa/v2/VX_dxa_v2_hbm_two_slot_read.sv": "f629f2c3aac39fc25d62b13824e994820204e00aa59186418095bab8a8087380",
    "hw/rtl/dxa/v2/VX_dxa_v2_tmem_i32_tile_writeback_owner.sv": "0fd50b21be21e46fa6d04dabf14d2b3774e4ac74ef1b323c1f1ddeb905d74704",
    "hw/rtl/dxa/v2/VX_dxa_v2_tmem_i8_tile_consumer.sv": "821dee0d1378f591556aa115e9e374b1e96bd1df6f5700ca389703c8f04381b8",
    "hw/rtl/dxa/v2/VX_dxa_v2_tmem_result_egress_owner.sv": "ae1b5f09a423dc062fda7967914bc9bc1fdcd6267c5c764c9b9bdb74a190b16b",
    "hw/rtl/dxa/v2/VX_dxa_v2_tmem_shared_ports_pkg.sv": "bfa1ede9e1cf6ba5db2c84e392da2d21dfb8fb014c5c33a58a2488c544c02e01",
    "hw/rtl/dxa/v2/VX_dxa_v2_tmem_tile_router.sv": "2f2d19c1b307e378e24ee372c5513686c3e3a77b057833e1b61e0d0baf291422",
    "hw/rtl/hbm3e/VX_hbm3e_axi.sv": "32719b8d9a1e4f7a5ca25e8d544a04fb395edd0c716580b971da5f2a89480626",
    "hw/rtl/hbm3e/VX_hbm3e_axi_guarded.sv": "d27524b37f042db21f6200e520277b6cd9f140629866c682c0c39aefdfedfab2",
    "hw/rtl/hbm3e/VX_hbm3e_axi_guarded_window_drain.sv": "48b35dd56cb67ee4fc81f8db5017df39dfda904fddc3d945cbb6067cccccb96d",
    "hw/rtl/hbm3e/VX_hbm3e_beat_guard.sv": "696abdf3ae060cb191436113caee32e16444b8f790daf19e332d9c1115ead65e",
    "hw/rtl/hbm3e/VX_hbm3e_controller.sv": "3362bed3e9e1364df63906ff096e109022154f2568e9af580cbcb8255575409b",
    "hw/rtl/hbm3e/VX_hbm3e_guarded_top.sv": "e32ab05d3e89b1b08c6190ca743fdc8f64ff43b4384ed2bc73801299f5af4226",
    "hw/rtl/hbm3e/VX_hbm3e_guarded_window_port.sv": "0deb6f377782f161d9fe3cc1bb9122cfcb0abe9945cb4c6f55196abb29569ee9",
    "hw/rtl/hbm3e/VX_hbm3e_scheduler.sv": "3c7bb748ceeaf761f43b5a192919584c612ab33e00c7825cadb9f80b14dcfa68",
    "hw/rtl/hbm3e/VX_hbm3e_secded.sv": "fd4b2a4bab1b1f502f660f3c263441c9f108ec12cb8f1c61845ec428d5bb9024",
    "hw/rtl/libs/VX_dp_ram.sv": "2708a65f9788390a1d6d52f14f5c80e5c12e24d6c2da0d5024df810b136e7c31",
    "hw/rtl/tcu/v2/VX_tcu_v2_pkg.sv": "d7365e7d0443f26dd3796a0a76db3648d015399d80c14f0e541fbef858fc568a",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_fp4_fp6_fedp_unit.sv": "fd46386aae004348ae64d325f0bc7e231753b06623971ed665803840106d7b64",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_fp4_mul_lane.sv": "47e958e614524163ff247eb8a297be40c9d99757979d994bc4e9c00babd14176",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_fp4_unpack.sv": "23164634118493d60ad22af4646de361e316f2f6691a6b163fa2455287e939fc",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_fp6_e2m3_unpack.sv": "af1323ab19cd068482b59ce57289c9a379c9bb00c161584112e238b8e2af3f87",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_fp6_e3m2_unpack.sv": "8d4c13427c5c3b0ea78cc95b546777b7995f0410245b39d1ffe8212ab2eb8d4d",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_fp6_mul_lane.sv": "101a58f188d78c6b799db952bbaaee686aa2052367ca97f8ac9ca1c860ebbc89",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_mx_block_align.sv": "db7576d003f5be64765e0998eee3c78e197afdde6dca5b4b6d1cadb63afe4a0b",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_mx_csa_tree.sv": "223c93088a3e6a75f1ac2e1cb66deabeb8253048781f47b867a59aac938b1acd",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_mx_fedp_align.sv": "95d2b3874b84e99ac6d02444ee1d8f177b234dfb2d3cea88d09a39d16280ea6b",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_mx_fp32_round.sv": "34fd53b112fe67897118244c3a561014fbea793062a153d9e1b7a32972ac5b4c",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_mx_lane_select.sv": "722173f3cdddc6a47e4e361e23f10233382d6e9e292d28f3954b39aa0ff40f5b",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_mx_lza_norm.sv": "922d6e2c047bf7b1fc75c912d88e246392d359533883c666f019bc4dc8f8d3a8",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_mx_scale_decode.sv": "989ac2d0c3ee89eaf9506f40071ea63dc44166a2248f671db3e96197cd79ef94",
    "hw/rtl/tcu/v2/array/VX_tcu_v2_acc_tile_bank.sv": "bceeef205ff5550cca962f0ad9e3dc665f05fbf27d19e28aaafec163276865b1",
    "hw/rtl/tcu/v2/array/VX_tcu_v2_array_ctrl.sv": "d12d9fc7ed4d7998776cd365679dc15c293096d6bfb6c45aa4d0a50a55dad8ad",
    "hw/rtl/tcu/v2/array/VX_tcu_v2_epilogue_act.sv": "0e38100a07ff42825f30e4730228f9520bff9806f1fc52f81f34e5cc87de93ab",
    "hw/rtl/tcu/v2/array/VX_tcu_v2_epilogue_bias.sv": "5f87b5324ebe507b60cc501200a25ef4c3375c9b8ed1ef98feedddd176b35cf0",
    "hw/rtl/tcu/v2/array/VX_tcu_v2_epilogue_cast.sv": "8c052b109f3ce909f56d21ea88aaba4c2f662707486e00ee35a277bd5ddc4437",
    "hw/rtl/tcu/v2/array/VX_tcu_v2_operand_dbuf.sv": "0cabbb13918cd2cd985da93a0c6befa2398382fe42f4859448fa408467f0378c",
    "hw/rtl/tcu/v2/array/VX_tcu_v2_operand_skew.sv": "11d4f355e308b6561278047e1f5de844c7ec31fb8ff02c1084689abf85c66e48",
    "hw/rtl/tcu/v2/array/VX_tcu_v2_output_drain.sv": "94d572d7c2245a326b9c93a642a64de1696f8bd952752fdf86f1090d0d9b99cc",
    "hw/rtl/tcu/v2/array/VX_tcu_v2_pe.sv": "efdd411f9eb99037faf7886a37abd180850eaec6a5284d6aa055681637674439",
    "hw/rtl/tcu/v2/array/VX_tcu_v2_pe_row.sv": "36d7a2c7c7f4de442cdda7f6eb4b30642dc4ff82a0beca9ce4f841a0ec15ad12",
    "hw/rtl/tcu/v2/array/VX_tcu_v2_scale_broadcast.sv": "34d25aecad8e5b2c2633acf28d5c9474e767519d1ea17f32467e62a30481c62f",
    "hw/rtl/tcu/v2/array/VX_tcu_v2_systolic_top.sv": "52c4b4b1ce66a3ed4db76a0f5a6fcfd225d38b763a823eecb38cea6169ac3ebe",
    "hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_bf16_fp16_unpack.sv": "a73b052097fac2c673fc80498df0253ef7a61b6a137001592ac1e7ca53743a02",
    "hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_fp32_acc_norm.sv": "6ecdca2e80d9b3cabf46cf5c62a0cc66daa40a47796c328ec4d0da821163a7ac",
    "hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_fp8_bf16_fedp_unit.sv": "60b128e04e17b1723af613d7cb992ba47b862b5c2119683591a2fb80f859d29a",
    "hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_fp8_bf16_mul_bank.sv": "7b4ac2aacedd1682b737fc3d435dc9c1067121b324f99677fc352e009a753137",
    "hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_fp8_csa_reduce.sv": "296e6a89ecd18e91d1aef4f45f433002354c578e13da0b083ae7c718aa9941a1",
    "hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_fp8_e4m3_unpack.sv": "4e77b781c4baf4c05f70398fc53c53a29c648932d775effb44877f2a2d0951c4",
    "hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_fp8_e5m2_unpack.sv": "32a314655122a2d756c99572c0b550dbe5fa8316e75bc8cd72f26ed0b578e38a",
    "hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_fp8_fedp_align.sv": "7bcbb1a414c9d0a5944e89b21ac92d63d49956d30c68864c9f427c0ec1e08cbb",
    "hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_fp8_mx_scale_unit.sv": "70fedff1da34c63dcafe812a657950b41412c1fdb8508ca0a3636a1d48cd353e",
    "hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_fp_exception_unit.sv": "2c77b9c02ce5c22ff2595ffa86184fd163190da88b102043ae619ae014a51441",
    "hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_int8_dot_acc.sv": "469e56fed6c25342b7c5e39cb6897bb12822e0656fea1ab1ff673df585005ae8",
    "hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_tf32_int8_unpack.sv": "941677689db29df075e6d9e69e5700b7617c88a180d4f55ccad7c696a85a4d77",
    "hw/rtl/tmem/VX_tmem_pkg.sv": "daf62858cabaa954b31ff0d80a12205942262e6054321c7d45935457225af351",
    "hw/rtl/tmem/VX_tmem_top.sv": "b6e706acfc06271d1ca46b11119653f26eab957fd7bdfbd244e9d0d265688686",
    "hw/rtl/tmem/banks/VX_tmem_bank_array.sv": "fdc20429e3dbd820ed7f7e3bce00afbda334570c3f0a06e79d3199eb5983196c",
    "hw/rtl/tmem/banks/VX_tmem_bank_conflict.sv": "5793f93c55812e5b1e70d8e502790f631845126a5a228e6ad1d80221c7c76fd1",
    "hw/rtl/tmem/banks/VX_tmem_bank_power_ctrl.sv": "8598c6b24c4c9119cc6d1ebf6a679723a3e3578f1d38cdaa89f84b9d555bea57",
    "hw/rtl/tmem/banks/VX_tmem_ecc_dec.sv": "5db9deab95385885651ff7d1cf4d6b1b41b6ffd7244d93f8d2520cd4910329aa",
    "hw/rtl/tmem/banks/VX_tmem_ecc_enc.sv": "4bc4d09ff56804666b0f436979f12afecfc30f2c0e85219efc191c5a7b13862a",
    "hw/rtl/tmem/banks/VX_tmem_ecc_scrubber.sv": "73dcfa6da9e1598345f36179b438693887a1e0f40c153d65a7a8b763a09d4221",
    "hw/rtl/tmem/banks/VX_tmem_rd_xbar.sv": "0841e07ee174b8b1c60e980ed2ec3bc048d9224c26e97ca7650b46c9db0907e6",
    "hw/rtl/tmem/banks/VX_tmem_rw_bypass.sv": "085a3fe29ae6a702a9576cdf59e434ed403a5b574136178c4aeb5e4e2d5796a8",
    "hw/rtl/tmem/banks/VX_tmem_sram_bank.sv": "c9258611d58374d72e0e37102601379254dd60c3fee3550c5dae5b03b5f6728f",
    "hw/rtl/tmem/banks/VX_tmem_swizzle_addr.sv": "0643a282a7eddf684ead2735ddd68e81dea15dd52cacae795633ff7840840a75",
    "hw/rtl/tmem/banks/VX_tmem_wr_xbar.sv": "de115a3a190bae5df3835d00659c6ba75c6699b6a6ca96c6203deb2855bd01c4",
    "hw/rtl/tmem/ctrl/VX_tmem_allocator.sv": "13256dc6cfcfbd4286ad5a7a959db2072a74a644616c44b584c4769b5c019ee9",
    "hw/rtl/tmem/ctrl/VX_tmem_arbiter.sv": "81e24586def39cdc07336b26be6f29258b728a86d0471690b9e5a23061a8acd0",
    "hw/rtl/tmem/ctrl/VX_tmem_bounds_chk.sv": "2c9504ff37685ab0b8fa91db371b43bff13d721e07ba4299e38fee588bc7e766",
    "hw/rtl/tmem/ctrl/VX_tmem_hazard_unit.sv": "552ad0fed2f7ad6a2e2bd28e16da542730b8af64f8d338467315ee5af9f834f4",
    "hw/rtl/tmem/ctrl/VX_tmem_layout_xform.sv": "5de5956a874402f84a0d403e8710002c0589a18f586e9741c54aced0d20ad358",
    "hw/rtl/tmem/ctrl/VX_tmem_ld_engine.sv": "3b6e86f80ad828af7fad32fbe30e68ef175b1236a52c888a94ceb66055923482",
    "hw/rtl/tmem/ctrl/VX_tmem_mma_feeder.sv": "9ca423f7060373a32bac7827db16beb9294c5ee4503e175db0fe2cb5132b248c",
    "hw/rtl/tmem/ctrl/VX_tmem_perf_mon.sv": "15946052c59756bc1fa2f0114e4e08bf3634e30d8cda6b38488865bebf5087af",
    "hw/rtl/tmem/ctrl/VX_tmem_st_engine.sv": "bbd29be63aea91e3444bda3593bfbecd2b2d9e1866219620c1ee7399695e2bfe",
    "hw/rtl/tmem/ctrl/VX_tmem_wait_barrier.sv": "346b0be91c72c0976c8986ce4006118cc760188bf33617efcfcfd09a15338ba9",
    "hw/unittest/verilator.vlt.in": "fc877bfb369afbe82da6d6e6eeee6389d55a74d262da32bd1522d3c508a397a2"
}
NATIVE_SHA = {
    "mounted": "0fcaeaecf571fcb7eb514ccc7197fccfa12b9b28bcaba84244d6152e44c9b4f9",
    "boot_read_media_error": "8bb5a80d8e0b905f2c2a9d52447ac6c1d3144dfb9a0cb702c1a3874dc7ac8cd2"
}
ORDERED = [
    "hw/rtl/tcu/v2/VX_tcu_v2_pkg.sv",
    "hw/rtl/tmem/VX_tmem_pkg.sv",
    "hw/rtl/libs/VX_dp_ram.sv",
    "hw/rtl/tmem/banks/VX_tmem_swizzle_addr.sv",
    "hw/rtl/tmem/banks/VX_tmem_ecc_enc.sv",
    "hw/rtl/tmem/banks/VX_tmem_ecc_dec.sv",
    "hw/rtl/tmem/banks/VX_tmem_bank_power_ctrl.sv",
    "hw/rtl/tmem/banks/VX_tmem_sram_bank.sv",
    "hw/rtl/tmem/banks/VX_tmem_bank_conflict.sv",
    "hw/rtl/tmem/banks/VX_tmem_rd_xbar.sv",
    "hw/rtl/tmem/banks/VX_tmem_wr_xbar.sv",
    "hw/rtl/tmem/banks/VX_tmem_rw_bypass.sv",
    "hw/rtl/tmem/banks/VX_tmem_ecc_scrubber.sv",
    "hw/rtl/tmem/banks/VX_tmem_bank_array.sv",
    "hw/rtl/tmem/ctrl/VX_tmem_allocator.sv",
    "hw/rtl/tmem/ctrl/VX_tmem_bounds_chk.sv",
    "hw/rtl/tmem/ctrl/VX_tmem_hazard_unit.sv",
    "hw/rtl/tmem/ctrl/VX_tmem_arbiter.sv",
    "hw/rtl/tmem/ctrl/VX_tmem_ld_engine.sv",
    "hw/rtl/tmem/ctrl/VX_tmem_st_engine.sv",
    "hw/rtl/tmem/ctrl/VX_tmem_mma_feeder.sv",
    "hw/rtl/tmem/ctrl/VX_tmem_layout_xform.sv",
    "hw/rtl/tmem/ctrl/VX_tmem_wait_barrier.sv",
    "hw/rtl/tmem/ctrl/VX_tmem_perf_mon.sv",
    "hw/rtl/tmem/VX_tmem_top.sv",
    "hw/rtl/hbm3e/VX_hbm3e_scheduler.sv",
    "hw/rtl/hbm3e/VX_hbm3e_secded.sv",
    "hw/rtl/hbm3e/VX_hbm3e_controller.sv",
    "hw/rtl/hbm3e/VX_hbm3e_beat_guard.sv",
    "hw/rtl/hbm3e/VX_hbm3e_guarded_top.sv",
    "hw/rtl/dxa/v2/VX_dxa_v2_hbm_read.sv",
    "hw/rtl/dxa/v2/VX_dxa_v2_hbm_two_slot_read.sv",
    "hw/rtl/dxa/v2/VX_dxa_v2_hbm_two_slot_frame_feed.sv",
    "hw/rtl/de/VX_de_lz_parser.sv",
    "hw/rtl/de/VX_de_deflate_parser.sv",
    "hw/rtl/de/VX_de_top.sv",
    "hw/rtl/de/VX_de_gzip.sv",
    "hw/rtl/de/VX_de_gzip_readahead_record.sv",
    "hw/rtl/de/VX_de_gzip64_tmem_import_owner.sv",
    "hw/rtl/dxa/v2/VX_dxa_v2_guarded_gzip_tmem_top.sv",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_fp4_unpack.sv",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_fp6_e2m3_unpack.sv",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_fp6_e3m2_unpack.sv",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_mx_scale_decode.sv",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_mx_block_align.sv",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_fp4_mul_lane.sv",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_fp6_mul_lane.sv",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_mx_lane_select.sv",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_mx_fedp_align.sv",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_mx_csa_tree.sv",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_mx_lza_norm.sv",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_mx_fp32_round.sv",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_fp4_fp6_fedp_unit.sv",
    "hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_fp8_e4m3_unpack.sv",
    "hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_fp8_e5m2_unpack.sv",
    "hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_bf16_fp16_unpack.sv",
    "hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_tf32_int8_unpack.sv",
    "hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_fp8_bf16_mul_bank.sv",
    "hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_fp8_mx_scale_unit.sv",
    "hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_fp8_fedp_align.sv",
    "hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_fp8_csa_reduce.sv",
    "hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_fp32_acc_norm.sv",
    "hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_int8_dot_acc.sv",
    "hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_fp_exception_unit.sv",
    "hw/rtl/tcu/v2/fp8_bf16/VX_tcu_v2_fp8_bf16_fedp_unit.sv",
    "hw/rtl/tcu/v2/array/VX_tcu_v2_operand_dbuf.sv",
    "hw/rtl/tcu/v2/array/VX_tcu_v2_scale_broadcast.sv",
    "hw/rtl/tcu/v2/array/VX_tcu_v2_operand_skew.sv",
    "hw/rtl/tcu/v2/array/VX_tcu_v2_pe.sv",
    "hw/rtl/tcu/v2/array/VX_tcu_v2_pe_row.sv",
    "hw/rtl/tcu/v2/array/VX_tcu_v2_acc_tile_bank.sv",
    "hw/rtl/tcu/v2/array/VX_tcu_v2_output_drain.sv",
    "hw/rtl/tcu/v2/array/VX_tcu_v2_epilogue_bias.sv",
    "hw/rtl/tcu/v2/array/VX_tcu_v2_epilogue_act.sv",
    "hw/rtl/tcu/v2/array/VX_tcu_v2_epilogue_cast.sv",
    "hw/rtl/tcu/v2/array/VX_tcu_v2_array_ctrl.sv",
    "hw/rtl/tcu/v2/array/VX_tcu_v2_systolic_top.sv",
    "hw/rtl/dxa/v2/VX_dxa_v2_tmem_i8_tile_consumer.sv",
    "hw/rtl/dxa/v2/VX_dxa_v2_tmem_shared_ports_pkg.sv",
    "hw/rtl/dxa/v2/VX_dxa_v2_tmem_tile_router.sv",
    "hw/rtl/dxa/v2/VX_dxa_v2_tmem_i32_tile_writeback_owner.sv",
    "hw/rtl/dxa/v2/VX_dxa_v2_guarded_gzip_tmem_i32_writeback_top.sv",
    "hw/rtl/hbm3e/VX_hbm3e_axi.sv",
    "hw/rtl/hbm3e/VX_hbm3e_axi_guarded.sv",
    "hw/rtl/hbm3e/VX_hbm3e_guarded_window_port.sv",
    "hw/rtl/hbm3e/VX_hbm3e_axi_guarded_window_drain.sv",
    "hw/rtl/dxa/v2/VX_dxa_v2_tmem_result_egress_owner.sv",
    "@VX_dxa_v2_guarded_gzip_tmem_i32_result_export_cold_path.sv",
    "hw/rtl/dxa/v2/VX_dxa_v2_guarded_tensor_job_owner.sv",
    "@VX_dxa_v2_guarded_tensor_job_cold_top.sv",
    "hw/rtl/hbm3e/VX_hbm3e_guarded_boot_provisioner.sv",
    "hw/rtl/dxa/v2/VX_dxa_v2_guarded_cold_source_fence.sv",
    "hw/rtl/dxa/v2/VX_dxa_v2_guarded_tensor_cold_source_service.sv",
    "@tb_guarded_tensor_job_cold_top.sv"
]
IMPLICIT = ['hw/rtl/VX_platform.vh', 'hw/rtl/VX_scope.vh', 'hw/unittest/verilator.vlt.in']
GENERATED = {
    "tb_guarded_tensor_job_cold_top.sv": "e00a82a98ea65cea4cec2398d2a4cd147f2d3573309d59cbed4efb1890416c3d",
    "tb_guarded_tensor_job_cold.cpp": "a7eaeafa907f31abd2a25fb720f906d18aa9e3c71bc78c3a23e8f9e21a3dcb8b"
}
PRODUCT_VIEWS = {
    "VX_dxa_v2_guarded_tensor_job_cold_top.sv": "77a771d7a425a9298fb8c0bab8c9647a235fb59145325eece4e32ccd09d17273",
    "VX_dxa_v2_guarded_gzip_tmem_i32_result_export_cold_path.sv": "9bcdd15caf7cdf2f3eec5c1442a964bc8bb99fcef3aadb74c22ced3b0388659e"
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checked_reads(manifest, cwd, command, expected):
    rows = manifest.read_text().splitlines()
    recorded = [shlex.split(row) for row in rows if row.startswith("C ")]
    require(len(recorded) == 1 and len(recorded[0]) == 2
            and shlex.split(recorded[0][1]) == [str(x) for x in command[1:]],
            "actual recorded frontend invocation differs")
    found = {}
    for row in rows:
        if row.startswith("S "):
            path = (cwd / shlex.split(row)[-1]).resolve(strict=True)
            require(path not in found and path.is_file(), "duplicate or unbindable recorded input")
            found[path] = digest(path)
    require(found == expected, "actual input role or byte hash changed")
    return {str(p): sha for p, sha in sorted(found.items())}


def counters(raw, case):
    prefix = b"PASS guarded_tensor_job_cold_" + case.encode()
    match = re.fullmatch(re.escape(prefix) + rb"((?: [a-z0-9_]+=-?\d+)+)\n", raw)
    require(match is not None, f"invalid {case} native transcript")
    fields = re.findall(rb" ([a-z0-9_]+)=(-?\d+)", match[1])
    values = {k.decode(): int(v) for k, v in fields}
    require(len(fields) == len(values)
            and hashlib.sha256(raw).hexdigest() == NATIVE_SHA[case],
            f"{case} native counts or exact transcript changed")
    return values


def run(args):
    source = Path(args.source_root)
    require(source.is_absolute() and source.resolve(strict=True) == source, "unbound source root")
    require(digest(source / SCOPE) == INPUT_SHA[SCOPE.as_posix()], "runner base changed")
    helpers = runpy.run_path(str(source / SCOPE))
    identity = helpers["root_path"]
    source, build, out = (identity(x, directory=True) for x in (source, args.build_root, args.out_dir))
    ver = identity(args.verilator)
    kit = identity(args.verilator_root, directory=True)
    require(out.is_relative_to(build) and out != build and not build.is_relative_to(source)
            and out.parent.name == TARGET and not any(out.iterdir()),
            "need fresh configured out-of-tree output")
    config = (build / "config.mk").read_text()
    require(re.search(r"^PROFILE\s*[:?+]?=\s*aigpu-b2-tile\s*$", config, re.M)
            and re.search(r"^XLEN\s*[:?+]?=\s*64\s*$", config, re.M)
            and (build / "hw/VX_config.vh").is_file() and (build / "hw/VX_types.vh").is_file(),
            "requires a generated aigpu-b2-tile XLEN=64 configuration")
    pins = {identity(source / path): sha for path, sha in INPUT_SHA.items()}
    tool = {
        identity(ver.parent / "verilator_bin"): helpers["TOOL_FILES"]["bin/verilator_bin"],
        identity(kit / "include/verilated_std.sv"): helpers["TOOL_FILES"]["share/verilator/include/verilated_std.sv"],
        identity(kit / "include/verilated_std_waiver.vlt"): helpers["TOOL_FILES"]["share/verilator/include/verilated_std_waiver.vlt"],
    }
    release_inputs = {**pins, **tool, ver: helpers["TOOL_FILES"]["bin/verilator"]}
    require(all(digest(p) == h for p, h in release_inputs.items()), "source/tool pin changed")
    compiler = "/usr/bin/g++"
    make = "/usr/bin/make"
    require(all(digest(Path(p)) == h for p, h in helpers["NATIVE_EXECUTABLES"].items()), "native executable changed")
    for role in ("verilated.cpp", "verilated_threads.cpp"):
        p = identity(kit / "include" / role)
        require(digest(p) == helpers["TOOL_FILES"][f"share/verilator/include/{role}"], "native runtime changed")
    temp = out / "tmp"
    temp.mkdir()
    env = {k: os.environ[k] for k in ("PATH", "HOME") if k in os.environ}
    env.update(CCACHE_DISABLE="1", LC_ALL="C", PYTHONDONTWRITEBYTECODE="1",
               TMPDIR=str(temp), VERILATOR_ROOT=str(kit))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    scope = helpers["ScopedRun"](out, env)
    text = scope.exec("verilator-version", [ver, "--version"], out)
    require(re.match(rb"Verilator 5\.050(?:\s|$)", text), "unexpected Verilator version")
    def project(label, script, board, checker, dest):
        receipt = json.loads(scope.exec(label, [sys.executable, "-I", "-S", "-B", source / script,
                             "--board-source", board, "--cpp-source", checker,
                             "--out-dir", dest], out))
        require(receipt["inverse_verified"], f"{label} fixture did not invert")
        return receipt

    tile = out / "tile-fixture"
    tile_receipt = project("project-tile-fixture", TILE_FIXTURE, source / OLD_BOARD, source / OLD_CHECKER, tile)
    wb = out / "writeback-fixture"
    wb_receipt = project("project-writeback-fixture", WRITEBACK_FIXTURE, tile / TILE_BOARD, tile / TILE_CHECKER, wb)
    egress = out / "egress-fixture"
    egress_receipt = project("project-egress-fixture", EGRESS_FIXTURE, wb / WRITEBACK_BOARD, wb / WRITEBACK_CHECKER, egress)
    job = out / "job-fixture"
    job_receipt = project("project-job-fixture", JOB_FIXTURE, egress / EGRESS_BOARD, egress / EGRESS_CHECKER, job)
    generated = out / "generated"
    fixture = project("generate-exact-fixture", FIXTURE, job / JOB_BOARD, job / JOB_CHECKER, generated)
    views = out / "product-views"
    product = json.loads(scope.exec("project-cold-product", [sys.executable, "-I", "-S", "-B",
        source / PRODUCT_PROJECTION, "--tensor-job-source",
        source / "hw/rtl/dxa/v2/VX_dxa_v2_guarded_tensor_job_top.sv", "--result-export-source",
        source / "hw/rtl/dxa/v2/VX_dxa_v2_guarded_gzip_tmem_i32_result_export_top.sv",
        "--out-dir", views], out))
    require(product["inverse_verified"] and {p: digest(views / p) for p in PRODUCT_VIEWS} == PRODUCT_VIEWS,
            "two frozen product inverse views did not match")
    require({p: digest(generated / p) for p in GENERATED} == GENERATED, "derived fixture identity changed")
    def ordered_path(p):
        if not p.startswith("@"):
            return source / p
        leaf = p[1:]
        return (views if leaf in PRODUCT_VIEWS else generated) / leaf
    ordered = [ordered_path(p) for p in ORDERED]
    implicit = [source / p for p in IMPLICIT]
    bound = {p: pins.get(p, (GENERATED | PRODUCT_VIEWS).get(p.name)) for p in (*ordered, *implicit)} | tool
    checker = generated / CHECKER
    result = {}
    for mode in ("normal",):
        folder = out / mode
        folder.mkdir()
        obj = folder / "obj"
        rtl = source / RTL
        vlt = source / "hw/unittest/verilator.vlt.in"
        include = (build / "hw", rtl, rtl / "libs", rtl / "tmem", rtl / "tcu/v2")
        translate = [ver, "--cc", "--assert", "--language", "1800-2012",
                     "--x-initial", "unique", "--x-assign", "unique", "-Wall",
                     "-DASSERTIONS", "-DSIMULATION", "-DVX_CFG_XLEN=64", "-DVX_CFG_XLEN_64",
                     *("-I" + str(p) for p in include), vlt, "--Mdir", obj,
                     "--top-module", TOP, "--output-split", "20000", *ordered]
        raw = scope.exec(f"{mode}-translate", translate, folder, maximum=120)
        require(not re.search(rb"(?im)^\s*%(?:warning|error)", raw), "strict frontend diagnostic")
        model = "V" + TOP
        reads = checked_reads(obj / (model + "__verFiles.dat"), folder, translate, bound)
        require(len(reads) == 100, "wrong mounted input count")
        (folder / "recorded-inputs.json").write_text(json.dumps(reads, indent=2) + "\n")
        scope.exec(f"{mode}-compile-driver", [compiler, "-std=c++17", "-O0", "-Wall", "-Wextra", "-Werror",
                   "-I" + str(obj), "-isystem", kit / "include", "-isystem", kit / "include/vltstd",
                   "-c", checker, "-o", "driver.o"], folder)
        scope.exec(f"{mode}-compile-rtl", [make, "-C", obj, "-j2", "-f", model + ".mk",
                   "VM_PARALLEL_BUILDS=0", "OBJCACHE=", "CXX=" + compiler, "LINK=" + compiler,
                   "OPT_FAST=-O0", "OPT_SLOW=-O0"], folder, maximum=300)
        exe = folder / model
        scope.exec(f"{mode}-link", [compiler, "driver.o", obj / (model + "__ALL.a"), obj / "libverilated.a",
                   "-pthread", "-lpthread", "-latomic", "-o", exe], folder)
        outcomes = {}
        chosen = (("mounted", ()), ("boot_read_media_error", ("--boot-read-media-error",)))
        for case, argv in chosen:
            outcomes[case] = counters(scope.exec(case, [exe, *argv], folder), case)
        require(all(digest(p) == sha for p, sha in bound.items()), "mounted inputs changed after run")
        elf = digest(exe)
        archive = helpers["archive_phase"](scope, mode)
        ledger = json.loads((out / f"{mode}.archive-sha256.json").read_bytes())
        require(ledger.get(exe.name) == elf and digest(exe) == elf, "native executable custody changed")
        # Every archived member already passed independent streaming readback
        # in archive_phase. Reclaim only this duplicate after that proof.
        exe.unlink()
        result[mode] = {"actual_frontend_roles": len(reads),
                        "frontend_manifest_sha256": digest(folder / "recorded-inputs.json"),
                        "native_archive_member": exe.name, "native_elf_sha256": elf,
                        "outcomes": outcomes, **archive}
    require(all(digest(p) == h for p, h in release_inputs.items()), "final source provenance changed")
    require({p: digest(generated / p) for p in GENERATED} == GENERATED, "derived fixture bytes changed during execution")
    require({p: digest(views / p) for p in PRODUCT_VIEWS} == PRODUCT_VIEWS, "projected product changed")
    summary = {"outcome": "pass", "scope": "three cold source beats written and independently verified through one real guarded model before a paid handoff to the unchanged job",
               "proofs": result, "fixture_receipt": fixture, "product_projection_receipt": product, "job_fixture_receipt": job_receipt, "egress_fixture_receipt": egress_receipt, "writeback_fixture_receipt": wb_receipt, "tile_fixture_receipt": tile_receipt, "minimum_free_bytes": scope.min_free, "peak_output_bytes": scope.peak}
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source-root", "build-root", "out-dir", "verilator", "verilator-root"):
        parser.add_argument("--" + name, required=True)
    try:
        run(parser.parse_args())
    except (OSError, RuntimeError, ValueError) as error:
        sys.exit(f"P149 mounted gate: {error}")


if __name__ == "__main__":
    main()
