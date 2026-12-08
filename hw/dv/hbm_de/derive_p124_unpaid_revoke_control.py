#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""One causal local counterfactual: first held P123 VALID is not payment."""
import argparse
from hashlib import sha256
from pathlib import Path

p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
p.add_argument('source',type=Path)
p.add_argument('out',type=Path)
a=p.parse_args()
original=a.source.read_bytes()
assert sha256(original).hexdigest()=='d5a0ae5ef1f2a304bb5462d88e8cbc1cd7847e10374a78251a17a50266d856c7'
x=b'    VX_dxa_failed_source_zero_maintenance_owner u_zero_maintenance (\n'
y=b'''    logic p124_mutant_revoke_seen_q;
    always_ff @(posedge clk) begin
        if (reset) p124_mutant_revoke_seen_q <= 1'b0;
        else if (p123_result_valid) p124_mutant_revoke_seen_q <= 1'b1;
    end

'''+x
r=b'.revoke_result_paid(p123_result_valid && p123_result_ready)'
s=b'.revoke_result_paid(p123_result_valid && !p124_mutant_revoke_seen_q)'
assert original.count(x)==original.count(r)==1
out=original.replace(x,y).replace(r,s)
assert out.count(y)==out.count(s)==1 and out.replace(y,x).replace(s,r)==original
with a.out.open('xb') as f:f.write(out)
print(sha256(out).hexdigest())
