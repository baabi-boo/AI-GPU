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
claimed. The directed evidence still needs an actual build and run.
