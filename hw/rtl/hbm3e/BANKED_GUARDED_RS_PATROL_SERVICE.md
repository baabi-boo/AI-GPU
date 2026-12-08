# Opt-in independent guarded RS patrols

The banked RS codeword path keeps one trusted format declaration.
This service mounts four independent finite patrols behind that
same declaration without changing the PHY transport or media
format. RUN and CTRL do not transfer before the registered open.
A rejected first declaration requires coordinated reset. The
channel schedulers still handle autonomous refresh while closed.

Lane l accepts a P35 local half-open byte span and owns its
own run tag, pause/resume/stop, time and attempt limits, cursor,
and typed terminal. Its 24-bit local beat is routed as
`{local_beat, lane[1:0]}`. The allowed local exclusive byte end
is 0x40000000. A run tag is local to its owning lane; similarly
tagged work on a different lane is not a target for control.
No global stop, span planner, or coherent error boundary is added.

Foreground clients can READ or WRITE through their existing
per-lane guards. A raw foreground offer targeting a lane can
suppress a new scrub reservation there even before the offer is
admitted. A trusted busy hint is also lane-local. Neither input
withdraws an escrowed scrub, a pending native transfer, or a held
terminal. If a scrub discovers correctable data, existing guard
ordering prevents the same beat from issuing a younger native
request until the actual matching RS rewrite terminates. Receiving
or holding a separate patrol result does not own that beat.
A P35 MEDIA_ERROR does not distinguish every source of failure.

All memory exchange retains the fixed RS1 model's real directional
576-bit mode, independent lane refresh, and eight-bit completion
token scope. No codeword authentication, physical Chipkill,
global fairness, default memory route, or reset/debt recovery is
claimed.

## Configured modeled evidence

The [banked RS patrol service](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-banked-rs-patrol-service.json) passed **6,016 checks**.
All four lanes refreshed while the format was unbound, with no
patrol or foreground admission. Three lanes later ran patrols.
A paused lane accepted its own tagged RESUME while a peer's
repair write was still owed. A genuinely blocked foreground offer
deferred its target patrol, with the pressure signal confined to
that lane. The two held patrol
results kept independent credit, and a separate known
uncorrectable read returned a typed media failure without rewrite.

```sh
make wave16-hbm3e-banked-guarded-rs-patrol-service W16_VERILATOR=/path/to/verilator
```

The fourth lane exercised foreground traffic and refresh, not a
fourth active patrol. The error status is generic: the test fixture
knows the RS damage it inserted, but host status does not identify
the media fault's root cause.
