# Optional same-home clean ingress buffer

The optional clean paired P2 profile can capture a second legal request
from the other core for a different 128-byte line of the same home.
The request occupies that core's existing slot and retains its entire
original tuple. It reserves the line immediately but does not own the
downstream transport or assert a request into the mesh.

The buffered request may advance to an ordinary offer only after the
guard accepts the older transport owner's return and current admission
still permits work. No buffered request is offered or issued on that
acceptance edge.
The accepted pending request has priority over a later fresh same-home
offer. Existing same-line protection remains in force through the older
request's actual public acceptance. Distinct lines may complete in a
different public order if one result remains under requester backpressure.

A pending record remains immutable while media admission is closed or
its home is parked, as checked separately at the guard's modeled pins.
The buffer adds no timeout, cancellation, or recovery protocol. The
measured mounted scenarios are bounded clean reads; the predecessor and
buffered request use distinct lines for the positive case, and an idle
core attempts the older line's other half in a separate control run.
There is still only one same-home stock transport owner.

The default routing, stock transport and backing, and previous paired
release profiles are unchanged. These simulations do not measure
throughput, qualify physical memory, or establish dirty/snoop service.

## Reproduce

Configure the exact repository out of tree for `aigpu-b2-tile`, then run
`make wave16-p2-clean-paired-buffer-guarded-rs-soc`. It builds one
optional mounted executable and launches the distinct-line and same-line
scenarios as separate processes. That executable is freshly built,
independent of the direct build. The pure policy and isolated guard
counts are separate from those mounted checks.
