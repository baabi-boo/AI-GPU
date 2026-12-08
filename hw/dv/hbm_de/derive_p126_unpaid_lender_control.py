#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Local counterfactual: a held P125 VALID cannot book binder custody."""
import argparse
from hashlib import sha256
from pathlib import Path

p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
p.add_argument('source',type=Path)
p.add_argument('out',type=Path)
a=p.parse_args()
raw=a.source.read_bytes()
assert sha256(raw).hexdigest()=='ee6bbab2d7deb93e72a477fce1ee892c7f5078dde2d596c7a7df92f6f44682d1'
x=b'    VX_dxa_failed_source_binder_custody_owner u_binder_custody (\n'
y=b'''    logic p126_counterfactual_seen_q;
    always_ff @(posedge clk) begin
        if (reset)
            p126_counterfactual_seen_q <= 1'b0;
        else if (p125_result_valid)
            p126_counterfactual_seen_q <= 1'b1;
    end

'''+x
v=b'.prior_paid(p125_result_valid && p125_result_ready)'
m=b'.prior_paid(p125_result_valid && !p126_counterfactual_seen_q)'
assert raw.count(x)==raw.count(v)==1
changed=raw.replace(x,y).replace(v,m)
assert changed.count(y)==changed.count(m)==1 and changed.replace(y,x).replace(m,v)==raw
with a.out.open('xb') as f:f.write(changed)
print(sha256(changed).hexdigest())
