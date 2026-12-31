# SPDX-License-Identifier: Apache-2.0
"""Independent process taking an optimistic revision-zero publication."""

import os
from pathlib import Path
import sys

import aigpu_drm as d
import aigpu_drm.store as st
import aigpu_drm.tensor as t


def main():
    runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
    db = st.Store(runtime, sys.argv[1])
    with t.Snapshot.decode(runtime, Path(sys.argv[2]).read_bytes()) as image:
        print("ready", flush=True)
        if input() != "start":
            raise RuntimeError("unexpected reader handshake")
        try:
            db.append(image, expected=0)
        except st.Conflict:
            print("conflict")
        else:
            print("committed")


if __name__ == "__main__":
    main()
