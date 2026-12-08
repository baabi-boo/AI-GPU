#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the optional P119 in-place resident-sector drain from frozen P116."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys


SOURCE_NAME = "VX_l2_sector_residency.sv"
RESULT_NAME = "VX_l2_sector_residency_drain.sv"
SOURCE_SHA256 = "bf50d30b01e9a2061917aedb796b4bbd0ff175d643809d69b77254a60b18db6d"
RESULT_SHA256 = "4324a6421c33420fc05d698bdbdc25dfaf01d6cdc1ad26f193d1d0614423789e"
SOURCE_BYTES = 25315
RESULT_BYTES = 31351
RECIPE = "l2-sector-residency-drain-v1"

# Each edit changes only its exact contiguous region. The unique projected
# product and every unchanged byte are part of the checked inverse.
EDITS = (('D00_PROFILE',
  '// Only aligned full-sector reads, clean installs, and dirty writes on a hit\n'
  '// are accepted. The enclosing profile must enforce coherence and ownership.\n',
  '// This opt-in derivative also accepts an authority-qualified clean-if-dirty\n'
  '// read. The enclosing profile alone enforces coherence and ownership; this\n'
  '// command must not be exposed as a raw coherence admission or grant.\n'),
 ('D01_MODULE', 'module VX_l2_sector_residency (\n', 'module VX_l2_sector_residency_drain (\n'),
 ('D02_COMMAND_AND_STATUS',
  "    localparam logic [1:0] READ = 2'd0, INSTALL_CLEAN = 2'd1, WRITE_HIT = 2'd2;\n"
  "    localparam logic [3:0] READ_HIT = 4'd0, LINE_MISS = 4'd1, SECTOR_MISS = 4'd2,\n"
  "        INSTALLED = 4'd3, DIRTY_WRITTEN = 4'd4, BAD_CMD = 4'd5, PARTITION_REJECTED = 4'd6,\n"
  "        ALREADY_PRESENT = 4'd7, TAG_INTEGRITY = 4'd8, BANK_INTEGRITY = 4'd9, WB_FAILED = 4'd10;\n",
  "    localparam logic [1:0] READ = 2'd0, INSTALL_CLEAN = 2'd1, WRITE_HIT = 2'd2,\n"
  "        READ_CLEAN_IF_DIRTY = 2'd3;\n"
  "    localparam logic [3:0] READ_HIT = 4'd0, LINE_MISS = 4'd1, SECTOR_MISS = 4'd2,\n"
  "        INSTALLED = 4'd3, DIRTY_WRITTEN = 4'd4, BAD_CMD = 4'd5, PARTITION_REJECTED = 4'd6,\n"
  "        ALREADY_PRESENT = 4'd7, TAG_INTEGRITY = 4'd8, BANK_INTEGRITY = 4'd9, WB_FAILED = 4'd10,\n"
  "        READ_CLEANED = 4'd14, RESIDENT_DRAIN_FAILED = 4'd15;\n"),
 ('D03_RESIDENT_MODE',
  '    logic [511:0] payload_q;\n    logic victim_pinned_q, victim_sector_q;\n',
  '    logic [511:0] payload_q;\n'
  '    // Dirty demand-hit mode reuses the old WRITE slot and full pin but\n'
  '    // never enters the replacement picker or mutates a data row.\n'
  '    logic resident_drain_q;\n'
  '    logic victim_pinned_q, victim_sector_q;\n'),
 ('D03A_SCOPE_RESIDENT_WRITE_DEBT',
  '    wire [1:0] victim_unpaid = victim_pinned_q\n'
  "        ? (victim_valid_mask_q & victim_dirty_mask_q & ~victim_paid_mask_q) : 2'b00;\n",
  '    wire [1:0] victim_unpaid = victim_pinned_q\n'
  '        ? (victim_valid_mask_q & victim_dirty_mask_q & ~victim_paid_mask_q\n'
  "            & (resident_drain_q ? victim_bit : 2'b11)) : 2'b00;\n"),
 ('D04_EXACT_PIN_AND_RECEIPT',
  '    wire receipt_commit = write_receipt_status == WRITE_COMMITTED;\n'
  '    wire receipt_fail = write_receipt_status == WRITE_BACKING_ERROR\n'
  '        || write_receipt_status == WRITE_LOCAL_REJECT;\n'
  '    wire receipt_match = state_q == WAIT_WB && victim_pinned_q && (|(victim_unpaid & victim_bit))\n'
  '        && !parked_q && !bank_fault_now && (receipt_commit || receipt_fail)\n'
  '        && write_receipt_id == cmd_id_q && write_receipt_addr == victim_addr\n'
  '        && write_receipt_partition == victim_partition_q && write_receipt_strobe == FULL_STROBE;\n'
  '    assign write_receipt_ready = !reset && write_receipt_valid && receipt_match;\n'
  '    wire receipt_fire = write_receipt_valid && write_receipt_ready;\n'
  '    wire receipt_fault_now = !reset && write_receipt_valid && !receipt_match;\n',
  '    wire receipt_commit = write_receipt_status == WRITE_COMMITTED;\n'
  '    wire receipt_fail = write_receipt_status == WRITE_BACKING_ERROR\n'
  '        || write_receipt_status == WRITE_LOCAL_REJECT;\n'
  '    wire resident_pin_matches = victim_addr == cmd_addr_q && victim_partition_q == cmd_partition_q\n'
  '        && meta_q[owned_set][way_q] == make_meta(victim_tag_q, victim_partition_q,\n'
  '            victim_valid_mask_q, victim_dirty_mask_q);\n'
  '    wire receipt_match = state_q == WAIT_WB && victim_pinned_q && (|(victim_unpaid & victim_bit))\n'
  '        && !parked_q && !bank_fault_now && (receipt_commit || receipt_fail)\n'
  '        && (!resident_drain_q || resident_pin_matches)\n'
  '        && write_receipt_id == cmd_id_q && write_receipt_addr == victim_addr\n'
  '        && write_receipt_partition == victim_partition_q && write_receipt_strobe == FULL_STROBE;\n'
  '    assign write_receipt_ready = !reset && write_receipt_valid && receipt_match;\n'
  '    wire receipt_fire = write_receipt_valid && write_receipt_ready;\n'
  '    wire receipt_fault_now = !reset && write_receipt_valid && !receipt_match;\n'
  '    wire resident_cleanup_fire = resident_drain_q && receipt_fire && receipt_commit;\n'),
 ('D05_RESULT_DATA',
  "    assign rsp_data = rsp_valid && status_q == READ_HIT ? payload_q : '0;\n",
  "    assign rsp_data = rsp_valid && (status_q == READ_HIT || status_q == READ_CLEANED) ? payload_q : '0;\n"),
 ('D06_RESET',
  "            payload_q <= '0;\n            victim_pinned_q <= 1'b0;\n",
  "            payload_q <= '0;\n"
  "            resident_drain_q <= 1'b0;\n"
  "            victim_pinned_q <= 1'b0;\n"),
 ('D07_COMMAND_SHAPE',
  "                        cmd_data_q <= cmd_op == READ ? '0 : cmd_data;\n"
  "                        way_q <= '0;\n"
  '                        write_hit_q <= cmd_op == WRITE_HIT;\n'
  "                        dirty_q <= 1'b0;\n"
  "                        ecc_ce_q <= 1'b0;\n"
  "                        ecc_ue_q <= 1'b0;\n"
  "                        victim_pinned_q <= 1'b0;\n"
  "                        victim_valid_mask_q <= '0;\n"
  "                        victim_dirty_mask_q <= '0;\n"
  "                        victim_paid_mask_q <= '0;\n"
  "                        if (cmd_addr[5:0] != 6'd0 || cmd_op == 2'd3) begin\n",
  "                        cmd_data_q <= (cmd_op == READ || cmd_op == READ_CLEAN_IF_DIRTY) ? '0 : cmd_data;\n"
  "                        way_q <= '0;\n"
  '                        write_hit_q <= cmd_op == WRITE_HIT;\n'
  "                        dirty_q <= 1'b0;\n"
  "                        ecc_ce_q <= 1'b0;\n"
  "                        ecc_ue_q <= 1'b0;\n"
  "                        resident_drain_q <= 1'b0;\n"
  "                        victim_pinned_q <= 1'b0;\n"
  "                        victim_valid_mask_q <= '0;\n"
  "                        victim_dirty_mask_q <= '0;\n"
  "                        victim_paid_mask_q <= '0;\n"
  "                        if (cmd_addr[5:0] != 6'd0 || (cmd_op == READ_CLEAN_IF_DIRTY && cmd_data != '0)) "
  'begin\n'),
 ('D08_DIRTY_HIT_PIN',
  '                                dirty_q <= hit_dirty_mask[lookup_sector];\n'
  '                                state_q <= DEMAND_READ;\n',
  '                                dirty_q <= hit_dirty_mask[lookup_sector];\n'
  '                                if (cmd_op == READ_CLEAN_IF_DIRTY && hit_dirty_mask[lookup_sector]) begin\n'
  '                                    // A dirty demand may drain only its hit row, even if the\n'
  '                                    // paired line owns a second, independently dirty sector.\n'
  "                                    resident_drain_q <= 1'b1;\n"
  "                                    victim_pinned_q <= 1'b1;\n"
  '                                    victim_sector_q <= lookup_sector;\n'
  '                                    victim_tag_q <= meta_q[lookup_set][hit_way].tag;\n'
  '                                    victim_partition_q <= hit_partition;\n'
  '                                    victim_valid_mask_q <= hit_valid_mask;\n'
  '                                    victim_dirty_mask_q <= hit_dirty_mask;\n'
  '                                end\n'
  '                                state_q <= DEMAND_READ;\n'),
 ('D09_REAL_BANK_DATA_TO_OFFER',
  '                            payload_q <= dec_data;\n'
  '                            if (state_q == VICTIM_WAIT) begin\n'
  '                                state_q <= OFFER_WB;\n',
  '                            payload_q <= dec_data;\n'
  '                            if (state_q == VICTIM_WAIT || resident_drain_q) begin\n'
  '                                state_q <= OFFER_WB;\n'),
 ('D10_POST_RECEIPT_CLEAN_ONE_SECTOR',
  '                    WAIT_WB: if (receipt_fire) begin\n'
  '                        if (receipt_commit) begin\n'
  '                            victim_paid_mask_q <= victim_paid_mask_q | victim_bit;\n'
  '                            state_q <= PICK_VICTIM;\n'
  '                        end else begin\n'
  '                            status_q <= WB_FAILED;\n'
  "                            parked_q <= 1'b1;\n"
  '                            state_q <= HOLD_RSP;\n'
  '                        end\n'
  '                    end\n',
  '                    WAIT_WB: if (receipt_fire) begin\n'
  '                        if (receipt_commit) begin\n'
  '                            victim_paid_mask_q <= victim_paid_mask_q | victim_bit;\n'
  '                            if (resident_cleanup_fire) begin\n'
  '                                // Keep the old tag, partition and both valid bits. This\n'
  '                                // metadata-only update pays just the original hit sector.\n'
  '                                meta_q[owned_set][way_q] <= make_meta(victim_tag_q, victim_partition_q,\n'
  '                                    victim_valid_mask_q, victim_dirty_mask_q & ~victim_bit);\n'
  "                                victim_pinned_q <= 1'b0;\n"
  "                                dirty_q <= 1'b0;\n"
  '                                status_q <= READ_CLEANED;\n'
  '                                state_q <= HOLD_RSP;\n'
  '                            end else begin\n'
  '                                state_q <= PICK_VICTIM;\n'
  '                            end\n'
  '                        end else begin\n'
  '                            status_q <= resident_drain_q ? RESIDENT_DRAIN_FAILED : WB_FAILED;\n'
  "                            parked_q <= 1'b1;\n"
  '                            state_q <= HOLD_RSP;\n'
  '                        end\n'
  '                    end\n'),
 ('D11_ASSERT_RESIDENT_HISTORY_DECLS',
  '    logic [RSP_W-1:0] check_rsp_head_q;\n    always_ff @(posedge clk) begin\n',
  '    logic [RSP_W-1:0] check_rsp_head_q;\n'
  '    logic check_resident_decode_q, check_resident_ue_q, check_resident_cleanup_q;\n'
  '    logic check_resident_issued_q, check_resident_paid_q;\n'
  '    logic [511:0] check_resident_bytes_q;\n'
  '    line_meta_t check_resident_old_q;\n'
  '    wire check_resident_decoding = resident_drain_q && state_q == DEMAND_WAIT && bank_can_issue && '
  'dec_valid;\n'
  '    always_ff @(posedge clk) begin\n'),
 ('D12_ASSERT_RESIDENT_HISTORY_RESET',
  "            check_wb_head_q <= '0;\n            check_rsp_head_q <= '0;\n        end else begin\n",
  "            check_wb_head_q <= '0;\n"
  "            check_rsp_head_q <= '0;\n"
  "            check_resident_decode_q <= 1'b0;\n"
  "            check_resident_ue_q <= 1'b0;\n"
  "            check_resident_cleanup_q <= 1'b0;\n"
  "            check_resident_issued_q <= 1'b0;\n"
  "            check_resident_paid_q <= 1'b0;\n"
  "            check_resident_bytes_q <= '0;\n"
  "            check_resident_old_q <= '0;\n"
  '        end else begin\n'),
 ('D13_ASSERT_RESIDENT_HISTORY_CAPTURES',
  '            if (rsp_valid && !rsp_ready)\n'
  '                check_rsp_head_q <= public_result;\n'
  '\n'
  '            if (check_wb_hold_q)\n',
  '            if (rsp_valid && !rsp_ready)\n'
  '                check_rsp_head_q <= public_result;\n'
  '            check_resident_decode_q <= check_resident_decoding && !dec_ue;\n'
  '            check_resident_ue_q <= check_resident_decoding && dec_ue;\n'
  '            check_resident_cleanup_q <= resident_cleanup_fire;\n'
  '            if (check_resident_decoding && !dec_ue)\n'
  '                check_resident_bytes_q <= dec_data;\n'
  '            if (cmd_fire) begin\n'
  "                check_resident_issued_q <= 1'b0;\n"
  "                check_resident_paid_q <= 1'b0;\n"
  '            end\n'
  '            if (resident_drain_q && wb_fire) begin\n'
  '                assert (!check_resident_issued_q);\n'
  "                check_resident_issued_q <= 1'b1;\n"
  '            end\n'
  '            if (resident_cleanup_fire) begin\n'
  "                check_resident_paid_q <= 1'b1;\n"
  '                check_resident_old_q <= meta_q[owned_set][way_q];\n'
  '            end\n'
  '\n'
  '            if (check_wb_hold_q)\n'),
 ('D14_ASSERT_TYPED_FAILURE',
  '            if (check_failed_q)\n'
  '                assert (victim_pinned_q && parked && rsp_valid && rsp_status == WB_FAILED && rsp_data == '
  "'0);\n",
  '            if (check_failed_q)\n'
  "                assert (victim_pinned_q && parked && rsp_valid && rsp_data == '0\n"
  '                    && rsp_status == (resident_drain_q ? RESIDENT_DRAIN_FAILED : WB_FAILED));\n'),
 ('D15_ASSERT_DRAIN_OBLIGATIONS',
  '            if (rsp_valid && rsp_status != READ_HIT)\n'
  "                assert (rsp_data == '0);\n"
  '            assert (!(cmd_fire && (rsp_fire || receipt_fire || wb_fire || commit_fire)));\n',
  '            if (rsp_valid && rsp_status != READ_HIT && rsp_status != READ_CLEANED)\n'
  "                assert (rsp_data == '0);\n"
  '            assert (!(cmd_fire && (rsp_fire || receipt_fire || wb_fire || commit_fire)));\n'
  '\n'
  '            if (check_resident_decode_q)\n'
  '                assert (state_q == OFFER_WB && wb_req_out.valid\n'
  '                    && wb_req_out.wdata == check_resident_bytes_q && !rsp_valid);\n'
  '            if (check_resident_ue_q)\n'
  '                assert (parked && rsp_valid && rsp_status == BANK_INTEGRITY\n'
  "                    && rsp_ecc_ue && rsp_data == '0 && !wb_req_out.valid);\n"
  '            if (resident_drain_q) begin\n'
  "                assert ((victim_unpaid & ~(2'b01 << cmd_addr_q[6])) == 2'b00);\n"
  "                assert (!commit_fire && (bank_req_valid & bank_req_write) == '0);\n"
  '                if (wb_req_out.valid)\n'
  '                    assert (resident_pin_matches && wb_req_out.is_write && !wb_req_out.poison\n'
  '                        && wb_req_out.txn_id == cmd_id_q && wb_req_out.wstrb == FULL_STROBE\n'
  '                        && wb_req_out.wdata == check_resident_bytes_q && !rsp_valid);\n'
  '                if (receipt_fire)\n'
  '                    assert (resident_pin_matches && check_resident_issued_q && !check_resident_paid_q);\n'
  '            end\n'
  '            if (check_resident_cleanup_q)\n'
  '                assert (rsp_valid && rsp_status == READ_CLEANED && !victim_pinned_q\n'
  '                    && check_resident_old_q.parity == tag_parity(check_resident_old_q.tag,\n'
  '                        check_resident_old_q.partition, check_resident_old_q.valid_mask,\n'
  '                        check_resident_old_q.dirty_mask)\n'
  '                    && meta_q[owned_set][way_q] == make_meta(check_resident_old_q.tag,\n'
  '                        check_resident_old_q.partition, check_resident_old_q.valid_mask,\n'
  "                        check_resident_old_q.dirty_mask & ~(2'b01 << cmd_addr_q[6])));\n"
  '            if (rsp_valid && rsp_status == READ_CLEANED)\n'
  '                assert (resident_drain_q && check_resident_issued_q && check_resident_paid_q\n'
  '                    && !rsp_dirty && !rsp_ecc_ue && !wb_req_out.valid && rsp_data == '
  'check_resident_bytes_q);\n'))


