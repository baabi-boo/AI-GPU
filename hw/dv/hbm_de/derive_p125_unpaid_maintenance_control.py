#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Local causal control: first held P124 OK is not actual payment."""
import argparse
from hashlib import sha256
from pathlib import Path

p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
p.add_argument('source',type=Path)
p.add_argument('out',type=Path)
a=p.parse_args()
raw=a.source.read_bytes()
assert sha256(raw).hexdigest()=='9422f58634cdf0d4419d86439b2a3eddcf75df628850dec65de248f1d6d4eddc'
x=b'    VX_dxa_failed_source_lender_custody_owner u_lender_custody (\n'
y=b'''    logic p125_counterfactual_seen_q;
    always_ff @(posedge clk) begin
        if (reset)
            p125_counterfactual_seen_q <= 1'b0;
        else if (p124_result_valid)
            p125_counterfactual_seen_q <= 1'b1;
    end

'''+x
v=b'.maintenance_paid(p124_result_valid && p124_result_ready)'
m=b'.maintenance_paid(p124_result_valid && !p125_counterfactual_seen_q)'
assert raw.count(x)==raw.count(v)==1
changed=raw.replace(x,y).replace(v,m)
assert changed.count(y)==changed.count(m)==1 and changed.replace(y,x).replace(m,v)==raw
with a.out.open('xb') as f:f.write(changed)
print(sha256(changed).hexdigest())
