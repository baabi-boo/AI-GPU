# Opt-in duplex AXI path to four guarded SECDED lanes

The write side is the existing guarded AXI writer, with its unused
AR/R side tied inactive. The read side is the existing two-credit
guarded AXI reader. They share four physical SECDED lanes with the
banked patrol service, but occupy two distinct foreground client
positions. Each request and terminal retains its actual direction,
beat, tag, write data, or byte strobe. Maintenance uses the existing
lane-local P35 scrub bookings. The wrapper adds no transaction queue
or second address validator.

The symmetric AXI subset accepts aligned 64-byte unlocked INCR
beats. Both sides check the full burst before a guard
request can use a narrowed 26-bit physical beat. The exclusive 4 GiB limit
allows the last full beat at 0xffffffc0; a burst that crosses that
limit can never alias a lower beat. In-range crossings of a 4 KiB
boundary are rejected. Use the established shape and error-priority
rules of the two adapters, including read error-beat generation,
write-data drain, held B/R response, and masked merge semantics.

The reader keeps one accepted AXI AR and at most two guarded reads
in flight. A younger guard terminal can arrive earlier, but its host
R cannot pass the older beat and does not free a credit before the
appropriate R acceptance. The independent write's B can retire while
that older read remains pending. A further external readback must use
a new AR after the active read transaction drains. Read drain is not
a combined memory fence or a pause of a lane's patrol.

The host can start a finite maintenance job before issuing an
ordinary read of the same beat. The stock guard may accept that read
while it already owns a corrective scrub, but the younger native
read must not issue before the real old rewrite terminal. This is
distinct from an actual stalled native offered request.

## Configured modeled evidence

The [banked AXI SECDED path](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-axi-banked-secded-patrol-top.json) passed **3,049 checks**.
An older read of a scrubbing beat waited behind the true repair
return. A younger read paid its guard receipt but could not pass
the older host beat or free a third credit. An independent masked
write returned B, and peers accepted refresh, while the repair
was still owed. The last aligned beat below 4 GiB wrote and read
back on lane three. Out-of-range and in-range page crossings
returned their respective AXI errors without demand traffic.

```sh
make wave16-hbm3e-axi-banked-guarded-secded-patrol-top W16_VERILATOR=/path/to/verilator
```

This directed run used one native slot per lane and one active
AXI read transaction. The next host AR was held until the original
final R. The same-beat block prevented a native offer; it was not
an already offered request with READY held low. This test does
not qualify generic AXI, the default path, or physical memory.