class ProjectionError(ValueError):
    """The input or result did not satisfy the frozen byte contract."""


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def transform(raw: bytes, reverse: bool = False) -> bytes:
    in_pin = RESULT_SHA256 if reverse else SOURCE_SHA256
    out_pin = SOURCE_SHA256 if reverse else RESULT_SHA256
    if digest(raw) != in_pin:
        raise ProjectionError("unexpected exact input SHA-256")
    chunks: list[bytes] = []
    tail = 0
    for name, source, result in EDITS:
        before, after = (result, source) if reverse else (source, result)
        before_b, after_b = before.encode("ascii"), after.encode("ascii")
        start = raw.find(before_b)
        if start < tail or raw.count(before_b) != 1:
            raise ProjectionError(f"{name}: absent, nonunique or unordered projection context")
        chunks.extend((raw[tail:start], after_b))
        tail = start + len(before_b)
    chunks.append(raw[tail:])
    output = b"".join(chunks)
    if digest(output) != out_pin:
        raise ProjectionError("unexpected exact output SHA-256")
    return output


def derive(source: bytes) -> bytes:
    """Project exact bytes and independently restore the source."""
    result = transform(source)
    if restore(result) != source:
        raise ProjectionError("inverse did not reproduce exact frozen P116")
    return result


def restore(result: bytes) -> bytes:
    """Restore the byte-exact original only from a byte-exact result."""
    return transform(result, reverse=True)


