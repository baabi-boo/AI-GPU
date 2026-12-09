# Pay a real guarded source upload before admitting the original import

The optional modeled board now attaches the unchanged cold-source
provider as a fifth client of the same stock beat guard. Client 4
uploads and reads back three whole source beats in [0x240, 0x300).
The measured gzip member is 151 bytes starting at 0x25f. The original
two feed clients continue to read the source and the existing
destination write and verify paths remain on clients 2 and 3.

The modeled PHY harness starts with empty source storage. It installs
each exact guarded WRITE command codeword only at its successful
matched completion payment. The boot verify reads and original feed
reads then return those installed codewords. The new gate binds the
paid boot cookie to the original consuming import epoch, checks the
whole 48-bit address and byte range, and supplies the fixed aperture.
The gate permits a nonempty subspan within that aperture; the 151-byte
length is the measured input, not a hardwired requirement. It pairs fresh intake to the existing frame consumer; neither a held
boot report nor its pay edge opens a source before the subsequent
healthy stock mount check. The cold provider is one-shot; this does
not imply a separately configurable C4 window or a runtime writer.

Five mounted cases paid three cold writes and three cold verification
reads before the original import advanced. The boot report held for
eleven samples. The legal import stayed unaccepted for 176 samples
after the separate valid TMEM setup was paid. A sixth case paid the
third cold read as a matched media failure after two verified reads.
All three successful modeled WRITE installs stayed in place, the
original report remained a failure, and no import or downstream work
started. The legitimate local TMEM setup was not erased. This failure is separate from the
destination-side read-media case. All six passed 71,813 checks over
5,222 cycles.

A separately compiled direct mounted control allowed the paid but
not yet verified mount to offer import READY; the checker stopped
before any invalid import handshake was sampled. A focused native gate proof ran eight
cases/34 checks with its own separately compiled premature-open
control; generic mapping checked 55 bounded observations of the gate only.
These are optional pre-silicon model results, not physical HBM,
device timing, measured bandwidth, or new default paths.

Replay at exact source [`fa1d822`](https://github.com/baabi-boo/AI-GPU/commit/fa1d8228b358973a11b002137581576caad2aafa) in a separate configured RV64
B2 tile build:

```sh
make wave16-dxa-guarded-cold-source-upload W16_VERILATOR=/path/to/verilator
make wave16-dxa-guarded-cold-import-gate W16_VERILATOR=/path/to/verilator W16_BMAP_YOSYS=/path/to/yosys
```

The [machine-readable receipt](evidence/b2-wave-16/w16-dxa-guarded-cold-source-upload.json) binds the measured source
and results. Earlier targets remain tied to their original checkouts.
