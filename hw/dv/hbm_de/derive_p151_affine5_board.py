#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Adapt the exact P112 passive fixture to stock affine rank-five byte mode."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

OLD = "dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile"
NEW = "dxa_v2_rv64_guarded_role_pair_rs_audited_affine5_tile"
SOURCE_SHA256 = "7d0dbf0cddaf67601b4650749a7c534473d60b429dcfc2684be5380a4602645c"
OUTPUT = "tb_" + NEW + "_top.sv"

EDITS = (
    ("module tb_" + OLD + "_top import", "module tb_" + NEW + "_top import"),
    ("\nVX_" + OLD + " #(", "\nVX_" + NEW + " #("),
    (' .INSTANCE_ID("native-p112-rs-audited-resident-buffered-stock"),',
     ' .INSTANCE_ID("native-p151-rs-audited-affine5-stock"),'),
    ("""        .bind_rank(3'd1),
        .bind_elem_log2(2'd3),
        .bind_source_base(source_base),
        .bind_extent(40'd9),
        .bind_expected_bytes((@CFG_LMEM_LOG_SIZE+1)'(72)),
        .bind_decompress(1'b1),
        .bind_input_bytes(32'd70),
        .bind_shape('0),
        .bind_origin('0),
        .bind_strides('0),
        .bind_oob_fill('0),""",
     """        // Axis zero is the low packed index. All in-bounds byte
        // positions use exactly the original guarded c6 path.
        .bind_rank(3'd5),
        .bind_elem_log2(2'd0),
        .bind_source_base(source_base),
        .bind_extent({8'd3, 8'd2, 8'd2, 8'd2, 8'd2}),
        .bind_expected_bytes((@CFG_LMEM_LOG_SIZE+1)'(48)),
        .bind_decompress(1'b0),
        .bind_input_bytes(32'd0),
        .bind_shape({5{8'd2}}),
        .bind_origin('0),
        .bind_strides({32'd40, 32'd17, 32'd8, 32'd3, 32'd1}),
        .bind_oob_fill(64'he7),"""),
    ("        .bind_codec(2'd1),", "        .bind_codec(2'd0),"),
)
EDITS = tuple(tuple(part.replace("@CFG_LMEM_LOG_SIZE", chr(96) + "VX_CFG_LMEM_LOG_SIZE")
                    for part in edit) for edit in EDITS)


def project(raw):
    if sha256(raw).hexdigest() != SOURCE_SHA256:
        raise ValueError("nonexact frozen P112 passive fixture")
    source = raw.decode("ascii")
    body = source
    for old, new in EDITS:
        if body.count(old) != 1 or new in body:
            raise ValueError(f"unexpected exact P112 anchor: {old.splitlines()[0]!r}")
        body = body.replace(old, new, 1)
    inverse = body
    for old, new in reversed(EDITS):
        if inverse.count(new) != 1:
            raise ValueError("nonunique inverse passive fixture edit")
        inverse = inverse.replace(new, old, 1)
    if inverse != source:
        raise ValueError("passive fixture inverse did not restore the source")
    result = body.encode("ascii")
    return result, {"source_sha256": SOURCE_SHA256, "sha256": sha256(result).hexdigest(),
                    "file": OUTPUT, "bytes": len(result), "edits": len(EDITS), "inverse_verified": True}


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out-dir", type=Path)
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result, meta = project(args.source.read_bytes())
    if args.out_dir is not None:
        args.out_dir.mkdir(exist_ok=False)
        with (args.out_dir / OUTPUT).open("xb") as stream:
            stream.write(result)
    print(json.dumps(meta, sort_keys=True))


if __name__ == "__main__":
    main()
