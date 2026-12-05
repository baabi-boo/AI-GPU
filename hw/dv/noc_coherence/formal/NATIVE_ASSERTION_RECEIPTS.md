# Native bounded assertion receipts

The W15 runner accepts native Yosys SAT assertions only on a clean subprocess
exit, with no timeout, when the untrimmed stdout contains one SAT section,
ordered setup for every configured frame, a nonempty assertion inventory and
consistent per-frame assertion/assumption signal-and-enable multisets. The
base-only mode additionally needs each numbered base solve and proof and the
exact depth terminal. Sequential SAT needs the aggregate solve and its exact
no-counterexample terminal. Both require a complete recognized native footer.

The report separates requested `bmc_depth` from accepted `bmc.steps_checked`.
On any rejected native transcript the latter is zero. Consult
`bmc.native_receipt.reason` and the reported frames, imports, and prefix
base proofs for diagnostics. A cover's *model found* is not an assertion proof.
SMTBMC uses its own status and step logic. The harness verdict still requires
the cover check too when covers are enabled.

If a particular lowered model has independently established per-frame counts,
supply `expected_native_assertions_per_frame` and/or
`expected_native_assumptions_per_frame` on its `FormalHarnessSpec`. When absent
(reported as `null`), import counts establish **cross-frame consistency**, not
completeness against the source. Counts alone do not identify a property,
prove its enable is reachable or establish non-vacuity. The parser does not
authenticate stdout or prove anything beyond the specified bound. Unsupported
Yosys output formats can be rejected, including runs with the footer suppressed.

Run the offline regressions from this directory:

    python3 -B -m unittest discover -v

The tests mock process launches. `testdata/native_sat_sections.json` losslessly
stores the native SAT sections of two archived Yosys 0.69 process outputs:
a five-frame **reduced two-detector model** proof and a separate reachable
cover query. Only the SAT-header-to-EOF bytes are included; JSON preserves
the original whitespace. The source transcript hashes are identified in the
fixture and the decoded section hashes are checked by the tests. These samples
test classification; they do **not** constitute a new native run, a qualification
of the full UCIe CRC harness, or a six-harness pass.
