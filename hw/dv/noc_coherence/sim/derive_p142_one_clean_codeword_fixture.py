#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Use the existing encoder injection solely in a modeled verification store."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

RESIDENCY = "VX_l2_sector_residency.sv"
ALLOWED = {
    "05c31f3f65e0e95943be38f1ecc7b9de106e59c4271800d718f27580a097d2bd",
    "105a8e05c151eb29d95dd30651507bb642552c2f7a09ecc8d4fd593bfbe0347d",
}
OLD = "        .inj_en(1'b0), .inj_mask('0), .inj_word_mask('0),\n"
NEW = (
    "        // Test-only cold store of one correctable word; never change decoder inputs.\n"
    "        .inj_en(commit_fire && !write_hit_q && cmd_addr_q == 48'h2040 && cmd_id_q == 8'had),\n"
    "        .inj_mask(72'h80), .inj_word_mask(8'h04),\n"
)


def fixture(source):
    old = source.read_bytes()
    if source.name != RESIDENCY or sha256(old).hexdigest() not in ALLOWED:
        raise ValueError("wrong exact residency input for the modeled codeword")
    text = old.decode("utf-8")
    if text.count(OLD) != 1 or NEW in text:
        raise ValueError("wrong stock encoder injection anchor")
    result = text.replace(OLD, NEW, 1)
    if result.count(NEW) != 1 or result.replace(NEW, OLD, 1).encode() != old:
        raise ValueError("test-only codeword projection did not reverse")
    return result.encode()


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    try:
        if args.out.name != RESIDENCY:
            raise ValueError("wrong modeled residency basename")
        body = fixture(args.source)
        if args.check:
            if args.out.is_symlink() or args.out.read_bytes() != body:
                raise ValueError("altered modeled residency fixture")
        else:
            with args.out.open("xb") as stream:
                stream.write(body)
        print(sha256(body).hexdigest())
    except (OSError, ValueError) as error:
        parser.exit(1, f"demand repair verification store: {error}\n")


if __name__ == "__main__":
    main()
