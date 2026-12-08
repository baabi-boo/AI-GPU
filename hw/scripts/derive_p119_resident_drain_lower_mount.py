#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive only the optional lower P119 endpoint, lane and storage backend."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys


RECIPE = "p119-typed-resident-drain-lower-mount-v1"
RESIDENCY = (
    "VX_l2_sector_residency_drain.sv",
    "4324a6421c33420fc05d698bdbdc25dfaf01d6cdc1ad26f193d1d0614423789e",
)
# Role metadata: original repo path/SHA/length, exact output name/SHA/length.
SPECS = {'endpoint': ('hw/rtl/coherence/l2_slc/VX_l2_paired_sector_backing_endpoint.sv',
              'bc12ce88a1389768af02efe43bb2159d14c2de77c46556f82b73a488f2052ffc',
              18725,
              'VX_l2_paired_sector_resident_drain_endpoint.sv',
              '5ae3811d61dee2fd7f240e3e2fc9cf80445c8389cff4193639355d3ab22f232e',
              21602),
 'lane': ('hw/rtl/coherence/l2_slc/VX_l2_coherent_typed_storage_lane.sv',
          'd4614f5fcddcb2493129e8bbdbcf2f8937124a8f9ec375d488fa4e276ce26690',
          22516,
          'VX_l2_coherent_typed_resident_drain_lane.sv',
          '1cfdfbe393dbb1e70abca21e24aa0525b8f257b01ef323e620a4873f65fbcea0',
          25564),
 'backend': ('hw/rtl/ucie/bridge/VX_p2_typed_rs_storage_backend_top.sv',
             'b5e588a50f060c930425588f615c914f57fb919614e872da393466ccaed8d289',
             9780,
             'VX_p2_typed_rs_resident_drain_backend_top.sv',
             '1c71b4af61ff2242d40581377e0967f0fc175b6c65a4e59cf2cac22474f343a4',
             9923)}
