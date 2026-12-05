<!-- SPDX-License-Identifier: Apache-2.0 -->

# Optional passive fabric retry observation checker

This standalone, host-only helper checks a **synthetic** ledger of accepted
transactions and replay observations. It only reads an explicitly supplied
invented fixture; it does not build, launch, inspect or drive a model or device.
No real replay is generated or proven. This directory is not registered with
the default seven-target DV driver and does not read or modify the clean v2
ordinary policy or trace.

## Run locally

From the repository root on Linux, with standard-library Python 3.10+ and no build. The CLI accepts a regular fixture file, not a final-path symlink:

```sh
python3 -I -B -S hw/dv/noc_coherence/sim/ordinary_retry/oracle.py \
  hw/dv/noc_coherence/sim/ordinary_retry/fixtures/ordered-retry.json
python3 -I -B -S -m unittest discover \
  -s hw/dv/noc_coherence/sim/ordinary_retry -p 'test_oracle.py' -v
```

The successful fixture reports `ACCEPTED_INVENTED_OBSERVATIONS_ONLY` and
`native_evidence: false`. Transaction 36 is first observed fresh at edge 2,
accepted as replay at edge 5 and delivered once at edge 7. Transaction 77 is
observed fresh at edge 3 and delivered once at edge 8 without a credited replay.
Three quiet rows follow. The edge numbers are invented observations, not
recommended timing for a device.

The negative control contains matching replay offers and status indications,
but no accepted replay. It exits 1 with
`REJECTED` / `edge 7: TARGET_REPLAY_REQUIRED` on stderr, with no acceptance
on stdout:

```sh
python3 -I -B -S hw/dv/noc_coherence/sim/ordinary_retry/oracle.py \
  hw/dv/noc_coherence/sim/ordinary_retry/fixtures/offers-only.json
```

## What a pass means

- **Ordered acceptance.** This fixed two-read, one-endpoint profile requires
  both distinct requests to be accepted on earlier rows than the first
  retirement. Issue, fresh link transfer and endpoint delivery each follow a
  separately tracked order. An offer counts only when ready. The endpoint
  cannot deliver either key again anywhere in the recorded window, including
  after the minimum quiet interval.
- **A transaction-specific retry observation.** A selected fresh or replay
  source must agree with the common accepted-link observation on the same
  row. The required replay must follow its original and match the full
  transaction key, direction, sequence, slot, and entire normalized 512-bit
  watched image. The first accepted replay must precede the target delivery;
  an ordinary stall or link-wide retry status cannot substitute. The fixed
  fixture demonstrates sequence wrap from 255 to 0.
- **Stable committed data.** DATA_S handshakes must match eight predeclared
  64-bit words. A separate endpoint receipt slot for each key stays empty
  until its delivery, then must match all eight words on every subsequent row.
  The slots are fixture readbacks, not physical L1 or memory measurements.
- **Bounded completion.** Rows are consecutive from zero. This fixture alone
  limits issue-to-delivery to 8 edges, first accepted replay-to-delivery to
  3, and the final index to 16, all inclusive. A repeat replay cannot extend
  the limit. Completion also needs three contiguous quiet rows with no
  watched offers, no pending requests or occupied retry entries, cleared
  replay flags, and all observed per-direction/VC credits at baseline.
  This checks terminal credit restoration, not cycle-by-cycle conservation.

## Format and limits

The JSON top level has schema `aigpu.fabric-retry.invented-observations/1`,
profile `two-ordered-shared-reads/fixture-v1`, and `rows`. Each row contains
the edge ordinal; nullable request, fresh, replay, mux and delivery offers;
the two post-edge committed slots; and post-edge accounting. A non-null offer
has a Boolean `ready`; only `true` is treated as acceptance. The source and
mux observations are separate columns in a normalized logical row, not a
physical capture interface. The checked widths and fixed fixture expectations
are in `oracle.py`. Raw transport bytes, resets, general interleaving,
and the ordinary trace schema are outside this profile.

A digest identifies input bytes; neither it nor matched columns authenticate
capture origin, source selection, execution, or the cause of a replay. A
successful check does not guarantee retry recovery or the absence of later
duplicates beyond the captured rows. There is no native, RTL, physical,
assertion, full-suite or signoff evidence here. The test suite creates only
mutated copies of invented observations.

The helper, tests and fixtures are Apache-2.0. See the accompanying SPDX
notice in `fixtures/LICENSE.txt`.
