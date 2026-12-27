# Signed INT8 multiplication on the experimental cold tile

[Configure a clean checkout](dxa-cold-pair-replay.md#configure-once), then
[build one model](dxa-cold-pair-replay.md#run-one-model-with-real-smoke-tests).
The smoke command builds P248 and runs success and error cases. Keep the
printed ELF and the whole build directory. For an 8 × 32 by 32 × 8 multiply,
continue in that directory with `ELF` set as in the guide.

```sh
./dxa-int8-gemm example --m 8 --k 32 --n 8 --seed 246 --dir depth
./dxa-int8-gemm --model "$ELF" --m 8 --k 32 --n 8 --seed 246 \
  --a depth/A.i8 --b depth/B.i8 --out depth.i32le \
  --report depth.json --trace-dir depth-trace
./dxa-int8-gemm verify --m 8 --k 32 --n 8 --seed 246 \
  --a depth/A.i8 --b depth/B.i8 --out depth.i32le
printf '%s  depth.i32le\n' 2eac225feb82a99973018581b4391e28dfced7e56fb8ac5b49fe46b1b0c641e3 | sha256sum -c -
```

For your own inputs, skip `example` and the final example hash check.
Omit `--seed` from both the multiply and `verify`. Supplying a seed asks
the client to check the input bytes against that generator. Set M, K and
N to the actual dimensions and supply exactly M × K and K × N signed
row-major bytes in A and B respectively. Use fresh report and trace paths.

For the 8 × 32 × 8 example the first row is `17906 -8846 26007 53588 5809 16292 -49982 19548`.
Each of four freshly reset processes returns two signed 4 × 4 partials.
The host packs and pads the inputs, groups the columns of B, starts each
process, checks its frame and trace, adds the depth contributions and
checks all 64 answers from the original matrices before publishing C.
The Verilated tile decodes each member and computes both length-eight
segments per partial through TMEM and the INT8 array. The
[client contract](../designs/dxa_int8_gemm.md) describes the bounds,
encoding choices, evidence fields and trust placed in the build.

## What ran

The [increment record](evidence/b2-wave-16/w16-dxa-int8-gemm-p248.json)
records the tested commit and tree, tool versions and SHA-256 digests of
the build tools, model, receipts, inputs, outputs and selected logs. It
covers a measured subset and uses a separate increment schema.

The demo ran at [`d1676c431`](https://github.com/baabi-boo/AI-GPU/commit/d1676c431a04054cd7af164999d8a74dfa4e0bdd)
with Verilator 5.050, assertions enabled and the explicit `serial-extended`
profile. Its ten build steps included 225.69 seconds of translation and
1,097.05 seconds of split compilation. That compile exceeded the normal
900-second limit. The longer profile preserves the 230-second translation
limit and raises split compilation to 1,350 seconds.

| M × K × N | Input | Pairs | Useful tiles | Dummy tiles | Modeled cycles | PHY reads | PHY writes |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 4 × 16 × 8 | Seed 246 | 1 | 2 | 0 | 1,910 | 50 | 8 |
| 8 × 32 × 8 | Seed 246 | 4 | 8 | 0 | 7,640 | 200 | 32 |
| 7 × 19 × 5 | Seed 246 | 4 | 8 | 0 | 7,640 | 200 | 32 |
| 9 × 16 × 4 | Seed 23298 | 2 | 3 | 1 | 3,820 | 100 | 16 |
| 1 × 1 × 1 | Single cell | 1 | 1 | 1 | 1,910 | 50 | 8 |
| 4 × 32 × 8 | Repeated fixed blocks | 2 | 4 | 0 | 3,500 | 34 | 16 |

The six healthy cases checked 28 partial tiles including both dummies
and 200 final cells with zero mismatches. A dummy is a separately checked
all-zero slot. Edge padding within a useful tile is also charged. For
7 × 19 × 5, 1,330 of the 4,096 operations are useful, counting a multiply
and an add separately. The first five cases use stored gzip blocks.
The counts include modeled setup per pair. They give no physical timing
or memory bandwidth.

A separate depth test on that ELF used 66 distinct inputs across 33 pairs
for 4 × 1,041 × 4. All 1,056 partial cells and 16 final cells matched.
Rounding the results through binary32 changed all 16. The verifier
rejected the first rounded value, 16,980,488 instead of 16,980,489.

### Additional runs on the same model

The qualification took 199 model starts. Across 35 completed trials,
186 starts produced 364 useful tiles and eight dummy tiles. All 5,952
partial cells and 1,355 dense outputs matched. Three device rejection
trials took eight starts. A post-capture column swap test took two and
was rejected even though the total sum was unchanged. The remaining
three starts checked the model protocol directly.

The host-orchestrated network used six starts for 5 × 19 × 9 and two
for 5 × 9 × 5. The host applied bias, scaling and activation between
the two matrix calls and added the final bias. All 25 logits matched.
The first row was `[2002, -36566, 1520, -8554, 6675]`. A separate
six-start run failed at the last pair of the first layer and blocked
the second call despite an existing valid product.

## Reproduce the rejection

Run the [uneven example and pair-four injection](dxa-cold-pair-replay.md#run-an-uneven-example).
The demo injected the second destination read error separately on pairs
four and two. This added six model starts, with three other direct
controls bringing the smoke test to 23. In each failed pair, the write
had already happened. The model returned 2 with zero frame bytes, and
the client returned 2. The pre-existing 33-byte destination file stayed
intact. Earlier partials could not become a successful output.

* The [P247 report](dxa-cold-second-read-failure.md) carried read status
  5 and was accepted at cycle 1,840. The data path was fenced and both
  source READ grants were still installed.
* On [P248](dxa-cold-second-source-error-revoke.md) the command at
  1,905 led to two separate disable responses. The second report was
  accepted at 1,924 with both bits revoked. Observation continued for
  64 quiet cycles through 1,988.
* Neither report pays the second host result, closes the destination
  WRITE window, frees TMEM or permits reuse. The failure still requires
  a coordinated reset. P246 retains the earlier quarantine behavior.

## Release checks on the technical commit

At `d1676c431`, [Project Governance](https://github.com/baabi-boo/AI-GPU/actions/runs/52126193261)
passed all 5,975 tests with zero skips. Replaying the archived evidence
against that source matched the discovered tests. The separate
[P06 native lifetime run](https://github.com/baabi-boo/AI-GPU/actions/runs/52126193331)
checked 4,224 words in 132 launches. Both probe contexts observed
pending reads and the always-zero control failed as expected. The
increment record identifies these two runs and their archives.

## Scope and next checks

Use the [full replay](dxa-cold-pair-replay.md#replay-with-predecessor-evidence)
for adjacent ON and OFF builds. At `d1676c431`, the P242 through P246
stages accepted 76 cases and 198 raw files. After a P245 translation
timeout, the retry verified and reused all three earlier stages.
P246 checked eight cases. Its normal frame contained 200 bytes and
its failed second read returned exit 2 with no frame. P245 refused
the P246 feature option. Verification with the old P245 state hash
failed as expected. The P246 hash then verified all five stages
without rebuilding. Each state hash applies only to its own journal.

A separate seven-model run on
[`388d9c21b`](https://github.com/baabi-boo/AI-GPU/commit/388d9c21b631f8ab1f429152a77dbc4f7b3aa6b0)
accepted 171 cases and 400 raw files after a first P242 translation
timeout. Verification with the saved state digest reused all seven.
The later checker re-read the P247 and P248 traces. Both transitive
C++ headers named in the client contract were checked separately.
The single-model demo and this earlier run have different source and
evidence identities. The [17-model comparison](dxa-cold-pair-replay.md#compare-the-historical-source-off-matrix)
requires a separate journal.

For other workloads, [run the matrix qualification and integer network](dxa-cold-pair-replay.md#run-an-uneven-example).
For the arithmetic boundary, [check the registered eight-lane dot](../designs/dxa_registered_int8_dot.md).
The standalone dot proof leaves the surrounding tile and scheduling to
other checks. Wave 16 remains in progress. Stock dispatch, architectural
parity, physical validation and independent wave approval remain open.
