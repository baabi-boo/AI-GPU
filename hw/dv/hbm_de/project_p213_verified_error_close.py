#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Opt the actual mounted write-close authority into exact paid read errors."""
import argparse
from hashlib import sha256
from pathlib import Path

PROJECT={
    "board":("45d0614e4cb1b294c9d89412bdca4290db533701eca56f6f4affb44ed69048b3",
       "    VX_dxa_v2_verified_export_close_bind u_close_provenance (",
       "    VX_dxa_v2_verified_export_close_bind #(.ALLOW_VERIFIED_READ_ERROR_CLOSE(1'b1)) u_close_provenance ("),
    "driver":("3168f2f89e25cbf0b4ce52fda14838c5666ec55703b077066e55de5bfde93c4d",
       "        const bool must_close_write=verify_eligible() && verify_mode==Mode::Match;",
       "        const bool must_close_write=verify_eligible();"),
}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--role",choices=tuple(PROJECT),required=True)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args();raw=a.source.read_bytes()
    expected,old,new=PROJECT[a.role]
    if sha256(raw).hexdigest()!=expected or raw.count(old.encode())!=1:
        raise ValueError("expected one exact P212 authorized write-close integration anchor")
    with a.out.open("xb") as f:
        f.write(raw.replace(old.encode(),new.encode(),1))


if __name__=="__main__":
    main()
