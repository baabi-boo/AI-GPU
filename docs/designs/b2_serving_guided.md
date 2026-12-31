# Guided decoding with token budgets

The [decoder](b2_serving.md) can restrict output to a regular language.
It scores the model normally and masks tokens before sampling. The
language constrains the continuation only. Unlike an enumerated set of
choices, it can express variable repetitions and all tokenizations of a
valid output.

## Try a constrained sampler

In a configured build with the [CLI import path](b2_serving_cli.md),
use the same tokenizer and sampling options for compilation and execution.

```python
import numpy as np
from aigpu_serve import Filters, Sampler, Sampling
from aigpu_serve.guided import Vocabulary, characters, compile_guide, either, repeat, sequence
from aigpu_serve.tokenizer import ByteTokenizer

codec = ByteTokenizer()
vocabulary = Vocabulary(codec)
language = sequence(either("OK", "ERR"), "-", repeat(characters(("0", "9")), 2, 4))
options = Sampling(max_tokens=6, eos=codec.eos, filters=Filters(temperature=0))
guide = compile_guide(language, vocabulary, options)
sampler = Sampler(codec.encode("Result?"), codec.vocab, options, graph=guide)
scores = np.zeros(codec.vocab)
while not sampler.done:
    sampler.next(scores)
assert guide.accepts(sampler.visible)
print(codec.decode(sampler.visible), guide.stats)
```

To use a live engine pass the guide in `Request(..., grammar=guide)`.
Use `Vocabulary(codec)` once per tokenizer and reuse the index. Compile
again if the minimum or maximum length, EOS IDs, allow list or blocked
IDs change. Requests may vary penalties, temperatures, logit biases and
random seeds. The compiler rejects token stop patterns, forbidden suffixes
and n-gram bans. These can make a previously viable continuation impossible.
An engine can still report a numerical error if no permitted token has a
finite score.

## Expressions

- Strings and `literal(value)` match exact UTF-8 text.
- `sequence(*parts)` concatenates and `either(*parts)` takes the union.
  Empty text and empty sequences are valid.
- `characters("x", ("0", "9"))` matches one character. Integers can
  replace characters as Unicode code points. `exclude=True` selects the
  complement over Unicode scalar values. Surrogates are always excluded.
- `repeat(part, minimum, maximum)` uses inclusive bounds. Omit the upper
  bound for an unbounded repetition. `optional(part)` matches zero or one.
  `separated(part, separator, minimum, maximum)` places separators only
  between items.

## Tokenization and completion

Each vocabulary ID needs a context-independent byte spelling. The
supplied byte tokenizer and Hugging Face ByteLevel decoder expose
this information. Control tokens, empty pieces and IDs without byte
spellings are excluded. A token can contain several characters, or
only part of a UTF-8 sequence. Distinct IDs with the same spelling
remain separate sampling outcomes. For a ByteLevel decoder, added
tokens also use the inverse byte mapping when every character belongs
to its alphabet.

The compiler partitions character intervals at UTF-8 length and
surrogate boundaries. It builds an epsilon NFA, determinizes only
visited byte transitions and intersects them with the sorted token
vocabulary. When a prefix cannot match, binary search skips all pieces
under it. A reverse breadth-first traversal removes dead ends and
computes the fewest output tokens to a final state. This matters for
incomplete vocabularies and multi-token characters.

At each step an edge must leave enough budget for a complete suffix.
Before the minimum length, a reverse table also checks exact reachability
to the first position where EOS is allowed. For example, repeating
`"ab"` in a byte vocabulary cannot satisfy a minimum and maximum of
three. The compiler rejects that request before model execution.
EOS can only occur at an accepting state. It counts toward usage and
is hidden from the output. A request that uses the full token budget
ends with `length` and has a complete visible string. Truncated streams,
cancelled calls and errors carry no completion guarantee.

`CompileLimits` bounds nesting, graph nodes, edges, NFA subsets, work,
the vocabulary and minimum-length tables. A capacity error rejects
the request. It never switches to unrestricted generation. Compiling
a guide is host work. Draft and target samplers own separate reversible
state and share read-only transition maps.

## Tests

```sh
python3 -B -W error -m unittest discover -s "$SRC/tests/python/aigpu_serve" -p test_guided.py
python3 -B -W error "$SRC/tests/python/aigpu_serve/tokenizer_reference.py" -v
```

The optional second command uses `tokenizers` with DecodeStream support
and trains a small BPE vocabulary locally. The host tests compare against
independent byte-string enumeration, Python regular expressions, Unicode
boundaries, sampler rollback and speculative verification.
