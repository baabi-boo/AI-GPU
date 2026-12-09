#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Replay exact stock-banked protected descriptor provisioning and acquisition."""
import argparse
from hashlib import file_digest,sha256
import json
import os
from pathlib import Path
import re
import resource
import runpy
import shlex
import sys

DV=Path("hw/dv/hbm_de")
R=Path("hw/rtl")
PRIOR=DV/"run_p158_tmem_i8_kpair.py"
STOCK=DV/"run_dxa_v2_guarded_descriptor_service.py"
SCOPE=Path("hw/dv/noc_coherence/sim/run_p141_clean_paired_sram_empty_way.py")
TOOLS=DV/"test_dxa_v2_cta_lmem_bridge.py"
BOARD=DV/"tb_dxa_v2_guarded_descriptor_service_top.sv"
DRIVER=DV/"tb_dxa_v2_guarded_descriptor_service.cpp"
PREV_BOARD=DV/"derive_p163_descriptor_queue_board.py"
PREV_DRIVER=DV/"derive_p163_descriptor_queue_driver.py"
MID_BOARD=DV/"derive_p164_descriptor_host_ingress_board.py"
MID_DRIVER=DV/"derive_p164_descriptor_host_ingress_driver.py"
PROJ_BOARD=DV/"derive_p165_banked_descriptor_queue_board.py"
PROJ_DRIVER=DV/"derive_p165_banked_descriptor_queue_driver.py"
PKG=R/"dxa/v2/VX_dxa_v2_b2_descriptor_queue_pkg.sv"
TOP="tb_p165_banked_descriptor_queue_top"
MODEL="V"+TOP

