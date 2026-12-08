#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Reproduce the older two-layer raw-ARM veto from the qualified lender."""
import argparse
from hashlib import sha256
from pathlib import Path

p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
p.add_argument('lender_r2',type=Path)
p.add_argument('out',type=Path)
a=p.parse_args()
roles={
    'VX_dxa_fill_burst_owner_failed_hold.sv':(
        'e5fdc8e816ba976bb1f5c100d021100d6af4af9447965a2eb9585bc9eae42619',
        'b3d79f91d7835ab6301542d160eaea5a9e159490e4d21cc4724679eeec6b6119',
        [(b'    // A denied held ARM owns nothing and is not a competing acceptance.\n',b''),
         (b'        && !arm_fire && !aw_fire && !w_fire && !b_fire && !fill_capture_fire',
          b'        && !arm_valid && !aw_fire && !w_fire && !b_fire && !fill_capture_fire')]),
    'VX_dxa_fill_pair_failed_hold.sv':(
        '48e3cc4ea4904f0fc5390bc62757e435025a826c6a8916ad266814a0abb82a01',
        '8a260c466a211d11b0b9d47c96112e7ef2ab5cbfff5e98c9dad1ccee2102a451',
        [(b'        && !(|(arm_valid & arm_ready)) && !(|bind_valid) && !(|loan_valid)',
          b'        && !(|arm_valid) && !(|bind_valid) && !(|loan_valid)')]),
}
generated={}
for name,(expected,old,edits) in roles.items():
    body=(a.lender_r2/name).read_bytes()
    assert sha256(body).hexdigest()==expected
    for x,y in edits:
        assert body.count(x)==1
        body=body.replace(x,y,1)
    assert sha256(body).hexdigest()==old
    generated[name]=body
a.out.mkdir()
for name,body in generated.items():
    with (a.out/name).open('xb') as f:f.write(body)
    print(name,sha256(body).hexdigest())
