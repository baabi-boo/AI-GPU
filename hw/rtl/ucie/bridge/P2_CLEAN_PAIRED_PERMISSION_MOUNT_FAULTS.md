# Mounted clean paired permissions: fault checks

These optional, pre-silicon simulations exercise two different error
boundaries of the P133 clean paired permission profile. Both drive
real mounted ingress, ordering, storage and public response handshakes.
The directory-error path and the healthy peer in the media-error run
also pay real directory responses. The backing media is a model. The tests do
not modify the default routes or add production recovery logic.

## Directory operand correction

The directory test changes one bit at the stock ECC decoder's input
for one selected H0 upper-half GETS lookup. It does not write to the
array or override the decoder's correction flag. The test observes the
modeled SRAM's unmodified read operand separately from the modified
decoder operand.
A correctable lookup must deny this request without a permission
write or verified-applied receipt. The original row and its sibling
permissions must remain unchanged while the canonical NACK is held
valid under requester backpressure. A fresh request without the test projection active
for that transaction must take the normal warm data path, edit only
the expected authority, and pay DATA_S after the verified reread.

## Matched modeled media error

The unmodified RTL tests a real pending lower-half media READ. A
healthy other-home request carrying the same numeric transaction ID
can complete first; the original request's matching media completion
then reports an error. This request must not install data or issue
a directory command. It retires with a held clean NACK, with no
fabricated ECC status, poison or data. This case starts from empty
authority on the failed home and checks preservation of the other
home, not an already-resident sibling on the failed home.

## Reproduce

Configure the exact source out of tree for `aigpu-b2-tile` and run
`make wave16-p2-clean-paired-permission-mount-faults`. The target
freshly builds and runs the unmodified media-error model and the
separately projected directory-operand model. Neither is a hardware
fault-injection result or a claim about arbitrary ECC faults,
rollbacks, dirty data, snoops, or physical memory recovery.