# Filled from the pinned unopened candidate plus an actual independent open
# ledger, split build, and the real mounted processes; no default fixture expected.
EVIDENCE={'raw': {'normal': '0e1788bbc77ca8873469a16611c7472871cebd1e561f32a00878492d34d08b45', 'seed-media': '31c7d6f2412f1708d25a28dc15cb883f46779581f8da4ae38b94536b8a56aaac', 'read-media': 'b3980ed263cd8cbb2bc898c51a0e4505335bbe83587aee8b041bbe9ccc906c7f'}, 'board': '65f0456a19086e3404bd46c762ce1da51b72a6a1811358c334d3130b38408519', 'driver': '8a77c886112958476ec49600a0cd92dc4db073fe3a29f255a845d72b6031c596', 'header': 'c4611eace7cdf2dd8b5730018c2ca1e68c3576eb2c6b7a7cb3dfcb542a118c45', 'split': '115b56b887fee8c43437fd560b8e12e1c80995348d43deade7bb66723bd362c4', 'runtime': '6a314dce780bb6e8686981ae5a0c597c3cca685f9c4296cd040c52ab262c1def', 'dependencies': 'f207a0fdc8ab6ff072e9d9071c688e88e5d497d8ae3275485303db658dbdbe0c'}
PINNED_SOURCE={'Makefile.in': 'b6d6b1746e3ab3af721c42fcb77891bf2899ef0e3c48b170de5ee8a5c9328b4f', 'ci/gen_config.py': 'b710a1b80c89d327adf079e61aec9f5d4f950d89342b633b6b00871e50abe165', 'configure': '645cdad95c31a959a36c795c37b2b7e4c0202f19c53093aa9067cda3ef23a0be', 'hw/dv/hbm_de/derive_p163_descriptor_queue_board.py': '2d28567e231bdb69923d0ace8293464697a11b9c4b1ec06976dd36d4c4a8329c', 'hw/dv/hbm_de/derive_p163_descriptor_queue_driver.py': '203d147faba303728a0d4f6cf8dc93384e12b7da47a8d08b6b3b750a47472881', 'hw/dv/hbm_de/derive_p164_descriptor_host_ingress_board.py': 'e66dffdfd8aba01ebb86e680312b4df225c3143b90e3ec805ecc40f94c4abfce', 'hw/dv/hbm_de/derive_p164_descriptor_host_ingress_driver.py': 'a73a499e85db7e2e3d9595beb07bd636e44d7cb00f70518cff3606c5f5444b6d', 'hw/dv/hbm_de/derive_p165_banked_descriptor_queue_board.py': '987f9ec29b70e41a8f078dfc618ca65f1a30187b0f24bba707e47bce5b60bd31', 'hw/dv/hbm_de/derive_p165_banked_descriptor_queue_driver.py': 'bc124b74413a33ccf79fa9627788f56c5bdb01cdc8a9b06750697526256625ed', 'hw/dv/hbm_de/run_dxa_v2_guarded_descriptor_service.py': 'd11691a3e5f8ad597d11b1ef31d5ab18138eb6334e8d4e988cc92c41d2a77dfd', 'hw/dv/hbm_de/run_p158_tmem_i8_kpair.py': 'ec58eddd8a24ea90a0312a1e8b8706e83857acf1964cdd6aff57e48d5a833e61', 'hw/dv/hbm_de/tb_dxa_v2_guarded_descriptor_service.cpp': 'caf0b216e368020f437eb182c7b488f76c950cbaceeccfb1f889d0944376af8d', 'hw/dv/hbm_de/tb_dxa_v2_guarded_descriptor_service_top.sv': '8c5f09922d6008c80252622cf3a094327f21301b00e553a80c7e426d1b2762ac', 'hw/dv/hbm_de/tb_p165_descriptor_media_seed_owner.sv': '2def5d1e75978d2da376c0c1c8b031123734d2641a270464bfc6c0ddb22a7450', 'hw/dv/hbm_de/test_dxa_v2_cta_lmem_bridge.py': '0075a96845651586c0a7be245f5fd49451d2407db8de33cc0d68e1c22d2a1e52', 'hw/dv/noc_coherence/sim/run_p141_clean_paired_sram_empty_way.py': 'af2166e1ae28848c91a26a43e5ddea9bb3d80d8d368a55eabfd162f4f39c8c5f', 'hw/rtl/VX_define.vh': '15b07896d0efee1253a969efa4444cd9d2159b107cc4149258ce37a08c39e0bd', 'hw/rtl/VX_gpu_pkg.sv': 'b6e26da12236279ca4c3a3b158df149045ad3b4cb93ea5facb21f1a4e019d202', 'hw/rtl/VX_platform.vh': '0161f0a9d641fa2c562de7c429ddf4c2bcb518a437b04e5b1ad411bf1067407e', 'hw/rtl/VX_scope.vh': '14994f4f9bb6591bf03f2e52ded64351e9859c558919a14e83fe2c72d8fd9008', 'hw/rtl/cp/VX_cp_axil_regfile.sv': '329692f1057b9e62e3f714290a79e012cf0c00e0bc006e1ea6979d854667e8c3', 'hw/rtl/cp/VX_cp_axil_s_if.sv': '54a57d2203801818c3d5651457c40bb939944a8922d32ac652d6203c8ea5fc3d', 'hw/rtl/cp/VX_cp_completion.sv': 'ac98bdd3532592078065a0e5d976e4626afffb5a9b54a59e03ebced8cf53fb17', 'hw/rtl/cp/VX_cp_pkg.sv': '21d5be8df5ec62034bce5eaf6975a43aa2c85cbc5f4676fba36cfae8075274b0', 'hw/rtl/cp_b2/VX_cp_b2_completion_observer.sv': '395c042dc23dc75a5f2ce127190d50a10cb62d7fc9bc064942c5ec531bcb12cd', 'hw/rtl/de/VX_de_deflate_parser.sv': 'fb25c85c5e7c1f9c50a919cf47d001ffa728a61314389efb936d07a555b95803', 'hw/rtl/de/VX_de_lz_parser.sv': 'a4fa637435542e1b1516b28432d6a723c100d95d6d24fc9c4d16b12470285066', 'hw/rtl/de/VX_de_top.sv': 'bb3efb060dd2549f401b7fb19e3fe155b5a8109cc15e2765e39fa6f117cca2f3', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_banked_descriptor_queue.sv': 'c472a527f03e0904d787b82074c112d956090babc52cda919571cdb91992e631', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_descriptor_axi_reader.sv': '515868318765f8f143baf1d27b59432febd4f65d67233aa5ece9cd54d61d7e6c', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_descriptor_host_ingress.sv': '770c64e800d595f7078687fa900d501da240c54a345677a164d053b200f5309e', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_descriptor_host_owner.sv': '61e21d80cd5b209103c03e53b341459bf2b65c381716ab9b07a844bf5958e2b4', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_descriptor_media_seed_owner.sv': 'ab5adc1c7044825540edf5fa77e40f465571cbd289fa886d93a9aa15e222da90', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_descriptor_queue_pkg.sv': 'f5e59758f67b9b90a5c65ccb8ff6676f42b66007826c5c145c566c0153035cb1', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_descriptor_stage_owner.sv': '156f080cc4a21397e752c200cd81741efdd96bdc695c0e462e9eb1478ffbddae', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_guarded_descriptor_queue.sv': 'ca93f762bddfac5eda13df564f1ca57b8936ee2e2e1da7fe79314457c5ab7fea', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_host_descriptor_queue.sv': 'ba13a5646f01a08aab9aaf3f569762d26ca4476e73805b037d4c33ff14395257', 'hw/rtl/dxa/v2/VX_dxa_v2_completion_receiver.sv': '3ecccad7d72e4629605348a79affdfddc56bf0221ec1e3f9767c243ecf5c119b', 'hw/rtl/dxa/v2/VX_dxa_v2_cta_completion_dispatch.sv': '0a4cfa7f03313af8c7e8c2ac63859a02c83112ac4ea821f2eb06a7df0a6aa0a1', 'hw/rtl/dxa/v2/VX_dxa_v2_cta_lmem_bridge.sv': '5b1fee0925cae4408016b1a0fda795a1856d3642a2291d113c8c2f72ed77cf62', 'hw/rtl/dxa/v2/VX_dxa_v2_de_feed.sv': '6e0064684163ac0db96db365c7dd56f3bc03a8dd7bd21e8b9db10f6699ca178a', 'hw/rtl/dxa/v2/VX_dxa_v2_engine.sv': '27c7efb6fd9bbe9d25b6b6dd95ec72fdb62fa02ad25e369918f1157bc69f9c59', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_cta_service.sv': '89fb1b5fea4a79da728e137db7210f72162e27a507224b62076d889e49e8cb5a', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_descriptor_fetch.sv': '307da177338e72a2e75bf2a88fcad8731379538c7ee56b2221cd1cd42e3e7bd3', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_descriptor_publish.sv': '8e855bd87c98fe1d05628635ccce4c7be417196e4a37f3a0809c43ddb13f6020', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_descriptor_service.sv': '38e33aa92f18be6cade6dd4cd452f86a217f6153abd4ca98203672807746275e', 'hw/rtl/dxa/v2/VX_dxa_v2_hbm.sv': 'cc21e157c0c99894977e0e04f958e1c66e1492e68bc84eaf67524167c31ca457', 'hw/rtl/dxa/v2/VX_dxa_v2_hbm_read.sv': 'f8c2e83212fbce1f26ef3c9825afe9ce5dd5d94177405e5a56a5444286d77b56', 'hw/rtl/dxa/v2/VX_dxa_v2_lmem_store.sv': 'b50fa7afce2d1d033f7cb0e86efd390fc011272158467e20e715733ecb96afb8', 'hw/rtl/dxa/v2/VX_dxa_v2_tensor_map.sv': 'ca3f2ec0936c87f0fdee83e84446b1777fa1e3cf0704eb5a1a7e1dff43cf4b5a', 'hw/rtl/dxa/v2/VX_dxa_v2_top.sv': 'f2a2929b79a3c500653e96c25841783cbfa39201690ea9e601b64a0bd0333f05', 'hw/rtl/hbm3e/VX_hbm3e_axi.sv': '32719b8d9a1e4f7a5ca25e8d544a04fb395edd0c716580b971da5f2a89480626', 'hw/rtl/hbm3e/VX_hbm3e_axi_guarded.sv': 'd27524b37f042db21f6200e520277b6cd9f140629866c682c0c39aefdfedfab2', 'hw/rtl/hbm3e/VX_hbm3e_axi_guarded_window_drain.sv': '48b35dd56cb67ee4fc81f8db5017df39dfda904fddc3d945cbb6067cccccb96d', 'hw/rtl/hbm3e/VX_hbm3e_banked_guarded_top.sv': 'a064bf23fcf7d057f67d05e8ccf3e95437198851f539d8ba3ef487279c89d5ad', 'hw/rtl/hbm3e/VX_hbm3e_beat_guard.sv': '696abdf3ae060cb191436113caee32e16444b8f790daf19e332d9c1115ead65e', 'hw/rtl/hbm3e/VX_hbm3e_channel_guard_router.sv': '80656e7418e2417443ca14787a3de4d5a5cb32cb77c0b2477f9d0474a787b250', 'hw/rtl/hbm3e/VX_hbm3e_controller.sv': '3362bed3e9e1364df63906ff096e109022154f2568e9af580cbcb8255575409b', 'hw/rtl/hbm3e/VX_hbm3e_guarded_top.sv': 'e32ab05d3e89b1b08c6190ca743fdc8f64ff43b4384ed2bc73801299f5af4226', 'hw/rtl/hbm3e/VX_hbm3e_guarded_window_port.sv': '0deb6f377782f161d9fe3cc1bb9122cfcb0abe9945cb4c6f55196abb29569ee9', 'hw/rtl/hbm3e/VX_hbm3e_host_descriptor_metadata_bank.sv': '48470c2f51cf49ce97b45da4315bfd856b9268a4a0df4001211684dced57bfee', 'hw/rtl/hbm3e/VX_hbm3e_scheduler.sv': '3c7bb748ceeaf761f43b5a192919584c612ab33e00c7825cadb9f80b14dcfa68', 'hw/rtl/hbm3e/VX_hbm3e_secded.sv': 'fd4b2a4bab1b1f502f660f3c263441c9f108ec12cb8f1c61845ec428d5bb9024', 'hw/rtl/libs/VX_1rw1r_ram.sv': '304cae4d615e6c736cad6f55628271d2a9ab199493022b621d8e1951d4ad8165', 'hw/rtl/libs/VX_cyclic_arbiter.sv': '65f73270fe159b03cf9b2b55f2726f56d604347bf390788c189b4ce58f8ca447', 'hw/rtl/libs/VX_demux.sv': '49a5e32d4b422d5b44dd9138394a850d9e2da05ae5eeb88b827345ba283cf8fc', 'hw/rtl/libs/VX_dp_ram.sv': '2708a65f9788390a1d6d52f14f5c80e5c12e24d6c2da0d5024df810b136e7c31', 'hw/rtl/libs/VX_elastic_buffer.sv': '2ad0357a2a819f99b17aad1fbd824f6007bf23dc97590d3920b150c8d392a96f', 'hw/rtl/libs/VX_fifo_queue.sv': '40e572041434d04acefc5a4280d3a120d616d9ff13a6444bf0302807469bb217', 'hw/rtl/libs/VX_find_first.sv': '148dbbfbc0eba6b9bb53a3a6ef656556a90fb71b5630329b206bfbd132cdee90', 'hw/rtl/libs/VX_generic_arbiter.sv': '4b748f23f05b10a3393ae209d4218575f9835c01195bf9e396e01444c2661d0b', 'hw/rtl/libs/VX_gto_arbiter.sv': '0644a5198aa89edbbea18775b821fb0531d2e4f18ccbf2992d5ac653a061cedd', 'hw/rtl/libs/VX_lzc.sv': 'a25a05951796e2877886d5ade96304a71d130539fba125376cc14594d1f9eed8', 'hw/rtl/libs/VX_matrix_arbiter.sv': 'd843cc7a45de3799f318f51a4e2aba0b10de8807242e68797b5fb490cd8f7966', 'hw/rtl/libs/VX_onehot_encoder.sv': '0a6126e4509848399439ce33e06c04ed9ca3a971b9a941a522e2056d4a7ecada', 'hw/rtl/libs/VX_onehot_mux.sv': 'd770e18f95bc6c87c99eba755ab49750ec439a2fc9d2e047daeb2ab5e91b7a97', 'hw/rtl/libs/VX_pending_size.sv': '9b39947b0b624bf6cb400ef45f421b50d5d7631aa73acd121c86afc9f164e143', 'hw/rtl/libs/VX_pipe_buffer.sv': '177aea5199922fd0d8254ab61bdbbfc0e88306055d3194b19af2aaee71194fe6', 'hw/rtl/libs/VX_pipe_register.sv': '5fbb98c7dec6f3a9907cf83cc31e510380286fc34591a052786a0a103bd65cd3', 'hw/rtl/libs/VX_popcount.sv': '4f9de6af2cfc56820889a5562a9060a5c9373c5b61eddcff375fdf392da8bc1c', 'hw/rtl/libs/VX_priority_arbiter.sv': 'b6355a7d82606380f61bcb95c29b6eb72c700cfff24f15e1c0efc2a2cbd23c54', 'hw/rtl/libs/VX_priority_encoder.sv': 'f8bd9d4a4cb3b3ffaa39fe058d9ee083c50b80c38d607f64fc842977e53a576a', 'hw/rtl/libs/VX_rr_arbiter.sv': 'f201d241be65f955bc565d28d6a2af588a2542f504031805ad0703b9ccd24c0f', 'hw/rtl/libs/VX_scan.sv': '1bf0cc6d47c1053b829611be58d3f8eaadcd0622c701e2fae6cd4ae8d2770443', 'hw/rtl/libs/VX_sp_ram.sv': '2933fcb239d5379d20ab970f601497e27edc92dee375b822346a376d8fd411ad', 'hw/rtl/libs/VX_stream_buffer.sv': 'b95c8552d2e712edf377daf63d59ea4838486cc7f655b7b765aa04c43b437203', 'hw/rtl/mem/VX_lmem_engine.sv': '1e9e052b87b67e851be5c23723b6c129dcd63bcae8686ae929b791705dacf8a5', 'hw/rtl/mem/VX_lmem_unit.sv': '82dcc9004f3633502e376bd5878edaf3d8672a46eb9878f5426dfd15b99f08b8', 'hw/rtl/mem/VX_lsu_mem_if.sv': '01eaa6e81585645921ba88317e905abe3a79bd2b8028ef577fecfe8f66c5b8c8', 'hw/rtl/mem/VX_mem_axi_if.sv': '9b33dd939afa98fcd454f708cf07cfd7989d42ac59a9b962bccc6ab4d1909f3f', 'hw/rtl/mem/VX_mem_bus_if.sv': '5e35f819dc4aa57a4d5ed706527a3b6b0f3380bf6e2ee14e438f88a5786bbd89', 'hw/unittest/verilator.vlt.in': 'fc877bfb369afbe82da6d6e6eeee6389d55a74d262da32bd1522d3c508a397a2', 'profiles/aigpu-b2-tile.json': '26cd420d56486808e8a62685e7533387103275beda82ba5b30296ac58c45d270'}
OPENED=(('configured', 'hw/VX_config.vh', 'd9a123de82f2fce0a7f5df526be6498c899e379cc0e63613c1534711e5566508'), ('configured', 'hw/VX_types.vh', '1896f4b7c3872b40bd0f953e0f200ffa143da631f49150399ca098cc7f5cb120'), ('generated', 'tb_p165_banked_descriptor_queue_top.sv', '65f0456a19086e3404bd46c762ce1da51b72a6a1811358c334d3130b38408519'), ('kit', 'bin/verilator_bin', '40a25f2221a514b53ccf4f1ca459f3b9f3060cb0bafd1d8b8f41016664c90586'), ('kit', 'share/verilator/include/verilated_std.sv', '1872ad8e8a22c658b652850ef2557669a1b7909684089691d5447cbf4bbacf94'), ('kit', 'share/verilator/include/verilated_std_waiver.vlt', '1f277392ff57efb247d3727265e162eed0459d068757bca49d743105916b7ce8'), ('repository', 'hw/rtl/VX_define.vh', '15b07896d0efee1253a969efa4444cd9d2159b107cc4149258ce37a08c39e0bd'), ('repository', 'hw/rtl/VX_gpu_pkg.sv', 'b6e26da12236279ca4c3a3b158df149045ad3b4cb93ea5facb21f1a4e019d202'), ('repository', 'hw/rtl/VX_platform.vh', '0161f0a9d641fa2c562de7c429ddf4c2bcb518a437b04e5b1ad411bf1067407e'), ('repository', 'hw/rtl/VX_scope.vh', '14994f4f9bb6591bf03f2e52ded64351e9859c558919a14e83fe2c72d8fd9008'), ('repository', 'hw/rtl/cp/VX_cp_axil_regfile.sv', '329692f1057b9e62e3f714290a79e012cf0c00e0bc006e1ea6979d854667e8c3'), ('repository', 'hw/rtl/cp/VX_cp_axil_s_if.sv', '54a57d2203801818c3d5651457c40bb939944a8922d32ac652d6203c8ea5fc3d'), ('repository', 'hw/rtl/cp/VX_cp_completion.sv', 'ac98bdd3532592078065a0e5d976e4626afffb5a9b54a59e03ebced8cf53fb17'), ('repository', 'hw/rtl/cp/VX_cp_pkg.sv', '21d5be8df5ec62034bce5eaf6975a43aa2c85cbc5f4676fba36cfae8075274b0'), ('repository', 'hw/rtl/cp_b2/VX_cp_b2_completion_observer.sv', '395c042dc23dc75a5f2ce127190d50a10cb62d7fc9bc064942c5ec531bcb12cd'), ('repository', 'hw/rtl/de/VX_de_deflate_parser.sv', 'fb25c85c5e7c1f9c50a919cf47d001ffa728a61314389efb936d07a555b95803'), ('repository', 'hw/rtl/de/VX_de_lz_parser.sv', 'a4fa637435542e1b1516b28432d6a723c100d95d6d24fc9c4d16b12470285066'), ('repository', 'hw/rtl/de/VX_de_top.sv', 'bb3efb060dd2549f401b7fb19e3fe155b5a8109cc15e2765e39fa6f117cca2f3'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_banked_descriptor_queue.sv', 'c472a527f03e0904d787b82074c112d956090babc52cda919571cdb91992e631'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_descriptor_axi_reader.sv', '515868318765f8f143baf1d27b59432febd4f65d67233aa5ece9cd54d61d7e6c'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_descriptor_host_ingress.sv', '770c64e800d595f7078687fa900d501da240c54a345677a164d053b200f5309e'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_descriptor_host_owner.sv', '61e21d80cd5b209103c03e53b341459bf2b65c381716ab9b07a844bf5958e2b4'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_descriptor_media_seed_owner.sv', 'ab5adc1c7044825540edf5fa77e40f465571cbd289fa886d93a9aa15e222da90'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_descriptor_queue_pkg.sv', 'f5e59758f67b9b90a5c65ccb8ff6676f42b66007826c5c145c566c0153035cb1'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_descriptor_stage_owner.sv', '156f080cc4a21397e752c200cd81741efdd96bdc695c0e462e9eb1478ffbddae'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_guarded_descriptor_queue.sv', 'ca93f762bddfac5eda13df564f1ca57b8936ee2e2e1da7fe79314457c5ab7fea'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_host_descriptor_queue.sv', 'ba13a5646f01a08aab9aaf3f569762d26ca4476e73805b037d4c33ff14395257'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_completion_receiver.sv', '3ecccad7d72e4629605348a79affdfddc56bf0221ec1e3f9767c243ecf5c119b'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_cta_completion_dispatch.sv', '0a4cfa7f03313af8c7e8c2ac63859a02c83112ac4ea821f2eb06a7df0a6aa0a1'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_cta_lmem_bridge.sv', '5b1fee0925cae4408016b1a0fda795a1856d3642a2291d113c8c2f72ed77cf62'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_de_feed.sv', '6e0064684163ac0db96db365c7dd56f3bc03a8dd7bd21e8b9db10f6699ca178a'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_engine.sv', '27c7efb6fd9bbe9d25b6b6dd95ec72fdb62fa02ad25e369918f1157bc69f9c59'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_cta_service.sv', '89fb1b5fea4a79da728e137db7210f72162e27a507224b62076d889e49e8cb5a'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_descriptor_fetch.sv', '307da177338e72a2e75bf2a88fcad8731379538c7ee56b2221cd1cd42e3e7bd3'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_descriptor_publish.sv', '8e855bd87c98fe1d05628635ccce4c7be417196e4a37f3a0809c43ddb13f6020'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_descriptor_service.sv', '38e33aa92f18be6cade6dd4cd452f86a217f6153abd4ca98203672807746275e'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_hbm.sv', 'cc21e157c0c99894977e0e04f958e1c66e1492e68bc84eaf67524167c31ca457'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_hbm_read.sv', 'f8c2e83212fbce1f26ef3c9825afe9ce5dd5d94177405e5a56a5444286d77b56'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_lmem_store.sv', 'b50fa7afce2d1d033f7cb0e86efd390fc011272158467e20e715733ecb96afb8'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_tensor_map.sv', 'ca3f2ec0936c87f0fdee83e84446b1777fa1e3cf0704eb5a1a7e1dff43cf4b5a'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_top.sv', 'f2a2929b79a3c500653e96c25841783cbfa39201690ea9e601b64a0bd0333f05'), ('repository', 'hw/rtl/hbm3e/VX_hbm3e_axi.sv', '32719b8d9a1e4f7a5ca25e8d544a04fb395edd0c716580b971da5f2a89480626'), ('repository', 'hw/rtl/hbm3e/VX_hbm3e_axi_guarded.sv', 'd27524b37f042db21f6200e520277b6cd9f140629866c682c0c39aefdfedfab2'), ('repository', 'hw/rtl/hbm3e/VX_hbm3e_axi_guarded_window_drain.sv', '48b35dd56cb67ee4fc81f8db5017df39dfda904fddc3d945cbb6067cccccb96d'), ('repository', 'hw/rtl/hbm3e/VX_hbm3e_banked_guarded_top.sv', 'a064bf23fcf7d057f67d05e8ccf3e95437198851f539d8ba3ef487279c89d5ad'), ('repository', 'hw/rtl/hbm3e/VX_hbm3e_beat_guard.sv', '696abdf3ae060cb191436113caee32e16444b8f790daf19e332d9c1115ead65e'), ('repository', 'hw/rtl/hbm3e/VX_hbm3e_channel_guard_router.sv', '80656e7418e2417443ca14787a3de4d5a5cb32cb77c0b2477f9d0474a787b250'), ('repository', 'hw/rtl/hbm3e/VX_hbm3e_controller.sv', '3362bed3e9e1364df63906ff096e109022154f2568e9af580cbcb8255575409b'), ('repository', 'hw/rtl/hbm3e/VX_hbm3e_guarded_top.sv', 'e32ab05d3e89b1b08c6190ca743fdc8f64ff43b4384ed2bc73801299f5af4226'), ('repository', 'hw/rtl/hbm3e/VX_hbm3e_guarded_window_port.sv', '0deb6f377782f161d9fe3cc1bb9122cfcb0abe9945cb4c6f55196abb29569ee9'), ('repository', 'hw/rtl/hbm3e/VX_hbm3e_host_descriptor_metadata_bank.sv', '48470c2f51cf49ce97b45da4315bfd856b9268a4a0df4001211684dced57bfee'), ('repository', 'hw/rtl/hbm3e/VX_hbm3e_scheduler.sv', '3c7bb748ceeaf761f43b5a192919584c612ab33e00c7825cadb9f80b14dcfa68'), ('repository', 'hw/rtl/hbm3e/VX_hbm3e_secded.sv', 'fd4b2a4bab1b1f502f660f3c263441c9f108ec12cb8f1c61845ec428d5bb9024'), ('repository', 'hw/rtl/libs/VX_1rw1r_ram.sv', '304cae4d615e6c736cad6f55628271d2a9ab199493022b621d8e1951d4ad8165'), ('repository', 'hw/rtl/libs/VX_cyclic_arbiter.sv', '65f73270fe159b03cf9b2b55f2726f56d604347bf390788c189b4ce58f8ca447'), ('repository', 'hw/rtl/libs/VX_demux.sv', '49a5e32d4b422d5b44dd9138394a850d9e2da05ae5eeb88b827345ba283cf8fc'), ('repository', 'hw/rtl/libs/VX_dp_ram.sv', '2708a65f9788390a1d6d52f14f5c80e5c12e24d6c2da0d5024df810b136e7c31'), ('repository', 'hw/rtl/libs/VX_elastic_buffer.sv', '2ad0357a2a819f99b17aad1fbd824f6007bf23dc97590d3920b150c8d392a96f'), ('repository', 'hw/rtl/libs/VX_fifo_queue.sv', '40e572041434d04acefc5a4280d3a120d616d9ff13a6444bf0302807469bb217'), ('repository', 'hw/rtl/libs/VX_find_first.sv', '148dbbfbc0eba6b9bb53a3a6ef656556a90fb71b5630329b206bfbd132cdee90'), ('repository', 'hw/rtl/libs/VX_generic_arbiter.sv', '4b748f23f05b10a3393ae209d4218575f9835c01195bf9e396e01444c2661d0b'), ('repository', 'hw/rtl/libs/VX_gto_arbiter.sv', '0644a5198aa89edbbea18775b821fb0531d2e4f18ccbf2992d5ac653a061cedd'), ('repository', 'hw/rtl/libs/VX_lzc.sv', 'a25a05951796e2877886d5ade96304a71d130539fba125376cc14594d1f9eed8'), ('repository', 'hw/rtl/libs/VX_matrix_arbiter.sv', 'd843cc7a45de3799f318f51a4e2aba0b10de8807242e68797b5fb490cd8f7966'), ('repository', 'hw/rtl/libs/VX_onehot_encoder.sv', '0a6126e4509848399439ce33e06c04ed9ca3a971b9a941a522e2056d4a7ecada'), ('repository', 'hw/rtl/libs/VX_onehot_mux.sv', 'd770e18f95bc6c87c99eba755ab49750ec439a2fc9d2e047daeb2ab5e91b7a97'), ('repository', 'hw/rtl/libs/VX_pending_size.sv', '9b39947b0b624bf6cb400ef45f421b50d5d7631aa73acd121c86afc9f164e143'), ('repository', 'hw/rtl/libs/VX_pipe_buffer.sv', '177aea5199922fd0d8254ab61bdbbfc0e88306055d3194b19af2aaee71194fe6'), ('repository', 'hw/rtl/libs/VX_pipe_register.sv', '5fbb98c7dec6f3a9907cf83cc31e510380286fc34591a052786a0a103bd65cd3'), ('repository', 'hw/rtl/libs/VX_popcount.sv', '4f9de6af2cfc56820889a5562a9060a5c9373c5b61eddcff375fdf392da8bc1c'), ('repository', 'hw/rtl/libs/VX_priority_arbiter.sv', 'b6355a7d82606380f61bcb95c29b6eb72c700cfff24f15e1c0efc2a2cbd23c54'), ('repository', 'hw/rtl/libs/VX_priority_encoder.sv', 'f8bd9d4a4cb3b3ffaa39fe058d9ee083c50b80c38d607f64fc842977e53a576a'), ('repository', 'hw/rtl/libs/VX_rr_arbiter.sv', 'f201d241be65f955bc565d28d6a2af588a2542f504031805ad0703b9ccd24c0f'), ('repository', 'hw/rtl/libs/VX_scan.sv', '1bf0cc6d47c1053b829611be58d3f8eaadcd0622c701e2fae6cd4ae8d2770443'), ('repository', 'hw/rtl/libs/VX_sp_ram.sv', '2933fcb239d5379d20ab970f601497e27edc92dee375b822346a376d8fd411ad'), ('repository', 'hw/rtl/libs/VX_stream_buffer.sv', 'b95c8552d2e712edf377daf63d59ea4838486cc7f655b7b765aa04c43b437203'), ('repository', 'hw/rtl/mem/VX_lmem_engine.sv', '1e9e052b87b67e851be5c23723b6c129dcd63bcae8686ae929b791705dacf8a5'), ('repository', 'hw/rtl/mem/VX_lmem_unit.sv', '82dcc9004f3633502e376bd5878edaf3d8672a46eb9878f5426dfd15b99f08b8'), ('repository', 'hw/rtl/mem/VX_lsu_mem_if.sv', '01eaa6e81585645921ba88317e905abe3a79bd2b8028ef577fecfe8f66c5b8c8'), ('repository', 'hw/rtl/mem/VX_mem_axi_if.sv', '9b33dd939afa98fcd454f708cf07cfd7989d42ac59a9b962bccc6ab4d1909f3f'), ('repository', 'hw/rtl/mem/VX_mem_bus_if.sv', '5e35f819dc4aa57a4d5ed706527a3b6b0f3380bf6e2ee14e438f88a5786bbd89'), ('repository', 'hw/unittest/verilator.vlt.in', 'fc877bfb369afbe82da6d6e6eeee6389d55a74d262da32bd1522d3c508a397a2'))
ORDERED=(('repository', 'hw/rtl/VX_gpu_pkg.sv'), ('repository', 'hw/rtl/mem/VX_mem_bus_if.sv'), ('repository', 'hw/rtl/mem/VX_lsu_mem_if.sv'), ('repository', 'hw/rtl/mem/VX_lmem_engine.sv'), ('repository', 'hw/rtl/mem/VX_lmem_unit.sv'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_tensor_map.sv'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_de_feed.sv'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_engine.sv'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_lmem_store.sv'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_top.sv'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_hbm_read.sv'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_hbm.sv'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_cta_lmem_bridge.sv'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_completion_receiver.sv'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_cta_completion_dispatch.sv'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_cta_service.sv'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_descriptor_fetch.sv'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_descriptor_publish.sv'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_descriptor_service.sv'), ('repository', 'hw/rtl/de/VX_de_lz_parser.sv'), ('repository', 'hw/rtl/de/VX_de_deflate_parser.sv'), ('repository', 'hw/rtl/de/VX_de_top.sv'), ('repository', 'hw/rtl/hbm3e/VX_hbm3e_scheduler.sv'), ('repository', 'hw/rtl/hbm3e/VX_hbm3e_secded.sv'), ('repository', 'hw/rtl/hbm3e/VX_hbm3e_controller.sv'), ('repository', 'hw/rtl/hbm3e/VX_hbm3e_beat_guard.sv'), ('repository', 'hw/rtl/hbm3e/VX_hbm3e_guarded_top.sv'), ('repository', 'hw/rtl/cp/VX_cp_pkg.sv'), ('repository', 'hw/rtl/cp/VX_cp_axil_s_if.sv'), ('repository', 'hw/rtl/mem/VX_mem_axi_if.sv'), ('repository', 'hw/rtl/cp/VX_cp_axil_regfile.sv'), ('repository', 'hw/rtl/cp/VX_cp_completion.sv'), ('repository', 'hw/rtl/cp_b2/VX_cp_b2_completion_observer.sv'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_descriptor_queue_pkg.sv'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_descriptor_host_owner.sv'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_descriptor_stage_owner.sv'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_guarded_descriptor_queue.sv'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_descriptor_axi_reader.sv'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_descriptor_host_ingress.sv'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_host_descriptor_queue.sv'), ('repository', 'hw/rtl/hbm3e/VX_hbm3e_axi.sv'), ('repository', 'hw/rtl/hbm3e/VX_hbm3e_axi_guarded.sv'), ('repository', 'hw/rtl/hbm3e/VX_hbm3e_axi_guarded_window_drain.sv'), ('repository', 'hw/rtl/hbm3e/VX_hbm3e_guarded_window_port.sv'), ('repository', 'hw/rtl/hbm3e/VX_hbm3e_banked_guarded_top.sv'), ('repository', 'hw/rtl/hbm3e/VX_hbm3e_channel_guard_router.sv'), ('repository', 'hw/rtl/hbm3e/VX_hbm3e_host_descriptor_metadata_bank.sv'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_descriptor_media_seed_owner.sv'), ('repository', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_banked_descriptor_queue.sv'), ('generated', 'tb_p165_banked_descriptor_queue_top.sv'))

def need(ok,detail):
    if not ok: raise ValueError(detail)

def digest(p):
    need(p.resolve(strict=True)==p and p.is_file(),f"unbound regular role {p}")
    with p.open("rb") as f: return file_digest(f,"sha256").hexdigest()

def checked(paths):
    for p,h in paths.items(): need(digest(p)==h,f"changed role {p}")

def doc(p,data):
    with p.open("x") as f: json.dump(data,f,sort_keys=True,indent=2)

def roles_for(command, obj, found):
    rows=(obj/(MODEL+"__verFiles.dat")).read_text().splitlines()
    argv=[shlex.split(x) for x in rows if x.startswith("C ")]
    need(len(argv)==1 and len(argv[0])==2 and shlex.split(argv[0][1])==list(map(str,command[1:])),
         "unexpected actual Verilator command")
    opened={}
    for line in rows:
        if not line.startswith("S "): continue
        fields=shlex.split(line)
        need(len(fields)==9 and fields[1].isdigit(),"invalid actual frontend role")
        p=Path(fields[-1])
        need(p in found and p not in opened and p.stat().st_size==int(fields[1]),"unlisted role or wrong extent")
        opened[p]=digest(p)
    need(opened==found and len(opened)==82,"source closure changed")
    return {str(p):h for p,h in opened.items()}

def run(a):
    need(None not in (EVIDENCE,PINNED_SOURCE,OPENED,ORDERED),"direct P165 evidence not sealed")
    source,build,out,vr,ver=(Path(getattr(a,k)).resolve(strict=True) for k in
        ("source_root","build_root","out_dir","verilator_root","verilator"))
    need(not build.is_relative_to(source) and out.is_relative_to(build) and out!=build and not any(out.iterdir()),
         "requires new configured out-of-tree evidence directory")
    config=(build/"config.mk").read_text()
    need(re.search(r"^PROFILE\s*[:+?]?=\s*aigpu-b2-tile\s*$",config,re.M)
         and re.search(r"^XLEN\s*[:+?]?=\s*64\s*$",config,re.M),"not exact B2 RV64 profile")
    roles={Path(n):h for n,h in PINNED_SOURCE.items()}
    script=Path(__file__).resolve().relative_to(source); roles[script]=digest(source/script)
    repo_files={source/n:h for n,h in roles.items()}
    checked(repo_files)
    legacy=runpy.run_path(str(source/STOCK))
    prior=runpy.run_path(str(source/PRIOR))
    shared=runpy.run_path(str(source/SCOPE))
    warning=legacy["stock_checker"](source/TOOLS,roles[TOOLS])
    kit=vr.parents[1]
    need(vr==kit/"share/verilator" and ver==kit/"bin/verilator","not the exact pinned tool root")
    tool_files={kit/n:h for n,h in shared["TOOL_FILES"].items()}
    support={vr/"include"/n:digest(vr/"include"/n) for n in prior["SUPPORT"]}
    support[vr/"include/verilated.mk"]=prior["MAKE_RULES_SHA"]
    need(sha256("".join(f"{h}  {p.name}\n" for p,h in support.items() if p.name!="verilated.mk").encode()).hexdigest()==prior["SUPPORT_SHA"],
         "compact runtime headers changed")
    native_files={Path(n):h for n,h in (shared["NATIVE_EXECUTABLES"]|prior["AUX_TOOLS"]).items()}
    checked(tool_files|support)
    checked({p.resolve(strict=True):h for p,h in native_files.items()})
    temp=out/"tmp"; temp.mkdir()
    env={k:os.environ[k] for k in ("PATH","HOME") if k in os.environ}
    env.update(LC_ALL="C",CCACHE_DISABLE="1",PYTHONDONTWRITEBYTECODE="1",VERILATOR_ROOT=str(vr),TMPDIR=str(temp))
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    scope=shared["ScopedRun"](out,env)
    head=prior["checkout"](scope,source,roles,"before")
    need(re.match(rb"Verilator 5\.050(?:\s|$)",scope.exec("version",(ver,"--version"),out)),"wrong translator version")
    generated=out/"generated"; generated.mkdir()
    board=generated/(TOP+".sv")
    driver=generated/(TOP+".cpp")
    prev_board=generated/"p163-board.sv"; prev_driver=generated/"p163-driver.cpp"
    scope.exec("derive-parent-board",(sys.executable,"-B",source/PREV_BOARD,"--source",source/BOARD,
                            "--package",source/PKG,"--out",prev_board),generated)
    scope.exec("derive-parent-driver",(sys.executable,"-B",source/PREV_DRIVER,"--source",source/DRIVER,
                            "--out",prev_driver),generated)
    mid_board=generated/"p164-board.sv"; mid_driver=generated/"p164-driver.cpp"
    scope.exec("derive-intake-board",(sys.executable,"-B",source/MID_BOARD,"--source",prev_board,"--out",mid_board),generated)
    scope.exec("derive-intake-driver",(sys.executable,"-B",source/MID_DRIVER,"--source",prev_driver,"--out",mid_driver),generated)
    scope.exec("derive-board",(sys.executable,"-B",source/PROJ_BOARD,"--source",mid_board,"--out",board),generated)
    scope.exec("derive-driver",(sys.executable,"-B",source/PROJ_DRIVER,"--source",mid_driver,"--out",driver),generated)
    need((digest(board),digest(driver))==(EVIDENCE["board"],EVIDENCE["driver"]),"derived board/driver changed")
    stem={"repository":source,"configured":build,"kit":kit,"generated":generated}
    loads={stem[k]/n:h for k,n,h in OPENED}
    checked(loads)
    rtl=source/R
    folder=out/"mounted"; folder.mkdir(); obj=folder/"obj"
    frontier=[stem[k]/n for k,n in ORDERED]
    need(len(frontier)==len(set(frontier))==50,"unbound ordered HDL")
    cmd=[ver,"--cc","--output-split","20000","--Mdir",obj,"--assert","-Wall","-Wno-fatal",
        "--language","1800-2012","-DASSERTIONS","-DSIMULATION","-DNDEBUG","-DVX_CFG_XLEN=64","-DVX_CFG_XLEN_64",
        *(f"-I{n}" for n in (build/"hw",rtl,rtl/"mem",rtl/"libs",rtl/"cp")),
        source/"hw/unittest/verilator.vlt.in","--top-module",TOP,*frontier]
    transcript=scope.exec("translate",cmd,folder,maximum=180)
    # Stock P34 authorized exactly these five full diagnostic blocks; a new
    # warning in any new role or any alteration in a legacy block still fails.
    warning.check_stock_diagnostics(transcript.decode())
    doc(folder/"actual-opens.json",roles_for(cmd,obj,loads))
    need(digest(obj/(MODEL+".h"))==EVIDENCE["header"],"actual generated ABI changed")
    inc=vr/"include"
    scope.exec("compile-driver",("/usr/bin/g++","-std=c++17","-O0","-Wall","-Wextra","-Werror","-pedantic",
               "-I"+str(obj),"-isystem",inc,"-isystem",inc/"vltstd","-c",driver,"-o","driver.o"),folder,maximum=90)
    fragment=folder/"split-no-pch.mk"; fragment.write_text(prior["FRAGMENT"])
    need(digest(fragment)==prior["FRAGMENT_SHA"],"bad split recipe")
    archive=obj/(MODEL+"__ALL.a"); runtime=obj/"libverilated.a"
    scope.exec("compile-rtl",("/usr/bin/make","-C",obj,"-j1","-f",MODEL+".mk","-f",fragment,
        "VM_DEFAULT_RULES=0","VM_PARALLEL_BUILDS=1","OBJCACHE=","CXX=/usr/bin/g++","LINK=/usr/bin/g++",
        "AR=/usr/bin/ar --thin","OPT_FAST=-O0","OPT_SLOW=-O0",archive.name,runtime.name),folder,maximum=900)
    need(not any(p.name.endswith((".gch",".pch","__ALL.cpp")) for p in obj.iterdir()),"unexpected unity/PCH")
    dependencies={}
    for name,art in (("split",archive),("runtime",runtime)):
        with art.open("rb") as f: need(f.read(8)==b"!<thin>\n","unexpected archive form")
        rows=scope.exec(name+"-members",("/usr/bin/ar","t",art.relative_to(folder)),folder)
        need(sha256(rows).hexdigest()==EVIDENCE[name],"changed actual ordered object membership")
        for x in rows.decode().splitlines():
            p=(folder/x).resolve(strict=True)
            need(p.parent==obj and p.suffix==".o" and x not in dependencies,"unbound object role")
            dependencies[x]=digest(p.with_suffix(".d"))
    doc(folder/"compiler-dependencies.json",dependencies)
    need(digest(folder/"compiler-dependencies.json")==EVIDENCE["dependencies"],"changed actual compiler closure")
    elf=folder/MODEL
    scope.exec("link",("/usr/bin/g++","driver.o",archive,runtime,"-pthread","-lpthread","-latomic","-o",elf),folder)
    with elf.open("rb") as f: need(f.read(4)==b"\x7fELF" and os.access(elf,os.X_OK),"no genuine configured ELF")
    modes={}
    for name in ("normal","seed-media","read-media"):
        cmd=(elf,) if name=="normal" else (elf,name)
        raw=scope.exec(name,cmd,folder,maximum=90)
        h=sha256(raw).hexdigest()
        need(h==EVIDENCE["raw"][name],"fresh outcome differs from direct result")
        modes[name]={"stdout_sha256":h,"terminal":raw.decode().strip()}
    custody=shared["archive_phase"](scope,"mounted")
    need(prior["checkout"](scope,source,roles,"after")==head,"exact source changed after build")
    checked(repo_files|loads|tool_files|support)
    checked({p.resolve(strict=True):h for p,h in native_files.items()})
    doc(out/"summary.json",{"outcome":"pass","checkout_head":head,"steps":scope.steps,"modes":modes,
         "ordered_hdl":len(frontier),"actual_opens":len(loads),"actual_compiler_dependencies":len(dependencies),
         "binary_sha256":digest(elf),"custody":custody,"storage":{"initial_available_bytes":scope.start,
         "minimum_sampled_available_bytes":scope.min_free,"maximum_sampled_artifact_bytes":scope.peak}})
    print(f"P165 configured evidence: {out/'summary.json'}")

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    for n in ("source-root","build-root","out-dir","verilator","verilator-root"): p.add_argument("--"+n,required=True)
    try: run(p.parse_args())
    except (ValueError,OSError,RuntimeError) as e:
        print(f"P165 failed: {e}",file=sys.stderr)
        raise SystemExit(1)
