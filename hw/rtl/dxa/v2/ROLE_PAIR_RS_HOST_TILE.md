# Optional host upload into the stock RV64 tensor pair

The protected P95 upload is connected to two existing stock RV64
tensor endpoints through the frozen P66 role-pair tile. External
job acceptance, real source loan acceptance and actual stock bind
must coincide. A pending old instruction/data or DCR obligation
cannot be withdrawn to get the new job started. Job metadata and
route ownership are held independently under backpressure.

Both stock descriptor and payload routes use the existing mounted
four-lane guarded RS memory. The checked 25-bit stock keys are
zero-extended only within a fixed low-half reservation. Existing host
and scalar offset/address checks and the upload and metadata write
protection are retained. A scalar metadata read observes real storage,
not a snapshot or stock completion certificate.

Only an accepted original successful stock result and actual paired
owner/retirement closure can permit a later exact P95 release.
A real unsuccessful original result remains visible; historical
upload acknowledgments are not erased by that result and do not mean
the tensor succeeded. Late relevant faults preserve any already
exposed transaction but cannot permit protected source reuse.
The implementation is opt-in; it does not change default/coherent
routing or establish physical HBM, FPGA or silicon qualification.

Directed native evidence is pending.
