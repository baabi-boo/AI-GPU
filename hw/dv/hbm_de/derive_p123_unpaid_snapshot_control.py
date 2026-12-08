#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""One local causal mutation: consume only first held P122 VALID as paid."""
import argparse
from hashlib import sha256
from pathlib import Path

p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
p.add_argument("top",type=Path)
p.add_argument("out",type=Path)
a=p.parse_args()
data=a.top.read_bytes()
assert sha256(data).hexdigest()=='b44bb29ce5e8c641773af1c40ad57b1e82eff5a0ac4990686898d2b2b986f897'
x=b'    VX_dxa_failed_source_audit_revoke_owner u_failed_source_revoke (\n'
# Rising history prevents a second pulse while the old valid remains held.
y=b'''    logic p123_counterfactual_seen_q;
    always_ff @(posedge clk) begin
        if (reset) p123_counterfactual_seen_q <= 1'b0;
        else if (p122_result_valid) p123_counterfactual_seen_q <= 1'b1;
    end

'''+x
r=b'.disposal_result_paid(p122_result_valid && p122_result_ready)'
s=b'.disposal_result_paid(p122_result_valid && !p123_counterfactual_seen_q)'
assert data.count(x)==data.count(r)==1
new=data.replace(x,y).replace(r,s)
assert new.count(y)==new.count(s)==1 and new.replace(y,x).replace(s,r)==data
with a.out.open('xb') as f:
    f.write(new)
print(sha256(new).hexdigest())
