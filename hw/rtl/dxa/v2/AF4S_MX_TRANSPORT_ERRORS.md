# AF4S MX transport error comparison

The [AF4S MX transport error comparison](../../../../docs/project/evidence/b2-wave-16/w16-dxa-af4s-mx-transport-errors.json) passed
**19,229** checks when the final modeled MX write failed and
**18,978** when the read before that write failed. The second
case never issued an MX write. Both returned the same preparation error,
retained the scratch lease, and started no stock work. The existing
positive case still passed **50,936** checks. No production RTL changed.

The simulator uses separate resets and one verified executable. Each
error target holds the actual accepted transport identity. The earlier 128
B of B-plane data and eight private raw-scale bytes remain in the model;
the MX beat is unchanged. A newer job and an old retry are each offered with
VALID held in separate runs; neither is accepted. These results do not
establish rollback, recovery, successful reuse, physical hardware or a
general deduplication guarantee.

```sh
make wave16-dxa-af4s-mx-transport-errors W16_VERILATOR=/path/to/verilator
```
