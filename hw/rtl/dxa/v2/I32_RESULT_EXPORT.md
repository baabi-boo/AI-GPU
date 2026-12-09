# Protected modeled I32 result export

P147 adds an optional composition above the P146 result pipeline. The
default hardware and the existing P146 targets do not change.

After the caller pays the matching successful P146 writeback receipt, the
new owner accepts a separately tagged export of that result. Its data comes
only from the actual stock TMEM read of row 4. The private AXI writer then
sends a full-strobe 64-byte beat at `0x340` through the unchanged stock
guarded-window drain. The two gzip clients still use guarded ports 0 and 1;
the drain uses port 2 of the same modeled HBM endpoint.

The drain's fixed destination window is `[0x340, 0x380)`, disjoint from
the composition's source bounds `[0x240, 0x300)`. A paid matching stock
configuration receipt installs the destination. Export success requires both
the matching paid window-adapter WRITE/OK result (adapter tag 1) and the
later paid stock B/OKAY result with the retained original AWID. A B result by itself cannot authorize publication.
A fault closes fresh export and host admission without canceling already-owned
handshakes. A host AR may be offered before this gate opens, but the drain
accepts it only after the independent export success receipt is paid.
The profile admits one AR transaction; the stock window checks each beat.

## Reproduce the checked profile

Configure an out-of-tree `aigpu-b2-tile`, XLEN=64 build. Run
`make wave16-tmem-result-egress-unit` for the isolated owner boundary and
`make wave16-guarded-gzip-tmem-i32-result-export` for the mounted proof.
Both use pinned Verilator 5.050; set `W16_VERILATOR` to its executable
and `W16_P141_VERILATOR_ROOT` when the toolkit is not next to it.
The mounted gate retains its raw outputs and archive-member hashes.

The success run observes one protected modeled WRITE and an independent
protected READ through stock AXI. The memory model stores the codeword from
the real accepted write, then returns the stored codeword on the independent read. The stock ECC and
AXI path return the 64-byte payload. The
checker compares all 64 readback bytes to a separate I32 calculation and
checks the source and adjacent canaries. The negative run injects a failure
on the matching modeled PHY write; it observes the typed window media
error and stock B SLVERR, no backing-model update, and no host refetch.
A window media-error code on its own does not prove a PHY transfer occurred.

This is a pre-silicon modeled check. It does not establish physical HBM
behavior, board operation, throughput, rollback, or a host software ABI.
