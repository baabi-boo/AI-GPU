# Generic synthesis of the AXI window controllers

The pinned Yosys, Slang and ABC flow checks two profiles of the
actual AXI drain, including its frozen AXI adapter and window
children, and two profiles of the standalone pair coordinator.
The drain's external guard interface stays a port. The standalone
coordinator's two drain configuration buses stay external. Neither
one is a map of the combined production aperture or silicon.

| Scope | Generic cells | One-bit flip-flops |
| --- | ---: | ---: |
| Drain, default | 9,388 | 3,108 |
| Drain, narrow | 8,368 | 2,901 |
| Pair coordinator, default | 1,489 | 216 |
| Pair coordinator, narrow | 666 | 97 |

Drain counts include the child modules; they are not wrapper-only
counts. Both actual runs had no reported latches or unresolved
cells. The gate checks the elaborated and mapped boundaries and
tracks the explicit combinational ABC script. Seven suite files
are byte-pinned, including launcher scripts and their binaries,
the loader, the Slang plugin, and the loaded techmap; this is not
a complete host runtime attestation.

Raw log and JSON fingerprints are retained separately from the
path-normalized flow and netlists. Both runs reproduced the
logical hashes. This does not establish equivalence, timing,
power, FPGA fit, foundry sign-off or physical behavior.

## Reproduce

From a configured out-of-tree B2 build with the pinned suite:

```sh
make wave16-hbm3e-axi-window-synthesis \
  W16_YOSYS=/path/to/suite/bin/yosys \
  W16_SLANG_PLUGIN=/path/to/suite/share/yosys/plugins/slang.so
```

The [source-bound receipt](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-axi-window-synthesis.json) holds both runs'
evidence digests and the four measured scopes.