EDITS = {'endpoint': (('E00_PROFILE',
               '// P116 keeps authority for old dirty rows and consumes dedicated write\n'
               "// receipts, not the caller's READ result or a posted request handshake.\n",
               '// The residency leaf owns dirty rows and consumes dedicated write receipts,\n'
               "// not the caller's READ result or a posted request handshake. Only the new\n"
               '// qualified lower-sector read can drain its own retained dirty SRAM row.\n'),
              ('E01_NAME',
               'module VX_l2_paired_sector_backing_endpoint #(\n',
               'module VX_l2_paired_sector_resident_drain_endpoint #(\n'),
              ('E02_TYPED_CONTRACT',
               "    localparam logic [1:0] READ = 2'd0, INSTALL_CLEAN = 2'd1, WRITE_HIT = 2'd2;\n"
               '    // 1/2 are public misses only for WRITE_HIT. 3 is the local P116 install\n'
               '    // terminal internally, and public READ_FILLED only after matching it.\n'
               "    localparam logic [3:0] READ_HIT = 4'd0, WRITE_LINE_MISS = 4'd1, WRITE_SECTOR_MISS = 4'd2,\n"
               "        READ_FILLED = 4'd3, DIRTY_WRITTEN = 4'd4, BAD_CMD = 4'd5, PARTITION_REJECTED = 4'd6,\n"
               "        TAG_INTEGRITY = 4'd8, BANK_INTEGRITY = 4'd9, WB_FAILED = 4'd10, MEDIA_READ_ERROR = 4'd11,\n"
               "        ADDRESS_REJECT = 4'd12, ENDPOINT_PROTOCOL_ERROR = 4'd13;\n",
               "    localparam logic [1:0] READ = 2'd0, INSTALL_CLEAN = 2'd1, WRITE_HIT = 2'd2,\n"
               "        READ_CLEAN_IF_DIRTY = 2'd3;\n"
               '    // 1/2 are public misses only for WRITE_HIT. 3 is the local install\n'
               '    // terminal internally, and public READ_FILLED only after matching it.\n'
               "    localparam logic [3:0] READ_HIT = 4'd0, WRITE_LINE_MISS = 4'd1, WRITE_SECTOR_MISS = 4'd2,\n"
               "        READ_FILLED = 4'd3, DIRTY_WRITTEN = 4'd4, BAD_CMD = 4'd5, PARTITION_REJECTED = 4'd6,\n"
               "        TAG_INTEGRITY = 4'd8, BANK_INTEGRITY = 4'd9, WB_FAILED = 4'd10, MEDIA_READ_ERROR = 4'd11,\n"
               "        ADDRESS_REJECT = 4'd12, ENDPOINT_PROTOCOL_ERROR = 4'd13, READ_CLEANED = 4'd14,\n"
               "        RESIDENT_DRAIN_FAILED = 4'd15;\n"),
              ('E03_SCOPED_NEW_OP',
               "    wire address_ok = cmd_addr[5:0] == 6'd0 && home == 1'(SLICE_INDEX)\n"
               "        && {1'b0, cmd_addr} >= {1'b0, WINDOW_BASE}\n"
               "        && byte_end <= {1'b0, WINDOW_END} && byte_end <= APERTURE_END;\n"
               '    wire operation_ok = cmd_op == READ || cmd_op == WRITE_HIT;\n',
               "    wire address_ok = cmd_addr[5:0] == 6'd0 && home == 1'(SLICE_INDEX)\n"
               '        && (cmd_op != READ_CLEAN_IF_DIRTY || !cmd_addr[6])\n'
               "        && {1'b0, cmd_addr} >= {1'b0, WINDOW_BASE}\n"
               "        && byte_end <= {1'b0, WINDOW_END} && byte_end <= APERTURE_END;\n"
               '    wire operation_ok = cmd_op == READ || cmd_op == WRITE_HIT\n'
               "        || (cmd_op == READ_CLEAN_IF_DIRTY && cmd_data == '0);\n"
               '    wire resident_read = op_q == READ_CLEAN_IF_DIRTY;\n'
               '    wire access_read = op_q == READ || resident_read;\n'),
              ('E04_REAL_RESIDENCY',
               '    VX_l2_sector_residency u_residency (\n',
               '    VX_l2_sector_residency_drain u_residency (\n'),
              ('E05_QUALIFIED_LEAF_RESULTS',
               '    wire leaf_integrity = leaf_rsp_status == TAG_INTEGRITY || leaf_rsp_status == BANK_INTEGRITY;\n'
               '    wire leaf_read_result = state_q == WAIT_ACCESS && op_q == READ\n'
               '        && (leaf_rsp_status == READ_HIT || leaf_miss || leaf_integrity);\n'
               '    wire leaf_write_result = state_q == WAIT_ACCESS && op_q == WRITE_HIT\n'
               '        && (leaf_rsp_status == DIRTY_WRITTEN || leaf_miss || leaf_integrity);\n'
               '    wire leaf_install_result = state_q == WAIT_INSTALL && install_qualified_q\n'
               '        && (leaf_rsp_status == READ_FILLED || leaf_integrity || leaf_rsp_status == WB_FAILED);\n'
               "    wire leaf_result_shape = (leaf_rsp_status == READ_HIT || leaf_rsp_data == '0)\n"
               '        && (leaf_rsp_status == READ_HIT || leaf_rsp_dirty == (leaf_rsp_status == DIRTY_WRITTEN))\n'
               '        && (!leaf_rsp_ecc_ue || leaf_rsp_status == BANK_INTEGRITY);\n',
               '    wire leaf_integrity = leaf_rsp_status == TAG_INTEGRITY || leaf_rsp_status == BANK_INTEGRITY;\n'
               '    wire leaf_drain_terminal = leaf_rsp_status == READ_CLEANED || leaf_rsp_status == '
               'RESIDENT_DRAIN_FAILED;\n'
               '    wire leaf_read_data = leaf_rsp_status == READ_HIT || leaf_rsp_status == READ_CLEANED;\n'
               '    wire leaf_read_result = state_q == WAIT_ACCESS && access_read\n'
               '        && ((leaf_rsp_status == READ_HIT && (!resident_read || !leaf_rsp_dirty))\n'
               '            || leaf_miss || leaf_integrity || (resident_read && leaf_drain_terminal));\n'
               '    wire leaf_write_result = state_q == WAIT_ACCESS && op_q == WRITE_HIT\n'
               '        && (leaf_rsp_status == DIRTY_WRITTEN || leaf_miss || leaf_integrity);\n'
               '    wire leaf_install_result = state_q == WAIT_INSTALL && install_qualified_q\n'
               '        && (leaf_rsp_status == READ_FILLED || leaf_integrity || leaf_rsp_status == WB_FAILED);\n'
               "    wire leaf_result_shape = (leaf_read_data || leaf_rsp_data == '0)\n"
               '        && (leaf_rsp_status == READ_HIT || leaf_rsp_dirty == (leaf_rsp_status == DIRTY_WRITTEN))\n'
               '        && (!leaf_rsp_ecc_ue || leaf_rsp_status == BANK_INTEGRITY)\n'
               '        && (leaf_rsp_status != RESIDENT_DRAIN_FAILED || leaf_parked);\n'),
              ('E06_EXCLUSIVE_RESIDENT_ROUTE',
               '    // Keep using the captured offer until accepted. Once a clean READ has\n'
               '    // paid, the active install alone may offer old victim writes; there is\n'
               '    // no same-slice demand/victim competition for the one typed owner.\n'
               '    wire read_offer = !reset && state_q == OFFER_READ;\n'
               '    wire write_path = !reset && state_q == WAIT_INSTALL;\n',
               '    // Keep using the captured offer until accepted. An already issued\n'
               '    // access may drain its hit only for the reserved read subtype. The\n'
               "    // install's original victim WRITE route is separate. Never mask the\n"
               "    // leaf's incoming receipt valid by either route; it must see stale heads.\n"
               '    wire read_offer = !reset && state_q == OFFER_READ;\n'
               '    wire drain_write_path = !reset && state_q == WAIT_ACCESS && resident_read;\n'
               '    wire write_path = (!reset && state_q == WAIT_INSTALL) || drain_write_path;\n'),
              ('E07_PUBLIC_CLEAN_DATA',
               '    assign rsp_data = rsp_valid && (result_q == READ_HIT || result_q == READ_FILLED) ? payload_q : '
               "'0;\n",
               '    assign rsp_data = rsp_valid && (result_q == READ_HIT || result_q == READ_FILLED\n'
               "        || result_q == READ_CLEANED) ? payload_q : '0;\n"),
              ('E08_MISS_REUSES_DEMAND_READ',
               '                        if (op_q == READ && leaf_miss) begin\n',
               '                        if (access_read && leaf_miss) begin\n'),
              ('E09_CAPTURE_REAL_CLEAN_RESULT',
               '                            if (leaf_rsp_status == READ_HIT)\n'
               '                                payload_q <= leaf_rsp_data;\n',
               '                            if (leaf_read_data)\n'
               '                                payload_q <= leaf_rsp_data;\n'),
              ('E10_DRAIN_ASSERT_HISTORY',
               '    logic check_success_q, check_error_q, check_install_q, check_rejected_q;\n'
               '    p2_backing_mem_req_t check_req_q;\n',
               '    logic check_success_q, check_error_q, check_install_q, check_rejected_q;\n'
               '    logic check_drain_payment_q, check_drain_payment_error_q, check_drain_result_q;\n'
               '    p2_backing_mem_req_t check_req_q;\n'),
              ('E11_DRAIN_ASSERT_RESET',
               "            check_rejected_q <= 1'b0;\n            check_req_q <= '0;\n",
               "            check_rejected_q <= 1'b0;\n"
               "            check_drain_payment_q <= 1'b0;\n"
               "            check_drain_payment_error_q <= 1'b0;\n"
               "            check_drain_result_q <= 1'b0;\n"
               "            check_req_q <= '0;\n"),
              ('E12_DRAIN_ASSERT_SAMPLING',
               '            check_rejected_q <= cmd_pay && (!operation_ok || cmd_partition != TRUSTED_PARTITION || '
               '!address_ok);\n'
               '            if (p2_req_out.valid && !p2_req_ready)\n',
               '            check_rejected_q <= cmd_pay && (!operation_ok || cmd_partition != TRUSTED_PARTITION || '
               '!address_ok);\n'
               '            check_drain_result_q <= leaf_pay && leaf_drain_terminal;\n'
               '            if (cmd_pay) begin\n'
               "                check_drain_payment_q <= 1'b0;\n"
               "                check_drain_payment_error_q <= 1'b0;\n"
               '            end\n'
               '            if (drain_write_path && write_receipt_valid && write_receipt_ready) begin\n'
               '                assert (!check_drain_payment_q && write_receipt_addr == addr_q && write_receipt_id '
               '== id_q\n'
               "                    && write_receipt_partition == partition_q && write_receipt_strobe == '1);\n"
               "                check_drain_payment_q <= 1'b1;\n"
               "                check_drain_payment_error_q <= write_receipt_status != 3'd0;\n"
               '            end\n'
               '            if (p2_req_out.valid && !p2_req_ready)\n'),
              ('E13_DRAIN_ASSERT_OBLIGATIONS',
               '            if (leaf_wb_req.valid || write_receipt_ready)\n'
               '                assert (state_q == WAIT_INSTALL && install_qualified_q && !read_owed_q && '
               '!read_offer);\n'
               '            if (rsp_valid) begin\n'
               '                if (rsp_status != READ_HIT && rsp_status != READ_FILLED)\n'
               "                    assert (rsp_data == '0);\n",
               '            if (leaf_wb_req.valid || write_receipt_ready)\n'
               '                assert (((state_q == WAIT_INSTALL && install_qualified_q) || drain_write_path)\n'
               '                    && !read_owed_q && !read_offer);\n'
               '            if (leaf_cmd_valid && leaf_cmd_op == READ_CLEAN_IF_DIRTY)\n'
               "                assert (state_q == OFFER_ACCESS && !read_owed_q && addr_q[6:0] == '0 && "
               "leaf_cmd_data == '0);\n"
               '            if (drain_write_path && leaf_wb_req.valid)\n'
               '                assert (p2_req_out == leaf_wb_req && p2_req_out.is_write && !p2_req_out.poison\n'
               '                    && p2_req_out.txn_id == id_q && p2_req_out.addr == addr_q\n'
               "                    && p2_req_out.mig_part_id == partition_q && p2_req_out.wstrb == '1);\n"
               '            if (leaf_pay && leaf_drain_terminal)\n'
               '                assert (drain_write_path && check_drain_payment_q\n'
               '                    && (leaf_rsp_status == RESIDENT_DRAIN_FAILED) == '
               'check_drain_payment_error_q);\n'
               '            if (check_drain_result_q)\n'
               '                assert (rsp_valid && !rsp_dirty && !rsp_ecc_ue\n'
               '                    && rsp_status == (check_drain_payment_error_q ? RESIDENT_DRAIN_FAILED : '
               'READ_CLEANED)\n'
               '                    && (!check_drain_payment_error_q || parked));\n'
               '            if (rsp_valid) begin\n'
               '                if (rsp_status != READ_HIT && rsp_status != READ_FILLED && rsp_status != '
               'READ_CLEANED)\n'
               "                    assert (rsp_data == '0);\n")),
 'lane': (('L00_PROFILE',
           '// Reuse the paired endpoint for normal reads and resident dirty writes. Only\n'
           '// an already accepted, authorized PUTM whose endpoint reports a sector/line\n',
           '// The trusted directory may authorize a retained dirty-sector GETS drain.\n'
           '// Other reads and resident PUTM retain their original endpoint behavior. Only\n'
           '// an already accepted, authorized PUTM whose endpoint reports a sector/line\n'),
          ('L01_NAME',
           'module VX_l2_coherent_typed_storage_lane #(\n',
           'module VX_l2_coherent_typed_resident_drain_lane #(\n'),
          ('L02_TRUSTED_INGRESS',
           '    input wire cmd_putm_authorized,\n\n    output wire rsp_valid,\n',
           '    input wire cmd_putm_authorized,\n'
           '    input wire cmd_resident_drain_authorized,\n'
           '\n'
           '    output wire rsp_valid,\n'),
          ('L03_TYPED_CONTRACT',
           '    // Outgoing typed result ABI. The two READ successes distinguish real\n'
           '    // SRAM hit from a real mounted read and completed clean installation.\n',
           '    // Keep real SRAM hit, real backing fill, and paid resident drain\n'
           '    // distinct. The lane has no directory or authority of its own.\n'),
          ('L04_RESULT_AND_ENDPOINT_OPS',
           "        DIRECT_WRITE_FAILED = 4'd12, PROTOCOL_ERROR = 4'd13;\n"
           '\n'
           '    // Frozen P117 endpoint ABI, intentionally not reused as the public\n'
           '    // directory result encoding.\n'
           "    localparam logic [1:0] EP_READ = 2'd0, EP_WRITE_HIT = 2'd2;\n",
           "        DIRECT_WRITE_FAILED = 4'd12, PROTOCOL_ERROR = 4'd13, READ_CLEANED = 4'd14,\n"
           "        RESIDENT_DRAIN_FAILED = 4'd15;\n"
           '\n'
           '    // Endpoint fill and write statuses are not the public directory ABI.\n'
           "    localparam logic [1:0] EP_READ = 2'd0, EP_WRITE_HIT = 2'd2, EP_READ_CLEAN_IF_DIRTY = 2'd3;\n"),
          ('L05_ENDPOINT_RESULT_CODES',
           "        EP_PROTOCOL_ERROR = 4'd13;\n",
           "        EP_PROTOCOL_ERROR = 4'd13, EP_READ_CLEANED = 4'd14, EP_RESIDENT_DRAIN_FAILED = 4'd15;\n"),
          ('L06_CAPTURED_QUALIFIER',
           '    logic src_die_q, putm_authorized_q;\n',
           '    logic src_die_q, putm_authorized_q, resident_drain_authorized_q;\n'),
          ('L07_GETS_ONLY_QUALIFIER',
           "    wire command_shape = command_is_defined && !cmd_src_die && cmd_src_node < 5'd2\n"
           '        && cmd_sector_mask == LOWER_MASK;\n',
           '    wire drain_requested = cmd_op == COH_REQ_GETS && cmd_resident_drain_authorized;\n'
           "    wire command_shape = command_is_defined && !cmd_src_die && cmd_src_node < 5'd2\n"
           "        && cmd_sector_mask == LOWER_MASK && (!drain_requested || cmd_data == '0);\n"),
          ('L08_EXACT_ENDPOINT_ROUTE',
           '    VX_l2_paired_sector_backing_endpoint #(\n',
           '    wire [1:0] endpoint_cmd_op = op_q == COH_REQ_PUTM ? EP_WRITE_HIT\n'
           '        : (resident_drain_authorized_q ? EP_READ_CLEAN_IF_DIRTY : EP_READ);\n'
           '    VX_l2_paired_sector_resident_drain_endpoint #(\n'),
          ('L09_ENDPOINT_CMD_BINDING',
           '        .cmd_op(op_q == COH_REQ_PUTM ? EP_WRITE_HIT : EP_READ),\n',
           '        .cmd_op(endpoint_cmd_op),\n'),
          ('L10_TYPED_RESULT_SCOPE',
           '    wire endpoint_read = endpoint_rsp_status == EP_HIT || endpoint_rsp_status == EP_FILLED;\n'
           '    wire endpoint_integrity_error = endpoint_rsp_status == EP_TAG_INTEGRITY\n'
           '        || endpoint_rsp_status == EP_BANK_INTEGRITY || endpoint_rsp_status == EP_PROTOCOL_ERROR;\n'
           '    wire endpoint_kind = (op_q == COH_REQ_PUTM && putm_authorized_q\n'
           '            && (endpoint_rsp_status == EP_DIRTY || endpoint_miss || endpoint_integrity_error))\n'
           '        || ((op_q == COH_REQ_GETS || op_q == COH_REQ_GETM)\n'
           '            && (endpoint_read || endpoint_integrity_error || endpoint_rsp_status == EP_WB_FAILED\n'
           '                || endpoint_rsp_status == EP_MEDIA_ERROR));\n'
           "    wire endpoint_shape = (endpoint_read || endpoint_rsp_data == '0)\n"
           '        && (endpoint_rsp_status == EP_HIT || endpoint_rsp_dirty == (endpoint_rsp_status == EP_DIRTY))\n'
           '        && (!endpoint_rsp_ecc_ue || endpoint_rsp_status == EP_BANK_INTEGRITY);\n',
           '    wire endpoint_read = endpoint_rsp_status == EP_HIT || endpoint_rsp_status == EP_FILLED\n'
           '        || endpoint_rsp_status == EP_READ_CLEANED;\n'
           '    wire endpoint_resident_result = endpoint_rsp_status == EP_READ_CLEANED\n'
           '        || endpoint_rsp_status == EP_RESIDENT_DRAIN_FAILED;\n'
           '    wire endpoint_integrity_error = endpoint_rsp_status == EP_TAG_INTEGRITY\n'
           '        || endpoint_rsp_status == EP_BANK_INTEGRITY || endpoint_rsp_status == EP_PROTOCOL_ERROR;\n'
           '    wire endpoint_kind = (op_q == COH_REQ_PUTM && putm_authorized_q\n'
           '            && (endpoint_rsp_status == EP_DIRTY || endpoint_miss || endpoint_integrity_error))\n'
           '        || ((op_q == COH_REQ_GETS || op_q == COH_REQ_GETM)\n'
           '            && (!endpoint_resident_result || (op_q == COH_REQ_GETS && resident_drain_authorized_q))\n'
           '            && (endpoint_read || endpoint_integrity_error || endpoint_rsp_status == EP_WB_FAILED\n'
           '                || endpoint_rsp_status == EP_MEDIA_ERROR || endpoint_rsp_status == '
           'EP_RESIDENT_DRAIN_FAILED));\n'
           "    wire endpoint_shape = (endpoint_read || endpoint_rsp_data == '0)\n"
           '        && (endpoint_rsp_status == EP_HIT || endpoint_rsp_dirty == (endpoint_rsp_status == EP_DIRTY))\n'
           '        && (!resident_drain_authorized_q || endpoint_rsp_status != EP_HIT || !endpoint_rsp_dirty)\n'
           '        && (!endpoint_rsp_ecc_ue || endpoint_rsp_status == EP_BANK_INTEGRITY)\n'
           '        && (endpoint_rsp_status != EP_RESIDENT_DRAIN_FAILED || endpoint_parked);\n'),
          ('L11_PUBLIC_READ_DATA',
           '    assign rsp_data = rsp_valid && (status_q == READ_HIT || status_q == READ_FILLED) ? payload_q : '
           "'0;\n",
           '    assign rsp_data = rsp_valid && (status_q == READ_HIT || status_q == READ_FILLED\n'
           "        || status_q == READ_CLEANED) ? payload_q : '0;\n"),
          ('L12_QUALIFIER_RESET',
           "            putm_authorized_q <= 1'b0;\n            addr_q <= '0;\n",
           "            putm_authorized_q <= 1'b0;\n"
           "            resident_drain_authorized_q <= 1'b0;\n"
           "            addr_q <= '0;\n"),
          ('L13_AUTH_CAPTURE_PAY',
           '                    putm_authorized_q <= cmd_putm_authorized;\n'
           '                    addr_q <= cmd_addr;\n',
           '                    putm_authorized_q <= cmd_putm_authorized;\n'
           '                    resident_drain_authorized_q <= drain_requested;\n'
           '                    addr_q <= cmd_addr;\n'),
          ('L14_DISTINCT_TERMINALS',
           '                                EP_MEDIA_ERROR: status_q <= MEDIA_READ_ERROR;\n'
           '                                default: begin\n',
           '                                EP_MEDIA_ERROR: status_q <= MEDIA_READ_ERROR;\n'
           '                                EP_READ_CLEANED: status_q <= READ_CLEANED;\n'
           '                                EP_RESIDENT_DRAIN_FAILED: status_q <= RESIDENT_DRAIN_FAILED;\n'
           '                                default: begin\n'),
          ('L15_ASSERT_DRAIN_HISTORY',
           '    logic check_denial_q;\n    p2_backing_mem_req_t check_req_q;\n',
           '    logic check_denial_q;\n'
           '    logic check_drain_capture_q, check_drain_authority_q, check_drain_result_q, check_drain_ce_q;\n'
           '    logic [3:0] check_drain_status_q;\n'
           '    logic [511:0] check_drain_data_q;\n'
           '    p2_backing_mem_req_t check_req_q;\n'),
          ('L16_ASSERT_DRAIN_RESET',
           "            check_denial_q <= 1'b0;\n            check_req_q <= '0;\n",
           "            check_denial_q <= 1'b0;\n"
           "            check_drain_capture_q <= 1'b0;\n"
           "            check_drain_authority_q <= 1'b0;\n"
           "            check_drain_result_q <= 1'b0;\n"
           "            check_drain_ce_q <= 1'b0;\n"
           "            check_drain_status_q <= '0;\n"
           "            check_drain_data_q <= '0;\n"
           "            check_req_q <= '0;\n"),
          ('L17_ASSERT_DRAIN_SAMPLE',
           '                || cmd_partition != TRUSTED_PARTITION || !address_ok);\n'
           '            if (p2_req_out.valid && !p2_req_ready)\n',
           '                || cmd_partition != TRUSTED_PARTITION || !address_ok);\n'
           '            check_drain_capture_q <= cmd_pay;\n'
           '            if (cmd_pay)\n'
           '                check_drain_authority_q <= cmd_op == COH_REQ_GETS && cmd_resident_drain_authorized;\n'
           '            check_drain_result_q <= endpoint_pay && endpoint_resident_result;\n'
           '            if (endpoint_pay && endpoint_resident_result) begin\n'
           '                check_drain_status_q <= endpoint_rsp_status;\n'
           '                check_drain_data_q <= endpoint_rsp_data;\n'
           '                check_drain_ce_q <= endpoint_rsp_ecc_ce;\n'
           '            end\n'
           '            if (p2_req_out.valid && !p2_req_ready)\n'),
          ('L18_ASSERT_DRAIN_OUTCOME',
           '            if (rsp_valid) begin\n'
           '                if (rsp_status != READ_HIT && rsp_status != READ_FILLED)\n'
           "                    assert (rsp_data == '0);\n",
           '            if (check_drain_capture_q)\n'
           '                assert (resident_drain_authorized_q == check_drain_authority_q);\n'
           '            if (endpoint_cmd_valid && endpoint_cmd_op == EP_READ_CLEAN_IF_DIRTY)\n'
           '                assert (resident_drain_authorized_q && op_q == COH_REQ_GETS\n'
           "                    && addr_q[6:0] == '0 && sector_mask_q == LOWER_MASK && payload_q == '0);\n"
           '            if (check_drain_result_q)\n'
           '                assert (rsp_valid && rsp_op == COH_REQ_GETS && resident_drain_authorized_q\n'
           '                    && rsp_status == check_drain_status_q && rsp_data == check_drain_data_q\n'
           '                    && rsp_ecc_ce == check_drain_ce_q && !rsp_ecc_ue && !rsp_dirty\n'
           '                    && (rsp_status != RESIDENT_DRAIN_FAILED || parked));\n'
           '            if (rsp_valid) begin\n'
           '                if (rsp_status != READ_HIT && rsp_status != READ_FILLED && rsp_status != '
           'READ_CLEANED)\n'
           "                    assert (rsp_data == '0);\n")),
 'backend': (('B00_PROFILE',
              '// The client supplies PUTM authority; this top does not create or retain\n'
              '// directory ownership, issue coherence grants, or replace the stock path.\n'
              "// One real per-slice owner arbitrates each lane's endpoint and direct WRITE\n"
              '// across separate READ and WRITE terminals. Reset is coordinated.\n',
              '// The client supplies PUTM and resident drain authority. This top does not\n'
              '// create or retain directory ownership, issue coherence grants, or replace\n'
              '// the stock path. One real per-slice owner captures the lane-selected\n'
              '// endpoint or direct route with separate READ and WRITE terminals.\n'),
             ('B01_NAME',
              'module VX_p2_typed_rs_storage_backend_top import VX_p2_coh_bridge_pkg::*; (\n',
              'module VX_p2_typed_rs_resident_drain_backend_top import VX_p2_coh_bridge_pkg::*; (\n'),
             ('B02_PER_SLICE_QUALIFIER',
              '    input  wire [1:0] cmd_putm_authorized,\n\n    output wire [1:0] rsp_valid,\n',
              '    input  wire [1:0] cmd_putm_authorized,\n'
              '    input  wire [1:0] cmd_resident_drain_authorized,\n'
              '\n'
              '    output wire [1:0] rsp_valid,\n'),
             ('B03_NEW_LANE_NAME',
              '        VX_l2_coherent_typed_storage_lane #(\n',
              '        VX_l2_coherent_typed_resident_drain_lane #(\n'),
             ('B04_MATCHED_LANE_QUALIFIER',
              '            .cmd_data(cmd_data[s]), .cmd_repl_way(cmd_repl_way[s]), '
              '.cmd_putm_authorized(cmd_putm_authorized[s]),\n'
              '            .rsp_valid(rsp_valid[s]), .rsp_ready(rsp_ready[s]), .rsp_status(rsp_status[s]), '
              '.rsp_op(rsp_op[s]),\n',
              '            .cmd_data(cmd_data[s]), .cmd_repl_way(cmd_repl_way[s]), '
              '.cmd_putm_authorized(cmd_putm_authorized[s]),\n'
              '            .cmd_resident_drain_authorized(cmd_resident_drain_authorized[s]),\n'
              '            .rsp_valid(rsp_valid[s]), .rsp_ready(rsp_ready[s]), .rsp_status(rsp_status[s]), '
              '.rsp_op(rsp_op[s]),\n'))}


