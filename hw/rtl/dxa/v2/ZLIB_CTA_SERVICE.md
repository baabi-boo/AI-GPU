# Opt-in guarded zlib-to-CTA service

`VX_dxa_v2_zlib_cta_service` accepts an explicit contiguous zlib
descriptor. It uses the published guarded zlib source, the CTA bank
bridge, and the typed completion receiver and dispatcher. It adds
the missing byte-stream-to-row packing and sparse multicast. It does
not add or reinterpret a stock codec ID.

The descriptor names a bounded, beat-aligned source window, output
span and selected CTAs. The zlib member can start at an unaligned byte. The service rejects an
unusable destination before launching the source. The first real
accepted guard READ books a single held expectation; an immediate
source window rejection has no READ, expectation or CTA notification.
Only a genuine matched source terminal populates the held aggregate's
separate source, zlib, raw-codec and transferred-byte diagnostics.

Rows collect explicitly masked bytes and remain frozen until their
real matching commit has been accounted for. Each selected CTA's
completed bytes come from its own true bridge commit, backed by the
stock DMA grant, not from source progress or a buffered offer. Even
a full committed byte count cannot promote a failed checksum to
success. The result joins the real source terminal with drained row
debt. A source or sink error stops additional row offers, preserves
already offered transfers and reports genuine committed bytes. The
source drains without shared reset; provisional writes are not undone.

## Reproduce the directed integration

```sh
make -j1 wave16-dxa-zlib-cta-service W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-zlib-cta-service.json)
covers one valid stored zlib member, an independently encoded readable
bad Adler trailer, invalid destination, and invalid source window.
For the first two, the genuine modeled Adler-only read is held until
all eight selected bank writes and independent stock LSU readbacks
are checked. The bad member leaves the same full committed counts
but receives the exact typed integrity failure. Destination/window
preflights are verified separately.

The fixture is a modeled PHY with real stock bank RTL and selected
CTA0/2. The modeled late trailer is not a media fault or a sink write
error. The defensive sink-error drain is not dynamically exercised
by this stock bridge fixture. This is not an arbitrary-format,
default stock instruction, background scrub, rollback, host visibility,
or physical device claim.
