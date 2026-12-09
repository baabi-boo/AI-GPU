# Guarded warm POST and second-batch retirement

Use a clean checkout with pinned Verilator 5.050 and the separately configured
RV64 B2 hardware profile. Generate the standard hardware configuration and
run `make wave16-dxa-warm-post W16_VERILATOR=/path/to/pinned/bin/verilator`.
The [measured receipt](evidence/b2-wave-16/w16-dxa-warm-post.json) binds the three actual mounted processes to
[`e8c16c3`](https://github.com/baabi-boo/AI-GPU/commit/e8c16c304113a9b2014ec22eb64d913f492de83d). This is an opt-in modeled profile, not a change to default targets.

The cold master keeps the normal split address/data/response behavior. The
writer handoff waits for both authentic old tail writes and their paid stock
responses. It changes only write ownership; the cold read channels remain
independent. Only the freshly paid active page, both newly staged tickets,
and the original fully retired boundary may book the bounded warm POST.
The original split writer's sole projected addition is the fixed lower
word 256. It sends the real lower write, pays the matched B, and owes the
upper write separately. A duplicate 192 or third ticket 320 after successful
retirement is not accepted into metadata acquisition.

The stock HI commit is not its B handshake. In the positive fixture qualified
tail 256 and real job 192 dispatch happened while the real HI B was held;
it stayed held across 268 modeled edges. The original job was not cancelled
or replayed. The outward warm POST would not pay until the actual matching
B and exact qualified-tail witness existed, and the board withheld the
original host retirement while the receipt remained unaccepted. Once the
receipt paid, the actual host result retired the exact first warm job, then
the second. The fixture verified the newly shifted payload bytes in stock
local memory and the old cumulative tails, not only terminal counters.

| Modeled result | Healthy | Reload media error | First warm job completion-write error |
| --- | ---: | ---: | ---: |
| Warm stock AXI-Lite AW / W / B | 2 / 2 / 2 | 0 / 0 / 0 | 2 / 2 / 2 |
| Original host completions accepted, old plus new | 4 | 2 | 3 |
| Original completion-write B payments, old plus new | 8 | 4 | 6 |
| Final retired tail | 256 | 128 | 128 |
| Final retained slots | 0 | 0 | 2 |

The third-write reload error rejects a warm POST even when offered. The
first warm job's second original completion B error retains the two owned
slots, parks the queue, and does not launch the younger job. This does not
undo already written row data. Only one warm page and one pair are covered.
An already held successful POST receipt stays stable, but a new independent
fault can prevent it from authorizing release. A malformed response faults the owner; a
missing response leaves the debt unpaid. Neither fabricates a completion
or promises automatic recovery. The full fixed P168/P169 host session still needs its
separate rollover extension. No general retry/recovery, physical HBM, performance or
hardware-qualification claim is made.
