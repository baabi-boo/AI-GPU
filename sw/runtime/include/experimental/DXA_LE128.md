# DXA LE128 host codec

`vortex::dxa::le128` is an optional C++17 codec for the version-one,
128-byte little-endian descriptor record used by the P164/P165
guarded DXA queue. It represents the exact fixed profile: 32-bit
source address and strides, 8-bit dimensions, signed nine-bit origins
and a 14-bit expected byte count (LMEM addressing width 13). The public
fields deliberately use wider C++ types where overflow must be rejected
rather than truncated.

`validate` checks the canonical field representation. `encode` writes
the complete record only after validation; `decode` changes the output
only after the complete input has passed checks. Use `status_name` for
diagnostic text. This is not the older DCR interface, a transport, a
driver submission API, a memory mapping, or a security authorization
check. A wire-valid record can still fail the fetcher's dynamic span checks.
Default library builds, backends, and installed headers are unchanged.

From an out-of-tree configured build, opt in explicitly:

```sh
make -C sw/runtime dxa-le128
make -C sw/runtime dxa-le128-install DXA_LE128_INSTALLDIR=/absolute/private/prefix
```

Use `#include <dxa_le128.h>`, the installed `include` path, and link
`lib/libvortex-dxa-le128.a` explicitly. The two files install together;
`dxa-le128-install` requires an explicit prefix and is not the ordinary
runtime installation. `dxa-le128-clean` removes just the optional archive
and its compiled object from the build tree.

Check out the exact configured source linked below. In a fresh out-of-tree
RV64 `aigpu-b2-tile` build of that revision, run
`make wave16-dxa-le128 W16_VERILATOR=/absolute/path/to/verilator` with the
pinned Verilator 5.050. The test builds a private installation and links
both executables to its actual one-member static archive. The evidence
records the installed package hashes separately from the mounted-test archive.

| Evidence scope | Result |
|---|---|
| Host-only | 7,294 checks, including five fixed golden records (three literal layouts and two explicit codec-byte variants), deterministic valid/invalid cases, overwide inputs, and unchanged outputs on rejection |
| Stock RTL differential | 8,311 checks over 2,979 cycles and 101 cases; 42 actual P33 records matched byte-for-byte and 59 software-fed P32 cases returned the expected result |

The 59 software-fed P32 cases include 42 canonical accepts, 14 malformed
records, and three structurally valid records denied by dynamic span rules. P33
terminal records and P32 outcomes are independently observed: the test
uses 84 actual guard writes, 202 actual guard reads, and 84 accepted
P32 commands. Held public commands and reports are observed separately.
The result checks compatibility with unchanged P32/P33 RTL, not live
host-to-device transfer, physical memory, throughput, or deployment.

Configured source: [`d443603`](https://github.com/baabi-boo/AI-GPU/commit/d443603dae53cae6c91c7453b1279d4cacfac434). [Exact evidence](../../../../docs/project/evidence/b2-wave-16/w16-dxa-le128.json).
