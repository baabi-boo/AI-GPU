# Generic synthesis check for guarded HBM scrub control

This check elaborates and maps the actual foreground permit port and
the finite patrol that instantiates it. It uses the pinned project
Yosys, Slang frontend and ABC mapper. The source list, topology and
counter geometry are checked from pre-mapping elaboration. Each mapped
netlist has nonzero sequential state and no unresolved cells or
latched state left over from the source.

This is a generic control-RTL check, not a technology library or
device build. The typed guard and PHY are external to the mapped
tops. The modeled native qualification is separate and does not
follow from a clean synthesis. No foundry area, timing/clock frequency,
FPGA measurements, power, stock firmware routing, or exact liveness
as physical memory stalls is claimed. Interpret the mapped counts
only with the pinned tool and parameter set in the receipt.

## Reproduce

In a configured out-of-tree build, pass the three tools from the
pinned OSS CAD Suite to the target:

```sh
make wave16-hbm3e-scrub-synthesis \
  W16_YOSYS=/path/to/suite/bin/yosys \
  W16_SLANG_PLUGIN=/path/to/suite/share/yosys/plugins/slang.so \
  W16_HBM3E_SCRUB_ABC=/path/to/suite/bin/yosys-abc
```

The [source-bound receipt](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-guarded-scrub-synthesis.json) retains both tool and
netlist hashes. The tables count generic primitive cells recursively
through the real child where it exists. They are not mapped area.

| Exact top and geometry | Flip-flops | All generic cells |
| --- | ---: | ---: |
| Permit port, default | 130 | 815 |
| Permit port, narrow | 52 | 717 |
| Patrol and its permit child, default | 432 | 2,865 |
| Patrol and its permit child, narrow | 264 | 2,242 |
