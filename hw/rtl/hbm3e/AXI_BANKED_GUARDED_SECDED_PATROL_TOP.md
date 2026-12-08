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
beats. Both sides check the whole burst before converting the
byte address to a 26-bit physical beat. The exclusive 4 GiB limit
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
distinct from an actual stalled native offered request. The directed
fixture is designed to check both physical debt and host ordering
without claiming generic AXI compliance, shared-coherence ordering,
physical HBM or default integration.
