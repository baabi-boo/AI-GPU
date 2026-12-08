#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the real P121 observation board onto the new snapshot-only path."""
import argparse
from hashlib import sha256
from pathlib import Path
import json
from derive_p122_stock_snapshot_top import OLD, NEW, PUBLIC

SHA='07f1657ae281b67abf1e4c49f2ca800efdae24b33ea6f97e7ef72a6e621e3b84'
BEFORE='tb_'+OLD.removeprefix('VX_')+'_top'
AFTER='tb_'+NEW.removeprefix('VX_')+'_top'

def project(raw):
    if sha256(raw).hexdigest()!=SHA:
        raise ValueError('exact mounted P121 ancestor changed')
    text=raw.decode('utf-8')
    edits=[]
    def put(a,b):
        nonlocal text
        if text.count(a)!=1:
            raise ValueError('wrong exact old board anchor')
        text=text.replace(a,b,1)
        edits.append((a,b))
    put(f'module {BEFORE} import',f'module {AFTER} import')
    a='    output wire p121_result_valid,\n'
    put(a,PUBLIC+a)
    put(f'\n{OLD} #(\n',f'\n{NEW} #(\n')
    put('native-p121-rs-stock-abort-tombstone','native-p122-rs-stock-snapshot-disposal')
    a='    ) u_dut (\n'
    pins=''.join('        .'+line.rstrip(',').split()[-1]+',\n' for line in PUBLIC.splitlines())
    put(a,a+pins)
    inverse=text
    for a,b in reversed(edits):
        if inverse.count(b)!=1:
            raise ValueError('nonunique exact board inverse')
        inverse=inverse.replace(b,a,1)
    if inverse.encode('utf-8')!=raw:
        raise ValueError('board inverse failed')
    return text.encode('utf-8'),len(edits)

def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument('source',type=Path)
    p.add_argument('out',type=Path)
    a=p.parse_args()
    result,n=project(a.source.read_bytes())
    with a.out.open('xb') as f:
        f.write(result)
    print(json.dumps({'input':SHA,'output':sha256(result).hexdigest(),'edits':n,'inverse':True},sort_keys=True))

if __name__=='__main__':
    main()
