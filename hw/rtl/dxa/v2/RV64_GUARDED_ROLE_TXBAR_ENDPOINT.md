# Private stock RV64 TXBAR endpoint for one grouped CTA role

This opt-in consumer connects one typed role of the [grouped CTA role
projector](GUARDED_CTA_ROLE_PROJECTOR.md) to a private RV64 mailbox and
stock transaction-barrier path. The projector keeps the one original
provider terminal; the endpoint does not fabricate an original terminal
or convert a peer's result into local byte credit.

The local grant leases one private kernel launch sequence and one common
group epoch. These are independent identities. Firmware must make a matching CLAIM and separately program local
stock EXPECT before the binder can launch the group.
The endpoint tracks actual accepted local role events and typed results.
A typed result reporting success must match the accepted full group
epoch, selected role and event byte count. An authentic preflight error
can complete without an event. An inconsistent result does not produce
successful local byte credit.

The matching result must first be accepted by the private mailbox,
and local stock WAIT must be applied before exactly one TXBAR can be
accepted. The test firmware loads that result before issuing WAIT.
The peer typed result and the raw provider terminal do not have to be
retired to resume this successful core. Later, the matching private
program acknowledgment, trusted external drain certificate and local
mailbox release are distinct obligations. A held member receipt cannot
free the barrier. The trusted outer binder must signal group retirement
after every actually owed role and raw receipt; the successful endpoint
then becomes reusable. A failure does not clear its barrier or reopen
its slot through ordinary retirement. Recovery requires coordinated
reset by the trusted owner.

The first integration exercises one real privately derived stock RV64
core and one live independently backpressured peer sink. The peer has
its own real stock LMEM backing, but no second core or firmware observes
that result in this fixture. This is modeled-memory presilicon
verification, not a default-core, coherent system or physical-device
qualification.

Run from an out-of-tree configured build:

```sh
make wave16-dxa-rv64-guarded-role-txbar-endpoint W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-txbar-endpoint.json) records 23,127
checks in 1,514 cycles. The directed barrier stall held
permission before TXBAR became valid; it was not a stall imposed on an
already-valid stock TXBAR offer.
