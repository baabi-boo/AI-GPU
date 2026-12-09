#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Generate a DV-only selected TMEM read-return variant, never production RTL."""

import argparse
import hashlib
import json
from pathlib import Path

NAME = "VX_tmem_sram_bank.sv"
INPUT_SHA = "c9258611d58374d72e0e37102601379254dd60c3fee3550c5dae5b03b5f6728f"
INPUT_GIT = "5e16bf2de969a20a49f308b969f9fe582cace074"
OLD = b"    assign dec_a_codeword_in   = rd_a_bypass_q ? rd_a_bypass_cw_q : ram_a_rd_codeword;\n"
NEW = b"""    // P145 verification only. Select an actually sampled Port A word in bank 2.
    // Change data bit 24 AND its Hsiao column, keeping the decoder input a
    // different valid codeword. This is neither a SRAM write nor an ECC event.
    logic p145_dv_word24_q;
    if (BANK_ID == 2) begin : g_p145_read_bound_control
        always_ff @(posedge clk) begin
            if (reset) p145_dv_word24_q <= 1'b0;
            else p145_dv_word24_q <= ram_a_rd_en && (ram_a_rd_addr == TMEM_BANK_ADDR_W'(24));
        end
    end else begin : g_p145_other_bank
        assign p145_dv_word24_q = 1'b0;
    end
    assign dec_a_codeword_in   = (rd_a_bypass_q ? rd_a_bypass_cw_q : ram_a_rd_codeword)
                              ^ ((p145_dv_word24_q && rd_a_valid_q && !rd_a_bypass_q)
                                  ? 72'h46_0000_0000_0100_0000 : 72'd0);
"""


def sha(data):
    return hashlib.sha256(data).hexdigest()


def blob(data):
    return hashlib.sha1(f"blob {len(data)}\0".encode("ascii") + data).hexdigest()


def project(data):
    if sha(data) != INPUT_SHA or blob(data) != INPUT_GIT:
        raise ValueError("not the exact frozen stock TMEM SRAM bank")
    if data.count(OLD) != 1 or NEW in data:
        raise ValueError("stock Port A decoder anchor does not have exactly one clean occurrence")
    projected = data.replace(OLD, NEW, 1)
    if projected.count(NEW) != 1 or projected.replace(NEW, OLD, 1) != data:
        raise ValueError("Port A decoder control did not invert byte-for-byte")
    return projected


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--source", type=Path, required=True)
    choice = args.add_mutually_exclusive_group(required=True)
    choice.add_argument("--out-dir", type=Path)
    choice.add_argument("--check", action="store_true")
    cfg = args.parse_args()
    try:
        data = cfg.source.read_bytes()
        out = project(data)
        if cfg.out_dir is not None:
            cfg.out_dir.mkdir(parents=False, exist_ok=False)
            with (cfg.out_dir / NAME).open("xb") as file:
                file.write(out)
    except (OSError, ValueError) as exc:
        args.exit(1, f"read-bound control: {exc}\n")
    print(json.dumps({
        "bank": 2, "bytes": len(out), "decoder": "Port A", "edits": 1,
        "filename": NAME, "git_blob": blob(out), "input_git_blob": INPUT_GIT,
        "input_sha256": INPUT_SHA, "inverse_verified": True, "sha256": sha(out),
        "word_address": 24, "xor_codeword": "460000000001000000",
    }, sort_keys=True))


if __name__ == "__main__":
    main()
