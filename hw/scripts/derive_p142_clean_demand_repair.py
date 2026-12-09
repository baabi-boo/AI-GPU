#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Attach an opt-in local ECC repair to the exact P141 resident read owner."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

RESIDENCY = "VX_l2_sector_residency.sv"
P141_SHA = "05c31f3f65e0e95943be38f1ecc7b9de106e59c4271800d718f27580a097d2bd"


def extend(before, after):
    return before, before + after


EDITS = (
    (
        "        OFFER_WB, WAIT_WB, COMMIT_WRITE, COMMIT_WAIT, HOLD_RSP, STOPPED\n",
        "        OFFER_WB, WAIT_WB, COMMIT_WRITE, COMMIT_WAIT, HOLD_RSP, STOPPED,\n"
        "        REPAIR_WRITE, REPAIR_WAIT\n",
    ),
    extend("    logic [511:0] payload_q;\n", "    logic [7:0] repair_word_mask_q;\n"),
    extend("    logic [NUM_BANKS-1:0] bank_req_valid, bank_req_write;\n",
           "    logic [NUM_BANKS-1:0] bank_req_is_scrub;\n"),
    (
        "    wire bank_write_wait = state_q == COMMIT_WAIT;\n",
        "    wire repair_wait = state_q == REPAIR_WAIT;\n"
        "    wire bank_write_wait = state_q == COMMIT_WAIT || repair_wait;\n",
    ),
    (
        "        && bank_rsp_was_write[owned_bank] == bank_write_wait && !bank_rsp_was_scrub[owned_bank]\n",
        "        && bank_rsp_was_write[owned_bank] == bank_write_wait\n"
        "        && bank_rsp_was_scrub[owned_bank] == repair_wait\n",
    ),
    (
        "    wire bank_fault_now = !reset && (bank_waiting ? !bank_match : (|bank_rsp_valid));\n",
        "    wire bank_fault_now = !reset && (repair_wait ? (bank_match !== 1'b1)\n"
        "        : (bank_waiting ? !bank_match : (|bank_rsp_valid)));\n",
    ),
    extend(
        "    wire commit_fire = bank_can_issue && state_q == COMMIT_WRITE && victim_unpaid == 2'b00;\n",
        "    wire repair_fire = bank_can_issue && state_q == REPAIR_WRITE && (|repair_word_mask_q);\n",
    ),
    extend(
        "    wire dec_valid, dec_ce, dec_ue;\n",
        """    wire [7:0] dec_ce_word_mask, repair_word_mask;
    wire repair_admit;
    VX_l2_clean_demand_repair_admit u_repair_admit (
        .demand_read_qualified((state_q == DEMAND_WAIT) && (bank_match === 1'b1)),
        .dec_valid, .dec_ce, .dec_ue, .selected_dirty(dirty_q), .dec_ce_word_mask,
        .repair_admit, .repair_word_mask
    );
""",
    ),
    (
        """        bank_req_write = '0;
        bank_req_set = '0;""",
        """        bank_req_write = '0;
        bank_req_is_scrub = '0;
        bank_req_set = '0;""",
    ),
    (
        """        if (read_fire || commit_fire) begin
            bank_req_valid[owned_bank] = 1'b1;
            bank_req_write[owned_bank] = commit_fire;""",
        """        if (read_fire || commit_fire || repair_fire) begin
            bank_req_valid[owned_bank] = 1'b1;
            bank_req_write[owned_bank] = commit_fire || repair_fire;
            bank_req_is_scrub[owned_bank] = repair_fire;""",
    ),
    (
        """            if (commit_fire) begin
                bank_req_word_en[owned_bank] = '1;
                bank_req_wdata_cw[owned_bank] = enc_code;
            end""",
        """            if (commit_fire || repair_fire) begin
                bank_req_word_en[owned_bank] = repair_fire ? repair_word_mask_q : '1;
                bank_req_wdata_cw[owned_bank] = enc_code;
            end""",
    ),
    (
        ".clk, .reset, .bank_req_valid, .bank_req_write, .bank_req_is_scrub('0),",
        ".clk, .reset, .bank_req_valid, .bank_req_write, .bank_req_is_scrub,",
    ),
    (
        "        .clk, .reset, .valid_in(commit_fire), .data_in(cmd_data_q),\n",
        "        .clk, .reset, .valid_in(commit_fire || repair_fire),\n"
        "        .data_in(repair_fire ? payload_q : cmd_data_q),\n",
    ),
    (
        "        `UNUSED_PIN (corrected_cw_out), `UNUSED_PIN (ce_vec_out), `UNUSED_PIN (ue_vec_out),\n",
        "        `UNUSED_PIN (corrected_cw_out), .ce_vec_out(dec_ce_word_mask), `UNUSED_PIN (ue_vec_out),\n",
    ),
    extend("            payload_q <= '0;\n", "            repair_word_mask_q <= '0;\n"),
    (
        """                // Refuse foreign or early receipts permanently.""",
        """                repair_word_mask_q <= '0;
                // Refuse foreign or early receipts permanently.""",
    ),
    extend("                        cmd_data_q <= cmd_op == READ ? '0 : cmd_data;\n",
           "                        repair_word_mask_q <= '0;\n"),
    (
        """                            if (state_q == VICTIM_WAIT) begin
                                state_q <= OFFER_WB;
                            end else begin
                                status_q <= READ_HIT;
                                state_q <= HOLD_RSP;
                            end
                        end
                    end
                    PICK_VICTIM:""",
        """                            if (state_q == VICTIM_WAIT) begin
                                state_q <= OFFER_WB;
                            end else if (repair_admit) begin
                                // Retain only the decoder's affected word mask. The
                                // already-owned address, way and payload remain stable.
                                repair_word_mask_q <= repair_word_mask;
                                state_q <= REPAIR_WRITE;
                            end else begin
                                status_q <= READ_HIT;
                                state_q <= HOLD_RSP;
                            end
                        end
                    end
                    REPAIR_WRITE: if (repair_fire)
                        state_q <= REPAIR_WAIT;
                    REPAIR_WAIT: begin
                        // Existing bank owner matching also requires the scrub tag.
                        // This is not an install: neither way metadata nor siblings change.
                        repair_word_mask_q <= '0;
                        status_q <= READ_HIT;
                        state_q <= HOLD_RSP;
                    end
                    PICK_VICTIM:""",
    ),
)


def project(source):
    body = source.read_bytes()
    if source.name != RESIDENCY or sha256(body).hexdigest() != P141_SHA:
        raise ValueError("unexpected frozen P141 residency role")
    original = body.decode("utf-8")
    changed = original
    for a, b in EDITS:
        if changed.count(a) != 1 or b in changed:
            raise ValueError("missing exact unique demand repair anchor")
        changed = changed.replace(a, b, 1)
    inverse = changed
    for a, b in reversed(EDITS):
        if inverse.count(b) != 1:
            raise ValueError("ambiguous demand repair inverse")
        inverse = inverse.replace(b, a, 1)
    if inverse != original:
        raise ValueError("frozen residency inverse did not match")
    return changed.encode("utf-8")


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    try:
        if args.out.name != RESIDENCY:
            raise ValueError("wrong demand repair output basename")
        output = project(args.source)
        if args.check:
            if args.out.is_symlink() or args.out.read_bytes() != output:
                raise ValueError("modified demand repair projection")
        else:
            with args.out.open("xb") as stream:
                stream.write(output)
        print(sha256(output).hexdigest())
    except (OSError, ValueError) as error:
        parser.exit(1, f"clean demand repair: {error}\n")


if __name__ == "__main__":
    main()
