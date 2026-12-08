# Generic mapping and bounded checks for the RS slice port

This opt-in target maps only the [RS slice backing port](RS_SLICE_BACKING_PORT.md).
It preserves the exact 34-port RTL interface, uses the pinned Yosys/Slang/ABC
suite and combinational ABC flow, and checks the resulting module for
unresolved cells, latches and structurally invalid connectivity.
Each configuration is mapped twice and compared as normalized JSON,
including source roles and cell connections.

| Configuration | Generic cells | Flip-flops |
| --- | ---: | ---: |
| Active, 8-bit partition | 3,182 | 1,175 |
| Active, 3-bit partition at top of aperture | 3,127 | 1,175 |
| Inert default | 1,574 | 517 |

The bounded RTL-to-mapped miter compares all visible outputs at steps
2–4 after reset at step 1 using defined inputs. The default check
allows arbitrary request and reply inputs: direct lower reply READY
and the sticky diagnostic are not asserted to remain zero. The
active map offers the last legal beat at `0x00007fffffc0`, with lower
READY held low. The first out-of-range byte address `0x000080000000`,
a 48-bit alias, the wrong partition, and a poisoned read return a
held zero-data error without a lower offer.

A separate 3–6-step sequence proves each modeled leaf write admission
with lower READY asserted. Full and zero masks reject a synthetic
corrected echo without paying the outstanding write; a later matching
canonical reply produces a poisoned zero-data terminal. A partial
write can accept a syntactically valid corrected reply. These proofs drive
synthetic leaf replies; no P52 service or PHY model is instantiated.

```sh
make wave16-hbm3e-rs-slice-synthesis W16_YOSYS=/path/to/oss-cad-suite/bin/yosys \
  W16_SLANG_PLUGIN=/path/to/oss-cad-suite/share/yosys/plugins/slang.so
```

The [exact receipt](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-rs-slice-synthesis.json) records 17 bounded outcomes.
These are structural generic maps and bounded standalone checks, not
technology mapping, physical timing, unbounded proof, or integration
at the coherent SoC boundary.
