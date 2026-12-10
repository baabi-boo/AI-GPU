# Replay paid tensor-memory lease close

The optional lease owner accepts a close only for the identifier of the
current paid setup and once the caller supplies drain authority. That
authority has to be established by the enclosing product. The close is
not the original setup response: it requires an actual dedicated stock
DEALLOC and a separate QUERY with canonical empty fields. The same
allocation owner can accept a new, strictly increasing setup identifier
only after the close report is paid while the scope is still healthy.
A late diagnostic cannot retract a report already presented, but prevents
opening a new allocation when that report is paid. The dedicated stock
allocator produces a registered response pulse after each accepted
operation; it does not implement an independent held-response channel.
A reused or older identifier cannot become authority for a new close.

In a clean out-of-tree RV64 `aigpu-b2-tile` configuration:

```sh
make -C hw
make wave16-tmem-paid-lease-close W16_VERILATOR=/path/to/verilator
make wave16-tmem-paid-lease-close-mapped W16_YOSYS=/path/to/yosys
```

The configured source was [`61239ce`](https://github.com/baabi-boo/AI-GPU/commit/61239ceeb2575e8c464873ed3e37edc9a01f9efb). The test mounted the original
stock allocator and checked that an early close did not spend it, the
first exact close removed the live bitmap, and a subsequent setup
really opened the same region without reset. When the test hid the real
empty-query observation, the extent was empty but the close did not
certify success or reopen. The generic-map checks are separate; they
are not timing, placement, or physical-array evidence.

The default cold job still uses its original one-shot allocation. The two
original file cases and all six selectable-codec cases matched their
prior outputs. This milestone does not implement a full cold job restart,
clear old contents, or claim a real hardware result.
See [the machine-readable receipt](evidence/b2-wave-16/w16-dxa-paid-tmem-lease-close.json).
