#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Generate a single wrong prior-book condition for the P127 causal test."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN = "5967db41e5916e2d3a352023c3f7302643a88ca5e69ec2651e93315d4fd8a5e4"
BEFORE = b".binder_receipt_paid(p126_result_valid && p126_result_ready),"
AFTER = b".binder_receipt_paid(p126_result_valid),"


def project(data):
    if sha256(data).hexdigest() != PIN or data.count(BEFORE) != 1 or AFTER in data:
        raise ValueError("expected one prior payment condition in the exact P127 candidate")
    broken = data.replace(BEFORE, AFTER, 1)
    if broken.count(AFTER) != 1 or broken.replace(AFTER, BEFORE, 1) != data:
        raise ValueError("inverse custody payment control changed unrelated input")
    return broken


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = project(args.source.read_bytes())
    with args.output.open("xb") as f:
        f.write(result)
    print(sha256(result).hexdigest())


if __name__ == "__main__":
    main()