class ProjectionError(ValueError):
    """One of the exact source, output, or inverse checks failed."""


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def transform(role: str, raw: bytes, reverse: bool = False) -> bytes:
    path, source_sha, source_size, product, product_sha, product_size = SPECS[role]
    in_pin, out_pin = (product_sha, source_sha) if reverse else (source_sha, product_sha)
    in_size, out_size = (product_size, source_size) if reverse else (source_size, product_size)
    if len(raw) != in_size or digest(raw) != in_pin:
        raise ProjectionError(f"{role}: SHA-256 or length mismatch for {product if reverse else path}")
    chunks: list[bytes] = []
    tail = 0
    for label, source, result in EDITS[role]:
        before, after = (result, source) if reverse else (source, result)
        before_b, after_b = before.encode("ascii"), after.encode("ascii")
        start = raw.find(before_b)
        if start < tail or raw.count(before_b) != 1:
            raise ProjectionError(f"{role}/{label}: absent, nonunique or unordered exact edit")
        chunks.extend((raw[tail:start], after_b))
        tail = start + len(before_b)
    chunks.append(raw[tail:])
    output = b"".join(chunks)
    if len(output) != out_size or digest(output) != out_pin:
        raise ProjectionError(f"{role}: projection output bytes changed")
    return output


def restore(role: str, raw: bytes) -> bytes:
    """The exact generated product has one exact frozen inverse."""
    return transform(role, raw, reverse=True)


