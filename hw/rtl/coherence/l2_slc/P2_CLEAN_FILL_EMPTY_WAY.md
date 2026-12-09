# Optional P2 clean fill placement

The empty-way profile preserves an existing clean line when another way
in the same SRAM set is empty. It uses the real residency metadata from
the accepted lookup, not the advisory output of a stalled command.
When there is no line-tag match, the policy retains the supplied way if
it is empty, dirty, or if all ways are occupied. An occupied clean
preferred way can instead select the lowest-index known empty way.
Lookup-integrity failures still take the original error path. A matching
line stays in its existing way, including when its sibling sector still
needs to be installed. Dirty victim handling, ordered
write receipts, the directory protocol, and default routing are unchanged.

The opt-in test profile extends only home 0 to the half-open window
`[0x2000, 0x2280)`; addresses still have to hash to the selected home.
Home 1 is unchanged. From an out-of-tree build:

```sh
/path/to/AI-GPU/configure --xlen=64 --profile=aigpu-b2-tile --osversion=ubuntu/focal
make wave16-l2-clean-fill-way-select \
  W16_P141_IVERILOG=/path/to/iverilog W16_P141_VVP=/path/to/vvp
make wave16-p2-clean-paired-sram-empty-way \
  W16_VERILATOR=/path/to/pinned/bin/verilator \
  W16_P141_VERILATOR_ROOT=/path/to/pinned/share/verilator
```

The isolated target covers all binary input combinations and a literal
four-state Cartesian set. The mounted target runs a positive profile
and a separately compiled fixed-hint control. Both use the same core,
banked storage path, response owner, board, and wider window. The control
keeps the original residency RTL. Its expected failure is checked at a
real B bank write offer after the modeled READ has paid, before accepting
that bank write. It does not prove the original variant committed the
overwrite after the check stopped it.

In the positive run, line A at `0x2000` retains its lower and upper
sectors in rows 4 and 5. The first sector of line B at `0x2200` uses
empty row 0 in the same data-SRAM set. The directory independently
places the two lines in different sets. The three later reads stay warm with no
new backing READs. Separate modeled PHY and local SRAM ledgers distinguish
cold backing traffic from the data writes that install clean sectors.
These results establish the scoped modeled behavior only, not full cache
replacement performance, a new dirty policy, physical timing, or silicon
qualification.
