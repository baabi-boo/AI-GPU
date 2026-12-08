#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Expand an exact one-beat guarded exchange filter to one aligned pair."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

SOURCE = "VX_hbm3e_guarded_exchange_write_filter.sv"
OUTPUT = "VX_hbm3e_guarded_exchange_burst_write_filter.sv"
SOURCE_SHA256 = "3b6bd0ca16cfbf79285029c7fa60c2a08e7a94e64b1c20a8d4424d46c7a1697c"
OUTPUT_SHA256 = "c1e2282a37c82aac17e626a4139b63f0b74f918bea49ffa9279adec276d31432"
RECIPE = (
    (b"""// Protect the entire input beat and the two metadata beats from ordinary
// writes. Only the caller's one captured, qualified full source fill can
// write the input. This is not an alternate memory, RMW or global drain.
module VX_hbm3e_guarded_exchange_write_filter""",
     b"""// Protect both aligned input beats and the two disjoint metadata beats.
// Only the captured beat selected by the upstream fill owner may write
// the source. This is not an alternate memory, RMW or global drain.
module VX_hbm3e_guarded_exchange_burst_write_filter"""),
    (b"    input wire permit_source_fill,\n",
     b"    input wire permit_source_fill,\n    input wire [25:0] permit_source_beat,\n"),
    (b"""    localparam logic [26:0] META_END = {1'b0, METADATA_BEAT} + 27'd2;
    localparam bit SHAPE_OK = GUARD_TAG_BITS >= 1 && META_END <= 27'h4000000
                           && (SOURCE_BEAT < METADATA_BEAT || {1'b0, SOURCE_BEAT} >= META_END);
    if (!SHAPE_OK) begin : g_bad_exchange_geometry
        initial $fatal(1, "VX_hbm3e_guarded_exchange_write_filter: invalid guarded exchange geometry");""",
     b"""    localparam logic [26:0] SOURCE_END = {1'b0, SOURCE_BEAT} + 27'd2;
    localparam logic [26:0] META_END = {1'b0, METADATA_BEAT} + 27'd2;
    localparam bit SHAPE_OK = GUARD_TAG_BITS >= 1 && !SOURCE_BEAT[0]
                           && SOURCE_END <= 27'h4000000 && META_END <= 27'h4000000
                           && (SOURCE_END <= {1'b0, METADATA_BEAT}
                               || META_END <= {1'b0, SOURCE_BEAT});
    if (!SHAPE_OK) begin : g_bad_exchange_geometry
        initial $fatal(1, "VX_hbm3e_guarded_exchange_burst_write_filter: invalid guarded exchange geometry");"""),
    (b"""    wire input_beat = client_req_beat == SOURCE_BEAT;""",
     b"""    wire input_beat = client_req_beat >= SOURCE_BEAT && {1'b0, client_req_beat} < SOURCE_END;"""),
    (b"""    wire fill_now = client_req_op == WRITE && input_beat && permit_source_fill && (&client_req_strobe);""",
     b"""    wire fill_now = client_req_op == WRITE && input_beat && permit_source_fill
                 && client_req_beat == permit_source_beat && (&client_req_strobe);"""),
    (b"""        fill_capture_fire |-> client_req_op == WRITE && client_req_beat == SOURCE_BEAT""",
     b"""        fill_capture_fire |-> client_req_op == WRITE && input_beat"""),
)

def apply(raw: bytes, *, reverse: bool = False) -> bytes:
    for before, after in (reversed(RECIPE) if reverse else RECIPE):
        old, new = (after, before) if reverse else (before, after)
        if raw.count(old) != 1:
            raise ValueError("missing or ambiguous exact patch context")
        raw = raw.replace(old, new, 1)
    return raw

def derive(raw: bytes) -> bytes:
    if sha256(raw).hexdigest() != SOURCE_SHA256:
        raise ValueError("exchange filter does not match the pinned source")
    result = apply(raw)
    if sha256(result).hexdigest() != OUTPUT_SHA256 or apply(result, reverse=True) != raw:
        raise ValueError("projected exchange filter digest or inverse mismatch")
    return result

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--manifest", action="store_true")
    args = parser.parse_args()
    try:
        if args.source.name != SOURCE or args.source.is_symlink() or not args.source.is_file():
            raise ValueError(f"explicit regular input required: {SOURCE}")
        output = derive(args.source.read_bytes())
    except (OSError, ValueError) as e:
        print(f"burst exchange filter projection: {e}", file=sys.stderr)
        return 2
    if args.manifest:
        receipt = {"format_version": 1, "recipe": "guarded-exchange-burst-write-filter-v1",
                   "source": {"filename": SOURCE, "sha256": SOURCE_SHA256},
                   "output": {"filename": OUTPUT, "sha256": OUTPUT_SHA256},
                   "inverse_verified": True}
        output = (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode("ascii")
    sys.stdout.buffer.write(output)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
