# Optional ordinary fabric capture and result check

The standalone capture does not change the default seven simulation targets. On Linux with Python 3.11+ for capture, provide an explicit directory containing the three pinned generated headers, the matched Verilator launcher and its adjacent kit, and canonical Make. This plan accepts only the toolchain and source fingerprints in [the input manifest](../fabric_ordinary_inputs.json). It does not install or select tools for you. Choose a fresh output path outside both checkouts, tool and configuration directories.

```sh
python3 -IB hw/dv/noc_coherence/sim/run_fabric_ordinary.py \
  --plan-only --config-dir "$CONFIG" --out-dir "$OUTPUT" \
  --verilator "$VERILATOR" --verilator-root "$VERILATOR_KIT" --make "$MAKE"
```

The plan-only command reads pins and prints the phases without launching tools or creating the output directory. With at least 2 GiB free and a reviewed plan, replace `--plan-only` with `--run` to request the single capture. A successful capture reports `captured_unvalidated`, not a trace verdict. On the pinned initial PR revision, two separately built local native captures had matching traces and each passed separate verification at 258 measured edges under v2. This does not cover retry or qualify the seven default targets. The verifier below is a separate step.

## Passive ordinary result verification

This verifier reads one named, hash-pinned ordinary trace. It does not launch or inspect a simulator, prepare a build, discover a prior output, or certify freshness. It is intentionally separate from the ordinary capture runner and the default stress targets. It uses only Python 3.10+ standard library.

```sh
python3 -IB hw/dv/noc_coherence/sim/ordinary_result/verify.py \
  --trace-dir "$OUTPUT/trace" \
  --policy hw/dv/noc_coherence/sim/ordinary_result/policy-v2.json \
  --policy-sha256 "$PREDECLARED_POLICY_SHA256" \
  --capture "$OUTPUT/capture.json" \
  --capture-sha256 "$PINNED_CAPTURE_SHA256"
```

Choose the policy and its digest before running. This checked-in policy file's SHA-256 is `863c2b8bdca73e23c02e15fb31d2492ac8248e127350a3981ab0c17be2c8d4cb`. Get the capture SHA-256 from the trusted producer/receipt, not from an untrusted substitute for the output you intended to inspect. Nothing is found by default or inferred from the capture's filename.

The explicitly pinned capture JSON must have a `trace_artifacts` object with exactly these keys: `raw-v2.jsonl`, `markers.jsonl`, `prelude-v1.jsonl`. Each value must be an object with integer `bytes` and lowercase SHA-256 `sha256`, with no other fields. The explicit trace directory must contain those three files and nothing else. Files must be regular, non-aliased and match those byte counts and digests. Additional capture fields are opaque; a launcher claim, exit field, or binary metadata is not validated by this verifier.

On success exit is 0 with `ACCEPTED_TRACE_ONLY` and the checked data, phase, stall and driver observations in JSON. The endpoint S/O conclusion is separately labeled as inferred from the modeled contract, not a direct report of a physical cache read. The full eight grant lanes are checked against the fixed data model and reported from the trace. The broad v2 limits remain 220 training / 220 setup, five phase caps of 600/600/220/600/220, and an inclusive final measured edge of 2,248. The supplemental driver check requires an exact four-edge quiet tail despite the broad policy allowing four through eight. It also requires the explicit physical ready-low prearm edge immediately preceding B's first offer. A malformed trace exits nonzero and provides no acceptance JSON.

The historical original 160-edge rejection stays rejected. A passing trace here does not establish a fresh execution, source or binary identity, assertions, physical hardware, a retry path, or qualification of the broader suite.

To run invented-record tests without a model:

```sh
python3 -IB -m unittest discover -s hw/dv/noc_coherence/sim/ordinary_result -v
```
