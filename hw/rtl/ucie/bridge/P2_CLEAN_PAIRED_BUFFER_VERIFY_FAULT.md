# Buffered clean request across a directory readback failure

This verification-only target combines the optional P137 buffer with the
same exact selected post-write decoder perturbation used in P136. The
buffer, stock transport, backing model, P137 default configuration, and
permission logic are unchanged. The test does not introduce a public
injection interface.

The older paired clean release already owns the guarded transport when
the other core presents a request for a different 128-byte line in the
same home. The younger request must be accepted into the real buffer,
and its original fields remain stable after the producer stops driving
it. It is not a stock transport owner and must not assert a downstream
request while pending.

The older write still changes one existing directory row in the RTL
model. The test alters only the selected decoder input at
its post-write reread. The failed verification parks the affected home
and prevents a verified success acknowledgment; it does not undo the
write. The responder holds the exact clean NACK until the requester
accepts it unchanged.

The younger request remains pending while the old result is ejected and
paid, and for the measured interval afterward, without a new offer,
route, directory access, data operation, or response. Retention is not
a timeout, retry, cancellation, reset, or recovery result. This test
does not measure another home's progress while the younger core is
occupied, nor qualify physical memories.

## Reproduce

Configure the exact source out of tree for `aigpu-b2-tile`, then run
`make wave16-p2-clean-paired-buffer-verify-fault`. This builds the
separate selected fault variant. The normal P137 mounted ordering
scenarios remain available without that perturbation.
