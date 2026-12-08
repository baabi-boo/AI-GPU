#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Single-change testing controls for the clean paired permission coordinator."""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import json

ROLE="VX_l2_clean_paired_permission_coordinator.sv"
PIN="cff137756d3e50e95e63afc29f7db613b70bc1356e6a2a957e474a231c4711b3"
EDITS={
 "omit-sibling-comparison":(
  b"&& dir_edit.status == L2_CLEAN_PAIR_EDIT_WRITE && dir_rsp_after_row == dir_edit.next_row) === 1'b1;",
  b"&& dir_edit.status == L2_CLEAN_PAIR_EDIT_WRITE\n        && dir_rsp_after_row.readers[req_q.addr[6]] == dir_edit.next_row.readers[req_q.addr[6]]) === 1'b1;",
 ),
 "ignore-late-hard-before-offer":(
  b"if (hard_before_public || (wants_read && !read_owned))\n                        rsp_q <= terminal(COH_RSP_NACK, '0, 1'b0);",
  b"if (wants_read && !read_owned)\n                        rsp_q <= terminal(COH_RSP_NACK, '0, 1'b0);",
 ),
}
def main():
 p=ArgumentParser(allow_abbrev=False,description=__doc__)
 p.add_argument("mode",choices=EDITS)
 p.add_argument("source",type=Path)
 p.add_argument("destination",type=Path)
 a=p.parse_args()
 x=a.source.read_bytes(); before,after=EDITS[a.mode]
 if a.source.name!=ROLE or sha256(x).hexdigest()!=PIN or x.count(before)!=1 or after in x:
  raise ValueError("expected exact source and unique causal anchor")
 y=x.replace(before,after,1)
 if y.count(after)!=1 or y.replace(after,before,1)!=x:
  raise ValueError("control does not restore exact production bytes")
 a.destination.mkdir()
 with (a.destination/ROLE).open("xb") as f:f.write(y)
 print(json.dumps({"scope":"test-only compiled mutation","mode":a.mode,"input":PIN,"output":sha256(y).hexdigest(),"sites":1},sort_keys=True))
if __name__=="__main__":
 main()