def manifest() -> bytes:
    report = {
        "format_version": 1,
        "recipe": RECIPE,
        "inverse_verified": True,
        "replacement_regions": [name for name, _, _ in EDITS],
        "source": {"filename": SOURCE_NAME, "sha256": SOURCE_SHA256, "bytes": SOURCE_BYTES},
        "result": {"filename": RESULT_NAME, "sha256": RESULT_SHA256, "bytes": RESULT_BYTES},
    }
    return (json.dumps(report, indent=2, sort_keys=True) + "\n").encode("ascii")


def read_input(path: Path, name: str, limit: int) -> bytes:
    if path.name != name or not path.is_file() or path.resolve(strict=True) != path.absolute():
        raise ProjectionError(f"explicit regular non-aliased file required: {name}")
    with path.open("rb") as stream:
        return stream.read(limit + 1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--source", type=Path, help="frozen P116 leaf")
    group.add_argument("--restore", type=Path, help="exact projected leaf")
    parser.add_argument("--manifest", action="store_true", help="verify original and print JSON")
    args = parser.parse_args(argv)
    if args.manifest and args.restore is not None:
        parser.error("--manifest requires --source")
    try:
        if args.restore is not None:
            output = restore(read_input(args.restore, RESULT_NAME, RESULT_BYTES))
        else:
            output = derive(read_input(args.source, SOURCE_NAME, SOURCE_BYTES))
            if args.manifest:
                output = manifest()
    except (OSError, ProjectionError) as error:
        print(f"Resident drain projection: {error}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