def derive(role: str, raw: bytes) -> bytes:
    output = transform(role, raw)
    if restore(role, output) != raw:
        raise ProjectionError(f"{role}: inverse did not recover the exact source")
    return output


def manifest(sources: dict[str, bytes], residency: bytes) -> bytes:
    if digest(residency) != RESIDENCY[1]:
        raise ProjectionError("resident-drain leaf is not the verified opt-in revision")
    for role in SPECS:
        derive(role, sources[role])
    items = {}
    for role, (path, sha, size, out_name, out_sha, out_size) in SPECS.items():
        items[role] = {
            "source": {"path": path, "sha256": sha, "bytes": size},
            "output": {"filename": out_name, "sha256": out_sha, "bytes": out_size},
            "regions": [name for name, _, _ in EDITS[role]],
        }
    report = {
        "format_version": 1,
        "recipe": RECIPE,
        "inverse_verified": True,
        "resident_leaf": {"filename": RESIDENCY[0], "sha256": RESIDENCY[1]},
        "roles": items,
    }
    return (json.dumps(report, indent=2, sort_keys=True) + "\n").encode("ascii")


def explicit_file(path: Path, name: str, limit: int) -> bytes:
    if path.name != name or not path.is_file() or path.resolve(strict=True) != path.absolute():
        raise ProjectionError(f"explicit regular non-aliased file required: {name}")
    with path.open("rb") as stream:
        return stream.read(limit + 1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for role in SPECS:
        parser.add_argument(f"--{role}-source", type=Path, required=True)
    parser.add_argument("--resident-leaf", type=Path, required=True, help=RESIDENCY[0])
    parser.add_argument("--emit", choices=(*SPECS, "manifest"), required=True)
    args = parser.parse_args(argv)
    try:
        sources = {
            role: explicit_file(getattr(args, f"{role}_source"), Path(spec[0]).name, spec[2])
            for role, spec in SPECS.items()
        }
        residency = explicit_file(args.resident_leaf, RESIDENCY[0], 31351)
        checked_manifest = manifest(sources, residency)
        output = checked_manifest if args.emit == "manifest" else derive(args.emit, sources[args.emit])
    except (OSError, ProjectionError) as error:
        print(f"P119 lower resident-drain projection: {error}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
