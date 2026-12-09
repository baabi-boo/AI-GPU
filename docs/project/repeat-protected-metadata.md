# Repeat a protected metadata page without reset

From the measured source [`557937e`](https://github.com/baabi-boo/AI-GPU/commit/557937e3a57716dd1b5b9409fe7d9c146e7d84b7), configure a separate pinned Verilator
RV64 B2 build, generate its standard hardware configuration, and run
`make wave16-dxa-repeat-metadata W16_VERILATOR=/path/to/pinned/bin/verilator`.
The [receipt](evidence/b2-wave-16/w16-dxa-repeat-metadata.json) binds the actual mounted tests to that source.
This is an optional modeled board composition; the stock default
datapath and default targets are not changed.

The second rotation starts only from the previously active warm page after
the exact relative drain at ticket 256. A registered sample from the
current P189 ledger also needs the matching live epoch and seal,
staged/qualified/retired boundaries, empty slots and no old transaction
or fault. Historical pointers or the predecessor's certificate alone
are insufficient. The registered boundary prevents a combinational
feedback path to ingress readiness without accepting a stale drain.
A separate paid first activation arms the repeat controller, and original
stock receipt ownership remains intact under backpressure and failure.

The existing writer remains installed. The new path pays a real guarded
read revoke, four ordered full-strobe writes with their actual guarded
responses, and a separate real read install. It does not request a second
writer grant. The report is tested while held: it earns no read or stage
before accepted authorization and the actual new P189 scope. New ingress
also stops after a registered ledger protocol, transport or terminal fault.

| Third-page modeled outcome | New committed writes | New metadata read commands | New stages | Final staged / qualified / retired |
| --- | ---: | ---: | ---: | --- |
| Healthy | 4 | 4 | 2 | 384 / 256 / 256 |
| Third replacement write fails | 2 | 0 | 0 | 256 / 256 / 256 |
| Second metadata read fails after reopen | 4 | 2 | 0 | 256 / 256 / 256 |

The failed write test preserves the two genuinely paid new codewords
and verifies the failed and unattempted lines still carry the previous
values. The failed read is the second of the first third-page record,
after the lower read and genuine new activation have already paid. It
pays a true checked intake denial and blocks a fresh retry; it does not
undo the paid activation or the four committed writes, and this test
does not claim the read window was revoked. Separate predecessor-failure controls refuse
a new rotation after the first warm replacement fails, an original
completion-write response fails, or the retirement observation is
withheld from the ledger while the stock queue itself still finishes.

Tickets 320 and 384 are genuinely staged but not posted, dispatched or
retired here. The original P187 split POST and P188 host session remain
bounded to the earlier warm pair. The next gate requires third-page
POST and actual original job retirement, not another readback claim.
No physical HBM qualification, timings, performance, recovery or general
unbounded rotation is implied.
