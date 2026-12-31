# Reuse calibration measurements

A local [calibration pass](b2_serving_quantize.md#calibrate-on-token-sequences)
can feed multiple compression recipes. The profile stores the sum of
squares and the largest absolute activation for every selected input
channel. It includes the number of input rows observed at each
projection. Unused experts remain identifiable.

For JSON Lines input, [calibrate and pack from the command line](b2_serving_cli.md#calibrate-and-pack-a-local-checkpoint).

## Save and combine two batches

Set `MODEL` to a supported dense checkpoint directory. The example
uses token IDs below ten. The model must accept these IDs and the
prompts must fit its context. Choose a new directory for the result.

```sh
export PROFILE_DIR=$(mktemp -d)
python3 -B - <<'PY'
import os
from pathlib import Path
from aigpu_serve.quantize import Recipe, calibrate, convert, load, save

root = Path(os.environ["PROFILE_DIR"])
model = Path(os.environ["MODEL"])
a = save(calibrate(model, [[1, 4, 5], [1, 9]]), root / "first.bin")
b = save(calibrate(model, [[8, 5, 2, 3]]), root / "second.bin")
joined = a.read().merge(b.read())
receipt = save(joined, root / "all.bin")
print(receipt.describe())
profile = load(receipt.path, expected_sha256=receipt.sha256)
assert (profile.documents, profile.tokens) == (3, 9)
result = convert(model, root / "packed", Recipe(group_size=8, reorder=True),
                 calibration=profile, missing="uniform")
print(result.verify())
PY
```

`save` publishes a new file beside its temporary file using a hard
link. The directory must support hard links. Existing files are never
overwritten. `Archive.read()` verifies the complete file digest in
the returned receipt. Pass the expected digest from a trusted source
to `load` when reading a file in another process. A stored checksum
detects accidental changes but does not identify the producer.

Use the same checkpoint, projection selection, NumPy version and
execution settings for batches that will be merged. Merging counts
each occurrence, including repeated documents. Profile data and
digests can reflect information from the original corpus. Restrict
access accordingly.

## File format

| Part | Size | Contents |
|---|---:|---|
| Prefix | 20 bytes | ASCII `AIGCAL01`, unsigned little-endian 32-bit header length, unsigned little-endian 64-bit moment payload length |
| Header | Variable | UTF-8 JSON containing `model`, `execution`, `samples` and `projections` |
| Moments | 16 bytes per channel | One vector of FP64 sums of squares followed by one vector of FP64 absolute maxima per projection, all little-endian |
| Checksum | 32 bytes | SHA-256 of the prefix, header and moments |

Each sample has a digest of its token sequences, document count and
token count. Each projection entry is an array of logical name, row
count and input width. Vectors follow the projection list order. Every
byte must be accounted for. The receipt SHA-256 covers the entire
file, including the final checksum.

`ArchiveLimits` bounds header bytes, moment payload, matrices and
samples before vector loading. The default limits are 16 MiB, 256 MiB,
100,000 and 65,536 respectively. The decoded JSON and temporary copies
can increase peak process memory. The reader rejects duplicate names,
nonfinite moments, inconsistent counts and impossible peaks. It never
imports model code.

## Verify

```sh
python3 -B -W error -m unittest discover -s "$SRC/tests/python/aigpu_serve" \
  -p test_activation_archive.py
```

Tests include a byte-level format comparison, exact capacity boundaries,
an existing destination, inconsistent metadata with a recomputed
checksum and a full conversion before and after saving the profile.
