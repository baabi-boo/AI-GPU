#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Rebuild and run optional P162 under a configured exact checkout."""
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

DV=Path("hw/dv/hbm_de")
RTL=Path("hw/rtl")
SCOPE=Path("hw/dv/noc_coherence/sim/run_p141_clean_paired_sram_empty_way.py")
PREV=DV/"run_p159_guarded_gzip128_tmem_kpair.py"
PRIOR=DV/"run_p158_tmem_i8_kpair.py"
BASE_BANK=RTL/"tmem/banks/VX_tmem_sram_bank.sv"
OWNER=RTL/"dxa/v2/VX_dxa_v2_tmem_i32_kpair_retire_owner.sv"
ROUTE=RTL/"dxa/v2/VX_dxa_v2_tmem_kpair_retire_route.sv"
BINDER=RTL/"dxa/v2/VX_dxa_v2_guarded_gzip128_tmem_i8_kpair_retired.sv"
BOARD=DV/"tb_p159_guarded_gzip128_tmem_kpair.sv"
DRIVER=DV/"tb_p159_guarded_gzip128_tmem_kpair.cpp"
PROJ_BOARD=DV/"derive_p160_retire_board.py"
PROJ_DRV=DV/"derive_p160_retire_driver.py"
PROJ_MISMATCH=DV/"derive_p160_row4_clean_mismatch.py"
PROJ_EXPORT_BOARD=DV/"derive_p161_export_board.py"
PROJ_EXPORT_DRIVER=DV/"derive_p161_export_driver.py"
WINDOW=RTL/"hbm3e/VX_hbm3e_guarded_window_port.sv"
GRANT=RTL/"dxa/v2/VX_dxa_v2_hbm_result_write_grant.sv"
EXPORT=RTL/"dxa/v2/VX_dxa_v2_guarded_kpair_result_egress_owner.sv"
MOUNT=RTL/"dxa/v2/VX_dxa_v2_guarded_gzip128_tmem_i8_kpair_native_export.sv"
PROJ_VERIFY_BOARD=DV/"derive_p162_verify_board.py"
PROJ_VERIFY_DRIVER=DV/"derive_p162_verify_driver.py"
WITNESS=RTL/"dxa/v2/VX_dxa_v2_p161_write_authority_witness.sv"
READ_OWNER=RTL/"dxa/v2/VX_dxa_v2_guarded_kpair_result_verify_owner.sv"
READ_COMPANION=RTL/"dxa/v2/VX_dxa_v2_guarded_kpair_result_verify.sv"
TOP="tb_p162_guarded_gzip128_tmem_verify"
MODEL="V"+TOP
# Sealing fills these maps exclusively from actual receipts; the template
# cannot be executed or generate an unearned progress record.
EVIDENCE={'projected': {'p160_board': 'be4580a625417ff330c4432e083855c9d7ebe8977fcc02b21ba0155f9a559138', 'p160_driver': 'c804574edd72ea1c4004307aae434e99b06a9013d51050696ad665af921687d5', 'mismatch': 'f5b1616fb0c11b4b1ea546d159455f80264e9f797708146faefe1f06751265ed', 'board': 'd95651db66e43e0d1dfa6bd0495041ad088cd865999c0f232b5f0b6095d85640', 'driver': '19e53afd6af38d7fde544dacf0ae307c984a5a3196f98dcf0834f4fd1494beb8', 'p161_board': '7c796dbe0e05f5cb3839e00b8f8cb5a3ddd9f824b1515ac898ca8abf2da40278', 'p161_driver': '06b4b5c424f8b2ffb75c91382a411bb566d89c0bd8704f0a1742fb8bedb4ad29'}, 'normal': {'header': 'ec79a65d22e68bc1ddca11f8cce2f29e8010622b0d2e2989c05ab1e3f9925881', 'prereqs': 'fa87f55fa889f5d89c8d1c1e31b432bd83cab8cd61a009dc572d168f8c7422e9', 'raw': {'match': 'eb3326c1919128107bb9bdef93c3f959202c6fa5a37ff082c50e73f9bc71c442', 'bad_crc': '0aae361c6d8afd4e60de31ec9b752fbaba64857939f0101398400f364b6a9e6f', 'write_media': '079b97393c86ab83def20b193845d2874205222e5a611af39d9a74ef3a0f4108', 'read_clean_mismatch': '39aac1b315ac4dabdd63277beff35d06a40eb8f8a7bf377175ffd06acfd7690a', 'read_media': 'a44701623c6128d5cea65f711584fad8322e5678c38ee2a2c7f5d36b0743846c'}, 'split': 'de62144fdde6539b267414dd04a348268379bbdae075c05399d26634b70dfa9b', 'split_count': 136, 'runtime': '6a314dce780bb6e8686981ae5a0c597c3cca685f9c4296cd040c52ab262c1def', 'runtime_count': 2}, 'clean-mismatch': {'header': 'ec79a65d22e68bc1ddca11f8cce2f29e8010622b0d2e2989c05ab1e3f9925881', 'prereqs': 'cbdedc9949164eb60e6461d767bbb0cf4a5bb123e0b7622f683e93718eb969ba', 'raw': {'tmem_clean_mismatch': '19dc9442cac34810b10bbae401b9cc7b3c4ac1d0931bccb289c11078bb12c3ec'}, 'split': '30b5f5249256e7977851e30ef2c9557d0204e9d5fbd4603b77f5c6c0bb139f5c', 'split_count': 137, 'runtime': '6a314dce780bb6e8686981ae5a0c597c3cca685f9c4296cd040c52ab262c1def', 'runtime_count': 2}}
SOURCE_PINS={'hw/dv/hbm_de/run_p159_guarded_gzip128_tmem_kpair.py': 'f180bf2fe3bccf11320d108668a75b276dbfb4e18eb76ac4b3a5069b854007c6', 'hw/dv/hbm_de/run_p158_tmem_i8_kpair.py': 'ec58eddd8a24ea90a0312a1e8b8706e83857acf1964cdd6aff57e48d5a833e61', 'hw/dv/noc_coherence/sim/run_p141_clean_paired_sram_empty_way.py': 'af2166e1ae28848c91a26a43e5ddea9bb3d80d8d368a55eabfd162f4f39c8c5f', 'hw/dv/hbm_de/p159_gzip_kpair_fixture.hpp': '4ff634b2d193a9b76af01d4b3d477c89625aedf24de6853195607d430a4830cf', 'hw/dv/hbm_de/derive_p159_stock_tmem_fixture.py': 'fc536cda6cc35976ec00aa0ed886eae4778ea7f061b78ba78fb427a9c8730f23', 'hw/dv/hbm_de/tb_p159_guarded_gzip128_tmem_kpair.sv': '3e96f86ac3a810eed041036bdba5aa33f9d962fd0b686aa8809175e12fe6e1aa', 'hw/dv/hbm_de/tb_p159_guarded_gzip128_tmem_kpair.cpp': '0cdf6b464d7d14b5746a0482477d202b24bdd68bf5f462e83b84fc21f6ef86ac', 'hw/rtl/de/VX_de_gzip128_tmem_import_owner.sv': 'c7bda5cc85834ced5ce34f3e6d7fc5a999c429e360e4530bc77eeb4f7eb7c14a', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_gzip128_tmem_i8_kpair.sv': '6f169160b0f7f9deb9b8d2aadebc55809da462163cff2e40704125c6b37f01ac', 'hw/rtl/dxa/v2/VX_dxa_v2_tmem_shared_ports_pkg.sv': 'bfa1ede9e1cf6ba5db2c84e392da2d21dfb8fb014c5c33a58a2488c544c02e01', 'hw/rtl/dxa/v2/VX_dxa_v2_tmem_i8_kpair_consumer.sv': '8b5d62bddea3878f41427089492469a3aca1ca09cec3637c31381cc2bff1783e', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_gzip_tmem_top.sv': '8ce1e289cee5de720094d5e45b51179135bd888e5792ae430f47d9ade60426d2', 'hw/rtl/tmem/banks/VX_tmem_sram_bank.sv': 'c9258611d58374d72e0e37102601379254dd60c3fee3550c5dae5b03b5f6728f', 'Makefile.in': 'fe1beaf4940500e2bfc55e693c188b1997e4a3a769e899e8050ae9da2ce778c8', 'hw/rtl/dxa/v2/VX_dxa_v2_tmem_i32_kpair_retire_owner.sv': 'a30bc07295adbed165144544030f5aa0534a5f35275e72ef5bf3c4b40045bd1d', 'hw/rtl/dxa/v2/VX_dxa_v2_tmem_kpair_retire_route.sv': 'b4916c331819f2d5328dac8f4188e8041c1a3e94048d08558a80239c4ce666ed', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_gzip128_tmem_i8_kpair_retired.sv': 'f56f3cab1e654b552393dbea03f0b925b811a9dcbf289a79b50b223fd8dd61a2', 'hw/dv/hbm_de/derive_p160_retire_board.py': '43363a4fd3ce8463f876e8ef85c66775937f1bf26ddfd3770cc1c1a94a9529bb', 'hw/dv/hbm_de/derive_p160_retire_driver.py': '93a8529233ab8e0ca3db12c7827afdfad664f8e39b8d223f003029db7454f0eb', 'hw/dv/hbm_de/derive_p160_row4_clean_mismatch.py': 'e851bda33518aa60ceb4b080b608a548e64acbea0ef08ee021ee49d6b7dcf6b3', 'hw/dv/hbm_de/tb_p160_retire_route.sv': '0cbca38f06a9ba892865d6e7e530811f890f6408a865f013fc6f8e9aff366d94', 'hw/dv/hbm_de/tb_p160_kpair_retire_owner.sv': '89b870d0829ca7fecf551e879d7efb97a00f8e4ab007f21a60d6971055e5c9c2', 'hw/dv/hbm_de/run_p160_tmem_retired.py': '77b3dfaf4b4457ac61728a176317f46d87897f6b35131b4d3cce2d7d1b13c5d6', 'hw/dv/hbm_de/derive_p161_export_board.py': '712273f512b4207c16f37eeabfd19faf38c7ed34c4cc1e69886f0a871ef49048', 'hw/dv/hbm_de/derive_p161_export_driver.py': '4a61c120bd726dd01d2edfaa77d1d60f3d537549013d4d721e0ef2501bb5ed4c', 'hw/dv/hbm_de/tb_p161_hbm_result_write_grant.sv': '45b9973e11ce2db6b90ea445b6cff4a812bc136bba8805431d1ea4eb8ec9760a', 'hw/dv/hbm_de/tb_p161_kpair_result_egress_owner.sv': '77044314332b766fc9fd30736c5ff2be1f16b3446db34a19d85d45eb95f31ed7', 'hw/rtl/dxa/v2/VX_dxa_v2_hbm_result_write_grant.sv': '94b09b3559a8e497b780f6b0e52e051082b9a17c087918452461fb9e096af610', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_kpair_result_egress_owner.sv': '643f1dc6cd7269483e88965566d702d49e3b7075804dee248c442b047ace2469', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_gzip128_tmem_i8_kpair_native_export.sv': '9b0538ceee4c5a1b06d19cd969709c85671fb9aa11a75c423c1d1b47b1331187', 'hw/rtl/hbm3e/VX_hbm3e_guarded_window_port.sv': '0deb6f377782f161d9fe3cc1bb9122cfcb0abe9945cb4c6f55196abb29569ee9', 'hw/dv/hbm_de/run_p161_tmem_export.py': '640eb83509cd379ed11f52897ce5f559fd92e43905ae561de1a10e5baf25cd9a', 'hw/rtl/dxa/v2/VX_dxa_v2_p161_write_authority_witness.sv': 'ac7f2b1a1a151784ce87358946112a05f8518eba94b980df36ce8f2f8c4d56a3', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_kpair_result_verify_owner.sv': 'cc999948b397ce82a1ac3a1fb3f9143c9688a162fbbede7b632643eedd8be708', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_kpair_result_verify.sv': 'cf28fc84c429eb7aa72f813e91857d44830add6741d77ba6207c4c095c857e0d', 'hw/dv/hbm_de/derive_p162_verify_board.py': 'a7af1aab616352aa048e781d02ef98e81e1b7f810ea947dbefb7765fc397aee1', 'hw/dv/hbm_de/derive_p162_verify_driver.py': '30f3fb2f471f486c91c72b765bbea528b9305e5b52a4fbe402784a30a2f73da9', 'hw/dv/hbm_de/p162_paid_media_cell.hpp': 'a61fd699a10687e196398c12d0cfed150f1e4f3720b7797e85c26b9933d005ce', 'hw/dv/hbm_de/tb_p162_write_authority_witness.sv': '530c089192f3202b84b44a515b7c22a4725fa9b4153931691a813fd92ea94bf7', 'hw/dv/hbm_de/tb_p162_kpair_result_verify_owner.sv': '34651e05f4b9495f409b9bd02a561d579b068fdd61272f27cbec57f6a3cad9e2', 'hw/dv/hbm_de/test-paid-media-cell.cpp': '87fde6be13896655c15f8985d4e231d1d15e8396a3a35d49768f0d4db5ee4ccb'}
REVOKE_EVIDENCE={'board': '778ca2c4e3298b3d702dc801e97fbfe7f972f0308157623a4a109e17a8cc631b', 'driver': '5f009cec60293f3e6debeadcbc04ec5910e4ee93cbe58837013be2375f22d472', 'header': 'e56f4f1f13a2f9bdead5b91bbfdd314f2bf75344495bd7161ce2611174dc590c', 'split': 'de62144fdde6539b267414dd04a348268379bbdae075c05399d26634b70dfa9b', 'split_count': 136, 'runtime': '6a314dce780bb6e8686981ae5a0c597c3cca685f9c4296cd040c52ab262c1def', 'runtime_count': 2, 'prereqs': 'fa87f55fa889f5d89c8d1c1e31b432bd83cab8cd61a009dc572d168f8c7422e9', 'raw': {'match': '2a9df5a8c22def25b476ac62b8977144901e5d6a1e7f2324a91522a5b1d14a80', 'bad_crc': '2bde9c474870719dde348b543407388e3f6d46858086932f62203ea081850604', 'write_media': '589b57d04bb3544164d8bada8295e4aef0aa7a0f7863ed072270f8900553cacf', 'read_clean_mismatch': '64b12ac439d8926eb35395ee8fd35e19af34443740129034d6bdfaf155df2aeb', 'read_media': '14cfa26a715d2927e5d31b93531a1bdd1be7f106f360883f62af5a75a94fa150'}}
WRITE_CLOSE_EVIDENCE={'board': '45d0614e4cb1b294c9d89412bdca4290db533701eca56f6f4affb44ed69048b3', 'driver': '3168f2f89e25cbf0b4ce52fda14838c5666ec55703b077066e55de5bfde93c4d', 'header': '2091af1cbe5d10db4d54867f7b3846fc3cd96437b9ae550dcea9546c28efbcde', 'split': 'de62144fdde6539b267414dd04a348268379bbdae075c05399d26634b70dfa9b', 'split_count': 136, 'runtime': '6a314dce780bb6e8686981ae5a0c597c3cca685f9c4296cd040c52ab262c1def', 'runtime_count': 2, 'prereqs': 'fa87f55fa889f5d89c8d1c1e31b432bd83cab8cd61a009dc572d168f8c7422e9', 'raw': {'match': 'd7873c75f6492f692100213b40b78086ef33f44a2f0b05bed3eae46e5d81aacc', 'bad_crc': '4e91c020667e019674b1207003b5ebccef0dde03891d023f47b07d31d018f442', 'write_media': 'db4b5a0246ecb65a2dff14b98946407c3a80ff72fcdc7b1ff07225cc6ffa7214', 'read_clean_mismatch': '3408359e4e6c537001fdbec40787b37a4da18394aa432d143e0dad42f04dc9d3', 'read_media': '6460f9efe8a3890f9b4f6e6be51c7221444e4e2ce30481f7a9fd7d22dddf26b5'}}
ERROR_CLOSE_EVIDENCE={'board': 'ceb03b78dd9ef9f1e201981a1e2d4ce4ae80b7df14131e1498be8ea5dc52b3ce', 'driver': 'b61b18d73d6c3580851e723fe28c32af9c1ce871962b71d586591f89f440043c', 'header': '2091af1cbe5d10db4d54867f7b3846fc3cd96437b9ae550dcea9546c28efbcde', 'split': 'de62144fdde6539b267414dd04a348268379bbdae075c05399d26634b70dfa9b', 'split_count': 136, 'runtime': '6a314dce780bb6e8686981ae5a0c597c3cca685f9c4296cd040c52ab262c1def', 'runtime_count': 2, 'prereqs': 'fa87f55fa889f5d89c8d1c1e31b432bd83cab8cd61a009dc572d168f8c7422e9', 'raw': {'match': 'd7873c75f6492f692100213b40b78086ef33f44a2f0b05bed3eae46e5d81aacc', 'bad_crc': '4e91c020667e019674b1207003b5ebccef0dde03891d023f47b07d31d018f442', 'write_media': 'db4b5a0246ecb65a2dff14b98946407c3a80ff72fcdc7b1ff07225cc6ffa7214', 'read_clean_mismatch': 'eeae70b8f88f772ab4fb917b427c40efb0ee88c85835beec5e75ec7e83614531', 'read_media': 'd46e4fe8ac108d807e417643bd858e3dbdd9ba60aea8b07572a5ffd3bf4b072d'}}
WRITE_MEDIA_CLOSE_EVIDENCE={'board': '5b7c21824e1600ba09cf2c8eae15b3edd41b5555a73d72853a612949c5190c54', 'driver': '5de0c22702ab16364ab5c006a711fbd022222c3c48c4fa08a2ee6d4885d56f8b', 'header': '2091af1cbe5d10db4d54867f7b3846fc3cd96437b9ae550dcea9546c28efbcde', 'split': 'de62144fdde6539b267414dd04a348268379bbdae075c05399d26634b70dfa9b', 'split_count': 136, 'runtime': '6a314dce780bb6e8686981ae5a0c597c3cca685f9c4296cd040c52ab262c1def', 'runtime_count': 2, 'prereqs': 'fa87f55fa889f5d89c8d1c1e31b432bd83cab8cd61a009dc572d168f8c7422e9', 'raw': {'match': 'd7873c75f6492f692100213b40b78086ef33f44a2f0b05bed3eae46e5d81aacc', 'bad_crc': '4e91c020667e019674b1207003b5ebccef0dde03891d023f47b07d31d018f442', 'write_media': '4ffe241c744ebcc44aead16cdbf2bfe5cc2e557c9d140531cdb32377952d43e0', 'read_clean_mismatch': 'eeae70b8f88f772ab4fb917b427c40efb0ee88c85835beec5e75ec7e83614531', 'read_media': 'd46e4fe8ac108d807e417643bd858e3dbdd9ba60aea8b07572a5ffd3bf4b072d'}}
SERVICE_EVIDENCE={'positive': {'board': 'd1cd94a6ea5b9ca5a400b85baa8fe76320f4efcc7947e47a649bd8f4efba8cc7', 'driver': '5de0c22702ab16364ab5c006a711fbd022222c3c48c4fa08a2ee6d4885d56f8b', 'header': '64cd5d53bad83a5a45db938bf5179f140da166f04380348334d1c3cd4f0fc53a', 'split': 'de62144fdde6539b267414dd04a348268379bbdae075c05399d26634b70dfa9b', 'split_count': 136, 'runtime': '6a314dce780bb6e8686981ae5a0c597c3cca685f9c4296cd040c52ab262c1def', 'runtime_count': 2, 'prereqs': 'fa87f55fa889f5d89c8d1c1e31b432bd83cab8cd61a009dc572d168f8c7422e9', 'raw': {'match': 'd7873c75f6492f692100213b40b78086ef33f44a2f0b05bed3eae46e5d81aacc', 'bad_crc': '4e91c020667e019674b1207003b5ebccef0dde03891d023f47b07d31d018f442', 'write_media': '4ffe241c744ebcc44aead16cdbf2bfe5cc2e557c9d140531cdb32377952d43e0', 'read_clean_mismatch': 'eeae70b8f88f772ab4fb917b427c40efb0ee88c85835beec5e75ec7e83614531', 'read_media': 'd46e4fe8ac108d807e417643bd858e3dbdd9ba60aea8b07572a5ffd3bf4b072d'}}, 'default-media': {'board': '238da7ef77e992a57fc894261cc59cf5fbcdf20f2289906be9642e8e5044cf49', 'driver': 'b61b18d73d6c3580851e723fe28c32af9c1ce871962b71d586591f89f440043c', 'header': '64cd5d53bad83a5a45db938bf5179f140da166f04380348334d1c3cd4f0fc53a', 'split': 'de62144fdde6539b267414dd04a348268379bbdae075c05399d26634b70dfa9b', 'split_count': 136, 'runtime': '6a314dce780bb6e8686981ae5a0c597c3cca685f9c4296cd040c52ab262c1def', 'runtime_count': 2, 'prereqs': 'fa87f55fa889f5d89c8d1c1e31b432bd83cab8cd61a009dc572d168f8c7422e9', 'raw': {'write_media': 'db4b5a0246ecb65a2dff14b98946407c3a80ff72fcdc7b1ff07225cc6ffa7214'}}}
STOCK_TMEM_EVIDENCE={'board': 'c8709f69d3b81715f515d69e9e94e0a65fa42fce93143b038d104beb046f4b5d', 'driver': '9f869b0a4e9c2798e195bce5ac806060bdfd294bcc3cd75045de0a03a83df727', 'header': 'eeb2a7a6dfabee31a24950fb05e519f931cc05af3ff4e683570a5249ecdac543', 'split': 'e86651f6e1e48d77dbbe0729ed72fe7aa8c5743c318ebdc28b07eb711b46eb83', 'split_count': 137, 'runtime': '6a314dce780bb6e8686981ae5a0c597c3cca685f9c4296cd040c52ab262c1def', 'runtime_count': 2, 'prereqs': 'f948646402bf947fbf9695196e6d9996914b3eda5d31c8bb70b5cdaeebf553e3', 'raw': {'match': '3c6c816cd2cb173bff861c972dda60746a83a20d75bfb70b134d8cc981021e41', 'bad_crc': '037a9521e428c6277a633378b04b00204097ddcc246894ea4482929453426474', 'write_media': '21635f90b48d7684560c0921d580670282d5b57bcda801d2a19be3017ffb5618', 'read_clean_mismatch': '7572a7a79f317f3d05c147514eb776cdc1d300977742105a45cab30887c70885', 'read_media': '0a5e2b7e75746a308a8de49566169de7c0ef79aae825186a00c2a889b2d879a7'}}
COLD_UPLOAD_EVIDENCE={'board': '58a72c9bc5edff60d2a042ad1dc7d333f53701fd00a7136c44944ccf3c56e7cb', 'driver': 'd471cc30a5e5dbdedac4b739a480c7608058ec1b26b7d67b2d51f94a5fd956c8', 'header': 'b585243c9c27624afcf92e1e5bcdb4764e847caa7826c398cbfe8eca2aaa426d', 'split': 'e86651f6e1e48d77dbbe0729ed72fe7aa8c5743c318ebdc28b07eb711b46eb83', 'split_count': 137, 'runtime': '6a314dce780bb6e8686981ae5a0c597c3cca685f9c4296cd040c52ab262c1def', 'runtime_count': 2, 'prereqs': 'f948646402bf947fbf9695196e6d9996914b3eda5d31c8bb70b5cdaeebf553e3', 'raw': {'match': 'f3681aa6d71c3c36d494e36cbf853645c6759e46375d1e13d771f5297db9db1b', 'bad_crc': '9f5a438f6dc14a522757e292eaf58e3d296cad6b050884d18b4e09731a409047', 'write_media': '6b6c2454ccfecf7055c4f60871af36f0c4f407d24901ee15555421ae61de90cb', 'read_clean_mismatch': '0d7d09fead0e5fddc9c7a1eb98ab2a5e4337c3b3a9a69e077121b2113bdc6e4f', 'read_media': '8e945c35492b9c96dc3f79eef3efa032cf385952cbc30cc66ae3e40e07c44330', 'boot_read_media': 'e93736365e95c32242700710ebf6397eed63ea7fd39053fe9874e6f3a082b823'}}
COLD_PRODUCT_EVIDENCE={'board': '24360c9511ae3ff6155def6c56c605a0638b4cae59aa251c0e8579726d88823a', 'driver': '90d1baebba5d871fd4770a8e5132e09a98f4d39bd8481dbbbcd59c7eff607da2', 'header': '88f1adfebac46caa2c95372c1b81ede3ca2d77a518ee2279369338f8bc0b9320', 'split': 'cd20fe6eed0085158dd874a7599a4a21679489d80b4607c6123b11e58aac3278', 'split_count': 136, 'runtime': '6a314dce780bb6e8686981ae5a0c597c3cca685f9c4296cd040c52ab262c1def', 'runtime_count': 2, 'prereqs': 'b1de3b497ca940fc82d1e536ec89573c0cc249d88c4440375f8db5c3e75f21ce', 'raw': {'match': 'a2daf755623a71f3a2d6e853fe5085917364d21311596ee05076fedfb1fb29f3', 'bad_crc': 'a1f2460feaa61962f56de8fabb38f7ee3cad0106a85893d0751c37b6d0681ffa', 'write_media': '1b6ddd5190bcdd57acc664758aaaf02103fe9aedf144bf3563fb0d3db9d75687', 'read_clean_mismatch': '7456a6fb65863ed3ba7750f68f81efff98e5bfc2fa0f9b8e410cfc50b5cf6d14', 'read_media': '2aed715aa4f92ceb9ab8e8d9411b2690f6f677c65ed2c6735676873afad1327e', 'boot_read_media': '5c78d3f804c2613ed5c0ea8b9a51bdef274f3d6c4d835a132f0ce2271bcb2c36'}}
MODES={"normal":(("match",()),("bad_crc",("bad-crc",)),("write_media",("write-media",)),
                 ("read_clean_mismatch",("read-clean-mismatch",)),("read_media",("read-media",))),
       "clean-mismatch":(("tmem_clean_mismatch",("clean-mismatch",)),)}

def need(ok,why):
    if not ok: raise ValueError(why)

def dig(p):
    with p.open("rb") as f: return hashlib.file_digest(f,"sha256").hexdigest()

def wrote(p,data):
    with p.open("x") as f: json.dump(data,f,indent=2,sort_keys=True)

def sha(data): return hashlib.sha256(data).hexdigest()

def checked(want):
    for p,h in want.items():
        need(p.is_file() and not p.is_symlink() and dig(p)==h,f"unpinned source role {p}")

def scan_reads(path,arguments,expected,*,opened_count):
    cmd=[]
    observed={}
    for line in path.read_text().splitlines():
        row=shlex.split(line)
        if not row: continue
        if row[0]=="C":
            need(len(row)==2,"invalid actual frontend invocation row")
            cmd.append(shlex.split(row[1]))
        elif row[0]=="S":
            p=Path(row[-1])
            need(len(row)==9 and p in expected and p not in observed and p.resolve(strict=True)==p and
                 p.stat().st_size==int(row[1]),"rolled forward unverified actual frontend role")
            observed[p]=dig(p)
    need(cmd==[list(map(str,arguments[1:]))] and observed==expected and len(observed)==opened_count,
         "actual opened source set differs")
    return {str(p):v for p,v in observed.items()}

def verify(scope,source,build,vr,ver,prior,inputs,expect,driver,mode,*,revoke=False,write_close=False,error_close=False,media_close=False,service_profile=None,stock_tmem=False,cold_upload=False,cold_tile=False):
    pins=COLD_PRODUCT_EVIDENCE if cold_tile else COLD_UPLOAD_EVIDENCE if cold_upload else STOCK_TMEM_EVIDENCE if stock_tmem else SERVICE_EVIDENCE[service_profile] if service_profile else WRITE_MEDIA_CLOSE_EVIDENCE if media_close else ERROR_CLOSE_EVIDENCE if error_close else WRITE_CLOSE_EVIDENCE if write_close else REVOKE_EVIDENCE if revoke else EVIDENCE[mode]
    folder=scope.path/mode; folder.mkdir()
    obj=folder/"obj"; include=vr/"include"; rtl=source/RTL
    inv=[ver,"--cc","--assert","--language","1800-2012","--x-initial","unique","--x-assign","unique",
         "-Wall","-DASSERTIONS","-DSIMULATION","-DVX_CFG_XLEN=64","-DVX_CFG_XLEN_64",
         *("-I"+str(p) for p in (build/"hw",rtl,rtl/"libs",rtl/"tmem",rtl/"tcu/v2")),
         source/"hw/unittest/verilator.vlt.in","--Mdir",obj,"--top-module",TOP,"--output-split","20000",*inputs]
    raw=scope.exec(mode+"-translate",inv,folder,maximum=180)
    need(not re.search(rb"(?im)^\s*%(?:warning|error)",raw),"native frontend diagnostic")
    wrote(folder/"actual-opens.json",scan_reads(obj/(MODEL+"__verFiles.dat"),inv,expect,
                                              opened_count=109 if cold_tile else 108 if cold_upload else 104 if stock_tmem else 103 if service_profile else 102 if write_close else 97))
    need(dig(obj/(MODEL+".h"))==pins["header"],"unbound actual generated ABI")
    scope.exec(mode+"-compile-driver",("/usr/bin/g++","-std=c++17","-O0","-Wall","-Wextra","-Werror","-pedantic",
        "-I"+str(obj),"-I"+str(source/DV),"-isystem",include,"-isystem",include/"vltstd","-c",driver,"-o","driver.o"),folder,maximum=90)
    fragment=folder/"split-no-pch.mk"; fragment.write_text(prior["FRAGMENT"])
    need(dig(fragment)==prior["FRAGMENT_SHA"],"unbound split recipe")
    archive=obj/(MODEL+"__ALL.a"); lib=obj/"libverilated.a"
    scope.exec(mode+"-compile-rtl",("/usr/bin/make","-C",obj,"-j1","-f",MODEL+".mk","-f",fragment,
        "VM_DEFAULT_RULES=0","VM_PARALLEL_BUILDS=1","OBJCACHE=","CXX=/usr/bin/g++","LINK=/usr/bin/g++",
        "AR=/usr/bin/ar --thin","OPT_FAST=-O0","OPT_SLOW=-O0",archive.name,lib.name),folder,maximum=900)
    need(not any(p.name.endswith((".gch",".pch","__ALL.cpp")) for p in obj.iterdir()),"unexpected unity or PCH build")
    prereqs={}
    for role,arc in (("split",archive),("runtime",lib)):
        with arc.open("rb") as f: need(f.read(8)==b"!<thin>\n","wrong archive form")
        rows=scope.exec(mode+"-"+role+"-members",("/usr/bin/ar","t",arc.relative_to(folder)),folder)
        names=rows.decode().splitlines()
        need(len(names)==len(set(names))==pins[role+"_count"] and sha(rows)==pins[role],
             "actual ordered compiler membership changed")
        for name in names:
            p=(folder/name).resolve(strict=True)
            need(p.parent==obj and p.suffix==".o" and name not in prereqs,"unbound actual object dependency")
            prereqs[name]=dig(p.with_suffix(".d"))
    wrote(folder/"compiler-dependencies.json",prereqs)
    need(dig(folder/"compiler-dependencies.json")==pins["prereqs"],"native dependency graph/bytes changed")
    exe=folder/MODEL
    scope.exec(mode+"-link",("/usr/bin/g++","driver.o",archive,lib,"-pthread","-lpthread","-latomic","-o",exe),folder)
    with exe.open("rb") as f: need(f.read(4)==b"\x7fELF" and os.access(exe,os.X_OK),"no fresh executable")
    outcome={}
    cases=(("write_media",("write-media",)),) if service_profile=="default-media" else MODES[mode]
    if cold_upload: cases=(*cases,("boot_read_media",("boot-read-media",)))
    for label,options in cases:
        run=scope.exec(label,(exe,*options),folder,maximum=90)
        need(sha(run)==pins["raw"][label],"fresh case differs from actual direct verified terminal")
        outcome[label]={"stdout_sha256":sha(run),"terminal":run.decode().strip()}
    checked(expect)
    return {"ordered_hdl":len(inputs),"actual_opens":len(expect),"actual_header":pins["header"],
            "compiler_prerequisites_sha256":pins["prereqs"],"binary_sha256":dig(exe),
            "opened_ledger_sha256":dig(folder/"actual-opens.json"),"cases":outcome}

def run(a):
    need(EVIDENCE is not None and SOURCE_PINS is not None,"P162 direct observations have not been sealed")
    source,build,out,vr,ver=(Path(getattr(a,k)).resolve(strict=True) for k in
        ("source_root","build_root","out_dir","verilator_root","verilator"))
    need(not build.is_relative_to(source) and out.is_relative_to(build) and build!=out and not any(out.iterdir()),
         "fresh exact out-of-tree checkout required")
    config=(build/"config.mk").read_text()
    need(re.search(r"^PROFILE\s*[:+?]?=\s*aigpu-b2-tile\s*$",config,re.M) and
         re.search(r"^XLEN\s*[:+?]?=\s*64\s*$",config,re.M),"requires configured RV64 tile profile")
    cold_tile=a.guarded_cold_product_tile
    cold_upload=a.guarded_cold_source_upload or cold_tile
    stock_tmem=a.stock_tmem_lease_service or cold_upload
    service_profile="positive" if a.guarded_export_service or stock_tmem else "default-media" if a.guarded_export_service_media_off else None
    media_close=a.close_paid_write_media_window or bool(service_profile)
    error_close=a.close_verified_read_error_window or media_close
    write_close=a.close_verified_write_window or error_close
    read_close=a.revoke_verify_window or write_close
    seeds={Path(p):v for p,v in SOURCE_PINS.items()}
    if a.mapped_kpair_route or read_close:
        seeds.update({
            Path('Makefile.in'):'c87086ea527eb7ac8d016027fd3ac9c2b9eb40a5f135019cb2e0a1f7d125b113',
            Path('hw/dv/hbm_de/check_tmem_retire_route_four_state.py'):'7fdc96eb2aeba35a9ed6db88ea4a0bdd5c30c934ec927e1e38cace5ec1d85458',
            Path('hw/dv/hbm_de/check_tmem_retire_route_mapped.py'):'a06a1823af0c7f95e13b881ae43ac2a69faa36a07ab2936cf7bf090fdf0b1105',
            Path('hw/dv/hbm_de/tb_tmem_retire_route_paid_four_state.sv'):'f6b9b55c69f17092e440be2c3883be177332ee2161efebab0a9071a65c3a80c7',
            Path('hw/rtl/dxa/v2/VX_dxa_v2_tmem_kpair_retire_route.sv'):'56a0f092eb32bed7005c661655bc59253c4857254c81479b9c1ecffc945eff4a',
        })
    if read_close:
        seeds.update({
            Path('Makefile.in'):'e3a98494ab72ad4070cd26998e0a251dc39289d48f5f40f9d2bd6e205d24d9ee',
            Path('hw/dv/hbm_de/check_p211_verify_window_owner.py'):'2658457c4cb1a35700afd45610df579e15037045a413ee530d538289d795f8b6',
            Path('hw/dv/hbm_de/project_p211_verify_window_leaf_test.py'):'61c8c35ba2b9f45bcda521ca408d4f157f888899cbaf7dc4d785155ac69bab0a',
            Path('hw/dv/hbm_de/project_p211_verify_window_revoke.py'):'5c88c27c642b63349cf8cd3bb3b8fee36a75a841531037fa0d05b31c1740aa57',
            Path('hw/rtl/dxa/v2/VX_dxa_v2_guarded_kpair_result_verify.sv'):'158d2c5765494bce9529541c99eb8ef8a0389991a5e3f63e089edd682f2f2878',
            Path('hw/rtl/dxa/v2/VX_dxa_v2_guarded_kpair_result_verify_owner.sv'):'ae98842e60ed29fed5e6a92dc44fc3bf246192885d6aee631bfa176d8bed8747',
        })
    if write_close:
        seeds.update({
            Path('Makefile.in'):'a2b601eb515052bfb2773b817f97f8a3a7b7290dae34962757b8b5adf9816367',
            Path('hw/dv/hbm_de/check_p212_write_window_close.py'):'8f7d493b5404d19c370a7ae87a8fb249b9fd45590bd205ab11b378f165870bfc',
            Path('hw/dv/hbm_de/project_p212_verified_write_close.py'):'a07383407efd032187bcabcc3b730df4118934c236c0184e8a2efc800977587d',
            Path('hw/dv/hbm_de/tb_verified_export_close_bind.sv'):'6c0d3ca2128d43d4b1e738941e3cde1a4c1bc8ad6f5150cad241c488fed6b1ed',
            Path('hw/dv/hbm_de/tb_write_authority_close_witness.sv'):'b625811ccd1e9faafb6803f4624cade1b2c3da9d70acaff0ce7349ea58cc7738',
            Path('hw/rtl/dxa/v2/VX_dxa_v2_guarded_gzip128_tmem_i8_kpair_native_export.sv'):'debe21a8e1b679ce48ca45ac64c3bd928ec34791fcf0a5ddec15810eae81f31f',
            Path('hw/rtl/dxa/v2/VX_dxa_v2_guarded_gzip128_tmem_i8_kpair_native_export_core.sv'):'fc505fd5ee52b7bce7fd911648635c84279d233f7a36325d33e1b5ddd375eef7',
            Path('hw/rtl/dxa/v2/VX_dxa_v2_guarded_kpair_result_verify.sv'):'927c1ae8e43376ace8f07e9fb014fc2ddfda472aecb0e2898016c801e1bde770',
            Path('hw/rtl/dxa/v2/VX_dxa_v2_guarded_kpair_result_verify_core.sv'):'3a624145577d942798f04a3151692b61535eec989be09ab35d83df3cea07bb2b',
            Path('hw/rtl/dxa/v2/VX_dxa_v2_hbm_result_write_grant.sv'):'499014ec48d6e87dbc262b1e21a51f84325d345f385abe9af860348e6d144487',
            Path('hw/rtl/dxa/v2/VX_dxa_v2_hbm_result_write_grant_core.sv'):'f8a390ad60b5f808d1dbacaee9a886f8e407850eeae20369d17af08d2bec9c52',
            Path('hw/rtl/dxa/v2/VX_dxa_v2_p161_write_authority_witness.sv'):'44cd0f098ddd047cd30e88451e4331c6231c606f54d371f1316cb64013496792',
            Path('hw/rtl/dxa/v2/VX_dxa_v2_p161_write_authority_witness_core.sv'):'f8c55af8f7b7fb77e4c55c86b8819858d2c2a6a02443082ddf4ce9722ac64b0e',
            Path('hw/rtl/dxa/v2/VX_dxa_v2_verified_export_close_bind.sv'):'f6a7306a4218ce2b6ef6b29697f2c9a2eee6e04ff79a7efd9ec60936505ae485',
        })
    if error_close:
        seeds.update({
            Path('Makefile.in'):'e551e240ee033a3dd4319923c6d521b85e7a0eb7110c8a36b28c6e460f3d8569',
            Path('hw/dv/hbm_de/check_p213_verified_error_close.py'):'4109debd339d1ac8299e59dcf668ce73068e22cbfbc9eac576496ffe1c37e94d',
            Path('hw/dv/hbm_de/check_p213_verified_error_close_mapped.py'):'8bd9635ba5cc127a79f2a4b571e26c1573b86ce35b03cbd0e84176d29fc1b0e6',
            Path('hw/dv/hbm_de/project_p213_verified_error_close.py'):'70311d97dd51d7d0c283cf7a15a5e8aa1f5b5cc3891f6a67db3fd877969ec534',
            Path('hw/dv/hbm_de/project_p213_verified_error_close_unit.py'):'b4004226f8d119632ab37b82afcf8b7245544cfe670fd253c543fd71daacad42',
            Path('hw/rtl/dxa/v2/VX_dxa_v2_verified_export_close_bind.sv'):'3d820f0119dffdf35a6234e179dadde8c244024c4334475771a61df4b7194712',
        })
    if media_close:
        seeds.update({
            Path('Makefile.in'):'7b7ae58aa2e5c91656b5c33fbbc208bd2133fbe3d5fd6f14c18e48ccd85bb261',
            Path('hw/dv/hbm_de/check_p214_paid_write_media_close.py'):'e576fc7a11cb1b9818575b14b6ec0194d818903132cc417d3a00548af24170e8',
            Path('hw/dv/hbm_de/check_p214_paid_write_media_close_mapped.py'):'69872af2c9a7f788538a8c7de14255b7804fb9edd23c4567a51b809d110c69da',
            Path('hw/dv/hbm_de/project_p214_paid_write_media_close.py'):'b52817649f026a17f13323cb90347225046a8f96bc0481956400894c0a8928df',
            Path('hw/dv/hbm_de/project_p214_paid_write_media_close_unit.py'):'b0b4dbd1b1f6968e9d3f5dadfbe0238e5e2970b11f3dda479fedbd2e08899d22',
            Path('hw/rtl/dxa/v2/VX_dxa_v2_verified_export_close_bind.sv'):'88a9676ea753f232f7c9a8e69fc0768f1aefd0f5f35f0357f390564f48af7986',
        })
    if service_profile:
        seeds.update({
            Path('Makefile.in'):'a328535d676fe3a553154cc5037964cc4057066fc1c6ea2b3ecde0b479d9373f',
            Path('hw/dv/hbm_de/project_p215_guarded_export_service.py'):'e2a651a1cb62dec957f493943478858417bc0b198451eb98a51e247ddaad6c45',
            Path('hw/rtl/dxa/v2/VX_dxa_v2_guarded_kpair_export_service.sv'):'afaf604db51944ef45d88cde9450068345fe7770c18f58eac83c1f1e37e13fd7',
        })
    if stock_tmem:
        seeds.update({
            Path('Makefile.in'):'15a99f8563bc5ba9c88f9a8d086de663fa100d1c8af7fc7538d5087c9f866455',
            Path('hw/dv/hbm_de/check_p216_tmem_kpair_lease_mapped.py'):'7713b59784d467bd4cffd530ba47e436938bde4413c82b6e03b1f101a907a1bb',
            Path('hw/dv/hbm_de/check_p216_tmem_kpair_lease_native.py'):'7428d7779a6276872e16696f1b57baff049a33b76c1ab31456f20df7bb2ea0b9',
            Path('hw/dv/hbm_de/project_p216_stock_tmem_lease.py'):'add67cc07028c490da5b12c89f6f603f4a278fae28aa52ef83641d110737574d',
            Path('hw/dv/hbm_de/tb_tmem_kpair_lease_stock.sv'):'88075cb02fc6fd13fed4c5b9c966642d1fbe5750cc6f697fb5e29ac6f4c6aea7',
            Path('hw/rtl/dxa/v2/VX_dxa_v2_stock_tmem_kpair_endpoint.sv'):'f099fdfda99ba97a35193c47f011a1162bc2df174513899f382dfb3335459abe',
            Path('hw/rtl/dxa/v2/VX_dxa_v2_tmem_kpair_lease.sv'):'be2b86b48f7be14aa39cd2e258a67edb58b9ed957634d9747a6aad5e0f0445fd',
        })
    if cold_upload:
        seeds.update({
            Path('Makefile.in'):'48109d52b7bfbd2c0910fe3e3c776cf38ee898d5e0e32dad4e6c97a1a0e919df',
            Path('hw/dv/hbm_de/check_p217_guarded_cold_import_gate_mapped.py'):'da900e9433506b58eb5a85e1633ce6d0c0b96f6aabcc884005b738efa9a395d4',
            Path('hw/dv/hbm_de/check_p217_guarded_cold_import_gate_native.py'):'4222a4106cfa69a059751b1c427711c701cddf17256edddbb370e5974f67a58e',
            Path('hw/dv/hbm_de/project_p217_guarded_cold_source_board.py'):'bcb3f687cfbf2adada3c1cf6ab8beedacae28e27755ab82731ca4c444d8cad5f',
            Path('hw/dv/hbm_de/project_p217_guarded_cold_source_driver.py'):'4b33e3e4d7b42dd81eef1a7ac3dee5bd22b9f7cd268f17fb7f37d7e6e2bb95cd',
            Path('hw/dv/hbm_de/tb_guarded_cold_import_gate.sv'):'d874305c6295ea3e09227b07d4395e5ccd79dc198d248802b2e8a73a995390cd',
            Path('hw/rtl/dxa/v2/VX_dxa_v2_guarded_cold_import_gate.sv'):'2454a97a90d9816a3d341d215ff1c919c801727b68e87a2f71e1bb279471fbc1',
            Path('hw/rtl/dxa/v2/VX_dxa_v2_guarded_cold_source_fence.sv'):'9a48d22e4db5f572502b7df877cd7bf9553517ed01a076ebab56dcb6062f69f6',
            Path('hw/rtl/dxa/v2/VX_dxa_v2_guarded_tensor_cold_source_service.sv'):'d33048c161b60dfb2828fd6627b6397f254f5541f67fa2443659d6f553bdce14',
            Path('hw/rtl/hbm3e/VX_hbm3e_guarded_boot_provisioner.sv'):'f005fd772f19b17aeb33ccb9c01a874214d3aa255c21cb0e67ab03d4146f6ba8',
        })
    if cold_tile:
        seeds.update({
            Path('Makefile.in'):'2983660789697d89b831701d10bd2554b0db3a27757dd79fa8b44b9f9f2bdca9',
            Path('hw/dv/hbm_de/project_p218_cold_kpair_tile_board.py'):'049fa5e29d7f9c80aae773d01d632543e400d1e3493c090bd4f9fc00cad8a3e3',
            Path('hw/dv/hbm_de/project_p218_cold_kpair_tile_driver.py'):'957a46b7931f8575d90dac91847ed8b0656f8cd990e5bf705f3d9ed8196aa788',
            Path('hw/rtl/dxa/v2/VX_dxa_v2_guarded_cold_kpair_tile.sv'):'c1b3d9c483f4498c39da64f5f7cc9382a6ed821024964c582912b873fd45e037',
            Path('hw/rtl/dxa/v2/VX_dxa_v2_guarded_kpair_export_service.sv'):'9037a054933fd29948ec03023b1cf501ec2fb4209ab58c7b7f1e3a890561ff78',
        })
    checked({source/p:v for p,v in seeds.items()})
    prev=runpy.run_path(str(source/PREV)); prior=runpy.run_path(str(source/PRIOR))
    scoped=runpy.run_path(str(source/SCOPE))
    ordered,implicit,stock=prev["stock"](source)
    roles=seeds|stock
    this=Path(__file__).resolve().relative_to(source); roles[this]=dig(source/this)
    tracked={source/p:v for p,v in roles.items()}; checked(tracked)
    kit=vr.parents[1]
    need(vr==kit/"share/verilator" and ver==kit/"bin/verilator","unbound Verilator tool root")
    tools={kit/p:v for p,v in scoped["TOOL_FILES"].items()}
    native={Path(p):v for p,v in (scoped["NATIVE_EXECUTABLES"]|prior["AUX_TOOLS"]).items()}
    support={vr/"include"/p:dig(vr/"include"/p) for p in prior["SUPPORT"]}
    need(sha("".join(f"{v}  {p.name}\n" for p,v in support.items()).encode())==prior["SUPPORT_SHA"],
         "native compact support closure differs")
    support[vr/"include/verilated.mk"]=prior["MAKE_RULES_SHA"]
    checked(tools|support)
    need(all(dig(p)==v for p,v in native.items()),"native tools changed")
    tmp=out/"tmp";tmp.mkdir()
    env={k:os.environ[k] for k in ("PATH","HOME") if k in os.environ}
    env.update(LC_ALL="C",CCACHE_DISABLE="1",PYTHONDONTWRITEBYTECODE="1",VERILATOR_ROOT=str(vr),TMPDIR=str(tmp))
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    scope=scoped["ScopedRun"](out,env)
    head=prior["checkout"](scope,source,roles,"before")
    need(re.match(rb"Verilator 5\.050(?:\s|$)",scope.exec("version",(ver,"--version"),out)),"wrong translator version")
    stage=out/"generated";stage.mkdir()
    board=stage/(TOP+".sv")
    driver=stage/(TOP+".cpp")
    stock_mount=stage/"p159_stock_tmem_fixture.sv"
    variant=stage/"mismatch"/BASE_BANK.name
    ancestor=stage/"p160"; ancestor.mkdir()
    p160_board=ancestor/"tb_p160_guarded_gzip128_tmem_retired.sv"
    p160_driver=ancestor/"tb_p160_guarded_gzip128_tmem_retired.cpp"
    intermediate=stage/"p161"; intermediate.mkdir()
    old_verify_board=intermediate/"p162-board.sv" if read_close else board
    old_verify_driver=intermediate/"p162-driver.cpp" if read_close else driver
    p161_board=intermediate/"tb_p161_guarded_gzip128_tmem_export.sv"
    p161_driver=intermediate/"tb_p161_guarded_gzip128_tmem_export.cpp"
    P=prev["PROJ"]
    F=prev["FROM"]
    for name,helper,source_path,dst,want in (
        ("bind-stock",P,source/F,stock_mount,prev["FIXTURE"]),
        ("derive-p160-board",PROJ_BOARD,source/BOARD,p160_board,EVIDENCE["projected"]["p160_board"]),
        ("derive-export-board",PROJ_EXPORT_BOARD,p160_board,p161_board,EVIDENCE["projected"]["p161_board"]),
        ("derive-verify-board",PROJ_VERIFY_BOARD,p161_board,old_verify_board,EVIDENCE["projected"]["board"]),
        ("derive-p160-driver",PROJ_DRV,source/DRIVER,p160_driver,EVIDENCE["projected"]["p160_driver"]),
        ("derive-export-driver",PROJ_EXPORT_DRIVER,p160_driver,p161_driver,EVIDENCE["projected"]["p161_driver"]),
        ("derive-verify-driver",PROJ_VERIFY_DRIVER,p161_driver,old_verify_driver,EVIDENCE["projected"]["driver"]),
        ("derive-mismatch",PROJ_MISMATCH,source/BASE_BANK,variant,EVIDENCE["projected"]["mismatch"]),
    ):
        scope.exec(name,(sys.executable,"-B",source/helper,"--source",source_path,"--out",dst),stage)
        need(dig(dst)==want,"wrong source-derived verify fixture")
    if read_close:
        p211_board=intermediate/"p211-board.sv" if write_close else board
        p211_driver=intermediate/"p211-driver.cpp" if write_close else driver
        projector=source/DV/"project_p211_verify_window_revoke.py"
        for role,current,target in (("board",old_verify_board,p211_board),("driver",old_verify_driver,p211_driver)):
            scope.exec("project-revoke-"+role,(sys.executable,"-I","-S","-B",projector,
                "--role",role,"--source",current,"--out",target),stage)
            need(dig(target)==REVOKE_EVIDENCE[role],"changed actual readback closeout projection")
    close_extras=[]
    if write_close:
        p212_board=intermediate/"p212-board.sv" if error_close else board
        p212_driver=intermediate/"p212-driver.cpp" if error_close else driver
        projector=source/DV/"project_p212_verified_write_close.py"
        for role,current,target in (("board",p211_board,p212_board),("driver",p211_driver,p212_driver)):
            scope.exec("project-write-close-"+role,(sys.executable,"-I","-S","-B",projector,
                "--source",current,"--out",target,"--role",role),stage)
            need(dig(target)==WRITE_CLOSE_EVIDENCE[role],"changed actual P212 authority projection")
        close_extras=[RTL/"dxa/v2"/r for r in (
            "VX_dxa_v2_hbm_result_write_grant_core.sv",
            "VX_dxa_v2_p161_write_authority_witness_core.sv",
            "VX_dxa_v2_guarded_kpair_result_verify_core.sv",
            "VX_dxa_v2_guarded_gzip128_tmem_i8_kpair_native_export_core.sv",
            "VX_dxa_v2_verified_export_close_bind.sv",
        )]
    if error_close:
        p213_board=intermediate/"p213-board.sv" if media_close else board
        p213_driver=intermediate/"p213-driver.cpp" if media_close else driver
        projector=source/DV/"project_p213_verified_error_close.py"
        for role,current,target in (("board",p212_board,p213_board),("driver",p212_driver,p213_driver)):
            scope.exec("project-verified-error-close-"+role,(sys.executable,"-I","-S","-B",projector,
                "--source",current,"--out",target,"--role",role),stage)
            need(dig(target)==ERROR_CLOSE_EVIDENCE[role],"changed actual verified error cleanup projection")
    if media_close:
        p215_driver=intermediate/"p215-driver.cpp" if stock_tmem else driver
        p214_board=intermediate/"p214-board.sv" if service_profile else board
        projector=source/DV/"project_p214_paid_write_media_close.py"
        for role,current,target in (("board",p213_board,p214_board),("driver",p213_driver,p215_driver)):
            scope.exec("project-paid-write-media-close-"+role,(sys.executable,"-I","-S","-B",projector,
                "--source",current,"--out",target,"--role",role),stage)
            need(dig(target)==WRITE_MEDIA_CLOSE_EVIDENCE[role],"changed actual WRITE_MEDIA cleanup projection")
    service=RTL/"dxa/v2"/"VX_dxa_v2_guarded_kpair_export_service.sv"
    if service_profile:
        p215_board=intermediate/"p215-board.sv" if stock_tmem else board
        projector=source/DV/"project_p215_guarded_export_service.py"
        opts=["--default-write-media"] if service_profile=="default-media" else []
        scope.exec("project-guarded-export-service-board",(sys.executable,"-I","-S","-B",projector,
            "--source",p214_board,"--out",p215_board,*opts),stage)
        if opts:
            p215_driver=p213_driver
        need(dig(p215_board)==SERVICE_EVIDENCE[service_profile]["board"] and
             dig(p215_driver)==SERVICE_EVIDENCE[service_profile]["driver"],"changed tracked export service projection")
        driver=p215_driver if not stock_tmem else driver
    if stock_tmem:
        p216_board=intermediate/"p216-board.sv" if cold_upload else board
        p216_driver=intermediate/"p216-driver.cpp" if cold_upload else driver
        projector=source/DV/"project_p216_stock_tmem_lease.py"
        for role,current,target in (("board",p215_board,p216_board),("driver",p215_driver,p216_driver)):
            scope.exec("project-stock-tmem-lease-"+role,(sys.executable,"-I","-S","-B",projector,
                "--source",current,"--out",target,"--role",role),stage)
            need(dig(target)==STOCK_TMEM_EVIDENCE[role],"changed actual stock setup projection")
    if cold_upload:
        p217_board=intermediate/"p217-board.sv" if cold_tile else board
        p217_driver=intermediate/"p217-driver.cpp" if cold_tile else driver
        for role,current,target in (("board",p216_board,p217_board),("driver",p216_driver,p217_driver)):
            projector=source/DV/f"project_p217_guarded_cold_source_{role}.py"
            scope.exec("project-guarded-cold-source-"+role,(sys.executable,"-I","-S","-B",projector,
                "--source",current,"--out",target),stage)
            need(dig(target)==COLD_UPLOAD_EVIDENCE[role],"changed actual cold stock source projection")
    if cold_tile:
        for role,current,target in (("board",p217_board,board),("driver",p217_driver,driver)):
            projector=source/DV/f"project_p218_cold_kpair_tile_{role}.py"
            scope.exec("project-cold-kpair-tile-"+role,(sys.executable,"-I","-S","-B",projector,
                "--source",current,"--out",target),stage)
            need(dig(target)==COLD_PRODUCT_EVIDENCE[role],"changed actual product tile projection")
    extra=[prev[k] for k in ("PKG","KPAIR","OWNER","TOP_RTL")]+[OWNER,ROUTE,BINDER,WINDOW]
    inc=vr/"include"
    base={source/p:tracked[source/p] for p in (*ordered,*implicit,*extra,GRANT,EXPORT,MOUNT,WITNESS,READ_OWNER,READ_COMPANION)}|{board:dig(board),stock_mount:dig(stock_mount)}
    base.update({p:tools[p] for p in (ver.with_name("verilator_bin"),inc/"verilated_std.sv",inc/"verilated_std_waiver.vlt")})
    base.update({source/p:tracked[source/p] for p in close_extras})
    if service_profile:
        base[source/service]=tracked[source/service]
    if stock_tmem:
        lease_parts=[source/RTL/"dxa/v2"/module for module in (
            "VX_dxa_v2_tmem_kpair_lease.sv","VX_dxa_v2_stock_tmem_kpair_endpoint.sv")]
        del base[stock_mount]
        base.update({p:tracked[p] for p in lease_parts})
    if cold_upload:
        cold_roles=[source/Path(p) for p in ['hw/rtl/hbm3e/VX_hbm3e_guarded_boot_provisioner.sv', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_cold_source_fence.sv', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_tensor_cold_source_service.sv', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_cold_import_gate.sv']]
        base.update({p:tracked[p] for p in cold_roles})
    if cold_tile:
        product=source/RTL/"dxa/v2"/"VX_dxa_v2_guarded_cold_kpair_tile.sv"
        base[product]=tracked[product]
    result={}
    for mode in (('normal',) if read_close else MODES):
        chosen=[source/p for p in (*ordered,*extra)]+[stock_mount,source/GRANT,source/EXPORT,source/MOUNT,source/WITNESS,source/READ_OWNER,source/READ_COMPANION,board]
        if write_close:
            binder=source/close_extras[-1]
            cores={p.name.removesuffix("_core.sv")+".sv":source/p for p in close_extras[:-1]}
            ordered=[]
            for role in chosen[:-1]:
                if role.name in cores:
                    ordered.append(cores[role.name])
                ordered.append(role)
            need(set(cores.values()).issubset(ordered),"missing exact original facade inputs")
            chosen=[*ordered,binder,*([source/service] if service_profile else []),board]
        expected=dict(base)
        if stock_tmem:
            position=chosen.index(stock_mount)
            chosen[position:position+1]=lease_parts
        if cold_upload:
            chosen[-1:]=[*cold_roles,*([product] if cold_tile else []),board]
        if mode=="clean-mismatch":
            chosen[chosen.index(source/BASE_BANK)]=variant
            del expected[source/BASE_BANK]
            expected[variant]=dig(variant)
        need(len(chosen)==len(set(chosen))==(103 if cold_tile else 102 if cold_upload else 98 if stock_tmem else 97 if service_profile else 96 if write_close else 91),"unexpected ordered file roles")
        result[mode]=verify(scope,source,build,vr,ver,prior,chosen,expected,driver,mode,revoke=read_close,write_close=write_close,error_close=error_close,media_close=media_close,service_profile=service_profile,stock_tmem=stock_tmem,cold_upload=cold_upload,cold_tile=cold_tile)
        result[mode]["custody"]=scoped["archive_phase"](scope,mode)
        if cold_tile:
            rtl=source/RTL
            output=scope.exec("public-product-strict-lint",(ver,"--lint-only","--assert",
                "--language","1800-2012","-Wall","-DASSERTIONS","-DSIMULATION","-DVX_CFG_XLEN=64",
                "-DVX_CFG_XLEN_64",*("-I"+str(p) for p in (build/"hw",rtl,rtl/"libs",rtl/"tmem",rtl/"tcu/v2")),
                source/"hw/unittest/verilator.vlt.in","--top-module","VX_dxa_v2_guarded_cold_kpair_tile",
                *[p for p in chosen if p!=board]),scope.path,maximum=180)
            need(not re.search(rb"(?im)^\s*%(?:warning|error)",output),"product-boundary strict lint diagnostic")
    need(prior["checkout"](scope,source,roles,"after")==head,"exact checkout drift")
    checked(tracked|tools|support)
    need(all(dig(p)==v for p,v in native.items()),"native tools changed after proof")
    wrote(out/"summary.json",{"outcome":"pass","checkout_head":head,"steps":scope.steps,"modes":result,
          "storage":{"initial_available_bytes":scope.start,"minimum_sampled_available_bytes":scope.min_free,
                     "maximum_sampled_artifact_bytes":scope.peak}})
    profile="P218" if cold_tile else "P217" if cold_upload else "P216" if stock_tmem else "P215" if service_profile else "P214" if media_close else "P213" if error_close else "P212" if write_close else "P211" if a.revoke_verify_window else "P210" if a.mapped_kpair_route else "P162"
    print(f"{profile} configured evidence: {out/'summary.json'}")

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    for n in ("source-root","build-root","out-dir","verilator","verilator-root"):
        p.add_argument("--"+n,required=True)
    profiles=p.add_mutually_exclusive_group()
    profiles.add_argument("--mapped-kpair-route",action="store_true")
    profiles.add_argument("--revoke-verify-window",action="store_true")
    profiles.add_argument("--close-verified-write-window",action="store_true")
    profiles.add_argument("--close-verified-read-error-window",action="store_true")
    profiles.add_argument("--close-paid-write-media-window",action="store_true")
    profiles.add_argument("--guarded-export-service",action="store_true")
    profiles.add_argument("--guarded-export-service-media-off",action="store_true")
    profiles.add_argument("--stock-tmem-lease-service",action="store_true")
    profiles.add_argument("--guarded-cold-source-upload",action="store_true")
    profiles.add_argument("--guarded-cold-product-tile",action="store_true")
    run(p.parse_args())
