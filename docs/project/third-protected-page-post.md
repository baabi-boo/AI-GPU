# Third protected page: original POST and retirement

From the measured source [`f6a346f`](https://github.com/baabi-boo/AI-GPU/commit/f6a346f63d8260b506255e8e8b7765ceb3f91dc8), configure a separate pinned Verilator
RV64 B2 build, generate the stock hardware configuration, and run
`make wave16-dxa-third-post W16_VERILATOR=/path/to/pinned/bin/verilator`.
The [receipt](evidence/b2-wave-16/w16-dxa-third-post.json) binds the measured optional modeled board to that
source. No default target or tracked stock writer source changes.
The optional mounted writer projection adds only fixed LO384 decode;
its AW/W/B state machine is unchanged.

A single split AXI-Lite writer remains in use. Only the true third page
activation, after both first-warm jobs actually retire and the old writer
is quiet, selects the new episode. Two separately paid checked third
intakes must match the current scoped ledger and actual 384/256/256
frontier before the public POST can book. The unchanged POST body is
parameterized only for the original checked warm pair and the new
third pair. The new lower write is full-strobe 384, then the same upper
zero. The old page identity is denied, and a current-page request before
both stages are paid is also denied.

The real stock HI can commit and launch job 320 while its B is held.
Those events are not a paid POST. Two accepted stock Bs and the accepted
typed POST precede the owner's allow; the independent episode checks
context before registering the actual third host grant. A loss of
context before that final grant can leave the original raw head pending,
with no new public host permission. That timing case is separately
tested in the standalone fixture, not injected in the mounted healthy
run. Once actually granted, the new host path is monotonic for its own
original tickets. Older host grants remain separate.

| Third-page outcome | Actual POST Bs | Original completion-write Bs, cumulative | Final qualified / retired |
| --- | ---: | ---: | --- |
| Both new jobs succeed | 2 OKAY | 12 | 384 / 384 |
| First new job's second original completion B fails | 2 OKAY | 10 | 384 / 256 |

Both modes observe a genuine typed successful third POST in the mounted
model. The second case is a different write channel: the original
completion-write B for job 320 fails after service. The detailed original
result still reports committed writes to CTA0 and CTA2. The job's slot
and the younger slot stay owned, and 384 never launches. Already
committed data is not rolled back. Positive original completions retire
320, then 384; the ledger earns the actual empty 384 frontier.

Five inherited upstream failure/control runs show no new third-page writer
traffic; they do not actively submit a new third POST after each error.
The isolated fixture separately tests typed LO/HI-B negative results
without claiming real stock AXI-Lite DECERR in the mounted test.
This is a raw same-board third driver; the inherited typed P188 activity
still refers to the first warm pair. There is no generic retry, default
change, hardware qualification, physical timing or performance claim.
